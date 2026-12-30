"""Running endpoints and following the runs."""

import asyncio
import logging
import random
import uuid
from dataclasses import dataclass, field

from .endpoints import describe_errors
from .errors import Refused, explain
from .mapping import PARAMETERS, apply, is_type
from .store import UNFINISHED, now

log = logging.getLogger("workflow_endpoints")

_CHECK_EVERY = 0.25  # seconds
_MAX_SEED = 2**31 - 1  # accepted by every node, and exact in JavaScript


@dataclass
class _Run:
    """A job that hasn't ended."""

    status: str = "queued"  # as last saved
    cancelled: bool = False
    ended: asyncio.Event = field(default_factory=asyncio.Event)


class Jobs:
    def __init__(self, host, store):
        self._host = host
        self._store = store
        self._runs = {}  # by job ID
        self._watcher = None
        error = {"code": "comfyui_restarted", "message": "ComfyUI stopped before this job finished."}
        store.update_unfinished_jobs(status="failed", error=error, finished_at=now())

    async def submit(self, endpoint_name, given):
        endpoint = await asyncio.to_thread(self._store.endpoint, endpoint_name)
        if endpoint is None:
            raise Refused(404, "endpoint_not_found", f"There is no endpoint named {endpoint_name}.")
        mapping = endpoint["mapping"]
        values = _values(mapping, given)
        graph = apply(endpoint["graph"], mapping, values)
        job = {
            "id": str(uuid.uuid4()),
            "endpoint_id": endpoint["id"],
            "endpoint_name": endpoint["name"],
            "status": "queued",
            "parameters": values,
            "output_nodes": mapping["outputs"],
            "outputs": [],
            "texts": [],
            "error": None,
            "created_at": now(),
            "finished_at": None,
        }
        _refuse(await self._host.run(job["id"], graph, mapping["outputs"]), graph, mapping)
        try:
            await asyncio.to_thread(self._store.add_job, job)
        except Exception:
            self._host.cancel_job(job["id"])  # nobody could follow it
            raise
        self._follow(job["id"])
        return job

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
    """A value for each of the endpoint's parameters."""
    parameters = {p["name"]: p for p in mapping["parameters"]}
    for name, value in given.items():
        if name not in parameters:
            known = ", ".join(parameters) or "none"
            raise Refused(400, "unknown_parameter", f"This endpoint has no parameter {name}. It has: {known}.", name)
        if not is_type(value, PARAMETERS[name]):
            raise Refused(400, "invalid_parameter", f"{name} must be {PARAMETERS[name]}.", name)
    values = {name: given.get(name, p["default"]) for name, p in parameters.items()}
    if "seed" in values and "seed" not in given:
        values["seed"] = random.randint(0, _MAX_SEED)
    return values


def _refuse(errors, graph, mapping):
    if not errors:
        return
    names = {(t["node"], t["input"]): p["name"] for p in mapping["parameters"] for t in p["targets"]}
    for error in errors:
        name = names.get((error["node"], error["input"]))
        if name:
            raise Refused(400, "invalid_parameter", f"ComfyUI refused {name}. {error['message']}", name)
    raise Refused(422, "invalid_graph", f"ComfyUI can't run this endpoint. {describe_errors(errors, graph)}")


def _gone(run):
    """What happened to a job that ComfyUI has neither in its queue nor in its history."""
    if run.status == "queued" or run.cancelled:
        return {"status": "cancelled"}
    return {"status": "failed", "error": "ComfyUI's history was cleared before the result was read."}
