"""Rate limits (app/rate_limit.py): the sliding window, and 429s with Retry-After from the endpoints."""
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import support  # noqa: F401  (must run before any `app` import)

from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import rate_limit  # noqa: E402
from app.auth import user_auth  # noqa: E402
from app.rate_limit import SlidingWindow  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class SlidingWindowTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.window = SlidingWindow(3, 60, clock=self.clock)

    def test_allows_up_to_the_limit_then_says_how_long_to_wait(self):
        for _ in range(3):
            self.assertEqual(self.window.hit("a"), 0)
            self.clock.now += 10
        self.assertAlmostEqual(self.window.hit("a"), 30)  # first hit at 1000 expires at 1060; now 1030

    def test_the_window_slides(self):
        for _ in range(3):
            self.window.hit("a")
        self.clock.now += 60
        self.assertEqual(self.window.hit("a"), 0)

    def test_refused_hits_are_not_counted(self):
        for _ in range(3):
            self.window.hit("a")
        for _ in range(5):
            self.assertGreater(self.window.hit("a"), 0)
        self.clock.now += 60
        self.assertEqual(self.window.hit("a"), 0)

    def test_keys_are_independent(self):
        for _ in range(3):
            self.window.hit("a")
        self.assertEqual(self.window.hit("b"), 0)

    def test_zero_turns_the_limit_off(self):
        window = SlidingWindow(0, 60, clock=self.clock)
        self.assertTrue(all(window.hit("a") == 0 for _ in range(100)))

    def test_idle_keys_are_pruned(self):
        window = SlidingWindow(3, 60, clock=self.clock)
        window._PRUNE_EVERY = 2
        window.hit("a")
        self.clock.now += 61
        window.hit("b")
        self.assertEqual(set(window._hits), {"b"})


class DependencyTests(unittest.TestCase):
    """The dependencies, on a small app, with real limits patched in."""

    def setUp(self):
        self.clock = Clock()
        patches = {
            "CHAT": [SlidingWindow(2, 60, clock=self.clock), SlidingWindow(3, 86400, clock=self.clock)],
            "AUTH": [SlidingWindow(2, 60, clock=self.clock)],
        }
        for name, value in patches.items():
            p = mock.patch.object(rate_limit, name, value)
            p.start()
            self.addCleanup(p.stop)
        app = FastAPI()
        self.user = SimpleNamespace(id="user-1")
        app.dependency_overrides[user_auth.get_current_user] = lambda: self.user

        @app.post("/chat", dependencies=[Depends(rate_limit.limit_chat)])
        def chat():
            return {"ok": True}

        @app.post("/signin", dependencies=[Depends(rate_limit.limit_auth)])
        def signin():
            return {"ok": True}

        self.client = TestClient(app)

    def test_chat_is_limited_per_user_with_retry_after(self):
        self.assertEqual([self.client.post("/chat").status_code for _ in range(2)], [200, 200])
        res = self.client.post("/chat")
        self.assertEqual(res.status_code, 429)
        self.assertEqual(res.headers["Retry-After"], "60")
        self.assertIn("try again in 60 seconds", res.json()["detail"])
        self.user = SimpleNamespace(id="user-2")
        self.assertEqual(self.client.post("/chat").status_code, 200)

    def test_the_daily_chat_limit_applies_after_the_minute_one(self):
        for _ in range(2):
            self.client.post("/chat")
        self.clock.now += 61
        self.assertEqual(self.client.post("/chat").status_code, 200)
        self.clock.now += 61
        res = self.client.post("/chat")
        self.assertEqual(res.status_code, 429)
        self.assertIn("hours", res.json()["detail"])

    def test_auth_is_limited_per_ip(self):
        codes = [self.client.post("/signin").status_code for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])


class WiringTests(unittest.TestCase):
    """The limits are attached to the endpoints that cost money or guard passwords."""

    def deps(self, router, path, method="POST"):
        for route in router.routes:
            if route.path == path and method in route.methods:
                return {d.call for d in route.dependant.dependencies}
        self.fail(f"{method} {path} not found")

    def test_endpoints_are_limited(self):
        from app.auth.Auth_endpoint import auth_router
        from app.auth.password_reset import password_router
        from app.routes.Admin_document_operations import admin_router
        from app.routes.employee_assistant_route import employee_router
        from app.routes.hr_requests_route import hr_requests_route

        expected = [
            (employee_router, "/employee/question", rate_limit.limit_chat),
            (employee_router, "/employee/question/stream", rate_limit.limit_chat),
            (auth_router, "/signin", rate_limit.limit_auth),
            (auth_router, "/signup", rate_limit.limit_auth),
            (auth_router, "/signup/invited", rate_limit.limit_auth),
            (password_router, "/password/forgot", rate_limit.limit_password_reset),
            (password_router, "/password/reset", rate_limit.limit_auth),
            (admin_router, "/upload", rate_limit.limit_upload),
            (hr_requests_route, "/hr-requests", rate_limit.limit_hr_request),
        ]
        for router, path, limiter in expected:
            with self.subTest(path=path):
                self.assertIn(limiter, self.deps(router, path))


if __name__ == "__main__":
    unittest.main()
