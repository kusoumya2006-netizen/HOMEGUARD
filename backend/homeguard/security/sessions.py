"""Session expiry, CSRF validation, step-up tokens, and login rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import Protocol

from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import Role

logger = logging.getLogger(__name__)

DEFAULT_SESSION_IDLE_SEC = 1800.0
DEFAULT_SESSION_MAX_SEC = 43200.0
DEFAULT_STEP_UP_TTL_SEC = 300.0
SESSION_TOUCH_PERSIST_INTERVAL_SEC = 60.0
SESSION_COOKIE_NAME = "homeguard_session"
CSRF_HEADER_NAME = "X-CSRF-Token"


def hash_session_id(session_id: str) -> str:
    """Return SHA-256 hex digest so raw session tokens are never stored at rest."""
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()


class SessionPersistencePort(Protocol):
    """Minimal storage interface for persisting hashed non-demo auth sessions."""

    def upsert_auth_session(
        self,
        *,
        session_id_hash: str,
        account_id: str,
        username: str,
        role: Role,
        csrf_token: str,
        created_at_epoch_sec: float,
        last_seen_at_epoch_sec: float,
        step_up_at_epoch_sec: float | None,
        totp_enrollment_pending: bool,
    ) -> None: ...

    def get_auth_session_by_hash(
        self,
        session_id_hash: str,
    ) -> tuple[str, str, Role, str, float, float, float | None, bool] | None: ...

    def touch_auth_session(self, session_id_hash: str, last_seen_at_epoch_sec: float) -> None: ...

    def update_auth_session_step_up(
        self,
        session_id_hash: str,
        step_up_at_epoch_sec: float,
    ) -> None: ...

    def clear_auth_session_totp_pending(self, session_id_hash: str) -> None: ...

    def delete_auth_session(self, session_id_hash: str) -> None: ...

    def delete_account_auth_sessions(self, account_id: str) -> int: ...

    def prune_expired_auth_sessions(
        self,
        *,
        now_epoch_sec: float,
        idle_timeout_sec: float,
        max_lifetime_sec: float,
    ) -> int: ...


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
    is_demo: bool = False
    last_persisted_seen_sec: float = 0.0


class AuthSessionStore:
    """Thread-safe/in-process session manager with optional encrypted DB persistence."""

    def __init__(
        self,
        *,
        idle_timeout_sec: float = DEFAULT_SESSION_IDLE_SEC,
        max_lifetime_sec: float = DEFAULT_SESSION_MAX_SEC,
        step_up_ttl_sec: float = DEFAULT_STEP_UP_TTL_SEC,
        monotonic_sec_fn: Callable[[], float] = time.monotonic,
        wall_time_fn: Callable[[], float] = time.time,
        persistence: SessionPersistencePort | None = None,
    ) -> None:
        self._idle_timeout_sec = float(idle_timeout_sec)
        self._max_lifetime_sec = float(max_lifetime_sec)
        self._step_up_ttl_sec = float(step_up_ttl_sec)
        self._monotonic_sec_fn = monotonic_sec_fn
        self._uses_custom_monotonic = monotonic_sec_fn is not time.monotonic
        self._uses_custom_wall = wall_time_fn is not time.time
        self._wall_time_fn = wall_time_fn
        self._persistence = persistence
        self._sessions: dict[str, AuthSession] = {}

    def attach_persistence(self, persistence: SessionPersistencePort | None) -> None:
        """Attach encrypted session repository so sessions survive backend restarts."""
        self._persistence = persistence
        if persistence is not None:
            with suppress(Exception):
                persistence.prune_expired_auth_sessions(
                    now_epoch_sec=self._now(),
                    idle_timeout_sec=self._idle_timeout_sec,
                    max_lifetime_sec=self._max_lifetime_sec,
                )

    def _now(self) -> float:
        if self._uses_custom_wall:
            return self._wall_time_fn()
        if self._uses_custom_monotonic:
            return self._monotonic_sec_fn()
        return self._wall_time_fn() if self._persistence is not None else self._monotonic_sec_fn()

    def create_session(
        self,
        *,
        account_id: str,
        username: str,
        role: Role,
        grant_step_up: bool = False,
        totp_enrollment_pending: bool = False,
        is_demo: bool = False,
    ) -> AuthSession:
        now = self._now()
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
            is_demo=is_demo,
            last_persisted_seen_sec=now,
        )
        self._sessions[session.session_id] = session
        if self._persistence is not None and not is_demo:
            try:
                self._persistence.upsert_auth_session(
                    session_id_hash=hash_session_id(session.session_id),
                    account_id=account_id,
                    username=username,
                    role=role,
                    csrf_token=session.csrf_token,
                    created_at_epoch_sec=session.created_at_sec,
                    last_seen_at_epoch_sec=session.last_seen_at_sec,
                    step_up_at_epoch_sec=session.step_up_at_sec,
                    totp_enrollment_pending=totp_enrollment_pending,
                )
            except Exception:
                log_diagnostic(
                    logger,
                    logging.WARNING,
                    "security_audit",
                    fields={"outcome": "failed", "error_code": "AUTH_SESSION_PERSIST_FAILED"},
                )
        return session

    def clear_totp_enrollment_pending(self, session_id: str) -> None:
        session = self._sessions.get(session_id)
        if session is not None:
            session.totp_enrollment_pending = False
            if self._persistence is not None and not session.is_demo:
                with suppress(Exception):
                    self._persistence.clear_auth_session_totp_pending(
                        hash_session_id(session_id)
                    )

    def get_valid_session_with_reason(
        self,
        session_id: str | None,
    ) -> tuple[AuthSession | None, str]:
        """Validate session and return safe reason code without exposing token contents."""
        if not session_id:
            return None, "missing_cookie"
        session = self._sessions.get(session_id)
        if session is None and self._persistence is not None:
            with suppress(Exception):
                row = self._persistence.get_auth_session_by_hash(hash_session_id(session_id))
                if row is not None:
                    (
                        account_id,
                        username,
                        role,
                        csrf_token,
                        created_at,
                        last_seen_at,
                        step_up_at,
                        totp_pending,
                    ) = row
                    session = AuthSession(
                        session_id=session_id,
                        account_id=account_id,
                        username=username,
                        role=role,
                        csrf_token=csrf_token,
                        created_at_sec=created_at,
                        last_seen_at_sec=last_seen_at,
                        step_up_at_sec=step_up_at,
                        totp_enrollment_pending=totp_pending,
                        is_demo=False,
                        last_persisted_seen_sec=last_seen_at,
                    )
                    self._sessions[session_id] = session
        if session is None:
            return None, "not_found"
        now = self._now()
        if (now - session.last_seen_at_sec) > self._idle_timeout_sec:
            self._sessions.pop(session_id, None)
            if self._persistence is not None and not session.is_demo:
                with suppress(Exception):
                    self._persistence.delete_auth_session(hash_session_id(session_id))
            return None, "idle_expired"
        if (now - session.created_at_sec) > self._max_lifetime_sec:
            self._sessions.pop(session_id, None)
            if self._persistence is not None and not session.is_demo:
                with suppress(Exception):
                    self._persistence.delete_auth_session(hash_session_id(session_id))
            return None, "max_expired"
        session.last_seen_at_sec = now
        if (
            self._persistence is not None
            and not session.is_demo
            and (now - session.last_persisted_seen_sec) >= SESSION_TOUCH_PERSIST_INTERVAL_SEC
        ):
            session.last_persisted_seen_sec = now
            with suppress(Exception):
                self._persistence.touch_auth_session(hash_session_id(session_id), now)
        return session, "valid"

    def get_valid_session(self, session_id: str | None) -> AuthSession | None:
        session, _ = self.get_valid_session_with_reason(session_id)
        return session

    def grant_step_up(self, session_id: str) -> bool:
        session = self.get_valid_session(session_id)
        if session is None:
            return False
        now = self._now()
        session.step_up_at_sec = now
        if self._persistence is not None and not session.is_demo:
            with suppress(Exception):
                self._persistence.update_auth_session_step_up(hash_session_id(session_id), now)
        return True

    def has_valid_step_up(self, session: AuthSession) -> bool:
        if session.step_up_at_sec is None:
            return False
        now = self._now()
        return (now - session.step_up_at_sec) <= self._step_up_ttl_sec

    def validate_csrf(self, session: AuthSession, candidate_token: str | None) -> bool:
        if not candidate_token:
            return False
        return hmac.compare_digest(session.csrf_token, candidate_token.strip())

    def revoke_session(self, session_id: str) -> None:
        removed = self._sessions.pop(session_id, None)
        if self._persistence is not None and (removed is None or not removed.is_demo):
            with suppress(Exception):
                self._persistence.delete_auth_session(hash_session_id(session_id))

    def revoke_account_sessions(self, account_id: str) -> int:
        """Immediately revoke every active session belonging to ``account_id``."""
        target_ids = [
            sid for sid, sess in self._sessions.items() if sess.account_id == account_id
        ]
        for sid in target_ids:
            self._sessions.pop(sid, None)
        db_deleted = 0
        if self._persistence is not None:
            with suppress(Exception):
                db_deleted = self._persistence.delete_account_auth_sessions(account_id)
        return max(len(target_ids), db_deleted)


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
