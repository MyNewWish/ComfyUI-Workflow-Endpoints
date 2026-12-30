"""The OpenAPI description of the public API, made from the current endpoints."""

import re

from .files import SUPPORTED
from .mapping import ABOVE_ZERO
from .store import STATUSES

_WAIT = {
    "name": "wait",
    "in": "query",
    "description": "Seconds to wait for the job to end before answering with its current state.",
    "schema": {"type": "number", "minimum": 0, "maximum": 300, "default": 0},
}
_ERRORS = {
    "BadRequest": "A parameter or the request is not right. param names it.",
    "KeyNeeded": "The API key is missing or wrong.",
    "NotFound": "There is nothing with this name or ID.",
    "Conflict": "The endpoint can't run as it is.",
    "TooLarge": "The request is larger than ComfyUI accepts.",
    "Unsupported": "The type of file is not supported.",
    "CannotRun": "ComfyUI can't run the workflow.",
}
_STATUS = {
    400: "BadRequest",
    401: "KeyNeeded",
    404: "NotFound",
    409: "Conflict",
    413: "TooLarge",
    415: "Unsupported",
    422: "CannotRun",
}


def describe_api(endpoints, address, needs_key):
    """The specification, for endpoints as the API describes them."""
    schemas, runs = {}, {}
    names = _unique_names([e["name"] for e in endpoints])
    for endpoint in endpoints:
        name = names[endpoint["name"]]
        schemas[f"Run_{name}"] = _request_schema(endpoint)
        operation = _run_operation(f"run_{name}", f"Run {endpoint['name']}", endpoint, f"Run_{name}")
        runs[f"/templates/{endpoint['name']}/jobs"] = {"post": operation}
    for endpoint in endpoints:
        if endpoint["default"]:
            task = endpoint["task"]
            summary = f"Run the default for {task}, now {endpoint['name']}"
            schema = f"Run_{names[endpoint['name']]}"
            operation = _run_operation(f"run_task_{task.replace('-', '_')}", summary, endpoint, schema)
            runs[f"/tasks/{task}/jobs"] = {"post": operation}
    spec = {
        "openapi": "3.1.0",
        "info": {
            "title": "ComfyUI Workflow Endpoints",
            "version": "1",
            "description": "Runs the workflows that are exposed in this ComfyUI. It changes when they do.",
        },
        "servers": [
            {"url": address},
            {"url": "../v1", "description": "Relative to this document, for use behind a proxy."},
        ],
        "paths": {**_fixed_paths(), **runs},
        "components": {
            "schemas": {**_SCHEMAS, **schemas},
            "responses": {name: _json(text, "Error") for name, text in _ERRORS.items()},
        },
    }
    if needs_key:
        spec["components"]["securitySchemes"] = {
            "bearer": {"type": "http", "scheme": "bearer"},
            "header": {"type": "apiKey", "in": "header", "name": "X-API-Key"},
        }
        spec["security"] = [{"bearer": []}, {"header": []}]
        for path in spec["paths"].values():
            for method in path.keys() - {"parameters"}:
                path[method]["responses"].update(_errors([401]))
    return spec


def _fixed_paths():
    def operation(name, summary, answers, *errors, **more):
        return {"operationId": name, "summary": summary, **more, "responses": {**answers, **_errors(errors)}}

    def path_parameter(name, kind="string"):
        return {"name": name, "in": "path", "required": True, "schema": {"type": kind}}

    templates = {"type": "object", "required": ["templates"], "properties": {"templates": _list_of("Template")}}
    form = {"type": "object", "required": ["file"], "properties": {"file": {"type": "string", "format": "binary"}}}
    job = {"200": _json("The job.", "Job")}
    return {
        "/templates": {
            "get": operation("list_templates", "List what can be run", {"200": _content("Everything exposed.", templates)})
        },
        "/templates/{name}": {
            "parameters": [path_parameter("name")],
            "get": operation("describe_template", "Describe one", {"200": _json("Its details.", "Template")}, 404),
        },
        "/files": {
            "post": operation(
                "upload_file",
                "Upload a file to send with a job",
                {"201": _json("The stored file.", "UploadedFile")},
                400,
                413,
                415,
                description=SUPPORTED,
                requestBody={"required": True, "content": {"multipart/form-data": {"schema": form}}},
            )
        },
        "/jobs/{id}": {
            "parameters": [path_parameter("id")],
            "get": operation("get_job", "Read a job's status and results", job, 404),
        },
        "/jobs/{id}/cancel": {
            "parameters": [path_parameter("id")],
            "post": operation("cancel_job", "Cancel a job. A running one stops at its next step", job, 404),
        },
        "/jobs/{id}/outputs/{number}": {
            "parameters": [path_parameter("id"), path_parameter("number", "integer")],
            "get": operation(
                "download_output",
                "Download a result",
                {"200": {"description": "The file.", "content": {"*/*": {}}}},
                404,
            ),
        },
    }


def _run_operation(name, summary, endpoint, schema):
    return {
        "operationId": name,
        "summary": summary,
        "tags": [endpoint["task"]],
        "parameters": [_WAIT],
        "requestBody": {
            "required": any(p.get("minimum") for p in endpoint["parameters"] if p["type"] == "file"),
            "content": {"application/json": {"schema": _reference(schema)}},
        },
        "responses": {
            "200": _json("The job has ended.", "Job"),
            "202": _json("The job is waiting or running. Ask again at /jobs/{id}.", "Job"),
            **_errors((400, 404, 409, 413, 422)),
        },
    }


def _request_schema(endpoint):
    properties = {p["name"]: _parameter_schema(p) for p in endpoint["parameters"]}
    if endpoint["extra"]:
        extra = {p["name"]: _parameter_schema(p) for p in endpoint["extra"]}
        properties["extra"] = {
            "type": "object",
            "description": "Settings that only this template has.",
            "additionalProperties": False,
            "properties": extra,
        }
    schema = {"type": "object", "additionalProperties": False, "properties": properties}
    required = [p["name"] for p in endpoint["parameters"] if p["type"] == "file" and p["minimum"]]
    return {**schema, "required": required} if required else schema


def _parameter_schema(parameter):
    if parameter["type"] == "file":
        return _file_schema(parameter)
    if parameter["type"] == "choice":
        return {"enum": parameter["choices"], "default": parameter["default"]}
    schema = {"type": parameter["type"]}
    if parameter["kind"] == "seed":
        schema["description"] = "Random if left out."
    else:
        schema["default"] = parameter["default"]
    if parameter["kind"] == "duration":
        schema["description"] = "Seconds."
    if parameter["kind"] in ABOVE_ZERO:
        schema["exclusiveMinimum"] = 0
    schema.update({key: parameter[key] for key in ("minimum", "maximum") if key in parameter})
    if "step" in parameter:
        schema["multipleOf"] = parameter["step"]
    return schema


def _file_schema(parameter):
    description = f"Files of type {parameter['accepts']}." if parameter["list"] else f"A file of type {parameter['accepts']}."
    if parameter["list"]:
        limits = {"minItems": parameter["minimum"], "maxItems": parameter["maximum"]}
        return {"type": "array", "description": description, "items": _reference("File"), **limits}
    choices = [_reference("File")] if parameter["minimum"] else [_reference("File"), {"type": "null"}]
    return {"description": description, "anyOf": choices}


def _unique_names(names):
    """Each name as an identifier that works in generated code."""
    found = {}
    for name in names:
        base = identifier = re.sub(r"\W", "_", name, flags=re.ASCII)
        number = 2
        while identifier in found.values():
            identifier, number = f"{base}_{number}", number + 1
        found[name] = identifier
    return found


def _reference(name):
    return {"$ref": f"#/components/schemas/{name}"}


def _list_of(name):
    return {"type": "array", "items": _reference(name)}


def _content(description, schema):
    return {"description": description, "content": {"application/json": {"schema": schema}}}


def _json(description, name):
    return _content(description, _reference(name))


def _errors(statuses):
    return {str(status): {"$ref": f"#/components/responses/{_STATUS[status]}"} for status in statuses}


def _object(required, optional=None):
    return {"type": "object", "required": list(required), "properties": {**required, **(optional or {})}}


_TEXT = {"type": "string"}
_MAYBE_TEXT = {"type": ["string", "null"]}
_NUMBER = {"type": "integer", "minimum": 0}
_SCHEMAS = {
    "Error": _object({"code": _TEXT, "message": _TEXT}, {"param": {**_TEXT, "description": "The parameter at fault."}}),
    "File": {
        "description": "One of: an uploaded file, base64 data, or a result of an earlier job.",
        "oneOf": [
            {**_object({"file_id": _TEXT}), "additionalProperties": False},
            {**_object({"data": {**_TEXT, "contentEncoding": "base64"}}), "additionalProperties": False},
            {**_object({"job_id": _TEXT}, {"output": {**_NUMBER, "default": 0}}), "additionalProperties": False},
        ],
    },
    "UploadedFile": _object(
        {"id": {**_TEXT, "description": "Send it as file_id."}, "type": {"enum": ["image", "video", "audio", "model"]}, "size": _NUMBER}
    ),
    "Job": _object(
        {
            "id": _TEXT,
            "template": {**_TEXT, "description": "The template that runs, also for a task."},
            "status": {"enum": list(STATUSES)},
            "parameters": {"type": "object", "description": "The values used, with the seed."},
            "outputs": {
                "type": "array",
                "items": _object({"filename": _TEXT, "content_type": _TEXT, "url": {**_TEXT, "format": "uri-reference"}}),
            },
            "texts": {"type": "array", "items": _TEXT},
            "error": {"anyOf": [_reference("Error"), {"type": "null"}]},
            "created_at": {**_TEXT, "format": "date-time"},
            "finished_at": {**_MAYBE_TEXT, "format": "date-time"},
            "run_seconds": {"type": ["number", "null"]},
        }
    ),
    "Parameter": _object(
        {"name": _TEXT, "kind": _MAYBE_TEXT, "type": {"enum": ["string", "integer", "number", "boolean", "choice", "file"]}},
        {
            "default": {},
            "minimum": {"type": "number"},
            "maximum": {"type": "number"},
            "step": {"type": "integer", "description": "Only multiples of this are accepted."},
            "choices": {"type": "array"},
            "accepts": {"enum": ["image", "video", "audio", "model"]},
            "list": {"type": "boolean"},
        },
    ),
    "Template": _object(
        {
            "name": _TEXT,
            "task": _TEXT,
            "default": {"type": "boolean", "description": "Whether its task runs it."},
            "parameters": _list_of("Parameter"),
            "extra": _list_of("Parameter"),
            "outputs": {
                "type": "array",
                "items": _object({"title": _TEXT, "type": {"enum": ["image", "video", "audio", "model", "text", "other"]}}),
            },
        }
    ),
}
