"""Which templates can be used, and whether their models are installed."""

import hashlib
import json
import logging

from .downloads import download_problem, is_safe_name
from .errors import Refused

log = logging.getLogger("workflow_endpoints")

IMAGE_TYPES = {"webp", "png", "jpg", "jpeg", "gif"}
INACTIVE_MODES = {2, 4}  # muted, bypassed

PREDEFINED_PREFIX = "predefined_"
RESERVED_PREFIXES = (PREDEFINED_PREFIX, "custom_")  # library templates can't use these


class TemplateSource:
    """What every source of templates does the same way.

    A source has list, usable_among, model_links, version and shipped.
    """

    def __init__(self, host):
        self._host = host

    def get(self, name):
        for template in self.list():
            if template["name"] == name:
                return template
        raise Refused(404, "template_not_found", f"There is no usable template named {name}.")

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

    def _model(self, directory, name, url):
        found_as = self._host.find_model(directory, name) if is_safe_name(name) else None
        return {
            "name": name,
            "directory": directory,
            "installed": found_as is not None,
            "found_as": found_as,
            "problem": None if found_as else download_problem(self._host, directory, name, url),
        }


class Templates:
    """The templates of all sources. The start of a name says which source it belongs to."""

    def __init__(self, library, predefined):
        self._library = library
        self._predefined = predefined

    def _source(self, name):
        return self._predefined if name.startswith(PREDEFINED_PREFIX) else self._library

    def list(self):
        return self._library.list() + self._predefined.list()

    def usable_among(self, names):
        """Which of these names are templates that can be used."""
        usable = set()
        for source in (self._library, self._predefined):
            own = [name for name in names if self._source(name) is source]
            usable |= source.usable_among(own) if own else set()
        return usable

    def get(self, name):
        return self._source(name).get(name)

    def missing_models(self, name):
        return self._source(name).missing_models(name)

    def model_links(self, name):
        """The link of each model a template needs, by (directory, name)."""
        return self._source(name).model_links(name)

    def version(self, name):
        """Changes only when the template's content does."""
        return self._source(name).version(name)

    def shipped(self, name):
        """The graph and mapping that come with a template, or None if the page has to convert it."""
        return self._source(name).shipped(name)


class LibraryTemplates(TemplateSource):
    """Official templates from the installed ComfyUI templates package."""

    def __init__(self, host):
        super().__init__(host)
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
        usable = {entry["name"] for group in self._index() for entry in group["templates"] if _is_eligible(entry)}
        return usable & set(names)

    def workflow(self, name):
        self.get(name)
        return self._host.library_workflow(name)

    def shipped(self, name):
        return None

    def version(self, name):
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
            "state": template_state(models),
            "models": models,
            "missing_nodes": [],  # ComfyUI says so when the page converts the template
            "origin": None,
        }

    def model_links(self, name):
        # The package can't change while ComfyUI runs, so each file is read once.
        if name not in self._models_by_template:
            self._models_by_template[name] = _models_that_run(self._host.library_workflow(name))
        return self._models_by_template[name]

    def _thumbnail(self, entry):
        kind = entry.get("mediaSubtype")
        return self._host.library_asset_url(f"{entry['name']}-1.{kind}") if kind in IMAGE_TYPES else None


def template_state(models):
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


def search(templates, category="", text="", source="", state=""):
    """The templates of a source, a category and a state whose title or name contains the text.

    Those that need nodes ComfyUI doesn't have are in no state, as they can't be used.
    """
    text = text.strip().lower()
    return [
        t
        for t in templates
        if (not category or t["category"] == category)
        and (not source or t["source"] == source)
        and (not state or (t["state"] == state and not t["missing_nodes"]))
        and (text in t["title"].lower() or text in t["name"].lower())
    ]


def _is_eligible(entry):
    return (
        entry.get("openSource") is not False  # older entries don't say; those are listed too
        and not entry["name"].startswith(("api_", *RESERVED_PREFIXES))
        and not entry.get("requiresCustomNodes")
    )
