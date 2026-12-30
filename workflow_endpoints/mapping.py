"""Check and apply mappings between public parameters and graph nodes.

Works only on data: a graph in ComfyUI's API format, and node definitions in the
format of ComfyUI's /object_info.

A mapping is a dict:
  task: one of TASKS
  parameters: [{name, kind, type, default, minimum, maximum, hidden, targets}]
  outputs: [node id]

A parameter's kind says what it means: one of PARAMETERS, or None for a setting
that only this template has. Callers see the name, which the user can change. A
hidden parameter always has its default. A suggestion leaves out minimum, maximum
and hidden; a saved mapping has them all.

A target is {node, input, convert}. Convert is left out unless a number is
written to an input that takes integers:
  {to: "integer"} rounds it
  {to: "frames", fps, step, offset} turns seconds into offset + n * step frames
"""

import copy
import math
import re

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
    "lyrics": "string",
    "width": "integer",
    "height": "integer",
    "duration": "number",
    "fps": "number",
    "seed": "integer",
    "steps": "integer",
    "cfg": "number",
}

_RESERVED_NAMES = ("extra", "images", "videos", "audios", "mask", "model_3d")
_ABOVE_ZERO = ("duration", "fps")
_LARGEST = 1e100  # larger numbers overflow when they are multiplied
_TYPES = {"INT": "integer", "FLOAT": "number", "STRING": "string", "BOOLEAN": "boolean", "COMBO": "choice"}


def find_problems(graph, definitions, mapping):
    """Why a mapping can't be used, as [{param, message}]. Empty if it can."""
    problems = []
    names, kinds, set_by = set(), set(), {}
    if mapping["task"] not in TASKS:
        problems.append({"param": "task", "message": "This is not a known task."})
    for parameter in mapping["parameters"]:
        name, kind = parameter["name"], parameter["kind"]
        message = _name_problem(name, kind, names, kinds)
        names.add(name)
        if kind:
            kinds.add(kind)
        found = [message] if message else _parameter_problems(graph, definitions, parameter, set_by)
        problems += [{"param": name, "message": m} for m in found]
    if not mapping["outputs"]:
        problems.append({"param": "outputs", "message": "Choose at least one output node."})
    for node_id in mapping["outputs"]:
        if node_id not in graph:
            problems.append({"param": "outputs", "message": f"Node {node_id} is not in the graph."})
        elif not is_output(graph, definitions, node_id):
            problems.append({"param": "outputs", "message": f"Node {node_id} does not produce results."})
    return problems


def _name_problem(name, kind, names, kinds):
    if kind is not None and kind not in PARAMETERS:
        return "This is not a known kind of parameter."
    if name in names:
        return "Another parameter has this name."
    if kind in kinds:
        return f"Another parameter is already the {kind}."
    if name in _RESERVED_NAMES:
        return "This name is reserved."
    if name in PARAMETERS and name != kind:
        return "This name is reserved for another shared parameter."
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name):
        return "Use lowercase letters, digits and _ for the name, starting with a letter."
    return None


def _parameter_problems(graph, definitions, parameter, set_by):
    if not parameter["targets"]:
        return ["Choose at least one node input."]
    value_type = parameter_type(graph, definitions, parameter)
    problems = []
    for target in parameter["targets"]:
        problem = target_problem(graph, definitions, target, value_type)
        if not problem:
            owner = set_by.setdefault((target["node"], target["input"]), parameter["name"])
            if owner != parameter["name"]:
                problem = f"Input {target['input']} of node {target['node']} is already set by {owner}."
        if problem:
            problems.append(problem)
    if problems:
        return problems
    lowest, highest = parameter.get("minimum"), parameter.get("maximum")
    if value_type not in ("integer", "number"):
        if lowest is not None or highest is not None:
            return ["Only numbers have limits."]
    elif lowest is not None and highest is not None and lowest > highest:
        return ["The lowest value is above the highest."]
    problem = value_problem({**parameter, "type": value_type}, parameter["default"])
    if not problem and value_type == "choice":
        allowed = parameter_choices(graph, definitions, parameter)
        if parameter["default"] not in allowed:
            problem = f"must be one of: {', '.join(map(str, allowed))}"
    return [f"The default {problem}."] if problem else []


def value_problem(parameter, value):
    """What is wrong with a value for a parameter, such as "must be integer", or None."""
    if not _is_type(value, parameter["type"]):
        return f"must be {parameter['type']}"
    if parameter["type"] == "number" and abs(value) > _LARGEST:
        return "is too large"
    if parameter["kind"] in _ABOVE_ZERO and value <= 0:
        return "must be above 0"
    if parameter.get("minimum") is not None and value < parameter["minimum"]:
        return f"must be at least {parameter['minimum']}"
    if parameter.get("maximum") is not None and value > parameter["maximum"]:
        return f"must be at most {parameter['maximum']}"
    return None


def public_parameters(mapping):
    """The parameters callers can set: the shared ones, and those that belong under extra."""
    shown = [p for p in mapping["parameters"] if not p["hidden"]]
    return [p for p in shown if p["kind"]], [p for p in shown if not p["kind"]]


def public_path(parameter):
    """What callers know a parameter as, such as "prompt" or "extra.shift"."""
    return parameter["name"] if parameter["kind"] else f"extra.{parameter['name']}"


def parameter_type(graph, definitions, parameter):
    """The type of a parameter. Template-specific ones take the type of the input they set."""
    if parameter["kind"]:
        return PARAMETERS[parameter["kind"]]
    target = parameter["targets"][0]
    if target["node"] not in graph:
        return None
    return input_type(graph, definitions, target["node"], target["input"])


def parameter_choices(graph, definitions, parameter):
    """The values that every input of a choice parameter accepts now."""
    lists = [choices(input_spec(graph, definitions, t["node"], t["input"])) for t in parameter["targets"]]
    return [value for value in lists[0] if all(value in other for other in lists[1:])]


def apply(graph, mapping, values):
    """A copy of the graph with the given values, by parameter name, and defaults for the rest."""
    graph = copy.deepcopy(graph)
    parameters = [(p, values.get(p["name"], p["default"])) for p in mapping["parameters"]]
    fps = next((value for p, value in parameters if p["kind"] == "fps"), None)
    for parameter, value in parameters:
        for target in parameter["targets"]:
            graph[target["node"]]["inputs"][target["input"]] = _converted(value, target.get("convert"), fps)
    return graph


def _converted(value, convert, fps):
    if not convert:
        return value
    if convert["to"] == "integer":
        return _nearest(value)
    steps = _nearest((value * (fps or convert["fps"]) - convert["offset"]) / convert["step"])
    return convert["offset"] + max(steps, 0) * convert["step"]


def _nearest(number):
    return math.floor(number + 0.5)


def target_problem(graph, definitions, target, value_type):
    """Why a value of this type can't be written to a node input, or None."""
    node_id, name, convert = target["node"], target["input"], target.get("convert")
    if node_id not in graph:
        return f"Node {node_id} is not in the graph."
    if name not in graph[node_id]["inputs"]:
        return f"Node {node_id} has no input {name}."
    if is_link(graph[node_id]["inputs"][name]):
        return f"Input {name} of node {node_id} is connected to another node."
    accepted = input_type(graph, definitions, node_id, name)
    if convert and (value_type, accepted) == ("number", "integer"):
        if convert["to"] == "frames" and not (convert["fps"] > 0 and convert["step"] > 0):
            return "Frames need a frame rate and a step above 0."
        return None
    if accepted is None or accepted != value_type:
        return f"Input {name} of node {node_id} takes {accepted or 'another kind of value'}, not {value_type}."
    return None


def refused_parameter(errors, mapping):
    """The first parameter that ComfyUI objects to, and why, or None if it objects to something else."""
    owners = {(t["node"], t["input"]): p for p in mapping["parameters"] for t in p["targets"]}
    return next(((owners[key], e["message"]) for e in errors if (key := (e["node"], e["input"])) in owners), None)


def is_output(graph, definitions, node_id):
    return bool(definitions.get(graph[node_id]["class_type"], {}).get("output_node"))


def input_specs(node, definitions):
    """The definition of each input of a node: its type, then usually its options."""
    groups = definitions.get(node["class_type"], {}).get("input", {})
    return {name: spec for kind in ("required", "optional") for name, spec in groups.get(kind, {}).items()}


def input_spec(graph, definitions, node_id, name):
    """The type and options of one input. The type is None if it is unknown."""
    spec = input_specs(graph[node_id], definitions).get(name, [None])
    kind = "COMBO" if isinstance(spec[0], list) else spec[0]  # older nodes list the choices there
    options = dict(spec[1]) if len(spec) > 1 else {}
    if isinstance(spec[0], list):
        options["options"] = spec[0]
    return kind, options


def input_type(graph, definitions, node_id, name):
    """The type of value an input takes, or None if callers can't give one."""
    kind = input_spec(graph, definitions, node_id, name)[0]
    # Some inputs take several types, such as "FLOAT,INT".
    return next((_TYPES[k] for k in str(kind).split(",") if k in _TYPES), None)


def choices(spec):
    return list(spec[1].get("options") or [])


def is_link(value):
    return isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) and isinstance(value[1], int)


def _is_type(value, kind):
    if kind == "boolean":
        return isinstance(value, bool)
    if isinstance(value, bool):
        return False
    if kind == "string":
        return isinstance(value, str)
    if kind == "choice":
        return isinstance(value, (str, int, float))
    return isinstance(value, int) or (kind == "number" and isinstance(value, float))
