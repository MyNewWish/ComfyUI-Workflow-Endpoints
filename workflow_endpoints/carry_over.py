"""Moving a mapping to a new version of the template it was made for."""

import copy

from .definitions import is_link, title
from .mapping import find_problems, is_reference
from .suggestion import default_for, suggest


def carry_over(old_graph, old_mapping, graph, definitions, checked=None):
    """The mapping for the new graph, and what the user should check, as [{param, message}].

    A node still matches if it has the same ID and type. What doesn't match is
    replaced by a suggestion, or left out. A mapping that was checked for the new
    graph is used instead of suggestions.
    """
    move = _Move(old_graph, old_mapping, graph, definitions, checked)
    mapping = {"task": old_mapping["task"], "parameters": move.parameters(), "outputs": move.outputs()}
    differences = _differences(mapping, checked) if checked else []
    return mapping, move.review + differences + find_problems(graph, definitions, mapping)


def _differences(mapping, checked):
    """What the checked mapping has otherwise. The user may have chosen that, so nothing is changed."""
    own = {p["kind"] or p["name"]: p for p in mapping["parameters"]}
    found = []
    for parameter in checked["parameters"]:
        mine = own.get(parameter["kind"] or parameter["name"])
        if not mine:
            message = "The template offers this too. Add it if callers should set it."
            found.append({"param": parameter["name"], "message": message})
            continue
        if parameter.get("default") != mine.get("default"):
            message = f"The template's default is {_short(parameter['default'])}. Yours is {_short(mine['default'])}."
            found.append({"param": mine["name"], "message": message})
        if _limits(mine) != _limits(parameter):
            message = f"The template's limits are {_range(parameter)}. Yours are {_range(mine)}."
            found.append({"param": mine["name"], "message": message})
        if mine.get("step") != parameter.get("step"):
            message = f"The template takes {_multiples(parameter)}. Yours takes {_multiples(mine)}."
            found.append({"param": mine["name"], "message": message})
    return found


def _multiples(parameter):
    return f"multiples of {parameter['step']}" if parameter.get("step") else "any whole number"


def _limits(parameter):
    return parameter.get("minimum"), parameter.get("maximum")


def _range(parameter):
    lowest, highest = _limits(parameter)
    return f"{'any' if lowest is None else lowest} to {'any' if highest is None else highest}"


class _Move:
    def __init__(self, old_graph, old_mapping, graph, definitions, checked):
        self._old_graph = old_graph
        self._old_mapping = old_mapping
        self._graph = graph
        self._before = suggest(old_graph, definitions)
        self._now = checked or suggest(graph, definitions)
        self._used = {_place(t) for p in old_mapping["parameters"] for t in p["targets"] if self._is_settable(t)}
        self.review = []

    def parameters(self):
        moved = [self._parameter(p) for p in self._old_mapping["parameters"]]
        return [p for p in moved if p] + self._additions()

    def outputs(self):
        old = self._old_mapping["outputs"]
        kept = [n for n in old if self._matches(n)]
        if not kept:
            self._flag("outputs", "The nodes that produced results are gone. Check the new choice.")
            return self._now["outputs"]
        if len(kept) < len(old):
            self._flag("outputs", "Some nodes that produced results are gone.")
        return kept

    def _flag(self, param, message):
        self.review.append({"param": param, "message": message})

    def _matches(self, node_id):
        old, new = self._old_graph.get(node_id), self._graph.get(node_id)
        return bool(old and new) and old["class_type"] == new["class_type"]

    def _is_settable(self, target):
        inputs = self._graph[target["node"]]["inputs"] if self._matches(target["node"]) else {}
        return target["input"] in inputs and not is_link(inputs[target["input"]])

    def _parameter(self, old):
        """The parameter in the new graph, or None if nothing is left for it to set."""
        parameter, name = copy.deepcopy(old), old["name"]
        parameter["targets"] = [self._converted(name, t) for t in parameter["targets"] if self._is_settable(t)]
        if parameter["targets"]:
            self._flag_changed_nodes(old)
        elif not self._replace_targets(parameter, old):
            return None
        if is_reference(parameter):
            parameter["minimum"] = min(parameter.get("minimum") or 0, len(parameter["targets"]))
        else:
            self._follow_default(parameter, old)
            self._follow_step(parameter)
        return parameter

    def _flag_changed_nodes(self, old):
        for target in old["targets"]:
            if not self._is_settable(target):
                self._flag(old["name"], f"It no longer writes to {target['input']} of node {target['node']}, {self._why(target)}.")
        for node_id in dict.fromkeys(t["node"] for t in old["targets"] if self._is_settable(t)):
            if title(self._graph[node_id]) != title(self._old_graph[node_id]):
                self._flag(old["name"], f"Node {node_id} is now called {title(self._graph[node_id])}. Check that it still fits.")

    def _why(self, target):
        return "which is now set by another node" if self._matches(target["node"]) else "which is gone"

    def _replace_targets(self, parameter, old):
        """Use the suggested inputs instead. Returns whether there are any."""
        same_kind = [p for p in self._now["parameters"] if p["kind"] == old["kind"]]
        parameter["targets"] = [t for p in same_kind for t in p["targets"] if _place(t) not in self._used]
        self._used |= {_place(t) for t in parameter["targets"]}
        is_connected = any(self._matches(t["node"]) for t in old["targets"])
        reason = "Its input is now set by another node" if is_connected else "Its node is gone"
        if parameter["targets"]:
            self._flag(old["name"], f"{reason}. It now writes to {self._describe(parameter['targets'])}.")
        else:
            self._flag(old["name"], f"{reason}, so callers can no longer set it.")
        return bool(parameter["targets"])

    def _converted(self, name, target):
        """The target with the new template's frame rate, unless the user chose another one."""
        before, now = _conversion(self._before, target), _conversion(self._now, target)
        if not before or not now or before == now:
            return target
        is_own = target.get("convert") != before
        if before.get("fps") != now.get("fps"):
            message = f"The template now makes {now['fps']:g} frames a second instead of {before['fps']:g}."
            self._flag(name, f"{message} Yours is still {target['convert']['fps']:g}." if is_own else message)
        return target if is_own else {**target, "convert": now}

    def _follow_default(self, parameter, old):
        """A default that was the template's own value stays the template's own value."""
        if old["targets"][0]["node"] not in self._old_graph:
            return
        before = default_for(self._old_graph, old["targets"][0])
        after = default_for(self._graph, parameter["targets"][0])
        if old["default"] == before != after:
            parameter["default"] = after
            message = f"The template's own value changed from {_short(before)} to {_short(after)}, and so did the default."
            self._flag(parameter["name"], message)

    def _follow_step(self, parameter):
        """A step that was the template's own stays the template's own. Mappings from before there were steps had no choice."""
        before, now = _step(self._before, parameter["kind"]), _step(self._now, parameter["kind"])
        mine = parameter.get("step")
        if now == mine or parameter.get("step", before) != before:
            return
        if mine is None and parameter["default"] % now:
            return  # the user's own default would be refused
        parameter["step"] = now
        accepted = f"Only multiples of {now} are accepted now, as the template needs." if now else (
            "Any whole number is accepted now, as the template needs no step."
        )
        self._flag(parameter["name"], accepted)

    def _additions(self):
        """What can be set in the new graph but not in the old one. Only new kinds are added; more inputs are flagged."""
        known = {_place(t) for p in self._before["parameters"] for t in p["targets"]} | self._used
        names = {p["kind"]: p["name"] for p in self._old_mapping["parameters"] if p["kind"]}
        old_kinds = {p["kind"] for p in self._before["parameters"]}
        taken = {p["name"] for p in self._old_mapping["parameters"]}
        added = []
        for parameter in self._now["parameters"]:
            kind, targets = parameter["kind"], [t for t in parameter["targets"] if _place(t) not in known]
            if not targets or not kind:
                continue
            if kind in names:
                places = self._describe(targets)
                self._flag(names[kind], f"The template can also use it for {places}. Add that if callers should set it.")
            elif kind not in old_kinds and kind not in taken:
                added.append({**parameter, "targets": targets})
                self._flag(kind, "This is new in the template.")
        return added

    def _describe(self, targets):
        return " and ".join(f"{title(self._graph[t['node']])} (node {t['node']}), {t['input']}" for t in targets)


def _place(target):
    return target["node"], target["input"]


def _step(mapping, kind):
    """The step of a shared parameter in the template's own mapping."""
    return next((p.get("step") for p in mapping["parameters"] if kind and p["kind"] == kind), None)


def _conversion(suggestion, target):
    """How a suggested mapping converts the value for the same input."""
    found = (t for p in suggestion["parameters"] for t in p["targets"] if _place(t) == _place(target))
    return next(found, {}).get("convert")


def _short(value):
    text = str(value)
    return f"{text[:40]}..." if len(text) > 40 else text
