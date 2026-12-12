"""The production entry point (serve.py): API under /api, the built frontend everywhere else."""
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi.testclient import TestClient  # noqa: E402


class ServeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dist = tempfile.TemporaryDirectory()
        root = Path(cls.dist.name)
        (root / "assets").mkdir()
        (root / "index.html").write_text("<!doctype html><div id=root></div>", encoding="utf-8")
        (root / "assets" / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
        (root / "favicon.svg").write_text("<svg/>", encoding="utf-8")
        os.environ["FRONTEND_DIST"] = cls.dist.name
        # serve.py turns the API docs off before importing main; re-import both, in case another
        # test module already imported main with its docs on.
        os.environ.pop("API_DOCS", None)
        sys.modules.pop("serve", None)
        sys.modules.pop("main", None)
        cls.serve = importlib.import_module("serve")
        # No `with`: the lifespan (database pool) isn't needed for these requests.
        cls.client = TestClient(cls.serve.app)

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("FRONTEND_DIST", None)
        os.environ.pop("API_DOCS", None)
        sys.modules.pop("main", None)
        cls.dist.cleanup()

    def test_the_api_is_under_api(self):
        res = self.client.get("/api/")
        self.assertEqual(res.json(), {"status": "healthy"})

    def test_unknown_api_paths_stay_json_404s(self):
        res = self.client.get("/api/no-such-endpoint")
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.headers["content-type"], "application/json")

    def test_the_app_and_its_deep_links_get_index_html(self):
        for path in ("/", "/documents", "/reset-password?token=abc", "/hr-inbox/"):
            with self.subTest(path=path):
                res = self.client.get(path)
                self.assertEqual(res.status_code, 200)
                self.assertIn("<div id=root>", res.text)

    def test_index_html_is_not_cached_and_assets_are(self):
        self.assertEqual(self.client.get("/documents").headers["cache-control"], "no-cache")
        self.assertEqual(self.client.get("/").headers["cache-control"], "no-cache")  # index.html served directly
        res = self.client.get("/assets/index-abc123.js")
        self.assertEqual(res.status_code, 200)
        self.assertIn("immutable", res.headers["cache-control"])
        self.assertEqual(self.client.get("/favicon.svg").status_code, 200)

    def test_a_missing_asset_is_a_404_not_the_app(self):
        self.assertEqual(self.client.get("/assets/index-old999.js").status_code, 404)
        self.assertEqual(self.client.get("/missing.png").status_code, 404)

    def test_api_docs_are_not_published(self):
        res = self.client.get("/docs")  # falls through to the web app, not Swagger UI
        self.assertNotIn("swagger", res.text.lower())
        self.assertEqual(self.client.get("/openapi.json").status_code, 404)
        # ...and not under /api either (the API app mounted there turns its own docs off).
        self.assertEqual(self.client.get("/api/docs").status_code, 404)
        self.assertEqual(self.client.get("/api/openapi.json").status_code, 404)


if __name__ == "__main__":
    unittest.main()
