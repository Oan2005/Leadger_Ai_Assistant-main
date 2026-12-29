"""Google and Microsoft sign-in (app/auth/sso.py, app/auth/sso_policy.py): the rules, the start and
complete steps of the PKCE flow, the token check that enforces "required", the password sign-in
refusal, and the admin settings. Supabase and the database are mocked."""
import os
import unittest
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, urlparse

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import usage_limits  # noqa: E402
from app.auth import Auth_endpoint, sso, sso_policy, user_auth  # noqa: E402
from app.auth.token_verifier import VerifiedToken  # noqa: E402
from app.database.crud import plan_crud, sso_crud  # noqa: E402

CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"  # RFC 7636's example S256 challenge
VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
COMPANY = "11111111-1111-4111-8111-111111111111"
OTHER_COMPANY = "22222222-2222-4222-8222-222222222222"
USER_ID = "33333333-3333-4333-8333-333333333333"


def patch(test, target, name, value):
    p = mock.patch.object(target, name, value)
    p.start()
    test.addCleanup(p.stop)
    return value


def with_providers(test, value="google,azure"):
    p = mock.patch.dict(os.environ, {"SSO_PROVIDERS": value})
    p.start()
    test.addCleanup(p.stop)


def with_plan(test, plan_key):
    """Plan limits on, every company on ``plan_key``, room for members."""
    patch(test, usage_limits, "_ENABLED", True)
    patch(test, plan_crud, "get_company_plan_key", mock.MagicMock(return_value=plan_key))
    patch(test, plan_crud, "member_usage", mock.MagicMock(return_value=(1, 0)))


class PolicyTests(unittest.TestCase):
    def test_enabled_providers_come_from_the_environment(self):
        for value, expected in (("", []), ("google", ["google"]), (" Azure , google,google,okta", ["azure", "google"])):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"SSO_PROVIDERS": value}):
                self.assertEqual(sso_policy.enabled_providers(), expected)

    def test_only_a_google_microsoft_or_saml_session_counts_as_sso(self):
        self.assertTrue(sso_policy.signed_in_with_sso({"amr": [{"method": "oauth", "timestamp": 1}]}))
        self.assertTrue(sso_policy.signed_in_with_sso({"amr": ["sso/saml"]}))
        self.assertFalse(sso_policy.signed_in_with_sso({"amr": [{"method": "password"}]}))
        self.assertFalse(sso_policy.signed_in_with_sso({"amr": [{"method": "otp"}, {"method": "recovery"}]}))
        self.assertFalse(sso_policy.signed_in_with_sso({}))
        self.assertFalse(sso_policy.signed_in_with_sso(None))

    def test_admins_are_never_required_and_a_downgrade_lifts_the_rule(self):
        patch(self, usage_limits, "_ENABLED", True)
        self.assertFalse(sso_policy.required_for("admin", "max", True))
        self.assertFalse(sso_policy.required_for("employee", "max", False))
        self.assertTrue(sso_policy.required_for("employee", "max", True))
        self.assertTrue(sso_policy.required_for("hr", "max", True))
        self.assertFalse(sso_policy.required_for("employee", "pro", True))
        self.assertFalse(sso_policy.required_for("employee", "free", True))

    def test_without_plan_limits_the_setting_alone_decides(self):
        patch(self, usage_limits, "_ENABLED", False)
        self.assertTrue(sso_policy.required_for("employee", "free", True))
        self.assertFalse(sso_policy.required_for("admin", "free", True))

    def test_domains(self):
        self.assertEqual(sso_policy.clean_domain(" @Acme.COM. "), "acme.com")
        self.assertEqual(sso_policy.clean_domain("mail.acme.co.uk"), "mail.acme.co.uk")
        for bad in ("", None, "acme", "acme..com", "-acme.com", "acme.com/x", "a b.com", "x" * 250 + ".com"):
            with self.subTest(bad=bad):
                self.assertIsNone(sso_policy.clean_domain(bad))
        for public in ("gmail.com", "outlook.com", "hotmail.co.uk", "yahoo.fr", "outlook.sa", "proton.me"):
            with self.subTest(public=public):
                self.assertTrue(sso_policy.is_public_domain(public))
        self.assertFalse(sso_policy.is_public_domain("acme.com"))
        self.assertFalse(sso_policy.is_public_domain("outlookconsulting.com"))
        self.assertEqual(sso_policy.email_domain(" Sara@Acme.com "), "acme.com")
        self.assertIsNone(sso_policy.email_domain("not-an-email"))


class StartTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(sso.sso_router)
        self.client = TestClient(app)

    def test_no_buttons_until_the_server_turns_providers_on(self):
        self.assertEqual(self.client.get("/auth/sso/providers").json(), {"providers": []})
        res = self.client.post("/auth/sso/start", json={"provider": "google", "code_challenge": CHALLENGE})
        self.assertEqual(res.status_code, 404)

    def test_providers_are_listed_by_name(self):
        with_providers(self)
        self.assertEqual(self.client.get("/auth/sso/providers").json(),
                         {"providers": [{"id": "google", "name": "Google"}, {"id": "azure", "name": "Microsoft"}]})

    def test_start_sends_only_the_challenge_and_comes_back_to_the_app(self):
        with_providers(self)
        url = self.client.post("/auth/sso/start", json={"provider": "Google", "code_challenge": CHALLENGE}).json()["url"]
        parts = urlparse(url)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.assertTrue(url.startswith(f"{sso.ISSUER}/authorize?"))
        self.assertEqual(query, {"provider": "google", "redirect_to": f"{sso.APP_BASE_URL}/auth/callback",
                                 "code_challenge": CHALLENGE, "code_challenge_method": "s256"})
        self.assertNotIn(VERIFIER, url)

    def test_microsoft_asks_for_the_email_scope(self):
        with_providers(self)
        url = self.client.post("/auth/sso/start", json={"provider": "azure", "code_challenge": CHALLENGE}).json()["url"]
        self.assertEqual(parse_qs(urlparse(url).query)["scopes"], ["email"])

    def test_a_malformed_challenge_or_unknown_provider_is_refused(self):
        with_providers(self, "google")
        for challenge in ("short", CHALLENGE + "!", "a" * 129):
            with self.subTest(challenge=challenge):
                res = self.client.post("/auth/sso/start", json={"provider": "google", "code_challenge": challenge})
                self.assertEqual(res.status_code, 422)
        res = self.client.post("/auth/sso/start", json={"provider": "azure", "code_challenge": CHALLENGE})
        self.assertEqual(res.status_code, 404)


class CompleteTests(unittest.TestCase):
    """POST /auth/sso/complete: the code exchange, then which workspace (if any) the person gets."""

    def setUp(self):
        app = FastAPI()
        app.include_router(sso.sso_router)
        self.client = TestClient(app)
        with_providers(self)
        with_plan(self, "max")
        self.user = SimpleNamespace(id=USER_ID, email="Sara@Acme.com", user_metadata={"full_name": "Sara  Ali"})
        self.session = SimpleNamespace(access_token="access-jwt", refresh_token="refresh-token")
        self.auth = mock.MagicMock()
        self.auth.exchange_code_for_session.return_value = SimpleNamespace(session=self.session, user=self.user)
        patch(self, sso, "session_auth_client", mock.MagicMock(return_value=self.auth))
        self.admin = patch(self, sso, "Supabase_admin", mock.MagicMock())
        self.identities = patch(self, sso_crud, "verified_identities",
                                mock.MagicMock(return_value=[{"provider": "google", "email": "sara@acme.com"}]))
        self.only_sso = patch(self, sso_crud, "only_sso_identities", mock.MagicMock(return_value=True))
        self.invitation = patch(self, sso_crud, "pending_invitation", mock.MagicMock(return_value=None))
        self.domain_company = patch(self, sso_crud, "company_for_domain", mock.MagicMock(return_value=None))
        self.blocked = patch(self, sso_crud, "rejoining_blocked", mock.MagicMock(return_value=False))
        self.remove_profile = patch(self, sso_crud, "remove_profile", mock.MagicMock())
        self.profiles = {}
        patch(self, sso, "get_user_by_id", mock.MagicMock(side_effect=lambda uid: self.profiles.get(uid)))
        self.create = patch(self, sso, "create_invited_user", mock.MagicMock(side_effect=self._create))
        self.accept = patch(self, sso, "mark_as_accepted", mock.MagicMock(return_value=True))
        self.join_departments = patch(self, sso.departments_crud, "join_invitation_departments", mock.MagicMock())
        self.record = patch(self, sso.audit, "record", mock.MagicMock())

    def _create(self, *, user_id, company_id, full_name, email, role, phone):
        self.profiles[user_id] = {"user_id": user_id, "company_id": company_id, "full_name": full_name,
                                  "email": email, "role": role, "phone": phone}
        return True

    def complete(self, verifier=VERIFIER):
        return self.client.post("/auth/sso/complete", json={"code": "the-code", "code_verifier": verifier})

    def assert_discarded(self, deleted=True):
        self.admin.auth.admin.sign_out.assert_called_once_with("access-jwt", "local")
        if deleted:
            self.admin.auth.admin.delete_user.assert_called_once_with(USER_ID)
        else:
            self.admin.auth.admin.delete_user.assert_not_called()

    def actions(self):
        return [c.args[1] for c in self.record.call_args_list]

    def test_a_member_signs_in(self):
        self.profiles[USER_ID] = {"user_id": USER_ID, "company_id": COMPANY, "full_name": "Sara Ali",
                                  "email": "sara@acme.com", "role": "employee"}
        res = self.complete()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"success": True, "message": "Welcome Sara Ali", "user_id": USER_ID,
                                      "access_token": "access-jwt", "refresh_token": "refresh-token", "joined": None})
        self.auth.exchange_code_for_session.assert_called_once_with({"auth_code": "the-code", "code_verifier": VERIFIER})
        self.record.assert_called_once_with(self.profiles[USER_ID], "auth.signed_in", details={"method": "google"})
        self.admin.auth.admin.sign_out.assert_not_called()

    def test_a_malformed_verifier_never_reaches_supabase(self):
        self.assertEqual(self.complete("short").status_code, 422)
        self.assertEqual(self.complete(VERIFIER + "%").status_code, 422)
        self.auth.exchange_code_for_session.assert_not_called()

    def test_an_expired_or_reused_code(self):
        self.auth.exchange_code_for_session.side_effect = RuntimeError("invalid flow state")
        res = self.complete()
        self.assertEqual((res.status_code, res.json()["detail"]), (400, sso._EXPIRED))

    def test_an_email_the_provider_did_not_confirm_is_never_trusted(self):
        for identities in ([], [{"provider": "azure", "email": "someone.else@acme.com"}]):
            with self.subTest(identities=identities):
                self.identities.return_value = identities
                self.admin.reset_mock()
                self.profiles[USER_ID] = {"user_id": USER_ID, "company_id": COMPANY, "full_name": "Sara",
                                          "email": "sara@acme.com", "role": "admin"}
                res = self.complete()
                self.assertEqual(res.status_code, 403)
                self.assertEqual(res.json()["detail"]["code"], "unverified_email")
                # The profile exists, so the sign-in account is kept; only the session ends.
                self.assert_discarded(deleted=False)

    def test_a_plan_without_sso_refuses_existing_members(self):
        with_plan(self, "pro")
        self.profiles[USER_ID] = {"user_id": USER_ID, "company_id": COMPANY, "full_name": "Sara",
                                  "email": "sara@acme.com", "role": "employee"}
        res = self.complete()
        self.assertEqual((res.status_code, res.json()["detail"]["code"]), (403, "sso_unavailable"))
        self.assert_discarded(deleted=False)

    def test_a_pending_invitation_is_accepted(self):
        self.invitation.return_value = {"id": "inv-1", "email": "sara@acme.com", "company_id": COMPANY,
                                        "role": "hr", "token_hash": "hash-1", "phone": "+962700000000"}
        res = self.complete()
        self.assertEqual((res.status_code, res.json()["joined"]), (200, "invitation"))
        self.create.assert_called_once_with(user_id=USER_ID, company_id=COMPANY, full_name="Sara Ali",
                                            email="sara@acme.com", role="hr", phone="+962700000000")
        self.accept.assert_called_once_with(token_hash="hash-1")
        self.join_departments.assert_called_once_with("hash-1", USER_ID)
        self.assertEqual(self.actions(), ["member.joined", "auth.signed_in"])
        self.assertEqual(self.record.call_args_list[0].kwargs["details"],
                         {"via": "invitation", "method": "google", "role": "hr"})

    def test_an_invitation_revoked_meanwhile_wins(self):
        self.invitation.return_value = {"id": "inv-1", "email": "sara@acme.com", "company_id": COMPANY,
                                        "role": "employee", "token_hash": "hash-1", "phone": None}
        self.accept.return_value = False
        res = self.complete()
        self.assertEqual((res.status_code, res.json()["detail"]["code"]), (400, "invitation_used"))
        self.remove_profile.assert_called_once_with(USER_ID)

    def test_a_verified_email_at_the_company_domain_joins_as_an_employee(self):
        self.domain_company.return_value = {"company_id": COMPANY, "company_name": "Acme", "plan": "max",
                                            "sso_required": False, "sso_domain": "acme.com"}
        res = self.complete()
        self.assertEqual((res.status_code, res.json()["joined"]), (200, "domain"))
        self.domain_company.assert_called_once_with("acme.com")
        self.assertEqual(self.create.call_args.kwargs["role"], "employee")
        self.assertEqual(self.create.call_args.kwargs["company_id"], COMPANY)
        self.accept.assert_not_called()

    def test_someone_an_admin_removed_cannot_rejoin_by_domain(self):
        self.domain_company.return_value = {"company_id": COMPANY, "company_name": "Acme", "plan": "max",
                                            "sso_required": False, "sso_domain": "acme.com"}
        self.blocked.return_value = True
        res = self.complete()
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"]["code"], "no_workspace")
        self.create.assert_not_called()

    def test_domain_joining_needs_the_companys_plan_to_include_it(self):
        with_plan(self, "pro")
        self.domain_company.return_value = {"company_id": COMPANY, "company_name": "Acme", "plan": "pro",
                                            "sso_required": False, "sso_domain": "acme.com"}
        self.assertEqual(self.complete().json()["detail"]["code"], "no_workspace")
        self.create.assert_not_called()

    def test_nobody_invited_them_so_the_new_sign_in_account_is_deleted(self):
        res = self.complete()
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"], {
            "code": "no_workspace", "email": "sara@acme.com",
            "message": "No workspace has invited sara@acme.com yet. Ask your administrator for an invitation.",
        })
        self.assert_discarded(deleted=True)
        self.assertEqual(self.actions(), [])

    def test_an_existing_password_account_is_never_deleted(self):
        self.only_sso.return_value = False
        self.assertEqual(self.complete().status_code, 403)
        self.assert_discarded(deleted=False)

    def test_an_unexpected_failure_is_a_500_and_cleans_up(self):
        self.invitation.side_effect = RuntimeError("db down")
        res = self.complete()
        self.assertEqual((res.status_code, res.json()["detail"]), (500, "Unable to complete sign in."))
        self.assert_discarded(deleted=True)


class TokenEnforcementTests(unittest.TestCase):
    """app/auth/user_auth.py: once required, a password session stops working on its next request."""

    def setUp(self):
        patch(self, usage_limits, "_ENABLED", True)
        self.context = {"profile": {"user_id": USER_ID, "company_id": COMPANY, "full_name": "Sara",
                                    "email": "sara@acme.com", "role": "employee"},
                        "namespace": "acme", "plan": "max", "sso_required": True}
        patch(self, user_auth, "load_request_context", mock.MagicMock(side_effect=lambda *_: self.context))
        self.amr = [{"method": "password"}]
        patch(self, user_auth, "verify_access_token", mock.MagicMock(side_effect=lambda _: VerifiedToken(
            user_id=USER_ID, session_id="44444444-4444-4444-8444-444444444444", email="sara@acme.com",
            claims={"amr": self.amr})))
        app = FastAPI()

        @app.get("/whoami")
        def whoami(user=Depends(user_auth.get_current_user)):
            return {"id": user.id}

        self.client = TestClient(app)

    def call(self):
        return self.client.get("/whoami", headers={"Authorization": "Bearer x"})

    def test_a_password_session_is_refused(self):
        res = self.call()
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"], {"code": "sso_required", "message": sso_policy.SSO_REQUIRED_MESSAGE})

    def test_a_google_or_microsoft_session_passes(self):
        self.amr = [{"method": "oauth", "timestamp": 1}]
        self.assertEqual(self.call().status_code, 200)

    def test_admins_hr_off_and_downgrades(self):
        for change in ({"profile": {**self.context["profile"], "role": "admin"}}, {"sso_required": False},
                       {"plan": "pro"}, {"profile": None}):
            with self.subTest(change=change):
                original = dict(self.context)
                self.context.update(change)
                self.assertEqual(self.call().status_code, 200)
                self.context = original


class PasswordSignInTests(unittest.TestCase):
    """POST /signin refuses a password where Google or Microsoft is required, and ends that session."""

    def setUp(self):
        app = FastAPI()
        app.include_router(Auth_endpoint.auth_router)
        self.client = TestClient(app)
        patch(self, Auth_endpoint, "sign_in", mock.MagicMock(return_value={
            "user_id": USER_ID, "access_token": "password-jwt", "refresh_token": "r"}))
        self.profile = {"user_id": USER_ID, "company_id": COMPANY, "full_name": "Sara", "email": "sara@acme.com",
                        "role": "employee", "phone": None}
        patch(self, Auth_endpoint, "get_user_by_id", mock.MagicMock(side_effect=lambda _: dict(self.profile)))
        self.admin = patch(self, Auth_endpoint, "Supabase_admin", mock.MagicMock())
        self.record = patch(self, Auth_endpoint.audit, "record", mock.MagicMock())
        self.settings = patch(self, sso_crud, "company_settings", mock.MagicMock(return_value={
            "company_id": COMPANY, "company_name": "Acme", "plan": "max", "sso_required": True, "sso_domain": None}))
        patch(self, usage_limits, "_ENABLED", True)

    def sign_in(self):
        return self.client.post("/signin", json={"email": "sara@acme.com", "password": "a-password"})

    def test_required_refuses_the_password_and_ends_its_session(self):
        res = self.sign_in()
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"]["code"], "sso_required")
        self.admin.auth.admin.sign_out.assert_called_once_with("password-jwt", "local")
        self.assertEqual(self.record.call_args.args[1], "auth.sign_in_failed")
        self.assertEqual(self.record.call_args.kwargs["details"], {"method": "password", "reason": "sso_required"})

    def test_admins_keep_their_password(self):
        self.profile["role"] = "admin"
        res = self.sign_in()
        self.assertEqual(res.status_code, 200)
        self.admin.auth.admin.sign_out.assert_not_called()
        self.assertEqual(self.record.call_args.args[1:], ("auth.signed_in",))

    def test_unreadable_settings_let_the_password_through(self):
        # The token check on the next request applies the rule again.
        self.settings.side_effect = RuntimeError("db down")
        self.assertEqual(self.sign_in().status_code, 200)


class SettingsTests(unittest.TestCase):
    """GET/PUT /company/sso (admins)."""

    def setUp(self):
        app = FastAPI()
        app.include_router(sso.sso_router)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id=USER_ID)
        self.client = TestClient(app)
        with_providers(self)
        with_plan(self, "max")
        self.admin = {"user_id": USER_ID, "company_id": COMPANY, "full_name": "Omar", "email": "omar@acme.com",
                      "role": "admin"}
        patch(self, user_auth, "get_user_role", mock.MagicMock(return_value="admin"))
        patch(self, sso, "get_user_by_id", mock.MagicMock(side_effect=lambda _: dict(self.admin)))
        self.current = {"company_id": COMPANY, "company_name": "Acme", "plan": "max", "sso_required": False,
                        "sso_domain": None}
        patch(self, sso_crud, "company_settings", mock.MagicMock(side_effect=lambda _: dict(self.current)))
        self.save = patch(self, sso_crud, "save_settings", mock.MagicMock(side_effect=self._save))
        self.identities = patch(self, sso_crud, "verified_identities", mock.MagicMock(return_value=[
            {"provider": "google", "email": "omar@acme.com"}, {"provider": "azure", "email": "omar@gmail.com"}]))
        self.record = patch(self, sso.audit, "record", mock.MagicMock())

    def _save(self, company_id, sso_required, sso_domain):
        self.current.update(sso_required=sso_required, sso_domain=sso_domain)
        return dict(self.current)

    def put(self, **body):
        return self.client.put("/company/sso", json={"sso_required": False, "sso_domain": None, **body})

    def test_read_shows_providers_and_the_admins_verified_work_domains(self):
        self.assertEqual(self.client.get("/company/sso").json(), {
            "providers": [{"id": "google", "name": "Google"}, {"id": "azure", "name": "Microsoft"}],
            "sso_required": False, "sso_domain": None, "verified_domains": ["acme.com"], "plan_allows": True,
        })

    def test_only_admins(self):
        patch(self, user_auth, "get_user_role", mock.MagicMock(return_value="hr"))
        self.assertEqual(self.client.get("/company/sso").status_code, 403)
        self.assertEqual(self.put(sso_required=True).status_code, 403)

    def test_require_and_join_by_a_verified_domain(self):
        res = self.put(sso_required=True, sso_domain=" @ACME.com ")
        self.assertEqual(res.status_code, 200)
        self.save.assert_called_once_with(COMPANY, True, "acme.com")
        self.assertEqual((res.json()["sso_required"], res.json()["sso_domain"]), (True, "acme.com"))
        self.assertEqual(self.record.call_args.args[1], "company.sso_changed")
        self.assertEqual(self.record.call_args.kwargs["details"], {
            "sso_required": True, "sso_domain": "acme.com", "was": {"sso_required": False, "sso_domain": None}})

    def test_a_domain_the_admin_has_not_proved(self):
        res = self.put(sso_domain="globex.com")
        self.assertEqual(res.status_code, 422)
        self.assertEqual((res.json()["detail"]["code"], res.json()["detail"]["domain"]), ("domain_unverified", "globex.com"))
        self.save.assert_not_called()

    def test_public_and_malformed_domains(self):
        self.identities.return_value = [{"provider": "google", "email": "omar@gmail.com"}]
        self.assertEqual(self.put(sso_domain="gmail.com").status_code, 422)
        self.assertEqual(self.put(sso_domain="not a domain").status_code, 422)
        self.save.assert_not_called()

    def test_a_domain_another_workspace_uses(self):
        self.save.side_effect = sso_crud.DomainTaken()
        res = self.put(sso_domain="acme.com")
        self.assertEqual((res.status_code, res.json()["detail"]), (409, "Another workspace already uses this domain."))

    def test_turning_on_needs_max_but_turning_off_works_on_any_plan(self):
        with_plan(self, "pro")
        res = self.put(sso_required=True)
        self.assertEqual(res.status_code, 403)
        self.assertEqual((res.json()["detail"]["code"], res.json()["detail"]["feature"]), ("plan_feature", "sso"))
        self.assertEqual(res.json()["detail"]["message"], "Google and Microsoft sign-in is part of the Max plan.")

        self.current.update(sso_required=True, sso_domain="acme.com")
        res = self.put(sso_required=False, sso_domain=None)
        self.assertEqual(res.status_code, 200)
        self.assertFalse(res.json()["plan_allows"])
        self.save.assert_called_once_with(COMPANY, False, None)

    def test_turning_on_without_providers_on_this_server(self):
        with_providers(self, "")
        self.assertEqual(self.put(sso_required=True).status_code, 409)
        self.save.assert_not_called()

    def test_saving_nothing_new_writes_no_entry(self):
        self.assertEqual(self.put().status_code, 200)
        self.record.assert_not_called()


class InvitationOptionsTests(unittest.TestCase):
    def setUp(self):
        with_plan(self, "max")
        self.settings = patch(self, sso_crud, "company_settings", mock.MagicMock(return_value={
            "company_id": COMPANY, "company_name": "Acme", "plan": "max", "sso_required": True, "sso_domain": None}))

    def test_options(self):
        self.assertEqual(sso.invitation_options(COMPANY, "employee"), {"available": False, "required": False})
        with_providers(self, "google")
        self.assertEqual(sso.invitation_options(COMPANY, "employee"), {"available": True, "required": True})
        self.assertEqual(sso.invitation_options(COMPANY, "admin"), {"available": True, "required": False})
        self.settings.side_effect = RuntimeError("db down")
        self.assertEqual(sso.invitation_options(COMPANY, "employee"), {"available": False, "required": False})


if __name__ == "__main__":
    unittest.main()
