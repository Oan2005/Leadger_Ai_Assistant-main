"""HR escalation endpoints, with the data layer mocked. The real SQL, including that one company
never sees another's requests, is covered by test_hr_requests_db.py against a local PostgreSQL."""
import json
import unittest
import uuid
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import user_auth  # noqa: E402
from app.database.crud import hr_requests_crud as crud  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402
from app.routes import hr_requests_route as route  # noqa: E402

COMPANY, EMPLOYEE, HR = "company-1", "user-employee", "user-hr"
ROLES = {EMPLOYEE: "employee", HR: "hr"}
REQUEST = {"request_id": "r1", "conversation_id": None, "question": "Can I get a new laptop?", "status": "open",
           "hr_reply": None, "created_at": "2026-12-11T10:00:00Z", "handled_at": None}


class RouteTestCase(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(route.hr_requests_route)
        self.user = EMPLOYEE
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id=self.user)
        self.client = TestClient(app)
        for p in [
            mock.patch.object(route, "get_user_by_id",
                              side_effect=lambda uid: {"user_id": uid, "company_id": COMPANY, "role": ROLES[uid]}),
            mock.patch.object(user_auth, "get_user_role", side_effect=lambda uid: ROLES[uid]),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def patch_crud(self, name, **kwargs):
        patcher = mock.patch.object(crud, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()


class FileRequestTests(RouteTestCase):
    def test_files_for_the_callers_own_company(self):
        create = self.patch_crud("create_request", return_value=(REQUEST, True))
        turn = str(uuid.uuid4())
        res = self.client.post("/hr-requests", json={"question": "  Can I get a new laptop?  ", "conversation_id": turn,
                                                     "company_id": "someone-else"})
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json(), {"request": REQUEST, "created": True})
        create.assert_called_once_with(COMPANY, EMPLOYEE, "Can I get a new laptop?", turn)

    def test_conversation_is_optional(self):
        create = self.patch_crud("create_request", return_value=(REQUEST, True))
        self.client.post("/hr-requests", json={"question": "Can I get a new laptop?"})
        self.assertIsNone(create.call_args.args[3])

    def test_invalid_input_is_rejected(self):
        create = self.patch_crud("create_request")
        for body in [{"question": "   "}, {"question": "x" * 4001}, {"question": "q", "conversation_id": "nope"}, {}]:
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/hr-requests", json=body).status_code, 422)
        create.assert_not_called()

    def test_a_turn_filed_by_someone_else_is_refused(self):
        self.patch_crud("create_request", side_effect=PermissionError)
        res = self.client.post("/hr-requests", json={"question": "q", "conversation_id": str(uuid.uuid4())})
        self.assertEqual(res.status_code, 409)

    def test_database_errors_are_a_readable_500(self):
        self.patch_crud("create_request", side_effect=RuntimeError("db down"))
        res = self.client.post("/hr-requests", json={"question": "q"})
        self.assertEqual(res.status_code, 500)
        self.assertEqual(res.json()["detail"], route._UNAVAILABLE)

    def test_my_requests_are_the_callers_own(self):
        listing = self.patch_crud("list_for_asker", return_value=[REQUEST])
        res = self.client.get("/hr-requests/mine")
        self.assertEqual(res.json(), {"requests": [REQUEST]})
        listing.assert_called_once_with(COMPANY, EMPLOYEE)


class QueueTests(RouteTestCase):
    def test_employees_cannot_see_or_handle_the_queue(self):
        listing = self.patch_crud("list_for_company")
        handle = self.patch_crud("handle_request")
        self.assertEqual(self.client.get("/hr-requests").status_code, 403)
        self.assertEqual(self.client.post("/hr-requests/%s/reply" % uuid.uuid4(), json={"reply": "Yes"}).status_code, 403)
        self.assertEqual(self.client.post("/hr-requests/%s/close" % uuid.uuid4()).status_code, 403)
        listing.assert_not_called()
        handle.assert_not_called()

    def test_hr_sees_the_company_queue(self):
        self.user = HR
        listing = self.patch_crud("list_for_company", return_value=[REQUEST])
        self.patch_crud("count_open", return_value=1)
        res = self.client.get("/hr-requests", params={"status": "open"})
        self.assertEqual(res.json(), {"requests": [REQUEST], "open_count": 1})
        listing.assert_called_once_with(COMPANY, "open")
        self.assertEqual(self.client.get("/hr-requests", params={"status": "deleted"}).status_code, 422)

    def test_reply_and_close(self):
        self.user = HR
        request_id = str(uuid.uuid4())
        handle = self.patch_crud("handle_request", return_value=(crud.HandleOutcome.DONE, {**REQUEST, "status": "answered"}))
        res = self.client.post(f"/hr-requests/{request_id}/reply", json={"reply": " Yes, ask IT. "})
        self.assertEqual(res.status_code, 200)
        handle.assert_called_with(request_id, COMPANY, HR, "Yes, ask IT.")
        handle.return_value = (crud.HandleOutcome.DONE, {**REQUEST, "status": "closed"})
        self.client.post(f"/hr-requests/{request_id}/close")
        handle.assert_called_with(request_id, COMPANY, HR, None)

    def test_refusals(self):
        self.user = HR
        handle = self.patch_crud("handle_request")
        for outcome, status in [(crud.HandleOutcome.NOT_FOUND, 404), (crud.HandleOutcome.NOT_OPEN, 409)]:
            with self.subTest(outcome=outcome):
                handle.return_value = (outcome, None)
                res = self.client.post(f"/hr-requests/{uuid.uuid4()}/reply", json={"reply": "Yes"})
                self.assertEqual(res.status_code, status)
        self.assertEqual(self.client.post(f"/hr-requests/{uuid.uuid4()}/reply", json={"reply": " "}).status_code, 422)
        self.assertEqual(self.client.post("/hr-requests/not-a-uuid/reply", json={"reply": "Yes"}).status_code, 422)


class ChatTurnIdTests(unittest.TestCase):
    """The chat response's conversation_id is the id the turn is stored under, so HR can link to it."""

    def setUp(self):
        app = FastAPI()
        app.include_router(chat.employee_router)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id="user-1")
        self.client = TestClient(app)
        self.pool = mock.MagicMock()
        docs = [{"text": "t", "document_id": "d", "chunk_index": 0, "retrieval_score": 0.7}]
        for p in [
            mock.patch.object(chat, "_retrieve", side_effect=lambda q, *a: ("company-1", "user-1", docs, None, q, None)),
            mock.patch.object(chat, "_analysis_pool", self.pool),
            mock.patch.object(chat, "caller_profile", return_value={"user_id": "user-1", "company_id": "company-1"}),
            mock.patch.object(chat, "_caller_namespace", return_value="ns-1"),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def stored_id(self):
        calls = [c for c in self.pool.submit.call_args_list if c.args[0] is chat._persist_and_analyse]
        return calls[0].kwargs["conversation_id"]

    def test_sync_answer(self):
        reply = {"response": '{"answer": "Yes.", "sources": [], "confidence": 0.9}', "usage": None, "model": "m"}
        with mock.patch.object(chat, "LLM_response", return_value=reply):
            res = self.client.post("/employee/question", params={"question": "q?"})
        self.assertEqual(res.json()["conversation_id"], self.stored_id())

    def test_streamed_canned_reply(self):
        res = self.client.post("/employee/question/stream", params={"question": "thanks!"})
        done = [json.loads(p[6:]) for p in res.text.split("\n\n") if p.startswith("data: ")][-1]
        self.assertEqual(done["conversation_id"], self.stored_id())

    def test_each_turn_gets_its_own_id(self):
        first = self.client.post("/employee/question", params={"question": "thanks!"}).json()["conversation_id"]
        second = self.client.post("/employee/question", params={"question": "thanks!"}).json()["conversation_id"]
        self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
