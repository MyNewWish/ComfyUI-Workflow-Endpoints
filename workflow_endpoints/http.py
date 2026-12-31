"""The page and its management routes. ComfyUI also serves each route under /api."""

import asyncio
from pathlib import Path

from aiohttp import web

from .access import Access
from .api import add_api_routes
from .catalog import LibraryTemplates, Templates, search
from .downloads import Downloads
from .endpoints import Endpoints
from .errors import Refused
from .files import Files
from .fit import Fit
from .hugging_face import HUGGING_FACE, HuggingFace
from .jobs import Jobs
from .predefined import PredefinedTemplates
from .requests import (
    DefaultRequest,
    DownloadRequest,
    EndpointRequest,
    GraphRequest,
    MappingRequest,
    ModelRequest,
    OverrideRequest,
    SuggestionRequest,
    UpdateRequest,
    read,
)
from .responses import PREFIX, reports_errors
from .store import Store

PAGE = Path(__file__).parent.parent / "web" / "page"
PREDEFINED = Path(__file__).parent / "predefined_templates"
PAGE_ASSETS = {f.name for f in PAGE.iterdir() if f.suffix in (".js", ".css")} - {"isolate.js"}


def add_routes(comfyui_routes, host, hugging_face_address=HUGGING_FACE, predefined=PREDEFINED):
    routes = web.RouteTableDef()  # added to ComfyUI's at the end, behind the API key
    library = LibraryTemplates(host)
    templates = Templates(library, PredefinedTemplates(host, predefined))
    store = Store(host.data_directory())
    hugging_face = HuggingFace(hugging_face_address)
    fit = Fit(host, templates, store, hugging_face)
    endpoints = Endpoints(host, templates, store, fit)
    downloads = Downloads(host, hugging_face)
    access = Access(store)
    access.add_routes(routes)
    hugging_face.add_routes(routes)
    files = Files(host)
    add_api_routes(routes, endpoints, Jobs(host, store, endpoints, files), files, access)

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
    @reports_errors
    async def converter(request):
        """ComfyUI's own page, isolated from the user's tabs. The page hides it in a frame."""
        script = f"<script>{(PAGE / 'isolate.js').read_text(encoding='utf-8')}</script>"
        before, head, after = host.frontend_html().partition("<head>")
        if not head:
            raise Refused(500, "converter_unavailable", "This version of ComfyUI's page can't be isolated.")
        html = before + head + script + after
        return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-cache"})

    @routes.get(PREFIX + "/admin/templates")
    @reports_errors
    async def list_templates(request):
        # Reads files, so it must not hold up ComfyUI's event loop.
        found = await asyncio.to_thread(templates.list)
        exposed = {e["name"] for e in await endpoints.list()}
        fits = await asyncio.to_thread(fit.describe, found)
        found = [
            {
                **t,
                "exposed": t["name"] in exposed,
                "fit": fits[t["name"]],
                "licence_pages": hugging_face.licence_pages(templates.model_links(t["name"]).values()),
            }
            for t in found
        ]
        categories = list(dict.fromkeys(t["category"] for t in found))
        filters = {name: request.query.get(name, "") for name in ("category", "source", "state")}
        matches = search(found, text=request.query.get("search", ""), **filters)
        return web.json_response({"categories": categories, "templates": matches})

    @routes.post(PREFIX + "/admin/sizes")
    @reports_errors
    async def ask_hugging_face(request):
        """Asks for sizes that aren't known and for licences to accept. Slow, so the page shows the templates first."""
        return web.json_response(await fit.ask_hugging_face(await asyncio.to_thread(templates.list)))

    @routes.put(PREFIX + "/admin/templates/{name}/override")
    @reports_errors
    async def override_fit(request):
        body = await read(request, OverrideRequest)
        template = await asyncio.to_thread(templates.get, request.match_info["name"])
        await asyncio.to_thread(store.set_override, template["name"], body["allowed"])
        return web.json_response(body)

    @routes.put(PREFIX + "/admin/tasks/{task}/default")
    @reports_errors
    async def set_default(request):
        body = await read(request, DefaultRequest)
        await endpoints.set_default(request.match_info["task"], body["endpoint"])
        return web.json_response(body)

    @routes.get(PREFIX + "/admin/templates/{name}/workflow")
    @reports_errors
    async def template_workflow(request):
        return web.json_response(await asyncio.to_thread(library.workflow, request.match_info["name"]))

    @routes.get(PREFIX + "/admin/downloads")
    async def list_downloads(request):
        return web.json_response({"downloads": downloads.list()})

    @routes.post(PREFIX + "/admin/downloads")
    @reports_errors
    async def download_models(request):
        body = await read(request, DownloadRequest)
        await fit.check(await asyncio.to_thread(templates.get, body["template"]))
        downloads.add(await asyncio.to_thread(templates.missing_models, body["template"]))
        return web.json_response({"downloads": downloads.list()}, status=202)

    @routes.post(PREFIX + "/admin/downloads/cancel")
    @reports_errors
    async def cancel_download(request):
        body = await read(request, ModelRequest)
        downloads.cancel(body["directory"], body["name"])
        return web.json_response({"downloads": downloads.list()})

    @routes.post(PREFIX + "/admin/suggestions")
    @reports_errors
    async def suggest_mapping(request):
        body = await read(request, SuggestionRequest)
        return web.json_response(await endpoints.suggest_mapping(body["template"], body["graph"]))

    @routes.get(PREFIX + "/admin/endpoints")
    @reports_errors
    async def list_endpoints(request):
        return web.json_response({"endpoints": await endpoints.list()})

    @routes.post(PREFIX + "/admin/endpoints")
    @reports_errors
    async def create_endpoint(request):
        body = await read(request, EndpointRequest)
        return web.json_response(await endpoints.create(body["template"], body["graph"], body["mapping"]), status=201)

    @routes.get(PREFIX + "/admin/endpoints/{name}")
    @reports_errors
    async def edit_options(request):
        return web.json_response(await endpoints.edit_options(request.match_info["name"]))

    @routes.put(PREFIX + "/admin/endpoints/{name}")
    @reports_errors
    async def edit_endpoint(request):
        body = await read(request, MappingRequest)
        return web.json_response(await endpoints.edit(request.match_info["name"], body["mapping"]))

    @routes.delete(PREFIX + "/admin/endpoints/{name}")
    @reports_errors
    async def remove_endpoint(request):
        await endpoints.remove(request.match_info["name"])
        return web.json_response({})

    @routes.post(PREFIX + "/admin/endpoints/{name}/update/suggestion")
    @reports_errors
    async def suggest_update(request):
        body = await read(request, GraphRequest)
        return web.json_response(await endpoints.suggest_update(request.match_info["name"], body["graph"]))

    @routes.post(PREFIX + "/admin/endpoints/{name}/update")
    @reports_errors
    async def update_endpoint(request):
        body = await read(request, UpdateRequest)
        return web.json_response(await endpoints.update(request.match_info["name"], body["graph"], body["mapping"]))

    access.protect(routes, comfyui_routes)


def _page_file(name):
    # no-cache makes the browser check for a new version after an update.
    return web.FileResponse(PAGE / name, headers={"Cache-Control": "no-cache"})
