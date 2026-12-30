"""What every route has in common."""

import logging
from functools import wraps

from aiohttp import web

from .errors import Refused

log = logging.getLogger("workflow_endpoints")

PREFIX = "/workflow-endpoints"


def reports_errors(handler):
    """Answers with {code, message, param} when the handler can't do what was asked."""

    @wraps(handler)
    async def handle(request):
        try:
            return await handler(request)
        except Refused as refusal:
            return web.json_response(refusal.body, status=refusal.status)
        except web.HTTPException:
            raise
        except Exception as error:
            log.exception("Request failed: %a", error)
            body = {"code": "internal_error", "message": "Something went wrong. ComfyUI's log has the details."}
            return web.json_response(body, status=500)

    return handle
