import asyncio
import re
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from tests.fakes import RouteTestCase

BASE = "/workflow-endpoints"
KEY = "correct-horse-battery"
OPEN = {BASE, f"{BASE}/", f"{BASE}/assets/{{name}}", f"{BASE}/login"}  # the page itself, and where it sends the key


class AccessTest(RouteTestCase):
    async def set_key(self, key=KEY, **options):
        response = await self.client.put(f"{BASE}/admin/key", json={"key": key}, **options)
        return response.status

    def stranger(self):
        """Someone else's browser or program."""
        client = TestClient(self.server)
        self.addAsyncCleanup(client.close)
        return client

    async def ask(self, client, path="/admin/endpoints", **options):
        response = await client.get(BASE + path, **options)
        return response.status, await response.json()

    async def test_everything_is_open_without_a_key(self):
        status, body = await self.ask(self.stranger(), "/admin/key")

        self.assertEqual((status, body), (200, {"set": False}))

    async def test_every_route_needs_the_key(self):
        """New routes are covered without a change here. Only the page itself is open."""
        await self.set_key()
        stranger, checked, opened = self.stranger(), 0, set()

        for route in self.app.router.routes():
            path = route.resource.canonical
            url = re.sub(r"\{[^}]+\}", "x", path)
            method = "GET" if route.method == "*" else route.method
            response = await stranger.request(method, url, json=None if method in ("GET", "HEAD") else {}, allow_redirects=False)
            if path.removeprefix("/api") in OPEN:
                opened.add(path.removeprefix("/api"))
                continue
            self.assertEqual(response.status, 401, f"{method} {path}")
            if method != "HEAD":
                self.assertEqual((await response.json())["code"], "api_key_required")
            checked += 1

        self.assertEqual(opened, OPEN)
        self.assertGreater(checked, 30)

    async def test_the_key_opens_the_api(self):
        await self.set_key()
        stranger = self.stranger()

        for headers in ({"Authorization": f"Bearer {KEY}"}, {"X-API-Key": KEY}):
            self.assertEqual((await self.ask(stranger, headers=headers))[0], 200)
        for headers in ({"Authorization": "Bearer wrong"}, {"X-API-Key": "caf\u00e9"}, {"Authorization": f"Basic {KEY}"}):
            status, body = await self.ask(stranger, headers=headers)
            self.assertEqual(status, 401)
            self.assertEqual(set(body), {"code", "message"})

    async def test_the_page_signs_in_once(self):
        await self.set_key()
        browser = self.stranger()

        wrong = await browser.post(f"{BASE}/login", json={"key": "wrong"})
        self.assertEqual((wrong.status, (await wrong.json())["code"]), (401, "wrong_api_key"))
        self.assertEqual((await self.ask(browser))[0], 401)
        right = await browser.post(f"{BASE}/login", json={"key": KEY})
        self.assertEqual(right.status, 200)

        self.assertEqual((await self.ask(browser))[0], 200)  # by cookie, which images and videos also send
        cookie = right.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertNotIn(KEY, cookie)

    async def test_a_damaged_cookie_is_no_sign_in(self):
        await self.set_key()
        # As raw bytes, because the test client would clean them up.
        reader, writer = await asyncio.open_connection(self.server.host, self.server.port)
        self.addCleanup(writer.close)
        cookie = b"Cookie: workflow_endpoints_session=\xff\xfe"
        writer.write(f"GET {BASE}/admin/endpoints HTTP/1.1\r\nHost: x\r\nConnection: close\r\n".encode() + cookie + b"\r\n\r\n")

        answer = await reader.read()

        self.assertIn(b" 401 ", answer.splitlines()[0])
        self.assertIn(b"api_key_required", answer)

    async def test_the_browser_that_sets_the_key_stays_signed_in(self):
        await self.set_key()

        self.assertEqual(await self.ask(self.client, "/admin/key"), (200, {"set": True}))

    async def test_changing_the_key_signs_everyone_else_out(self):
        await self.set_key()
        browser = self.stranger()
        await browser.post(f"{BASE}/login", json={"key": KEY})

        await self.set_key("another-long-key")

        self.assertEqual((await self.ask(browser))[0], 401)
        self.assertEqual((await self.ask(browser, headers={"X-API-Key": KEY}))[0], 401)
        self.assertEqual((await self.ask(browser, headers={"X-API-Key": "another-long-key"}))[0], 200)

    async def test_removing_the_key_opens_everything_again(self):
        await self.set_key()

        self.assertEqual(await self.set_key(None), 200)

        self.assertEqual((await self.ask(self.stranger()))[0], 200)

    async def test_the_key_and_sign_ins_survive_a_restart(self):
        await self.set_key()
        browser = self.stranger()
        login = await browser.post(f"{BASE}/login", json={"key": KEY})
        cookies = {name: morsel.value for name, morsel in login.cookies.items()}

        async with TestClient(TestServer(self.start_node()), cookies=cookies) as signed_in:
            self.assertEqual((await self.ask(signed_in))[0], 200)
        async with TestClient(TestServer(self.start_node())) as other:
            self.assertEqual((await self.ask(other))[0], 401)

    async def test_the_key_is_never_shown_or_logged(self):
        with self.assertNoLogs("workflow_endpoints"):
            response = await self.client.put(f"{BASE}/admin/key", json={"key": KEY})
        self.assertNotIn(KEY, await response.text())
        self.assertNotIn(KEY, str(await self.ask(self.client, "/admin/key")))
        for file in Path(self.host.directory).glob("*.db*"):
            self.assertNotIn(KEY.encode(), file.read_bytes())

    async def test_keys_that_cannot_work_are_refused(self):
        for key in ("short", "has spaces inside", "caf\u00e9-caf\u00e9-caf\u00e9", 5, "x" * 300):
            self.assertEqual(await self.set_key(key), 400, key)
        self.assertEqual((await self.ask(self.stranger()))[0], 200)
