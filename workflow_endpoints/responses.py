"""What every route has in common."""

import logging
import traceback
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
        except web.HTTPException as error:
            return web.json_response({"code": "request_refused", "message": f"{error.reason}."}, status=error.status)
        except Exception:
            details = traceback.format_exc().encode("ascii", "backslashreplace").decode()
            log.error("Request failed: %s", details)
            body = {"code": "internal_error", "message": "Something went wrong. ComfyUI's log has the details."}
            return web.json_response(body, status=500)

    return handle
