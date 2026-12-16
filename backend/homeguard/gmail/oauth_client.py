"""Google OAuth 2.0 PKCE & read-only Gmail API sync service."""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import threading
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import urlencode

import httpx

from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import GmailSettings, IntegrationGatewaySettings
from homeguard.domain.enums import Role
from homeguard.gateway.policy import EgressBlockedError, IntegrationGateway
from homeguard.gmail.intelligence import EmailMessageInput, analyze_email_message
from homeguard.gmail.repository import GmailConnectionView, GmailOAuthTokens, GmailRepository

GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"
GMAIL_MESSAGES_ENDPOINT = "https://gmail.googleapis.com/gmail/v1/users/me/messages"

_FORBIDDEN_GMAIL_SCOPES: frozenset[str] = frozenset(
    {
        "https://www.googleapis.com/auth/gmail.send",
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/gmail.compose",
        "https://www.googleapis.com/auth/gmail.insert",
        "https://mail.google.com/",
    }
)

logger = logging.getLogger("homeguard.gmail")


class GmailAuthError(RuntimeError):
    """Raised when Google OAuth configuration, token validation, or revocation fails."""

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


class HttpTransport(Protocol):
    """Protocol for bounded HTTPS requests (injectable in offline tests)."""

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
        params: dict[str, str] | None = None,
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
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        timeout_sec: float = 10.0,
    ) -> HttpResponseData:
        try:
            with httpx.Client(timeout=timeout_sec, follow_redirects=False) as client:
                res = client.get(url, params=params, headers=headers)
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
            "OAuth token includes disallowed Gmail write/send scope; refusing connection.",
            error_code="GMAIL_SCOPE_FORBIDDEN",
        )
    if scopes and GMAIL_READONLY_SCOPE not in scopes:
        raise GmailAuthError(
            "OAuth token is missing required gmail.readonly scope.",
            error_code="GMAIL_SCOPE_MISSING",
        )
    return " ".join(scopes) if scopes else GMAIL_READONLY_SCOPE


def _is_token_expired(expires_at_utc: str | None, *, now_utc: datetime) -> bool:
    if not expires_at_utc:
        return False
    try:
        exp = datetime.fromisoformat(expires_at_utc.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return True
    return now_utc >= exp - timedelta(seconds=60)


class GmailOAuthClient:
    """Manages PKCE authorization URLs, token exchange, refresh, and revocation."""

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
            stale_keys = [
                k for k, v in self._pending_states.items() if v.expires_at_utc <= now
            ]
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
                "scope": GMAIL_READONLY_SCOPE,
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
            "scope": GMAIL_READONLY_SCOPE,
            "expires_in_seconds": 600,
        }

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

        granted_scope = _validate_granted_scopes(
            str(res.body.get("scope") or GMAIL_READONLY_SCOPE)
        )
        expires_in = int(res.body.get("expires_in", 3600))
        expires_at = (now + timedelta(seconds=max(60, expires_in))).isoformat()
        tokens = GmailOAuthTokens(
            access_token=str(res.body["access_token"]),
            refresh_token=(
                str(res.body["refresh_token"]) if res.body.get("refresh_token") else None
            ),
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


def _parse_gmail_message_payload(raw_msg: dict[str, Any]) -> EmailMessageInput:
    payload = raw_msg.get("payload") if isinstance(raw_msg.get("payload"), dict) else {}
    headers_list = payload.get("headers") if isinstance(payload, dict) else []
    header_map: dict[str, str] = {}
    if isinstance(headers_list, list):
        for item in headers_list:
            if isinstance(item, dict) and "name" in item and "value" in item:
                header_map[str(item["name"]).lower()] = str(item["value"])

    internal_ms = raw_msg.get("internalDate")
    received_iso: str | None = None
    if isinstance(internal_ms, str | int) and str(internal_ms).isdigit():
        received_iso = datetime.fromtimestamp(int(internal_ms) / 1000.0, tz=UTC).isoformat()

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
    """Fetches read-only Gmail messages, runs local extractor in RAM, & discards bodies."""

    def __init__(
        self,
        *,
        settings: GmailSettings,
        oauth_client: GmailOAuthClient,
        repository: GmailRepository,
        transport: HttpTransport | None = None,
        gateway: IntegrationGateway | None = None,
    ) -> None:
        self._settings = settings
        self._oauth = oauth_client
        self._repo = repository
        self._transport: HttpTransport = transport or HttpxTransport()
        self._gateway = gateway or IntegrationGateway(IntegrationGatewaySettings())

    def _authorized_get(
        self,
        *,
        account_id: str,
        url: str,
        params: dict[str, str] | None,
        actor_role: Role,
        source_ip: str,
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
        if res.status_code != 200:
            raise GmailAuthError(
                f"Gmail API read request failed with status {res.status_code}.",
                error_code="GMAIL_API_READ_FAILED",
            )
        return res

    def sync_recent_messages(
        self,
        *,
        account_id: str,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
        now_utc: datetime | None = None,
    ) -> dict[str, int]:
        list_res = self._authorized_get(
            account_id=account_id,
            url=GMAIL_MESSAGES_ENDPOINT,
            params={
                "q": f"newer_than:{self._settings.sync_lookback_days}d",
                "maxResults": str(self._settings.max_messages_per_sync),
            },
            actor_role=actor_role,
            source_ip=source_ip,
        )
        raw_refs = list_res.body.get("messages")
        message_ids: list[str] = []
        if isinstance(raw_refs, list):
            for entry in raw_refs:
                if isinstance(entry, dict) and entry.get("id"):
                    message_ids.append(str(entry["id"]))

        analyses = []
        for msg_id in message_ids[: self._settings.max_messages_per_sync]:
            detail_res = self._authorized_get(
                account_id=account_id,
                url=f"{GMAIL_MESSAGES_ENDPOINT}/{msg_id}",
                params={"format": "full"},
                actor_role=actor_role,
                source_ip=source_ip,
            )
            parsed_msg = _parse_gmail_message_payload(detail_res.body)
            analysis = analyze_email_message(parsed_msg, now_utc=now_utc)
            analyses.append(analysis)
            # Clear temporary body reference immediately after local extraction.
            del parsed_msg

        summary = self._repo.record_sync_results(
            account_id=account_id,
            analyses=analyses,
            actor_role=actor_role,
            source_ip=source_ip,
        )
        log_diagnostic(
            logger,
            logging.INFO,
            "security_audit",
            fields={"outcome": "ok"},
        )
        return summary
