"""Turning a template into an endpoint."""

import asyncio
import logging
import uuid

from .carry_over import carry_over
from .definitions import choices, file_kind, input_spec, output_type, title
from .errors import Refused, explain
from .mapping import (
    KINDS,
    REFERENCES,
    TASKS,
    apply,
    find_problems,
    is_reference,
    parameter_choices,
    parameter_type,
    public_parameters,
    refused_parameter,
    with_fewest_files,
)
from .store import NameTaken, now
from .suggestion import candidates, suggest

log = logging.getLogger("workflow_endpoints")


class Endpoints:
    def __init__(self, host, templates, store, fit):
        self._host = host
        self._templates = templates
        self._store = store
        self._fit = fit

    async def list(self):
        return await asyncio.to_thread(lambda: self._summaries(self._store.endpoints()))

    async def suggest_mapping(self, template_name, graph):
        """A mapping to confirm, with everything else that can be chosen."""
        template = await self._usable_template(template_name)
        graph, checked = self._workflow(template_name, graph)
        graph, definitions = await self._runnable(template, graph)
        return {"mapping": checked or suggest(graph, definitions), **_options(graph, definitions)}

    async def suggest_update(self, name, graph):
        """Like suggest_mapping, but with an endpoint's mapping carried over to the new graph, and what to review."""
        endpoint = await self.get(name)
        template = await self._usable_template(name)
        graph, checked = self._workflow(name, graph)
        graph, definitions = await self._runnable(template, graph)
        old_types = self._definitions(endpoint["graph"])
        mapping, review = carry_over(endpoint["graph"], endpoint["mapping"], graph, {**old_types, **definitions}, checked)
        return {"mapping": mapping, "review": review, **_options(graph, definitions)}

    def _workflow(self, name, converted):
        """The graph of a template and its checked mapping, if it ships with them. Else the graph the page converted."""
        shipped = self._templates.shipped(name)
        if shipped and converted:
            raise Refused(400, "invalid_request", f"{name} has its own workflow, so don't send one.", "graph")
        if not shipped and not converted:
            raise Refused(400, "invalid_request", "graph: Send the converted workflow of the template.", "graph")
        return (shipped["graph"], shipped["mapping"]) if shipped else (converted, None)

    async def _runnable(self, template, graph):
        graph = self._with_installed_names(graph, template["models"])
        errors = await self._objections(graph)
        if errors:
            raise _cannot_run(errors, graph)
        return graph, self._definitions(graph)

    async def create(self, template_name, graph, mapping):
        template = await self._usable_template(template_name)
        graph, _ = self._workflow(template_name, graph)
        graph = self._with_installed_names(graph, template["models"])
        endpoint = {
            "id": uuid.uuid4().hex,
            "name": template_name,
            "source": template["source"],
            "template_version": await asyncio.to_thread(self._templates.version, template_name),
            "graph": graph,
            "mapping": await self._checked(graph, mapping),
            "created_at": now(),
        }
        try:
            await asyncio.to_thread(self._store.add_endpoint, endpoint)
        except NameTaken:
            raise Refused(409, "already_exposed", f"{template_name} is already exposed.") from None
        return (await asyncio.to_thread(self._summaries, [endpoint]))[0]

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

    async def edit(self, name, mapping):
        endpoint = await self.get(name)
        return await self._change(endpoint, mapping=await self._checked(endpoint["graph"], mapping))

    async def update(self, name, graph, mapping):
        """Move an endpoint to the installed version of its template."""
        endpoint = await self.get(name)
        template = await self._usable_template(name)
        graph, _ = self._workflow(name, graph)
        graph = self._with_installed_names(graph, template["models"])
        mapping = await self._checked(graph, mapping)
        version = await asyncio.to_thread(self._templates.version, name)
        return await self._change(endpoint, graph=graph, mapping=mapping, template_version=version)

    async def _change(self, endpoint, **changes):
        await asyncio.to_thread(self._store.update_endpoint, endpoint["id"], **changes)
        return (await asyncio.to_thread(self._summaries, [{**endpoint, **changes}]))[0]

    async def remove(self, name):
        """Its models and jobs stay."""
        endpoint = await self.get(name)
        await asyncio.to_thread(self._store.remove_endpoint, endpoint["id"])

    async def set_default(self, task, name):
        """Choose the endpoint that runs a task, or none."""
        _check_task(task)
        endpoint = await self.get(name) if name is not None else None
        if endpoint and endpoint["mapping"]["task"] != task:
            raise Refused(409, "wrong_task", f"{name} does {endpoint['mapping']['task']}, not {task}.", "endpoint")
        await asyncio.to_thread(self._store.set_task_default, task, endpoint and endpoint["id"])

    async def default_for(self, task):
        """The name of the endpoint that runs a task."""
        _check_task(task)
        chosen = (await asyncio.to_thread(self._store.task_defaults)).get(task)
        for endpoint in await asyncio.to_thread(self._store.endpoints):
            if endpoint["id"] == chosen:
                return endpoint["name"]
        message = f"No default is chosen for {task}. Choose one on the Exposed tab, or name a template."
        raise Refused(409, "no_default_endpoint", message)

    def _summaries(self, endpoints):
        """What the page shows about endpoints. Reads files, so call it in a thread."""
        defaults = set(self._store.task_defaults().values())
        states = self._template_states(endpoints)
        return [
            {
                **{key: value for key, value in e.items() if key != "graph"},
                "default": e["id"] in defaults,
                "template_state": states[e["id"]],
            }
            for e in endpoints
        ]

    def _template_states(self, endpoints):
        """How the installed template of each endpoint compares: current, update_available, gone or unknown."""
        try:
            present = self._templates.usable_among([e["name"] for e in endpoints]) if endpoints else set()
        except Refused:
            return {e["id"]: "unknown" for e in endpoints}
        states = {}
        for endpoint in endpoints:
            state = "gone"
            if endpoint["name"] in present:
                try:
                    is_same = self._templates.version(endpoint["name"]) == endpoint["template_version"]
                    state = "current" if is_same else "update_available"
                except Exception as error:
                    log.warning("Can't read template %a: %a", endpoint["name"], explain(error))
                    state = "unknown"
            states[endpoint["id"]] = state
        return states

    async def describe(self, name):
        """What callers need to know about an endpoint."""
        endpoint = await self.get(name)
        return self._describe(endpoint, await asyncio.to_thread(self._store.task_defaults))

    async def describe_all(self):
        defaults = await asyncio.to_thread(self._store.task_defaults)
        return [self._describe(e, defaults) for e in await asyncio.to_thread(self._store.endpoints)]

    def _describe(self, endpoint, defaults):
        graph, mapping = endpoint["graph"], endpoint["mapping"]
        definitions = self._definitions(graph)
        shared, extra = public_parameters(mapping)
        return {
            "name": endpoint["name"],
            "task": mapping["task"],
            "default": defaults.get(mapping["task"]) == endpoint["id"],
            "parameters": [_public_parameter(p, graph, definitions) for p in shared],
            "extra": [_public_parameter(p, graph, definitions) for p in extra],
            "outputs": [
                {"title": title(graph[n]), "type": output_type(graph, definitions, n)} for n in mapping["outputs"]
            ],
        }

    async def _checked(self, graph, mapping):
        """The mapping, completed, if ComfyUI can run the graph with its defaults."""
        definitions = self._definitions(graph)
        problems = find_problems(graph, definitions, mapping)
        if problems:
            message = " ".join(f"{p['param']}: {p['message']}" for p in problems)
            raise Refused(422, "invalid_mapping", message, problems[0]["param"])
        graph = apply(graph, mapping, {})
        errors = await self._objections(graph) or await self._objections(with_fewest_files(graph, definitions, mapping))
        refused = refused_parameter(errors, mapping)
        if refused:
            name = refused[0]["name"]
            raise Refused(422, "invalid_mapping", f"{name}: ComfyUI refused {'the file' if is_reference(refused[0]) else 'the default'}. {refused[1]}", name)
        if errors:
            raise _cannot_run(errors, graph)
        parameters = [{**p, "type": parameter_type(graph, definitions, p)} for p in mapping["parameters"]]
        return {**mapping, "parameters": parameters}

    async def _usable_template(self, name):
        template = await asyncio.to_thread(self._templates.get, name)
        if template["missing_nodes"]:
            nodes = ", ".join(template["missing_nodes"])
            raise Refused(409, "nodes_missing", f"This version of ComfyUI doesn't have these nodes: {nodes}. Updating ComfyUI may add them.")
        await self._fit.check(template)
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


def _check_task(task):
    if task not in TASKS:
        raise Refused(404, "task_not_found", f"There is no task {task}. Known: {', '.join(TASKS)}.")


def _cannot_run(errors, graph):
    return Refused(422, "invalid_graph", f"ComfyUI can't run this workflow. {describe_errors(errors, graph)}")


def _options(graph, definitions):
    kinds = [{"name": name, "type": value_type, **REFERENCES.get(name, {})} for name, value_type in KINDS.items()]
    return {"tasks": TASKS, "kinds": kinds, **candidates(graph, definitions)}


def _public_parameter(parameter, graph, definitions):
    if is_reference(parameter):
        described = {key: parameter[key] for key in ("name", "kind", "type")}
        limits = {"minimum": parameter["minimum"] or 0, "maximum": len(parameter["targets"])}
        return {**described, **REFERENCES[parameter["kind"]], **limits}
    described = {key: parameter[key] for key in ("name", "kind", "type", "default")}
    described.update({key: parameter[key] for key in ("minimum", "maximum", "step") if parameter.get(key) is not None})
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
    files = {name for name in node["inputs"] if file_kind(graph, definitions, error["node"], name)}
    return error["input"] in files or bool(files and error["type"] == "custom_validation_failed")


def describe_errors(errors, graph):
    """ComfyUI's objections to a graph, as text."""
    return " ".join(_describe(e, graph) for e in errors)


def _describe(error, graph):
    node = graph.get(error["node"])
    message = error["message"].rstrip(".") + "."
    return f"{node['class_type']} (node {error['node']}): {message}" if node else message
