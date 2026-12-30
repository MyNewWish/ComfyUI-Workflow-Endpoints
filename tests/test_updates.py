import json

from aiohttp.test_utils import TestClient, TestServer

from tests.fakes import RouteTestCase, node
from tests.graphs import text_to_image

BASE = "/workflow-endpoints"
ADMIN = f"{BASE}/admin"
API = f"{BASE}/v1"


class EndpointLifeTest(RouteTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.host.add_template("tiny_image")
        await self.expose("tiny_image")

    async def call(self, method, path, body=None):
        response = await self.client.request(method, BASE + path, json=body)
        return response.status, await response.json()

    async def expose(self, name, **changes):
        graph = text_to_image()
        _, body = await self.call("POST", "/admin/suggestions", {"template": name, "graph": graph})
        body = {"template": name, "graph": graph, "mapping": {**body["mapping"], **changes}}
        self.assertEqual((await self.call("POST", "/admin/endpoints", body))[0], 201)

    async def restart(self):
        self.client = TestClient(TestServer(self.start_node()))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def endpoint(self, name="tiny_image"):
        _, body = await self.call("GET", "/admin/endpoints")
        return next((e for e in body["endpoints"] if e["name"] == name), None)

    async def run_job(self, path="templates/tiny_image", **parameters):
        status, job = await self.call("POST", f"/v1/{path}/jobs", parameters)
        return status, job, self.host.runs.get(job.get("id"), (None,))[0]


class UpdateTest(EndpointLifeTest):
    async def change_template(self):
        self.host.workflows["tiny_image"]["nodes"].append(node(5))
        await self.restart()

    def new_graph(self):
        graph = text_to_image()
        graph["4"]["inputs"]["steps"] = 4
        return graph

    async def test_only_new_content_is_an_update(self):
        self.assertEqual((await self.endpoint())["template_state"], "current")
        await self.restart()
        self.assertEqual((await self.endpoint())["template_state"], "current")
        workflow = self.host.workflows["tiny_image"]
        self.host.workflows["tiny_image"] = json.loads(json.dumps(dict(reversed(workflow.items()))))
        await self.restart()
        self.assertEqual((await self.endpoint())["template_state"], "current")

        await self.change_template()

        self.assertEqual((await self.endpoint())["template_state"], "update_available")
        self.assertEqual((await self.run_job())[2]["4"]["inputs"]["steps"], 20)

    async def test_updating_after_review(self):
        before = await self.endpoint()
        await self.change_template()

        status, body = await self.call("POST", "/admin/endpoints/tiny_image/update/suggestion", {"graph": self.new_graph()})

        self.assertEqual(status, 200)
        self.assertEqual([r["param"] for r in body["review"]], ["steps"])
        self.assertIn("inputs", body)
        self.assertEqual((await self.run_job())[2]["4"]["inputs"]["steps"], 20)  # not confirmed yet

        update = {"graph": self.new_graph(), "mapping": body["mapping"]}
        status, updated = await self.call("POST", "/admin/endpoints/tiny_image/update", update)

        self.assertEqual((status, updated["id"], updated["template_state"]), (200, before["id"], "current"))
        self.assertEqual(await self.endpoint(), updated)
        self.assertEqual((await self.run_job())[2]["4"]["inputs"]["steps"], 4)

    async def test_a_refused_update_changes_nothing(self):
        await self.change_template()
        before = await self.endpoint()
        mapping = {**before["mapping"], "outputs": ["404"]}

        status, body = await self.call("POST", "/admin/endpoints/tiny_image/update", {"graph": self.new_graph(), "mapping": mapping})

        self.assertEqual((status, body["code"], body["param"]), (422, "invalid_mapping", "outputs"))
        self.assertEqual(await self.endpoint(), before)
        self.assertEqual((await self.run_job())[2]["4"]["inputs"]["steps"], 20)

    async def test_a_template_that_is_gone(self):
        self.host.categories.clear()
        self.host.workflows.clear()
        await self.restart()

        self.assertEqual((await self.endpoint())["template_state"], "gone")
        self.assertEqual((await self.run_job())[0], 202)
        status, body = await self.call("POST", "/admin/endpoints/tiny_image/update/suggestion", {"graph": self.new_graph()})
        self.assertEqual((status, body["code"]), (404, "template_not_found"))

    async def test_a_library_that_cannot_be_read_says_nothing_about_updates(self):
        self.host.library_missing = True
        await self.restart()

        with self.assertLogs("workflow_endpoints", "ERROR"):
            self.assertEqual((await self.endpoint())["template_state"], "unknown")


class RemoveTest(EndpointLifeTest):
    async def test_a_removed_endpoint_leaves_its_jobs(self):
        _, job, _ = await self.run_job()

        self.assertEqual((await self.call("DELETE", "/admin/endpoints/tiny_image"))[0], 200)

        self.assertIsNone(await self.endpoint())
        self.assertEqual((await self.call("GET", f"/v1/jobs/{job['id']}"))[0], 200)
        self.assertEqual((await self.run_job())[0], 404)
        self.assertEqual((await self.call("DELETE", "/admin/endpoints/tiny_image"))[1]["code"], "endpoint_not_found")
        await self.expose("tiny_image")  # can be exposed again

    async def test_removing_the_default_of_a_task_clears_it(self):
        await self.call("PUT", "/admin/tasks/text-to-image/default", {"endpoint": "tiny_image"})
        await self.call("DELETE", "/admin/endpoints/tiny_image")
        await self.expose("tiny_image")

        self.assertFalse((await self.endpoint())["default"])
        self.assertEqual((await self.run_job("tasks/text-to-image"))[1]["code"], "no_default_endpoint")


class DefaultTest(EndpointLifeTest):
    async def set_default(self, name, task="text-to-image"):
        return await self.call("PUT", f"/admin/tasks/{task}/default", {"endpoint": name})

    async def test_running_a_task(self):
        self.host.add_template("other_image")
        await self.expose("other_image")
        self.assertEqual((await self.set_default("tiny_image"))[0], 200)
        self.assertEqual((await self.set_default("other_image"))[0], 200)

        status, job, _ = await self.run_job("tasks/text-to-image", prompt="a boat")

        self.assertEqual((status, job["template"], job["parameters"]["prompt"]), (202, "other_image", "a boat"))
        self.assertEqual([(await self.endpoint(n))["default"] for n in ("tiny_image", "other_image")], [False, True])
        await self.restart()
        self.assertTrue((await self.endpoint("other_image"))["default"])

    async def test_a_task_without_a_default(self):
        status, body, _ = await self.run_job("tasks/text-to-image")
        self.assertEqual((status, body["code"]), (409, "no_default_endpoint"))
        self.assertIn("text-to-image", body["message"])

        await self.set_default("tiny_image")
        self.assertEqual((await self.set_default(None))[0], 200)
        self.assertEqual((await self.run_job("tasks/text-to-image"))[0], 409)
        status, body, _ = await self.run_job("tasks/cooking")
        self.assertEqual((status, body["code"]), (404, "task_not_found"))

    async def test_an_endpoint_can_only_be_the_default_of_its_own_task(self):
        status, body = await self.set_default("tiny_image", "to-text")
        self.assertEqual((status, body["code"]), (409, "wrong_task"))
        self.assertEqual((await self.set_default("nothing"))[0], 404)
        self.assertEqual((await self.set_default("tiny_image", "cooking"))[0], 404)

    async def test_changing_the_task_of_a_default_clears_it(self):
        await self.set_default("tiny_image")
        mapping = {**(await self.endpoint())["mapping"], "task": "image-to-image"}

        await self.call("PUT", "/admin/endpoints/tiny_image", {"mapping": mapping})

        self.assertFalse((await self.endpoint())["default"])
        self.assertEqual((await self.run_job("tasks/text-to-image"))[0], 409)
