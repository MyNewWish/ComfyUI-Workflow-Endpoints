"""Read graphs in ComfyUI's API format, using node definitions in the format of /object_info."""

_TYPES = {"INT": "integer", "FLOAT": "number", "STRING": "string", "BOOLEAN": "boolean", "COMBO": "choice"}
_FILE_KINDS = {"image_upload": "image", "video_upload": "video", "audio_upload": "audio", "file_upload": "model"}


def title(node):
    return node.get("_meta", {}).get("title") or node["class_type"]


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


def link_types(graph, definitions, node_id):
    """The types of what is connected to a node."""
    for name, value in graph[node_id]["inputs"].items():
        if is_link(value):
            yield from str(input_spec(graph, definitions, node_id, name)[0]).split(",")


def output_type(graph, definitions, node_id):
    """What an output node produces: image, video, audio, model, text or other."""
    types = set(link_types(graph, definitions, node_id))
    if any("3D" in t or "MESH" in t for t in types):
        return "model"
    known = {"VIDEO": "video", "IMAGE": "image", "MASK": "image", "AUDIO": "audio", "STRING": "text", "*": "text"}
    return next((name for link_type, name in known.items() if link_type in types), "other")


def is_link(value):
    return isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) and isinstance(value[1], int)


def file_kind(graph, definitions, node_id, name):
    """The kind of file an input loads: image, video, audio or model. None if it loads no file."""
    options = input_spec(graph, definitions, node_id, name)[1]
    return next((kind for key, kind in _FILE_KINDS.items() if options.get(key)), None)


def needs_file(graph, definitions, node_id, name):
    """Whether a node would load a file, or fail, if callers sent none for this input."""
    value = graph[node_id]["inputs"].get(name)
    if input_type(graph, definitions, node_id, name) == "choice":
        return value != "none"
    return bool(value)  # such as a mask that is painted in ComfyUI, or left empty


def upstream(graph, node_ids):
    """These nodes and all they depend on, in the order the inputs name them."""
    found, stack = {}, list(reversed(node_ids))
    while stack:
        node_id = stack.pop()
        if node_id in graph and node_id not in found:
            found[node_id] = None
            stack += [value[0] for value in reversed(graph[node_id]["inputs"].values()) if is_link(value)]
    return list(found)


def without(graph, definitions, node_ids):
    """The graph without some nodes.

    Links from them to optional inputs are dropped. Nodes that lose a required
    input are left out too, and so on.
    """
    graph = {node_id: node for node_id, node in graph.items() if node_id not in node_ids}
    while True:
        kept = {}
        for node_id, node in graph.items():
            lost = [name for name, value in node["inputs"].items() if is_link(value) and value[0] not in graph]
            if not lost:
                kept[node_id] = node
            elif _can_lose(node, definitions, lost):
                kept[node_id] = {**node, "inputs": {n: v for n, v in node["inputs"].items() if n not in lost}}
        if len(kept) == len(graph):
            return kept
        graph = kept


def _can_lose(node, definitions, names):
    optional = _optional_inputs(definitions.get(node["class_type"], {}).get("input", {}), node["inputs"])
    return all(name in optional for name in names)


def _optional_inputs(groups, inputs, prefix=""):
    """Names of the inputs a node can do without, including those that depend on its other inputs."""
    found = set()
    for group in ("required", "optional"):
        for name, spec in groups.get(group, {}).items():
            name = prefix + name
            if spec[0] == "COMFY_AUTOGROW_V3":
                found |= _optional_numbered(name, spec[1]["template"])
            elif spec[0] == "COMFY_DYNAMICCOMBO_V3":
                chosen = next((o["inputs"] for o in spec[1]["options"] if o["key"] == inputs.get(name)), {})
                found |= _optional_inputs(chosen, inputs, f"{name}.")
            elif group == "optional":
                found.add(name)
    return found


def _optional_numbered(name, template):
    names = template.get("names") or [f"{template['prefix']}{n}" for n in range(template["max"])]
    least = template.get("min", 0) if template["input"].get("required") else 0
    return {f"{name}.{n}" for n in names[least:]}
