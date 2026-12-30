"""Which templates can be used, and whether their models are installed."""

import hashlib
import json
import logging

from .downloads import download_problem, is_safe_name
from .errors import Refused

log = logging.getLogger("workflow_endpoints")

IMAGE_TYPES = {"webp", "png", "jpg", "jpeg", "gif"}
INACTIVE_MODES = {2, 4}  # muted, bypassed


class LibraryTemplates:
    """Official templates from the installed ComfyUI templates package."""

    def __init__(self, host):
        self._host = host
        self._models_by_template = {}
        self._versions = {}

    def list(self):
        index = self._index()
        templates = []
        for group in index:
            for entry in group["templates"]:
                try:
                    if _is_eligible(entry):
                        templates.append(self._describe(entry, group["title"]))
                except Exception as error:
                    log.warning("Skipping template %a: %a", entry.get("name"), error)
        return templates

    def _index(self):
        try:
            return self._host.library_index()
        except Exception as error:
            log.error("Can't read the ComfyUI templates package: %a", str(error))
            raise Refused(
                503,
                "library_unavailable",
                "The ComfyUI templates package can't be read. Reinstall ComfyUI's requirements, then restart ComfyUI.",
            ) from error

    def usable_among(self, names):
        """Which of these names are templates that can be used."""
        usable = {entry["name"] for group in self._index() for entry in group["templates"] if _is_eligible(entry)}
        return usable & set(names)

    def get(self, name):
        for template in self.list():
            if template["name"] == name:
                return template
        raise Refused(404, "template_not_found", f"There is no usable template named {name}.")

    def workflow(self, name):
        self.get(name)
        return self._host.library_workflow(name)

    def missing_models(self, name):
        """The models to download for a template, as {directory, name, url}."""
        missing = [m for m in self.get(name)["models"] if not m["installed"]]
        problems = [f"{m['directory']}/{m['name']}: {m['problem']}" for m in missing if m["problem"]]
        if problems:
            raise Refused(409, "not_downloadable", " ".join(problems))
        urls = self.model_links(name)
        return [
            {"directory": m["directory"], "name": m["name"], "url": urls[m["directory"], m["name"]]} for m in missing
        ]

    def version(self, name):
        """Changes only when the template's content does."""
        # The package can't change while ComfyUI runs, so each is read once.
        if name not in self._versions:
            content = json.dumps(self._host.library_workflow(name), sort_keys=True)
            self._versions[name] = hashlib.sha256(content.encode()).hexdigest()
        return self._versions[name]

    def _describe(self, entry, category):
        name = entry["name"]
        models = [self._model(*key, url) for key, url in self.model_links(name).items()]
        return {
            "name": name,
            "source": "library",
            "title": entry.get("title") or name,
            "description": entry.get("description") or "",
            "category": category,
            "size_bytes": (entry.get("size") or None) if models else 0,
            "thumbnail": self._thumbnail(entry),
            "state": _state(models),
            "models": models,
        }

    def _model(self, directory, name, url):
        found_as = self._host.find_model(directory, name) if is_safe_name(name) else None
        return {
            "name": name,
            "directory": directory,
            "installed": found_as is not None,
            "found_as": found_as,
            "problem": None if found_as else download_problem(self._host, directory, name, url),
        }

    def model_links(self, name):
        """The link of each model a template needs, by (directory, name)."""
        # The package can't change while ComfyUI runs, so each file is read once.
        if name not in self._models_by_template:
            self._models_by_template[name] = _models_that_run(self._host.library_workflow(name))
        return self._models_by_template[name]

    def _thumbnail(self, entry):
        kind = entry.get("mediaSubtype")
        return self._host.library_asset_url(f"{entry['name']}-1.{kind}") if kind in IMAGE_TYPES else None


def _state(models):
    installed = sum(model["installed"] for model in models)
    if installed == len(models):
        return "ready"
    return "partly_installed" if installed else "not_installed"


def _models_that_run(workflow):
    """The link of each model the workflow loads when it runs, by (directory, filename)."""
    subgraphs = {s["id"]: s for s in workflow.get("definitions", {}).get("subgraphs", [])}
    found = {}
    for node in _active_nodes(workflow["nodes"], subgraphs):
        for model in node.get("properties", {}).get("models") or []:
            found.setdefault((model["directory"], model["name"]), model.get("url"))
    return found


def _active_nodes(nodes, subgraphs):
    for node in nodes:
        if node.get("mode") in INACTIVE_MODES:
            continue
        if node["type"] in subgraphs:
            yield from _active_nodes(subgraphs[node["type"]]["nodes"], subgraphs)
        else:
            yield node


def search(templates, category="", text=""):
    """The templates in a category whose title or name contains the text."""
    text = text.strip().lower()
    return [
        t
        for t in templates
        if (not category or t["category"] == category) and (text in t["title"].lower() or text in t["name"].lower())
    ]


def _is_eligible(entry):
    return (
        entry.get("openSource") is True
        and not entry["name"].startswith("api_")
        and not entry.get("requiresCustomNodes")
    )
