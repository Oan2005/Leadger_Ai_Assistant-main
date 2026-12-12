"""Deleting a company against a real PostgreSQL with the live database's foreign-key rules.

conversations, documents and users reference companies with NO ACTION, so the old bare
DELETE FROM companies failed for any company that had asked a question or uploaded a file. The
schema below keeps only the key columns, with the ON DELETE rules read from the live database
(information_schema, 2026-12-12).

    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \\
        python -m unittest tests.test_company_deletion_db -v

The suite refuses to run against anything but a local database, because it drops tables.
"""
import os
import sys
import types
import unittest
import uuid
from unittest import mock
from urllib.parse import urlparse

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

if not TEST_DATABASE_URL:
    raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable local PostgreSQL database to run these tests.")
if urlparse(TEST_DATABASE_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
    raise RuntimeError("TEST_DATABASE_URL must point at a local database: this suite drops and recreates tables.")

os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["RATE_LIMITS_ENABLED"] = "false"
if "app.RAG.vector_database.pinecone_client" not in sys.modules:
    _pinecone_stub = types.ModuleType("app.RAG.vector_database.pinecone_client")
    _pinecone_stub.pc = mock.MagicMock()
    _pinecone_stub.index = mock.MagicMock()
    _pinecone_stub.create_namespace = mock.MagicMock(return_value=True)
    _pinecone_stub.connect_to_namespace = mock.MagicMock()
    sys.modules["app.RAG.vector_database.pinecone_client"] = _pinecone_stub

import psycopg2  # noqa: E402

from app.database.crud import company_crud  # noqa: E402

SCHEMA = """
DROP TABLE IF EXISTS conversation_analysis, conversation_documents, hr_requests, invitations,
    llm_response_cache, conversations, documents, users, companies CASCADE;
CREATE TABLE companies (
    company_id uuid PRIMARY KEY, company_name text, namespace text, created_at timestamp DEFAULT now());
CREATE TABLE users (
    user_id uuid PRIMARY KEY, company_id uuid REFERENCES companies (company_id), email text);
CREATE TABLE documents (
    document_id uuid PRIMARY KEY, company_id uuid REFERENCES companies (company_id),
    uploaded_by uuid REFERENCES users (user_id));
CREATE TABLE conversations (
    conversation_id uuid PRIMARY KEY, company_id uuid REFERENCES companies (company_id),
    user_id uuid REFERENCES users (user_id) ON DELETE CASCADE);
CREATE TABLE conversation_analysis (
    conversation_id uuid REFERENCES conversations (conversation_id));
CREATE TABLE conversation_documents (
    conversation_id uuid REFERENCES conversations (conversation_id),
    document_id uuid REFERENCES documents (document_id));
CREATE TABLE hr_requests (
    request_id uuid PRIMARY KEY, company_id uuid REFERENCES companies (company_id) ON DELETE CASCADE,
    user_id uuid REFERENCES users (user_id) ON DELETE CASCADE,
    handled_by uuid REFERENCES users (user_id) ON DELETE SET NULL);
CREATE TABLE invitations (
    invitation_id uuid PRIMARY KEY, company_id uuid REFERENCES companies (company_id) ON DELETE CASCADE);
CREATE TABLE llm_response_cache (
    cache_id uuid PRIMARY KEY, company_id uuid REFERENCES companies (company_id) ON DELETE CASCADE);
"""

TABLES = ("companies", "users", "documents", "conversations", "conversation_analysis",
          "conversation_documents", "hr_requests", "invitations", "llm_response_cache")


def _id():
    return str(uuid.uuid4())


class CompanyDeletionDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with psycopg2.connect(TEST_DATABASE_URL) as con, con.cursor() as cur:
            cur.execute(SCHEMA)

    def setUp(self):
        with psycopg2.connect(TEST_DATABASE_URL) as con, con.cursor() as cur:
            cur.execute("TRUNCATE " + ", ".join(TABLES) + " CASCADE")
        self.index = mock.MagicMock()
        patcher = mock.patch.object(company_crud, "index", self.index)
        patcher.start()
        self.addCleanup(patcher.stop)

    def seed_company(self, name):
        """A company that has used everything: two members, a document, an analysed question that
        cited the document, an HR request handled by the admin, an invitation and a cached answer."""
        company, admin, employee = _id(), _id(), _id()
        document, conversation = _id(), _id()
        with psycopg2.connect(TEST_DATABASE_URL) as con, con.cursor() as cur:
            cur.execute("INSERT INTO companies VALUES (%s, %s, %s)", (company, name, name))
            cur.execute("INSERT INTO users VALUES (%s, %s, 'admin@x.test'), (%s, %s, 'emp@x.test')",
                        (admin, company, employee, company))
            cur.execute("INSERT INTO documents VALUES (%s, %s, %s)", (document, company, admin))
            cur.execute("INSERT INTO conversations VALUES (%s, %s, %s)", (conversation, company, employee))
            cur.execute("INSERT INTO conversation_analysis VALUES (%s)", (conversation,))
            cur.execute("INSERT INTO conversation_documents VALUES (%s, %s)", (conversation, document))
            cur.execute("INSERT INTO hr_requests VALUES (%s, %s, %s, %s)", (_id(), company, employee, admin))
            cur.execute("INSERT INTO invitations VALUES (%s, %s)", (_id(), company))
            cur.execute("INSERT INTO llm_response_cache VALUES (%s, %s)", (_id(), company))
        return company, {admin, employee}

    def count(self, table):
        with psycopg2.connect(TEST_DATABASE_URL) as con, con.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {table}")
            return cur.fetchone()[0]

    def test_deletes_a_company_that_has_used_everything(self):
        company, members = self.seed_company("acme")

        result = company_crud.delete_company(company)

        self.assertTrue(result["success"], result)
        self.assertEqual(set(result["user_ids"]), members)  # for the caller to delete their sign-ins
        for table in TABLES:
            self.assertEqual(self.count(table), 0, table)
        self.index.delete_namespace.assert_called_once_with(name="acme")

    def test_other_companies_are_untouched(self):
        company, _ = self.seed_company("acme")
        self.seed_company("globex")

        self.assertTrue(company_crud.delete_company(company)["success"])

        for table in TABLES:
            self.assertEqual(self.count(table), 1 if table not in ("users",) else 2, table)

    def test_a_missing_company_is_reported_not_raised(self):
        result = company_crud.delete_company(_id())
        self.assertEqual(result, {"success": False, "message": "Company not found."})
        self.index.delete_namespace.assert_not_called()

    def test_signup_rollback_after_the_admin_was_already_removed(self):
        # _rollback_signup deletes the Auth user first, which cascades to the users row.
        company = _id()
        with psycopg2.connect(TEST_DATABASE_URL) as con, con.cursor() as cur:
            cur.execute("INSERT INTO companies VALUES (%s, 'new', 'new')", (company,))

        result = company_crud.delete_company(company, delete_vectors=False)

        self.assertTrue(result["success"], result)
        self.assertEqual(result["user_ids"], [])
        self.assertEqual(self.count("companies"), 0)
        self.index.delete_namespace.assert_not_called()


if __name__ == "__main__":
    unittest.main()
