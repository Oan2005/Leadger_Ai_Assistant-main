"""O4: nothing blocks the event loop, uploads are isolated, the Docling converter is reused safely.
No database or network.

    python -m unittest tests.test_event_loop -v
"""
import asyncio
import importlib.util
import inspect
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

import anyio.to_thread  # noqa: E402
import httpx  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.routing import APIRoute  # noqa: E402

import main  # noqa: E402
from app.auth import user_auth  # noqa: E402
from app.routes import Admin_document_operations as uploads  # noqa: E402
from app.routes import analysis_metrics_route as analytics  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ADMIN = {"user_id": "admin-a", "company_id": "company-a"}


class Concurrency:
    def __init__(self):
        self.lock, self.active, self.peak, self.threads = threading.Lock(), 0, 0, set()

    def run(self, seconds):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.threads.add(threading.current_thread().name)
        time.sleep(seconds)  # blocking, like Docling
        with self.lock:
            self.active -= 1


def api_routes(routes):
    """Every APIRoute, including those of included routers (nested in this FastAPI version)."""
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        nested = getattr(getattr(route, "original_router", None), "routes", None) or getattr(route, "routes", None)
        if nested:
            yield from api_routes(nested)


def make_app():
    app = FastAPI()
    app.include_router(uploads.admin_router)
    app.include_router(analytics.analysis_chat_route)
    app.add_api_route("/", main.health)

    @app.get("/tokens")
    async def tokens():
        return {"borrowed": anyio.to_thread.current_default_thread_limiter().borrowed_tokens}

    app.dependency_overrides[user_auth.require_admin] = lambda: SimpleNamespace(id="admin-a")
    app.dependency_overrides[user_auth.require_hr_admin] = lambda: SimpleNamespace(id="admin-a")
    return app


class EventLoopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.docling = Concurrency()
        chunks = [SimpleNamespace(id=f"doc-1-{i}") for i in range(2)]
        patches = {
            "get_user_by_id": mock.MagicMock(return_value=ADMIN),
            "get_namespace_by_company_id": mock.MagicMock(return_value={"success": True, "namespace": "acme"}),
            "extract_to_objects": mock.MagicMock(side_effect=lambda path: self.docling.run(0.6) or object()),
            "Parse_Doc_for_Rag": mock.MagicMock(return_value={"vectors": chunks, "document_id": "doc-1"}),
            "embedd_chunks": mock.MagicMock(return_value=[{}, {"id": "a"}, {"id": "b"}]),
            "can_add_to_namespace": mock.MagicMock(return_value=True),
            "insert_chunks": mock.MagicMock(return_value={"upserted_count": 2}),
            "create_documents": mock.MagicMock(return_value={"success": True}),
            "delete_chunks": mock.MagicMock(),
            "find_duplicate": mock.MagicMock(return_value=None),
        }
        for name, value in patches.items():
            p = mock.patch.object(uploads, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=make_app()), base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()

    async def upload(self, name="policy.docx"):
        return await self.client.post("/upload", files={"file": (name, b"PK\x03\x04 docx bytes", "application/octet-stream")})

    async def timed_health_checks(self, n=5, gap=0.1):
        latencies = []
        for _ in range(n):
            await asyncio.sleep(gap)
            start = time.perf_counter()
            res = await self.client.get("/")
            latencies.append(time.perf_counter() - start)
            self.assertEqual(res.status_code, 200)
        return latencies

    async def test_an_upload_does_not_block_other_requests(self):
        start = time.perf_counter()
        upload, health = await asyncio.gather(self.upload(), self.timed_health_checks())
        self.assertEqual(upload.status_code, 200)
        self.assertEqual(upload.json()["total_chunks"], 2)
        self.assertGreaterEqual(time.perf_counter() - start, 0.6)
        self.assertLess(max(health), 0.15)  # previously each waited for the whole upload

    async def test_an_upload_holds_no_request_thread_while_processing(self):
        async def sample():
            await asyncio.sleep(0.3)  # Docling is running now
            return (await self.client.get("/tokens")).json()["borrowed"]

        _, borrowed = await asyncio.gather(self.upload(), sample())
        self.assertEqual(borrowed, 0)

    async def test_uploads_run_one_at_a_time_on_the_ingest_worker(self):
        results = await asyncio.gather(*(self.upload(f"doc-{i}.docx") for i in range(3)))
        self.assertTrue(all(r.status_code == 200 for r in results))
        self.assertEqual(self.docling.peak, 1)
        self.assertEqual(len(self.docling.threads), 1)
        self.assertTrue(next(iter(self.docling.threads)).startswith("ingest"))

    async def test_slow_analytics_does_not_block_other_requests(self):
        slow = mock.MagicMock(side_effect=lambda company_id, since=None: time.sleep(0.6) or {"total": 0})
        with mock.patch.object(analytics, "get_company_analytics", slow), \
                mock.patch.object(analytics, "get_user_by_id", return_value=ADMIN):
            report, health = await asyncio.gather(self.client.get("/analysis"), self.timed_health_checks())
        self.assertEqual(report.json(), {"total": 0})
        self.assertLess(max(health), 0.15)

    def test_only_non_blocking_endpoints_are_coroutines(self):
        coroutines = {route.endpoint.__name__ for route in api_routes(main.app.routes)
                      if inspect.iscoroutinefunction(route.endpoint)}
        self.assertGreater(len(list(api_routes(main.app.routes))), 25)  # really walked every router
        # slack_events only checks a signature and hands the message to a worker thread.
        self.assertEqual(coroutines, {"upload_documents", "health", "slack_events"})


class FakeConverter:
    instances = 0
    usage = Concurrency()

    def __init__(self, format_options=None):
        FakeConverter.instances += 1
        self.format_options = format_options

    def convert(self, path):
        FakeConverter.usage.run(0.05)
        return SimpleNamespace(document=SimpleNamespace(pages={1: None}, path=path))


def load_extraction_module():
    """The real extraction_process.py, with docling replaced by FakeConverter."""
    fake_docling = types.ModuleType("docling.document_converter")
    fake_docling.DocumentConverter = FakeConverter
    fake_docling.PdfFormatOption = fake_docling.ImageFormatOption = SimpleNamespace
    fake_formats = types.ModuleType("docling.datamodel.base_models")
    fake_formats.InputFormat = SimpleNamespace(PDF="pdf", IMAGE="image")
    fake_options = types.ModuleType("docling.datamodel.pipeline_options")
    fake_options.PdfPipelineOptions = fake_options.TesseractCliOcrOptions = SimpleNamespace
    spec = importlib.util.spec_from_file_location(
        "extraction_under_test", ROOT / "app" / "RAG" / "ingestion" / "extraction_process.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, {
            "docling.document_converter": fake_docling, "docling.datamodel.base_models": fake_formats,
            "docling.datamodel.pipeline_options": fake_options}):
        spec.loader.exec_module(module)
    return module


class DoclingConverterTests(unittest.TestCase):
    def setUp(self):
        FakeConverter.instances = 0
        FakeConverter.usage = Concurrency()
        self.module = load_extraction_module()

    def test_converter_is_created_once_and_reused(self):
        docs = [self.module.extract_to_objects(f"/tmp/{i}.docx") for i in range(4)]
        self.assertEqual(FakeConverter.instances, 1)
        self.assertEqual([d.path for d in docs], [f"/tmp/{i}.docx" for i in range(4)])

    def test_concurrent_callers_never_use_the_converter_at_the_same_time(self):
        threads = [threading.Thread(target=self.module.extract_to_objects, args=(f"/tmp/{i}.docx",)) for i in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(FakeConverter.instances, 1)
        self.assertEqual(FakeConverter.usage.peak, 1)
        self.assertEqual(len(FakeConverter.usage.threads), 6)

    def test_scans_are_read_by_tesseract_in_arabic_and_english(self):
        with mock.patch.object(self.module.shutil, "which", return_value="/usr/bin/tesseract"):
            converter = self.module._build_converter()
        self.assertEqual(set(converter.format_options), {"pdf", "image"})
        for option in converter.format_options.values():
            self.assertEqual(option.pipeline_options.ocr_options.lang, ["ara", "eng"])

    def test_without_tesseract_documents_still_convert_and_a_warning_is_logged(self):
        with mock.patch.object(self.module.shutil, "which", return_value=None), \
                self.assertLogs(self.module.logger, "WARNING"):
            converter = self.module._build_converter()
        self.assertIsNone(converter.format_options)


class ScannedPictureTextTests(unittest.TestCase):
    """Text Docling files under a picture on a scanned page must still reach the chunks."""

    def setUp(self):
        from docling_core.types.doc import BoundingBox, DoclingDocument, ProvenanceItem
        from docling_core.types.doc.labels import DocItemLabel
        self.module = load_extraction_module()
        self.doc = doc = DoclingDocument(name="scan")
        prov = lambda page: ProvenanceItem(page_no=page, bbox=BoundingBox(l=0, t=0, r=9, b=9), charspan=(0, 0))
        text = lambda value, page, parent=None: doc.add_text(DocItemLabel.TEXT, value, prov=prov(page), parent=parent)
        text("before", 1)
        caption = text("caption", 1)
        scan = doc.add_picture(prov=prov(1), caption=caption)
        text("Leave Policy", 1, scan)
        text("21 \u064a\u0648\u0645", 1, scan)
        text("after", 1)
        diagram = doc.add_picture(prov=prov(2))
        text("diagram label", 2, diagram)

    def texts(self):
        return [item.text for item, _ in self.doc.iterate_items() if getattr(item, "text", None)]

    def test_text_on_a_scanned_page_is_kept_in_reading_order(self):
        self.assertNotIn("Leave Policy", self.texts())  # what the chunker would have missed
        self.module._keep_text_inside_pictures(self.doc, [1])
        texts = [t for t in self.texts() if t != "caption"]
        self.assertEqual(texts, ["before", "Leave Policy", "21 \u064a\u0648\u0645", "after"])
        self.doc.validate_tree(self.doc.body, self.doc)

    def test_pictures_on_other_pages_are_left_alone(self):
        self.module._keep_text_inside_pictures(self.doc, [1])
        self.assertNotIn("diagram label", self.texts())
        self.assertEqual(len(self.doc.pictures[1].children), 1)


if __name__ == "__main__":
    unittest.main()
