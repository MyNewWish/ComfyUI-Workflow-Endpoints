"""The public REST API."""

import math
import mimetypes
from pathlib import PurePath
from urllib.parse import quote

from aiohttp import BodyPartReader, web

from .errors import Refused
from .openapi import describe_api
from .requests import read_object
from .responses import PREFIX, reports_errors
from .store import UNFINISHED

MAX_WAIT = 300  # seconds
_CHUNK = 256 * 1024  # bytes

# Python only knows these on some computers.
_MEDIA_TYPES = {
    ".flac": "audio/flac",
    ".glb": "model/gltf-binary",
    ".opus": "audio/ogg",
    ".webp": "image/webp",
}


def add_api_routes(routes, endpoints, jobs, files, access):
    @routes.get(PREFIX + "/v1/openapi.json")
    @reports_errors
    async def openapi(request):
        address = str(request.url.origin()) + _base(request) + "/v1"
        return web.json_response(describe_api(await endpoints.describe_all(), address, access.needs_key))

    @routes.post(PREFIX + "/v1/tasks/{task}/jobs")
    @reports_errors
    async def run_task(request):
        return await run(request, await endpoints.default_for(request.match_info["task"]))

    @routes.post(PREFIX + "/v1/files")
    @reports_errors
    async def upload(request):
        return web.json_response(await files.save(_uploaded(request), request.client_max_size), status=201)

    @routes.get(PREFIX + "/v1/templates")
    @reports_errors
    async def list_templates(request):
        return web.json_response({"templates": await endpoints.describe_all()})

    @routes.get(PREFIX + "/v1/templates/{name}")
    @reports_errors
    async def describe_template(request):
        return web.json_response(await endpoints.describe(request.match_info["name"]))

    @routes.post(PREFIX + "/v1/templates/{name}/jobs")
    @reports_errors
    async def run_template(request):
        return await run(request, request.match_info["name"])

    async def run(request, name):
        wait = _wait(request)
        job = await jobs.submit(name, await read_object(request))
        if wait:
            job = await jobs.wait(job["id"], wait)
        return web.json_response(_public(job, request), status=202 if job["status"] in UNFINISHED else 200)

    @routes.get(PREFIX + "/v1/jobs/{id}")
    @reports_errors
    async def get_job(request):
        return web.json_response(_public(await jobs.get(request.match_info["id"]), request))

    @routes.post(PREFIX + "/v1/jobs/{id}/cancel")
    @reports_errors
    async def cancel(request):
        return web.json_response(_public(await jobs.cancel(request.match_info["id"]), request))

    @routes.get(PREFIX + "/v1/jobs/{id}/outputs/{number}")
    @reports_errors
    async def download_output(request):
        file, path = await jobs.output(request.match_info["id"], request.match_info["number"])
        headers = {
            "Content-Type": _content_type(file["filename"]),
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(file['filename'])}",
            "X-Content-Type-Options": "nosniff",
        }
        return web.FileResponse(path, headers=headers)

    # Last, so it only gets what no other route takes.
    @routes.route("*", PREFIX + "/v1/{path:.*}")
    @reports_errors
    async def unknown(request):
        raise Refused(404, "not_found", f"There is no {request.method} {request.path}.")


async def _uploaded(request):
    """The bytes of the form field named file, as they arrive."""
    if request.content_type == "multipart/form-data":
        try:
            async for part in await request.multipart():
                if isinstance(part, BodyPartReader) and part.name == "file":
                    while chunk := await part.read_chunk(_CHUNK):
                        yield chunk
                    return
        except ValueError:
            pass  # not a form after all
    raise Refused(400, "invalid_request", "Send the file in a multipart form, in a field named file.", "file")


def _wait(request):
    text = request.query.get("wait", "0")
    try:
        seconds = float(text)
    except ValueError:
        seconds = math.nan
    if not 0 <= seconds <= MAX_WAIT:
        raise Refused(400, "invalid_request", f"wait must be a number of seconds from 0 to {MAX_WAIT}.", "wait")
    return seconds


def _base(request):
    # ComfyUI serves every route under /api too, so links stay where the caller is.
    return request.path.split(PREFIX)[0] + PREFIX


def _public(job, request):
    base = _base(request)
    outputs = [
        {
            "filename": file["filename"],
            "content_type": _content_type(file["filename"]),
            "url": f"{base}/v1/jobs/{job['id']}/outputs/{number}",
        }
        for number, file in enumerate(job["outputs"])
    ]
    return {
        "id": job["id"],
        "template": job["endpoint_name"],
        "status": job["status"],
        "parameters": job["parameters"],
        "outputs": outputs,
        "texts": job["texts"],
        "error": job["error"],
        "created_at": job["created_at"],
        "finished_at": job["finished_at"],
        "run_seconds": job["run_seconds"],
    }


def _content_type(filename):
    known = _MEDIA_TYPES.get(PurePath(filename).suffix.lower())
    return known or mimetypes.guess_type(filename)[0] or "application/octet-stream"
