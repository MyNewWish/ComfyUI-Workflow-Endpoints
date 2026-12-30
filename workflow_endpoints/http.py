"""HTTP routes. ComfyUI also serves each of them under /api."""

import asyncio
from functools import wraps
from pathlib import Path

from aiohttp import web

from .catalog import LibraryTemplates, search
from .downloads import HUGGING_FACE, Downloads
from .endpoints import Endpoints
from .errors import Refused
from .mapping import TASKS
from .requests import DownloadRequest, EndpointRequest, ModelRequest, SuggestionRequest, read
from .store import Store

PREFIX = "/workflow-endpoints"
PAGE = Path(__file__).parent.parent / "web" / "page"
PAGE_ASSETS = {"page.css", "page.js", "api.js", "converter.js", "downloads.js", "expose.js", "format.js"}


def add_routes(routes, host, hugging_face=HUGGING_FACE):
    library = LibraryTemplates(host)
    endpoints = Endpoints(host, library, Store(host.data_directory()))
    downloads = Downloads(host, hugging_face)

    # The page uses relative links, so it works when a proxy adds a path in front.
    @routes.get(PREFIX)
    async def redirect_to_page(request):
        raise web.HTTPFound("workflow-endpoints/")

    @routes.get(PREFIX + "/")
    async def page(request):
        return _page_file("index.html")

    @routes.get(PREFIX + "/assets/{name}")
    async def page_asset(request):
        name = request.match_info["name"]
        if name not in PAGE_ASSETS:
            raise web.HTTPNotFound()
        return _page_file(name)

    @routes.get(PREFIX + "/converter")
    @_reports_refusals
    async def converter(request):
        """ComfyUI's own page, isolated from the user's tabs. The page hides it in a frame."""
        script = f"<script>{(PAGE / 'isolate.js').read_text(encoding='utf-8')}</script>"
        before, head, after = host.frontend_html().partition("<head>")
        if not head:
            raise Refused(500, "converter_unavailable", "This version of ComfyUI's page can't be isolated.")
        html = before + head + script + after
        return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-cache"})

    @routes.get(PREFIX + "/admin/templates")
    @_reports_refusals
    async def list_templates(request):
        # Reads files, so it must not hold up ComfyUI's event loop.
        templates = await asyncio.to_thread(library.list)
        exposed = {e["name"] for e in await endpoints.list()}
        templates = [{**t, "exposed": t["name"] in exposed} for t in templates]
        categories = list(dict.fromkeys(t["category"] for t in templates))
        matches = search(templates, request.query.get("category", ""), request.query.get("search", ""))
        return web.json_response({"categories": categories, "templates": matches})

    @routes.get(PREFIX + "/admin/templates/{name}/workflow")
    @_reports_refusals
    async def template_workflow(request):
        return web.json_response(await asyncio.to_thread(library.workflow, request.match_info["name"]))

    @routes.get(PREFIX + "/admin/downloads")
    async def list_downloads(request):
        return web.json_response({"downloads": downloads.list()})

    @routes.post(PREFIX + "/admin/downloads")
    @_reports_refusals
    async def download_models(request):
        body = await read(request, DownloadRequest)
        downloads.add(await asyncio.to_thread(library.missing_models, body["template"]))
        return web.json_response({"downloads": downloads.list()}, status=202)

    @routes.post(PREFIX + "/admin/downloads/cancel")
    @_reports_refusals
    async def cancel_download(request):
        body = await read(request, ModelRequest)
        downloads.cancel(body["directory"], body["name"])
        return web.json_response({"downloads": downloads.list()})

    @routes.post(PREFIX + "/admin/suggestions")
    @_reports_refusals
    async def suggest_mapping(request):
        body = await read(request, SuggestionRequest)
        mapping = await endpoints.suggest_mapping(body["template"], body["graph"])
        return web.json_response({"mapping": mapping, "tasks": TASKS})

    @routes.get(PREFIX + "/admin/endpoints")
    @_reports_refusals
    async def list_endpoints(request):
        return web.json_response({"endpoints": await endpoints.list()})

    @routes.post(PREFIX + "/admin/endpoints")
    @_reports_refusals
    async def create_endpoint(request):
        body = await read(request, EndpointRequest)
        return web.json_response(await endpoints.create(body["template"], body["graph"], body["mapping"]), status=201)


def _page_file(name):
    # no-cache makes the browser check for a new version after an update.
    return web.FileResponse(PAGE / name, headers={"Cache-Control": "no-cache"})


def _reports_refusals(handler):
    @wraps(handler)
    async def handle(request):
        try:
            return await handler(request)
        except Refused as refusal:
            return web.json_response(refusal.body, status=refusal.status)

    return handle
