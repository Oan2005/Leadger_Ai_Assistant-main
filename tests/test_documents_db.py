"""Duplicate-upload checks against a real PostgreSQL: `find_duplicate`, `replace_document` and the
indexes of `app/database/migrations/007_document_duplicates.sql`, on a throwaway database.

    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \
        python -m unittest tests.test_documents_db -v

The suite refuses to run against anything but a local database, because it drops tables.
"""
import os
import sys
import types
import unittest
import uuid
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "app" / "database" / "migrations" / "007_document_duplicates.sql"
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
from psycopg2.errors import UniqueViolation  # noqa: E402

from app.database.crud.documents_crud import (  # noqa: E402
    create_documents, documents, find_duplicate, replace_document,
)

# The live `documents` table as it was before migration 007.
BASE_SCHEMA = """
DROP TABLE IF EXISTS public.documents CASCADE;
CREATE TABLE public.documents (
    document_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id         uuid,
    uploaded_by        uuid,
    filename           text NOT NULL,
    version            integer NOT NULL,
    status             text NOT NULL,
    pinecone_namespace text NOT NULL,
    total_chunks       integer NOT NULL,
    uploaded_at        timestamp DEFAULT now(),
    updated_at         timestamp DEFAULT now(),
    deleted_at         timestamptz
);
"""

COMPANY = str(uuid.uuid4())
OTHER_COMPANY = str(uuid.uuid4())
HASH_A = "a" * 64
HASH_B = "b" * 64


def doc(filename="Leave Policy.pdf", sha=HASH_A, company=COMPANY, version=1, status="ready"):
    return documents(document_id=str(uuid.uuid4()), company_id=company, uploaded_by=str(uuid.uuid4()), filename=filename,
                     version=version, status=status, pinecone_namespace="acme", total_chunks=4,
                     content_sha256=sha)


class DocumentDuplicateDbTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with psycopg2.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cur:
            cur.execute(BASE_SCHEMA)
            # Rows from before the migration have no content hash.
            cur.execute("""INSERT INTO documents (company_id, filename, version, status, pinecone_namespace, total_chunks)
                           VALUES (%s, 'Old Handbook.docx', 1, 'ready', 'acme', 9)""", (COMPANY,))
            sql = MIGRATION.read_text(encoding="utf-8")
            cur.execute(sql)
            cur.execute(sql)  # idempotent
            # Migration 012's column (its other tables need companies and users, not created here).
            cur.execute("ALTER TABLE documents ADD COLUMN restricted boolean NOT NULL DEFAULT false")

    def setUp(self):
        with psycopg2.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM documents WHERE filename <> 'Old Handbook.docx'")

    def status_of(self, document_id):
        with psycopg2.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cur:
            cur.execute("SELECT status, deleted_at IS NOT NULL FROM documents WHERE document_id = %s", (document_id,))
            return cur.fetchone()

    def test_nothing_matches_a_new_document(self):
        create_documents(doc())
        self.assertIsNone(find_duplicate(COMPANY, HASH_B, "Benefits.pdf"))

    def test_the_same_content_under_another_name(self):
        existing = doc()
        create_documents(existing)
        found = find_duplicate(COMPANY, HASH_A, "copy of leave policy.pdf")
        self.assertEqual(found, {"kind": "content", "document_id": existing.document_id, "filename": "Leave Policy.pdf",
                                 "version": 1, "status": "ready", "total_chunks": 4})

    def test_the_same_name_ignores_case(self):
        create_documents(doc())
        self.assertEqual(find_duplicate(COMPANY, HASH_B, "LEAVE POLICY.PDF")["kind"], "filename")

    def test_documents_without_a_hash_match_by_name(self):
        found = find_duplicate(COMPANY, HASH_B, "old handbook.docx")
        self.assertEqual((found["kind"], found["total_chunks"]), ("filename", 9))

    def test_content_wins_over_a_name_match(self):
        same_content = doc(filename="Copy.pdf")
        create_documents(same_content)
        create_documents(doc(sha=HASH_B))
        found = find_duplicate(COMPANY, HASH_A, "Leave Policy.pdf")
        self.assertEqual((found["kind"], found["document_id"]), ("content", same_content.document_id))

    def test_archived_documents_count_and_deleted_or_other_companies_do_not(self):
        create_documents(doc(status="archived"))
        self.assertEqual(find_duplicate(COMPANY, HASH_A, "x.pdf")["status"], "archived")
        self.setUp()
        create_documents(doc(status="deleted"))
        create_documents(doc(company=OTHER_COMPANY))
        self.assertIsNone(find_duplicate(COMPANY, HASH_A, "Leave Policy.pdf"))

    def test_replace_swaps_the_versions_in_one_step(self):
        old = doc()
        create_documents(old)
        new = doc(filename="leave policy.pdf", sha=HASH_B, version=2)
        self.assertTrue(replace_document(old.document_id, new)["success"])
        self.assertEqual(self.status_of(old.document_id), ("deleted", True))
        self.assertEqual(self.status_of(new.document_id), ("ready", False))
        self.assertEqual(find_duplicate(COMPANY, HASH_B, "x")["version"], 2)

    def test_replacing_a_document_that_is_gone_changes_nothing(self):
        old = doc(status="deleted")
        create_documents(old)
        new = doc(sha=HASH_B, version=2)
        self.assertIsNone(replace_document(old.document_id, new))
        self.assertIsNone(self.status_of(new.document_id))

    def test_replace_is_scoped_to_the_company(self):
        other = doc(company=OTHER_COMPANY)
        create_documents(other)
        self.assertIsNone(replace_document(other.document_id, doc(sha=HASH_B, version=2)))
        self.assertEqual(self.status_of(other.document_id), ("ready", False))

    def test_the_indexes_stop_racing_duplicates(self):
        create_documents(doc())
        with self.assertRaises(UniqueViolation):
            create_documents(doc(filename="Other.pdf"))
        with self.assertRaises(UniqueViolation):
            create_documents(doc(filename="LEAVE POLICY.pdf", sha=HASH_B))
        # Deleted rows and other companies are free to repeat both.
        create_documents(doc(status="deleted"))
        create_documents(doc(company=OTHER_COMPANY))

    def test_a_failed_insert_rolls_the_replacement_back(self):
        old, blocker = doc(), doc(filename="Benefits.pdf", sha=HASH_B)
        create_documents(old)
        create_documents(blocker)
        with self.assertRaises(UniqueViolation):
            replace_document(old.document_id, doc(sha=HASH_B, version=2))  # same content as `blocker`
        self.assertEqual(self.status_of(old.document_id), ("ready", False))

    def test_the_hash_must_be_hex_sha256(self):
        with self.assertRaises(psycopg2.errors.CheckViolation):
            create_documents(doc(sha="not-a-hash"))


if __name__ == "__main__":
    unittest.main()
