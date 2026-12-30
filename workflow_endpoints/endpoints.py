"""Turning a template into an endpoint."""

import asyncio
import uuid

from .errors import Refused
from .mapping import (
    PARAMETERS,
    TASKS,
    apply,
    choices,
    find_problems,
    input_spec,
    input_specs,
    parameter_choices,
    parameter_type,
    refused_parameter,
)
from .store import NameTaken, now
from .suggestion import candidates, suggest

RESERVED_PREFIXES = ("predefined_", "custom_")


class Endpoints:
    def __init__(self, host, library, store):
        self._host = host
        self._library = library
        self._store = store

    async def list(self):
        return [_summary(e) for e in await asyncio.to_thread(self._store.endpoints)]

    async def suggest_mapping(self, template_name, graph):
        """A mapping to confirm, with everything else that can be chosen."""
        template = await self._usable_template(template_name)
        graph = self._with_installed_names(graph, template["models"])
        errors = await self._objections(graph)
        if errors:
            raise _cannot_run(errors, graph)
        definitions = self._definitions(graph)
        return {"mapping": suggest(graph, definitions), **_options(graph, definitions)}

    async def create(self, template_name, graph, mapping):
        template = await self._usable_template(template_name)
        if template_name.startswith(RESERVED_PREFIXES):
            raise Refused(409, "reserved_name", f"Library templates can't use a name that starts with {' or '.join(RESERVED_PREFIXES)}.")
        graph = self._with_installed_names(graph, template["models"])
        endpoint = {
            "id": uuid.uuid4().hex,
            "name": template_name,
            "source": template["source"],
            "template_version": await asyncio.to_thread(self._library.version, template_name),
            "graph": graph,
            "mapping": await self._checked(graph, mapping),
            "created_at": now(),
        }
        try:
            await asyncio.to_thread(self._store.add_endpoint, endpoint)
        except NameTaken:
            raise Refused(409, "already_exposed", f"{template_name} is already exposed.") from None
        return _summary(endpoint)

    async def get(self, name):
        endpoint = await asyncio.to_thread(self._store.endpoint, name)
        if endpoint is None:
            raise Refused(404, "endpoint_not_found", f"There is no endpoint named {name}.")
        return endpoint

    async def edit_options(self, name):
        """An endpoint's mapping, with everything else that can be chosen."""
        endpoint = await self.get(name)
        graph = endpoint["graph"]
        return {"mapping": endpoint["mapping"], **_options(graph, self._definitions(graph))}

    async def update(self, name, mapping):
        endpoint = await self.get(name)
        mapping = await self._checked(endpoint["graph"], mapping)
        await asyncio.to_thread(self._store.update_mapping, endpoint["id"], mapping)
        return _summary({**endpoint, "mapping": mapping})

    async def describe(self, name):
        """What callers need to know about an endpoint."""
        return self._describe(await self.get(name))

    async def describe_all(self):
        return [self._describe(e) for e in await asyncio.to_thread(self._store.endpoints)]

    def _describe(self, endpoint):
        graph, mapping = endpoint["graph"], endpoint["mapping"]
        definitions = self._definitions(graph)
        shown = [p for p in mapping["parameters"] if not p["hidden"]]
        return {
            "name": endpoint["name"],
            "task": mapping["task"],
            "parameters": [_public_parameter(p, graph, definitions) for p in shown if p["kind"]],
            "extra": [_public_parameter(p, graph, definitions) for p in shown if not p["kind"]],
        }

    async def _checked(self, graph, mapping):
        """The mapping, completed, if ComfyUI can run the graph with its defaults."""
        definitions = self._definitions(graph)
        problems = find_problems(graph, definitions, mapping)
        if problems:
            message = " ".join(f"{p['param']}: {p['message']}" for p in problems)
            raise Refused(422, "invalid_mapping", message, problems[0]["param"])
        graph = apply(graph, mapping, {})
        errors = await self._objections(graph)
        refused = refused_parameter(errors, mapping)
        if refused:
            name = refused[0]["name"]
            raise Refused(422, "invalid_mapping", f"{name}: ComfyUI refused the default. {refused[1]}", name)
        if errors:
            raise _cannot_run(errors, graph)
        parameters = [{**p, "type": parameter_type(graph, definitions, p)} for p in mapping["parameters"]]
        return {**mapping, "parameters": parameters}

    async def _usable_template(self, name):
        template = await asyncio.to_thread(self._library.get, name)
        missing = [f"{m['directory']}/{m['name']}" for m in template["models"] if not m["installed"]]
        if missing:
            raise Refused(409, "models_missing", f"These models are missing: {', '.join(missing)}.")
        return template

    def _definitions(self, graph):
        return self._host.node_definitions({node["class_type"] for node in graph.values()})

    def _with_installed_names(self, graph, models):
        return _with_installed_names(graph, self._definitions(graph), models)

    async def _objections(self, graph):
        definitions = self._definitions(graph)
        return [e for e in await self._host.validate(graph) if not _is_missing_sample(e, graph, definitions)]


def _cannot_run(errors, graph):
    return Refused(422, "invalid_graph", f"ComfyUI can't run this template. {describe_errors(errors, graph)}")


def _options(graph, definitions):
    kinds = [{"name": name, "type": value_type} for name, value_type in PARAMETERS.items()]
    return {"tasks": TASKS, "kinds": kinds, **candidates(graph, definitions)}


def _public_parameter(parameter, graph, definitions):
    described = {key: parameter[key] for key in ("name", "kind", "type", "default")}
    described.update({key: parameter[key] for key in ("minimum", "maximum") if parameter[key] is not None})
    if parameter["type"] == "choice":
        described["choices"] = parameter_choices(graph, definitions, parameter)
    return described


def _with_installed_names(graph, definitions, models):
    """The graph, loading models from the subfolders the user keeps them in."""
    names = {m["name"]: m["found_as"] for m in models if m["name"] != m["found_as"]}

    def installed(node_id, name, value):
        found_as = names.get(value) if isinstance(value, str) else None
        return found_as if found_as and found_as in choices(input_spec(graph, definitions, node_id, name)) else value

    result = {}
    for node_id, node in graph.items():
        inputs = {name: installed(node_id, name, value) for name, value in node["inputs"].items()}
        result[node_id] = {**node, "inputs": inputs}
    return result


def _is_missing_sample(error, graph, definitions):
    """Templates point to sample files that callers replace with their own."""
    node = graph.get(error["node"])
    if node is None or error["type"] not in ("custom_validation_failed", "value_not_in_list"):
        return False
    uploads = {
        name
        for name, spec in input_specs(node, definitions).items()
        if len(spec) > 1 and any(key.endswith("_upload") and value for key, value in spec[1].items())
    }
    return error["input"] in uploads or bool(uploads and error["type"] == "custom_validation_failed")


def describe_errors(errors, graph):
    """ComfyUI's objections to a graph, as text."""
    return " ".join(_describe(e, graph) for e in errors)


def _describe(error, graph):
    node = graph.get(error["node"])
    message = error["message"].rstrip(".") + "."
    return f"{node['class_type']} (node {error['node']}): {message}" if node else message


def _summary(endpoint):
    return {key: value for key, value in endpoint.items() if key != "graph"}
