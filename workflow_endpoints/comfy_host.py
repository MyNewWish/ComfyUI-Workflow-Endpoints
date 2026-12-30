"""The only module that touches ComfyUI. Everything else takes a Host.

A Host is any object with the public methods of ComfyHost. Tests use a fake.
"""

import copy
import json
import uuid
from functools import cached_property
from pathlib import Path

import execution
import folder_paths
import nodes
from server import PromptServer

from .http import add_routes


class ComfyHost:
    def frontend_html(self):
        """ComfyUI's own page."""
        return (Path(PromptServer.instance.web_root) / "index.html").read_text(encoding="utf-8")

    def data_directory(self):
        """Where the node keeps its data. ComfyUI doesn't serve this folder."""
        return folder_paths.get_system_user_directory("workflow_endpoints")

    def node_definitions(self, class_types):
        """Definitions of the given node types, in the format of /object_info."""
        return {name: _definition(nodes.NODE_CLASS_MAPPINGS[name]) for name in class_types if name in nodes.NODE_CLASS_MAPPINGS}

    async def validate(self, graph):
        """ComfyUI's objections to a graph, as [{node, input, type, message}]."""
        # Validation converts values in place, so it gets a copy.
        valid, error, _, node_errors = await execution.validate_prompt(uuid.uuid4().hex, copy.deepcopy(graph), None)
        found = [
            {
                "node": node_id,
                "input": (e.get("extra_info") or {}).get("input_name"),
                "type": e["type"],
                "message": f"{e['message']}: {e['details']}" if e.get("details") else e["message"],
            }
            for node_id, node in node_errors.items()
            for e in node["errors"]
        ]
        if not valid and not found:
            details = f": {error['details']}" if error.get("details") else ""
            found.append({"node": None, "input": None, "type": error["type"], "message": error["message"] + details})
        return found

    def library_index(self):
        """Categories of official templates, each with a title and its templates."""
        return self._read_json("index.json")

    def library_workflow(self, name):
        """An official template as an editor workflow."""
        return self._read_json(f"{name}.json")

    def library_asset_url(self, filename):
        """Where ComfyUI serves a file of the templates package, or None."""
        return f"/templates/{filename}" if filename in self._library_assets else None

    def find_model(self, directory, name):
        """The name ComfyUI lists this model under, or None.

        It can be in any of ComfyUI's folders for the directory, or in a subfolder.
        """
        if self.model_folder(directory) is None:
            return None
        listed = folder_paths.get_filename_list(directory)
        exact = (m for m in listed if Path(m) == Path(name))
        elsewhere = (m for m in listed if Path(m).name == Path(name).name)
        return next(exact, None) or next(elsewhere, None)

    def model_folder(self, directory):
        """Where new models of this kind go, or None if ComfyUI doesn't know the kind."""
        if directory == "custom_nodes" or folder_paths.map_legacy(directory) not in folder_paths.folder_names_and_paths:
            return None
        folders = [Path(folder) for folder in folder_paths.get_folder_paths(directory)]
        if not folders:
            return None
        # ComfyUI still lists some old folder names first, such as unet.
        current = folders[0].with_name(folder_paths.map_legacy(directory))
        return current if current in folders else folders[0]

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


def _definition(node_class):
    if hasattr(node_class, "GET_NODE_INFO_V1"):
        return node_class.GET_NODE_INFO_V1()
    return {"input": node_class.INPUT_TYPES(), "output_node": bool(getattr(node_class, "OUTPUT_NODE", False))}


def install():
    add_routes(PromptServer.instance.routes, ComfyHost())
