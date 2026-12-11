"""Company deletion removes the Pinecone namespace with the SDK's keyword-only call, and Pinecone
errors are recognised by their HTTP status. The shared test stub is a MagicMock that accepts any
call, which is how a positional delete_namespace(namespace) went unnoticed: these tests use a fake
index with the real SDK's keyword-only signature."""
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from pinecone.errors.exceptions import NotFoundError  # noqa: E402

from app.database.crud import company_crud  # noqa: E402
from app.RAG.vector_database.pinecone_errors import http_status  # noqa: E402


class KeywordOnlyIndex:
    """Mirrors pinecone v10: Index.delete_namespace(*, name, timeout=None)."""

    def __init__(self, error=None):
        self.deleted, self.error = [], error

    def delete_namespace(self, *, name, timeout=None):
        if self.error:
            raise self.error
        self.deleted.append(name)


class HttpStatusTests(unittest.TestCase):
    def test_sdk_v10_errors(self):
        self.assertEqual(http_status(NotFoundError()), 404)

    def test_older_style_and_unknown_errors(self):
        self.assertEqual(http_status(SimpleNamespace(status=409)), 409)
        self.assertIsNone(http_status(RuntimeError("network down")))


class DeleteCompanyTests(unittest.TestCase):
    def setUp(self):
        self.cursor = mock.MagicMock()
        self.cursor.fetchone.return_value = ("company-1",)
        conn = mock.MagicMock()
        conn.cursor.return_value.__enter__.return_value = self.cursor
        connect = mock.MagicMock()
        connect.return_value.__enter__.return_value = conn
        for p in [
            mock.patch.object(company_crud, "check_company_existence", return_value=True),
            mock.patch.object(company_crud, "get_namespace_by_company_id", return_value={"namespace": "Acme"}),
            mock.patch.object(company_crud, "connect_to_database", connect),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def delete(self, index):
        with mock.patch.object(company_crud, "index", index):
            return company_crud.delete_company("company-1")

    def deleted_company_row(self):
        return any("DELETE FROM companies" in c.args[0] for c in self.cursor.execute.call_args_list)

    def test_deletes_the_namespace_and_the_company(self):
        index = KeywordOnlyIndex()
        self.assertTrue(self.delete(index)["success"])
        self.assertEqual(index.deleted, ["acme"])
        self.assertTrue(self.deleted_company_row())

    def test_a_missing_namespace_does_not_block_deletion(self):
        self.assertTrue(self.delete(KeywordOnlyIndex(error=NotFoundError()))["success"])
        self.assertTrue(self.deleted_company_row())

    def test_other_pinecone_errors_keep_the_company(self):
        result = self.delete(KeywordOnlyIndex(error=RuntimeError("pinecone down")))
        self.assertFalse(result["success"])
        self.assertFalse(self.deleted_company_row())


if __name__ == "__main__":
    unittest.main()
