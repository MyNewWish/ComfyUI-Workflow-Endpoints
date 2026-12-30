"""The only module that touches ComfyUI. Everything else takes a Host.

A Host is any object with the public methods of ComfyHost. Tests use a fake.
"""

import json
from functools import cached_property

import folder_paths
from comfyui_workflow_templates import get_asset_path, iter_templates
from server import PromptServer

from .http import add_routes


class ComfyHost:
    def library_index(self):
        """Categories of official templates, each with a title and its templates."""
        return self._read_json("index.json")

    def library_workflow(self, name):
        """An official template as an editor workflow."""
        return self._read_json(f"{name}.json")

    def library_has_asset(self, filename):
        """Whether ComfyUI serves this file under /templates/."""
        return filename in self._library_assets

    def has_model(self, directory, name):
        """Whether ComfyUI finds this model, including in extra model paths."""
        return folder_paths.get_full_path(directory, name) is not None

    def _read_json(self, filename):
        with open(self._library_assets[filename], encoding="utf-8") as file:
            return json.load(file)

    @cached_property
    def _library_assets(self):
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
