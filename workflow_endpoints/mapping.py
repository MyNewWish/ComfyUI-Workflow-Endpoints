"""Check and apply mappings between public parameters and graph nodes.

Works only on data: a graph in ComfyUI's API format, and node definitions in the
format of ComfyUI's /object_info.

A mapping is a dict:
  task: one of TASKS
  parameters: [{name, kind, type, default, minimum, maximum, step, hidden, targets}]
  outputs: [node id]

A parameter's kind says what it means: one of PARAMETERS, or None for a setting
that only this template has. Callers see the name, which the user can change. A
hidden parameter always has its default. A suggestion can leave out minimum,
maximum and hidden; a saved mapping has them all.

A whole number with a step takes only multiples of it. They count from 0, not
from the minimum. The step is left out if nobody chose one, and None if the user
removed the one that was suggested.

A target is {node, input, convert}. Convert is left out unless a number is
written to an input that takes integers:
  {to: "integer"} rounds it
  {to: "frames", fps, step, offset} turns seconds into offset + n * step frames

A reference is a parameter that takes files. It has one target for each file, in
the order callers send them, and no default. Its minimum says how many files it
needs. The loaders of the others are taken out of the graph.
"""

import copy
import math
import re

from .definitions import (
    choices,
    file_kind,
    input_spec,
    input_type,
    is_link,
    is_output,
    needs_file,
    title,
    upstream,
    without,
)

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

# Shared parameters that callers send files for: the kind of file, and whether they take a list.
REFERENCES = {
    "images": {"accepts": "image", "list": True},
    "videos": {"accepts": "video", "list": True},
    "audios": {"accepts": "audio", "list": True},
    "mask": {"accepts": "image", "list": False},
    "model_3d": {"accepts": "model", "list": False},
}

KINDS = {**PARAMETERS, **dict.fromkeys(REFERENCES, "file")}

ABOVE_ZERO = ("duration", "fps")
_LARGEST = 1e100  # larger numbers overflow when they are multiplied


def is_reference(parameter):
    return parameter["kind"] in REFERENCES


def references(mapping):
    return [p for p in mapping["parameters"] if is_reference(p)]


def settings(mapping):
    """The parameters that aren't references."""
    return [p for p in mapping["parameters"] if not is_reference(p)]


def usual_reference(accepted):
    """The reference that a file of this kind is most likely sent for."""
    return next(kind for kind, rules in REFERENCES.items() if rules["accepts"] == accepted)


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
    return problems or unsent_files(graph, definitions, mapping) or _removal_problems(graph, definitions, mapping)


def _name_problem(name, kind, names, kinds):
    if kind is not None and kind not in KINDS:
        return "This is not a known kind of parameter."
    if name in names:
        return "Another parameter has this name."
    if kind in kinds:
        return f"Another parameter is already the {kind}."
    if name == "extra":
        return "This name is reserved."
    if name in KINDS and name != kind:
        return "This name is reserved for another shared parameter."
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name):
        return "Use lowercase letters, digits and _ for the name, starting with a letter."
    return None


def _parameter_problems(graph, definitions, parameter, set_by):
    if not parameter["targets"]:
        return ["Choose at least one node input."]
    if is_reference(parameter):
        return _reference_problems(graph, definitions, parameter, set_by)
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
    if parameter.get("step") is not None:
        if value_type != "integer" or parameter["kind"] == "seed":
            return ["Only whole numbers other than the seed have a step."]
        if parameter["step"] < 1:
            return ["The step must be at least 1."]
    problem = value_problem({**parameter, "type": value_type}, parameter["default"])
    if not problem and value_type == "choice":
        allowed = parameter_choices(graph, definitions, parameter)
        if parameter["default"] not in allowed:
            problem = f"must be one of: {', '.join(map(str, allowed))}"
    return [f"The default {problem}."] if problem else []


def _reference_problems(graph, definitions, parameter, set_by):
    rules, targets = REFERENCES[parameter["kind"]], parameter["targets"]
    accepted = rules["accepts"]
    if parameter.get("hidden"):
        return ["Files can't be hidden. Remove the parameter instead."]
    if parameter["default"] is not None:
        return ["Files have no default."]
    if parameter.get("step") is not None:
        return ["Files have no step."]
    if parameter.get("maximum") is not None:
        return ["Choose node inputs to set the largest number of files."]
    if not rules["list"] and len(targets) > 1:
        return ["Choose one node input."]
    least = parameter.get("minimum") or 0
    if not isinstance(least, int) or not 0 <= least <= len(targets):
        return [f"The least number of files must be from 0 to {len(targets)}."]
    problems = []
    for target in targets:
        node_id, name = target["node"], target["input"]
        problem = _missing_input(graph, node_id, name)
        if not problem and (file_kind(graph, definitions, node_id, name) != accepted or target.get("convert")):
            problem = f"Input {name} of node {node_id} takes no {accepted} files."
        if not problem and (node_id, name) in set_by:
            problem = f"Input {name} of node {node_id} is already set by {set_by[node_id, name]}."
        set_by.setdefault((node_id, name), parameter["name"])
        if problem:
            problems.append(problem)
    return problems


def unsent_files(graph, definitions, mapping):
    """Problems with files that the results need, but that callers can't send."""
    problems = []
    for node_id, name in _unmapped_samples(graph, definitions, mapping):
        if _harm(graph, definitions, mapping, [node_id]):
            param = usual_reference(file_kind(graph, definitions, node_id, name))
            message = f"{title(graph[node_id])} (node {node_id}) needs a file from callers. Add it here."
            problems.append({"param": param, "message": message})
    return problems


def _removal_problems(graph, definitions, mapping):
    """Problems with references that can't be left out as the mapping allows."""
    problems = []
    for parameter in references(mapping):
        least, harm = _least_files(graph, definitions, mapping, parameter)
        if least > (parameter.get("minimum") or 0):
            message = f"Without file {least}{harm} Require at least {least}."
            problems.append({"param": parameter["name"], "message": message})
    return problems


def least_files(graph, definitions, mapping, parameter):
    """How few files a reference can do with."""
    return _least_files(graph, definitions, mapping, parameter)[0]


def _least_files(graph, definitions, mapping, parameter):
    """How few files a reference can do with, and what goes wrong with one less."""
    targets = parameter["targets"]
    # Only the last files can be left out, so leaving out one means leaving out all after it.
    for number in range(len(targets), 0, -1):
        harm = _harm(graph, definitions, mapping, _loaders(graph, definitions, targets[number - 1 :]))
        if harm:
            return number, harm
    return 0, None


def _harm(graph, definitions, mapping, node_ids):
    """What goes wrong if these nodes are taken out, as the end of a sentence, or None."""
    left = without(graph, definitions, node_ids)
    if any(node_id not in left for node_id in mapping["outputs"]):
        return " there would be no result."
    lost = next((p["name"] for p in settings(mapping) for t in p["targets"] if t["node"] not in left), None)
    if lost:
        return f", {lost} would set nothing."
    # A node that needs two files goes when either is missing, and then the other one has no effect.
    dropped = set(upstream(graph, mapping["outputs"])) - set(upstream(left, mapping["outputs"])) - set(node_ids)
    unused = next((p["name"] for p in references(mapping) for t in p["targets"] if t["node"] in dropped), None)
    return f", another file of {unused} would not be used." if unused else None


def _loaders(graph, definitions, targets):
    """The nodes that have to go if no file is sent for these targets."""
    return [t["node"] for t in targets if needs_file(graph, definitions, t["node"], t["input"])]


def _unmapped_samples(graph, definitions, mapping):
    """File inputs that the results use and that callers can't set, as (node ID, input)."""
    mapped = {(t["node"], t["input"]) for p in references(mapping) for t in p["targets"]}
    return [
        (node_id, name)
        for node_id in upstream(graph, mapping["outputs"])
        for name, value in graph[node_id]["inputs"].items()
        if not is_link(value)
        and (node_id, name) not in mapped
        and file_kind(graph, definitions, node_id, name)
        and needs_file(graph, definitions, node_id, name)
    ]


def place(graph, definitions, mapping, files):
    """The graph with the files that callers sent, by parameter name, and without the loaders of the rest."""
    graph = copy.deepcopy(graph)
    unused = [node_id for node_id, _ in _unmapped_samples(graph, definitions, mapping)]
    for parameter in references(mapping):
        sent = files.get(parameter["name"], [])
        unused += _loaders(graph, definitions, parameter["targets"][len(sent) :])
        for target, file in zip(parameter["targets"], sent):
            graph[target["node"]]["inputs"][target["input"]] = file
    return without(graph, definitions, unused)


def with_fewest_files(graph, definitions, mapping):
    """The graph as it runs when callers send only the files they must. The samples stand in for those."""
    files = {
        p["name"]: [graph[t["node"]]["inputs"][t["input"]] for t in p["targets"][: p["minimum"] or 0]]
        for p in references(mapping)
    }
    return place(graph, definitions, mapping, files)


def value_problem(parameter, value):
    """What is wrong with a value for a parameter, such as "must be integer", or None."""
    if not _is_type(value, parameter["type"]):
        return f"must be {parameter['type']}"
    if parameter["type"] == "number" and abs(value) > _LARGEST:
        return "is too large"
    if parameter["kind"] in ABOVE_ZERO and value <= 0:
        return "must be above 0"
    if parameter.get("minimum") is not None and value < parameter["minimum"]:
        return f"must be at least {parameter['minimum']}"
    if parameter.get("maximum") is not None and value > parameter["maximum"]:
        return f"must be at most {parameter['maximum']}"
    if parameter.get("step") and value % parameter["step"]:
        nearest = _nearest_multiples(parameter, value)
        return f"must be a multiple of {parameter['step']}" + (f", such as {' or '.join(map(str, nearest))}" if nearest else "")
    return None


def _nearest_multiples(parameter, value):
    """The allowed values just below and above, as far as the limits have room for them."""
    step, lowest, highest = parameter["step"], parameter.get("minimum"), parameter.get("maximum")
    if lowest is None and parameter["kind"]:
        lowest = 1  # no shared whole number makes sense at 0, even if nobody set a limit
    below = value // step * step
    return [n for n in (below, below + step) if (lowest is None or n >= lowest) and (highest is None or n <= highest)]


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
        return KINDS[parameter["kind"]]
    target = parameter["targets"][0]
    if target["node"] not in graph:
        return None
    return input_type(graph, definitions, target["node"], target["input"])


def parameter_choices(graph, definitions, parameter):
    """The values that every input of a choice parameter accepts now."""
    lists = [choices(input_spec(graph, definitions, t["node"], t["input"])) for t in parameter["targets"]]
    return [value for value in lists[0] if all(value in other for other in lists[1:])]


def apply(graph, mapping, values):
    """A copy of the graph with the given values, by parameter name, and defaults for the rest. Files are left alone."""
    graph = copy.deepcopy(graph)
    parameters = [(p, values.get(p["name"], p["default"])) for p in settings(mapping)]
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
    problem = _missing_input(graph, node_id, name)
    if problem:
        return problem
    if file_kind(graph, definitions, node_id, name):
        return f"Input {name} of node {node_id} takes a file."
    accepted = input_type(graph, definitions, node_id, name)
    if convert and (value_type, accepted) == ("number", "integer"):
        if convert["to"] == "frames" and not (convert["fps"] > 0 and convert["step"] > 0):
            return "Frames need a frame rate and a step above 0."
        return None
    if accepted is None or accepted != value_type:
        return f"Input {name} of node {node_id} takes {accepted or 'another kind of value'}, not {value_type}."
    return None


def _missing_input(graph, node_id, name):
    if node_id not in graph:
        return f"Node {node_id} is not in the graph."
    if name not in graph[node_id]["inputs"]:
        return f"Node {node_id} has no input {name}."
    if is_link(graph[node_id]["inputs"][name]):
        return f"Input {name} of node {node_id} is connected to another node."
    return None


def refused_parameter(errors, mapping):
    """The first parameter that ComfyUI objects to, and why, or None if it objects to something else."""
    owners = {(t["node"], t["input"]): p for p in mapping["parameters"] for t in p["targets"]}
    return next(((owners[key], e["message"]) for e in errors if (key := (e["node"], e["input"])) in owners), None)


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
