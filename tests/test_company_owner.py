"""The person who registered the company can't be removed or demoted by another admin, and
/company/users/me tells the app who the owner is. The owner lookup's SQL is in test_owner_flagged_db.py."""
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import user_auth  # noqa: E402
from app.routes import users_route as route  # noqa: E402

OWNER, ADMIN, EMPLOYEE = "owner", "admin-2", "employee"
USERS = {
    uid: {"user_id": uid, "company_id": "c1", "full_name": uid, "email": f"{uid}@x.test", "role": role, "phone": None}
    for uid, role in ((OWNER, "admin"), (ADMIN, "admin"), (EMPLOYEE, "employee"))
}


class OwnerProtectionTests(unittest.TestCase):
    def setUp(self):
        self.caller = ADMIN
        app = FastAPI()
        app.include_router(route.users_route)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id=self.caller)
        self.client = TestClient(app)
        self.delete = mock.MagicMock(return_value={"success": True})
        self.change_role = mock.MagicMock(return_value=True)
        self.update = mock.MagicMock(return_value={"success": True})
        self.is_owner = mock.MagicMock(side_effect=lambda uid, cid: (uid, cid) == (OWNER, "c1"))
        for p in [
            mock.patch.object(route, "get_user_by_id", USERS.get),
            mock.patch.object(user_auth, "get_user_role", lambda uid: USERS[uid]["role"]),
            mock.patch.object(route, "check_user_exists", return_value=True),
            mock.patch.object(route, "is_company_owner", self.is_owner),
            mock.patch.object(route, "delete_user_by_id", self.delete),
            mock.patch.object(route, "change_role", self.change_role),
            mock.patch.object(route, "admin_update_employee", self.update),
        ]:
            p.start()
            self.addCleanup(p.stop)

    def test_another_admin_cant_remove_the_owner(self):
        self.assertEqual(self.client.delete(f"/company/users/{OWNER}").status_code, 403)
        self.delete.assert_not_called()
        self.assertEqual(self.client.delete(f"/company/users/{EMPLOYEE}").status_code, 200)

    def test_nobody_can_demote_the_owner(self):
        for self.caller in (ADMIN, OWNER):
            with self.subTest(caller=self.caller):
                self.assertEqual(self.client.patch(f"/company/users/{OWNER}/employee").status_code, 403)
                self.assertEqual(self.client.patch(f"/admin/employee/{OWNER}", json={"role": "hr"}).status_code, 403)
        self.change_role.assert_not_called()
        self.update.assert_not_called()

    def test_the_owners_details_and_other_peoples_roles_can_still_change(self):
        self.assertEqual(self.client.patch(f"/admin/employee/{OWNER}", json={"full_name": "New"}).status_code, 200)
        self.assertEqual(self.client.patch(f"/admin/employee/{EMPLOYEE}", json={"role": "hr"}).status_code, 200)
        self.assertEqual(self.client.patch(f"/company/users/{EMPLOYEE}/hr").status_code, 200)

    def test_me_says_whether_the_caller_is_the_owner(self):
        for self.caller, expected in ((OWNER, True), (ADMIN, False), (EMPLOYEE, False)):
            with self.subTest(caller=self.caller):
                self.assertIs(self.client.post("/company/users/me").json()["is_owner"], expected)
        self.assertNotIn(mock.call(EMPLOYEE, "c1"), self.is_owner.call_args_list)  # no lookup for non-admins


if __name__ == "__main__":
    unittest.main()
