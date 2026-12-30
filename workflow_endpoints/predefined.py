"""Templates that ship with this node, ready to expose.

Each is a file in the predefined folder, named after the template:

  title, description, category: what the page shows
  project: where the workflow comes from
  licence: of the workflow
  credits: who made what it builds on, each with its licence
  models: [{name, directory, url}]
  mapping: checked by hand, in the format mapping.py describes
  graph: in ComfyUI's API format

A file that breaks the rules in find_faults is left out.
"""

import hashlib
import json
import logging
import re
from functools import cached_property
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .catalog import PREDEFINED_PREFIX, TemplateSource, template_state
from .downloads import file_problem, is_safe_name
from .errors import explain
from .requests import GraphNode, Mapping

log = logging.getLogger("workflow_endpoints")

_MODEL_FILE = re.compile(r".+\.(safetensors|sft|ckpt|pt|pt2|pth|pth\.tar|bin|gguf|onnx|pkl|pickle|h5|msgpack)", re.I)
_EMBEDDING = re.compile(r"\bembedding:\S+", re.I)  # a model that a prompt loads
# Drives, network shares, absolute and parent folders, and folders from the environment.
_LOCAL_PATH = re.compile(r"""\b[a-z]:[\\/]|\\\\|\bfile:|%\w+%|\$HOME|\.\.[\\/]|(^|[\s"'(])(~|/[\w.-]+)/""", re.I)

_Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: _Text
    directory: _Text
    url: _Text


class _File(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: _Text
    description: _Text
    category: _Text
    project: _Text
    licence: _Text
    credits: Annotated[list[_Text], Field(min_length=1)]
    models: list[_Model]
    mapping: Mapping
    graph: dict[str, GraphNode]


class PredefinedTemplates(TemplateSource):
    def __init__(self, host, folder):
        super().__init__(host)
        self._folder = folder

    def list(self):
        built_in = self._host.built_in_nodes()
        return [self._describe(name, template, built_in) for name, template in self._templates.items()]

    def usable_among(self, names):
        return set(names) & set(self._templates)

    def model_links(self, name):
        return {(m["directory"], m["name"]): m["url"] for m in self._templates[name]["models"]}

    def version(self, name):
        graph, mapping = (self._templates[name][key] for key in ("graph", "mapping"))
        # A parameter without a step counts as it did before there were steps, or every template would look updated.
        parameters = [{k: v for k, v in p.items() if k != "step" or v is not None} for p in mapping["parameters"]]
        content = json.dumps([graph, {**mapping, "parameters": parameters}], sort_keys=True)
        return hashlib.sha256(content.encode()).hexdigest()

    def shipped(self, name):
        return {key: self._templates[name][key] for key in ("graph", "mapping")}

    @cached_property
    def _templates(self):
        # The files can't change while ComfyUI runs, so each is read once.
        found = {}
        for path in sorted(self._folder.glob("*.json")):
            try:
                found[path.stem] = _read(path)
            except Exception as error:
                log.warning("Skipping predefined template %a: %a", path.stem, explain(error))
        return found

    def _describe(self, name, template, built_in):
        models = [self._model(*key, url) for key, url in self.model_links(name).items()]
        return {
            "name": name,
            "source": "predefined",
            "title": template["title"],
            "description": template["description"],
            "category": template["category"],
            "size_bytes": None if models else 0,
            "thumbnail": None,
            "state": template_state(models),
            "models": models,
            "missing_nodes": sorted({node["class_type"] for node in template["graph"].values()} - built_in),
            "origin": {key: template[key] for key in ("project", "licence", "credits")},
        }


def _read(path):
    template = _File.model_validate_json(path.read_bytes()).model_dump()
    faults = find_faults(path.stem, template)
    if faults:
        raise ValueError(" ".join(faults))
    return template


def find_faults(name, template):
    """Why a template can't ship. Whether its nodes are built in depends on ComfyUI, so that is checked when it is listed."""
    faults = []
    if not re.fullmatch(PREDEFINED_PREFIX + r"[a-z0-9_]+", name):
        faults.append(f"The file name must be {PREDEFINED_PREFIX} and then lowercase letters, digits or _.")
    listed = {model["name"] for model in template["models"]}
    for model in template["models"]:
        problem = file_problem(model["name"], model["url"])
        if problem or not is_safe_name(model["name"]):
            faults.append(f"{model['name']} must be the plain name of a .safetensors file on Hugging Face. {problem or ''}")
        if "/" in model["directory"]:
            faults.append(f"{model['directory']} is not the name of a model folder, such as checkpoints.")
    values = [value for node in template["graph"].values() for value in _texts(node["inputs"])]
    files = {value for value in values if _MODEL_FILE.fullmatch(value)}
    faults += [f"{file} is not in the model list." for file in sorted(files - listed)]
    faults += [f"{match[0]} is not in the model list." for value in values for match in _EMBEDDING.finditer(value)]
    faults += [f"No node loads {file}." for file in sorted(listed - files)]
    faults += _misplaced(template["graph"], template["mapping"])
    faults += [f"{value[:60]} contains a local path." for value in _texts(template) if _LOCAL_PATH.search(value)]
    return faults


def _misplaced(graph, mapping):
    """What the mapping names that isn't in the graph. The rest is checked when ComfyUI's definitions are at hand."""
    for parameter in mapping["parameters"]:
        for target in parameter["targets"]:
            if target["node"] not in graph or target["input"] not in graph[target["node"]]["inputs"]:
                yield f"{parameter['name']} writes to {target['node']}.{target['input']}, which is not in the graph."
    for node_id in mapping["outputs"]:
        if node_id not in graph:
            yield f"Output {node_id} is not in the graph."


def _texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _texts(item)
