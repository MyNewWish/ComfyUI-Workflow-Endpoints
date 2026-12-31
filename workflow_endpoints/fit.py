"""Whether templates suit the user's machine.

ComfyUI loads models in turn and can move parts of them to RAM, so the largest
single model file decides. gpu_rules.json holds known exceptions, tried in
order before the estimate. Each is an object with:

  level: fits, slow or blocked
  reason: a sentence for the user
  template, model, gpu: patterns such as "*_int8*". All that are given must
    match. gpu is matched with the name of the GPU, or "none".
"""

import asyncio
import json
import logging
from fnmatch import fnmatch
from pathlib import Path

from .downloads import format_size, look_up_sizes
from .errors import Refused, explain

log = logging.getLogger("workflow_endpoints")

RULES = json.loads((Path(__file__).parent / "gpu_rules.json").read_text(encoding="utf-8"))

_FITS = 0.85  # of VRAM
_SLOW = 0.6  # of RAM, on top of all VRAM


class Fit:
    def __init__(self, host, templates, store, hugging_face):
        self._host = host
        self._templates = templates
        self._store = store
        self._hugging_face = hugging_face
        self._looking_up = asyncio.Lock()

    def describe(self, templates):
        """The fit of each template, by name. Reads files, so call it in a thread."""
        machine, sizes = self._machine(), self._store.sizes()
        allowed, runs = self._store.overrides(), self._store.latest_runs()
        return {
            t["name"]: self._describe(t, machine, sizes, t["name"] in allowed, runs.get(t["name"])) for t in templates
        }

    async def ask_hugging_face(self, templates):
        """Ask for the sizes of missing models that aren't known yet, and for access to their repositories.

        Returns how many new sizes there are, and how many repositories need a licence.
        """
        async with self._looking_up:
            known = await asyncio.to_thread(self._store.sizes)
            links = {
                url: None
                for t in templates
                for (directory, name), url in self._templates.model_links(t["name"]).items()
                for m in t["models"]
                if (m["directory"], m["name"]) == (directory, name) and not m["installed"] and not m["problem"]
            }
            wanted = dict.fromkeys([url for url in links if url not in known] + self._hugging_face.unsure_about(links))
            sizes = await look_up_sizes(self._hugging_face, list(wanted)) if wanted else {}
            found = {url: size for url, size in sizes.items() if url not in known}
            if found:
                await asyncio.to_thread(self._store.save_sizes, found)
            return {"found": len(found), "locked": len(self._hugging_face.licence_pages(links))}

    async def check(self, template):
        """Refuses a template that is too large for the machine, unless the user has allowed it."""
        await self.ask_hugging_face([template])
        fit = (await asyncio.to_thread(self.describe, [template]))[template["name"]]
        if fit["level"] == "blocked" and not fit["overridden"]:
            advice = "If you think it will work, allow it on the Templates tab."
            raise Refused(409, "blocked_for_gpu", f"{fit['reason']} {advice}")

    def _machine(self):
        try:
            return self._host.machine()
        except Exception as error:
            log.warning("Can't read the GPU's details: %a", explain(error))
            return None

    def _describe(self, template, machine, sizes, overridden, run):
        links = self._templates.model_links(template["name"])
        found = {(m["directory"], m["name"]): self._size(m, links, sizes) for m in template["models"]}
        known = {key: size for key, size in found.items() if size}
        largest = max(known, key=known.get, default=None)
        fit = {
            "largest": {"name": largest[1], "bytes": known[largest]} if largest else None,
            "total_bytes": sum(known.values()) if len(known) == len(found) else None,
            "fits_up_to": int(machine["vram_bytes"] * _FITS) if machine else None,
            "slow_up_to": int(machine["vram_bytes"] + machine["ram_bytes"] * _SLOW) if machine else None,
            "machine": machine,
            "overridden": overridden,
            "run_seconds": None,
        }
        if run and run["template_version"] == self._templates.version(template["name"]):
            return {**fit, "level": "works", "reason": "It has run on this computer.", "run_seconds": run["run_seconds"]}
        level, reason = _rule(template, machine) or _estimate(fit, [name for directory, name in found if (directory, name) not in known])
        return {**fit, "level": level, "reason": reason}

    def _size(self, model, links, sizes):
        if model["installed"]:
            return self._host.model_size(model["directory"], model["found_as"])
        return sizes.get(links[model["directory"], model["name"]])


def _rule(template, machine):
    gpu = (machine["gpu"] or "none") if machine else ""
    for rule in RULES:
        if (
            fnmatch(template["name"], rule.get("template", "*"))
            and fnmatch(gpu, rule.get("gpu", "*"))
            and ("model" not in rule or any(fnmatch(m["name"], rule["model"]) for m in template["models"]))
        ):
            return rule["level"], rule["reason"]
    return None


def _estimate(fit, unknown):
    """The level and the reason for it."""
    machine, largest = fit["machine"], fit["largest"]
    if not largest and not unknown:
        return "fits", "It needs no models."
    if machine is None:
        return "unknown", "ComfyUI couldn't say how much memory this computer has."
    if largest and largest["bytes"] > fit["slow_up_to"]:
        size, limit = format_size(largest["bytes"]), format_size(fit["slow_up_to"])
        return "blocked", f"{largest['name']} is {size}, and this computer can handle models up to about {limit}."
    if unknown:
        return "unknown", f"The size of {unknown[0]} is unknown, so it may not fit your GPU."
    if machine["gpu"] is None:
        return "slow", "ComfyUI found no GPU, so everything runs on the processor."
    if largest["bytes"] > fit["fits_up_to"]:
        return (
            "slow",
            "The largest model is bigger than 85% of your GPU's memory, so ComfyUI moves parts of it to and from RAM.",
        )
    return "fits", "The largest model fits in your GPU's memory."
