import asyncio
import hashlib
import json
import os
import shutil
import threading
from collections import namedtuple
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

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
        self.cdn_requests = []  # (Range, Authorization) of each request for a file's content
        self.hub_tokens = []  # Authorization of each request for a file to Hugging Face itself
        self.size_tokens = []  # the same, for requests that only ask for the size
        self.drops = 0  # how many times the connection is cut half-way
        self.ranges = True
        self.garbled = False  # answers with something that isn't HTTP
        self.gated = {}  # name: token that opens it
        self.accounts = {}  # token: name of the account
        hub, cdn = web.Application(), web.Application()
        hub.router.add_get("/maker/{repo}/resolve/main/{name}", self._redirect)
        hub.router.add_get("/api/whoami-v2", self._whoami)
        cdn.router.add_get("/cdn/{name}", self._file)
        self.server = TestServer(hub)
        self.cdn_server = TestServer(cdn)  # another host, as far as tokens are concerned

    async def start(self):
        await self.server.start_server()
        await self.cdn_server.start_server()
        self.cdn = str(self.cdn_server.make_url("")).rstrip("/")

    async def stop(self):
        await self.server.close()
        await self.cdn_server.close()

    async def _whoami(self, request):
        if self.garbled:
            request.transport.write(b"nonsense\r\n\r\n")
            request.transport.close()
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if token not in self.accounts:
            raise web.HTTPUnauthorized()
        return web.json_response({"name": self.accounts[token], "auth": {"accessToken": {"displayName": "secret name"}}})

    async def _redirect(self, request):
        name = request.match_info["name"]
        token = request.headers.get("Authorization")
        (self.size_tokens if request.method == "HEAD" else self.hub_tokens).append(token)
        if self.garbled:
            request.transport.write(b"nonsense\r\n\r\n")
            request.transport.close()
        if name in self.gated and token != f"Bearer {self.gated[name]}":
            refusal = web.HTTPForbidden if token else web.HTTPUnauthorized
            raise refusal(headers={"X-Error-Code": "GatedRepo"})
        if name not in self.files:
            raise web.HTTPNotFound()
        content = self.files[name]
        etag = self.sha256.get(name, hashlib.sha256(content).hexdigest())
        headers = {"X-Linked-Size": str(len(content)), "X-Linked-Etag": f'"{etag}"', "Location": f"{self.cdn}/cdn/{name}"}
        return web.Response(status=302, headers=headers)

    async def _file(self, request):
        name = request.match_info["name"]
        self.requests.append(name)
        content = self.files[name]
        wanted = request.headers.get("Range")
        self.cdn_requests.append((wanted, request.headers.get("Authorization")))
        headers, status = {}, 200
        if wanted and self.ranges:
            start = int(wanted.removeprefix("bytes=").removesuffix("-"))
            status = 206
            headers["Content-Range"] = f"bytes {start}-{len(content) - 1}/{len(content)}"
            content = content[start:]
        response = web.StreamResponse(status=status, headers={"Content-Length": str(len(content)), **headers})
        await response.prepare(request)
        half = len(content) // 2
        await response.write(content[:half])
        if self.drops:
            self.drops -= 1
            await asyncio.sleep(0.05)  # so that the first half arrives
            request.transport.close()
            return response
        await self.gate.wait()
        await response.write(content[half:])
        return response


class DownloadsTest(RouteTestCase):
    async def asyncSetUp(self):
        self.remote = FakeHuggingFace()
        await self.remote.start()
        self.addAsyncCleanup(self.remote.stop)
        for change in (mock.patch("workflow_endpoints.downloads.RETRY_DELAYS", (0, 0, 0)), mock.patch.dict(os.environ)):
            change.start()
            self.addCleanup(change.stop)
        os.environ.pop("HF_TOKEN", None)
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

    async def interrupted(self, content):
        """A download that gave up half-way, leaving the first half behind."""
        self.add("big", model("a.safetensors"))
        self.remote.files = {"a.safetensors": content}
        self.remote.drops = 4
        await self.download("big")
        return await self.until("a.safetensors", "failed")

    async def test_a_dropped_connection_is_resumed(self):
        self.add("big", model("a.safetensors"))
        self.remote.files = {"a.safetensors": safetensors()}
        self.remote.drops = 2

        await self.download("big")
        await self.until("a.safetensors", "done")

        ranges = [wanted for wanted, _ in self.remote.cdn_requests]
        half = len(safetensors()) // 2
        self.assertEqual(ranges[:2], [None, f"bytes={half}-"])
        self.assertEqual(len(ranges), 3)
        self.assertEqual((self.host.model_folder("checkpoints") / "a.safetensors").read_bytes(), safetensors())

    async def test_giving_up_keeps_what_arrived_and_the_next_try_continues_after_a_restart(self):
        content = safetensors(100_000)
        with mock.patch("workflow_endpoints.downloads.RETRY_DELAYS", ()):
            failed = await self.interrupted(content)
        self.assertIn("continue", failed["error"])
        self.assertEqual((await self.template("big"))["state"], "not_installed")
        self.remote.drops = 0
        self.remote.cdn_requests.clear()

        async with TestClient(TestServer(self.start_node())) as restarted:
            await restarted.post(f"{ADMIN}/downloads", json={"template": "big"})
            while (await self.template("big"))["state"] != "ready":
                await asyncio.sleep(0.01)

        self.assertEqual(self.remote.cdn_requests, [(f"bytes={len(content) // 2}-", None)])
        self.assertEqual(self.files(), ["a.safetensors"])
        self.assertEqual((self.host.model_folder("checkpoints") / "a.safetensors").read_bytes(), content)

    async def test_a_file_that_changed_meanwhile_starts_again(self):
        with mock.patch("workflow_endpoints.downloads.RETRY_DELAYS", ()):
            await self.interrupted(safetensors())
        self.remote.drops = 0
        self.remote.files = {"a.safetensors": safetensors(6000)}
        self.remote.cdn_requests.clear()

        await self.download("big")
        await self.until("a.safetensors", "done")

        self.assertEqual(self.remote.cdn_requests, [(None, None)])
        self.assertEqual(self.files(), ["a.safetensors"])

    async def test_a_server_that_cannot_resume_sends_the_whole_file(self):
        self.add("big", model("a.safetensors"))
        self.remote.files = {"a.safetensors": safetensors()}
        self.remote.drops, self.remote.ranges = 1, False

        await self.download("big")
        await self.until("a.safetensors", "done")

        self.assertEqual((self.host.model_folder("checkpoints") / "a.safetensors").read_bytes(), safetensors())

    async def test_starting_again_counts_the_space_of_the_unfinished_file(self):
        self.add("big", model("a.safetensors"))
        content = safetensors(3_000_000)
        self.remote.files = {"a.safetensors": content}
        self.remote.drops, self.remote.ranges = 1, False
        folder = self.host.model_folder("checkpoints")
        usage = namedtuple("usage", "total used free")

        def disk_usage(_):
            return usage(0, 0, 3_500_000 - sum(f.stat().st_size for f in folder.iterdir()))

        with mock.patch.object(shutil, "disk_usage", disk_usage):
            await self.download("big")
            await self.until("a.safetensors", "done")

    async def test_retries_are_limited_when_nothing_arrives(self):
        self.add("big", model("a.safetensors"))
        self.remote.files = {"a.safetensors": safetensors()}
        with mock.patch.object(self.remote, "cdn", "http://127.0.0.1:9"):
            await self.download("big")
            failed = await self.until("a.safetensors", "failed")

        self.assertIn("connection", failed["error"])
        self.assertEqual(len(self.remote.hub_tokens), 4)  # the first try and three more

    async def test_a_file_that_does_not_fit_is_not_started(self):
        self.add("big", model("a.safetensors"))
        self.remote.files = {"a.safetensors": safetensors(3_000_000)}
        usage = namedtuple("usage", "total used free")(10, 9, 2_000_000)

        with mock.patch.object(shutil, "disk_usage", return_value=usage):
            await self.download("big")
            failed = await self.until("a.safetensors", "failed")

        self.assertIn("needs 3 MB", failed["error"])
        self.assertIn("2 MB", failed["error"])
        self.assertEqual((self.remote.requests, self.files()), ([], []))

    async def test_a_token_opens_gated_files_and_stays_with_hugging_face(self):
        os.environ["HF_TOKEN"] = "hf_secret"
        self.add("gated", model("a.safetensors"))
        self.remote.files = {"a.safetensors": safetensors()}
        self.remote.gated = {"a.safetensors": "hf_secret"}

        await self.download("gated")
        await self.until("a.safetensors", "done")

        self.assertEqual(self.remote.hub_tokens, ["Bearer hf_secret"])
        self.assertEqual(self.remote.size_tokens, ["Bearer hf_secret"])
        self.assertEqual(self.remote.cdn_requests, [(None, None)])

    async def test_a_token_is_not_logged_when_the_answer_is_garbled(self):
        os.environ["HF_TOKEN"] = "hf_secret"
        self.add("one", model("a.safetensors"))
        self.remote.garbled = True

        with self.assertLogs("workflow_endpoints", "DEBUG") as logs:
            await self.download("one")
            failed = await self.until("a.safetensors", "failed")

        self.assertEqual(self.remote.hub_tokens, ["Bearer hf_secret"] * 4)
        self.assertNotIn("hf_secret", str(logs.output) + str(failed))

    async def test_a_gated_file_without_access_says_what_to_do(self):
        self.add("gated", model("a.safetensors"))
        self.remote.files = {"a.safetensors": safetensors()}
        self.remote.gated = {"a.safetensors": "hf_other"}

        for token, advice in ((None, "add an access token"), ("hf_secret", "your token belongs to")):
            if token:
                os.environ["HF_TOKEN"] = token
            with self.assertLogs("workflow_endpoints") as logs:
                await self.download("gated")
                while True:
                    item = (await self.downloads())["a.safetensors"]
                    if item["state"] == "failed":
                        break
                    await asyncio.sleep(0.01)
            self.assertIn(advice, item["error"])
            self.assertEqual(item["link"], "https://huggingface.co/maker/repo")
            self.assertNotIn("hf_secret", str(item) + str(logs.output))
        self.assertEqual(len(self.remote.hub_tokens), 2)  # asking again would not help

    async def token(self, *new):
        """What the page is told about the token, after setting a new one if given."""
        if new:
            response = await self.client.put(f"{ADMIN}/token", json={"token": new[0]})
        else:
            response = await self.client.get(f"{ADMIN}/token")
        return response.status, await response.json()

    async def test_the_page_says_whether_the_token_from_the_environment_works(self):
        self.remote.accounts = {"hf_secret": "ada"}
        nothing = {"source": None, "in_environment": False, "state": None, "account": None}
        self.assertEqual(await self.token(), (200, nothing))

        os.environ["HF_TOKEN"] = "hf_secret"
        found = {"source": "environment", "in_environment": True, "state": "accepted", "account": "ada"}
        self.assertEqual(await self.token(), (200, found))

        os.environ["HF_TOKEN"] = "hf_old"
        self.assertEqual(await self.token(), (200, {**found, "state": "rejected", "account": None}))

    async def test_a_pasted_token_overrides_the_environment_until_it_is_removed(self):
        os.environ["HF_TOKEN"] = "hf_secret"
        self.remote.accounts = {"hf_secret": "ada", "hf_pasted": "grace"}
        self.remote.files = {name: safetensors() for name in ("a.safetensors", "b.safetensors")}
        self.add("one", model("a.safetensors"))
        self.add("two", model("b.safetensors"))

        pasted = {"source": "page", "in_environment": True, "state": "accepted", "account": "grace"}
        self.assertEqual(await self.token(" hf_pasted\n"), (200, pasted))
        self.assertEqual(await self.token(), (200, pasted))
        await self.download("one")
        await self.until("a.safetensors", "done")
        status, body = await self.token(None)
        self.assertEqual((status, body["source"], body["account"]), (200, "environment", "ada"))
        await self.download("two")
        await self.until("b.safetensors", "done")

        self.assertEqual(self.remote.hub_tokens, ["Bearer hf_pasted", "Bearer hf_secret"])
        self.assertEqual(self.remote.cdn_requests, [(None, None)] * 2)

    async def test_a_pasted_token_is_not_saved_or_logged(self):
        self.remote.garbled = True  # so it can't be checked, which must not stop anyone from using it

        with self.assertLogs("workflow_endpoints", "DEBUG") as logs:
            status, body = await self.token("hf_pasted")

        self.assertEqual((status, body["source"], body["state"]), (200, "page", "unknown"))
        saved = b"".join(f.read_bytes() for f in Path(self.host.directory).rglob("*") if f.is_file())
        self.assertNotIn(b"hf_pasted", saved)
        self.assertNotIn("hf_pasted", str(logs.output))

    async def test_a_token_that_cannot_work_is_refused(self):
        self.remote.accounts = {"hf_good": "ada"}
        await self.token("hf_good")

        for token in ("", "hf bad", "hf_b\nad", "hf_b\u00e4d", "x" * 501, 5, "hf_rejected"):
            status, body = await self.token(token)
            self.assertEqual((status, body["param"]), (400, "token"), token)
            self.assertNotIn("hf_", str(body))

        self.assertEqual((await self.token())[1]["account"], "ada")

    async def test_templates_name_the_licences_to_accept(self):
        self.remote.files = {"a.safetensors": safetensors(), "b.safetensors": safetensors()}
        self.remote.gated = {"a.safetensors": "hf_good"}
        self.remote.accounts = {"hf_good": "ada"}
        self.add("gated", model("a.safetensors"))
        self.add("open", model("b.safetensors", url="https://huggingface.co/maker/free/resolve/main/b.safetensors"))

        async def pages():
            counts = await (await self.client.post(f"{ADMIN}/sizes")).json()
            templates = (await (await self.client.get(f"{ADMIN}/templates")).json())["templates"]
            return counts, {t["name"]: t["licence_pages"] for t in templates}

        self.assertEqual(await pages(), ({"found": 1, "locked": 1}, {"gated": ["https://huggingface.co/maker/repo"], "open": []}))
        await self.token("hf_good")
        self.assertEqual(await pages(), ({"found": 1, "locked": 0}, {"gated": [], "open": []}))
        await self.token(None)  # the size is known by now, but the access is gone
        self.assertEqual(await pages(), ({"found": 0, "locked": 1}, {"gated": ["https://huggingface.co/maker/repo"], "open": []}))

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
