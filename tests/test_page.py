import re

from tests.fakes import RouteTestCase


class PageTest(RouteTestCase):
    async def test_opens_with_or_without_the_trailing_slash(self):
        for path in ("/workflow-endpoints", "/workflow-endpoints/"):
            response = await self.client.get(path)
            self.assertEqual(response.status, 200)
            self.assertEqual(response.content_type, "text/html")
            self.assertEqual(response.url.path, "/workflow-endpoints/")

    async def test_every_file_the_page_uses_is_served(self):
        html = await (await self.client.get("/workflow-endpoints/")).text()
        files = re.findall(r'(?:src|href)="(assets/[^"]+)"', html)
        for file in files:  # grows while scripts import others
            text = await (await self.client.get(f"/workflow-endpoints/{file}")).text()
            files += [f"assets/{name}" for name in re.findall(r'from "\./([^"]+)"', text) if f"assets/{name}" not in files]

        self.assertTrue(files)
        for file in files:
            response = await self.client.get(f"/workflow-endpoints/{file}")
            self.assertEqual(response.status, 200, file)

    async def test_other_files_are_not_served(self):
        for name in ("missing.js", "..%2f..%2fREADME.md", "index.html"):
            response = await self.client.get(f"/workflow-endpoints/assets/{name}")
            self.assertEqual(response.status, 404, name)

    async def test_the_converter_isolates_comfyui_before_any_of_its_code_runs(self):
        response = await self.client.get("/workflow-endpoints/converter")
        html = await response.text()

        self.assertEqual(response.content_type, "text/html")
        self.assertLess(html.index("isolate"), html.index("app.js"))

    async def test_the_converter_never_runs_without_isolation(self):
        self.host.frontend_html = lambda: "<script src='app.js'></script>"

        response = await self.client.get("/workflow-endpoints/converter")

        self.assertEqual(response.status, 500)
        self.assertEqual((await response.json())["code"], "converter_unavailable")
