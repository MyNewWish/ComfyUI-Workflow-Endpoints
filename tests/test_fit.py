import asyncio
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestServer

from tests.fakes import GB, RouteTestCase, model, node
from tests.graphs import text_to_image

BASE = "/workflow-endpoints"
ADMIN = f"{BASE}/admin"


class FitTest(RouteTestCase):
    """The made-up machine has 16 GB of VRAM and 64 GB of RAM: up to 13.6 fits, up to 54.4 is slow."""

    async def asyncSetUp(self):
        self.sizes = {}  # what Hugging Face says, in bytes
        self.asked = []
        hub = web.Application()
        hub.router.add_get("/x/y/resolve/main/{name}", self.answer)
        self.hub = TestServer(hub)
        await self.hub.start_server()
        self.addAsyncCleanup(self.hub.close)
        self.hugging_face = str(self.hub.make_url("")).rstrip("/")
        await super().asyncSetUp()

    async def answer(self, request):
        name = request.match_info["name"]
        self.asked.append((request.method, name))
        if name not in self.sizes:
            raise web.HTTPForbidden()
        return web.Response(status=302, headers={"X-Linked-Size": str(self.sizes[name]), "Location": "http://127.0.0.1:9/"})

    def add(self, template, **sizes):
        """A template with installed models of these sizes in GB."""
        self.host.add_template(template, *(node(i, models=[model(f"{n}.safetensors")]) for i, n in enumerate(sizes)))
        for name, size in sizes.items():
            self.host.models.add(("checkpoints", f"{name}.safetensors"))
            self.host.model_sizes["checkpoints", f"{name}.safetensors"] = size and int(size * GB)

    async def fit(self, template, client=None):
        response = await (client or self.client).get(f"{ADMIN}/templates")
        return next(t["fit"] for t in (await response.json())["templates"] if t["name"] == template)

    async def level(self, template):
        return (await self.fit(template))["level"]

    async def expose(self, template):
        graph = text_to_image()
        response = await self.client.post(f"{ADMIN}/suggestions", json={"template": template, "graph": graph})
        if response.status != 200:
            return response.status, await response.json()
        body = {"template": template, "graph": graph, "mapping": (await response.json())["mapping"]}
        response = await self.client.post(f"{ADMIN}/endpoints", json=body)
        return response.status, await response.json()

    async def allow(self, template, allowed=True):
        return (await self.client.put(f"{ADMIN}/templates/{template}/override", json={"allowed": allowed})).status

    async def test_the_largest_model_decides(self):
        for size, level in ((13.6, "fits"), (13.7, "slow"), (54.4, "slow"), (54.5, "blocked")):
            name = f"t{size}".replace(".", "_")
            self.add(name, **{f"big{name}": size, f"small{name}": 1})
            self.assertEqual(await self.level(name), level, size)

    async def test_the_numbers_are_shown(self):
        self.add("video", tiny=1, huge=20)

        self.assertEqual(
            await self.fit("video"),
            {
                "level": "slow",
                "reason": "The largest model is bigger than 85% of your GPU's memory, so ComfyUI moves parts of it to and from RAM.",
                "largest": {"name": "huge.safetensors", "bytes": 20 * GB},
                "total_bytes": 21 * GB,
                "fits_up_to": int(13.6 * GB),
                "slow_up_to": int(54.4 * GB),
                "machine": self.host.hardware,
                "overridden": False,
                "run_seconds": None,
            },
        )

    async def test_the_total_is_only_given_when_every_size_is_known(self):
        self.add("odd", huge=20, odd=None)

        self.assertIsNone((await self.fit("odd"))["total_bytes"])

    async def test_a_template_without_models_fits(self):
        self.host.add_template("math")

        self.assertEqual(await self.level("math"), "fits")

    async def test_blocked_templates_cannot_be_downloaded_or_exposed(self):
        self.add("giant", huge=60)

        response = await self.client.post(f"{ADMIN}/downloads", json={"template": "giant"})
        body = await response.json()
        self.assertEqual((response.status, body["code"]), (409, "blocked_for_gpu"))
        self.assertIn("60.0 GB", body["message"])
        status, body = await self.expose("giant")
        self.assertEqual((status, body["code"]), (409, "blocked_for_gpu"))

    async def test_an_override_is_remembered_and_can_be_taken_back(self):
        self.add("giant", huge=60)

        self.assertEqual(await self.allow("giant"), 200)

        fit = await self.fit("giant", await self.restarted())
        self.assertEqual((fit["level"], fit["overridden"]), ("blocked", True))
        self.assertEqual((await self.expose("giant"))[0], 201)
        self.assertEqual(await self.allow("giant", False), 200)
        self.assertFalse((await self.fit("giant"))["overridden"])
        self.assertEqual(await self.allow("nothing"), 404)

    async def test_sizes_of_missing_models_come_from_hugging_face_once(self):
        self.host.add_template("missing", node(1, models=[model("far.safetensors")]))
        self.sizes["far.safetensors"] = 60 * GB
        self.assertEqual(await self.level("missing"), "unknown")

        response = await self.client.post(f"{ADMIN}/sizes")
        self.assertEqual((response.status, await response.json()), (200, {"found": 1, "locked": 0}))

        self.assertEqual(await self.level("missing"), "blocked")
        self.assertEqual(await (await self.client.post(f"{ADMIN}/sizes")).json(), {"found": 0, "locked": 0})
        self.assertEqual(self.asked, [("HEAD", "far.safetensors")])

    async def test_a_download_is_refused_even_if_the_page_never_asked_for_sizes(self):
        self.host.add_template("missing", node(1, models=[model("far.safetensors")]))
        self.sizes["far.safetensors"] = 60 * GB

        response = await self.client.post(f"{ADMIN}/downloads", json={"template": "missing"})

        self.assertEqual((response.status, (await response.json())["code"]), (409, "blocked_for_gpu"))

    async def test_an_unknown_size_is_allowed_with_a_warning(self):
        self.host.add_template("gated", node(1, models=[model("secret.safetensors")]))
        self.assertEqual(await (await self.client.post(f"{ADMIN}/sizes")).json(), {"found": 0, "locked": 0})

        fit = await self.fit("gated")

        self.assertEqual((fit["level"], fit["reason"]), ("unknown", "The size of secret.safetensors is unknown, so it may not fit your GPU."))
        self.assertEqual((await self.client.post(f"{ADMIN}/downloads", json={"template": "gated"})).status, 202)

    async def test_models_with_the_same_name_in_different_folders(self):
        self.add("twins", twin=60)
        self.host.workflows["twins"]["nodes"].append(node(9, models=[model("twin.safetensors", "vae")]))
        self.host.models.add(("vae", "twin.safetensors"))
        self.host.model_sizes["vae", "twin.safetensors"] = GB

        self.assertEqual(await self.level("twins"), "blocked")

    async def test_an_unknown_size_beside_one_that_is_too_large(self):
        self.add("giant", huge=60, odd=None)

        self.assertEqual(await self.level("giant"), "blocked")

    async def test_rules_come_before_the_estimate(self):
        rules = [
            {"model": "small*", "gpu": "*Made-up*", "level": "blocked", "reason": "This GPU can't read the format."},
            {"template": "gi*t", "level": "slow", "reason": "It loads in parts."},
            {"model": "other*", "gpu": "Another GPU", "level": "blocked", "reason": "No."},
        ]
        self.add("picky", small=1)
        self.add("giant", huge=60)
        self.add("other", other=1)

        with mock.patch("workflow_endpoints.fit.RULES", rules):
            picky, giant = await self.fit("picky"), await self.fit("giant")
            self.assertEqual(await self.level("other"), "fits")
            self.assertEqual((await self.expose("picky"))[0], 409)

        self.assertEqual((picky["level"], picky["reason"]), ("blocked", "This GPU can't read the format."))
        self.assertEqual((giant["level"], giant["reason"]), ("slow", "It loads in parts."))

    async def test_a_successful_run_replaces_the_estimate(self):
        self.add("heavy", huge=60)
        await self.allow("heavy")
        await self.expose("heavy")
        await self.allow("heavy", False)
        job = await (await self.client.post(f"{BASE}/v1/templates/heavy/jobs", json={})).json()
        self.assertEqual(await self.level("heavy"), "blocked")
        self.host.queue[job["id"]] = {"status": "succeeded", "outputs": {}, "seconds": 12.5}
        await asyncio.sleep(0.4)

        fit = await self.fit("heavy")

        self.assertEqual((fit["level"], fit["run_seconds"]), ("works", 12.5))
        self.assertEqual((await self.client.post(f"{ADMIN}/downloads", json={"template": "heavy"})).status, 202)
        self.host.workflows["heavy"]["nodes"].append(node(9))  # another version, which hasn't run
        self.assertEqual(await self.fit("heavy", await self.restarted()) | {"reason": ""}, fit | {"level": "blocked", "reason": "", "run_seconds": None})

    async def test_other_machines(self):
        self.add("small", model1=10)
        self.add("large", model2=40)
        for hardware, levels in (
            ({"gpu": None, "vram_bytes": 0, "ram_bytes": 32 * GB}, ("slow", "blocked")),
            ({"gpu": "Shared", "vram_bytes": 48 * GB, "ram_bytes": 0}, ("fits", "fits")),
            (RuntimeError("no driver"), ("unknown", "unknown")),
        ):
            self.host.hardware = hardware
            self.assertEqual((await self.level("small"), await self.level("large")), levels)
        self.host.hardware = {"gpu": None, "vram_bytes": 0, "ram_bytes": 32 * GB}
        self.assertEqual((await self.fit("small"))["reason"], "ComfyUI found no GPU, so everything runs on the processor.")
