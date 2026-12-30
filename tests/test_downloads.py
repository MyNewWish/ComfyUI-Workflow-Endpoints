import asyncio
import hashlib
import json
import threading
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestServer

from tests.fakes import RouteTestCase, node

ADMIN = "/workflow-endpoints/admin"


def safetensors(size=5000):
    """A valid file: header length, header, then the bytes the header describes."""
    header = json.dumps({"weight": {"dtype": "U8", "shape": [size], "data_offsets": [0, size]}}).encode()
    return len(header).to_bytes(8, "little") + header + b"\1" * size


def model(name, directory="checkpoints", url=None):
    return {"name": name, "directory": directory, "url": url or f"https://huggingface.co/maker/repo/resolve/main/{name}"}


class FakeHuggingFace:
    """Serves files like Hugging Face: a redirect with the file's details, then the file."""

    def __init__(self):
        self.files = {}
        self.sha256 = {}  # overrides the real one
        self.requests = []
        self.gate = asyncio.Event()  # files are held back half-way until this is set
        self.gate.set()
        app = web.Application()
        app.router.add_get("/maker/repo/resolve/main/{name}", self._redirect)
        app.router.add_get("/cdn/{name}", self._file)
        self.server = TestServer(app)

    async def _redirect(self, request):
        name = request.match_info["name"]
        if name not in self.files:
            raise web.HTTPNotFound()
        content = self.files[name]
        etag = self.sha256.get(name, hashlib.sha256(content).hexdigest())
        headers = {"X-Linked-Size": str(len(content)), "X-Linked-Etag": f'"{etag}"', "Location": f"/cdn/{name}"}
        return web.Response(status=302, headers=headers)

    async def _file(self, request):
        name = request.match_info["name"]
        self.requests.append(name)
        content = self.files[name]
        response = web.StreamResponse(headers={"Content-Length": str(len(content))})
        await response.prepare(request)
        half = len(content) // 2
        await response.write(content[:half])
        await self.gate.wait()
        await response.write(content[half:])
        return response


class DownloadsTest(RouteTestCase):
    async def asyncSetUp(self):
        self.remote = FakeHuggingFace()
        await self.remote.server.start_server()
        self.addAsyncCleanup(self.remote.server.close)
        self.hugging_face = str(self.remote.server.make_url("")).rstrip("/")
        await super().asyncSetUp()

    def add(self, template, *models):
        self.host.add_template(template, *(node(i, models=[m]) for i, m in enumerate(models)))

    async def download(self, template):
        response = await self.client.post(f"{ADMIN}/downloads", json={"template": template})
        return response.status, await response.json()

    async def downloads(self):
        response = await self.client.get(f"{ADMIN}/downloads")
        return {d["name"]: d for d in (await response.json())["downloads"]}

    async def until(self, name, *states):
        for _ in range(500):
            item = (await self.downloads()).get(name)
            if item and item["state"] in states:
                return item
            await asyncio.sleep(0.01)
        self.fail(f"{name} did not reach {states}: {item}")

    async def template(self, name):
        response = await self.client.get(f"{ADMIN}/templates")
        return next(t for t in (await response.json())["templates"] if t["name"] == name)

    def files(self, directory="checkpoints"):
        folder = self.host.model_folder(directory)
        return sorted(str(f.relative_to(folder)) for f in folder.rglob("*"))

    async def test_missing_models_are_downloaded_into_their_folders(self):
        self.add("both", model("a.safetensors"), model("b.safetensors", "vae"))
        self.remote.files = {"a.safetensors": safetensors(), "b.safetensors": safetensors(70)}

        status, body = await self.download("both")

        self.assertEqual(status, 202)
        self.assertEqual([d["name"] for d in body["downloads"]], ["a.safetensors", "b.safetensors"])
        done = await self.until("b.safetensors", "done")
        self.assertEqual(done["received"], len(safetensors(70)))
        self.assertEqual((self.host.model_folder("checkpoints") / "a.safetensors").read_bytes(), safetensors())
        self.assertEqual(self.files("vae"), ["b.safetensors"])
        self.assertEqual((await self.template("both"))["state"], "ready")

    async def test_only_missing_models_are_downloaded(self):
        self.add("half", model("a.safetensors"), model("b.safetensors"))
        self.host.models.add(("checkpoints", "a.safetensors"))
        self.remote.files = {"a.safetensors": safetensors(), "b.safetensors": safetensors()}

        await self.download("half")
        await self.until("b.safetensors", "done")

        self.assertEqual(self.remote.requests, ["b.safetensors"])

    async def test_one_file_at_a_time_with_progress(self):
        self.add("both", model("a.safetensors"), model("b.safetensors"))
        self.remote.files = {"a.safetensors": safetensors(), "b.safetensors": safetensors()}
        self.remote.gate.clear()

        await self.download("both")
        while (await self.downloads())["a.safetensors"]["received"] == 0:
            await asyncio.sleep(0.01)
        now = await self.downloads()

        self.assertEqual(now["a.safetensors"]["state"], "downloading")
        self.assertEqual(now["a.safetensors"]["total"], len(safetensors()))
        self.assertLess(now["a.safetensors"]["received"], len(safetensors()))
        self.assertEqual(now["b.safetensors"]["state"], "queued")
        self.assertEqual(self.remote.requests, ["a.safetensors"])
        self.assertEqual((await self.template("both"))["state"], "not_installed")
        self.remote.gate.set()
        await self.until("b.safetensors", "done")

    async def test_a_file_shared_by_templates_is_downloaded_once(self):
        self.add("first", model("a.safetensors"))
        self.add("second", model("a.safetensors"))
        self.remote.files = {"a.safetensors": safetensors()}
        self.remote.gate.clear()

        await self.download("first")
        await self.download("second")
        self.remote.gate.set()
        await self.until("a.safetensors", "done")

        self.assertEqual(self.remote.requests, ["a.safetensors"])

    async def test_cancelling_removes_the_partial_file_and_can_be_retried(self):
        self.add("both", model("a.safetensors"), model("b.safetensors"))
        self.remote.files = {"a.safetensors": safetensors(3_000_000), "b.safetensors": safetensors()}
        self.remote.gate.clear()
        await self.download("both")
        await self.until("a.safetensors", "downloading")

        for name in ("b.safetensors", "a.safetensors"):
            response = await self.client.post(f"{ADMIN}/downloads/cancel", json={"directory": "checkpoints", "name": name})
            self.assertEqual(response.status, 200)
        self.remote.gate.set()
        await self.until("a.safetensors", "cancelled")
        await self.until("b.safetensors", "cancelled")

        self.assertEqual(self.files(), [])
        await self.download("both")
        await self.until("b.safetensors", "done")
        self.assertEqual(self.files(), ["a.safetensors", "b.safetensors"])

    async def test_cancelling_during_the_last_checks_does_not_install_the_file(self):
        self.add("one", model("a.safetensors"))
        self.remote.files = {"a.safetensors": safetensors()}
        checking, go_on = threading.Event(), threading.Event()

        def slow_check(path):
            checking.set()
            return go_on.wait(5)

        with mock.patch("workflow_endpoints.downloads._is_safetensors", slow_check):
            await self.download("one")
            await asyncio.to_thread(checking.wait, 5)
            await self.client.post(f"{ADMIN}/downloads/cancel", json={"directory": "checkpoints", "name": "a.safetensors"})
            go_on.set()
            for _ in range(100):
                if not self.files():
                    break
                await asyncio.sleep(0.01)

        self.assertEqual((await self.downloads())["a.safetensors"]["state"], "cancelled")
        self.assertEqual(self.files(), [])

    async def failure(self, content, sha256=None):
        self.add("bad", model("bad.safetensors"))
        self.remote.files = {"bad.safetensors": content}
        if sha256:
            self.remote.sha256["bad.safetensors"] = sha256
        await self.download("bad")
        failed = await self.until("bad.safetensors", "failed")
        self.assertEqual(self.files(), [])
        self.assertEqual((await self.template("bad"))["state"], "not_installed")
        return failed["error"]

    async def test_a_file_that_is_not_safetensors_is_refused(self):
        self.assertIn("not a valid safetensors file", await self.failure(b"<html>Sorry</html>" * 50))

    async def test_a_file_cut_short_at_the_source_is_refused(self):
        self.assertIn("not a valid safetensors file", await self.failure(safetensors()[:-1]))

    async def test_a_file_with_another_checksum_is_refused(self):
        self.assertIn("checksum", await self.failure(safetensors(), sha256="0" * 64))

    async def test_a_file_missing_at_the_source_fails_and_the_queue_goes_on(self):
        self.add("both", model("gone.safetensors"), model("b.safetensors"))
        self.remote.files = {"b.safetensors": safetensors()}

        await self.download("both")

        self.assertIn("404", (await self.until("gone.safetensors", "failed"))["error"])
        await self.until("b.safetensors", "done")

    async def test_only_safetensors_from_hugging_face_are_offered(self):
        cases = {
            "pickle": model("a.ckpt"),
            "disguised": model("a.safetensors", url="https://huggingface.co/maker/repo/resolve/main/a.ckpt"),
            "elsewhere": model("a.safetensors", url="https://example.com/a.safetensors"),
            "lookalike": model("a.safetensors", url="https://huggingface.co.example.com/a.safetensors"),
            "insecure": model("a.safetensors", url="http://huggingface.co/maker/repo/resolve/main/a.safetensors"),
            "outside": model("../../a.safetensors"),
            "absolute": model("C:/a.safetensors"),
            "unknown_folder": model("a.safetensors", "no_such_folder"),
        }
        for template, entry in cases.items():
            with self.subTest(template):
                self.add(template, entry, model("fine.safetensors"))
                status, body = await self.download(template)
                self.assertEqual((status, body["code"]), (409, "not_downloadable"))
                self.assertIn(entry["name"], body["message"])
                self.assertTrue((await self.template(template))["models"][0]["problem"])
        self.assertEqual(await self.downloads(), {})

    async def test_a_model_added_by_hand_is_noticed(self):
        self.add("manual", model("a.ckpt"))
        self.assertEqual((await self.template("manual"))["state"], "not_installed")

        (self.host.model_folder("checkpoints") / "a.ckpt").touch()

        self.assertEqual((await self.template("manual"))["state"], "ready")

    async def test_a_file_added_by_hand_meanwhile_is_kept(self):
        self.add("one", model("a.safetensors"))
        self.remote.files = {"a.safetensors": safetensors()}
        self.remote.gate.clear()
        await self.download("one")
        await self.until("a.safetensors", "downloading")
        (self.host.model_folder("checkpoints") / "a.safetensors").write_bytes(b"mine")

        self.remote.gate.set()
        await self.until("a.safetensors", "done")

        self.assertEqual((self.host.model_folder("checkpoints") / "a.safetensors").read_bytes(), b"mine")
        self.assertEqual(self.files(), ["a.safetensors"])

    async def test_cancelling_something_that_is_not_downloading(self):
        response = await self.client.post(f"{ADMIN}/downloads/cancel", json={"directory": "vae", "name": "x"})

        self.assertEqual((response.status, (await response.json())["code"]), (404, "download_not_found"))
