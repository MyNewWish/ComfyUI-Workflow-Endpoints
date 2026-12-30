"""The only module that touches ComfyUI. Everything else takes a Host.

A Host is any object with the public methods of ComfyHost. Tests use a fake.
"""

import copy
import json
import time
import uuid
from functools import cached_property
from pathlib import Path

import comfy.model_management
import comfy.system_memory
import execution
import folder_paths
import nodes
import torch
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

    def built_in_nodes(self):
        """The node types that ComfyUI has itself, without custom nodes and paid API nodes."""
        modules = {name: getattr(node, "RELATIVE_PYTHON_MODULE", "nodes") for name, node in nodes.NODE_CLASS_MAPPINGS.items()}
        return {name for name, module in modules.items() if module.split(".")[0] in ("nodes", "comfy_extras")}

    async def validate(self, graph):
        """ComfyUI's objections to a graph, as [{node, input, type, message}]."""
        # Validation converts values in place, so it gets a copy.
        return _objections(await execution.validate_prompt(str(uuid.uuid4()), copy.deepcopy(graph), None))

    async def run(self, job_id, graph, outputs):
        """Queue a graph to produce these output nodes, unless ComfyUI objects to it.

        job_id must be a UUID. Returns the objections, in the format of validate.
        """
        server = PromptServer.instance
        graph = copy.deepcopy(graph)
        server.node_replace_manager.apply_replacements(graph)
        result = await execution.validate_prompt(job_id, graph, outputs)
        objections = _objections(result)
        if not objections:
            number = server.number
            server.number += 1
            extra_data = {"create_time": int(time.time() * 1000)}
            server.prompt_queue.put((number, job_id, graph, extra_data, result[2], {}))
        return objections

    def job_state(self, job_id):
        """How a queued graph is doing, or None if ComfyUI has no record of it.

        {status}, with seconds it ran for once it has ended, and error if it failed. If it succeeded, with outputs: {files, texts}
        by node ID, where each file is {filename, subfolder, type}.
        """
        queue = PromptServer.instance.prompt_queue
        # Checked before the history, because a job moves from here to there.
        running, waiting = queue.get_current_queue_volatile()
        for status, items in (("running", running), ("queued", waiting)):
            if any(item[1] == job_id for item in items):
                return {"status": status}
        entry = queue.get_history(job_id, map_function=lambda e: {"outputs": e["outputs"], "status": e["status"]})
        return _ended(entry[job_id]) if job_id in entry else None

    def cancel_job(self, job_id):
        """Take a job out of the queue, or tell it to stop if it is running."""
        queue = PromptServer.instance.prompt_queue
        if not queue.delete_queue_item(lambda item: item[1] == job_id):
            queue.interrupt_if_running(job_id)

    def input_folder(self):
        return Path(folder_paths.get_input_directory())

    def loader_name(self, file):
        """What a node that loads files calls this one."""
        path = f"{file['subfolder']}/{file['filename']}" if file["subfolder"] else file["filename"]
        return f"{path} [{file['type']}]"

    def output_path(self, file):
        """Where a file is, or None if it is gone or outside ComfyUI's folders."""
        directory = folder_paths.get_directory_by_type(file["type"])
        if directory is None:
            return None
        path = Path(directory, file["subfolder"], file["filename"]).resolve()
        return path if path.is_relative_to(Path(directory).resolve()) and path.is_file() else None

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

    def machine(self):
        """The GPU that ComfyUI uses and the memory it has, as {gpu, vram_bytes, ram_bytes}. gpu is None without one."""
        device = comfy.model_management.get_torch_device()
        ram = comfy.system_memory.virtual_memory_total()
        if device.type == "cpu":
            return {"gpu": None, "vram_bytes": 0, "ram_bytes": ram}
        if device.type == "mps":
            return {"gpu": "Apple GPU, which shares the computer's memory", "vram_bytes": ram, "ram_bytes": 0}
        name = torch.cuda.get_device_name(device) if device.type == "cuda" else comfy.model_management.get_torch_device_name(device)
        return {"gpu": name, "vram_bytes": comfy.model_management.get_total_memory(device), "ram_bytes": ram}

    def model_size(self, directory, name):
        """The size in bytes of an installed model, or None."""
        path = folder_paths.get_full_path(directory, name)
        return Path(path).stat().st_size if path else None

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


def _objections(validation):
    """What validate_prompt found, as [{node, input, type, message}]."""
    valid, error, _, node_errors = validation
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


def _results(ui):
    """The files and texts in what a node sent to ComfyUI's page."""
    lists = {name: items for name, items in ui.items() if isinstance(items, (list, tuple))}
    files = [
        {"filename": i["filename"], "subfolder": i.get("subfolder") or "", "type": i.get("type") or "output"}
        for items in lists.values()
        for i in items
        if isinstance(i, dict) and i.get("filename")
    ]
    # The older 3D preview sends a path in the output folder, then its camera.
    for path in lists.get("result", ())[:1]:
        if isinstance(path, str) and path:
            files.append({"filename": Path(path).name, "subfolder": str(Path(path).parent), "type": "output"})
    return {"files": files, "texts": [i for i in lists.get("text", ()) if isinstance(i, str)]}


def _ended(entry):
    """The outcome of a run in ComfyUI's history."""
    messages = dict((entry["status"] or {}).get("messages") or [])
    times = [data["timestamp"] for data in messages.values() if "timestamp" in data]
    return {"seconds": (max(times) - min(times)) / 1000 if times else None, **_outcome(entry, messages)}


def _outcome(entry, messages):
    if "execution_interrupted" in messages:
        return {"status": "cancelled"}
    if (entry["status"] or {}).get("completed"):
        return {"status": "succeeded", "outputs": {n: _results(ui) for n, ui in entry["outputs"].items()}}
    error = messages.get("execution_error")
    if not error:
        return {"status": "failed", "error": "ComfyUI gave no reason."}
    return {"status": "failed", "error": f"{error['node_type']} (node {error['node_id']}): {error['exception_message'].strip()}"}


def install():
    add_routes(PromptServer.instance.routes, ComfyHost())
