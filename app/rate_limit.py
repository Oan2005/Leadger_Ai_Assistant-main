"""
Rate limits
===========

Sliding-window limits kept in memory, as FastAPI dependencies:

  * chat (`/employee/question`, `/employee/question/stream`): per user, because every question costs
    LLM credit. CHAT_RATE_PER_MINUTE (default 10) and CHAT_RATE_PER_DAY (default 300).
  * sign-in, sign-up and password reset: per client IP, against password guessing and email
    flooding. AUTH_RATE_PER_MINUTE (default 10) and PASSWORD_RESET_RATE_PER_HOUR (default 5).
  * uploads: per user. UPLOAD_RATE_PER_HOUR (default 30).
  * HR requests: per user. HR_REQUEST_RATE_PER_DAY (default 20).

A limit set to 0 is off; RATE_LIMITS_ENABLED=false turns them all off (the test suites do). Over the limit, the request gets 429 with a Retry-After header.

The counters live in this process, so they hold for the single-worker container this app runs in
(see Dockerfile). With several workers or machines each would count separately; move the counters to
a shared store such as Redis before scaling out.

Behind a proxy the client IP is only right when uvicorn trusts the proxy's X-Forwarded-For
(`--proxy-headers --forwarded-allow-ips`, set in the Dockerfile).
"""
import math
import os
import threading
import time
from collections import deque

from fastapi import Depends, HTTPException, Request

from app.auth.user_auth import get_current_user, require_admin, require_hr_admin

MINUTE, HOUR, DAY = 60, 3600, 86400


_ENABLED = os.getenv("RATE_LIMITS_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")


def _env_int(name: str, default: int) -> int:
    if not _ENABLED:
        return 0
    try:
        return max(0, int(os.getenv(name, str(default))))
    except ValueError:
        return default


class SlidingWindow:
    """At most `limit` hits per `window` seconds for each key. Thread-safe."""

    _PRUNE_EVERY = 1000

    def __init__(self, limit: int, window: float, clock=time.monotonic):
        self.limit = limit
        self.window = window
        self._clock = clock
        self._hits: dict[str, deque] = {}
        self._lock = threading.Lock()
        self._calls = 0

    def hit(self, key: str) -> float:
        """Records a hit and returns 0, or, when the key is over its limit, records nothing and returns
        the seconds until it may try again."""
        if self.limit <= 0:
            return 0.0
        now = self._clock()
        with self._lock:
            self._calls += 1
            if self._calls % self._PRUNE_EVERY == 0:
                self._prune(now)
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return hits[0] + self.window - now
            hits.append(now)
            return 0.0

    def _prune(self, now: float) -> None:
        stale = [k for k, h in self._hits.items() if not h or h[-1] <= now - self.window]
        for k in stale:
            del self._hits[k]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def _too_many(retry_after: float, message: str) -> HTTPException:
    seconds = max(1, math.ceil(retry_after))
    return HTTPException(status_code=429, detail=message, headers={"Retry-After": str(seconds)})


def _wait_text(seconds: float) -> str:
    if seconds < 90:
        return f"{max(1, math.ceil(seconds))} seconds"
    if seconds < 5400:
        return f"{math.ceil(seconds / 60)} minutes"
    return f"{math.ceil(seconds / 3600)} hours"


def _check(windows: list[SlidingWindow], key: str, message: str) -> None:
    for window in windows:
        wait = window.hit(key)
        if wait > 0:
            raise _too_many(wait, f"{message} Please try again in {_wait_text(wait)}.")


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _user_key(user) -> str:
    return str(getattr(user, "id", None) or getattr(user, "user_id", None) or user)


CHAT = [SlidingWindow(_env_int("CHAT_RATE_PER_MINUTE", 10), MINUTE),
        SlidingWindow(_env_int("CHAT_RATE_PER_DAY", 300), DAY)]
AUTH = [SlidingWindow(_env_int("AUTH_RATE_PER_MINUTE", 10), MINUTE)]
PASSWORD_RESET = [SlidingWindow(_env_int("PASSWORD_RESET_RATE_PER_HOUR", 5), HOUR)]
UPLOAD = [SlidingWindow(_env_int("UPLOAD_RATE_PER_HOUR", 30), HOUR)]
HR_REQUEST = [SlidingWindow(_env_int("HR_REQUEST_RATE_PER_DAY", 20), DAY)]
TEST_EMAIL = [SlidingWindow(_env_int("TEST_EMAIL_RATE_PER_HOUR", 5), HOUR)]
# "Try a question" on the approved answers page: each try can cost an LLM check.
ANSWER_CHECK = [SlidingWindow(_env_int("ANSWER_CHECK_RATE_PER_HOUR", 60), HOUR)]
ALL = CHAT + AUTH + PASSWORD_RESET + UPLOAD + HR_REQUEST + TEST_EMAIL + ANSWER_CHECK


def reset_all() -> None:
    """Clears every counter (tests)."""
    for window in ALL:
        window.reset()


def check_chat(user_id: str) -> None:
    """A person's chat limits, shared by the website and the chat apps (app/chat_apps/asking.py)."""
    _check(CHAT, str(user_id), "You've asked a lot of questions in a short time.")


def limit_chat(current_user=Depends(get_current_user)):
    check_chat(_user_key(current_user))


def limit_auth(request: Request):
    _check(AUTH, client_ip(request), "Too many attempts from your network.")


def limit_password_reset(request: Request):
    _check(PASSWORD_RESET, client_ip(request), "Too many password reset requests.")


def limit_upload(current_user=Depends(require_admin)):
    _check(UPLOAD, _user_key(current_user), "Too many uploads.")


def limit_hr_request(current_user=Depends(get_current_user)):
    _check(HR_REQUEST, _user_key(current_user), "You've sent many HR requests today.")


def limit_test_email(current_user=Depends(require_hr_admin)):
    _check(TEST_EMAIL, _user_key(current_user), "You've sent several test emails already.")


def limit_answer_check(current_user=Depends(require_hr_admin)):
    _check(ANSWER_CHECK, _user_key(current_user), "You've tried a lot of questions in a short time.")
