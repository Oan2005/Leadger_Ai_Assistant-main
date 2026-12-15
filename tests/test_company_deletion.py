"""DELETE /delete_company ("Delete workspace"), with the data layer mocked. The SQL itself, against
the live database's foreign-key rules, is covered by test_company_deletion_db.py."""
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import user_auth  # noqa: E402
from app.routes import company_route as route  # noqa: E402

ADMIN = "user-admin"
PROFILE = {"user_id": ADMIN, "company_id": "company-1", "full_name": "Sara Admin", "role": "admin"}


class DeleteWorkspaceTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(route.company_route)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id=ADMIN)
        self.client = TestClient(app)
        self.events = []
        self.owner = (ADMIN, "company-1")
        self.delete_company = mock.MagicMock()
        self.auth_admin = mock.MagicMock()
        self.auth_admin.delete_user.side_effect = lambda uid: self.events.append(("auth", uid))
        for p in [
            mock.patch.object(route, "get_user_by_id", return_value=PROFILE),
            mock.patch.object(user_auth, "get_user_role", return_value="admin"),
            mock.patch.object(route, "delete_company", self.delete_company),
            mock.patch.object(route, "is_company_owner", side_effect=lambda uid, cid: (uid, cid) == self.owner),
            mock.patch.object(route, "Supabase_admin", SimpleNamespace(auth=SimpleNamespace(admin=self.auth_admin))),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def deleted(self, **result):
        def run(company_id):
            self.events.append(("company", company_id))
            return result
        self.delete_company.side_effect = run

    def test_deletes_the_company_then_every_members_sign_in(self):
        self.deleted(success=True, message="ok", user_ids=["u1", "u2"])

        res = self.client.delete("/delete_company")

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"message": "Sara Admin deleted all company records"})
        # Sign-ins only after the rows: deleting one first cascades to a users row that documents
        # still reference, and Supabase refuses ("Database error deleting user").
        self.assertEqual(self.events, [("company", "company-1"), ("auth", "u1"), ("auth", "u2")])

    def test_a_failed_deletion_is_an_error_and_keeps_every_sign_in(self):
        self.deleted(success=False, message="Unable to delete company vector data.")

        res = self.client.delete("/delete_company")

        self.assertEqual(res.status_code, 500)  # was a 200 carrying the exception object
        self.assertEqual(res.json()["detail"], "Unable to delete company vector data.")
        self.auth_admin.delete_user.assert_not_called()

    def test_an_already_deleted_company_is_a_404(self):
        self.deleted(success=False, message="Company not found.")
        self.assertEqual(self.client.delete("/delete_company").status_code, 404)

    def test_a_sign_in_that_cant_be_deleted_doesnt_fail_the_request(self):
        self.deleted(success=True, message="ok", user_ids=["u1", "u2"])
        self.auth_admin.delete_user.side_effect = [RuntimeError("supabase down"), None]

        with self.assertLogs(route.logger, "ERROR"):
            res = self.client.delete("/delete_company")

        self.assertEqual(res.status_code, 200)  # the workspace is gone either way
        self.assertEqual(self.auth_admin.delete_user.call_count, 2)  # and the next one is still tried

    def test_only_admins_can_delete_the_workspace(self):
        with mock.patch.object(user_auth, "get_user_role", return_value="hr"):
            self.assertEqual(self.client.delete("/delete_company").status_code, 403)
        self.delete_company.assert_not_called()

    def test_an_admin_who_didnt_register_the_company_cant_delete_it(self):
        self.owner = ("someone-else", "company-1")
        self.assertEqual(self.client.delete("/delete_company").status_code, 403)
        self.delete_company.assert_not_called()
        self.auth_admin.delete_user.assert_not_called()


if __name__ == "__main__":
    unittest.main()
