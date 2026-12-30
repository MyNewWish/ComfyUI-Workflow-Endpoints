"""Which templates can be used, and whether their models are installed."""

import logging

log = logging.getLogger("workflow_endpoints")

IMAGE_TYPES = {"webp", "png", "jpg", "jpeg", "gif"}
INACTIVE_MODES = {2, 4}  # muted, bypassed


class LibraryUnavailable(Exception):
    """The ComfyUI templates package can't be read."""


class LibraryTemplates:
    """Official templates from the installed ComfyUI templates package."""

    def __init__(self, host):
        self._host = host
        self._models_by_template = {}

    def list(self):
        try:
            index = self._host.library_index()
        except Exception as error:
            raise LibraryUnavailable(str(error)) from error
        templates = []
        for group in index:
            for entry in group["templates"]:
                try:
                    if _is_eligible(entry):
                        templates.append(self._describe(entry, group["title"]))
                except Exception as error:
                    log.warning("Skipping template %a: %a", entry.get("name"), error)
        return templates

    def _describe(self, entry, category):
        name = entry["name"]
        models = [
            {"name": filename, "directory": directory, "installed": self._host.has_model(directory, filename)}
            for directory, filename in self._required_models(name)
        ]
        return {
            "name": name,
            "source": "library",
            "title": entry.get("title") or name,
            "description": entry.get("description") or "",
            "category": category,
            "size_bytes": entry.get("size") or None,
            "thumbnail": self._thumbnail(entry),
            "state": _state(models),
            "models": models,
        }

    def _required_models(self, name):
        # The package can't change while ComfyUI runs, so each file is read once.
        if name not in self._models_by_template:
            self._models_by_template[name] = _required_models(self._host.library_workflow(name))
        return self._models_by_template[name]

    def _thumbnail(self, entry):
        kind = entry.get("mediaSubtype")
        filename = f"{entry['name']}-1.{kind}"
        if kind in IMAGE_TYPES and self._host.library_has_asset(filename):
            return f"/templates/{filename}"
        return None


def _state(models):
    installed = sum(model["installed"] for model in models)
    if installed == len(models):
        return "ready"
    return "partly_installed" if installed else "not_installed"


def _required_models(workflow):
    """The (directory, filename) of each model the workflow loads when it runs."""
    subgraphs = {s["id"]: s for s in workflow.get("definitions", {}).get("subgraphs", [])}
    found = {}
    for node in _active_nodes(workflow["nodes"], subgraphs):
        for model in node.get("properties", {}).get("models") or []:
            found[model["directory"], model["name"]] = None
    return list(found)


def _active_nodes(nodes, subgraphs):
    for node in nodes:
        if node.get("mode") in INACTIVE_MODES:
            continue
        if node["type"] in subgraphs:
            yield from _active_nodes(subgraphs[node["type"]]["nodes"], subgraphs)
        else:
            yield node


def _is_eligible(entry):
    return (
        entry.get("openSource") is True
        and not entry["name"].startswith("api_")
        and not entry.get("requiresCustomNodes")
    )
