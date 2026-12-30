"""Test doubles for the parts of ComfyUI the node depends on.

Everything here is made up. No official template is used, because they change
all the time.
"""

import copy
import shutil
import tempfile
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase, TestClient, TestServer

from tests.graphs import DEFINITIONS
from workflow_endpoints.http import add_routes


class RouteTestCase(AioHTTPTestCase):
    """Calls the node's HTTP routes, with self.host standing in for ComfyUI."""

    hugging_face = "http://127.0.0.1:9"  # nothing answers here
    predefined = None  # the folder of predefined templates; by default one that a test can fill

    async def get_application(self):
        if not hasattr(self, "host"):
            self.host = FakeHost()
            self.addCleanup(shutil.rmtree, self.host.directory)
            self.predefined = self.predefined or Path(self.host.directory) / "predefined"
        return self.start_node()

    def start_node(self):
        """The node as it is right after ComfyUI starts, with whatever the host has stored."""
        routes = web.RouteTableDef()
        add_routes(routes, self.host, self.hugging_face, self.predefined)
        app = web.Application()
        # ComfyUI also serves every route under /api.
        copies = web.RouteTableDef()
        for route in routes:
            copies.route(route.method, "/api" + route.path, **route.kwargs)(route.handler)
        app.add_routes(copies)
        app.add_routes(routes)
        return app

    async def restarted(self):
        """A client of the node after a restart of ComfyUI."""
        client = TestClient(TestServer(self.start_node()))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client


def model(name, directory="checkpoints"):
    return {"name": name, "directory": directory, "url": f"https://huggingface.co/x/y/resolve/main/{name}"}


def node(node_id, node_type="Loader", models=(), mode=0):
    return {"id": node_id, "type": node_type, "mode": mode, "properties": {"models": list(models)}}


def workflow(*nodes, subgraphs=()):
    return {"nodes": list(nodes), "definitions": {"subgraphs": list(subgraphs)}}


GB = 10**9


class FakeHost:
    """A ComfyUI with a scripted template library and model folders."""

    def __init__(self):
        self.categories = []
        self.workflows = {}
        self.assets = set()
        self.models = set()  # (directory, name) of installed models that have no file
        self.library_missing = False
        self.custom_nodes = set()  # node types that ComfyUI doesn't have itself
        self.hardware = {"gpu": "Made-up GPU", "vram_bytes": 16 * GB, "ram_bytes": 64 * GB}
        self.model_sizes = {}  # (directory, name): bytes, for installed models that have no file
        self.check = None  # finds objections to a graph, in place of errors
        self.errors = []  # what ComfyUI objects to in any graph
        self.checked = []  # graphs that were validated
        self.directory = tempfile.mkdtemp()
        self.queue = {}  # job id: what job_state answers
        self.runs = {}  # job id: (graph, outputs) that was queued

    def add_template(self, name, *nodes, category="Image", subgraphs=(), **fields):
        entry = {"name": name, "title": name, "description": "", "mediaSubtype": "webp", "openSource": True, **fields}
        for group in self.categories:
            if group["title"] == category:
                group["templates"].append(entry)
                break
        else:
            self.categories.append({"title": category, "templates": [entry]})
        self.workflows[name] = workflow(*nodes, subgraphs=subgraphs)

    # Host interface

    def frontend_html(self):
        return "<!doctype html><html><head><script src='app.js'></script></head><body></body></html>"

    def data_directory(self):
        return self.directory

    def node_definitions(self, class_types):
        return {name: DEFINITIONS[name] for name in class_types if name in DEFINITIONS}

    def built_in_nodes(self):
        return set(DEFINITIONS) - self.custom_nodes

    async def validate(self, graph):
        self.checked.append(graph)
        return self.check(graph) if self.check else copy.deepcopy(self.errors)

    async def run(self, job_id, graph, outputs):
        if not self.errors:
            self.runs[job_id] = (graph, outputs)
            self.queue[job_id] = {"status": "queued"}
        return copy.deepcopy(self.errors)

    def job_state(self, job_id):
        return self.queue.get(job_id)

    def cancel_job(self, job_id):
        if job_id not in self.queue:
            return
        if self.queue[job_id]["status"] == "queued":
            del self.queue[job_id]
        elif self.queue[job_id]["status"] == "running":
            self.queue[job_id] = {"status": "cancelled"}

    def input_folder(self):
        return Path(self.directory) / "input"

    def loader_name(self, file):
        return f"{file['subfolder']}/{file['filename']} [{file['type']}]"

    def output_path(self, file):
        path = Path(self.directory) / file["type"] / file["subfolder"] / file["filename"]
        return path if path.is_file() else None

    def library_index(self):
        if self.library_missing:
            raise FileNotFoundError("templates package is not installed")
        return self.categories

    def library_workflow(self, name):
        if name not in self.workflows:
            raise FileNotFoundError(name)
        return self.workflows[name]

    def library_asset_url(self, filename):
        return f"/templates/{filename}" if filename in self.assets else None

    def find_model(self, directory, name):
        if (directory, name) in self.models:
            return name
        folder = self.model_folder(directory)
        if not folder:
            return None
        if (folder / name).is_file():
            return name
        return next((str(f.relative_to(folder)) for f in folder.rglob("*") if f.name == Path(name).name), None)

    def machine(self):
        if isinstance(self.hardware, Exception):
            raise self.hardware
        return self.hardware

    def model_size(self, directory, name):
        path = self.model_folder(directory) / name
        return path.stat().st_size if path.is_file() else self.model_sizes.get((directory, name))

    def model_folder(self, directory):
        if directory not in ("checkpoints", "vae"):
            return None
        folder = Path(self.directory) / "models" / directory
        folder.mkdir(parents=True, exist_ok=True)
        return folder
