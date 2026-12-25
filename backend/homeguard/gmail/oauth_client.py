"""Google OAuth 2.0 PKCE, profile verification, incremental Gmail sync & metadata ingestion."""

from __future__ import annotations

import base64
import email.utils
import hashlib
import logging
import re
import secrets
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol
from urllib.parse import urlencode
from uuid import uuid4

import httpx

from homeguard.api.events import EventBus
from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import GmailSettings, IntegrationGatewaySettings
from homeguard.domain.enums import Role
from homeguard.gateway.policy import EgressBlockedError, IntegrationGateway
from homeguard.gmail.intelligence import EmailMessageInput, analyze_email_message
from homeguard.gmail.repository import GmailConnectionView, GmailOAuthTokens, GmailRepository
from homeguard.intelligence_hub.extractor import (
    ExtractedCandidateDraft,
    extract_intelligence_from_email,
)

if TYPE_CHECKING:
    from homeguard.intelligence_hub import UnifiedIntelligenceHubService

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_REQUIRED_SCOPES = f"{GMAIL_READONLY_SCOPE} {GMAIL_SEND_SCOPE}"

GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"
GMAIL_PROFILE_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/profile"
GMAIL_HISTORY_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/history"
GMAIL_MESSAGES_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
GMAIL_SEND_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"

_FORBIDDEN_GMAIL_SCOPES: frozenset[str] = frozenset(
    {
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/gmail.compose",
        "https://www.googleapis.com/auth/gmail.insert",
        "https://mail.google.com/",
    }
)

_METADATA_HEADERS: tuple[str, ...] = ("From", "To", "Subject", "Date", "Message-ID")
_EMAIL_ADDRESS_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
_URGENT_KEYWORDS: tuple[str, ...] = ("urgent", "emergency", "immediate", "critical", "alert")
_HIGH_KEYWORDS: tuple[str, ...] = ("important", "deadline", "pickup", "medical", "school notice")

logger = logging.getLogger("homeguard.gmail")


class GmailAuthError(RuntimeError):
    """Raised when Google OAuth configuration, scope/account check, or token refresh fails."""

    def __init__(self, message: str, *, error_code: str = "GMAIL_AUTH_FAILED") -> None:
        super().__init__(message)
        self.error_code = error_code


class GmailOAuthNotConfiguredError(GmailAuthError):
    """Raised when parent OAuth client credentials have not been configured."""

    def __init__(self) -> None:
        super().__init__(
            "Google OAuth client_id is not configured yet. Set HOMEGUARD_GMAIL__CLIENT_ID "
            "(and optional HOMEGUARD_GMAIL__CLIENT_SECRET) in your local configuration.",
            error_code="OAUTH_NOT_CONFIGURED",
        )


@dataclass(frozen=True, slots=True)
class HttpResponseData:
    """Minimal HTTP response envelope decoupled from concrete HTTP clients."""

    status_code: int
    body: dict[str, Any]


QueryParams = list[tuple[str, str]] | dict[str, str] | None


class HttpTransport(Protocol):
    """Protocol for bounded HTTPS requests (injectable in offline unit tests)."""

    def post_form(
        self,
        url: str,
        *,
        data: dict[str, str],
        timeout_sec: float,
    ) -> HttpResponseData: ...

    def get_json(
        self,
        url: str,
        *,
        params: QueryParams = None,
        headers: dict[str, str] | None = None,
        timeout_sec: float = 10.0,
    ) -> HttpResponseData: ...

    def post_json(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str] | None = None,
        timeout_sec: float = 10.0,
    ) -> HttpResponseData: ...


class HttpxTransport:
    """Production HTTPS transport over httpx with strict timeouts and TLS verification."""

    def post_form(
        self,
        url: str,
        *,
        data: dict[str, str],
        timeout_sec: float,
    ) -> HttpResponseData:
        try:
            with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
                res = client.post(url, data=data)
        except httpx.HTTPError as exc:
            raise GmailAuthError(
                f"Network error contacting Google OAuth endpoint: {exc.__class__.__name__}",
                error_code="GMAIL_NETWORK_ERROR",
            ) from exc
        parsed: dict[str, Any]
        try:
            raw_json = res.json()
            parsed = raw_json if isinstance(raw_json, dict) else {}
        except ValueError:
            parsed = {}
        return HttpResponseData(status_code=res.status_code, body=parsed)

    def get_json(
        self,
        url: str,
        *,
        params: QueryParams = None,
        headers: dict[str, str] | None = None,
        timeout_sec: float = 10.0,
    ) -> HttpResponseData:
        try:
            req_params: Any = params
            with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
                res = client.get(url, params=req_params, headers=headers)
        except httpx.HTTPError as exc:
            raise GmailAuthError(
                f"Network error contacting Gmail API: {exc.__class__.__name__}",
                error_code="GMAIL_NETWORK_ERROR",
            ) from exc
        parsed: dict[str, Any]
        try:
            raw_json = res.json()
            parsed = raw_json if isinstance(raw_json, dict) else {}
        except ValueError:
            parsed = {}
        return HttpResponseData(status_code=res.status_code, body=parsed)

    def post_json(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str] | None = None,
        timeout_sec: float = 10.0,
    ) -> HttpResponseData:
        try:
            with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
                res = client.post(url, json=json_body, headers=headers)
        except httpx.HTTPError as exc:
            raise GmailAuthError(
                f"Network error sending Gmail message: {exc.__class__.__name__}",
                error_code="GMAIL_NETWORK_ERROR",
            ) from exc
        parsed: dict[str, Any]
        try:
            raw_json = res.json()
            parsed = raw_json if isinstance(raw_json, dict) else {}
        except ValueError:
            parsed = {}
        return HttpResponseData(status_code=res.status_code, body=parsed)


@dataclass(frozen=True, slots=True)
class _PendingOAuthState:
    account_id: str
    code_verifier: str
    expires_at_utc: datetime


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _validate_granted_scopes(scope_str: str) -> str:
    scopes = [s.strip() for s in scope_str.split() if s.strip()]
    if any(sc in _FORBIDDEN_GMAIL_SCOPES for sc in scopes):
        raise GmailAuthError(
            "OAuth token includes disallowed Gmail modification scope; refusing connection.",
            error_code="GMAIL_SCOPE_FORBIDDEN",
        )
    if GMAIL_READONLY_SCOPE not in scopes or GMAIL_SEND_SCOPE not in scopes:
        raise GmailAuthError(
            "OAuth token must authorize both gmail.readonly and gmail.send minimum scopes.",
            error_code="GMAIL_SCOPE_MISSING",
        )
    return " ".join(scopes)


def _is_token_expired(expires_at_utc: str | None, *, now_utc: datetime) -> bool:
    if not expires_at_utc:
        return False
    try:
        exp = datetime.fromisoformat(expires_at_utc.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return True
    return now_utc >= exp - timedelta(seconds=60)


class GmailOAuthClient:
    """Manages PKCE authorization URLs, token exchange, identity verification & revocation."""

    def __init__(
        self,
        *,
        settings: GmailSettings,
        repository: GmailRepository,
        transport: HttpTransport | None = None,
        gateway: IntegrationGateway | None = None,
    ) -> None:
        self._settings = settings
        self._repo = repository
        self._transport: HttpTransport = transport or HttpxTransport()
        self._gateway = gateway or IntegrationGateway(IntegrationGatewaySettings())
        self._lock = threading.Lock()
        self._pending_states: dict[str, _PendingOAuthState] = {}

    def _assert_egress(self, url: str, *, purpose: str) -> None:
        try:
            self._gateway.assert_external_allowed(url, purpose=purpose)
        except EgressBlockedError as exc:
            raise GmailAuthError(str(exc), error_code=exc.error_code) from exc

    @property
    def is_configured(self) -> bool:
        return self._settings.oauth_configured

    def build_authorization_url(self, *, account_id: str) -> dict[str, Any]:
        if not self._settings.oauth_configured or not self._settings.client_id:
            raise GmailOAuthNotConfiguredError()

        state = secrets.token_urlsafe(24)
        code_verifier = secrets.token_urlsafe(48)
        now = datetime.now(tz=UTC)
        expires_at = now + timedelta(minutes=10)

        with self._lock:
            stale_keys = [k for k, v in self._pending_states.items() if v.expires_at_utc <= now]
            for key in stale_keys:
                del self._pending_states[key]
            self._pending_states[state] = _PendingOAuthState(
                account_id=account_id,
                code_verifier=code_verifier,
                expires_at_utc=expires_at,
            )

        query = urlencode(
            {
                "client_id": self._settings.client_id.strip(),
                "redirect_uri": self._settings.redirect_uri,
                "response_type": "code",
                "scope": GMAIL_REQUIRED_SCOPES,
                "access_type": "offline",
                "prompt": "consent",
                "include_granted_scopes": "false",
                "code_challenge": _pkce_challenge(code_verifier),
                "code_challenge_method": "S256",
                "state": state,
            }
        )
        return {
            "authorization_url": f"{GOOGLE_AUTH_ENDPOINT}?{query}",
            "state": state,
            "scope": GMAIL_REQUIRED_SCOPES,
            "scopes": [GMAIL_READONLY_SCOPE, GMAIL_SEND_SCOPE],
            "dedicated_account_email": self._settings.dedicated_account_email,
            "expires_in_seconds": 600,
        }

    def fetch_gmail_profile(self, *, access_token: str) -> tuple[str, str | None]:
        """Call users.getProfile to retrieve verified emailAddress and current historyId."""
        self._assert_egress(GMAIL_PROFILE_ENDPOINT, purpose="gmail_profile")
        prof_res = self._transport.get_json(
            GMAIL_PROFILE_ENDPOINT,
            params=None,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout_sec=self._settings.request_timeout_sec,
        )
        if prof_res.status_code != 200:
            raise GmailAuthError(
                f"Failed verifying Gmail profile (HTTP {prof_res.status_code}).",
                error_code="GMAIL_PROFILE_VERIFICATION_FAILED",
            )
        email_addr = str(prof_res.body.get("emailAddress") or "").strip().lower()
        history_id = (
            str(prof_res.body["historyId"]).strip() if prof_res.body.get("historyId") else None
        )
        if not email_addr:
            raise GmailAuthError(
                "Gmail users.getProfile response did not include emailAddress.",
                error_code="GMAIL_PROFILE_MISSING_EMAIL",
            )
        return email_addr, history_id

    def exchange_authorization_code(
        self,
        *,
        account_id: str,
        code: str,
        state: str,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> GmailConnectionView:
        if not self._settings.oauth_configured or not self._settings.client_id:
            raise GmailOAuthNotConfiguredError()

        with self._lock:
            pending = self._pending_states.pop(state, None)
        now = datetime.now(tz=UTC)
        if pending is None or pending.account_id != account_id or pending.expires_at_utc <= now:
            raise GmailAuthError(
                "Invalid or expired Gmail OAuth state parameter.",
                error_code="GMAIL_OAUTH_STATE_INVALID",
            )

        form_data: dict[str, str] = {
            "client_id": self._settings.client_id.strip(),
            "code": code.strip(),
            "code_verifier": pending.code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": self._settings.redirect_uri,
        }
        if self._settings.client_secret is not None:
            secret_val = self._settings.client_secret.get_secret_value().strip()
            if secret_val:
                form_data["client_secret"] = secret_val

        self._assert_egress(GOOGLE_TOKEN_ENDPOINT, purpose="gmail_oauth_exchange")
        res = self._transport.post_form(
            GOOGLE_TOKEN_ENDPOINT,
            data=form_data,
            timeout_sec=self._settings.request_timeout_sec,
        )
        if res.status_code != 200 or not res.body.get("access_token"):
            err_code = str(res.body.get("error") or "GMAIL_TOKEN_EXCHANGE_FAILED")
            raise GmailAuthError(
                f"Failed to exchange Google OAuth authorization code ({err_code}).",
                error_code="GMAIL_TOKEN_EXCHANGE_FAILED",
            )

        granted_scope = _validate_granted_scopes(str(res.body.get("scope") or ""))
        access_token = str(res.body["access_token"])
        refresh_token = str(res.body["refresh_token"]) if res.body.get("refresh_token") else None

        # Verify connected Gmail identity strictly matches dedicated HOMEGUARD account.
        verified_email, history_id = self.fetch_gmail_profile(access_token=access_token)
        expected_email = self._settings.dedicated_account_email.strip().lower()
        if verified_email != expected_email:
            revoke_target = refresh_token or access_token
            with suppress(GmailAuthError):
                self._transport.post_form(
                    GOOGLE_REVOKE_ENDPOINT,
                    data={"token": revoke_target},
                    timeout_sec=min(5.0, self._settings.request_timeout_sec),
                )
            raise GmailAuthError(
                f"Authenticated Gmail account mismatch: expected {expected_email}, "
                f"but signed in as {verified_email}.",
                error_code="GMAIL_ACCOUNT_MISMATCH",
            )

        expires_in = int(res.body.get("expires_in", 3600))
        expires_at = (now + timedelta(seconds=max(60, expires_in))).isoformat()
        tokens = GmailOAuthTokens(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type=str(res.body.get("token_type") or "Bearer"),
            granted_scope=granted_scope,
            expires_at_utc=expires_at,
        )
        log_diagnostic(
            logger,
            logging.INFO,
            "security_audit",
            fields={"outcome": "ok"},
        )
        return self._repo.save_connected_tokens(
            account_id=account_id,
            tokens=tokens,
            account_hint=verified_email,
            account_email=verified_email,
            last_history_id=history_id,
            actor_role=actor_role,
            source_ip=source_ip,
        )

    def ensure_valid_access_token(
        self,
        *,
        account_id: str,
        force_refresh: bool = False,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> str:
        conn_status, tokens = self._repo.get_oauth_tokens(account_id)
        if conn_status == "REVOKED":
            raise GmailAuthError(
                "Gmail authorization was revoked. Reconnect in Settings to resume.",
                error_code="GMAIL_TOKEN_REVOKED",
            )
        if tokens is None or conn_status == "DISCONNECTED":
            raise GmailAuthError(
                "Gmail is not connected for this parent account.",
                error_code="GMAIL_NOT_CONNECTED",
            )

        now = datetime.now(tz=UTC)
        if not force_refresh and not _is_token_expired(tokens.expires_at_utc, now_utc=now):
            return tokens.access_token

        if not tokens.refresh_token:
            self._repo.mark_status_without_tokens(
                account_id=account_id,
                new_status="TOKEN_EXPIRED",
                error_code="GMAIL_REFRESH_TOKEN_MISSING",
                wipe_tokens=True,
                audit_action="GMAIL_TOKEN_EXPIRED",
                actor_role=actor_role,
                source_ip=source_ip,
            )
            raise GmailAuthError(
                "Gmail access token expired and no refresh token is available.",
                error_code="GMAIL_TOKEN_EXPIRED",
            )

        if not self._settings.oauth_configured or not self._settings.client_id:
            raise GmailOAuthNotConfiguredError()

        form_data: dict[str, str] = {
            "client_id": self._settings.client_id.strip(),
            "refresh_token": tokens.refresh_token,
            "grant_type": "refresh_token",
        }
        if self._settings.client_secret is not None:
            secret_val = self._settings.client_secret.get_secret_value().strip()
            if secret_val:
                form_data["client_secret"] = secret_val

        self._assert_egress(GOOGLE_TOKEN_ENDPOINT, purpose="gmail_oauth_refresh")
        res = self._transport.post_form(
            GOOGLE_TOKEN_ENDPOINT,
            data=form_data,
            timeout_sec=self._settings.request_timeout_sec,
        )
        if res.status_code != 200 or not res.body.get("access_token"):
            err_name = str(res.body.get("error") or "")
            revoked = (
                err_name in {"invalid_grant", "unauthorized_client"}
                or res.status_code in {400, 401}
            )
            self._repo.mark_status_without_tokens(
                account_id=account_id,
                new_status="REVOKED" if revoked else "TOKEN_EXPIRED",
                error_code="GMAIL_TOKEN_REVOKED" if revoked else "GMAIL_REFRESH_FAILED",
                wipe_tokens=revoked,
                audit_action="GMAIL_TOKEN_REVOKED" if revoked else "GMAIL_REFRESH_FAILED",
                actor_role=actor_role,
                source_ip=source_ip,
            )
            raise GmailAuthError(
                "Gmail authorization revoked or expired; please reconnect.",
                error_code="GMAIL_TOKEN_REVOKED" if revoked else "GMAIL_REFRESH_FAILED",
            )

        granted_scope = _validate_granted_scopes(
            str(res.body.get("scope") or tokens.granted_scope)
        )
        expires_in = int(res.body.get("expires_in", 3600))
        refreshed = GmailOAuthTokens(
            access_token=str(res.body["access_token"]),
            refresh_token=str(res.body.get("refresh_token") or tokens.refresh_token),
            token_type=str(res.body.get("token_type") or tokens.token_type),
            granted_scope=granted_scope,
            expires_at_utc=(now + timedelta(seconds=max(60, expires_in))).isoformat(),
        )
        self._repo.save_connected_tokens(
            account_id=account_id,
            tokens=refreshed,
            account_email=self._settings.dedicated_account_email,
            actor_role=actor_role,
            source_ip=source_ip,
            audit_action="GMAIL_TOKEN_REFRESHED",
        )
        return refreshed.access_token

    def disconnect(
        self,
        *,
        account_id: str,
        delete_local_data: bool = True,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> tuple[GmailConnectionView, int]:
        _, tokens = self._repo.get_oauth_tokens(account_id)
        if tokens is not None:
            revoke_token = tokens.refresh_token or tokens.access_token
            if revoke_token:
                # Best-effort upstream revoke; local wipe and purge always fail-closed.
                with suppress(GmailAuthError):
                    self._transport.post_form(
                        GOOGLE_REVOKE_ENDPOINT,
                        data={"token": revoke_token},
                        timeout_sec=min(5.0, self._settings.request_timeout_sec),
                    )
        return self._repo.disconnect_and_purge(
            account_id=account_id,
            delete_local_data=delete_local_data,
            actor_role=actor_role,
            source_ip=source_ip,
        )


def _decode_b64url(raw: str) -> str:
    padded = raw + "=" * (-len(raw) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")
    except Exception:
        return ""


def _extract_body_from_payload(payload: dict[str, Any] | None) -> str:
    if not isinstance(payload, dict):
        return ""
    mime_type = str(payload.get("mimeType") or "").lower()
    body = payload.get("body")
    if isinstance(body, dict) and isinstance(body.get("data"), str) and mime_type in (
        "text/plain",
        "",
    ):
        decoded = _decode_b64url(body["data"])
        if decoded.strip():
            return decoded

    parts = payload.get("parts")
    html_fallback = ""
    if isinstance(parts, list):
        for part in parts:
            if not isinstance(part, dict):
                continue
            p_mime = str(part.get("mimeType") or "").lower()
            if p_mime == "text/plain":
                text = _extract_body_from_payload(part)
                if text.strip():
                    return text
            elif p_mime == "text/html" and not html_fallback:
                p_body = part.get("body")
                if isinstance(p_body, dict) and isinstance(p_body.get("data"), str):
                    html_fallback = _decode_b64url(p_body["data"])
            elif p_mime.startswith("multipart/"):
                nested = _extract_body_from_payload(part)
                if nested.strip():
                    return nested

    if html_fallback:
        return html_fallback
    if isinstance(body, dict) and isinstance(body.get("data"), str):
        return _decode_b64url(body["data"])
    return ""


def _extract_header_map(raw_msg: dict[str, Any]) -> dict[str, str]:
    payload = raw_msg.get("payload") if isinstance(raw_msg.get("payload"), dict) else {}
    headers_list = payload.get("headers") if isinstance(payload, dict) else []
    header_map: dict[str, str] = {}
    if isinstance(headers_list, list):
        for item in headers_list:
            if isinstance(item, dict) and "name" in item and "value" in item:
                header_map[str(item["name"]).lower()] = str(item["value"]).strip()
    return header_map


def _parse_rfc_address(raw_header: str) -> str:
    """Extract only the canonical RFC email address (never trust display names)."""
    _, addr = email.utils.parseaddr(raw_header)
    return addr.strip().lower()


def _parse_received_timestamp(date_header: str | None, internal_ms: Any) -> tuple[str | None, bool]:
    if date_header:
        with suppress(TypeError, ValueError):
            parsed = email.utils.parsedate_to_datetime(date_header)
            if parsed is not None:
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=UTC)
                return parsed.astimezone(UTC).isoformat(), True
    if isinstance(internal_ms, str | int) and str(internal_ms).isdigit():
        return datetime.fromtimestamp(int(internal_ms) / 1000.0, tz=UTC).isoformat(), True
    return None, False


def _classify_urgency(subject: str) -> Literal["LOW", "NORMAL", "HIGH", "CRITICAL"]:
    lower = subject.lower()
    if any(tok in lower for tok in _URGENT_KEYWORDS):
        return "CRITICAL"
    if any(tok in lower for tok in _HIGH_KEYWORDS):
        return "HIGH"
    return "NORMAL"


def _parse_gmail_message_payload(
    raw_msg: dict[str, Any],
    *,
    include_body: bool = False,
) -> EmailMessageInput:
    header_map = _extract_header_map(raw_msg)
    received_iso, _ = _parse_received_timestamp(
        header_map.get("date"),
        raw_msg.get("internalDate"),
    )
    body_text = ""
    if include_body:
        payload = raw_msg.get("payload") if isinstance(raw_msg.get("payload"), dict) else {}
        body_text = _extract_body_from_payload(payload)
        if not body_text and isinstance(raw_msg.get("snippet"), str):
            body_text = str(raw_msg["snippet"])

    return EmailMessageInput(
        message_id=str(raw_msg.get("id") or ""),
        thread_id=str(raw_msg["threadId"]) if raw_msg.get("threadId") else None,
        subject=header_map.get("subject", "(no subject)"),
        sender=header_map.get("from", "unknown"),
        received_at_utc=received_iso,
        body_text=body_text,
    )


class GmailSyncService:
    """Fetches Gmail metadata via incremental historyId sync, validates senders, & emits events."""

    def __init__(
        self,
        *,
        settings: GmailSettings,
        oauth_client: GmailOAuthClient,
        repository: GmailRepository,
        transport: HttpTransport | None = None,
        gateway: IntegrationGateway | None = None,
        event_bus: EventBus | None = None,
        intelligence_hub: UnifiedIntelligenceHubService | None = None,
        household_timezone_provider: Callable[[], str] | None = None,
    ) -> None:
        self._settings = settings
        self._oauth = oauth_client
        self._repo = repository
        self._transport: HttpTransport = transport or HttpxTransport()
        self._gateway = gateway or IntegrationGateway(IntegrationGatewaySettings())
        self._event_bus = event_bus
        self._intelligence_hub = intelligence_hub
        self._household_timezone_provider = household_timezone_provider

    def attach_intelligence_hub(
        self,
        hub: UnifiedIntelligenceHubService,
        *,
        timezone_provider: Callable[[], str] | None = None,
    ) -> None:
        """Attach UnifiedIntelligenceHubService for verified in-memory email extraction."""
        self._intelligence_hub = hub
        if timezone_provider is not None:
            self._household_timezone_provider = timezone_provider

    def _authorized_get(
        self,
        *,
        account_id: str,
        url: str,
        params: QueryParams,
        actor_role: Role,
        source_ip: str,
        allow_not_found: bool = False,
    ) -> HttpResponseData:
        try:
            self._gateway.assert_external_allowed(url, purpose="gmail_sync")
        except EgressBlockedError as exc:
            raise GmailAuthError(str(exc), error_code=exc.error_code) from exc
        token = self._oauth.ensure_valid_access_token(
            account_id=account_id,
            actor_role=actor_role,
            source_ip=source_ip,
        )
        res = self._transport.get_json(
            url,
            params=params,
            headers={"Authorization": f"Bearer {token}"},
            timeout_sec=self._settings.request_timeout_sec,
        )
        if res.status_code == 401:
            token = self._oauth.ensure_valid_access_token(
                account_id=account_id,
                force_refresh=True,
                actor_role=actor_role,
                source_ip=source_ip,
            )
            res = self._transport.get_json(
                url,
                params=params,
                headers={"Authorization": f"Bearer {token}"},
                timeout_sec=self._settings.request_timeout_sec,
            )
            if res.status_code in {401, 403}:
                self._repo.mark_status_without_tokens(
                    account_id=account_id,
                    new_status="REVOKED",
                    error_code="GMAIL_TOKEN_REVOKED",
                    wipe_tokens=True,
                    audit_action="GMAIL_TOKEN_REVOKED",
                    actor_role=actor_role,
                    source_ip=source_ip,
                )
                raise GmailAuthError(
                    "Gmail access was revoked; stored credentials cleared.",
                    error_code="GMAIL_TOKEN_REVOKED",
                )
        if res.status_code == 404 and allow_not_found:
            return res
        if res.status_code != 200:
            raise GmailAuthError(
                f"Gmail API read request failed with status {res.status_code}.",
                error_code="GMAIL_API_READ_FAILED",
            )
        return res

    def _list_unread_message_ids(
        self,
        *,
        account_id: str,
        actor_role: Role,
        source_ip: str,
    ) -> list[str]:
        """Run paginated users.messages.list (userId=me, q=is:unread, maxResults=20)."""
        page_size = min(20, self._settings.max_messages_per_sync)
        max_total = self._settings.max_messages_per_sync
        collected: list[str] = []
        page_token: str | None = None
        seen_tokens: set[str] = set()

        while len(collected) < max_total:
            params: list[tuple[str, str]] = [
                ("q", "is:unread"),
                ("maxResults", str(page_size)),
            ]
            if page_token:
                params.append(("pageToken", page_token))
            res = self._authorized_get(
                account_id=account_id,
                url=GMAIL_MESSAGES_ENDPOINT,
                params=params,
                actor_role=actor_role,
                source_ip=source_ip,
            )
            raw_refs = res.body.get("messages")
            if isinstance(raw_refs, list):
                for entry in raw_refs:
                    if isinstance(entry, dict) and entry.get("id"):
                        mid = str(entry["id"])
                        if mid not in collected:
                            collected.append(mid)
                            if len(collected) >= max_total:
                                break
            next_tok = res.body.get("nextPageToken")
            if not next_tok or str(next_tok) in seen_tokens:
                break
            seen_tokens.add(str(next_tok))
            page_token = str(next_tok)
        return collected

    def _list_history_changes(
        self,
        *,
        account_id: str,
        start_history_id: str,
        actor_role: Role,
        source_ip: str,
    ) -> tuple[list[str], list[str], str | None, bool]:
        """Run paginated history.list; returns (added, deleted, history_id, expired_404)."""
        added_ids: list[str] = []
        deleted_ids: list[str] = []
        latest_history_id: str | None = None
        page_token: str | None = None
        seen_tokens: set[str] = set()

        while True:
            params: list[tuple[str, str]] = [("startHistoryId", start_history_id)]
            if page_token:
                params.append(("pageToken", page_token))
            res = self._authorized_get(
                account_id=account_id,
                url=GMAIL_HISTORY_ENDPOINT,
                params=params,
                actor_role=actor_role,
                source_ip=source_ip,
                allow_not_found=True,
            )
            if res.status_code == 404:
                return [], [], None, True

            if res.body.get("historyId"):
                latest_history_id = str(res.body["historyId"]).strip()

            history_items = res.body.get("history")
            if isinstance(history_items, list):
                for h_entry in history_items:
                    if not isinstance(h_entry, dict):
                        continue
                    for added in h_entry.get("messagesAdded") or []:
                        if isinstance(added, dict) and isinstance(added.get("message"), dict):
                            mid = added["message"].get("id")
                            if mid and str(mid) not in added_ids:
                                added_ids.append(str(mid))
                    for deleted in h_entry.get("messagesDeleted") or []:
                        if isinstance(deleted, dict) and isinstance(deleted.get("message"), dict):
                            mid = deleted["message"].get("id")
                            if mid and str(mid) not in deleted_ids:
                                deleted_ids.append(str(mid))

            next_tok = res.body.get("nextPageToken")
            if not next_tok or str(next_tok) in seen_tokens:
                break
            seen_tokens.add(str(next_tok))
            page_token = str(next_tok)

        return added_ids, deleted_ids, latest_history_id, False

    def sync_recent_messages(
        self,
        *,
        account_id: str,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
        now_utc: datetime | None = None,
        force_full_list: bool = False,
        retrieve_trusted_content: bool | None = None,
    ) -> dict[str, Any]:
        """Execute incremental history sync (with HTTP 404 fallback) and metadata validation."""
        # 1. Confirm current profile email & mailbox historyId
        prof_res = self._authorized_get(
            account_id=account_id,
            url=GMAIL_PROFILE_ENDPOINT,
            params=None,
            actor_role=actor_role,
            source_ip=source_ip,
        )
        verified_email = str(prof_res.body.get("emailAddress") or "").strip().lower()
        expected_email = self._settings.dedicated_account_email.strip().lower()
        if verified_email and verified_email != expected_email:
            raise GmailAuthError(
                f"Connected Gmail mismatch: expected {expected_email}, found {verified_email}.",
                error_code="GMAIL_ACCOUNT_MISMATCH",
            )
        profile_history_id = (
            str(prof_res.body["historyId"]).strip() if prof_res.body.get("historyId") else None
        )

        # 2. Incremental history.list if last_history_id is present; else controlled messages.list
        conn_view = self._repo.get_connection_view(account_id)
        last_history_id = conn_view.last_history_id
        deleted_ids: list[str] = []
        sync_mode = "MESSAGES_LIST_INITIAL"
        new_history_id = profile_history_id

        if last_history_id and not force_full_list:
            added_ids, deleted_ids, hist_id, expired_404 = self._list_history_changes(
                account_id=account_id,
                start_history_id=last_history_id,
                actor_role=actor_role,
                source_ip=source_ip,
            )
            if expired_404:
                sync_mode = "HISTORY_404_RESYNC"
                message_ids = self._list_unread_message_ids(
                    account_id=account_id,
                    actor_role=actor_role,
                    source_ip=source_ip,
                )
            else:
                sync_mode = "HISTORY_INCREMENTAL"
                message_ids = added_ids[: self._settings.max_messages_per_sync]
                if hist_id:
                    new_history_id = hist_id
        else:
            message_ids = self._list_unread_message_ids(
                account_id=account_id,
                actor_role=actor_role,
                source_ip=source_ip,
            )

        # 3. Fetch metadata headers ONLY (From, To, Subject, Date, Message-ID) & validate senders
        incoming_events: list[dict[str, Any]] = []
        analyses = []
        hub_drafts: list[ExtractedCandidateDraft] = []
        trusted_count = 0
        untrusted_count = 0
        duplicate_msgs = 0
        allow_trusted_body = (
            bool(retrieve_trusted_content)
            if retrieve_trusted_content is not None
            else bool(self._settings.authorize_trusted_content_retrieval)
        )
        household_tz = (
            self._household_timezone_provider()
            if self._household_timezone_provider is not None
            else "UTC"
        )

        metadata_params: list[tuple[str, str]] = [("format", "metadata")]
        for hdr in _METADATA_HEADERS:
            metadata_params.append(("metadataHeaders", hdr))

        for msg_id in message_ids:
            if self._repo.is_message_processed(account_id, msg_id):
                duplicate_msgs += 1
                continue

            detail_res = self._authorized_get(
                account_id=account_id,
                url=f"{GMAIL_MESSAGES_ENDPOINT}/{msg_id}",
                params=metadata_params,
                actor_role=actor_role,
                source_ip=source_ip,
            )
            header_map = _extract_header_map(detail_res.body)
            sender_email = _parse_rfc_address(header_map.get("from", ""))
            recipient_email = _parse_rfc_address(header_map.get("to", "")) or expected_email
            raw_subj = header_map.get("subject") or "(no subject)"
            subject = raw_subj.replace("\r", " ").replace("\n", " ")[:240]
            rfc_msg_id = header_map.get("message-id")
            received_iso, valid_ts = _parse_received_timestamp(
                header_map.get("date"),
                detail_res.body.get("internalDate"),
            )

            valid_sender_fmt = bool(_EMAIL_ADDRESS_RE.match(sender_email))
            sender_verified = valid_sender_fmt and self._repo.is_sender_trusted(
                account_id,
                sender_email,
                config_trusted_senders=self._settings.trusted_senders,
            )

            if not valid_sender_fmt or not valid_ts:
                processing_status = "INVALID_METADATA"
                sender_verified = False
                untrusted_count += 1
            elif not sender_verified:
                processing_status = "IGNORED_UNTRUSTED_SENDER"
                untrusted_count += 1
            else:
                processing_status = "ACCEPTED"
                trusted_count += 1

            urgency_level = _classify_urgency(subject) if sender_verified else "LOW"
            event_payload = {
                "event_id": f"gmail-evt-{uuid4().hex[:12]}",
                "event_type": "GMAIL_INCOMING_EMAIL",
                "source": "gmail",
                "message_id": msg_id,
                "rfc_message_id": rfc_msg_id,
                "sender": sender_email or "invalid-sender",
                "recipient": recipient_email,
                "subject": subject,
                "received_at": received_iso or datetime.now(tz=UTC).isoformat(),
                "sender_verified": sender_verified,
                "processing_status": processing_status,
                "urgency_level": urgency_level,
            }
            incoming_events.append(event_payload)

            if sender_verified:
                # Strictly process trusted sender bodies in memory ONLY when explicitly authorized;
                # untrusted messages never trigger body retrieval and raw body is never stored.
                body_text_ephemeral = ""
                if allow_trusted_body:
                    full_res = self._authorized_get(
                        account_id=account_id,
                        url=f"{GMAIL_MESSAGES_ENDPOINT}/{msg_id}",
                        params=[("format", "full")],
                        actor_role=actor_role,
                        source_ip=source_ip,
                    )
                    full_parsed = _parse_gmail_message_payload(full_res.body, include_body=True)
                    body_text_ephemeral = full_parsed.body_text

                parsed_meta = _parse_gmail_message_payload(detail_res.body, include_body=False)
                analyses.append(analyze_email_message(parsed_meta, now_utc=now_utc))
                draft = extract_intelligence_from_email(
                    gmail_message_id=msg_id,
                    rfc_message_id=rfc_msg_id,
                    sender=sender_email,
                    sender_verified=True,
                    subject=subject,
                    body_text=body_text_ephemeral,
                    received_at_utc=received_iso,
                    timezone_name=household_tz,
                    now_utc=now_utc,
                )
                body_text_ephemeral = ""
                if draft is not None:
                    hub_drafts.append(draft)

        persisted_events = self._repo.record_processed_email_events(
            account_id=account_id,
            events=incoming_events,
            new_history_id=new_history_id,
            sync_status=f"{sync_mode.lower()}_{len(incoming_events)}_processed",
            actor_role=actor_role,
            source_ip=source_ip,
        )
        task_summary = self._repo.record_sync_results(
            account_id=account_id,
            analyses=analyses,
            actor_role=actor_role,
            source_ip=source_ip,
        )
        hub_inserted_count = 0
        hub_skipped_count = 0
        if self._intelligence_hub is not None and hub_drafts:
            inserted_recs, hub_skipped_count = self._intelligence_hub.ingest_email_drafts(
                hub_drafts
            )
            hub_inserted_count = len(inserted_recs)

        # Publish approved GMAIL_INCOMING_EMAIL events onto HOMEGUARD's EventBus.
        if self._event_bus is not None:
            for rec in persisted_events:
                if rec.sender_verified and rec.processing_status == "ACCEPTED":
                    self._event_bus.publish(
                        "GmailIncomingEmail",
                        {
                            "event_id": rec.event_id,
                            "event_type": "GMAIL_INCOMING_EMAIL",
                            "source": "gmail",
                            "message_id": rec.gmail_message_id,
                            "sender": rec.sender,
                            "recipient": rec.recipient,
                            "subject": rec.subject,
                            "received_at": rec.received_at,
                            "sender_verified": True,
                            "processing_status": rec.processing_status,
                            "urgency_level": rec.urgency_level,
                        },
                    )

        log_diagnostic(
            logger,
            logging.INFO,
            "security_audit",
            fields={"outcome": "ok"},
        )
        return {
            **task_summary,
            "sync_mode": sync_mode,
            "history_id": new_history_id,
            "deleted_message_ids": deleted_ids,
            "incoming_events_recorded": len(persisted_events),
            "trusted_events": trusted_count,
            "untrusted_ignored": untrusted_count,
            "duplicate_messages_skipped": duplicate_msgs,
            "hub_extractions_inserted": hub_inserted_count,
            "hub_extractions_duplicates_skipped": hub_skipped_count,
            "content_retrieval_mode": "TRUSTED_FULL_IN_MEMORY"
            if allow_trusted_body
            else "METADATA_ONLY",
        }
