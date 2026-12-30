"""Workflow Endpoints: a ComfyUI custom node. See docs/design.md."""

from .workflow_endpoints.comfy_host import install

install()

NODE_CLASS_MAPPINGS = {}
# ComfyUI loads every script in this folder into its own page.
WEB_DIRECTORY = "./web/extension"

__all__ = ["NODE_CLASS_MAPPINGS", "WEB_DIRECTORY"]
