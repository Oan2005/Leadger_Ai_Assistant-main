"""Phase 3 against a real PostgreSQL: migration 011, saving and editing approved answers, company
isolation, what chat reads for matching (plan, language, active), use counts, and the links shown
on the flagged questions and HR inbox pages.

    TEST_DATABASE_URL=postgresql://postgres:test@127.0.0.1:55432/leadger_test \\
        python -m unittest tests.test_approved_answers_db -v

The suite refuses to run against anything but a local database, because it drops tables.
"""
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "app" / "database" / "migrations"
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

if not TEST_DATABASE_URL:
    raise unittest.SkipTest("Set TEST_DATABASE_URL to a disposable local PostgreSQL database to run these tests.")
if urlparse(TEST_DATABASE_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
    raise RuntimeError("TEST_DATABASE_URL must point at a local database: this suite drops and recreates tables.")

from tests import support  # noqa: E402,F401  (must run before any `app` import)

import numpy as np  # noqa: E402
import psycopg2  # noqa: E402

from app import usage_limits  # noqa: E402
from app.database.crud import approved_answers_crud as crud  # noqa: E402
from app.database.crud import hr_requests_crud  # noqa: E402
from app.database.crud.conversation_crud import create_conversation  # noqa: E402
from app.database.crud.dashboard_analysis_crud import get_flagged_questions  # noqa: E402
from app.RAG import approved_answers as aa  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402

# The production tables these queries touch, as they are before migration 011.
SCHEMA = """
DROP TABLE IF EXISTS approved_answer_questions, approved_answers, conversation_analysis, hr_requests,
    conversations, users, companies CASCADE;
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
CREATE TABLE conversations (
    conversation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), company_id uuid REFERENCES companies ON DELETE CASCADE,
    session_id uuid, question text, answer text, response_time_ms integer, confidence real,
    prompt_tokens integer DEFAULT 0, completion_tokens integer DEFAULT 0,
    cached boolean DEFAULT false, created_at timestamptz DEFAULT now(), user_id uuid);
CREATE TABLE conversation_analysis (
    analysis_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), conversation_id uuid, topic text, department text,
    sentiment text, resolved boolean, needs_hr_review boolean, missing_document boolean,
    analyzed_at timestamptz DEFAULT now());
"""


def run_sql(query, params=()):
    with psycopg2.connect(TEST_DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall() if cur.description else None


def migrate(*numbers):
    for number in numbers:
        (path,) = MIGRATIONS.glob(f"{number:03d}_*.sql")
        run_sql(path.read_text(encoding="utf-8"))


def company(name, plan="pro"):
    return run_sql("INSERT INTO companies (company_name, namespace, plan) VALUES (%s, %s, %s) RETURNING company_id::text",
                   (name, name.lower(), plan))[0][0]


def user(company_id, role, email, name):
    return run_sql("INSERT INTO users (company_id, full_name, email, role) VALUES (%s, %s, %s, %s) RETURNING user_id::text",
                   (company_id, name, email, role))[0][0]


def conversation(company_id, user_id, text, flagged=True):
    conversation_id = run_sql("""INSERT INTO conversations (company_id, user_id, question, answer)
                                 VALUES (%s, %s, %s, 'Not sure.') RETURNING conversation_id::text""",
                              (company_id, user_id, text))[0][0]
    run_sql("INSERT INTO conversation_analysis (conversation_id, topic, resolved, needs_hr_review, missing_document) "
            "VALUES (%s, 'annual_leave', %s, false, true)", (conversation_id, not flagged))
    return conversation_id


def q(text, *vector):
    return crud.NewQuestion(text, aa.normalize(text), aa.unit(vector or (1.0, 0.0, 0.0)))


class DbTestCase(unittest.TestCase):
    def setUp(self):
        run_sql(SCHEMA)
        migrate(6, 11)  # 006 creates hr_requests
        self.acme = company("Acme")
        self.globex = company("Globex")
        self.hana = user(self.acme, "hr", "hana@acme.example", "Hana Aziz")
        self.layla = user(self.acme, "admin", "layla@acme.example", "Layla Haddad")
        self.sam = user(self.acme, "employee", "sam@acme.example", "Sam Reed")
        self.gina = user(self.globex, "hr", "gina@globex.example", "Gina Park")

    def save(self, company_id=None, questions=None, answer="Yes, up to 5 days.", language="en", by=None, **source):
        return crud.create_answer(company_id or self.acme, by or self.hana, language, answer,
                                  questions or [q("Can I carry over annual leave?")], **source)


class MigrationTests(DbTestCase):
    def test_runs_twice_and_locks_the_tables(self):
        migrate(11)
        for table in ("approved_answers", "approved_answer_questions"):
            rls, = run_sql("SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", (table,))[0]
            self.assertTrue(rls)
            grants = run_sql("SELECT has_table_privilege('anon', %s, 'select'), has_table_privilege('authenticated', %s, 'select')",
                             (table, table))[0]
            self.assertEqual(grants, (False, False))

    def test_constraints(self):
        bad = [
            ("INSERT INTO approved_answers (company_id, language, answer) VALUES (%s, 'fr', 'A')", (self.acme,)),
            ("INSERT INTO approved_answers (company_id, language, answer) VALUES (%s, 'en', '  ')", (self.acme,)),
        ]
        for sql, params in bad:
            with self.assertRaises(psycopg2.errors.CheckViolation):
                run_sql(sql, params)

    def test_deleting_a_company_or_an_answer_cleans_up(self):
        saved = self.save()
        turn = conversation(self.acme, self.sam, "Can I carry over annual leave?")
        run_sql("UPDATE conversations SET approved_answer_id = %s WHERE conversation_id = %s", (saved["answer_id"], turn))
        crud.delete_answer(self.acme, saved["answer_id"])
        self.assertEqual(run_sql("SELECT approved_answer_id FROM conversations")[0][0], None)
        self.assertEqual(run_sql("SELECT COUNT(*) FROM approved_answer_questions")[0][0], 0)
        self.save()
        run_sql("DELETE FROM conversation_analysis; DELETE FROM conversations; DELETE FROM users WHERE company_id = %s; "
                "DELETE FROM companies WHERE company_id = %s", (self.acme, self.acme))
        self.assertEqual(run_sql("SELECT COUNT(*) FROM approved_answers")[0][0], 0)


class CrudTests(DbTestCase):
    def test_save_list_and_read_back(self):
        saved = self.save(questions=[q("Can I carry over annual leave?"), q("Does annual leave roll over?")])
        self.assertEqual(saved["questions"], ["Can I carry over annual leave?", "Does annual leave roll over?"])
        self.assertEqual((saved["language"], saved["active"], saved["use_count"]), ("en", True, 0))
        self.assertEqual((saved["created_by"], saved["updated_by"]), ("Hana Aziz", "Hana Aziz"))
        (listed,) = crud.list_answers(self.acme)
        self.assertEqual(listed["answer_id"], saved["answer_id"])
        self.assertEqual(crud.list_answers(self.globex), [])

    def test_one_question_has_one_answer_per_company(self):
        self.save()
        with self.assertRaises(crud.DuplicateQuestion) as e:
            self.save(questions=[q("Other?"), q("can i carry over annual leave")], answer="No.")
        self.assertEqual(e.exception.question, "Can I carry over annual leave?")
        self.assertEqual(len(crud.list_answers(self.acme)), 1)  # nothing half-saved
        self.save(company_id=self.globex, by=self.gina)  # another company may have its own

    def test_update_replaces_questions_and_keeps_the_rest(self):
        saved = self.save(questions=[q("Can I carry over annual leave?"), q("Does annual leave roll over?")])
        updated = crud.update_answer(self.acme, saved["answer_id"], self.layla, questions=[q("Can unused annual leave be carried over?")])
        self.assertEqual(updated["questions"], ["Can unused annual leave be carried over?"])
        self.assertEqual((updated["answer"], updated["created_by"], updated["updated_by"]), (saved["answer"], "Hana Aziz", "Layla Haddad"))
        updated = crud.update_answer(self.acme, saved["answer_id"], self.layla, active=False, answer="Yes, up to 5 days by 31 March.")
        self.assertEqual((updated["active"], updated["answer"]), (False, "Yes, up to 5 days by 31 March."))
        self.assertEqual(updated["questions"], ["Can unused annual leave be carried over?"])

    def test_an_update_cannot_take_another_answers_question(self):
        self.save()
        other = self.save(questions=[q("Can I buy extra leave?")], answer="No.")
        with self.assertRaises(crud.DuplicateQuestion):
            crud.update_answer(self.acme, other["answer_id"], self.hana, questions=[q("Can I carry over annual leave?")])
        self.assertEqual(crud.get_answer(self.acme, other["answer_id"])["questions"], ["Can I buy extra leave?"])

    def test_another_companys_answer_is_never_found(self):
        saved = self.save()
        self.assertIsNone(crud.get_answer(self.globex, saved["answer_id"]))
        self.assertIsNone(crud.update_answer(self.globex, saved["answer_id"], self.gina, active=False))
        self.assertFalse(crud.delete_answer(self.globex, saved["answer_id"]))
        self.assertTrue(crud.get_answer(self.acme, saved["answer_id"])["active"])

    def test_sources_must_be_in_the_company(self):
        turn = conversation(self.acme, self.sam, "Can I carry over leave?")
        self.assertEqual(crud.conversation_question(self.acme, turn), "Can I carry over leave?")
        self.assertIsNone(crud.conversation_question(self.globex, turn))
        request, _ = hr_requests_crud.create_request(self.acme, self.sam, "Can I buy leave?", None)
        self.assertTrue(crud.request_in_company(self.acme, str(request["request_id"])))
        self.assertFalse(crud.request_in_company(self.globex, str(request["request_id"])))


class MatchingTests(DbTestCase):
    def setUp(self):
        super().setUp()
        self.carry = self.save(questions=[q("Can I carry over annual leave?", 1, 0, 0), q("Does annual leave roll over?", 0.9, 0.1, 0)])
        self.arabic = self.save(questions=[q("هل يمكنني ترحيل الإجازة السنوية؟", 0, 1, 0)], answer="نعم، حتى 5 أيام.", language="ar")
        self.off = self.save(questions=[q("Can I buy extra leave?", 0, 0, 1)], answer="No.")
        crud.update_answer(self.acme, self.off["answer_id"], self.hana, active=False)
        self.save(company_id=self.globex, by=self.gina, questions=[q("Can I carry over annual leave?")], answer="Globex: no.")
        p = mock.patch.object(usage_limits, "_ENABLED", True)
        p.start()
        self.addCleanup(p.stop)

    def test_chat_reads_the_active_answers_of_the_company_in_the_language(self):
        (english,) = crud.answers_for_matching(self.acme, "en")
        self.assertEqual((english.answer_id, english.answer), (self.carry["answer_id"], "Yes, up to 5 days."))
        self.assertEqual([p.question for p in english.phrasings], ["Can I carry over annual leave?", "Does annual leave roll over?"])
        self.assertAlmostEqual(float(np.linalg.norm(english.phrasings[0].embedding)), 1.0, places=5)
        (arabic,) = crud.answers_for_matching(self.acme, "ar")
        self.assertEqual(arabic.answer, "نعم، حتى 5 أيام.")
        (globex,) = crud.answers_for_matching(self.globex, "en")
        self.assertEqual(globex.answer, "Globex: no.")

    def test_nothing_on_the_free_plan_unless_plan_limits_are_off(self):
        run_sql("UPDATE companies SET plan = 'free' WHERE company_id = %s", (self.acme,))
        self.assertEqual(crud.answers_for_matching(self.acme, "en"), [])
        with mock.patch.object(usage_limits, "_ENABLED", False):
            self.assertEqual(len(crud.answers_for_matching(self.acme, "en")), 1)
        self.assertEqual(crud.answers_for_matching("00000000-0000-0000-0000-000000000000", "en"), [])

    def test_find_and_record_use(self):
        with mock.patch.object(aa, "ENABLED", True):
            hit = aa.find(self.acme, "can i carry over annual leave", aa.unit((0, 0, 1)), "en")
            self.assertEqual((hit.answer_id, hit.kind), (self.carry["answer_id"], "exact"))
            self.assertIsNone(aa.find(self.acme, "Can I buy extra leave?", aa.unit((0, 0, 1)), "en"))  # turned off
            self.assertIsNone(aa.find(self.acme, "can i carry over annual leave", aa.unit((1, 0, 0)), "ar"))
        crud.record_use(self.acme, hit.answer_id)
        crud.record_use(self.globex, hit.answer_id)  # another company's id changes nothing
        used = crud.get_answer(self.acme, hit.answer_id)
        self.assertEqual(used["use_count"], 1)
        self.assertIsNotNone(used["last_used_at"])

    def test_chat_retrieval_with_a_real_database(self):
        user_row = SimpleNamespace(id=self.sam)
        with mock.patch.object(aa, "ENABLED", True), \
                mock.patch.object(chat, "_caller_namespace", return_value="acme"), \
                mock.patch.object(chat, "encoder_model", SimpleNamespace(encode=lambda text: np.array([0.0, 0.0, 1.0]))), \
                mock.patch.object(chat.retrieval, "pinecone_query", side_effect=AssertionError("no search")):
            company_id, _, docs, cache_request, _, hit = chat._retrieve("Can I carry over annual leave?", user_row)
        self.assertEqual((str(company_id), docs, cache_request, hit.answer_id), (self.acme, [], None, self.carry["answer_id"]))


class LinkTests(DbTestCase):
    def test_conversations_record_the_approved_answer_they_got(self):
        saved = self.save()
        with_answer = create_conversation(self.acme, None, self.sam, "Q?", "A.", 5, 1.0, 0, 0, False,
                                          approved_answer_id=saved["answer_id"])
        without = create_conversation(self.acme, None, self.sam, "Q?", "A.", 5, 0.9, 0, 0, False)
        rows = dict(run_sql("SELECT conversation_id, approved_answer_id::text FROM conversations"))
        self.assertEqual(rows[with_answer["conversation_id"]], saved["answer_id"])
        self.assertIsNone(rows[without["conversation_id"]])

    def test_flagged_questions_and_hr_requests_show_the_answer_made_from_them(self):
        turn = conversation(self.acme, self.sam, "Can I carry over annual leave?")
        other = conversation(self.acme, self.sam, "Where do I park?")
        saved = self.save(source_conversation_id=turn)
        flagged = {f["conversation_id"]: f["approved_answer_id"] for f in get_flagged_questions(self.acme)["questions"]}
        self.assertEqual(flagged, {turn: saved["answer_id"], other: None})

        request, _ = hr_requests_crud.create_request(self.acme, self.sam, "Can I buy leave?", None)
        hr_requests_crud.handle_request(str(request["request_id"]), self.acme, self.hana, "No, but unpaid leave is possible.")
        reused = self.save(questions=[q("Can I buy extra leave?")], answer="No.", source_request_id=str(request["request_id"]))
        (queued,) = hr_requests_crud.list_for_company(self.acme)
        self.assertEqual(queued["approved_answer_id"], reused["answer_id"])


if __name__ == "__main__":
    unittest.main()
