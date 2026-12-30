"""Running endpoints and following the runs."""

import asyncio
import logging
import math
import random
import uuid
from dataclasses import dataclass, field

from .endpoints import describe_errors
from .errors import Refused, explain
from .files import NO_WEB_ADDRESSES, is_web_address, kind_of
from .mapping import (
    REFERENCES,
    SINGLE_REFERENCES,
    apply,
    place,
    public_parameters,
    public_path,
    references,
    refused_parameter,
    unsent_files,
    value_problem,
)
from .store import UNFINISHED, now

log = logging.getLogger("workflow_endpoints")

_CHECK_EVERY = 0.25  # seconds
_KIND_NAMES = {
    "image": "an image",
    "video": "a video",
    "audio": "an audio file",
    "model": "a 3D model",
    None: "another kind of file",
}
_MAX_SEED = 2**31 - 1  # accepted by every node, and exact in JavaScript


@dataclass
class _Run:
    """A job that hasn't ended."""

    status: str = "queued"  # as last saved
    cancelled: bool = False
    ended: asyncio.Event = field(default_factory=asyncio.Event)


class Jobs:
    def __init__(self, host, store, endpoints, files):
        self._host = host
        self._store = store
        self._endpoints = endpoints
        self._files = files
        self._runs = {}  # by job ID
        self._watcher = None
        error = {"code": "comfyui_restarted", "message": "ComfyUI stopped before this job finished."}
        store.update_unfinished_jobs(status="failed", error=error, finished_at=now())

    async def submit(self, endpoint_name, given):
        endpoint = await self._endpoints.get(endpoint_name)
        mapping = endpoint["mapping"]
        graph = endpoint["graph"]
        definitions = self._host.node_definitions({node["class_type"] for node in graph.values()})
        for problem in unsent_files(graph, definitions, mapping):
            raise Refused(409, "endpoint_needs_edit", f"Edit this endpoint first. {problem['message']}", problem["param"])
        values = _values(mapping, given)
        saved = []  # IDs of files that came inside the request
        try:
            sent = {p["name"]: await self._sent(p, given.get(p["name"]), saved) for p in references(mapping)}
            files = {name: [self._host.loader_name(file) for _, file in items] for name, items in sent.items()}
            graph = place(apply(graph, mapping, values), definitions, mapping, files)
            return await self._start(endpoint, graph, {**_public_values(mapping, values), **_public_files(mapping, sent)})
        except BaseException:
            for file_id in saved:
                self._files.remove(file_id)
            raise

    async def _start(self, endpoint, graph, parameters):
        mapping = endpoint["mapping"]
        job = {
            "id": str(uuid.uuid4()),
            "endpoint_id": endpoint["id"],
            "endpoint_name": endpoint["name"],
            "status": "queued",
            "parameters": parameters,
            "output_nodes": mapping["outputs"],
            "outputs": [],
            "texts": [],
            "error": None,
            "created_at": now(),
            "finished_at": None,
            "run_seconds": None,
        }
        _refuse(await self._host.run(job["id"], graph, mapping["outputs"]), graph, mapping)
        try:
            await asyncio.to_thread(self._store.add_job, job)
        except Exception:
            self._host.cancel_job(job["id"])  # nobody could follow it
            raise
        self._follow(job["id"])
        return job

    async def _sent(self, parameter, given, saved):
        """The files sent for a reference, as (what to record, file) pairs."""
        name = parameter["name"]
        if parameter["kind"] in SINGLE_REFERENCES:
            if isinstance(given, list):
                raise Refused(400, "invalid_parameter", f"{name} must be one file, not a list.", name)
            given = [] if given is None else [given]
        given = [] if given is None else given
        if not isinstance(given, list):
            raise Refused(400, "invalid_parameter", f"{name} must be a list.", name)
        least, most = parameter["minimum"] or 0, len(parameter["targets"])
        if len(given) > most:
            raise Refused(400, "invalid_parameter", f"{name} takes at most {_count(most)}.", name)
        if len(given) < least:
            raise Refused(400, "missing_parameter", f"{name} needs at least {_count(least)}.", name)
        found = []
        for number, item in enumerate(given):
            try:
                found.append(await self._file(item, REFERENCES[parameter["kind"]], saved))
            except ValueError as error:
                place = name if parameter["kind"] in SINGLE_REFERENCES else f"{name}[{number}]"
                raise Refused(400, "invalid_parameter", f"{place}: {error}", name) from None
        return found

    async def _file(self, item, accepted, saved):
        """What to record for a file, and the file as ComfyUI describes it. ValueError says why it can't be used."""
        if is_web_address(item) or (isinstance(item, dict) and "url" in item):
            raise ValueError(NO_WEB_ADDRESSES)
        keys = set(item) if isinstance(item, dict) else set()
        if keys == {"data"}:
            file_id = await self._files.save_base64(item["data"])
            saved.append(file_id)
            item, keys = {"file_id": file_id}, {"file_id"}
        if keys == {"file_id"}:
            record, file = item, await asyncio.to_thread(self._files.find, item["file_id"])
            if file is None:
                raise ValueError("There is no uploaded file with this ID.")
            path = self._host.output_path(file)
        elif keys in ({"job_id"}, {"job_id", "output"}):
            record = {"job_id": item["job_id"], "output": item.get("output", 0)}
            try:
                file, path = await self.output(str(record["job_id"]), str(record["output"]))
            except Refused as refusal:
                raise ValueError(refusal.body["message"]) from None
        else:
            raise ValueError("Send an object with file_id, data or job_id.")
        kind = await asyncio.to_thread(kind_of, path)
        if kind != accepted:
            raise ValueError(f"This is {_KIND_NAMES[kind]}, not {_KIND_NAMES[accepted]}.")
        return record, file

    async def get(self, job_id):
        job = await asyncio.to_thread(self._store.job, job_id)
        if job is None:
            raise Refused(404, "job_not_found", f"There is no job {job_id}.")
        return job

    async def wait(self, job_id, seconds):
        """The job once it has ended, or as it is after this many seconds."""
        if job_id in self._runs:
            try:
                await asyncio.wait_for(self._runs[job_id].ended.wait(), seconds)
            except asyncio.TimeoutError:
                pass
        return await self.get(job_id)

    async def cancel(self, job_id):
        """A running job stops at its next step, so it can still be running afterwards."""
        await self.get(job_id)
        if job_id in self._runs:
            self._runs[job_id].cancelled = True
            await self._check(job_id)
        return await self.get(job_id)

    async def output(self, job_id, number):
        """A result file, as ComfyUI describes it, and its path."""
        outputs = (await self.get(job_id))["outputs"]
        if number not in map(str, range(len(outputs))):
            raise Refused(404, "output_not_found", f"This job has no output {number}.")
        file = outputs[int(number)]
        path = self._host.output_path(file)
        if path is None:
            raise Refused(404, "output_missing", f"{file['filename']} is no longer in ComfyUI's folders.")
        return file, path

    def _follow(self, job_id):
        self._runs[job_id] = _Run()
        if self._watcher is None or self._watcher.done():
            self._watcher = asyncio.create_task(self._watch())

    async def _watch(self):
        while self._runs:
            for job_id in list(self._runs):
                try:
                    await self._check(job_id)
                except Exception as error:
                    log.warning("Can't update job %s: %a", job_id, explain(error))  # tried again next time
            await asyncio.sleep(_CHECK_EVERY)

    async def _check(self, job_id):
        """Save what ComfyUI says about a job, if that is new."""
        run = self._runs.get(job_id)
        if run is None:
            return
        if run.cancelled:
            # Repeated until the job ends, because ComfyUI forgets it if the job is just starting.
            self._host.cancel_job(job_id)
        state = self._host.job_state(job_id) or _gone(run)
        status = state["status"]
        if status == run.status:
            return
        changes = {"status": status}
        if status not in UNFINISHED:
            changes["finished_at"] = now()
            changes["run_seconds"] = state.get("seconds")
        if status == "failed":
            changes["error"] = {"code": "run_failed", "message": state["error"]}
        if status == "succeeded":
            changes["outputs"], changes["texts"] = await self._results(job_id, state["outputs"])
        await asyncio.to_thread(self._store.update_job, job_id, **changes)
        run.status = status
        if status not in UNFINISHED:
            self._runs.pop(job_id, None)
            run.ended.set()

    async def _results(self, job_id, results):
        """The files and texts from the endpoint's selected output nodes."""
        nodes = (await self.get(job_id))["output_nodes"]
        selected = [results[n] for n in nodes if n in results]
        return [f for r in selected for f in r["files"]], [t for r in selected for t in r["texts"]]


def _values(mapping, given):
    """A value for each parameter that callers can set, by name, given or default."""
    shared, extra = ({p["name"]: p for p in group} for group in public_parameters(mapping))
    given = dict(given)
    given_extra = given.pop("extra", {}) if extra else {}
    if not isinstance(given_extra, dict):
        raise Refused(400, "invalid_parameter", "extra must be an object.", "extra")
    return {**_checked(shared, given, ""), **_checked(extra, given_extra, "extra.")}


def _public_files(mapping, sent):
    """The files in the shape callers send them, without their data."""
    records = {p["name"]: [record for record, _ in sent[p["name"]]] for p in references(mapping)}
    single = {p["name"] for p in references(mapping) if p["kind"] in SINGLE_REFERENCES}
    return {name: next(iter(items), None) if name in single else items for name, items in records.items()}


def _count(number):
    return f"{number} file" if number == 1 else f"{number} files"


def _checked(parameters, given, prefix):
    for name, value in given.items():
        if name not in parameters:
            known = ", ".join(prefix + n for n in parameters) or "none"
            raise Refused(400, "unknown_parameter", f"There is no parameter {prefix}{name}. Known: {known}.", prefix + name)
        if parameters[name]["kind"] in REFERENCES:
            continue  # checked with the files
        problem = value_problem(parameters[name], value)
        if problem:
            raise Refused(400, "invalid_parameter", f"{prefix}{name} {problem}.", prefix + name)
    values = {name: given.get(name, p["default"]) for name, p in parameters.items() if p["kind"] not in REFERENCES}
    for name, parameter in parameters.items():
        if parameter["kind"] == "seed" and name not in given:
            values[name] = _random_seed(parameter)
    return values


def _random_seed(parameter):
    lowest = parameter["minimum"] if parameter["minimum"] is not None else 0
    highest = parameter["maximum"] if parameter["maximum"] is not None else max(_MAX_SEED, lowest)
    return random.randint(math.ceil(lowest), math.floor(highest))


def _public_values(mapping, values):
    """The values in the shape callers send them."""
    extra = {p["name"] for p in public_parameters(mapping)[1]}
    shared = {name: value for name, value in values.items() if name not in extra}
    return {**shared, "extra": {name: values[name] for name in values if name in extra}} if extra else shared


def _refuse(errors, graph, mapping):
    if not errors:
        return
    refused = refused_parameter(errors, mapping)
    if refused and not refused[0]["hidden"]:
        name = public_path(refused[0])
        raise Refused(400, "invalid_parameter", f"ComfyUI refused {name}. {refused[1]}", name)
    raise Refused(422, "invalid_graph", f"ComfyUI can't run this endpoint. {describe_errors(errors, graph)}")


def _gone(run):
    """What happened to a job that ComfyUI has neither in its queue nor in its history."""
    if run.status == "queued" or run.cancelled:
        return {"status": "cancelled"}
    return {"status": "failed", "error": "ComfyUI's history was cleared before the result was read."}
