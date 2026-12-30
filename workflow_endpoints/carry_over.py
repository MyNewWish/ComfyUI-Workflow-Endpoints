"""Moving a mapping to a new version of the template it was made for."""

import copy

from .definitions import is_link, title
from .mapping import find_problems, is_reference
from .suggestion import default_for, suggest


def carry_over(old_graph, old_mapping, graph, definitions):
    """The mapping for the new graph, and what the user should check, as [{param, message}].

    A node still matches if it has the same ID and type. What doesn't match is
    replaced by a suggestion, or left out.
    """
    suggested = {p["kind"]: p for p in suggest(graph, definitions)["parameters"]}
    mapping = {"task": old_mapping["task"], "parameters": [], "outputs": []}
    review = []

    def flag(param, message):
        review.append({"param": param, "message": message})

    def matches(node_id):
        return node_id in graph and node_id in old_graph and graph[node_id]["class_type"] == old_graph[node_id]["class_type"]

    def still_settable(target):
        inputs = graph[target["node"]]["inputs"] if matches(target["node"]) else {}
        return target["input"] in inputs and not is_link(inputs[target["input"]])

    kept = [(p, [t for t in p["targets"] if still_settable(t)]) for p in old_mapping["parameters"]]
    used = {(t["node"], t["input"]) for _, targets in kept for t in targets}
    for old, targets in kept:
        parameter = {**copy.deepcopy(old), "targets": copy.deepcopy(targets)}
        name = parameter["name"]
        if targets:
            for target in old["targets"]:
                if target not in targets:
                    flag(name, f"It no longer writes to {target['input']} of node {target['node']}, which is gone.")
            for node_id in dict.fromkeys(t["node"] for t in targets):
                if title(graph[node_id]) != title(old_graph[node_id]):
                    flag(name, f"Node {node_id} is now called {title(graph[node_id])}. Check that it still fits.")
        else:
            found = suggested.get(old["kind"], {"targets": []})["targets"] if old["kind"] else []
            parameter["targets"] = [t for t in found if (t["node"], t["input"]) not in used]
            if not parameter["targets"]:
                flag(name, "Its node is gone, so callers can no longer set it.")
                continue
            used |= {(t["node"], t["input"]) for t in parameter["targets"]}
            places = " and ".join(_place(graph, t) for t in parameter["targets"])
            flag(name, f"Its node is gone. It now writes to {places}.")
        if not is_reference(parameter) and old["targets"][0]["node"] in old_graph:
            before, after = default_for(old_graph, old["targets"][0]), default_for(graph, parameter["targets"][0])
            if old["default"] == before != after:
                parameter["default"] = after
                flag(name, f"The template's own value changed from {_short(before)} to {_short(after)}, and so did the default.")
        if is_reference(parameter):
            parameter["minimum"] = min(parameter.get("minimum") or 0, len(parameter["targets"]))
        mapping["parameters"].append(parameter)

    before = {p["kind"] for p in suggest(old_graph, definitions)["parameters"] + old_mapping["parameters"]}
    taken = {p["name"] for p in mapping["parameters"]}
    for kind, parameter in suggested.items():
        targets = [t for t in parameter["targets"] if (t["node"], t["input"]) not in used]
        if kind not in before and targets and kind not in taken:
            mapping["parameters"].append({**parameter, "targets": targets})
            flag(kind, "This is new in the template.")

    mapping["outputs"] = [n for n in old_mapping["outputs"] if matches(n)]
    if not mapping["outputs"]:
        mapping["outputs"] = suggest(graph, definitions)["outputs"]
        flag("outputs", "The nodes that produced results are gone. Check the new choice.")
    elif len(mapping["outputs"]) < len(old_mapping["outputs"]):
        flag("outputs", "Some nodes that produced results are gone.")
    return mapping, review + find_problems(graph, definitions, mapping)


def _place(graph, target):
    return f"{title(graph[target['node']])} (node {target['node']}), {target['input']}"


def _short(value):
    text = str(value)
    return f"{text[:40]}..." if len(text) > 40 else text
