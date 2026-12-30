"""The only module that touches ComfyUI. Everything else takes a Host.

A Host is any object with the public methods of ComfyHost. Tests use a fake.
"""

import json
from functools import cached_property

import folder_paths
from server import PromptServer

from .http import add_routes


class ComfyHost:
    def library_index(self):
        """Categories of official templates, each with a title and its templates."""
        return self._read_json("index.json")

    def library_workflow(self, name):
        """An official template as an editor workflow."""
        return self._read_json(f"{name}.json")

    def library_asset_url(self, filename):
        """Where ComfyUI serves a file of the templates package, or None."""
        return f"/templates/{filename}" if filename in self._library_assets else None

    def has_model(self, directory, name):
        """Whether ComfyUI finds this model, including in extra model paths."""
        return folder_paths.get_full_path(directory, name) is not None

    def _read_json(self, filename):
        with open(self._library_assets[filename], encoding="utf-8") as file:
            return json.load(file)

    @cached_property
    def _library_assets(self):
        # Imported here so that a missing package is reported on the page
        # instead of stopping the node from loading.
        from comfyui_workflow_templates import get_asset_path, iter_templates

        paths = {}
        for template in iter_templates():
            for asset in template.assets:
                try:
                    paths[asset.filename] = get_asset_path(template.template_id, asset.filename)
                except FileNotFoundError:
                    continue  # an optional media package is not installed
        return paths


def install():
    add_routes(PromptServer.instance.routes, ComfyHost())
