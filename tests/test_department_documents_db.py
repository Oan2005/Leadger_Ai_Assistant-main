"""Phase 4 against a real PostgreSQL: migration 012, departments and their members, which documents
an employee may get answers from, uploads and replacements keeping access, invitations putting
people in departments, and company isolation throughout.

    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \\
        python -m unittest tests.test_department_documents_db -v

The suite refuses to run against anything but a local database, because it drops tables.
"""
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "app" / "database" / "migrations" / "012_department_documents.sql"
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

if not TEST_DATABASE_URL:
    raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable local PostgreSQL database to run these tests.")
if urlparse(TEST_DATABASE_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
    raise RuntimeError("TEST_DATABASE_URL must point at a local database: this suite drops and recreates tables.")

from tests import support  # noqa: E402,F401  (must run before any `app` import)

import psycopg2  # noqa: E402

from app.database.crud import departments_crud as crud  # noqa: E402
from app.database.crud import invitation_crud  # noqa: E402
from app.database.crud.documents_crud import (  # noqa: E402
    create_documents, documents, get_live_document, list_company_documents, replace_document,
)
from app.RAG import document_access  # noqa: E402

# The production tables these queries touch, as they are before migration 012.
SCHEMA = """
DROP TABLE IF EXISTS document_departments, user_departments, departments, invitations, documents,
    users, companies CASCADE;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated; END IF;
END $$;
CREATE TABLE companies (
    company_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_name text NOT NULL,
    created_at timestamp DEFAULT now(), namespace text UNIQUE,
    plan text NOT NULL DEFAULT 'free' CHECK (plan IN ('free', 'pro', 'max')));
CREATE TABLE users (
    user_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid NOT NULL REFERENCES companies,
    full_name text, email text NOT NULL UNIQUE, role text NOT NULL, created_at timestamptz DEFAULT now(), phone text);
CREATE TABLE documents (
    document_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid, uploaded_by uuid,
    filename text NOT NULL, version integer NOT NULL, status text NOT NULL, pinecone_namespace text NOT NULL,
    total_chunks integer NOT NULL, uploaded_at timestamp DEFAULT now(), updated_at timestamp DEFAULT now(),
    deleted_at timestamptz, content_sha256 text, review_by date, reviewed_at timestamptz,
    reviewed_by uuid REFERENCES users (user_id) ON DELETE SET NULL, review_notice text);
CREATE TABLE invitations (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(), email text NOT NULL,
    company_id uuid NOT NULL REFERENCES companies (company_id) ON DELETE CASCADE,
    role text NOT NULL, token_hash text NOT NULL UNIQUE, created_by uuid, expires_at timestamptz NOT NULL,
    accepted_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(), phone text UNIQUE,
    revoked_at timestamptz, revoked_by uuid);
"""


def run_sql(query, params=()):
    with psycopg2.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall() if cur.description else None


def migrate():
    run_sql(MIGRATION.read_text(encoding="utf-8"))


def company(name):
    return run_sql("INSERT INTO companies (company_name, namespace, plan) VALUES (%s, %s, 'max') RETURNING company_id::text",
                   (name, name.lower()))[0][0]


def user(company_id, role, email):
    return run_sql("INSERT INTO users (company_id, full_name, email, role) VALUES (%s, %s, %s, %s) RETURNING user_id::text",
                   (company_id, email.split("@")[0].title(), email, role))[0][0]


def document(company_id, filename, status="ready", restricted=False, department_ids=(), uploaded_by=None):
    data = documents(document_id=str(uuid.uuid4()), company_id=company_id, uploaded_by=uploaded_by or str(uuid.uuid4()),
                     filename=filename, version=1, status=status, pinecone_namespace="ns", total_chunks=3,
                     content_sha256=filename, restricted=restricted, department_ids=list(department_ids))
    create_documents(data)
    return data.document_id


class DbTestCase(unittest.TestCase):
    def setUp(self):
        run_sql(SCHEMA)
        migrate()
        self.acme, self.globex = company("Acme"), company("Globex")
        self.admin = user(self.acme, "admin", "layla@acme.example")
        self.sam = user(self.acme, "employee", "sam@acme.example")
        self.rana = user(self.acme, "employee", "rana@acme.example")
        self.gina = user(self.globex, "employee", "gina@globex.example")
        self.sales = crud.create_department(self.acme, "Sales", self.admin)["department_id"]
        self.managers = crud.create_department(self.acme, "Managers", self.admin)["department_id"]
        self.globex_sales = crud.create_department(self.globex, "Sales", None)["department_id"]

    def visible(self, user_id, company_id=None):
        return set(crud.document_access(company_id or self.acme, user_id)[0])


class MigrationTests(DbTestCase):
    def test_runs_twice_and_locks_the_tables(self):
        migrate()
        for table in ("departments", "user_departments", "document_departments"):
            (rls,), = run_sql("SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", (table,))
            self.assertTrue(rls, table)
            grants = run_sql("SELECT has_table_privilege('anon', %s, 'select'), has_table_privilege('authenticated', %s, 'select')",
                             (table, table))[0]
            self.assertEqual(grants, (False, False), table)

    def test_existing_documents_and_invitations_stay_open_to_everyone(self):
        run_sql("ALTER TABLE documents DROP COLUMN restricted CASCADE; ALTER TABLE invitations DROP COLUMN department_ids")
        run_sql("INSERT INTO documents (company_id, filename, version, status, pinecone_namespace, total_chunks) "
                "VALUES (%s, 'old.pdf', 1, 'ready', 'ns', 1)", (self.acme,))
        migrate()
        self.assertEqual(run_sql("SELECT restricted FROM documents"), [(False,)])
        self.assertEqual(len(self.visible(self.sam)), 1)

    def test_constraints(self):
        for name in ("   ", "x" * 61):
            with self.assertRaises(psycopg2.errors.CheckViolation):
                run_sql("INSERT INTO departments (company_id, name) VALUES (%s, %s)", (self.acme, name))
        with self.assertRaises(psycopg2.errors.UniqueViolation):
            run_sql("INSERT INTO departments (company_id, name) VALUES (%s, ' sales ')", (self.acme,))
        # A department of another company can never be linked, whatever company_id the row claims.
        for row in ((self.sam, self.globex_sales, self.acme), (self.sam, self.sales, self.globex)):
            with self.assertRaises(psycopg2.errors.ForeignKeyViolation):
                run_sql("INSERT INTO user_departments (user_id, department_id, company_id) VALUES (%s, %s, %s)", row)

    def test_deleting_a_company_or_a_member_cleans_up(self):
        crud.set_member_departments(self.acme, self.sam, [self.sales])
        crud.set_member_departments(self.globex, self.gina, [self.globex_sales])
        run_sql("DELETE FROM users WHERE user_id = %s", (self.sam,))
        self.assertEqual(run_sql("SELECT count(*) FROM user_departments WHERE company_id = %s", (self.acme,)), [(0,)])
        run_sql("DELETE FROM users WHERE company_id = %s; DELETE FROM companies WHERE company_id = %s", (self.globex, self.globex))
        self.assertEqual(run_sql("SELECT count(*) FROM departments WHERE company_id = %s", (self.globex,)), [(0,)])
        self.assertEqual(run_sql("SELECT count(*) FROM user_departments"), [(0,)])


class LiveDocumentTests(DbTestCase):
    def test_only_the_companys_own_undeleted_documents(self):
        ready = document(self.acme, "leave.pdf", restricted=True, department_ids=[self.sales])
        archived = document(self.acme, "old.pdf", status="archived")
        deleted = document(self.acme, "gone.pdf", status="deleted")
        self.assertEqual(get_live_document(self.acme, ready),
                         {"document_id": ready, "filename": "leave.pdf", "version": 1, "status": "ready", "namespace": "acme"})
        self.assertEqual(get_live_document(self.acme, archived)["status"], "archived")
        self.assertIsNone(get_live_document(self.acme, deleted))
        self.assertIsNone(get_live_document(self.globex, ready))
        self.assertIsNone(get_live_document(self.acme, str(uuid.uuid4())))


class DepartmentTests(DbTestCase):
    def test_list_counts_members_and_live_documents(self):
        crud.set_member_departments(self.acme, self.sam, [self.sales, self.managers])
        crud.set_member_departments(self.acme, self.rana, [self.sales])
        document(self.acme, "bonus.pdf", restricted=True, department_ids=[self.sales])
        document(self.acme, "gone.pdf", status="deleted", restricted=True, department_ids=[self.sales])
        listed = {d["name"]: (d["members"], d["documents"]) for d in crud.list_departments(self.acme)}
        self.assertEqual(listed, {"Managers": (1, 0), "Sales": (2, 1)})
        self.assertEqual([d["name"] for d in crud.list_departments(self.globex)], ["Sales"])

    def test_names_are_unique_per_company_ignoring_case(self):
        with self.assertRaises(crud.DuplicateDepartment):
            crud.create_department(self.acme, "SALES", self.admin)
        with self.assertRaises(crud.DuplicateDepartment):
            crud.rename_department(self.acme, self.managers, "sales")
        self.assertEqual(crud.rename_department(self.acme, self.sales, "  sales  ")["name"], "sales")

    def test_a_company_has_at_most_so_many_departments(self):
        with mock.patch.object(crud, "MAX_DEPARTMENTS", 2):
            with self.assertRaises(crud.TooManyDepartments):
                crud.create_department(self.acme, "Legal", self.admin)
            crud.create_department(self.globex, "Legal", None)

    def test_another_companys_department_is_not_found(self):
        self.assertIsNone(crud.rename_department(self.acme, self.globex_sales, "Mine"))
        self.assertIsNone(crud.delete_department(self.acme, self.globex_sales))
        self.assertEqual(crud.unknown_departments(self.acme, [self.sales, self.globex_sales]), {self.globex_sales})
        self.assertEqual(crud.unknown_departments(self.acme, []), set())

    def test_members(self):
        self.assertEqual(crud.set_member_departments(self.acme, self.sam, [self.sales, self.managers, self.globex_sales]),
                         [self.managers, self.sales])
        self.assertEqual(crud.set_member_departments(self.acme, self.sam, [self.sales]), [self.sales])
        self.assertEqual(crud.set_member_departments(self.acme, self.rana, []), [])
        self.assertIsNone(crud.set_member_departments(self.acme, self.gina, [self.sales]))
        self.assertEqual(crud.member_departments(self.acme), {self.sam: [self.sales]})
        self.assertEqual(crud.member_departments(self.globex), {})


class AccessTests(DbTestCase):
    def setUp(self):
        super().setUp()
        crud.set_member_departments(self.acme, self.sam, [self.sales])
        self.handbook = document(self.acme, "handbook.pdf")
        self.bonus = document(self.acme, "sales-bonus.pdf", restricted=True, department_ids=[self.sales])
        self.salaries = document(self.acme, "salaries.pdf", restricted=True, department_ids=[self.managers])
        self.board = document(self.acme, "board.pdf", restricted=True)  # admins and HR only
        self.archived = document(self.acme, "old-bonus.pdf", status="archived", restricted=True, department_ids=[self.sales])
        self.deleted = document(self.acme, "deleted.pdf", status="deleted")
        self.globex_doc = document(self.globex, "globex.pdf")

    def test_an_employee_sees_open_documents_and_those_of_their_departments(self):
        visible, hidden = crud.document_access(self.acme, self.sam)
        self.assertEqual(set(visible), {self.handbook, self.bonus})
        self.assertEqual(set(hidden), {self.salaries, self.board, self.archived})
        self.assertEqual(self.visible(self.rana), {self.handbook})

    def test_another_companys_departments_and_documents_never_count(self):
        crud.set_member_departments(self.globex, self.gina, [self.globex_sales])
        self.assertEqual(self.visible(self.gina, self.globex), {self.globex_doc})
        # Asked with the wrong company, a person sees that company's open documents only.
        self.assertEqual(self.visible(self.gina, self.acme), {self.handbook})

    def test_deleting_a_department_never_opens_its_documents(self):
        # The archived version counts too: it can be restored.
        self.assertEqual(crud.delete_department(self.acme, self.sales), {"deleted": True, "documents_admin_only": 2})
        self.assertEqual(self.visible(self.sam), {self.handbook})
        self.assertEqual(run_sql("SELECT restricted FROM documents WHERE document_id = %s", (self.bonus,)), [(True,)])

    def test_changing_a_documents_access(self):
        self.assertEqual(crud.set_document_access(self.acme, self.salaries, True, [self.sales, self.globex_sales]),
                         {"document_id": self.salaries, "restricted": True, "department_ids": [self.sales]})
        self.assertIn(self.salaries, self.visible(self.sam))
        opened = crud.set_document_access(self.acme, self.board, False, [self.managers])
        self.assertEqual(opened["department_ids"], [])
        self.assertIn(self.board, self.visible(self.rana))
        self.assertIsNone(crud.set_document_access(self.acme, self.globex_doc, True, []))
        self.assertIsNone(crud.set_document_access(self.acme, self.deleted, True, []))
        self.assertIn(self.globex_doc, self.visible(self.gina, self.globex))

    def test_the_documents_list_shows_access(self):
        listed = {d["filename"]: (d["restricted"], d["department_ids"]) for d in list_company_documents(self.acme)}
        self.assertEqual(listed["handbook.pdf"], (False, []))
        self.assertEqual(listed["sales-bonus.pdf"], (True, [self.sales]))
        self.assertEqual(listed["board.pdf"], (True, []))
        self.assertNotIn("deleted.pdf", listed)

    def test_through_document_access(self):
        self.assertIsNone(document_access.for_person(self.acme, self.sam, "hr"))
        access = document_access.for_person(self.acme, self.sam, "employee")
        self.assertTrue(access.allows(self.bonus))
        self.assertFalse(access.allows(self.salaries))


class ReplacementTests(DbTestCase):
    def replace(self, old, **access):
        data = documents(document_id=str(uuid.uuid4()), company_id=self.acme, uploaded_by=self.admin,
                         filename="policy.pdf", version=2, status="ready", pinecone_namespace="ns",
                         total_chunks=3, content_sha256="v2", **access)
        self.assertIsNotNone(replace_document(old, data))
        return data.document_id

    def access_of(self, document_id):
        (row,) = [d for d in list_company_documents(self.acme) if d["document_id"] == document_id]
        return row["restricted"], row["department_ids"]

    def test_a_new_version_keeps_the_old_ones_access(self):
        old = document(self.acme, "policy.pdf", restricted=True, department_ids=[self.managers])
        new = self.replace(old)
        self.assertEqual(self.access_of(new), (True, [self.managers]))
        board = document(self.acme, "board.pdf", restricted=True)
        self.assertEqual(self.access_of(self.replace(board)), (True, []))

    def test_a_new_version_that_chooses_its_own_access_gets_it(self):
        old = document(self.acme, "policy.pdf", restricted=True, department_ids=[self.managers])
        new = self.replace(old, restricted=True, department_ids=[self.sales])
        self.assertEqual(self.access_of(new), (True, [self.sales]))

    def test_an_open_document_stays_open(self):
        old = document(self.acme, "policy.pdf")
        self.assertEqual(self.access_of(self.replace(old)), (False, []))

    def test_an_upload_never_links_another_companys_department(self):
        doc = document(self.acme, "bonus.pdf", restricted=True, department_ids=[self.sales, self.globex_sales])
        self.assertEqual(self.access_of(doc), (True, [self.sales]))


class InvitationTests(DbTestCase):
    def invite(self, email, department_ids, token="t1"):
        return invitation_crud.create_invitation(email, self.acme, "employee", token, self.admin, None, department_ids)

    def test_the_invited_person_joins_the_departments_that_still_exist(self):
        self.invite("new@acme.example", [self.sales, self.managers])
        (listed,) = invitation_crud.list_company_invitations(self.acme)
        self.assertEqual(sorted(listed["department_ids"]), sorted([self.sales, self.managers]))
        crud.delete_department(self.acme, self.managers)
        self.assertEqual(invitation_crud.list_company_invitations(self.acme)[0]["department_ids"], [self.sales])
        newcomer = user(self.acme, "employee", "new@acme.example")
        self.assertEqual(crud.join_invitation_departments("t1", newcomer), 1)
        self.assertEqual(crud.member_departments(self.acme), {newcomer: [self.sales]})
        self.assertEqual(crud.join_invitation_departments("t1", newcomer), 0)

    def test_without_departments(self):
        self.invite("plain@acme.example", None)
        self.assertEqual(invitation_crud.list_company_invitations(self.acme)[0]["department_ids"], [])
        self.assertEqual(crud.join_invitation_departments("t1", self.rana), 0)

    def test_someone_of_another_company_never_joins(self):
        self.invite("gina@globex.example", [self.sales])
        self.assertEqual(crud.join_invitation_departments("t1", self.gina), 0)
        self.assertEqual(crud.join_invitation_departments("unknown", self.rana), 0)


if __name__ == "__main__":
    unittest.main()
