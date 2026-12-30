import re

from aiohttp import web
from aiohttp.test_utils import AioHTTPTestCase

from tests.fakes import FakeHost
from workflow_endpoints.http import add_routes


class PageTest(AioHTTPTestCase):
    async def get_application(self):
        routes = web.RouteTableDef()
        add_routes(routes, FakeHost())
        app = web.Application()
        app.add_routes(routes)
        return app

    async def test_opens_with_or_without_the_trailing_slash(self):
        for path in ("/workflow-endpoints", "/workflow-endpoints/"):
            response = await self.client.get(path)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.content_type, "text/html")
            self.assertEqual(response.url.path, "/workflow-endpoints/")

    async def test_every_file_the_page_uses_is_served(self):
        html = await (await self.client.get("/workflow-endpoints/")).text()
        files = re.findall(r'(?:src|href)="(assets/[^"]+)"', html)

        self.assertTrue(files)
        for file in files:
            response = await self.client.get(f"/workflow-endpoints/{file}")
            self.assertEqual(response.status, 200, file)

    async def test_other_files_are_not_served(self):
        for name in ("missing.js", "..%2f..%2fREADME.md", "index.html"):
            response = await self.client.get(f"/workflow-endpoints/assets/{name}")
            self.assertEqual(response.status, 404, name)
