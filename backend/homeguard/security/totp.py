"""Pure-stdlib RFC 6238 offline TOTP implementation (HMAC-SHA1, 6 digits, 30s step)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote

DEFAULT_PENDING_TOTP_TTL_SEC = 600.0
DEFAULT_PENDING_TOTP_MAX_ATTEMPTS = 5


def generate_totp_secret(num_bytes: int = 20) -> str:
    """Generate a base32-encoded offline TOTP shared secret."""
    if num_bytes < 16:
        raise ValueError("num_bytes must be >= 16")
    raw = secrets.token_bytes(num_bytes)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def _normalize_b32_secret(secret: str) -> bytes:
    cleaned = secret.strip().replace(" ", "").upper()
    pad_len = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ("=" * pad_len), casefold=True)


def compute_totp(
    secret: str,
    *,
    for_time: float | None = None,
    step_seconds: int = 30,
    digits: int = 6,
) -> str:
    """Compute RFC 6238 TOTP code for ``for_time`` (defaults to current UTC epoch)."""
    key = _normalize_b32_secret(secret)
    timestamp = time.time() if for_time is None else float(for_time)
    counter = int(timestamp // step_seconds)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    truncated = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{truncated % (10**digits):0{digits}d}"


def verify_totp(
    secret: str,
    code: str,
    *,
    for_time: float | None = None,
    step_seconds: int = 30,
    window: int = 1,
) -> bool:
    """Verify a 6-digit TOTP code with +/- ``window`` step tolerance in constant time."""
    candidate = code.strip()
    if len(candidate) != 6 or not candidate.isdigit():
        return False
    base_time = time.time() if for_time is None else float(for_time)
    matched = False
    for offset in range(-window, window + 1):
        expected = compute_totp(
            secret,
            for_time=base_time + (offset * step_seconds),
            step_seconds=step_seconds,
        )
        if hmac.compare_digest(candidate, expected):
            matched = True
    return matched


def build_provisioning_uri(secret: str, username: str, issuer: str = "HOMEGUARD AI") -> str:
    """Build an offline otpauth:// URI for authenticator apps."""
    label = quote(f"{issuer}:{username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"


@dataclass(slots=True)
class PendingTotpEnrollment:
    """Ephemeral unconfirmed TOTP enrollment waiting for 6-digit verification."""

    pending_id: str
    account_id: str
    secret: str
    provisioning_uri: str
    requires_replacement_confirmation: bool
    created_at_sec: float
    expires_at_sec: float
    failed_attempts: int = 0


class PendingTotpError(ValueError):
    """Raised when a pending TOTP enrollment is missing, expired, unconfirmed, or invalid."""

    def __init__(self, message: str, *, error_code: str) -> None:
        super().__init__(message)
        self.error_code = error_code


class PendingTotpStore:
    """In-memory TTL store holding unverified TOTP enrollments prior to activation."""

    def __init__(
        self,
        *,
        ttl_seconds: float = DEFAULT_PENDING_TOTP_TTL_SEC,
        max_attempts: int = DEFAULT_PENDING_TOTP_MAX_ATTEMPTS,
        monotonic_sec_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be > 0")
        if max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        self._ttl_seconds = float(ttl_seconds)
        self._max_attempts = int(max_attempts)
        self._monotonic_sec_fn = monotonic_sec_fn
        self._pending_by_account: dict[str, PendingTotpEnrollment] = {}

    @property
    def ttl_seconds(self) -> float:
        return self._ttl_seconds

    def _purge_expired(self) -> None:
        now = self._monotonic_sec_fn()
        expired = [
            acct_id
            for acct_id, entry in self._pending_by_account.items()
            if now > entry.expires_at_sec
        ]
        for acct_id in expired:
            self._pending_by_account.pop(acct_id, None)

    def create_pending(
        self,
        *,
        account_id: str,
        username: str,
        replacing_active: bool,
    ) -> PendingTotpEnrollment:
        """Generate a new pending secret & URI without activating TOTP in SQLCipher."""
        self._purge_expired()
        now = self._monotonic_sec_fn()
        secret = generate_totp_secret()
        entry = PendingTotpEnrollment(
            pending_id=secrets.token_urlsafe(16),
            account_id=account_id,
            secret=secret,
            provisioning_uri=build_provisioning_uri(secret, username),
            requires_replacement_confirmation=replacing_active,
            created_at_sec=now,
            expires_at_sec=now + self._ttl_seconds,
        )
        self._pending_by_account[account_id] = entry
        return entry

    def get_active_pending(self, account_id: str) -> PendingTotpEnrollment | None:
        """Return unexpired pending enrollment for ``account_id``, or None."""
        self._purge_expired()
        return self._pending_by_account.get(account_id)

    def confirm_and_consume(
        self,
        *,
        account_id: str,
        pending_id: str,
        totp_code: str,
        confirm_replace: bool,
        has_active_secret: bool,
    ) -> PendingTotpEnrollment:
        """Verify 6-digit code against pending secret and consume only on success."""
        self._purge_expired()
        entry = self._pending_by_account.get(account_id)
        if entry is None or not hmac.compare_digest(entry.pending_id, pending_id.strip()):
            raise PendingTotpError(
                "Pending TOTP enrollment expired or not found. Start setup again.",
                error_code="TOTP_PENDING_EXPIRED",
            )
        if (entry.requires_replacement_confirmation or has_active_secret) and not confirm_replace:
            raise PendingTotpError(
                "Explicit confirmation is required to replace an active authenticator key.",
                error_code="TOTP_REPLACE_CONFIRMATION_REQUIRED",
            )
        if not verify_totp(entry.secret, totp_code):
            entry.failed_attempts += 1
            if entry.failed_attempts >= self._max_attempts:
                self._pending_by_account.pop(account_id, None)
                raise PendingTotpError(
                    "Too many invalid verification attempts. Restart TOTP setup.",
                    error_code="TOTP_CONFIRM_ATTEMPTS_EXCEEDED",
                )
            raise PendingTotpError(
                "Invalid 6-digit authenticator code.",
                error_code="TOTP_CONFIRM_CODE_INVALID",
            )
        self._pending_by_account.pop(account_id, None)
        return entry

    def discard(self, account_id: str) -> bool:
        """Discard any pending enrollment cleanly without activating TOTP."""
        self._purge_expired()
        return self._pending_by_account.pop(account_id, None) is not None
