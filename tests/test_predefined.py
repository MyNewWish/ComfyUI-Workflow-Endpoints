import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from tests.fakes import RouteTestCase, model
from tests.graphs import node as graph_node
from tests.graphs import text_to_image
from workflow_endpoints.http import PREDEFINED

BASE = "/workflow-endpoints"
NAME = "predefined_tiny_image"
VERSION_BEFORE_STEPS = "b3a3d57c5f68d17236c3965479aee611f40e4a3623dc720cc3957975de92e4ff"  # what the first release saved for the template below


def predefined():
    """A made-up predefined template. Its mapping leaves out what a suggestion would add."""
    graph = text_to_image()
    graph["9"] = graph_node("MadeUpModel", file="a.safetensors")
    return {
        "title": "Tiny Image",
        "description": "Makes a tiny image.",
        "category": "Image",
        "project": "some-project",
        "licence": "MIT",
        "credits": ["Tiny model by Somebody, Apache-2.0"],
        "models": [model("a.safetensors")],
        "mapping": {
            "task": "text-to-image",
            "parameters": [
                {"name": "prompt", "kind": "prompt", "default": "a red fox", "targets": [{"node": "1", "input": "text"}]},
                {"name": "steps", "kind": "steps", "default": 20, "minimum": 1, "maximum": 50, "targets": [{"node": "4", "input": "steps"}]},
            ],
            "outputs": ["6"],
        },
        "graph": graph,
    }


class PredefinedTestCase(RouteTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.host.models.add(("checkpoints", "a.safetensors"))
        self.template = predefined()
        await self.ship()

    async def ship(self, name=NAME, template=None):
        """Put the template in the node's folder and restart."""
        self.predefined.mkdir(exist_ok=True)
        content = json.dumps(template or self.template)
        (self.predefined / f"{name}.json").write_text(content, encoding="utf-8")
        self.client = await self.restarted()

    async def call(self, method, path, body=None):
        response = await self.client.request(method, BASE + path, json=body)
        return response.status, await response.json()

    async def templates(self, query=""):
        return (await self.call("GET", f"/admin/templates{query}"))[1]["templates"]

    async def expose(self):
        _, body = await self.call("POST", "/admin/suggestions", {"template": NAME})
        return await self.call("POST", "/admin/endpoints", {"template": NAME, "mapping": body["mapping"]})

    async def endpoint(self):
        return (await self.call("GET", "/admin/endpoints"))[1]["endpoints"][0]

    async def graph_of_a_run(self, **parameters):
        status, job = await self.call("POST", f"/v1/templates/{NAME}/jobs", parameters)
        self.assertEqual(status, 202, job)
        return self.host.runs[job["id"]][0]


class ListTest(PredefinedTestCase):
    async def test_is_listed_beside_library_templates(self):
        self.host.add_template("other")

        other, found = await self.templates()

        self.assertEqual((other["name"], other["source"], other["origin"]), ("other", "library", None))
        self.assertEqual(found.pop("fit")["level"], "unknown")
        self.assertEqual(
            found,
            {
                "name": NAME,
                "source": "predefined",
                "title": "Tiny Image",
                "description": "Makes a tiny image.",
                "category": "Image",
                "size_bytes": None,
                "thumbnail": None,
                "state": "ready",
                "exposed": False,
                "licence_pages": [],
                "models": [
                    {
                        "name": "a.safetensors",
                        "directory": "checkpoints",
                        "installed": True,
                        "found_as": "a.safetensors",
                        "problem": None,
                    }
                ],
                "missing_nodes": [],
                "origin": {"project": "some-project", "licence": "MIT", "credits": ["Tiny model by Somebody, Apache-2.0"]},
            },
        )

    async def test_filters_by_source(self):
        self.host.add_template("other")

        self.assertEqual([t["name"] for t in await self.templates("?source=predefined")], [NAME])
        self.assertEqual([t["name"] for t in await self.templates("?source=library&search=o")], ["other"])

    async def test_a_library_template_cannot_take_a_reserved_name(self):
        self.host.add_template(NAME, title="Another")
        self.host.add_template("custom_thing")

        self.assertEqual([t["title"] for t in await self.templates()], ["Tiny Image"])


class UseTest(PredefinedTestCase):
    async def test_the_checked_mapping_is_confirmed_without_conversion(self):
        status, suggested = await self.call("POST", "/admin/suggestions", {"template": NAME})
        self.assertEqual(status, 200)
        self.assertEqual([p["name"] for p in suggested["mapping"]["parameters"]], ["prompt", "steps"])
        self.assertIn("image-to-video", suggested["tasks"])

        status, created = await self.expose()

        self.assertEqual((status, created["name"], created["source"]), (201, NAME, "predefined"))
        self.assertEqual(created["template_state"], "current")
        self.assertTrue((await self.templates())[0]["exposed"])
        graph = await self.graph_of_a_run(prompt="a boat")
        self.assertEqual((graph["1"]["inputs"]["text"], graph["4"]["inputs"]["steps"]), ("a boat", 20))

    async def test_only_the_shipped_workflow_is_accepted(self):
        body = {"template": NAME, "graph": text_to_image()}

        for path, extra in (("/admin/suggestions", {}), ("/admin/endpoints", {"mapping": self.template["mapping"]})):
            status, answer = await self.call("POST", path, {**body, **extra})
            self.assertEqual((status, answer["code"], answer["param"]), (400, "invalid_request", "graph"))

    async def test_a_library_template_still_needs_a_workflow(self):
        self.host.add_template("other")

        status, answer = await self.call("POST", "/admin/suggestions", {"template": "other"})

        self.assertEqual((status, answer["code"], answer["param"]), (400, "invalid_request", "graph"))

    async def test_missing_models_can_be_downloaded(self):
        self.host.models.clear()

        self.assertEqual((await self.templates())[0]["state"], "not_installed")
        self.assertEqual((await self.call("POST", "/admin/suggestions", {"template": NAME}))[1]["code"], "models_missing")
        status, _ = await self.call("POST", "/admin/downloads", {"template": NAME})
        self.assertEqual(status, 202)
        _, body = await self.call("GET", "/admin/downloads")
        self.assertEqual([d["name"] for d in body["downloads"]], ["a.safetensors"])

    async def test_the_gpu_check_applies(self):
        self.host.model_sizes["checkpoints", "a.safetensors"] = 900 * 10**9

        self.assertEqual((await self.templates())[0]["fit"]["level"], "blocked")
        self.assertEqual((await self.call("POST", "/admin/suggestions", {"template": NAME}))[1]["code"], "blocked_for_gpu")
        await self.call("PUT", f"/admin/templates/{NAME}/override", {"allowed": True})
        self.assertEqual((await self.expose())[0], 201)

    async def test_nodes_that_this_comfyui_lacks_are_named(self):
        self.template["graph"]["9"]["class_type"] = "MadeUpFuture"
        await self.ship()

        self.assertEqual((await self.templates())[0]["missing_nodes"], ["MadeUpFuture"])
        for state in ("ready", "partly_installed", "not_installed"):
            self.assertEqual(await self.templates(f"?state={state}"), [])
        status, body = await self.call("POST", "/admin/suggestions", {"template": NAME})
        self.assertEqual((status, body["code"]), (409, "nodes_missing"))
        self.assertIn("MadeUpFuture", body["message"])

    async def test_a_custom_node_does_not_stand_in_for_a_built_in_one(self):
        self.host.custom_nodes.add("MadeUpModel")

        self.assertEqual((await self.templates())[0]["missing_nodes"], ["MadeUpModel"])


class UpdateTest(PredefinedTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.assertEqual((await self.expose())[0], 201)

    async def test_an_endpoint_stays_frozen_until_it_is_updated(self):
        before = await self.endpoint()
        self.template["graph"]["4"]["inputs"]["steps"] = 8
        self.template["mapping"]["parameters"][1]["default"] = 8
        await self.ship()

        self.assertEqual((await self.endpoint())["template_state"], "update_available")
        self.assertEqual((await self.graph_of_a_run())["4"]["inputs"]["steps"], 20)

        status, body = await self.call("POST", f"/admin/endpoints/{NAME}/update/suggestion", {})
        self.assertEqual((status, [r["param"] for r in body["review"]]), (200, ["steps"]))
        self.assertEqual([p["name"] for p in body["mapping"]["parameters"]], ["prompt", "steps"])
        status, updated = await self.call("POST", f"/admin/endpoints/{NAME}/update", {"mapping": body["mapping"]})

        self.assertEqual((status, updated["id"], updated["template_state"]), (200, before["id"], "current"))
        self.assertEqual((await self.graph_of_a_run())["4"]["inputs"]["steps"], 8)

    async def test_what_is_new_comes_from_the_checked_mapping(self):
        """No suggestion would take this text for lyrics."""
        self.template["graph"]["1"]["inputs"]["text"] = ["31", 0]
        self.template["graph"]["31"] = graph_node("MadeUpText", value="la")
        words = {"name": "lyrics", "kind": "lyrics", "default": "la", "targets": [{"node": "31", "input": "value"}]}
        self.template["mapping"]["parameters"] = [self.template["mapping"]["parameters"][1], words]
        await self.ship()

        _, body = await self.call("POST", f"/admin/endpoints/{NAME}/update/suggestion", {})

        self.assertEqual([p["name"] for p in body["mapping"]["parameters"]], ["steps", "lyrics"])

    async def test_what_changed_in_the_checked_mapping_is_shown(self):
        """The user may have left things out on purpose, so it is only pointed out."""
        parameters = self.template["mapping"]["parameters"]
        parameters[0]["default"] = "a blue fox"
        parameters[1]["maximum"] = 30
        blur = {"kind": None, "default": "blurry", "targets": [{"node": "2", "input": "text"}]}
        parameters.append({**blur, "name": "avoid"})
        await self.ship()

        _, body = await self.call("POST", f"/admin/endpoints/{NAME}/update/suggestion", {})

        self.assertEqual([p["name"] for p in body["mapping"]["parameters"]], ["prompt", "steps"])
        self.assertEqual(body["mapping"]["parameters"][1]["maximum"], 50)
        self.assertEqual([r["param"] for r in body["review"]], ["prompt", "steps", "avoid"])
        self.assertIn("a blue fox", body["review"][0]["message"])
        self.assertIn("1 to 30", body["review"][1]["message"])

    async def test_an_endpoint_from_before_there_were_steps(self):
        with closing(sqlite3.connect(next(Path(self.host.directory).rglob("*.db")))) as db, db:
            [[mapping]] = db.execute("SELECT mapping FROM endpoints").fetchall()
            mapping = json.loads(mapping)
            for parameter in mapping["parameters"]:
                parameter.pop("step", None)
            db.execute("UPDATE endpoints SET mapping = ?, template_version = ?", (json.dumps(mapping), VERSION_BEFORE_STEPS))
        self.client = await self.restarted()

        self.assertEqual((await self.endpoint())["template_state"], "current")
        self.assertEqual((await self.graph_of_a_run(steps=7))["4"]["inputs"]["steps"], 7)

    async def test_editing_does_not_count_as_removing_a_step(self):
        """The page sends the mapping back as it got it, so no step means that none was ever chosen."""
        self.template["graph"]["3"]["class_type"] = "MadeUpTiles"
        width = {"name": "width", "kind": "width", "default": 640, "targets": [{"node": "3", "input": "width"}]}
        self.template["mapping"]["parameters"].append(width)
        await self.ship()
        await self.call("DELETE", f"/admin/endpoints/{NAME}")
        await self.expose()
        _, body = await self.call("GET", f"/admin/endpoints/{NAME}")
        body["mapping"]["parameters"][1]["name"] = "effort"
        self.assertEqual((await self.call("PUT", f"/admin/endpoints/{NAME}", {"mapping": body["mapping"]}))[0], 200)
        width["step"] = 16
        await self.ship()

        _, body = await self.call("POST", f"/admin/endpoints/{NAME}/update/suggestion", {})

        self.assertEqual(body["mapping"]["parameters"][2]["step"], 16)

    async def test_a_new_step_in_the_checked_mapping_is_taken_over(self):
        self.template["mapping"]["parameters"][1]["step"] = 5
        await self.ship()

        _, body = await self.call("POST", f"/admin/endpoints/{NAME}/update/suggestion", {})

        self.assertEqual(body["mapping"]["parameters"][1]["step"], 5)
        self.assertEqual([r["param"] for r in body["review"]], ["steps"])

    async def test_a_new_description_is_not_an_update(self):
        self.template["description"] = "Makes a very small image."
        await self.ship()

        self.assertEqual((await self.endpoint())["template_state"], "current")

    async def test_a_template_that_no_longer_ships(self):
        (self.predefined / f"{NAME}.json").unlink()
        self.client = await self.restarted()

        self.assertEqual((await self.endpoint())["template_state"], "gone")
        await self.graph_of_a_run()


class RefusedFileTest(PredefinedTestCase):
    """A file that breaks the rules is left out, and the log says why."""

    async def reason(self, template, name="predefined_bad"):
        await self.ship(name, template)
        with self.assertLogs("workflow_endpoints", "WARNING") as logs:
            self.assertEqual([t["name"] for t in await self.templates()], [NAME])
        (self.predefined / f"{name}.json").unlink()
        return logs.output[0]

    async def test_names_start_with_the_prefix(self):
        self.assertIn("name", await self.reason(predefined(), "bad"))
        self.assertIn("name", await self.reason(predefined(), "predefined_Bad Name"))

    async def test_only_safetensors_from_hugging_face(self):
        for change in (
            {"url": "https://example.com/x/y/resolve/main/a.safetensors"},
            {"url": "http://huggingface.co/x/y/resolve/main/a.safetensors"},
            {"url": "https://huggingface.co/x/y/resolve/main/a.ckpt"},
            {"name": "a.ckpt"},
            {"name": "../a.safetensors"},
        ):
            template = predefined()
            template["models"][0].update(change)
            self.assertIn("safetensors", await self.reason(template), change)

    async def test_models_go_into_a_model_folder_of_comfyui(self):
        template = predefined()
        template["models"][0]["directory"] = "checkpoints/Mine"
        self.assertIn("checkpoints/Mine", await self.reason(template))

    async def test_every_model_file_is_in_the_model_list(self):
        for file in ("b.safetensors", "b.ckpt", "b.PTH", "folder/b.gguf", "b.pickle", "b.pth.tar", "embedding:b"):
            template = predefined()
            template["graph"]["9"]["inputs"]["file"] = file
            self.assertIn(file, await self.reason(template))
        template = predefined()
        template["models"].append(model("unused.safetensors"))
        self.assertIn("unused.safetensors", await self.reason(template))

    async def test_no_local_paths(self):
        for path in (
            "C:\\Users\\x\\a.png", "D:/pictures/a.png", "C://Users/x/a.png", "/home/x/a.png", "/Volumes/x/a.png", "/data/a.png",
            "\\\\server\\a.png", "file:///home/x/a.png", "%USERPROFILE%/a.png", "~/a.png", "../../x/a.png",
        ):
            template = predefined()
            template["graph"]["6"]["inputs"]["filename_prefix"] = path
            self.assertIn("path", await self.reason(template), path)

    async def test_the_mapping_fits_the_graph(self):
        for target in ({"node": "999", "input": "text"}, {"node": "1", "input": "words"}):
            template = predefined()
            template["mapping"]["parameters"][0]["targets"] = [target]
            self.assertIn(f"{target['node']}.{target['input']}", await self.reason(template))
        template = predefined()
        template["mapping"]["outputs"] = ["998"]
        self.assertIn("998", await self.reason(template))

    async def test_licence_and_source_are_stated(self):
        for field in ("project", "licence", "credits", "graph", "mapping", "models"):
            template = predefined()
            del template[field]
            self.assertIn(field, await self.reason(template))
        self.assertIn("licence", await self.reason({**predefined(), "licence": " "}))

    async def test_a_file_that_is_not_json(self):
        await self.ship("predefined_bad", predefined())
        (self.predefined / "predefined_bad.json").write_text("{", encoding="utf-8")
        self.client = await self.restarted()

        with self.assertLogs("workflow_endpoints", "WARNING"):
            self.assertEqual([t["name"] for t in await self.templates()], [NAME])


class ShippedTest(RouteTestCase):
    """The rules above, for the files that ship with the node."""

    predefined = PREDEFINED

    async def test_every_file_follows_the_rules(self):
        with self.assertNoLogs("workflow_endpoints", "WARNING"):
            response = await self.client.get(f"{BASE}/admin/templates?source=predefined")

        found = [t["name"] for t in (await response.json())["templates"]]
        self.assertEqual(sorted(found), sorted(path.stem for path in PREDEFINED.iterdir()))

    async def test_the_notices_name_every_template_with_its_licence(self):
        notices = (Path(__file__).parent.parent / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        for path in PREDEFINED.glob("*.json"):
            template = json.loads(path.read_text(encoding="utf-8"))
            [section] = re.findall(rf"^### {path.stem}\n(.*?)(?=^#|\Z)", notices, re.M | re.S)
            for text in (template["project"], template["licence"], *template["credits"]):
                self.assertIn(text, section)
