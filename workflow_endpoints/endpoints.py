"""Turning a template into an endpoint."""

import asyncio
import uuid
from datetime import datetime, timezone

from .errors import Refused
from .mapping import PARAMETERS, find_problems, suggest
from .store import NameTaken

RESERVED_PREFIXES = ("predefined_", "custom_")


class Endpoints:
    def __init__(self, host, library, store):
        self._host = host
        self._library = library
        self._store = store

    async def list(self):
        return [_summary(e) for e in await asyncio.to_thread(self._store.endpoints)]

    async def suggest_mapping(self, template_name, graph):
        template = await self._usable_template(template_name)
        graph, definitions = await self._runnable_graph(graph, template["models"])
        return suggest(graph, definitions)

    async def create(self, template_name, graph, mapping):
        template = await self._usable_template(template_name)
        if template_name.startswith(RESERVED_PREFIXES):
            raise Refused(409, "reserved_name", f"Library templates can't use a name that starts with {' or '.join(RESERVED_PREFIXES)}.")
        graph, definitions = await self._runnable_graph(graph, template["models"])
        problems = find_problems(graph, definitions, mapping)
        if problems:
            message = " ".join(f"{p['param']}: {p['message']}" for p in problems)
            raise Refused(422, "invalid_mapping", message, problems[0]["param"])
        for parameter in mapping["parameters"]:
            parameter["type"] = PARAMETERS[parameter["name"]]
        endpoint = {
            "id": uuid.uuid4().hex,
            "name": template_name,
            "source": template["source"],
            "template_version": await asyncio.to_thread(self._library.version, template_name),
            "graph": graph,
            "mapping": mapping,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        }
        try:
            await asyncio.to_thread(self._store.add_endpoint, endpoint)
        except NameTaken:
            raise Refused(409, "already_exposed", f"{template_name} is already exposed.") from None
        return _summary(endpoint)

    async def _usable_template(self, name):
        template = await asyncio.to_thread(self._library.get, name)
        missing = [f"{m['directory']}/{m['name']}" for m in template["models"] if not m["installed"]]
        if missing:
            raise Refused(409, "models_missing", f"These models are missing: {', '.join(missing)}.")
        return template

    async def _runnable_graph(self, graph, models):
        """The graph as ComfyUI can run it here, and the definitions of its nodes."""
        definitions = self._host.node_definitions({node["class_type"] for node in graph.values()})
        graph = _with_installed_names(graph, definitions, models)
        errors = [e for e in await self._host.validate(graph) if not _is_missing_sample(e, graph, definitions)]
        if errors:
            reasons = " ".join(_describe(e, graph) for e in errors)
            raise Refused(422, "invalid_graph", f"ComfyUI can't run this template. {reasons}")
        return graph, definitions


def _with_installed_names(graph, definitions, models):
    """The graph, loading models from the subfolders the user keeps them in."""
    names = {m["name"]: m["found_as"] for m in models if m["name"] != m["found_as"]}

    def installed(spec, value):
        found_as = names.get(value) if isinstance(value, str) else None
        return found_as if found_as and found_as in _choices(spec) else value

    result = {}
    for node_id, node in graph.items():
        specs = _input_specs(node, definitions)
        inputs = {name: installed(specs.get(name), value) for name, value in node["inputs"].items()}
        result[node_id] = {**node, "inputs": inputs}
    return result


def _choices(spec):
    if not spec:
        return []
    if isinstance(spec[0], list):
        return spec[0]
    return (spec[1].get("options") or []) if len(spec) > 1 else []


def _input_specs(node, definitions):
    groups = definitions.get(node["class_type"], {}).get("input", {})
    return {name: spec for kind in ("required", "optional") for name, spec in groups.get(kind, {}).items()}


def _is_missing_sample(error, graph, definitions):
    """Templates point to sample files that callers replace with their own."""
    node = graph.get(error["node"])
    if node is None or error["type"] not in ("custom_validation_failed", "value_not_in_list"):
        return False
    uploads = {
        name
        for name, spec in _input_specs(node, definitions).items()
        if len(spec) > 1 and any(key.endswith("_upload") and value for key, value in spec[1].items())
    }
    return error["input"] in uploads or bool(uploads and error["type"] == "custom_validation_failed")


def _describe(error, graph):
    node = graph.get(error["node"])
    message = error["message"].rstrip(".") + "."
    return f"{node['class_type']} (node {error['node']}): {message}" if node else message


def _summary(endpoint):
    return {key: value for key, value in endpoint.items() if key != "graph"}
