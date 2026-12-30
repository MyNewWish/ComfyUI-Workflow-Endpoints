import asyncio
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from tests.fakes import RouteTestCase
from tests.graphs import node, text_to_image

API = "/workflow-endpoints/v1"


def result(*files, texts=()):
    return {"files": list(files), "texts": list(texts)}


class JobsTest(RouteTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.host.add_template("tiny_image")
        graph = text_to_image()
        graph["7"] = node("MadeUpPeek", images=["5", 0])
        admin = "/workflow-endpoints/admin"
        response = await self.client.post(f"{admin}/suggestions", json={"template": "tiny_image", "graph": graph})
        mapping = (await response.json())["mapping"]
        self.assertEqual(mapping["outputs"], ["6"])
        response = await self.client.post(
            f"{admin}/endpoints", json={"template": "tiny_image", "graph": graph, "mapping": mapping}
        )
        self.assertEqual(response.status, 201)

    async def submit(self, parameters=None, query="", name="tiny_image"):
        response = await self.client.post(f"{API}/templates/{name}/jobs{query}", json=parameters or {})
        return response.status, await response.json()

    async def job(self, job_id, client=None):
        response = await (client or self.client).get(f"{API}/jobs/{job_id}")
        return await response.json()

    async def until(self, job_id, status):
        for _ in range(300):
            job = await self.job(job_id)
            if job["status"] == status:
                return job
            await asyncio.sleep(0.01)
        self.fail(f"The job is {job}")

    def finish(self, job_id, outputs):
        self.host.queue[job_id] = {"status": "succeeded", "outputs": outputs}

    def save(self, name, content=b"picture", kind="output"):
        folder = Path(self.host.directory) / kind / "sub"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)
        return {"filename": name, "subfolder": "sub", "type": kind}

    async def test_submitting_returns_a_job_at_once(self):
        status, job = await self.submit({"prompt": "a blue bird", "seed": 5})

        self.assertEqual(status, 202)
        self.assertEqual((job["status"], job["template"]), ("queued", "tiny_image"))
        self.assertEqual(
            job["parameters"],
            {"prompt": "a blue bird", "negative_prompt": "blurry", "width": 640, "height": 480, "seed": 5, "steps": 20, "cfg": 4.5},
        )
        graph, outputs = self.host.runs[job["id"]]
        self.assertEqual(graph["1"]["inputs"]["text"], "a blue bird")
        self.assertEqual(graph["2"]["inputs"]["text"], "blurry")
        self.assertEqual(graph["4"]["inputs"]["seed"], 5)
        self.assertEqual(outputs, ["6"])

    async def test_an_empty_body_uses_the_defaults(self):
        response = await self.client.post(f"{API}/templates/tiny_image/jobs")

        self.assertEqual(response.status, 202)
        self.assertEqual((await response.json())["parameters"]["prompt"], "a red fox")

    async def test_a_seed_that_is_left_out_is_random_and_returned(self):
        jobs = [(await self.submit())[1] for _ in range(3)]

        seeds = [job["parameters"]["seed"] for job in jobs]
        self.assertEqual(len(set(seeds)), 3)
        self.assertEqual(seeds, [self.host.runs[job["id"]][0]["4"]["inputs"]["seed"] for job in jobs])

    async def test_a_job_is_followed_to_its_results(self):
        _, job = await self.submit()
        self.host.queue[job["id"]] = {"status": "running"}
        await self.until(job["id"], "running")

        self.finish(
            job["id"],
            {"6": result(self.save("a.png"), self.save("b.png", b"other")), "7": result(self.save("peek.png"))},
        )
        done = await self.until(job["id"], "succeeded")

        self.assertEqual([(o["filename"], o["content_type"]) for o in done["outputs"]], [("a.png", "image/png"), ("b.png", "image/png")])
        self.assertTrue(done["finished_at"])
        self.assertIsNone(done["error"])
        response = await self.client.get(done["outputs"][1]["url"])
        self.assertEqual((response.status, await response.read()), (200, b"other"))
        self.assertIn("b.png", response.headers["Content-Disposition"])

    async def test_only_listed_files_can_be_downloaded(self):
        _, job = await self.submit()
        self.finish(job["id"], {"6": result(self.save("a.png"), {**self.save("x.png"), "filename": "gone.png"})})
        await self.until(job["id"], "succeeded")

        for number, code in (("1", "output_missing"), ("2", "output_not_found"), ("-1", "output_not_found"), ("x", "output_not_found")):
            response = await self.client.get(f"{API}/jobs/{job['id']}/outputs/{number}")
            self.assertEqual((response.status, (await response.json())["code"]), (404, code))

    async def test_text_results_are_returned(self):
        _, job = await self.submit()
        self.finish(job["id"], {"6": result(texts=["a story"])})

        self.assertEqual((await self.until(job["id"], "succeeded"))["texts"], ["a story"])

    async def test_waiting_returns_as_soon_as_the_job_ends(self):
        async def finish_soon():
            while not self.host.runs:
                await asyncio.sleep(0.01)
            self.finish(next(iter(self.host.runs)), {})

        (status, job), _ = await asyncio.wait_for(asyncio.gather(self.submit(query="?wait=30"), finish_soon()), 5)

        self.assertEqual((status, job["status"]), (200, "succeeded"))

    async def test_waiting_ends_with_the_current_state(self):
        status, job = await self.submit(query="?wait=0.2")

        self.assertEqual((status, job["status"]), (202, "queued"))

    async def test_a_wait_that_is_not_a_time_is_refused(self):
        for wait in ("soon", "-1", "nan", "301"):
            status, body = await self.submit(query=f"?wait={wait}")
            self.assertEqual((status, body["code"], body["param"]), (400, "invalid_request", "wait"))
        self.assertEqual(self.host.runs, {})

    async def test_cancelling_a_queued_job_leaves_the_others(self):
        _, first = await self.submit()
        _, second = await self.submit()

        response = await self.client.post(f"{API}/jobs/{first['id']}/cancel")

        self.assertEqual(response.status, 200)
        await self.until(first["id"], "cancelled")
        self.assertEqual((await self.job(second["id"]))["status"], "queued")

    async def test_cancelling_a_running_job(self):
        _, job = await self.submit()
        self.host.queue[job["id"]] = {"status": "running"}

        await self.client.post(f"{API}/jobs/{job['id']}/cancel")

        await self.until(job["id"], "cancelled")

    async def test_a_cancel_that_comfyui_misses_is_repeated(self):
        _, job = await self.submit()
        self.host.queue[job["id"]] = {"status": "running"}
        cancel, calls = self.host.cancel_job, []

        def miss_the_first(job_id):
            calls.append(job_id)
            if len(calls) > 1:
                cancel(job_id)

        self.host.cancel_job = miss_the_first
        await self.client.post(f"{API}/jobs/{job['id']}/cancel")

        await self.until(job["id"], "cancelled")

    async def test_cancelling_a_finished_job_changes_nothing(self):
        _, job = await self.submit()
        self.finish(job["id"], {})
        await self.until(job["id"], "succeeded")

        response = await self.client.post(f"{API}/jobs/{job['id']}/cancel")

        self.assertEqual((response.status, (await response.json())["status"]), (200, "succeeded"))

    async def test_a_job_removed_from_the_queue_in_comfyui_is_cancelled(self):
        _, job = await self.submit()

        del self.host.queue[job["id"]]

        await self.until(job["id"], "cancelled")

    async def test_a_failed_run_says_why(self):
        _, job = await self.submit()
        self.host.queue[job["id"]] = {"status": "failed", "error": "MadeUpSampler (node 4): out of memory"}

        failed = await self.until(job["id"], "failed")

        self.assertEqual(failed["error"], {"code": "run_failed", "message": "MadeUpSampler (node 4): out of memory"})

    async def test_bad_parameters_are_refused_by_name(self):
        cases = [
            ({"colour": "red"}, "unknown_parameter", "colour"),
            ({"width": "wide"}, "invalid_parameter", "width"),
            ({"width": 5.5}, "invalid_parameter", "width"),
            ({"steps": True}, "invalid_parameter", "steps"),
            ({"prompt": None}, "invalid_parameter", "prompt"),
        ]
        for parameters, code, param in cases:
            status, body = await self.submit(parameters)
            self.assertEqual((status, body["code"], body["param"]), (400, code, param))
            self.assertTrue(body["message"])
        self.assertEqual(self.host.runs, {})

    async def test_a_value_comfyui_refuses_names_the_parameter(self):
        self.host.errors = [{"node": "3", "input": "width", "type": "value_bigger_than_max", "message": "Value is too big"}]

        status, body = await self.submit({"width": 99999})

        self.assertEqual((status, body["code"], body["param"]), (400, "invalid_parameter", "width"))
        self.assertIn("Value is too big", body["message"])

    async def test_a_graph_that_no_longer_runs_is_refused(self):
        self.host.errors = [{"node": "9", "input": "file", "type": "value_not_in_list", "message": "Value not in list"}]

        status, body = await self.submit()

        self.assertEqual((status, body["code"]), (422, "invalid_graph"))
        self.assertIn("MadeUpLoader (node 9): Value not in list", body["message"])

    async def test_malformed_bodies_are_refused(self):
        for data in ("[]", "nonsense", '{"cfg": NaN}', '{"cfg": 1e999}', b"\xff"):
            response = await self.client.post(f"{API}/templates/tiny_image/jobs", data=data)
            self.assertEqual(response.status, 400, data)
            self.assertIn("message", await response.json())

    async def test_unknown_endpoints_and_jobs(self):
        self.assertEqual((await self.submit(name="nothing"))[1]["code"], "endpoint_not_found")
        for method, path in (("GET", ""), ("POST", "/cancel"), ("GET", "/outputs/0")):
            response = await self.client.request(method, f"{API}/jobs/nothing{path}")
            self.assertEqual((response.status, (await response.json())["code"]), (404, "job_not_found"))

    async def test_every_error_has_the_same_shape(self):
        for method, path, status in (
            ("GET", "/nothing", 404),
            ("DELETE", "/jobs/x", 404),
            ("GET", "/templates/tiny_image/jobs", 404),
        ):
            response = await self.client.request(method, API + path)
            self.assertEqual((response.status, (await response.json())["code"]), (status, "not_found"))

        response = await self.client.post(f"{API}/templates/tiny_image/jobs", data=b" " * 2_000_000)
        self.assertEqual((response.status, (await response.json())["code"]), (413, "request_refused"))

    async def test_an_unexpected_error_has_the_same_shape(self):
        async def run(*_):
            raise RuntimeError("caf\u00e9")

        self.host.run = run

        with self.assertLogs("workflow_endpoints") as logs:
            status, body = await self.submit()

        self.assertTrue(logs.output[0].isascii())
        self.assertEqual((status, body["code"]), (500, "internal_error"))

    async def test_jobs_are_kept_and_unfinished_ones_fail_after_a_restart(self):
        _, finished = await self.submit()
        self.finish(finished["id"], {"6": result(self.save("a.png"))})
        done = await self.until(finished["id"], "succeeded")
        _, unfinished = await self.submit()

        async with TestClient(TestServer(self.start_node())) as restarted:
            self.assertEqual(await self.job(finished["id"], restarted), done)
            lost = await self.job(unfinished["id"], restarted)

        self.assertEqual((lost["status"], lost["error"]["code"]), ("failed", "comfyui_restarted"))
        self.assertTrue(lost["finished_at"])
