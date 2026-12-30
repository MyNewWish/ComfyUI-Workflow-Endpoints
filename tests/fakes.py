"""Test doubles for the parts of ComfyUI the node depends on.

Everything here is made up. No official template is used, because they change
all the time.
"""


def model(name, directory="checkpoints"):
    return {"name": name, "directory": directory, "url": f"https://huggingface.co/x/y/resolve/main/{name}"}


def node(node_id, node_type="Loader", models=(), mode=0):
    return {"id": node_id, "type": node_type, "mode": mode, "properties": {"models": list(models)}}


def workflow(*nodes, subgraphs=()):
    return {"nodes": list(nodes), "definitions": {"subgraphs": list(subgraphs)}}


class FakeHost:
    """A ComfyUI with a scripted template library and model folders."""

    def __init__(self):
        self.categories = []
        self.workflows = {}
        self.assets = set()
        self.models = set()
        self.library_missing = False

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

    def library_index(self):
        if self.library_missing:
            raise FileNotFoundError("templates package is not installed")
        return self.categories

    def library_workflow(self, name):
        if name not in self.workflows:
            raise FileNotFoundError(name)
        return self.workflows[name]

    def library_has_asset(self, filename):
        return filename in self.assets

    def has_model(self, directory, name):
        return (directory, name) in self.models
