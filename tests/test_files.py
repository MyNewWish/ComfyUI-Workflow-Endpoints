import asyncio
import base64
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import aiohttp

from tests.fakes import RouteTestCase
from tests.graphs import node, text_to_image, with_references

BASE = "/workflow-endpoints"
API = f"{BASE}/v1"

PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 40
SAMPLES = {
    "image": [PNG, b"\xff\xd8\xff\xe0" + b"j" * 20, b"RIFF\x10\0\0\0WEBPVP8 ", b"GIF89a" + b"g" * 20],
    "video": [b"\0\0\0\x20ftypisom" + b"\0" * 20, b"\0\0\0\x14ftypqt  ", b"\x1aE\xdf\xa3" + b"\0" * 20 + b"webm"],
    "audio": [b"RIFF\x10\0\0\0WAVEfmt ", b"ID3\x04" + b"\0" * 20, b"\xff\xfb\x90\x00" + b"\0" * 20, b"fLaC" + b"\0" * 20,
              b"OggS" + b"\0" * 20, b"\0\0\0\x20ftypM4A " + b"\0" * 20],
    "model": [b"glTF\x02\0\0\0" + b"\0" * 20, b"# made up\nv 0.0 1.0 2.0\nv 1 1 1\n", b"solid thing\nfacet normal 0 0 1\n",
              b"\0" * 80 + b"\x01\0\0\0" + b"\0" * 50, b"Kaydara FBX Binary  \0"],
}


class FilesTestCase(RouteTestCase):
    async def upload(self, content=PNG, filename="mine.png", field="file"):
        form = aiohttp.FormData()
        form.add_field(field, content, filename=filename)
        response = await self.client.post(f"{API}/files", data=form)
        return response.status, await response.json()

    def stored(self):
        return sorted(f.relative_to(self.host.directory).as_posix() for f in (Path(self.host.directory) / "input").rglob("*") if f.is_file())


class UploadTest(FilesTestCase):
    async def test_the_content_decides_the_type(self):
        for kind, contents in SAMPLES.items():
            for content in contents:
                status, body = await self.upload(content, "page.html")
                self.assertEqual((status, body["type"], body["size"]), (201, kind, len(content)), content)
        self.assertFalse([name for name in self.stored() if name.endswith((".html", ".part"))])

    async def test_files_get_generated_names_in_one_folder(self):
        for name in ("../../evil.png", "C:\\evil.png", "same.png", "same.png", ""):
            self.assertEqual((await self.upload(filename=name))[0], 201)

        stored = self.stored()
        self.assertEqual(len(stored), 5)
        for name in stored:
            self.assertRegex(name, r"^input/workflow_endpoints/f_[0-9a-f]{32}\.png$")

    async def test_files_that_cannot_be_used_are_refused_and_removed(self):
        for content in (b"", b"<html><script>", b"MZ\x90\0", b"just some text", b"<svg xmlns='x'>"):
            status, body = await self.upload(content)
            self.assertEqual((status, body["code"], body["param"]), (415, "unsupported_file", "file"))
        self.assertEqual(self.stored(), [])

    async def test_files_above_comfyuis_limit_are_refused_and_removed(self):
        status, body = await self.upload(PNG + b"\0" * 1024**2)  # the limit in tests

        self.assertEqual((status, body["code"], body["param"]), (413, "file_too_large", "file"))
        self.assertEqual(self.stored(), [])

    async def test_requests_without_a_file(self):
        self.assertEqual((await self.upload(field="other"))[0], 400)
        for options in ({"json": {}}, {"data": b"x", "headers": {"Content-Type": "multipart/form-data"}},
                        {"data": b"x", "headers": {"Content-Type": "multipart/form-data; boundary=y"}}):
            response = await self.client.post(f"{API}/files", **options)
            self.assertEqual((response.status, (await response.json())["code"]), (400, "invalid_request"))


class ReferencesTest(FilesTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.host.add_template("two_pictures")
        await self.expose(with_references())

    async def expose(self, graph, change=lambda parameters: None, name="two_pictures"):
        response = await self.client.post(f"{BASE}/admin/suggestions", json={"template": name, "graph": graph})
        mapping = (await response.json())["mapping"]
        change({p["name"]: p for p in mapping["parameters"]})
        body = {"template": name, "graph": graph, "mapping": mapping}
        response = await self.client.post(f"{BASE}/admin/endpoints", json=body)
        self.assertEqual(response.status, 201, await response.text())

    async def submit(self, name="two_pictures", **parameters):
        response = await self.client.post(f"{API}/templates/{name}/jobs", json=parameters)
        return response.status, await response.json()

    def change_saved(self, name, change):
        """Change a mapping as an earlier version would have saved it."""
        with closing(sqlite3.connect(Path(self.host.directory) / "workflow_endpoints.db")) as db, db:
            mapping = json.loads(db.execute("SELECT mapping FROM endpoints WHERE name = ?", (name,)).fetchone()[0])
            change(mapping)
            db.execute("UPDATE endpoints SET mapping = ? WHERE name = ?", (json.dumps(mapping), name))

    def ran(self, job):
        return self.host.runs[job["id"]][0]

    async def test_the_description_says_what_can_be_sent(self):
        described = await (await self.client.get(f"{API}/templates/two_pictures")).json()

        self.assertEqual(
            described["parameters"][-1],
            {"name": "images", "kind": "images", "type": "file", "accepts": "image", "list": True, "minimum": 1, "maximum": 2},
        )

    async def test_an_uploaded_file(self):
        _, file = await self.upload()

        status, job = await self.submit(images=[{"file_id": file["id"]}])

        self.assertEqual((status, job["parameters"]["images"]), (202, [{"file_id": file["id"]}]))
        self.assertEqual(self.ran(job)["20"]["inputs"]["image"], f"workflow_endpoints/{file['id']}.png [input]")
        self.assertNotIn("21", self.ran(job))

    async def test_base64_data(self):
        text = base64.b64encode(PNG).decode()

        for data in (text, f"data:image/png;base64,{text}"):
            status, job = await self.submit(images=[{"data": data}])
            self.assertEqual(status, 202)
            stored = self.ran(job)["20"]["inputs"]["image"].removesuffix(" [input]")
            self.assertEqual((Path(self.host.directory) / "input" / stored).read_bytes(), PNG)
            # Saved as a file, so the job can be repeated without the data.
            self.assertEqual(job["parameters"]["images"], [{"file_id": Path(stored).stem}])

    async def test_a_result_of_an_earlier_job(self):
        _, file = await self.upload()
        _, first = await self.submit(images=[{"file_id": file["id"]}])
        folder = Path(self.host.directory) / "output" / "sub"
        folder.mkdir(parents=True)
        (folder / "a.png").write_bytes(PNG)
        result = {"files": [{"filename": "a.png", "subfolder": "sub", "type": "output"}], "texts": []}
        self.host.queue[first["id"]] = {"status": "succeeded", "outputs": {"6": result}}
        await self.client.get(f"{API}/jobs/{first['id']}")
        await asyncio.sleep(0.4)

        status, job = await self.submit(images=[{"job_id": first["id"]}, {"job_id": first["id"], "output": 0}])

        self.assertEqual(status, 202, job)
        self.assertEqual(job["parameters"]["images"], [{"job_id": first["id"], "output": 0}] * 2)
        self.assertEqual(self.ran(job)["21"]["inputs"]["image"], "sub/a.png [output]")
        status, body = await self.submit(images=[{"job_id": first["id"], "output": 1}])
        self.assertEqual((status, body["param"]), (400, "images"))

    async def test_references_that_cannot_be_used(self):
        _, sound = await self.upload(b"fLaC" + b"\0" * 20)
        for given, message in (
            ("a.png", "images must be a list."),
            ("http://x/a.png", "images: Web addresses aren't supported. Upload the file, or send it as base64 data."),
            (["https://x/a.png"], "images[0]: Web addresses aren't supported. Upload the file, or send it as base64 data."),
            ([{"url": "https://x/a.png"}], "images[0]: Web addresses aren't supported. Upload the file, or send it as base64 data."),
            ([{"data": "https://x/a.png"}], "images[0]: Web addresses aren't supported. Upload the file, or send it as base64 data."),
            (["a.png"], "images[0]: Send an object with file_id, data or job_id."),
            ([{}], "images[0]: Send an object with file_id, data or job_id."),
            ([{"file_id": "x", "data": "y"}], "images[0]: Send an object with file_id, data or job_id."),
            ([{"file_id": "../../a.png"}], "images[0]: There is no uploaded file with this ID."),
            ([{"file_id": "f_" + "0" * 32}], "images[0]: There is no uploaded file with this ID."),
            ([{"file_id": 5}], "images[0]: There is no uploaded file with this ID."),
            ([{"file_id": sound["id"]}], "images[0]: This is an audio file, not an image."),
            ([{"data": "%%%"}], "images[0]: This is not base64 data."),
            ([{"data": 5}], "images[0]: This is not base64 data."),
            ([{"job_id": "nothing"}], "images[0]: There is no job nothing."),
        ):
            status, body = await self.submit(images=given)
            self.assertEqual((status, body), (400, {"code": "invalid_parameter", "message": message, "param": "images"}))
        status, body = await self.submit(images=[{"data": base64.b64encode(b"<html>").decode()}])
        self.assertEqual((status, body["param"]), (400, "images"))
        self.assertEqual(len(self.stored()), 1)  # the sound

    async def test_too_few_and_too_many(self):
        for given in ({}, {"images": []}, {"images": None}):
            status, body = await self.submit(**given)
            self.assertEqual((status, body["code"], body["param"]), (400, "missing_parameter", "images"))
            self.assertEqual(body["message"], "images needs at least 1 file.")
        status, body = await self.submit(images=[{}] * 3)
        self.assertEqual((status, body["message"], body["param"]), (400, "images takes at most 2 files.", "images"))

    async def test_data_of_a_refused_job_is_removed(self):
        data = {"data": base64.b64encode(PNG).decode()}
        self.assertEqual((await self.submit(images=[data, {}]))[0], 400)
        self.host.errors = [{"node": "20", "input": "image", "type": "x", "message": "Broken picture"}]

        status, body = await self.submit(images=[data])

        self.assertEqual((status, body["param"]), (400, "images"))
        self.assertIn("Broken picture", body["message"])
        self.assertEqual(self.stored(), [])

    async def test_a_single_file(self):
        self.host.add_template("masked")
        graph = text_to_image()
        graph["1"] = node("MadeUpGuide", text="x", area=["20", 0])
        graph["20"] = node("MadeUpPhoto", image="a.png")
        await self.expose(graph, name="masked")
        _, file = await self.upload()

        _, without = await self.submit("masked")
        _, job = await self.submit("masked", mask={"file_id": file["id"]})
        status, body = await self.submit("masked", mask=[{"file_id": file["id"]}])

        self.assertNotIn("20", self.ran(without))
        self.assertIsNone(without["parameters"]["mask"])
        self.assertIn(file["id"], self.ran(job)["20"]["inputs"]["image"])
        self.assertEqual(job["parameters"]["mask"], {"file_id": file["id"]})
        self.assertEqual((status, body["param"]), (400, "mask"))

    async def test_the_graph_without_optional_files_is_checked_before_saving(self):
        self.host.add_template("fragile")
        needs_two = [{"node": "1", "input": "image2", "type": "x", "message": "Connect image2"}]
        self.host.check = lambda graph: [] if "21" in graph else needs_two
        response = await self.client.post(f"{BASE}/admin/suggestions", json={"template": "fragile", "graph": with_references()})
        mapping = (await response.json())["mapping"]
        body = {"template": "fragile", "graph": with_references(), "mapping": mapping}

        response = await self.client.post(f"{BASE}/admin/endpoints", json=body)

        self.assertEqual(response.status, 422)
        self.assertIn("Connect image2", (await response.json())["message"])

    async def test_an_older_endpoint_never_uses_the_sample(self):
        """Endpoints saved before files could be sent have no parameter for them."""
        graph = with_references()
        graph["5"] = node("MadeUpFilter", image=["20", 0], strength=1.0)
        self.host.add_template("older")
        await self.expose(graph, name="older")
        self.change_saved("older", lambda mapping: mapping["parameters"].pop())

        status, body = await self.submit("older")

        self.assertEqual((status, body["code"], body["param"]), (409, "endpoint_needs_edit", "images"))
