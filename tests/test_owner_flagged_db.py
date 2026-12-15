"""The company-owner lookup and the flagged-questions list, against a real PostgreSQL. Skipped unless
TEST_DATABASE_URL points at a throwaway database."""
import os
import unittest
import uuid

from tests import support  # noqa: F401  (must run before any `app` import)

import psycopg2  # noqa: E402

from app.database.crud import company_crud, dashboard_analysis_crud  # noqa: E402

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

SCHEMA = """
DROP TABLE IF EXISTS conversation_analysis, conversation_documents, hr_requests, invitations,
    llm_response_cache, conversations, documents, users, companies CASCADE;
CREATE TABLE companies (
    company_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_name text, namespace text,
    created_at timestamp DEFAULT now());
CREATE TABLE users (
    user_id uuid PRIMARY KEY, company_id uuid REFERENCES companies, full_name text, email text,
    role text, phone text, created_at timestamp DEFAULT now());
CREATE TABLE conversations (
    conversation_id uuid PRIMARY KEY, company_id uuid REFERENCES companies, user_id uuid,
    question text, answer text, confidence float, created_at timestamptz DEFAULT now());
CREATE TABLE conversation_analysis (
    conversation_id uuid REFERENCES conversations, topic text, resolved boolean,
    needs_hr_review boolean, missing_document boolean);
"""


def sql(query, params=()):
    with psycopg2.connect(TEST_DATABASE_URL) as con, con.cursor() as cur:
        cur.execute(query, params)


@unittest.skipUnless(TEST_DATABASE_URL, "TEST_DATABASE_URL is not set")
class OwnerAndFlaggedDbTests(unittest.TestCase):
    def setUp(self):
        sql(SCHEMA)

    def register(self, name):
        owner = str(uuid.uuid4())
        created = company_crud.create_app(
            company_crud.Company(company_name=name, namespace=name), "Owner", f"{name}@x.test", "", owner)
        return str(created["company_id"]), owner

    def add_user(self, company, role, age="0 days"):
        uid = str(uuid.uuid4())
        sql("INSERT INTO users (user_id, company_id, full_name, role, created_at) VALUES (%s, %s, 'U', %s, now() - %s::interval)",
            (uid, company, role, age))
        return uid

    def test_the_owner_is_whoever_registered_the_company(self):
        company, owner = self.register("a")
        other_company, other_owner = self.register("b")
        later_admin = self.add_user(company, "admin")
        self.add_user(company, "employee", age="9 days")

        self.assertEqual(company_crud.get_company_owner_id(company), owner)
        self.assertTrue(company_crud.is_company_owner(owner, company))
        self.assertFalse(company_crud.is_company_owner(later_admin, company))
        self.assertFalse(company_crud.is_company_owner(other_owner, company))
        self.assertIsNone(company_crud.get_company_owner_id(str(uuid.uuid4())))

    def ask(self, company, user, question, resolved, hr, age, analysed=True):
        cid = str(uuid.uuid4())
        sql("INSERT INTO conversations VALUES (%s, %s, %s, %s, 'answer', 0.3, now() - %s::interval)",
            (cid, company, user, question, age))
        if analysed:
            sql("INSERT INTO conversation_analysis VALUES (%s, 'leave', %s, %s, FALSE)", (cid, resolved, hr))

    def test_lists_only_this_companys_flagged_questions_newest_first(self):
        company, owner = self.register("a")
        other, other_owner = self.register("b")
        self.ask(company, owner, "older unresolved", False, False, "2 days")
        self.ask(company, owner, "newer hr", True, True, "1 day")
        self.ask(company, str(uuid.uuid4()), "asker gone", False, True, "3 days")
        self.ask(company, owner, "fine", True, False, "1 hour")
        self.ask(company, owner, "not analysed", None, None, "1 minute", analysed=False)
        self.ask(other, other_owner, "other company", False, True, "1 hour")

        questions = dashboard_analysis_crud.get_flagged_questions(company)["questions"]

        self.assertEqual(
            [(q["question"], q["unresolved"], q["needs_hr_review"], q["employee"]) for q in questions],
            [("newer hr", False, True, "Owner"), ("older unresolved", True, False, "Owner"), ("asker gone", True, True, None)])


if __name__ == "__main__":
    unittest.main()
