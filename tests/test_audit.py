"""The audit log (app/audit.py, app/routes/audit_route.py): what record() writes and never breaks,
the request's IP and browser reaching sync routes, the retention purge, the page and its CSV, and a
few of the routes that write entries. The database is mocked; tests/test_audit_sso_db.py runs the
queries for real."""
import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import audit, usage_limits  # noqa: E402
from app.auth import password_reset, user_auth  # noqa: E402
from app.database.crud import audit_crud, plan_crud  # noqa: E402
from app.routes import audit_route, exports_route, policy_gaps_route  # noqa: E402

COMPANY = "11111111-1111-4111-8111-111111111111"
ADMIN = {"user_id": "22222222-2222-4222-8222-222222222222", "company_id": COMPANY, "full_name": "Omar Haddad",
         "email": "omar@acme.com", "role": "admin", "phone": None}


def patch(test, target, name, value):
    p = mock.patch.object(target, name, value)
    p.start()
    test.addCleanup(p.stop)
    return value


def recording_on(test):
    p = mock.patch.dict(os.environ, {"AUDIT_LOG_ENABLED": "true", "AUDIT_RETENTION_DAYS": "0"})
    p.start()
    test.addCleanup(p.stop)
    return patch(test, audit_crud, "insert", mock.MagicMock())


class RecordTests(unittest.TestCase):
    def setUp(self):
        self.insert = recording_on(self)

    def entry(self):
        self.insert.assert_called_once()
        return self.insert.call_args.args[0]

    def test_an_entry_keeps_who_did_it_as_they_were(self):
        audit.record(ADMIN, "member.removed", target_type="member", target_id=123, target_label="Sara <sara@acme.com>",
                     details={"role": "employee", "unused": None})
        self.assertEqual(self.entry(), {
            "company_id": COMPANY, "actor_user_id": ADMIN["user_id"], "actor_name": "Omar Haddad",
            "actor_email": "omar@acme.com", "actor_role": "admin", "action": "member.removed",
            "target_type": "member", "target_id": "123", "target_label": "Sara <sara@acme.com>",
            "details": {"role": "employee"}, "ip_address": None, "user_agent": None,
        })

    def test_an_entry_without_an_actor_needs_a_company(self):
        audit.record(None, "auth.sign_in_failed")
        self.insert.assert_not_called()
        audit.record(None, "auth.sign_in_failed", company_id=COMPANY, details={"reason": "wrong_password"})
        self.assertEqual((self.entry()["company_id"], self.entry()["actor_user_id"]), (COMPANY, None))

    def test_unknown_actions_are_not_written(self):
        with self.assertLogs("app.audit", "ERROR"):
            audit.record(ADMIN, "member.teleported")
        self.insert.assert_not_called()

    def test_long_labels_are_cut(self):
        audit.record(ADMIN, "document.uploaded", target_label="x" * 1000)
        self.assertEqual(len(self.entry()["target_label"]), 300)

    def test_a_database_failure_never_reaches_the_caller(self):
        self.insert.side_effect = RuntimeError("db down")
        with self.assertLogs("app.audit", "ERROR"):
            audit.record(ADMIN, "company.renamed")  # no exception

    def test_turned_off(self):
        with mock.patch.dict(os.environ, {"AUDIT_LOG_ENABLED": "false"}):
            audit.record(ADMIN, "company.renamed")
        self.insert.assert_not_called()

    def test_every_action_has_a_known_area(self):
        for action in audit.ACTIONS:
            with self.subTest(action=action):
                self.assertRegex(action, r"^[a-z_]+\.[a-z_]+$")
                self.assertIn(action.split(".")[0], audit.AREAS)

    def test_lookup_returns_the_default_when_the_read_fails(self):
        self.assertEqual(audit.lookup(lambda a, b=0: a + b, 1, b=2), 3)
        with self.assertLogs("app.audit", "WARNING"):
            self.assertEqual(audit.lookup(mock.MagicMock(side_effect=RuntimeError("down")), 1, default=[]), [])

    def test_member_label(self):
        self.assertEqual(audit.member_label(ADMIN), "Omar Haddad <omar@acme.com>")
        self.assertEqual(audit.member_label({"email": "sara@acme.com"}), "sara@acme.com")
        self.assertIsNone(audit.member_label(None))


class RequestContextTests(unittest.TestCase):
    """The IP and browser come from the request, also in sync routes and in the upload's worker."""

    def setUp(self):
        self.insert = recording_on(self)
        app = FastAPI()
        app.add_middleware(audit.RequestContextMiddleware)

        @app.post("/sync")
        def sync_route():
            audit.record(ADMIN, "company.renamed")
            return {}

        @app.post("/async")
        async def async_route():
            audit.record(ADMIN, "company.renamed")
            return {}

        self.app = app

    def test_ip_and_user_agent_reach_the_entry(self):
        client = TestClient(self.app, client=("203.0.113.9", 50000))
        for path in ("/sync", "/async"):
            with self.subTest(path=path):
                self.insert.reset_mock()
                client.post(path, headers={"User-Agent": "Mozilla/5.0 " + "x" * 500})
                entry = self.insert.call_args.args[0]
                self.assertEqual(entry["ip_address"], "203.0.113.9")
                self.assertEqual(len(entry["user_agent"]), 300)
                self.assertTrue(entry["user_agent"].startswith("Mozilla/5.0"))

    def test_a_client_that_is_not_an_address_is_left_out(self):
        TestClient(self.app).post("/sync")  # the test client calls itself "testclient"
        self.assertIsNone(self.insert.call_args.args[0]["ip_address"])

    def test_nothing_leaks_between_requests(self):
        TestClient(self.app, client=("203.0.113.9", 1)).post("/sync")
        audit.record(ADMIN, "company.renamed")  # outside any request
        self.assertEqual((self.insert.call_args.args[0]["ip_address"], self.insert.call_args.args[0]["user_agent"]),
                         (None, None))


class PurgeTests(unittest.TestCase):
    def setUp(self):
        self.purge = patch(self, audit_crud, "purge_older_than", mock.MagicMock(return_value=0))
        patch(self, audit, "_last_purge", None)

    def test_at_most_every_six_hours_per_process(self):
        now = [1000.0]
        clock = lambda: now[0]  # noqa: E731
        with mock.patch.dict(os.environ, {"AUDIT_RETENTION_DAYS": "90"}):
            audit._purge_now_and_then(clock)
            now[0] += 3600
            audit._purge_now_and_then(clock)
            now[0] += 6 * 3600
            audit._purge_now_and_then(clock)
        self.assertEqual(self.purge.call_args_list, [mock.call(90), mock.call(90)])

    def test_zero_keeps_everything(self):
        with mock.patch.dict(os.environ, {"AUDIT_RETENTION_DAYS": "0"}):
            audit._purge_now_and_then()
        self.purge.assert_not_called()

    def test_retention_setting(self):
        for value, expected in (("30", 30), ("-5", 0), ("soon", 365)):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"AUDIT_RETENTION_DAYS": value}):
                self.assertEqual(audit.retention_days(), expected)


def row(n, action="member.invited", **extra):
    return {"audit_id": f"00000000-0000-4000-8000-{n:012d}", "created_at": datetime(2026, 12, 1, 9, n, tzinfo=timezone.utc),
            "actor_user_id": ADMIN["user_id"], "actor_name": "Omar Haddad", "actor_email": "omar@acme.com",
            "actor_role": "admin", "action": action, "target_type": "invitation", "target_id": None,
            "target_label": "sara@acme.com", "details": {"role": "employee"}, "ip_address": "203.0.113.9", **extra}


class AuditRouteTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(audit_route.audit_route)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id=ADMIN["user_id"])
        self.client = TestClient(app)
        self.role = patch(self, user_auth, "get_user_role", mock.MagicMock(return_value="admin"))
        patch(self, audit_route, "get_user_by_id", mock.MagicMock(return_value=dict(ADMIN)))
        self.plan = patch(self, plan_crud, "get_company_plan_key", mock.MagicMock(return_value="max"))
        patch(self, usage_limits, "_ENABLED", True)
        self.list = patch(self, audit_crud, "list_entries", mock.MagicMock(return_value=[]))
        self.time = patch(self, audit_crud, "entry_time", mock.MagicMock())
        self.record = patch(self, audit_route.audit, "record", mock.MagicMock())

    def test_entries_newest_first_in_pages(self):
        self.list.return_value = [row(n) for n in range(audit_route.PAGE_SIZE + 1)]
        body = self.client.get("/audit-log").json()
        self.assertEqual(len(body["entries"]), audit_route.PAGE_SIZE)
        self.assertEqual(body["next_before"], body["entries"][-1]["id"])
        self.assertEqual(body["entries"][0], {
            "id": "00000000-0000-4000-8000-000000000000", "at": "2026-12-01T09:00:00Z", "action": "member.invited",
            "area": "member",
            "actor": {"user_id": ADMIN["user_id"], "name": "Omar Haddad", "email": "omar@acme.com", "role": "admin"},
            "target": {"type": "invitation", "id": None, "label": "sara@acme.com"},
            "details": {"role": "employee"}, "ip": "203.0.113.9",
        })
        self.list.assert_called_once_with(COMPANY, prefix=None, actor_id=None, since=None, before=None,
                                          limit=audit_route.PAGE_SIZE + 1)

    def test_the_last_page_has_no_next(self):
        self.list.return_value = [row(1)]
        self.assertIsNone(self.client.get("/audit-log").json()["next_before"])

    def test_a_failed_sign_in_has_no_actor(self):
        self.list.return_value = [row(1, "auth.sign_in_failed", actor_user_id=None, actor_name=None, actor_email=None,
                                      actor_role=None)]
        self.assertIsNone(self.client.get("/audit-log").json()["entries"][0]["actor"])

    def test_filters_and_the_next_page(self):
        at = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.time.return_value = at
        before, actor = "00000000-0000-4000-8000-000000000007", ADMIN["user_id"]
        self.client.get("/audit-log", params={"area": "document", "actor": actor, "days": 30, "before": before})
        self.time.assert_called_once_with(COMPANY, before)
        kwargs = self.list.call_args.kwargs
        self.assertEqual((kwargs["prefix"], kwargs["actor_id"], kwargs["before"]), ("document", actor, (at, before)))
        self.assertIsNotNone(kwargs["since"])

    def test_bad_filters(self):
        self.assertEqual(self.client.get("/audit-log", params={"area": "secrets"}).status_code, 422)
        self.assertEqual(self.client.get("/audit-log", params={"actor": "x"}).status_code, 422)
        self.time.return_value = None
        res = self.client.get("/audit-log", params={"before": "00000000-0000-4000-8000-000000000007"})
        self.assertEqual(res.status_code, 404)

    def test_only_admins_on_max(self):
        self.role.return_value = "hr"
        self.assertEqual(self.client.get("/audit-log").status_code, 403)
        self.role.return_value = "admin"
        self.plan.return_value = "pro"
        res = self.client.get("/audit-log")
        self.assertEqual(res.status_code, 403)
        self.assertEqual(res.json()["detail"]["message"], "The audit log is part of the Max plan.")
        self.assertEqual(self.client.get("/exports/audit-log.csv").status_code, 403)
        self.list.assert_not_called()

    def test_a_database_failure(self):
        self.list.side_effect = RuntimeError("db down")
        with self.assertLogs("app.routes.audit_route", "ERROR"):
            res = self.client.get("/audit-log")
        self.assertEqual((res.status_code, res.json()["detail"]), (500, audit_route._UNAVAILABLE))

    def test_actors(self):
        patch(self, audit_crud, "actors", mock.MagicMock(return_value=[{"user_id": "u", "name": "Omar", "email": "o@a.com"}]))
        self.assertEqual(self.client.get("/audit-log/actors").json(), {"actors": [{"user_id": "u", "name": "Omar", "email": "o@a.com"}]})

    def test_csv_download_is_itself_recorded(self):
        self.list.return_value = [row(1, details={"role": "hr", "departments": ["Sales"]})]
        res = self.client.get("/exports/audit-log.csv", params={"area": "member", "days": 90})
        self.assertEqual(res.status_code, 200)
        text = res.content.decode("utf-8-sig")
        lines = text.strip().splitlines()
        self.assertEqual(lines[0], ",".join(audit_route.EXPORT_HEADER))
        self.assertIn("Invited someone", lines[1])
        self.assertIn("sara@acme.com", lines[1])
        self.record.assert_called_once()
        self.assertEqual(self.record.call_args.args[1], "export.downloaded")
        self.assertEqual(self.record.call_args.kwargs["details"], {"export": "audit_log", "area": "member", "days": 90})

    def test_csv_reads_in_pages(self):
        page = [row(n % 50) for n in range(audit_route._EXPORT_PAGE)]
        self.list.side_effect = [page, [row(1)]]
        self.assertEqual(self.client.get("/exports/audit-log.csv").status_code, 200)
        self.assertEqual(self.list.call_count, 2)
        last = page[-1]
        self.assertEqual(self.list.call_args.kwargs["before"], (last["created_at"], last["audit_id"]))


class WritersTests(unittest.TestCase):
    """A read that is only there for the log never fails the action it records."""

    def test_an_export_still_downloads_when_the_profile_cannot_be_read(self):
        app = FastAPI()
        app.include_router(exports_route.exports_route)
        app.dependency_overrides[user_auth.get_current_user] = lambda: SimpleNamespace(id=ADMIN["user_id"])
        patch(self, user_auth, "get_user_role", mock.MagicMock(return_value="admin"))
        # The route's own check reads the profile; the second read, for the log, fails.
        patch(self, policy_gaps_route, "get_user_by_id", mock.MagicMock(return_value=dict(ADMIN)))
        patch(self, exports_route, "get_user_by_id", mock.MagicMock(side_effect=RuntimeError("db down")))
        patch(self, exports_route.exports_crud, "people", mock.MagicMock(return_value=[]))
        record = patch(self, exports_route.audit, "record", mock.MagicMock())
        with self.assertLogs("app.audit", "WARNING"):
            res = TestClient(app).get("/exports/people.csv")
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(record.call_args.args[0])

    def test_a_password_reset_is_recorded_for_the_member(self):
        app = FastAPI()
        app.include_router(password_reset.password_router)
        patch(self, password_reset, "Supabase_admin", mock.MagicMock())
        session_client = mock.MagicMock()
        session_client.verify_otp.return_value = SimpleNamespace(user=SimpleNamespace(id=ADMIN["user_id"]),
                                                                 session=SimpleNamespace(access_token="jwt"))
        patch(self, password_reset, "session_auth_client", mock.MagicMock(return_value=session_client))
        patch(self, password_reset, "get_user_by_id", mock.MagicMock(return_value=dict(ADMIN)))
        record = patch(self, password_reset.audit, "record", mock.MagicMock())
        res = TestClient(app).post("/password/reset", json={"token_hash": "pkce_" + "a" * 32, "password": "a-new-password"})
        self.assertEqual(res.status_code, 200)
        record.assert_called_once_with(ADMIN, "auth.password_reset", target_type="member", target_id=ADMIN["user_id"],
                                       target_label="Omar Haddad <omar@acme.com>")


if __name__ == "__main__":
    unittest.main()
