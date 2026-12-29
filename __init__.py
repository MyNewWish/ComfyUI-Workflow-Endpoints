# PROTOTYPE - throwaway. Answers: can the ComfyUI frontend convert official
# templates to API format from a hidden frame? See prototype/README.md.
import json
import os

import execution
from aiohttp import web
from server import PromptServer

HERE = os.path.join(os.path.dirname(__file__), "prototype")
NODE_CLASS_MAPPINGS = {}
routes = PromptServer.instance.routes
P = "/workflow-endpoints/prototype"


@routes.get(P)
async def page(request):
    return web.FileResponse(os.path.join(HERE, "convert.html"))


@routes.post(P + "/validate")
async def validate(request):
    prompt = (await request.json())["prompt"]
    try:
        valid, error, outputs, node_errors = await execution.validate_prompt("prototype", prompt, None)
    except Exception as e:
        return web.json_response({"valid": False, "error": {"type": "exception", "message": repr(e)}, "node_errors": {}})
    return web.json_response({"valid": valid, "error": error, "outputs": list(outputs), "node_errors": node_errors}, dumps=lambda o: json.dumps(o, default=str))


@routes.post(P + "/save")
async def save(request):
    with open(os.environ["WE_PROTO_OUT"], "w", encoding="utf8") as f:
        json.dump(await request.json(), f)
    return web.json_response({"ok": True})
