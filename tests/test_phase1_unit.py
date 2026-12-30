"""Phase 1 remediation: unit tests that need no database or network.

    python -m unittest tests.test_phase1_unit -v

Covers: cross-company user deletion, the shared Supabase session (logout / background refresh),
Pinecone namespace uniqueness, the single LLM retry layer, malformed LLM replies, and upload
integrity / archive pagination. The database-level checks live in tests/test_phase1_db.py.
"""
import hashlib
import importlib.util
import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

import httpx  # noqa: E402
import openai  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from psycopg2.errors import UniqueViolation  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from supabase_auth.errors import AuthApiError  # noqa: E402

from app.auth import Auth_endpoint  # noqa: E402
from app.auth import user_auth  # noqa: E402
from app.database.crud import users_crud  # noqa: E402
from app.models.pydantic_classes.auth_pydantic import SignUpRequest  # noqa: E402
from app.RAG.vector_database import pincecone_operations  # noqa: E402
from app.RAG.vector_database.llm_response import LLM, LLM_client  # noqa: E402
from app.routes import Admin_document_operations as uploads  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402
from app.routes import users_route  # noqa: E402
from app.supabase_client_package import supabase_connection  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def app_with(*routers, overrides=None) -> TestClient:
    app = FastAPI()
    for router in routers:
        app.include_router(router)
    app.dependency_overrides.update(overrides or {})
    return TestClient(app)


# =================================================================================================
# 1. Cross-company user deletion
# =================================================================================================

ADMIN_A = {"user_id": "admin-a", "company_id": "company-a", "email": "alice@a.example", "full_name": "Alice", "role": "admin"}
EMPLOYEE_A = {"user_id": "employee-a", "company_id": "company-a", "email": "erin@a.example", "full_name": "Erin", "role": "employee"}
EMPLOYEE_B = {"user_id": "employee-b", "company_id": "company-b", "email": "bea@b.example", "full_name": "Bea", "role": "employee"}
USERS = {u["user_id"]: u for u in (ADMIN_A, EMPLOYEE_A, EMPLOYEE_B)}


class DeleteUserCrudTests(unittest.TestCase):
    """delete_user_by_id enforces the company itself, as a second line of defence."""

    def setUp(self):
        self.admin = mock.MagicMock()
        patches = [
            mock.patch.object(users_crud, "get_user_by_id", side_effect=USERS.get),
            mock.patch.object(users_crud, "Supabase_admin", self.admin),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_refuses_a_user_from_another_company(self):
        result = users_crud.delete_user_by_id("employee-b", company_id="company-a")
        self.assertEqual(result, {"success": False, "error": "User not found"})
        self.admin.auth.admin.delete_user.assert_not_called()
        self.admin.table.assert_not_called()

    def test_refuses_an_unknown_user(self):
        result = users_crud.delete_user_by_id("nobody", company_id="company-a")
        self.assertFalse(result["success"])
        self.admin.auth.admin.delete_user.assert_not_called()

    def test_deletes_a_user_from_the_same_company(self):
        result = users_crud.delete_user_by_id("employee-a", company_id="company-a")
        self.assertTrue(result["success"])
        self.admin.auth.admin.delete_user.assert_called_once_with("employee-a")


class DeleteUserRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app_with(users_route.users_route, overrides={
            user_auth.require_admin: lambda: SimpleNamespace(id="admin-a"),
        })
        self.delete = mock.MagicMock(return_value={"success": True, "message": "User deleted successfully", "user_id": "x"})
        patches = [
            mock.patch.object(users_route, "get_user_by_id", side_effect=USERS.get),
            mock.patch.object(users_route, "delete_user_by_id", self.delete),
            mock.patch.object(users_route, "is_company_owner", return_value=False),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_another_companys_user_is_reported_as_not_found(self):
        res = self.client.delete("/company/users/employee-b")
        self.assertEqual(res.status_code, 404)
        self.delete.assert_not_called()

    def test_admin_cannot_remove_themselves(self):
        res = self.client.delete("/company/users/admin-a")
        self.assertEqual(res.status_code, 400)
        self.delete.assert_not_called()

    def test_same_company_delete_is_scoped_to_the_callers_company(self):
        res = self.client.delete("/company/users/employee-a")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["success"], True)  # response shape unchanged for the frontend
        self.delete.assert_called_once_with(user_id="employee-a", company_id="company-a")


# =================================================================================================
# 2. Shared Supabase client: logout and background session refresh
# =================================================================================================

class SharedSupabaseSessionTests(unittest.TestCase):
    def setUp(self):
        self.auth = Auth_endpoint.Supabase_client.auth
        self.client = app_with(Auth_endpoint.auth_router, overrides={
            user_auth.get_current_user: lambda: SimpleNamespace(id="user-a"),
        })
        self.addCleanup(setattr, self.auth, "_in_memory_session", None)

    def test_shared_clients_never_keep_or_refresh_a_session(self):
        for client in (supabase_connection.Supabase_client, supabase_connection.Supabase_admin):
            self.assertFalse(client.auth._auto_refresh_token)
            self.assertFalse(client.auth._persist_session)

    def test_the_shared_client_refuses_to_store_a_session(self):
        # What sign_in_with_password does with the session it receives (Phase 2 made it refuse).
        with self.assertRaises(supabase_connection.SharedClientSessionError):
            self.auth._save_session(SimpleNamespace(expires_at=int(time.time()) + 3600, access_token="b", refresh_token="rb"))
        self.assertIsNone(self.auth._refresh_token_timer)
        self.assertIsNone(self.auth._in_memory_session)

    def test_logout_revokes_the_callers_session_not_the_last_signed_in_user(self):
        # User B was the last to sign in through this server process.
        self.auth._in_memory_session = SimpleNamespace(access_token="token-of-user-b", refresh_token="rb")
        with mock.patch.object(self.auth.admin, "sign_out") as revoke, \
                mock.patch.object(self.auth, "sign_out") as shared_sign_out:
            res = self.client.post("/logout", headers={"Authorization": "Bearer token-of-user-a"})

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"success": True, "message": "Logged out successfully."})
        revoke.assert_called_once_with("token-of-user-a", "global")
        shared_sign_out.assert_not_called()

    def test_logout_of_an_already_ended_session_still_succeeds(self):
        gone = AuthApiError("Session not found", 404, "session_not_found")
        with mock.patch.object(self.auth.admin, "sign_out", side_effect=gone):
            res = self.client.post("/logout", headers={"Authorization": "Bearer token-of-user-a"})
        self.assertEqual(res.status_code, 200)

    def test_logout_still_requires_a_token(self):
        app = FastAPI()
        app.include_router(Auth_endpoint.auth_router)
        res = TestClient(app).post("/logout")
        self.assertIn(res.status_code, (401, 403))


# =================================================================================================
# 3. Pinecone namespace uniqueness
# =================================================================================================

class FakeNamespaceIndex:
    """Mimics the installed SDK: list_namespaces() returns a generator of pages."""

    def __init__(self, names, page_size=2, create_error=None):
        self.names, self.page_size, self.create_error = list(names), page_size, create_error
        self.created = []

    def list_namespaces(self, prefix=None, limit=None):
        matching = [n for n in self.names if prefix is None or n.startswith(prefix)]

        def pages():
            for i in range(0, len(matching), self.page_size):
                yield SimpleNamespace(namespaces=[SimpleNamespace(name=n) for n in matching[i:i + self.page_size]])
        return pages()

    def create_namespace(self, name):
        if self.create_error:
            raise self.create_error
        self.created.append(name)
        return SimpleNamespace(name=name)


def load_pinecone_client(fake_index):
    """Run the real pinecone_client.py with the Pinecone constructor replaced, so no network."""
    spec = importlib.util.spec_from_file_location(
        "pinecone_client_under_test", ROOT / "app" / "RAG" / "vector_database" / "pinecone_client.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch("pinecone.Pinecone") as pinecone_cls:
        pinecone_cls.return_value.Index.return_value = fake_index
        spec.loader.exec_module(module)
    return module


class Conflict(Exception):
    status = 409


class NamespaceUniquenessTests(unittest.TestCase):
    def test_existing_namespace_is_refused(self):
        index = FakeNamespaceIndex(["acme", "globex"])
        self.assertFalse(load_pinecone_client(index).create_namespace("acme"))
        self.assertEqual(index.created, [])

    def test_case_variant_of_an_existing_namespace_is_refused(self):
        index = FakeNamespaceIndex(["acme"])
        self.assertFalse(load_pinecone_client(index).create_namespace(" ACME "))
        self.assertEqual(index.created, [])

    def test_match_on_a_later_page_is_found(self):
        index = FakeNamespaceIndex(["acme-a", "acme-b", "acme-c", "acme"], page_size=2)
        self.assertFalse(load_pinecone_client(index).create_namespace("acme"))

    def test_prefix_only_match_is_not_a_duplicate(self):
        index = FakeNamespaceIndex(["acme-hr"])
        self.assertTrue(load_pinecone_client(index).create_namespace("acme"))
        self.assertEqual(index.created, ["acme"])

    def test_new_namespace_is_created_in_lowercase(self):
        index = FakeNamespaceIndex([])
        self.assertTrue(load_pinecone_client(index).create_namespace("NewCo"))
        self.assertEqual(index.created, ["newco"])

    def test_losing_a_creation_race_reports_a_duplicate(self):
        index = FakeNamespaceIndex([], create_error=Conflict("already exists"))
        self.assertFalse(load_pinecone_client(index).create_namespace("acme"))

    def test_other_pinecone_errors_still_fail_the_signup(self):
        index = FakeNamespaceIndex([], create_error=RuntimeError("boom"))
        with self.assertRaises(Exception):
            load_pinecone_client(index).create_namespace("acme")

    def test_signup_normalizes_the_namespace(self):
        body = dict(company_name="Acme", full_name="A", email="a@acme.example", password="pw", phone="1")
        self.assertEqual(SignUpRequest(**body, namespace="  Acme-HR ").namespace, "acme-hr")
        for bad in ("", "ab", "-acme", "acme-", "ac me", "acme_hr", "__default__", "a" * 41):
            with self.subTest(namespace=bad), self.assertRaises(ValidationError):
                SignUpRequest(**body, namespace=bad)


# =================================================================================================
# 4. One retry layer for the chat LLM
# =================================================================================================

class LLMRetryTests(unittest.TestCase):
    def test_client_has_one_bounded_retry_layer(self):
        self.assertEqual(LLM_client.client.max_retries, 1)
        self.assertEqual(LLM_client.client.timeout, 30.0)

    def test_call_llm_does_not_retry_on_its_own(self):
        fake = mock.MagicMock()
        fake.chat.completions.create.side_effect = openai.APITimeoutError(request=httpx.Request("POST", "https://x"))
        with mock.patch.object(LLM, "client", fake), self.assertRaises(openai.APITimeoutError):
            LLM.call_llm([{"role": "user", "content": "hi"}])
        self.assertEqual(fake.chat.completions.create.call_count, 1)

    def test_a_failing_provider_gets_exactly_two_attempts_in_total(self):
        requests = []

        def unavailable(request):
            requests.append(request)
            return httpx.Response(503, json={"error": {"message": "unavailable"}})

        # The real client configuration, with only the network replaced.
        offline = LLM_client.client.with_options(http_client=httpx.Client(transport=httpx.MockTransport(unavailable)))
        with mock.patch.object(LLM, "client", offline), self.assertRaises(openai.InternalServerError):
            LLM.call_llm([{"role": "user", "content": "hi"}])
        self.assertEqual(len(requests), 2)


# =================================================================================================
# 5. Malformed LLM replies
# =================================================================================================

class ParseLLMAnswerTests(unittest.TestCase):
    def parse(self, raw):
        return LLM.parse_llm_answer(raw)

    def test_valid_reply(self):
        self.assertEqual(self.parse('{"answer": "21 days.", "confidence": 0.92}'), {"answer": "21 days.", "sources": [], "confidence": 0.92})

    def test_code_fence_and_surrounding_prose(self):
        self.assertEqual(self.parse('```json\n{"answer": "Yes.", "confidence": 0.8}\n```')["answer"], "Yes.")
        self.assertEqual(self.parse('Here you go: {"answer": "Yes.", "confidence": 0.8} Thanks')["answer"], "Yes.")

    def test_confidence_is_coerced_and_clamped(self):
        cases = {'"0.75"': 0.75, "1.7": 1.0, "-2": 0.0, '"high"': 0.0, "null": 0.0, "NaN": 0.0}
        for raw, expected in cases.items():
            with self.subTest(confidence=raw):
                self.assertEqual(self.parse(f'{{"answer": "a", "confidence": {raw}}}')["confidence"], expected)
        self.assertEqual(self.parse('{"answer": "a"}')["confidence"], 0.0)

    def test_truncated_json_with_a_complete_answer_keeps_the_answer(self):
        self.assertEqual(self.parse('{"answer": "Line one\\nLine \\"two\\"", "confid'),
                         {"answer": 'Line one\nLine "two"', "sources": [], "confidence": 0.0})

    def test_unusable_replies_raise_a_typed_error(self):
        for raw in (None, "", "   ", "Sorry, I can't help.", '{"answer": "cut off mid-sent',
                    '{"confidence": 0.9}', '{"answer": ""}', '{"answer": ["a"]}', '["answer"]'):
            with self.subTest(raw=raw), self.assertRaises(LLM.MalformedLLMResponse):
                self.parse(raw)


class FakeStream:
    def __init__(self, text, pieces=4):
        size = max(1, len(text) // pieces)
        self.chunks = [SimpleNamespace(model="test-model", usage=None,
                                       choices=[SimpleNamespace(delta=SimpleNamespace(content=text[i:i + size]))])
                       for i in range(0, len(text), size)]
        self.chunks.append(SimpleNamespace(model="test-model", usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5), choices=[]))
        self.closed = False

    def __iter__(self):
        return iter(self.chunks)

    def close(self):
        self.closed = True


DOCS = [{"text": "Annual leave is 21 days.", "document_id": "doc-1", "chunk_index": 0, "retrieval_score": 0.9}]


class ChatRouteMalformedReplyTests(unittest.TestCase):
    def setUp(self):
        self.client = app_with(chat.employee_router, overrides={
            user_auth.get_current_user: lambda: SimpleNamespace(id="user-1"),
        })
        self.pool = mock.MagicMock()
        patches = [
            mock.patch.object(chat, "_retrieve", side_effect=lambda q, *a: ("company-1", "user-1", DOCS, None, q, None)),
            mock.patch.object(chat, "_analysis_pool", self.pool),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def ask(self, reply):
        with mock.patch.object(chat, "LLM_response", return_value={"response": reply, "usage": None, "model": "m"}):
            return self.client.post("/employee/question", params={"question": "How much leave?", "session_id": "s1"})

    def stream(self, reply):
        with mock.patch.object(LLM, "call_llm", return_value=FakeStream(reply)):
            res = self.client.post("/employee/question/stream", params={"question": "How much leave?", "session_id": "s1"})
        return [json.loads(part[len("data: "):]) for part in res.text.split("\n\n") if part.startswith("data: ")]

    def test_valid_reply_keeps_the_response_contract(self):
        res = self.ask('{"answer": "21 days.", "confidence": 0.9}')
        self.assertEqual(res.status_code, 200)
        self.assertEqual(support.without_turn_id(res.json()), {"answer": "21 days.", "confidence": 0.9, "sources": [], "session_id": "s1", "cached": False})

    def test_unreadable_reply_is_a_502_with_a_readable_message_not_a_500(self):
        res = self.ask("I think it's 21 days")
        self.assertEqual(res.status_code, 502)
        self.assertEqual(res.json()["detail"], chat._UNREADABLE_ANSWER)
        self.pool.submit.assert_not_called()  # nothing persisted or cached

    def test_stream_with_cut_off_json_but_complete_answer_finishes_with_zero_confidence(self):
        events = self.stream('{"answer": "You get 21 days.", "confidence": 0.')
        self.assertEqual("".join(e["text"] for e in events if e["type"] == "delta"), "You get 21 days.")
        self.assertEqual(support.without_turn_id(events[-1]), {"type": "done", "answer": "You get 21 days.", "confidence": 0.0,
                                      "sources": [], "session_id": "s1", "cached": False})
        persisted = self.pool.submit.call_args_list[0].args
        self.assertEqual(persisted[5:7], ("You get 21 days.", 0.0))

    def test_stream_with_no_usable_answer_ends_with_an_error_event(self):
        events = self.stream('{"answer": "You get 21')
        self.assertEqual(events[-1], {"type": "error", "detail": chat._STREAM_ERROR})
        self.pool.submit.assert_not_called()


# =================================================================================================
# 6. Upload integrity and archive pagination
# =================================================================================================

class PineconeOperationTests(unittest.TestCase):
    def setUp(self):
        self.index = mock.MagicMock()
        p = mock.patch.object(pincecone_operations, "index", self.index)
        p.start()
        self.addCleanup(p.stop)

    def test_upsert_is_sent_in_batches(self):
        vectors = [{"id": f"d-{i}", "values": [0.0], "metadata": {}} for i in range(250)]
        self.index.upsert.return_value = SimpleNamespace(upserted_count=250)
        self.assertEqual(pincecone_operations.insert_chunks(vectors, "ACME"), {"upserted_count": 250})
        self.index.upsert.assert_called_once_with(vectors=vectors, namespace="acme", batch_size=100, show_progress=False)

    def test_archive_updates_every_chunk_in_one_filtered_request(self):
        self.index.update.return_value = SimpleNamespace(matched_records=250)  # more than one fetch page
        result = pincecone_operations.archive_chunks("doc-1", "acme")
        self.assertEqual(result, {"status": "success", "document_id": "doc-1", "archived_chunks": 250})
        self.index.update.assert_called_once_with(
            filter={"document_id": {"$eq": "doc-1"}}, set_metadata={"status": "archived"}, namespace="acme")
        self.index.fetch_by_metadata.assert_not_called()

    def test_unarchive_updates_every_chunk(self):
        self.index.update.return_value = SimpleNamespace(matched_records=250)
        result = pincecone_operations.unarchive_documents("doc-1", "acme")
        self.assertEqual(result["updated_chunks"], 250)
        self.index.update.assert_called_once_with(
            filter={"document_id": {"$eq": "doc-1"}}, set_metadata={"status": "ready"}, namespace="acme")

    def test_unarchive_of_an_unknown_document_is_404(self):
        self.index.update.return_value = SimpleNamespace(matched_records=0)
        with self.assertRaises(HTTPException) as ctx:
            pincecone_operations.unarchive_documents("doc-x", "acme")
        self.assertEqual(ctx.exception.status_code, 404)

    def test_unarchive_pinecone_failure_is_503(self):
        self.index.update.side_effect = RuntimeError("down")
        with self.assertRaises(HTTPException) as ctx:
            pincecone_operations.unarchive_documents("doc-1", "acme")
        self.assertEqual(ctx.exception.status_code, 503)


class UploadRouteBase(unittest.TestCase):
    def setUp(self):
        self.client = app_with(uploads.admin_router, overrides={
            user_auth.require_admin: lambda: SimpleNamespace(id="admin-a"),
        })
        chunks = [SimpleNamespace(id=f"doc-1-{i}") for i in range(3)]
        self.mocks = {
            "get_user_by_id": mock.MagicMock(return_value={"user_id": "admin-a", "company_id": "company-a"}),
            "get_namespace_by_company_id": mock.MagicMock(return_value={"success": True, "namespace": "acme"}),
            "extract_to_objects": mock.MagicMock(return_value=object()),
            "Parse_Doc_for_Rag": mock.MagicMock(return_value={"vectors": chunks, "document_id": "doc-1"}),
            "embedd_chunks": mock.MagicMock(return_value=[{}] + [{"id": c.id, "values": [0.1], "metadata": {}} for c in chunks]),
            "can_add_to_namespace": mock.MagicMock(return_value=True),
            "insert_chunks": mock.MagicMock(return_value={"upserted_count": 3}),
            "create_documents": mock.MagicMock(return_value={"success": True, "message": ()}),
            "delete_chunks": mock.MagicMock(return_value={"status": "success"}),
            "find_duplicate": mock.MagicMock(return_value=None),
            "replace_document": mock.MagicMock(return_value={"success": True, "message": ()}),
            "invalidate_document": mock.MagicMock(),
        }
        for name, value in self.mocks.items():
            p = mock.patch.object(uploads, name, value)
            p.start()
            self.addCleanup(p.stop)

    def upload(self, replace=None):
        query = "" if replace is None else f"?replace={str(replace).lower()}"
        return self.client.post(f"/upload{query}", files={"file": ("leave-policy.pdf", b"%PDF-1.4 test", "application/pdf")})


class UploadRouteTests(UploadRouteBase):
    def test_chunk_count_excludes_the_placeholder(self):
        res = self.upload()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"status": True, "message": "Document uploaded successfully.",
                                      "document_id": "doc-1", "filename": "leave-policy.pdf", "total_chunks": 3,
                                      "version": 1, "replaced_document_id": None, "scanned_pages": 0})
        self.mocks["can_add_to_namespace"].assert_called_once_with(company_id="company-a", vectors_numbers=3)
        self.assertEqual(len(self.mocks["insert_chunks"].call_args.args[0]), 3)
        self.assertEqual(self.mocks["create_documents"].call_args.kwargs["data"].total_chunks, 3)
        self.mocks["delete_chunks"].assert_not_called()

    def test_scanned_pages_are_reported_and_the_upload_still_succeeds(self):
        with mock.patch.object(uploads, "scanned_page_count", return_value=2), \
                mock.patch.object(uploads.audit, "record") as record:
            res = self.upload()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["scanned_pages"], 2)
        self.assertEqual(record.call_args.kwargs["details"]["scanned_pages"], 2)

    def test_a_scan_without_readable_text_is_refused_with_the_reason(self):
        for mocked, value in (("Parse_Doc_for_Rag", {"vectors": [], "document_id": "doc-1"}), ("extract_to_objects", None)):
            with self.subTest(empty=mocked), mock.patch.object(uploads, "scanned_page_count", return_value=1):
                self.mocks[mocked].return_value = value
                res = self.upload()
                self.assertEqual(res.status_code, 400)
                self.assertIn("is a scan and no text could be read", res.json()["detail"])
                self.mocks["insert_chunks"].assert_not_called()

    def test_record_failure_rolls_back_the_stored_vectors(self):
        for failure in (RuntimeError("db down"), False, {"success": False}):
            with self.subTest(failure=failure):
                self.mocks["delete_chunks"].reset_mock()
                if isinstance(failure, Exception):
                    self.mocks["create_documents"].side_effect = failure
                else:
                    self.mocks["create_documents"].side_effect = None
                    self.mocks["create_documents"].return_value = failure
                res = self.upload()
                self.assertEqual(res.status_code, 500)
                self.assertIn("rolled back", res.json()["detail"])
                self.mocks["delete_chunks"].assert_called_once_with("doc-1", "acme")

    def test_failed_cleanup_is_reported_honestly(self):
        self.mocks["create_documents"].side_effect = RuntimeError("db down")
        self.mocks["delete_chunks"].side_effect = RuntimeError("pinecone down")
        res = self.upload()
        self.assertEqual(res.status_code, 500)
        self.assertEqual(res.json()["detail"], "Document vectors were stored, but the document record could not be created.")

    def test_failed_upsert_removes_any_partial_batches(self):
        self.mocks["insert_chunks"].side_effect = RuntimeError("batch 2 failed")
        res = self.upload()
        self.assertEqual(res.status_code, 503)
        self.mocks["delete_chunks"].assert_called_once_with("doc-1", "acme")
        self.mocks["create_documents"].assert_not_called()

    def test_quota_refusal_stores_nothing(self):
        self.mocks["can_add_to_namespace"].return_value = False
        res = self.upload()
        self.assertEqual(res.status_code, 413)
        self.mocks["insert_chunks"].assert_not_called()


class DuplicateUploadTests(UploadRouteBase):
    """The duplicate-upload policy (migration 007): same bytes are refused, same name needs `replace`."""

    SHA = hashlib.sha256(b"%PDF-1.4 test").hexdigest()

    def existing(self, kind, status="ready"):
        return {"kind": kind, "document_id": "old-doc", "filename": "Leave-Policy.pdf", "version": 2,
                "status": status, "total_chunks": 5}

    def assert_nothing_processed(self):
        self.mocks["extract_to_objects"].assert_not_called()
        self.mocks["insert_chunks"].assert_not_called()
        self.mocks["create_documents"].assert_not_called()
        self.mocks["replace_document"].assert_not_called()

    def test_the_check_uses_the_content_hash_and_file_name(self):
        self.upload()
        self.mocks["find_duplicate"].assert_called_once_with("company-a", self.SHA, "leave-policy.pdf")
        self.assertEqual(self.mocks["create_documents"].call_args.kwargs["data"].content_sha256, self.SHA)

    def test_the_same_content_is_refused_even_with_replace(self):
        self.mocks["find_duplicate"].return_value = self.existing("content")
        for replace in (None, True):
            with self.subTest(replace=replace):
                res = self.upload(replace)
                self.assertEqual(res.status_code, 409)
                detail = res.json()["detail"]
                self.assertEqual(detail["code"], "duplicate_content")
                self.assertEqual(detail["existing"]["document_id"], "old-doc")
                self.assertIn("“Leave-Policy.pdf”", detail["message"])
                self.assert_nothing_processed()

    def test_an_archived_copy_is_pointed_out(self):
        self.mocks["find_duplicate"].return_value = self.existing("content", status="archived")
        detail = self.upload().json()["detail"]
        self.assertIn("archived document", detail["message"])
        self.assertIn("Restore it", detail["message"])

    def test_an_existing_name_needs_replace(self):
        self.mocks["find_duplicate"].return_value = self.existing("filename")
        for replace in (None, False):
            with self.subTest(replace=replace):
                res = self.upload(replace)
                self.assertEqual(res.status_code, 409)
                self.assertEqual(res.json()["detail"]["code"], "filename_exists")
                self.assertIn("version 2", res.json()["detail"]["message"])
                self.assert_nothing_processed()

    def test_replace_records_the_next_version_and_retires_the_old_one(self):
        self.mocks["find_duplicate"].return_value = self.existing("filename")
        res = self.upload(replace=True)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["version"], 3)
        self.assertEqual(res.json()["replaced_document_id"], "old-doc")
        old_id, doc = self.mocks["replace_document"].call_args.args
        self.assertEqual((old_id, doc.version, doc.document_id, doc.content_sha256), ("old-doc", 3, "doc-1", self.SHA))
        self.mocks["create_documents"].assert_not_called()
        # The old version's 5 chunks are freed, so only the difference counts against the quota.
        self.mocks["can_add_to_namespace"].assert_called_once_with(company_id="company-a", vectors_numbers=-2)
        self.mocks["delete_chunks"].assert_called_once_with("old-doc", "acme")
        self.mocks["invalidate_document"].assert_called_once_with("company-a", "old-doc")

    def test_replace_without_an_existing_document_is_a_plain_upload(self):
        res = self.upload(replace=True)
        self.assertEqual(res.status_code, 200)
        self.assertEqual((res.json()["version"], res.json()["replaced_document_id"]), (1, None))
        self.mocks["replace_document"].assert_not_called()
        self.mocks["create_documents"].assert_called_once()

    def test_a_replaced_document_removed_meanwhile_rolls_back(self):
        self.mocks["find_duplicate"].return_value = self.existing("filename")
        self.mocks["replace_document"].return_value = None
        res = self.upload(replace=True)
        self.assertEqual(res.status_code, 409)
        self.mocks["delete_chunks"].assert_called_once_with("doc-1", "acme")
        self.mocks["invalidate_document"].assert_not_called()

    def test_a_lost_race_rolls_back(self):
        self.mocks["create_documents"].side_effect = UniqueViolation()
        res = self.upload()
        self.assertEqual(res.status_code, 409)
        self.mocks["delete_chunks"].assert_called_once_with("doc-1", "acme")

    def test_failing_to_remove_the_old_chunks_still_succeeds(self):
        self.mocks["find_duplicate"].return_value = self.existing("filename")
        self.mocks["delete_chunks"].side_effect = RuntimeError("pinecone down")
        with self.assertLogs(uploads.logger, "ERROR") as logs:
            res = self.upload(replace=True)
        self.assertEqual(res.status_code, 200)
        self.assertIn("old-doc", logs.output[0])
        self.mocks["invalidate_document"].assert_called_once_with("company-a", "old-doc")


if __name__ == "__main__":
    unittest.main()
