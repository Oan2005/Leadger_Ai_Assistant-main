"""Phase 4 without a database: who searches which documents (document_access), the Pinecone filter,
chat retrieval failing closed, the department routes and their plan gating, upload and invitation
departments. The SQL is tested in tests/test_department_documents_db.py."""
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import plans, usage_limits  # noqa: E402
from app.auth import user_auth  # noqa: E402
from app.database.crud import departments_crud, plan_crud  # noqa: E402
from app.features.invitation import routes as invitations  # noqa: E402
from app.RAG import document_access, response_cache  # noqa: E402
from app.RAG.vector_database import query as retrieval  # noqa: E402
from app.routes import Admin_document_operations as uploads  # noqa: E402
from app.routes import departments_route as route  # noqa: E402
from app.routes import employee_assistant_route as chat  # noqa: E402

SALES = "6f1d3c2a-1111-4c1d-9e3f-000000000001"
LEGAL = "6f1d3c2a-1111-4c1d-9e3f-000000000002"
DOC = "7d0e1c52-1111-4c1d-9e3f-0000000000aa"
MEMBER = "8a0e1c52-1111-4c1d-9e3f-0000000000bb"


def patch(case, target, name, value):
    p = mock.patch.object(target, name, value)
    p.start()
    case.addCleanup(p.stop)
    return value


class DocumentAccessTests(unittest.TestCase):
    def test_admins_and_hr_see_everything_and_anyone_else_is_an_employee(self):
        for role in ("admin", "hr", "HR", " Admin "):
            self.assertTrue(document_access.sees_everything(role), role)
        for role in ("employee", None, "", "manager", "owner"):
            self.assertFalse(document_access.sees_everything(role), role)

    def test_admins_and_hr_are_never_looked_up(self):
        lookup = patch(self, departments_crud, "document_access", mock.MagicMock())
        self.assertIsNone(document_access.for_person("c1", "u1", "hr"))
        lookup.assert_not_called()

    def test_an_employee_gets_the_documents_the_database_allows(self):
        patch(self, departments_crud, "document_access", mock.MagicMock(return_value=(["d1", "d2"], ["d3"])))
        access = document_access.for_person("c1", "u1", "employee")
        departments_crud.document_access.assert_called_once_with("c1", "u1")
        self.assertEqual((access.visible, access.hidden), (frozenset({"d1", "d2"}), frozenset({"d3"})))
        self.assertTrue(access.allows("d1"))
        self.assertFalse(access.allows("d3"))
        self.assertFalse(access.allows(None))

    def test_a_failed_lookup_means_no_documents_not_all_of_them(self):
        patch(self, departments_crud, "document_access", mock.MagicMock(side_effect=RuntimeError("db down")))
        with self.assertRaises(document_access.AccessUnavailable):
            document_access.for_person("c1", "u1", None)

    def test_the_filter_lists_the_visible_documents(self):
        access = document_access.DocumentAccess(frozenset({"b", "a"}), frozenset({"c"}))
        self.assertEqual(document_access.pinecone_filter(access), {"document_id": {"$in": ["a", "b"]}})

    def test_too_many_visible_documents_exclude_the_hidden_ones_instead(self):
        patch(self, document_access, "MAX_FILTER_VALUES", 2)
        access = document_access.DocumentAccess(frozenset({"a", "b", "c"}), frozenset({"d"}))
        self.assertEqual(document_access.pinecone_filter(access), {"document_id": {"$nin": ["d"]}})
        too_many = document_access.DocumentAccess(frozenset({"a", "b", "c"}), frozenset({"d", "e", "f"}))
        with self.assertRaises(document_access.AccessUnavailable):
            document_access.pinecone_filter(too_many)


def match(document_id, i=0, score=0.8):
    return SimpleNamespace(score=score, metadata={"text": f"{document_id} {i}", "document_id": document_id, "chunk_index": i})


class FakeIndex:
    def __init__(self, matches):
        self.matches, self.filters = matches, []

    def query(self, vector, top_k, include_metadata, namespace, filter=None):
        self.filters.append(filter)
        return SimpleNamespace(matches=self.matches[:top_k])  # ignores the filter on purpose


class QueryTests(unittest.TestCase):
    VECTOR = SimpleNamespace(tolist=lambda: [0.0])

    def search(self, index, access):
        with mock.patch.object(retrieval, "index", index):
            return retrieval.pinecone_query("q", employee_namespace="acme", query_vector=self.VECTOR, access=access)

    def test_nothing_visible_means_no_search(self):
        index = FakeIndex([match("open")])
        self.assertEqual(self.search(index, document_access.DocumentAccess(frozenset(), frozenset({"x"}))), [])
        self.assertEqual(index.filters, [])

    def test_the_search_is_limited_to_the_visible_documents(self):
        index = FakeIndex([match("open")])
        self.search(index, document_access.DocumentAccess(frozenset({"open"}), frozenset({"secret"})))
        self.assertEqual(index.filters, [{"$and": [{"status": {"$ne": "archived"}}, {"document_id": {"$in": ["open"]}}]}])

    def test_anything_else_pinecone_returns_is_dropped(self):
        index = FakeIndex([match("secret", 0, 0.99), match("open", 1), match("orphan", 2)])
        docs = self.search(index, document_access.DocumentAccess(frozenset({"open"}), frozenset({"secret"})))
        self.assertEqual([d["document_id"] for d in docs], ["open"])

    def test_admins_search_everything_as_before(self):
        index = FakeIndex([match("secret"), match("open", 1)])
        docs = self.search(index, None)
        self.assertEqual(index.filters, [{"status": {"$ne": "archived"}}])
        self.assertEqual(len(docs), 2)


ACCESS = document_access.DocumentAccess(frozenset({"open"}), frozenset({"secret"}))


class RetrieveTests(unittest.TestCase):
    def setUp(self):
        self.profile = {"company_id": "company-1", "user_id": "user-1", "role": "employee"}
        patch(self, chat, "caller_profile", mock.MagicMock(side_effect=lambda *a: self.profile))
        patch(self, chat, "_caller_namespace", mock.MagicMock(return_value="acme"))
        patch(self, chat, "encoder_model", SimpleNamespace(encode=lambda text: np.array([1.0, 0.0, 0.0])))
        self.query = patch(self, chat.retrieval, "pinecone_query", mock.MagicMock(return_value=[]))
        self.find = patch(self, chat.approved_answers, "find", mock.MagicMock(return_value=None))
        self.lookup = patch(self, chat.document_access, "for_person", mock.MagicMock(return_value=ACCESS))

    def retrieve(self):
        return chat._retrieve("How many days of leave do I get?", SimpleNamespace(id="user-1"))

    def test_an_employee_searches_only_what_they_may_see(self):
        self.retrieve()
        self.lookup.assert_called_once_with("company-1", "user-1", "employee")
        self.assertIs(self.query.call_args.kwargs["access"], ACCESS)

    def test_an_unknown_or_missing_role_is_an_employee(self):
        for role in ("manager", None):
            self.lookup.reset_mock()
            self.profile = {"company_id": "company-1", "user_id": "user-1", "role": role}
            self.retrieve()
            self.lookup.assert_called_once()
            self.assertIs(self.query.call_args.kwargs["access"], ACCESS)

    def test_admins_and_hr_search_everything(self):
        for role in ("admin", "hr"):
            self.profile = {**self.profile, "role": role}
            self.retrieve()
            self.assertIsNone(self.query.call_args.kwargs["access"])
        self.lookup.assert_not_called()

    def test_when_access_cant_be_read_nothing_is_searched(self):
        self.lookup.side_effect = document_access.AccessUnavailable()
        with self.assertLogs(chat.logger, "ERROR"), self.assertRaises(HTTPException) as raised:
            self.retrieve()
        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(raised.exception.detail, chat._ACCESS_UNAVAILABLE)
        self.query.assert_not_called()

    def test_an_approved_answer_never_waits_for_the_lookup(self):
        future = mock.MagicMock()
        patch(self, chat, "_ACCESS_EXECUTOR", mock.MagicMock(submit=mock.MagicMock(return_value=future)))
        self.find.return_value = SimpleNamespace(answer="21 days.")
        *_, approved = self.retrieve()
        self.assertEqual(approved.answer, "21 days.")
        future.cancel.assert_called_once()
        future.result.assert_not_called()
        self.query.assert_not_called()


class CacheTests(unittest.TestCase):
    """The cache shares an answer only between searches that retrieved the very same chunks."""

    def prepare(self, docs):
        with mock.patch.object(response_cache, "ENABLED", True):
            return response_cache.prepare("company-1", "namespace:acme|lang:en", "How much is the bonus?",
                                          [1.0, 0.0], docs, "gen")

    def test_an_answer_built_from_a_restricted_document_is_never_given_to_someone_who_cant_see_it(self):
        open_chunk = {"document_id": "open", "chunk_index": 0, "text": "Bonuses are paid in March."}
        secret = {"document_id": "secret", "chunk_index": 0, "text": "Sales bonus is 12%."}
        hr, employee = self.prepare([open_chunk, secret]), self.prepare([open_chunk])
        self.assertNotEqual(hr.context_fp, employee.context_fp)
        self.assertNotEqual(hr.cache_key, employee.cache_key)


PROFILE = {"user_id": "admin-1", "company_id": "company-a", "email": "a@example.com", "full_name": "Amal"}
DEPARTMENT = {"department_id": SALES, "name": "Sales", "members": 0, "documents": 0, "created_at": None}


class RouteTests(unittest.TestCase):
    def client(self, role="admin", plan="max"):
        app = FastAPI()
        app.include_router(route.departments_route)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id="admin-1")
        patch(self, user_auth, "get_user_role", mock.MagicMock(return_value=role))
        patch(self, route, "get_user_by_id", mock.MagicMock(return_value={**PROFILE, "role": role}))
        patch(self, plan_crud, "get_company_plan_key", mock.MagicMock(return_value=plan))
        patch(self, usage_limits, "_ENABLED", True)
        return TestClient(app)

    def setUp(self):
        self.crud = SimpleNamespace(**{name: patch(self, departments_crud, name, mock.MagicMock()) for name in (
            "list_departments", "create_department", "rename_department", "delete_department",
            "unknown_departments", "set_member_departments", "set_document_access")})
        self.crud.unknown_departments.return_value = set()
        self.crud.create_department.return_value = DEPARTMENT

    def assert_plan_refused(self, response):
        self.assertEqual(response.status_code, 403)
        detail = response.json()["detail"]
        self.assertEqual((detail["code"], detail["feature"]), ("plan_feature", "department_documents"))
        self.assertEqual(detail["message"], "Department documents are part of the Max plan.")

    def test_only_max_includes_department_documents(self):
        self.assertTrue(plans.PLANS["max"].has(plans.DEPARTMENT_DOCUMENTS))
        self.assertFalse(plans.PLANS["pro"].has(plans.DEPARTMENT_DOCUMENTS))
        self.assertFalse(plans.PLANS["free"].has(plans.DEPARTMENT_DOCUMENTS))
        self.assertEqual(usage_limits._plans_with(plans.APPROVED_ANSWERS), "the Pro and Max plans")

    def test_only_admins_manage_departments(self):
        for role in ("hr", "employee"):
            self.assertEqual(self.client(role=role).get("/departments").status_code, 403)

    def test_the_list_is_readable_on_every_plan(self):
        self.crud.list_departments.return_value = [DEPARTMENT]
        response = self.client(plan="free").get("/departments")
        self.assertEqual(response.json(), {"departments": [DEPARTMENT]})
        self.crud.list_departments.assert_called_once_with("company-a")

    def test_an_admin_creates_a_department(self):
        response = self.client().post("/departments", json={"name": "  Sales   team "})
        self.assertEqual(response.status_code, 201)
        self.crud.create_department.assert_called_once_with("company-a", "Sales team", "admin-1")

    def test_what_creating_refuses(self):
        client = self.client()
        cases = [({"name": "   "}, 422, "Name the department."),
                 ({"name": "x" * 61}, 422, "Keep the department name under 60 characters.")]
        for body, status, message in cases:
            response = client.post("/departments", json=body)
            self.assertEqual((response.status_code, response.json()["detail"]), (status, message))
        self.crud.create_department.side_effect = departments_crud.DuplicateDepartment()
        response = client.post("/departments", json={"name": "Sales"})
        self.assertEqual((response.status_code, response.json()["detail"]["code"]), (409, "duplicate_department"))
        self.crud.create_department.side_effect = departments_crud.TooManyDepartments()
        response = client.post("/departments", json={"name": "Legal"})
        self.assertEqual(response.json()["detail"], "A workspace can have up to 100 departments.")

    def test_changing_departments_needs_the_max_plan(self):
        client = self.client(plan="pro")
        self.assert_plan_refused(client.post("/departments", json={"name": "Sales"}))
        self.assert_plan_refused(client.put(f"/departments/{SALES}", json={"name": "Sales"}))
        self.assert_plan_refused(client.delete(f"/departments/{SALES}"))
        self.assert_plan_refused(client.put(f"/company/users/{MEMBER}/departments", json={"department_ids": [SALES]}))
        self.assert_plan_refused(client.put(f"/documents/{DOC}/access", json={"restricted": True, "department_ids": []}))
        self.crud.create_department.assert_not_called()
        self.crud.set_document_access.assert_not_called()

    def test_making_a_document_visible_to_everyone_works_on_any_plan(self):
        self.crud.set_document_access.return_value = {"document_id": DOC, "restricted": False, "department_ids": []}
        response = self.client(plan="free").put(f"/documents/{DOC}/access", json={"restricted": False, "department_ids": [SALES]})
        self.assertEqual(response.status_code, 200)
        self.crud.set_document_access.assert_called_once_with("company-a", DOC, False, [])

    def test_restricting_a_document(self):
        self.crud.set_document_access.return_value = {"document_id": DOC, "restricted": True, "department_ids": [LEGAL, SALES]}
        response = self.client().put(f"/documents/{DOC}/access", json={"restricted": True, "department_ids": [SALES, LEGAL, SALES]})
        self.assertEqual(response.status_code, 200)
        self.crud.unknown_departments.assert_called_once_with("company-a", [SALES, LEGAL])
        self.crud.set_document_access.assert_called_once_with("company-a", DOC, True, [SALES, LEGAL])

    def test_departments_of_another_company_are_refused(self):
        self.crud.unknown_departments.return_value = {LEGAL}
        client = self.client()
        for response in (client.put(f"/documents/{DOC}/access", json={"restricted": True, "department_ids": [LEGAL]}),
                         client.put(f"/company/users/{MEMBER}/departments", json={"department_ids": [LEGAL]})):
            self.assertEqual(response.status_code, 422)
            self.assertEqual(response.json()["detail"], route._UNKNOWN)
        self.crud.set_document_access.assert_not_called()
        self.crud.set_member_departments.assert_not_called()

    def test_unknown_things_are_not_found(self):
        client = self.client()
        self.crud.rename_department.return_value = None
        self.crud.delete_department.return_value = None
        self.crud.set_member_departments.return_value = None
        self.crud.set_document_access.return_value = None
        responses = {
            "Department not found.": [client.put(f"/departments/{SALES}", json={"name": "Sales"}),
                                      client.delete(f"/departments/{SALES}")],
            "Member not found.": [client.put(f"/company/users/{MEMBER}/departments", json={"department_ids": []})],
            "Document not found.": [client.put(f"/documents/{DOC}/access", json={"restricted": False})],
        }
        for message, results in responses.items():
            for response in results:
                self.assertEqual((response.status_code, response.json()["detail"]), (404, message))
        self.assertEqual(client.delete("/departments/not-a-uuid").status_code, 422)

    def test_deleting_says_how_many_documents_became_admin_only(self):
        self.crud.delete_department.return_value = {"deleted": True, "documents_admin_only": 2}
        response = self.client().delete(f"/departments/{SALES}")
        self.assertEqual(response.json(), {"deleted": True, "documents_admin_only": 2})

    def test_setting_a_members_departments(self):
        self.crud.set_member_departments.return_value = [SALES]
        response = self.client().put(f"/company/users/{MEMBER}/departments", json={"department_ids": [SALES]})
        self.assertEqual(response.json(), {"user_id": MEMBER, "department_ids": [SALES]})
        self.crud.set_member_departments.assert_called_once_with("company-a", MEMBER, [SALES])

    def test_a_database_failure_is_reported_not_raised(self):
        self.crud.list_departments.side_effect = RuntimeError("db down")
        with self.assertLogs(route.logger, "ERROR"):
            response = self.client().get("/departments")
        self.assertEqual((response.status_code, response.json()["detail"]), (500, route._UNAVAILABLE))


class UploadTests(unittest.TestCase):
    def test_department_ids_are_read_from_a_comma_separated_list(self):
        self.assertEqual(uploads._parse_department_ids(f" {SALES.upper()},,{LEGAL}, {SALES} "), [SALES, LEGAL])
        self.assertEqual(uploads._parse_department_ids(None), [])
        with self.assertRaises(HTTPException) as raised:
            uploads._parse_department_ids("sales")
        self.assertEqual(raised.exception.status_code, 422)

    def test_a_restricted_upload_is_checked_before_anything_else_is_done(self):
        patch(self, uploads, "caller_profile", mock.MagicMock(return_value={**PROFILE, "role": "admin"}))
        namespace = patch(self, uploads, "get_namespace_by_company_id", mock.MagicMock())
        patch(self, plan_crud, "get_company_plan_key", mock.MagicMock(return_value="pro"))
        patch(self, usage_limits, "_ENABLED", True)
        with self.assertRaises(HTTPException) as raised:
            uploads._ingest_upload("policy.pdf", b"x", SimpleNamespace(id="admin-1"), restricted=True, department_ids=[SALES])
        self.assertEqual((raised.exception.status_code, raised.exception.detail["code"]), (403, "plan_feature"))
        namespace.assert_not_called()


class InvitationTests(unittest.TestCase):
    def setUp(self):
        self.unknown = patch(self, departments_crud, "unknown_departments", mock.MagicMock(return_value=set()))
        self.plan = patch(self, plan_crud, "get_company_plan_key", mock.MagicMock(return_value="max"))
        patch(self, usage_limits, "_ENABLED", True)

    def test_no_departments_needs_no_plan(self):
        self.plan.return_value = "free"
        self.assertEqual(invitations._invitation_departments("company-a", []), [])
        self.unknown.assert_not_called()

    def test_departments_are_checked(self):
        self.assertEqual(invitations._invitation_departments("company-a", [SALES, SALES]), [SALES])
        self.unknown.return_value = {SALES}
        with self.assertRaises(HTTPException) as raised:
            invitations._invitation_departments("company-a", [SALES])
        self.assertEqual(raised.exception.status_code, 422)
        self.plan.return_value = "pro"
        with self.assertRaises(HTTPException) as raised:
            invitations._invitation_departments("company-a", [SALES])
        self.assertEqual(raised.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
