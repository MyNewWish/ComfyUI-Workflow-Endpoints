import json

from aiohttp.test_utils import TestClient, TestServer

from tests.fakes import RouteTestCase, model, node
from tests.graphs import node as graph_node
from tests.graphs import text_to_image

ADMIN = "/workflow-endpoints/admin"


class EndpointsTest(RouteTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.host.add_template("tiny_image")

    async def post(self, path, body, client=None):
        response = await (client or self.client).post(ADMIN + path, json=body)
        return response.status, await response.json()

    async def suggestion(self, graph=None, template="tiny_image"):
        return await self.post("/suggestions", {"template": template, "graph": graph or text_to_image()})

    async def expose(self, template="tiny_image", graph=None, **changes):
        graph = graph or text_to_image()
        _, body = await self.suggestion(graph, template)
        mapping = {**body.get("mapping", {"task": "text-to-image", "parameters": [], "outputs": ["6"]}), **changes}
        return await self.post("/endpoints", {"template": template, "graph": graph, "mapping": mapping})

    async def endpoints(self, client=None):
        response = await (client or self.client).get(ADMIN + "/endpoints")
        return (await response.json())["endpoints"]

    async def test_gives_the_page_a_workflow_to_convert(self):
        response = await self.client.get(ADMIN + "/templates/tiny_image/workflow")

        self.assertEqual(await response.json(), self.host.workflows["tiny_image"])

    async def test_a_template_that_is_not_listed_has_no_workflow(self):
        self.host.add_template("closed", openSource=False)

        for name in ("closed", "missing"):
            response = await self.client.get(f"{ADMIN}/templates/{name}/workflow")
            self.assertEqual(response.status, 404)
            self.assertEqual((await response.json())["code"], "template_not_found")

    async def test_suggests_a_mapping_without_saving_anything(self):
        status, body = await self.suggestion()

        self.assertEqual(status, 200)
        self.assertEqual(body["mapping"]["task"], "text-to-image")
        self.assertIn("image-to-video", body["tasks"])
        self.assertEqual(body["mapping"]["parameters"][0]["default"], "a red fox")
        self.assertEqual(await self.endpoints(), [])

    async def test_a_confirmed_mapping_becomes_an_endpoint(self):
        status, created = await self.expose()

        self.assertEqual(status, 201)
        self.assertEqual(await self.endpoints(), [created])
        self.assertEqual(created["name"], "tiny_image")
        self.assertEqual(created["source"], "library")
        self.assertEqual(created["mapping"]["outputs"], ["6"])
        self.assertTrue(created["id"])
        self.assertTrue(created["template_version"])

    async def test_endpoints_survive_a_restart(self):
        _, created = await self.expose()

        async with TestClient(TestServer(self.start_node())) as restarted:
            self.assertEqual(await self.endpoints(restarted), [created])

    async def test_the_template_list_shows_what_is_exposed(self):
        self.host.add_template("other")
        await self.expose()

        response = await self.client.get(ADMIN + "/templates")
        exposed = {t["name"]: t["exposed"] for t in (await response.json())["templates"]}

        self.assertEqual(exposed, {"tiny_image": True, "other": False})

    async def test_a_template_can_be_exposed_once(self):
        await self.expose()

        status, body = await self.expose()

        self.assertEqual((status, body["code"]), (409, "already_exposed"))
        self.assertEqual(len(await self.endpoints()), 1)

    async def test_names_reserved_for_other_sources_are_refused(self):
        for name in ("custom_thing", "predefined_thing"):
            self.host.add_template(name)
            status, body = await self.expose(name)
            self.assertEqual((status, body["code"]), (404, "template_not_found"))

    async def test_missing_models_are_listed(self):
        self.host.add_template("needs_model", node(1, models=[model("a.safetensors"), model("b.safetensors", "vae")]))
        self.host.models.add(("vae", "b.safetensors"))

        for status, body in (await self.suggestion(template="needs_model"), await self.expose("needs_model")):
            self.assertEqual((status, body["code"]), (409, "models_missing"))
            self.assertIn("checkpoints/a.safetensors", body["message"])
            self.assertNotIn("b.safetensors", body["message"])

    async def test_a_model_kept_in_a_subfolder_is_loaded_from_there(self):
        self.host.add_template("tidy", node(1, models=[model("a.safetensors")]))
        self.host.find_model = lambda directory, name: "SDXL/a.safetensors"
        graph = text_to_image()
        graph["70"] = graph_node("MadeUpModel", file="a.safetensors")
        graph["1"]["inputs"]["text"] = "a.safetensors"  # not a model, so it stays

        await self.expose("tidy", graph)

        checked = self.host.checked[-1]
        self.assertEqual(checked["70"]["inputs"]["file"], "SDXL/a.safetensors")
        self.assertEqual(checked["1"]["inputs"]["text"], "a.safetensors")

    async def test_a_graph_comfyui_rejects_is_refused_with_its_reason(self):
        self.host.errors = [
            {"node": "6", "input": "images", "type": "required_input_missing", "message": "Required input is missing: images"}
        ]

        for status, body in (await self.suggestion(), await self.expose()):
            self.assertEqual((status, body["code"]), (422, "invalid_graph"))
            self.assertIn("SaveMadeUpImage (node 6): Required input is missing: images", body["message"])

    async def test_a_missing_sample_file_is_not_a_problem(self):
        graph = text_to_image()
        graph["60"] = graph_node("MadeUpPhoto", image="sample.png")
        self.host.errors = [
            {"node": "60", "input": "image", "type": "custom_validation_failed", "message": "Invalid image file: sample.png"}
        ]

        self.assertEqual((await self.suggestion(graph))[0], 200)

    async def test_other_errors_count_even_beside_a_missing_sample_file(self):
        graph = text_to_image()
        graph["60"] = graph_node("MadeUpPhoto", image="sample.png")
        self.host.errors = [
            {"node": "60", "input": "image", "type": "custom_validation_failed", "message": "Invalid image file: sample.png"},
            {"node": None, "input": None, "type": "prompt_no_outputs", "message": "Prompt has no outputs"},
        ]

        status, body = await self.suggestion(graph)

        self.assertEqual(status, 422)
        self.assertIn("Prompt has no outputs", body["message"])
        self.assertNotIn("sample.png", body["message"])

    async def test_a_bad_mapping_is_refused_and_names_the_parameter(self):
        bad = {"name": "seed", "kind": "seed", "default": 1, "targets": [{"node": "404", "input": "seed"}]}

        status, body = await self.expose(parameters=[bad])

        self.assertEqual((status, body["code"], body["param"]), (422, "invalid_mapping", "seed"))
        self.assertEqual(body["message"], "seed: Node 404 is not in the graph.")
        self.assertEqual(await self.endpoints(), [])

    async def test_defaults_that_are_not_plain_values_are_refused(self):
        for value in ("true", "NaN", "1e999", "null", "[1]"):
            parameter = '{"name": "cfg", "kind": "cfg", "default": %s, "targets": [{"node": "4", "input": "cfg"}]}' % value
            mapping = '{"task": "text-to-image", "outputs": ["6"], "parameters": [%s]}' % parameter
            body = '{"template": "tiny_image", "graph": %s, "mapping": %s}' % (json.dumps(text_to_image()), mapping)
            response = await self.client.post(ADMIN + "/endpoints", data=body)
            self.assertIn(response.status, (400, 422), value)
        self.assertEqual(await self.endpoints(), [])

    async def edit(self, name="tiny_image", **changes):
        response = await self.client.get(f"{ADMIN}/endpoints/{name}")
        mapping = {**(await response.json())["mapping"], **changes}
        response = await self.client.put(f"{ADMIN}/endpoints/{name}", json={"mapping": mapping})
        return response.status, await response.json()

    async def test_everything_that_can_be_mapped_is_offered(self):
        await self.expose()
        _, suggested = await self.suggestion()
        response = await self.client.get(f"{ADMIN}/endpoints/tiny_image")
        saved = await response.json()

        for body in (suggested, saved):
            self.assertEqual(body["outputs"], [{"node": "6", "title": "SaveMadeUpImage"}])
            self.assertIn(
                {"node": "4", "title": "MadeUpSampler", "input": "steps", "type": "integer", "value": 20}, body["inputs"]
            )
            self.assertEqual(body["kinds"][0], {"name": "prompt", "type": "string"})
            self.assertIn("image-to-video", body["tasks"])

    async def test_a_mapping_can_be_edited(self):
        _, created = await self.expose()
        words = {"name": "words", "kind": "prompt", "default": "a cat", "targets": [{"node": "1", "input": "text"}]}

        status, edited = await self.edit(task="image-to-image", parameters=[words])

        self.assertEqual((status, edited["id"]), (200, created["id"]))
        self.assertEqual(await self.endpoints(), [edited])
        self.assertEqual(edited["mapping"]["task"], "image-to-image")
        self.assertEqual([(p["name"], p["type"]) for p in edited["mapping"]["parameters"]], [("words", "string")])

    async def test_a_refused_edit_changes_nothing(self):
        _, created = await self.expose()

        status, body = await self.edit(outputs=["5"])

        self.assertEqual((status, body["code"], body["param"]), (422, "invalid_mapping", "outputs"))
        self.assertEqual(await self.endpoints(), [created])

    async def test_a_default_that_comfyui_refuses_is_reported_before_saving(self):
        await self.expose()

        def too_wide(graph):
            wide = graph["3"]["inputs"]["width"] > 1000
            return [{"node": "3", "input": "width", "type": "value_bigger_than_max", "message": "Too wide"}] if wide else []

        self.host.check = too_wide
        width = {"name": "width", "kind": "width", "default": 2000, "targets": [{"node": "3", "input": "width"}]}

        status, body = await self.edit(parameters=[width])

        self.assertEqual((status, body["code"], body["param"]), (422, "invalid_mapping", "width"))
        self.assertIn("Too wide", body["message"])

    async def test_editing_an_endpoint_that_does_not_exist(self):
        for method in ("GET", "PUT"):
            body = {"mapping": {"task": "to-text", "parameters": [], "outputs": []}}
            response = await self.client.request(method, f"{ADMIN}/endpoints/nothing", json=body)
            self.assertEqual((response.status, (await response.json())["code"]), (404, "endpoint_not_found"))

    async def test_malformed_requests_are_refused(self):
        for body in ({}, [], {"template": "tiny_image", "graph": {"1": {}}, "mapping": {}}, {"template": "tiny_image", "graph": "x"}):
            for path in ("/suggestions", "/endpoints"):
                status, answer = await self.post(path, body)
                self.assertEqual((status, answer["code"]), (400, "invalid_request"))

        response = await self.client.post(ADMIN + "/endpoints", data="not json")
        self.assertEqual(response.status, 400)
