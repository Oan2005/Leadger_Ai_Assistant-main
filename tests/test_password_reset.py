"""Forgot / reset password (app/auth/password_reset.py), with Supabase and SMTP mocked."""
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import password_reset as pr  # noqa: E402

TOKEN = "pkce_0123456789abcdef0123456789abcdef"


class ForgotPasswordTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(pr.password_router)
        self.client = TestClient(app)
        self.admin = mock.patch.object(pr, "Supabase_admin").start()
        self.deliver = mock.patch.object(pr, "deliver_email", return_value=None).start()
        self.addCleanup(mock.patch.stopall)

    def test_a_known_email_gets_a_link_to_the_frontend(self):
        self.admin.auth.admin.generate_link.return_value = SimpleNamespace(
            properties=SimpleNamespace(hashed_token=TOKEN))
        res = self.client.post("/password/forgot", json={"email": " Sara@Example.com"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()["message"], pr.FORGOT_MESSAGE)
        self.admin.auth.admin.generate_link.assert_called_once_with({"type": "recovery", "email": "sara@example.com"})
        msg, to, purpose = self.deliver.call_args.args
        self.assertEqual((to, purpose), ("sara@example.com", "Password reset"))
        self.assertIn(f"{pr.APP_BASE_URL}/reset-password?token={TOKEN}", msg.get_body(("plain",)).get_content())

    def test_an_unknown_email_gets_the_same_answer_and_no_email(self):
        self.admin.auth.admin.generate_link.side_effect = RuntimeError("User not found")
        res = self.client.post("/password/forgot", json={"email": "nobody@example.com"})
        self.assertEqual((res.status_code, res.json()["message"]), (200, pr.FORGOT_MESSAGE))
        self.deliver.assert_not_called()

    def test_a_malformed_email_is_rejected(self):
        self.assertEqual(self.client.post("/password/forgot", json={"email": "nope"}).status_code, 422)


class ResetPasswordTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(pr.password_router)
        self.client = TestClient(app)
        self.admin = mock.patch.object(pr, "Supabase_admin").start()
        self.session_client = mock.MagicMock()
        mock.patch.object(pr, "session_auth_client", return_value=self.session_client).start()
        self.addCleanup(mock.patch.stopall)
        self.session_client.verify_otp.return_value = SimpleNamespace(
            user=SimpleNamespace(id="user-1"), session=SimpleNamespace(access_token="recovery-jwt"))

    def reset(self, password="a-new-password"):
        return self.client.post("/password/reset", json={"token_hash": TOKEN, "password": password})

    def test_sets_the_password_and_signs_out_everywhere(self):
        res = self.reset()
        self.assertEqual(res.status_code, 200)
        self.session_client.verify_otp.assert_called_once_with({"token_hash": TOKEN, "type": "recovery"})
        self.admin.auth.admin.update_user_by_id.assert_called_once_with("user-1", {"password": "a-new-password"})
        self.admin.auth.admin.sign_out.assert_called_once_with("recovery-jwt", "global")

    def test_an_expired_or_used_link_is_a_400(self):
        self.session_client.verify_otp.side_effect = RuntimeError("Token has expired or is invalid")
        res = self.reset()
        self.assertEqual((res.status_code, res.json()["detail"]), (400, pr.INVALID_LINK))
        self.admin.auth.admin.update_user_by_id.assert_not_called()

    def test_short_passwords_are_rejected_before_the_link_is_used(self):
        self.assertEqual(self.reset("short").status_code, 422)
        self.session_client.verify_otp.assert_not_called()

    def test_a_weak_password_refused_by_supabase_is_explained(self):
        self.admin.auth.admin.update_user_by_id.side_effect = RuntimeError("Password is known to be weak")
        res = self.reset()
        self.assertEqual((res.status_code, res.json()["detail"]), (400, "Choose a stronger password."))

    def test_failing_to_sign_out_other_sessions_still_succeeds(self):
        self.admin.auth.admin.sign_out.side_effect = RuntimeError("down")
        self.assertEqual(self.reset().status_code, 200)


if __name__ == "__main__":
    unittest.main()
