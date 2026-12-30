"""Suggest, check and apply mappings between public parameters and graph nodes.

Works only on data: a graph in ComfyUI's API format, and node definitions in the
format of ComfyUI's /object_info. Rules look at input names, types, links and
titles, never at the name of a template.

A mapping is a dict:
  task: one of TASKS
  parameters: [{name, type, default, targets: [{node, input}]}]
  outputs: [node id]
"""

import copy

TASKS = (
    "text-to-image",
    "image-to-image",
    "text-to-video",
    "image-to-video",
    "video-to-video",
    "text-to-audio",
    "audio-to-audio",
    "to-3d",
    "to-text",
)

# Shared parameters, in the order they are shown, and their types.
PARAMETERS = {
    "prompt": "string",
    "negative_prompt": "string",
    "width": "integer",
    "height": "integer",
    "seed": "integer",
    "steps": "integer",
    "cfg": "number",
}

_TYPES = {"INT": "integer", "FLOAT": "number", "STRING": "string"}
_PROMPT_INPUTS = ("text", "prompt", "caption", "tags", "value")


def suggest(graph, definitions):
    """The mapping a user most likely wants. They confirm or change it."""
    search = _Search(graph, definitions)
    parameters = []
    for name, kind in PARAMETERS.items():
        targets = search.targets(name)
        if targets:
            default = _value(graph, targets[0])
            parameters.append({"name": name, "type": kind, "default": default, "targets": targets})
    outputs = search.outputs()
    return {"task": search.task(outputs), "parameters": parameters, "outputs": outputs}


def find_problems(graph, definitions, mapping):
    """Why a mapping can't be used, as [{param, message}]. Empty if it can."""
    problems = []

    def problem(param, message):
        problems.append({"param": param, "message": message})

    if mapping["task"] not in TASKS:
        problem("task", "This is not a known task.")
    seen = set()
    for parameter in mapping["parameters"]:
        name = parameter["name"]
        if name in seen:
            problem(name, "This parameter is listed twice.")
            continue
        seen.add(name)
        if name not in PARAMETERS:
            problem(name, "This is not a known parameter.")
            continue
        if not parameter["targets"]:
            problem(name, "Choose at least one node input.")
        for target in parameter["targets"]:
            message = _target_problem(graph, definitions, target, PARAMETERS[name])
            if message:
                problem(name, message)
        if not _is_type(parameter["default"], PARAMETERS[name]):
            problem(name, f"The default must be {PARAMETERS[name]}.")
    if not mapping["outputs"]:
        problem("outputs", "Choose at least one output node.")
    for node_id in mapping["outputs"]:
        if node_id not in graph:
            problem("outputs", f"Node {node_id} is not in the graph.")
        elif not _definition(graph, definitions, node_id).get("output_node"):
            problem("outputs", f"Node {node_id} does not produce results.")
    return problems


def apply(graph, mapping, values):
    """A copy of the graph with the given values, and defaults for the rest."""
    graph = copy.deepcopy(graph)
    for parameter in mapping["parameters"]:
        for target in parameter["targets"]:
            graph[target["node"]]["inputs"][target["input"]] = values.get(parameter["name"], parameter["default"])
    return graph


def _target_problem(graph, definitions, target, kind):
    node_id, name = target["node"], target["input"]
    if node_id not in graph:
        return f"Node {node_id} is not in the graph."
    if name not in graph[node_id]["inputs"]:
        return f"Node {node_id} has no input {name}."
    if _is_link(graph[node_id]["inputs"][name]):
        return f"Input {name} of node {node_id} is connected to another node."
    accepted = _TYPES.get(_input_type(graph, definitions, node_id, name), "another kind of value")
    if accepted != kind:
        return f"Input {name} of node {node_id} takes {accepted}, not {kind}."
    return None


class _Search:
    """Finds the inputs of a graph that shared parameters should control."""

    def __init__(self, graph, definitions):
        self._graph = graph
        self._definitions = definitions
        samplers = [n for n in graph if _is_link(graph[n]["inputs"].get("latent_image"))]
        # Samplers that start from an empty or encoded image, not from another sampler.
        self._first_samplers = [
            n for n in samplers if not any(m in samplers for m in self._upstream([graph[n]["inputs"]["latent_image"][0]]))
        ]
        self._samplers = self._first_samplers + [n for n in samplers if n not in self._first_samplers]

    def targets(self, name):
        titled = self._titled(name, self._graph)
        if titled:
            return titled[:1]
        if name == "seed":
            return self._every_seed()
        if name in ("prompt", "negative_prompt"):
            return self._prompts(name)
        if name in ("width", "height"):
            return self._agreed(self._size(sampler, name) for sampler in self._first_samplers)
        return self._agreed(self._setting(sampler, name) for sampler in self._samplers)

    def outputs(self):
        found = [n for n in self._graph if _definition(self._graph, self._definitions, n).get("output_node")]
        return [n for n in found if self._graph[n]["class_type"].startswith("Save")] or found

    def task(self, outputs):
        types = {t for n in outputs for t in self._link_types(n)}
        uploads = self._uploads()
        if any("3D" in t or "MESH" in t for t in types):
            return "to-3d"
        if "VIDEO" in types:
            return next((f"{kind}-to-video" for kind in ("video", "image") if kind in uploads), "text-to-video")
        if "AUDIO" in types:
            return "audio-to-audio" if "audio" in uploads else "text-to-audio"
        if types & {"IMAGE", "MASK"}:
            return "image-to-image" if uploads & {"image", "video"} else "text-to-image"
        return "to-text"

    def _titled(self, name, node_ids):
        """Single-value nodes that the template's author named after the parameter."""
        return [
            {"node": n, "input": "value"}
            for n in node_ids
            if self._graph[n].get("_meta", {}).get("title", "").strip().lower().replace(" ", "_") == name
            and self._accepts(n, "value", name)
        ]

    def _every_seed(self):
        found = []
        for node_id, node in self._graph.items():
            for name in ("seed", "noise_seed"):
                target = self._literal(node_id, name, "seed") if name in node["inputs"] else None
                if target and target not in found:
                    found.append(target)
        return found

    def _prompts(self, name):
        if not self._samplers:
            texts = [target for node_id in self._graph for target in self._texts(node_id)]
            return texts if name == "prompt" and len(texts) == 1 else []
        positive = self._agreed(self._prompt(sampler, "positive") for sampler in self._first_samplers)
        if name == "prompt":
            return positive
        negative = self._agreed(self._prompt(sampler, "negative") for sampler in self._first_samplers)
        return [] if any(target in positive for target in negative) else negative

    def _prompt(self, sampler, side):
        """The nearest text that feeds one side of a sampler's conditioning."""
        for node_id in self._upstream([sampler], skip="latent_image"):
            inputs = self._graph[node_id]["inputs"]
            link = inputs.get(side) or (inputs.get("conditioning") if side == "positive" else None)
            if _is_link(link):
                break
        else:
            return None
        texts = (target for node_id in self._upstream([link[0]], side=side) for target in self._texts(node_id))
        return next(texts, None)

    def _texts(self, node_id):
        return [
            {"node": node_id, "input": name}
            for name in _PROMPT_INPUTS
            if self._accepts(node_id, name, "prompt") and self._is_multiline(node_id, name)
        ]

    def _size(self, sampler, name):
        for node_id in self._upstream([self._graph[sampler]["inputs"]["latent_image"][0]]):
            inputs = self._graph[node_id]["inputs"]
            if "width" in inputs and "height" in inputs:
                target = self._literal(node_id, name, name)
                if target or not _is_link(inputs[name]):
                    return target
                # The size is calculated, so look for the number it starts from.
                return next(iter(self._titled(name, self._upstream([inputs[name][0]]))), None)
        return None

    def _setting(self, sampler, name):
        for node_id in self._upstream([sampler], skip="latent_image"):
            if name in self._graph[node_id]["inputs"]:
                return self._literal(node_id, name, name)
        return None

    def _agreed(self, found):
        """All targets if they hold the same value now, otherwise only the first."""
        targets = []
        for target in found:
            if target and target not in targets:
                targets.append(target)
        if len({repr(_value(self._graph, t)) for t in targets}) > 1:
            return targets[:1]
        return targets

    def _literal(self, node_id, name, parameter):
        """The input itself, or the single-value node that feeds it."""
        value = self._graph[node_id]["inputs"].get(name)
        if _is_link(value) and value[0] in self._graph:
            node_id, name = value[0], "value"
        return {"node": node_id, "input": name} if self._accepts(node_id, name, parameter) else None

    def _accepts(self, node_id, name, parameter):
        return _target_problem(
            self._graph, self._definitions, {"node": node_id, "input": name}, PARAMETERS[parameter]
        ) is None

    def _is_multiline(self, node_id, name):
        spec = _input_spec(self._graph, self._definitions, node_id, name)
        return len(spec) > 1 and bool(spec[1].get("multiline"))

    def _upstream(self, start, skip=None, side=None):
        """Node ids reachable against the links, nearest first, including the start.

        skip: an input not to follow. side: which of "positive" and "negative" to
        follow on nodes that have both.
        """
        queue, seen = list(start), set()
        while queue:
            node_id = queue.pop(0)
            if node_id in seen or node_id not in self._graph:
                continue
            seen.add(node_id)
            yield node_id
            inputs = self._graph[node_id]["inputs"]
            ignored = {skip}
            if side and "positive" in inputs and "negative" in inputs:
                ignored.add("negative" if side == "positive" else "positive")
            queue += [value[0] for name, value in inputs.items() if name not in ignored and _is_link(value)]

    def _link_types(self, node_id):
        for name, value in self._graph[node_id]["inputs"].items():
            if _is_link(value):
                yield from str(_input_type(self._graph, self._definitions, node_id, name)).split(",")

    def _uploads(self):
        kinds = set()
        for node_id, node in self._graph.items():
            for name in node["inputs"]:
                spec = _input_spec(self._graph, self._definitions, node_id, name)
                options = spec[1] if len(spec) > 1 else {}
                kinds |= {kind for kind in ("image", "video", "audio") if options.get(f"{kind}_upload")}
        return kinds


def _definition(graph, definitions, node_id):
    return definitions.get(graph[node_id]["class_type"], {})


def input_specs(node, definitions):
    """The definition of each input of a node: its type, then usually its options."""
    groups = definitions.get(node["class_type"], {}).get("input", {})
    return {name: spec for kind in ("required", "optional") for name, spec in groups.get(kind, {}).items()}


def _input_spec(graph, definitions, node_id, name):
    return input_specs(graph[node_id], definitions).get(name, [None])


def _input_type(graph, definitions, node_id, name):
    kind = _input_spec(graph, definitions, node_id, name)[0]
    return "COMBO" if isinstance(kind, list) else kind  # older nodes list the choices here


def _value(graph, target):
    return graph[target["node"]]["inputs"][target["input"]]


def _is_link(value):
    return isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) and isinstance(value[1], int)


def _is_type(value, kind):
    if kind == "string":
        return isinstance(value, str)
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (kind == "number" and isinstance(value, float))
