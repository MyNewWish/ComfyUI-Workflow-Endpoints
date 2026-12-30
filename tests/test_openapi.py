from tests.graphs import node, text_to_image, with_references
from tests.test_updates import BASE, EndpointLifeTest


def references_in(value):
    if isinstance(value, dict):
        if isinstance(value.get("$ref"), str):
            yield value["$ref"]
        for item in value.values():
            yield from references_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from references_in(item)


class OpenApiTest(EndpointLifeTest):
    async def spec(self, prefix=""):
        response = await self.client.get(f"{prefix}{BASE}/v1/openapi.json")
        self.assertEqual(response.status, 200)
        spec = await response.json()
        for reference in references_in(spec):
            found = spec
            for part in reference.removeprefix("#/").split("/"):
                self.assertIn(part, found, reference)
                found = found[part]
        names = [o["operationId"] for path in spec["paths"].values() for m, o in path.items() if m != "parameters"]
        self.assertEqual(len(names), len(set(names)))
        return spec

    def body(self, spec, path):
        reference = spec["paths"][path]["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        return spec["components"]["schemas"][reference.split("/")[-1]]

    async def test_the_operations(self):
        spec = await self.spec()

        self.assertEqual(spec["openapi"], "3.1.0")
        self.assertEqual(
            {(m, p) for p, item in spec["paths"].items() for m in item if m != "parameters"},
            {
                ("get", "/templates"),
                ("get", "/templates/{name}"),
                ("post", "/templates/tiny_image/jobs"),
                ("post", "/files"),
                ("get", "/jobs/{id}"),
                ("post", "/jobs/{id}/cancel"),
                ("get", "/jobs/{id}/outputs/{number}"),
            },
        )

    async def test_it_follows_the_endpoints(self):
        self.host.add_template("other-image")
        await self.expose("other-image", task="image-to-image")
        await self.call("PUT", "/admin/tasks/image-to-image/default", {"endpoint": "other-image"})

        spec = await self.spec()
        self.assertIn("/templates/other-image/jobs", spec["paths"])
        self.assertEqual(self.body(spec, "/tasks/image-to-image/jobs"), self.body(spec, "/templates/other-image/jobs"))

        await self.call("DELETE", "/admin/endpoints/other-image")
        spec = await self.spec()
        self.assertNotIn("/templates/other-image/jobs", spec["paths"])
        self.assertNotIn("/tasks/image-to-image/jobs", spec["paths"])

    async def test_parameters_have_types_limits_and_defaults(self):
        mapping = (await self.endpoint())["mapping"]
        parameters = {p["name"]: p for p in mapping["parameters"]}
        parameters["width"].update(minimum=64, maximum=1024, step=16)
        parameters["cfg"]["hidden"] = True
        target = {"node": "6", "input": "filename_prefix"}
        mapping["parameters"].append({"name": "file_name", "kind": None, "default": "x", "targets": [target]})
        self.assertEqual((await self.call("PUT", "/admin/endpoints/tiny_image", {"mapping": mapping}))[0], 200)

        body = self.body(await self.spec(), "/templates/tiny_image/jobs")

        self.assertFalse(body["additionalProperties"])
        self.assertEqual(body["properties"]["width"], {"type": "integer", "default": 640, "minimum": 64, "maximum": 1024, "multipleOf": 16})
        self.assertEqual(body["properties"]["seed"], {"type": "integer", "description": "Random if left out."})
        self.assertNotIn("cfg", body["properties"])
        self.assertEqual(body["properties"]["extra"]["properties"], {"file_name": {"type": "string", "default": "x"}})
        self.assertNotIn("required", body)

    async def test_choices_and_files(self):
        self.host.add_template("edit")
        graph = with_references()
        graph["1"]["inputs"]["area"] = ["23", 0]
        graph["23"] = node("MadeUpPhoto", image="a.png")
        graph["50"] = node("MadeUpTuning", shift=1.0, mode="good", tiled=True, look="warm")
        _, suggested = await self.call("POST", "/admin/suggestions", {"template": "edit", "graph": graph})
        mapping = suggested["mapping"]
        mapping["parameters"].append(
            {"name": "mode", "kind": None, "default": "good", "targets": [{"node": "50", "input": "mode"}]}
        )
        self.assertEqual((await self.call("POST", "/admin/endpoints", {"template": "edit", "graph": graph, "mapping": mapping}))[0], 201)

        body = self.body(await self.spec(), "/templates/edit/jobs")

        self.assertEqual(body["required"], ["images"])
        images = body["properties"]["images"]
        self.assertEqual((images["type"], images["minItems"], images["maxItems"]), ("array", 1, 2))
        self.assertEqual(images["items"], {"$ref": "#/components/schemas/File"})
        self.assertIn({"$ref": "#/components/schemas/File"}, body["properties"]["mask"]["anyOf"])
        self.assertEqual(body["properties"]["extra"]["properties"]["mode"], {"enum": ["fast", "good"], "default": "good"})

    async def test_the_key_is_described_when_it_is_set(self):
        self.assertNotIn("security", await self.spec())

        await self.call("PUT", "/admin/key", {"key": "long-enough-key"})

        spec = await self.spec()
        schemes = spec["components"]["securitySchemes"]
        self.assertEqual({(s["type"], s.get("scheme") or s.get("name")) for s in schemes.values()}, {("http", "bearer"), ("apiKey", "X-API-Key")})
        self.assertEqual(sorted(next(iter(s)) for s in spec["security"]), sorted(schemes))
        self.assertIn("401", spec["paths"]["/templates"]["get"]["responses"])

    async def test_the_address_is_the_one_that_was_asked(self):
        for prefix in ("", "/api"):
            url = (await self.spec(prefix))["servers"][0]["url"]
            self.assertEqual(url, str(self.client.make_url(f"{prefix}{BASE}/v1")))

    async def test_results_can_be_of_any_type(self):
        answer = (await self.spec())["paths"]["/jobs/{id}/outputs/{number}"]["get"]["responses"]["200"]

        self.assertEqual(list(answer["content"]), ["*/*"])

    async def test_descriptions_say_what_comes_out_and_what_is_default(self):
        await self.call("PUT", "/admin/tasks/text-to-image/default", {"endpoint": "tiny_image"})

        _, described = await self.call("GET", "/v1/templates/tiny_image")

        self.assertEqual(described["outputs"], [{"title": "SaveMadeUpImage", "type": "image"}])
        self.assertTrue(described["default"])
