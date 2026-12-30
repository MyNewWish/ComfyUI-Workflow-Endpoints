"""HTTP routes. ComfyUI also serves each of them under /api."""

import asyncio
import logging
from pathlib import Path

from aiohttp import web

from .catalog import LibraryTemplates, LibraryUnavailable

log = logging.getLogger("workflow_endpoints")

PREFIX = "/workflow-endpoints"
PAGE = Path(__file__).parent.parent / "web" / "page"
PAGE_ASSETS = {"page.js", "page.css"}


def add_routes(routes, host):
    library = LibraryTemplates(host)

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

    @routes.get(PREFIX + "/admin/templates")
    async def list_templates(request):
        try:
            # Reads files, so it must not hold up ComfyUI's event loop.
            templates = await asyncio.to_thread(library.list)
        except LibraryUnavailable as error:
            log.error("Can't read the ComfyUI templates package: %a", str(error))
            return _error(
                503,
                "library_unavailable",
                "The ComfyUI templates package can't be read. Reinstall ComfyUI's requirements, then restart ComfyUI.",
            )
        categories = list(dict.fromkeys(t["category"] for t in templates))
        category = request.query.get("category")
        search = request.query.get("search", "").strip().lower()
        if category:
            templates = [t for t in templates if t["category"] == category]
        if search:
            templates = [t for t in templates if search in t["title"].lower() or search in t["name"].lower()]
        return web.json_response({"categories": categories, "templates": templates})


def _page_file(name):
    # no-cache makes the browser check for a new version after an update.
    return web.FileResponse(PAGE / name, headers={"Cache-Control": "no-cache"})


def _error(status, code, message):
    return web.json_response({"code": code, "message": message}, status=status)
