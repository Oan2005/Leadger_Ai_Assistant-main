"""Reading a document's text: GET /documents/{id}/content, and who may list and read documents."""
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must come before app imports)

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import user_auth
from app.RAG.document_text import sections_from_chunks
from app.RAG.vector_database import pincecone_operations as pinecone_ops
from app.routes import Admin_document_operations as uploads

DOC = "2aeb9ce7-77b6-4116-9b66-38d5571b86fc"


def chunk(i, headings, text):
    return {"chunk_index": float(i), "headings": headings, "text": text}


class SectionTests(unittest.TestCase):
    def test_headings_are_taken_out_of_the_text(self):
        self.assertEqual(
            sections_from_chunks([chunk(0, "Leave > 1. Annual", "Leave\n1. Annual\nYou get 25 days.\nAsk early.")]),
            [{"headings": ["Leave", "1. Annual"], "passages": ["You get 25 days.\nAsk early."]}])

    def test_neighbours_under_the_same_headings_share_a_section(self):
        sections = sections_from_chunks([chunk(0, "A", "A\none"), chunk(1, "A", "A\ntwo"), chunk(2, "B", "B\nthree"),
                                         chunk(3, "A", "A\nfour")])
        self.assertEqual([(s["headings"], s["passages"]) for s in sections],
                         [(["A"], ["one", "two"]), (["B"], ["three"]), (["A"], ["four"])])

    def test_text_without_headings(self):
        self.assertEqual(sections_from_chunks([chunk(0, "Root", "Just text")]), [{"headings": [], "passages": ["Just text"]}])

    def test_bold_markers_and_old_lowercased_text(self):
        self.assertEqual(sections_from_chunks([chunk(0, "**MFA** Policy", "mfa policy\nuse it")]),
                         [{"headings": ["MFA Policy"], "passages": ["use it"]}])

    def test_text_that_only_resembles_the_heading_is_kept_whole(self):
        self.assertEqual(sections_from_chunks([chunk(0, "Leave", "Leaves fall")])[0]["passages"], ["Leaves fall"])

    def test_heading_only_and_empty_chunks(self):
        self.assertEqual(sections_from_chunks([chunk(0, "Title", "Title"), chunk(1, "Root", " ")]),
                         [{"headings": ["Title"], "passages": []}])
        self.assertEqual(sections_from_chunks([]), [])


class FetchTests(unittest.TestCase):
    def test_reads_every_page_and_sorts_by_number(self):
        def page(indexes, token):
            return SimpleNamespace(vectors={f"{DOC}-{i}": SimpleNamespace(metadata=chunk(i, "Root", str(i))) for i in indexes},
                                   pagination=SimpleNamespace(next=token) if token else None)
        with mock.patch.object(pinecone_ops, "index") as index:
            index.fetch_by_metadata.side_effect = [page([10, 2], "more"), page([1, 0], None)]
            chunks = pinecone_ops.fetch_document_chunks(DOC, "acme")
        self.assertEqual([c["text"] for c in chunks], ["0", "1", "2", "10"])
        first, second = [c.kwargs for c in index.fetch_by_metadata.call_args_list]
        self.assertEqual((first["namespace"], first["filter"], first["pagination_token"]),
                         ("acme", {"document_id": {"$eq": DOC}}, None))
        self.assertEqual(second["pagination_token"], "more")


class ReadDocumentTests(unittest.TestCase):
    def setUp(self):
        self.live = mock.MagicMock(return_value={"document_id": DOC, "filename": "Leave.pdf", "version": 2,
                                                 "status": "archived", "namespace": "Acme"})
        self.fetch = mock.MagicMock(return_value=[chunk(0, "Leave", "Leave\n25 days")])
        for target, value in (
            ("get_user_by_id", mock.MagicMock(return_value={"user_id": "u", "company_id": "company-a"})),
            ("get_live_document", self.live),
            ("fetch_document_chunks", self.fetch),
            ("list_company_documents", mock.MagicMock(return_value=[])),
        ):
            p = mock.patch.object(uploads, target, value)
            p.start()
            self.addCleanup(p.stop)

    def client(self, role):
        p = mock.patch.object(user_auth, "get_user_role", return_value=role)
        p.start()
        self.addCleanup(p.stop)
        app = FastAPI()
        app.include_router(uploads.admin_router)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id="u")
        return TestClient(app)

    def test_admins_and_hr_read_the_text(self):
        for role in ("admin", "hr"):
            res = self.client(role).get(f"/documents/{DOC}/content")
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json(), {"document_id": DOC, "filename": "Leave.pdf", "version": 2, "status": "archived",
                                          "sections": [{"headings": ["Leave"], "passages": ["25 days"]}]})
            self.live.return_value["namespace"] = "Acme"
        self.live.assert_called_with("company-a", DOC)
        self.fetch.assert_called_with(DOC, "acme")

    def test_employees_can_neither_list_nor_read(self):
        client = self.client("employee")
        self.assertEqual(client.get("/documents").status_code, 403)
        self.assertEqual(client.get(f"/documents/{DOC}/content").status_code, 403)
        self.fetch.assert_not_called()

    def test_hr_can_list_but_not_change_documents(self):
        client = self.client("hr")
        self.assertEqual(client.get("/documents").status_code, 200)
        for path in ("archive", "unarchive", "delete"):
            self.assertEqual(client.post(f"/{path}/{DOC}").status_code, 403, path)
        self.assertEqual(client.post("/upload", files={"file": ("a.pdf", b"x")}).status_code, 403)

    def test_a_document_that_is_not_the_companys_is_not_found(self):
        self.live.return_value = None
        self.assertEqual(self.client("hr").get(f"/documents/{DOC}/content").status_code, 404)
        self.fetch.assert_not_called()

    def test_a_malformed_id_never_reaches_the_database(self):
        self.assertEqual(self.client("hr").get("/documents/nope/content").status_code, 422)
        self.live.assert_not_called()

    def test_pinecone_being_down_is_a_503(self):
        self.fetch.side_effect = RuntimeError("down")
        with self.assertLogs(uploads.logger, "ERROR"):
            self.assertEqual(self.client("admin").get(f"/documents/{DOC}/content").status_code, 503)


if __name__ == "__main__":
    unittest.main()
