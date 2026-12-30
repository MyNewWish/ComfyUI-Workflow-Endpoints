"""What a user probably wants callers to control, and what else they can choose.

Rules look at input names, types, links and titles, never at the name of a template.
"""

import math

from .definitions import choices, file_kind, input_spec, input_type, is_link, is_output, link_types, needs_file, title, upstream
from .mapping import PARAMETERS, REFERENCES, least_files, references, target_problem, usual_reference

_PROMPT_INPUTS = ("text", "prompt", "caption", "tags", "value")
_FPS_INPUTS = ("fps", "frame_rate")
_SECONDS_INPUTS = ("seconds", "duration")
_FRAME_INPUTS = ("length", "frames", "num_frames", "frames_number", "frame_count", "video_frames")
_SIZES = ("width", "height")
_USUAL_FPS = 24


def suggest(graph, definitions):
    """The mapping a user most likely wants. They confirm or change it."""
    search = _Search(graph, definitions)
    parameters, used = [], []
    for kind, value_type in PARAMETERS.items():
        targets = [t for t in search.targets(kind) if (t["node"], t["input"]) not in used]
        used += [(t["node"], t["input"]) for t in targets]
        if targets:
            default = default_for(graph, targets[0])
            parameter = {"name": kind, "kind": kind, "type": value_type, "default": default, "targets": targets}
            step = search.step(targets) if kind in _SIZES else None
            parameters.append({**parameter, "step": step} if step else parameter)
    outputs = search.outputs()
    mapping = {"task": search.task(outputs), "parameters": parameters + search.references(outputs), "outputs": outputs}
    for parameter in references(mapping):
        # Pictures are rarely meant to be left out, even where the graph would still run.
        usual = 0 if parameter["kind"] == "mask" else 1
        parameter["minimum"] = max(usual, least_files(graph, definitions, mapping, parameter))
    return mapping


def candidates(graph, definitions):
    """Every input that a parameter can set, and every node that can produce results."""
    search = _Search(graph, definitions)
    return {
        "inputs": [
            search.candidate(node_id, name)
            for node_id, node in graph.items()
            for name, value in node["inputs"].items()
            if not is_link(value) and search.can_be_set(node_id, name)
        ],
        "outputs": [{"node": n, "title": title(graph[n])} for n in graph if is_output(graph, definitions, n)],
    }


class _Search:
    """Finds the inputs of a graph that shared parameters should control."""

    def __init__(self, graph, definitions):
        self._graph = graph
        self._definitions = definitions
        samplers = [n for n in graph if is_link(graph[n]["inputs"].get("latent_image"))]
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
            return self._every(("seed", "noise_seed"), "seed")
        if name in ("prompt", "negative_prompt"):
            return self._prompts(name)
        if name == "lyrics":
            return self._every(("lyrics",), "lyrics")[:1]
        if name == "duration":
            return self._duration()
        if name == "fps":
            return self._fps()
        if name in ("width", "height"):
            return self._agreed(self._size(sampler, name) for sampler in self._first_samplers)
        return self._agreed(self._setting(sampler, name) for sampler in self._samplers)

    def outputs(self):
        found = [n for n in self._graph if is_output(self._graph, self._definitions, n)]
        return [n for n in found if self._graph[n]["class_type"].startswith("Save")] or found

    def task(self, outputs):
        types = {t for n in outputs for t in link_types(self._graph, self._definitions, n)}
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
            if title(self._graph[n]).strip().lower().replace(" ", "_") == name
            and self._accepts(n, "value", name)
        ]

    def references(self, outputs):
        """A parameter for each kind of file that the results use, in the order the graph uses them."""
        targets = {}
        for node_id in upstream(self._graph, outputs):
            for name, value in self._graph[node_id]["inputs"].items():
                accepted = file_kind(self._graph, self._definitions, node_id, name)
                if not accepted or is_link(value):
                    continue
                is_mask = accepted == "image" and "mask" not in targets and self._is_mask(node_id, name)
                kind = "mask" if is_mask else usual_reference(accepted)
                if is_mask or needs_file(self._graph, self._definitions, node_id, name):
                    targets.setdefault(kind, []).append({"node": node_id, "input": name})
        return [
            {"name": k, "kind": k, "type": "file", "default": None, "targets": found if rules["list"] else found[:1]}
            for k, rules in REFERENCES.items()
            if (found := targets.get(k))
        ]

    def _is_mask(self, node_id, name):
        types = {
            input_spec(self._graph, self._definitions, n, input_name)[0]
            for n, node in self._graph.items()
            for input_name, value in node["inputs"].items()
            if is_link(value) and value[0] == node_id
        }
        return name == "mask" or types == {"MASK"}

    def can_be_set(self, node_id, name):
        return (
            input_type(self._graph, self._definitions, node_id, name) is not None
            or file_kind(self._graph, self._definitions, node_id, name) is not None
        )

    def candidate(self, node_id, name):
        spec = input_spec(self._graph, self._definitions, node_id, name)
        value_type = input_type(self._graph, self._definitions, node_id, name)
        node = self._graph[node_id]
        accepted = file_kind(self._graph, self._definitions, node_id, name)
        if accepted:
            value = node["inputs"][name]
            return {"node": node_id, "title": title(node), "input": name, "type": "file", "accepts": accepted, "value": value}
        found = {"node": node_id, "title": title(node), "input": name, "type": value_type, "value": node["inputs"][name]}
        if value_type == "choice":
            found["choices"] = choices(spec)
        if value_type == "integer":
            step = self.step([{"node": node_id, "input": name}])
            if step:
                found["step"] = step
            grid = self._frame_grid(node_id, name)
            if grid:
                found["frames"] = {"to": "frames", "fps": self._current_fps() or _USUAL_FPS, **grid}
        return found

    def step(self, targets):
        """What a whole number must be a multiple of to suit all these inputs, or None if any will do."""
        places = [(t["node"], t["input"]) for t in targets]
        places += [place for t in targets if t["input"] == "value" for place in self._fed_by(t["node"])]
        step = 1
        for place in places:
            options = input_spec(self._graph, self._definitions, *place)[1]
            size = options.get("step")
            if isinstance(size, int) and size > 0 and options.get("min", 0) % size == 0:  # else it doesn't count from 0
                step = math.lcm(step, size)
        # A template that breaks the rule itself shows that the nodes don't need it.
        return step if step > 1 and all(_value(self._graph, t) % step == 0 for t in targets) else None

    def _fed_by(self, node_id):
        """The inputs that a node is connected to."""
        return [
            (n, name) for n, node in self._graph.items() for name, value in node["inputs"].items() if is_link(value) and value[0] == node_id
        ]

    def _duration(self):
        named = [n for n in self._graph if "duration" in title(self._graph[n]).lower()]
        for node_id in named:
            target = self._number(node_id, "value")
            if target:
                return [target]
        seconds = [
            self._number(n, name)
            for n in self._upstream(self._samplers)
            for name in _SECONDS_INPUTS
            if not {"VIDEO", "AUDIO"} & set(link_types(self._graph, self._definitions, n))  # those cut a file that callers send
        ]
        return self._agreed(seconds) or self._agreed(self._frames(sampler) for sampler in self._first_samplers)

    def _frames(self, sampler):
        """The length of a video in frames, as a target that takes seconds."""
        fps = self._current_fps()
        for node_id in self._upstream([self._graph[sampler]["inputs"]["latent_image"][0]]):
            for name in _FRAME_INPUTS:
                target = self._literal(node_id, name, "seed")  # any integer
                if target and fps and _value(self._graph, target) > 1:
                    grid = self._frame_grid(target["node"], target["input"])
                    return {**target, "convert": {"to": "frames", "fps": fps, **grid}} if grid else None
        return None

    def _frame_grid(self, node_id, name):
        """Which frame counts an input accepts, directly or through a number node. None if it doesn't count frames."""
        users = [(node_id, name)] if name in _FRAME_INPUTS else []
        if name == "value":
            users = [(n, i) for n, i in self._fed_by(node_id) if i in _FRAME_INPUTS]
        options = [input_spec(self._graph, self._definitions, *user)[1] for user in users]
        if not options:
            return None
        strictest = max(options, key=lambda o: o.get("step", 1))
        return {"step": int(strictest.get("step", 1)), "offset": int(strictest.get("min", 1))}

    def _fps(self):
        """Every frame rate, if changing it keeps the length right."""
        targets = self._fps_sources()
        if len({_value(self._graph, t) for t in targets}) != 1:
            return []
        in_frames = any(t.get("convert", {}).get("to") == "frames" for t in self._duration())
        from_number_nodes = all(t["input"] == "value" for t in targets)
        return targets if in_frames or from_number_nodes else []

    def _current_fps(self):
        return next((_value(self._graph, t) for t in self._fps_sources() if _value(self._graph, t) > 0), None)

    def _fps_sources(self):
        found = []
        for node_id, node in self._graph.items():
            for name in _FPS_INPUTS:
                value = node["inputs"].get(name)
                target = self._number(node_id, name) or (self._only_number(value[0]) if is_link(value) else None)
                if target and target not in found:
                    found.append(target)
        return found

    def _only_number(self, node_id):
        """The number node behind a calculation, if the calculation uses nothing else."""
        while node_id in self._graph:
            target = self._number(node_id, "value")
            if target:
                return target
            links = [value for value in self._graph[node_id]["inputs"].values() if is_link(value)]
            if len(links) != 1:
                return None
            node_id = links[0][0]
        return None

    def _number(self, node_id, name):
        """An input that takes a number, or an integer that a number is rounded to."""
        value = self._graph[node_id]["inputs"].get(name)
        if is_link(value) and value[0] in self._graph:
            node_id, name = value[0], "value"
        target = {"node": node_id, "input": name}
        for option in (target, {**target, "convert": {"to": "integer"}}):
            if target_problem(self._graph, self._definitions, option, "number") is None:
                return option
        return None

    def _every(self, names, parameter):
        found = []
        for node_id, node in self._graph.items():
            for name in names:
                target = self._literal(node_id, name, parameter) if name in node["inputs"] else None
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
            if is_link(link):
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
                if target or not is_link(inputs[name]):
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
        if is_link(value) and value[0] in self._graph:
            node_id, name = value[0], "value"
        return {"node": node_id, "input": name} if self._accepts(node_id, name, parameter) else None

    def _accepts(self, node_id, name, parameter):
        return target_problem(
            self._graph, self._definitions, {"node": node_id, "input": name}, PARAMETERS[parameter]
        ) is None

    def _is_multiline(self, node_id, name):
        return bool(input_spec(self._graph, self._definitions, node_id, name)[1].get("multiline"))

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
            queue += [value[0] for name, value in inputs.items() if name not in ignored and is_link(value)]

    def _uploads(self):
        return {
            file_kind(self._graph, self._definitions, node_id, name)
            for node_id, node in self._graph.items()
            for name in node["inputs"]
        }


def _value(graph, target):
    return graph[target["node"]]["inputs"][target["input"]]


def default_for(graph, target):
    """The template's own value for an input, in the unit callers use."""
    value, convert = _value(graph, target), target.get("convert")
    if convert and convert["to"] == "frames":
        return round(value / convert["fps"], 2)
    return value
