from pathlib import Path

from tests.fakes import RouteTestCase, model, node


class TemplatesTest(RouteTestCase):
    async def templates(self, **query):
        response = await self.client.get("/workflow-endpoints/admin/templates", params=query)
        self.assertEqual(response.status, 200)
        return (await response.json())["templates"]

    async def names(self, **query):
        return [t["name"] for t in await self.templates(**query)]

    async def test_lists_a_library_template_with_its_details(self):
        self.host.add_template(
            "tiny_image",
            node(1, models=[model("tiny.safetensors")]),
            category="Image",
            title="Tiny Image",
            description="Makes a tiny image.",
            size=2048,
        )
        self.host.models.add(("checkpoints", "tiny.safetensors"))
        self.host.assets.add("tiny_image-1.webp")

        found = await self.templates()

        self.assertEqual(found[0].pop("fit")["level"], "unknown")
        self.assertEqual(
            found,
            [
                {
                    "name": "tiny_image",
                    "source": "library",
                    "title": "Tiny Image",
                    "description": "Makes a tiny image.",
                    "category": "Image",
                    "size_bytes": 2048,
                    "thumbnail": "/templates/tiny_image-1.webp",
                    "state": "ready",
                    "exposed": False,
                    "licence_pages": [],
                    "models": [
                        {
                            "name": "tiny.safetensors",
                            "directory": "checkpoints",
                            "installed": True,
                            "found_as": "tiny.safetensors",
                            "problem": None,
                        }
                    ],
                    "missing_nodes": [],
                    "origin": None,
                }
            ],
        )

    async def test_lists_only_open_source_templates_without_custom_nodes(self):
        self.host.add_template("open")
        self.host.add_template("closed", openSource=False)
        self.host.add_template("api_paid")
        self.host.add_template("needs_nodes", requiresCustomNodes=["some-node-pack"])

        self.assertEqual(await self.names(), ["open"])

    async def test_lists_older_templates_that_do_not_say_whether_they_are_open_source(self):
        self.host.add_template("unstated", openSource=None)
        self.host.add_template("api_unstated", openSource=None)

        self.assertEqual(await self.names(), ["unstated"])

    async def test_unknown_size_and_missing_thumbnail_are_null(self):
        self.host.add_template("no_size", node(1, models=[model("a.safetensors")]))
        self.host.add_template("zero_size", node(1, models=[model("a.safetensors")]), size=0)

        for template in await self.templates():
            self.assertIsNone(template["size_bytes"])
            self.assertIsNone(template["thumbnail"])

    async def test_a_template_without_models_needs_no_download(self):
        self.host.add_template("no_models")

        template = (await self.templates())[0]
        self.assertEqual(template["size_bytes"], 0)
        self.assertEqual(template["state"], "ready")

    async def test_an_audio_preview_is_not_offered_as_a_thumbnail(self):
        self.host.add_template("song", mediaSubtype="mp3")
        self.host.assets.add("song-1.mp3")

        self.assertIsNone((await self.templates())[0]["thumbnail"])

    async def test_a_template_that_cannot_be_read_does_not_hide_the_others(self):
        self.host.add_template("broken")
        self.host.add_template("fine")
        del self.host.workflows["broken"]

        with self.assertLogs("workflow_endpoints", "WARNING"):
            self.assertEqual(await self.names(), ["fine"])

    async def test_missing_templates_package_is_reported(self):
        self.host.library_missing = True

        with self.assertLogs("workflow_endpoints", "ERROR"):
            response = await self.client.get("/workflow-endpoints/admin/templates")

        self.assertEqual(response.status, 503)
        self.assertEqual((await response.json())["code"], "library_unavailable")

    async def test_state_follows_the_installed_models(self):
        self.host.add_template("two_models", node(1, models=[model("a.safetensors")]), node(2, models=[model("b.safetensors", "vae")]))

        self.assertEqual((await self.templates())[0]["state"], "not_installed")

        self.host.models.add(("checkpoints", "a.safetensors"))
        template = (await self.templates())[0]
        self.assertEqual(template["state"], "partly_installed")
        self.assertEqual(
            [(m["directory"], m["name"], m["installed"]) for m in template["models"]],
            [("checkpoints", "a.safetensors", True), ("vae", "b.safetensors", False)],
        )

        self.host.models.add(("vae", "b.safetensors"))
        self.assertEqual((await self.templates())[0]["state"], "ready")

    async def test_a_model_kept_in_a_subfolder_is_installed(self):
        self.host.add_template("tidy", node(1, models=[model("a.safetensors")]))
        folder = self.host.model_folder("checkpoints") / "SDXL"
        folder.mkdir()
        (folder / "a.safetensors").touch()

        template = (await self.templates())[0]

        self.assertEqual(template["state"], "ready")
        self.assertEqual(Path(template["models"][0]["found_as"]), Path("SDXL/a.safetensors"))

    async def test_a_model_used_twice_is_listed_once(self):
        self.host.add_template("same_twice", node(1, models=[model("a.safetensors")]), node(2, models=[model("a.safetensors")]))

        self.assertEqual(len((await self.templates())[0]["models"]), 1)

    async def test_models_inside_nested_subgraphs_are_required(self):
        inner = {"id": "inner", "nodes": [node(1, models=[model("deep.safetensors")])]}
        outer = {"id": "outer", "nodes": [node(1, "inner")]}
        self.host.add_template("nested", node(1, "outer"), subgraphs=[outer, inner])

        self.assertEqual([m["name"] for m in (await self.templates())[0]["models"]], ["deep.safetensors"])

    async def test_models_that_will_not_run_are_not_required(self):
        muted, bypassed = 2, 4
        unused = {"id": "unused", "nodes": [node(1, models=[model("unused.safetensors")])]}
        skipped = {"id": "skipped", "nodes": [node(1, models=[model("skipped.safetensors")])]}
        self.host.add_template(
            "optional_parts",
            node(1, models=[model("needed.safetensors")]),
            node(2, models=[model("muted.safetensors")], mode=muted),
            node(3, "skipped", mode=bypassed),
            subgraphs=[unused, skipped],
        )

        self.assertEqual([m["name"] for m in (await self.templates())[0]["models"]], ["needed.safetensors"])

    async def test_filters_by_category(self):
        self.host.add_template("photo", category="Image")
        self.host.add_template("clip", category="Video")

        self.assertEqual(await self.names(category="Video"), ["clip"])

    async def test_searches_title_and_name_ignoring_case(self):
        self.host.add_template("image_fox", title="Red Animal")
        self.host.add_template("image_dog", title="Brown Animal")

        self.assertEqual(await self.names(search="red"), ["image_fox"])
        self.assertEqual(await self.names(search=" DOG "), ["image_dog"])
        self.assertEqual(await self.names(search="cat"), [])

    async def test_filters_by_state(self):
        self.host.add_template("whole", node(1, models=[model("a.safetensors")]))
        self.host.add_template("half", node(1, models=[model("a.safetensors")]), node(2, models=[model("b.safetensors")]))
        self.host.add_template("none", node(1, models=[model("b.safetensors")]))
        self.host.models.add(("checkpoints", "a.safetensors"))

        self.assertEqual(await self.names(state="ready"), ["whole"])
        self.assertEqual(await self.names(state="partly_installed"), ["half"])
        self.assertEqual(await self.names(state="not_installed"), ["none"])
        self.assertEqual(await self.names(state="ready", search="half"), [])

    async def test_offers_every_category_that_has_usable_templates(self):
        self.host.add_template("photo", category="Image")
        self.host.add_template("clip", category="Video")
        self.host.add_template("paid", category="Paid", openSource=False)

        response = await self.client.get("/workflow-endpoints/admin/templates", params={"category": "Video"})

        self.assertEqual((await response.json())["categories"], ["Image", "Video"])
