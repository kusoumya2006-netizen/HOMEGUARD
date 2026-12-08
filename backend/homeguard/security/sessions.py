"""Session expiry, CSRF validation, step-up tokens, and login rate limiting."""

from __future__ import annotations

import hmac
import secrets
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from homeguard.domain.enums import Role

DEFAULT_SESSION_IDLE_SEC = 1800.0
DEFAULT_SESSION_MAX_SEC = 43200.0
DEFAULT_STEP_UP_TTL_SEC = 300.0
SESSION_COOKIE_NAME = "homeguard_session"
CSRF_HEADER_NAME = "X-CSRF-Token"


@dataclass(slots=True)
class AuthSession:
    """Authenticated server-side session record with idle/max expiry and step-up timestamp."""

    session_id: str
    account_id: str
    username: str
    role: Role
    csrf_token: str
    created_at_sec: float
    last_seen_at_sec: float
    step_up_at_sec: float | None = None
    totp_enrollment_pending: bool = False


class AuthSessionStore:
    """Thread-safe/in-process authenticated session manager with strict TTL enforcement."""

    def __init__(
        self,
        *,
        idle_timeout_sec: float = DEFAULT_SESSION_IDLE_SEC,
        max_lifetime_sec: float = DEFAULT_SESSION_MAX_SEC,
        step_up_ttl_sec: float = DEFAULT_STEP_UP_TTL_SEC,
        monotonic_sec_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._idle_timeout_sec = float(idle_timeout_sec)
        self._max_lifetime_sec = float(max_lifetime_sec)
        self._step_up_ttl_sec = float(step_up_ttl_sec)
        self._monotonic_sec_fn = monotonic_sec_fn
        self._sessions: dict[str, AuthSession] = {}

    def create_session(
        self,
        *,
        account_id: str,
        username: str,
        role: Role,
        grant_step_up: bool = False,
        totp_enrollment_pending: bool = False,
    ) -> AuthSession:
        now = self._monotonic_sec_fn()
        session = AuthSession(
            session_id=secrets.token_urlsafe(32),
            account_id=account_id,
            username=username,
            role=role,
            csrf_token=secrets.token_urlsafe(32),
            created_at_sec=now,
            last_seen_at_sec=now,
            step_up_at_sec=now if grant_step_up else None,
            totp_enrollment_pending=totp_enrollment_pending,
        )
        self._sessions[session.session_id] = session
        return session

    def clear_totp_enrollment_pending(self, session_id: str) -> None:
        session = self._sessions.get(session_id)
        if session is not None:
            session.totp_enrollment_pending = False

    def get_valid_session(self, session_id: str | None) -> AuthSession | None:
        if not session_id:
            return None
        session = self._sessions.get(session_id)
        if session is None:
            return None
        now = self._monotonic_sec_fn()
        if (now - session.last_seen_at_sec) > self._idle_timeout_sec:
            self._sessions.pop(session_id, None)
            return None
        if (now - session.created_at_sec) > self._max_lifetime_sec:
            self._sessions.pop(session_id, None)
            return None
        session.last_seen_at_sec = now
        return session

    def grant_step_up(self, session_id: str) -> bool:
        session = self.get_valid_session(session_id)
        if session is None:
            return False
        session.step_up_at_sec = self._monotonic_sec_fn()
        return True

    def has_valid_step_up(self, session: AuthSession) -> bool:
        if session.step_up_at_sec is None:
            return False
        now = self._monotonic_sec_fn()
        return (now - session.step_up_at_sec) <= self._step_up_ttl_sec

    def validate_csrf(self, session: AuthSession, candidate_token: str | None) -> bool:
        if not candidate_token:
            return False
        return hmac.compare_digest(session.csrf_token, candidate_token.strip())

    def revoke_session(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    def revoke_account_sessions(self, account_id: str) -> int:
        """Immediately revoke every active session belonging to ``account_id``."""
        target_ids = [
            sid for sid, sess in self._sessions.items() if sess.account_id == account_id
        ]
        for sid in target_ids:
            self._sessions.pop(sid, None)
        return len(target_ids)


class LoginRateLimiter:
    """Sliding-window login attempt limiter defending against local brute-force attacks."""

    def __init__(
        self,
        *,
        max_attempts: int = 5,
        window_seconds: float = 60.0,
        monotonic_sec_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_attempts = max_attempts
        self._window_seconds = float(window_seconds)
        self._monotonic_sec_fn = monotonic_sec_fn
        self._failures: dict[str, deque[float]] = {}

    def _prune(self, bucket: deque[float], now: float) -> None:
        cutoff = now - self._window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()

    def is_blocked(self, key: str) -> bool:
        now = self._monotonic_sec_fn()
        bucket = self._failures.get(key)
        if bucket is None:
            return False
        self._prune(bucket, now)
        return len(bucket) >= self._max_attempts

    def record_failure(self, key: str) -> None:
        now = self._monotonic_sec_fn()
        bucket = self._failures.setdefault(key, deque())
        self._prune(bucket, now)
        bucket.append(now)

    def clear(self, key: str) -> None:
        self._failures.pop(key, None)
