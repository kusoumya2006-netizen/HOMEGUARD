"""RFC 2822 parent notification sending flow via Gmail API users.messages.send."""

from __future__ import annotations

import base64
import email.utils
import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime
from email.message import EmailMessage
from uuid import uuid4

from homeguard.api.events import EventBus
from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import GmailSettings, IntegrationGatewaySettings
from homeguard.domain.enums import Role
from homeguard.gateway.policy import EgressBlockedError, IntegrationGateway
from homeguard.gmail.oauth_client import (
    GMAIL_SEND_ENDPOINT,
    GmailAuthError,
    GmailOAuthClient,
    HttpTransport,
    HttpxTransport,
)
from homeguard.gmail.repository import GmailNotificationLogRecord, GmailRepository

logger = logging.getLogger("homeguard.gmail.notifier")

_SENSITIVE_BODY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(password|passwd|totp_secret|secret_key|argon2|refresh_token|access_token)\s*[:=]\s*\S+"),
    re.compile(r"\$argon2id\$[^\s]+"),
    re.compile(r"(?i)otpauth://[^\s]+"),
    re.compile(r"(?i)(child_transcript|raw_audio|speech_audio)\s*[:=]\s*.+"),
)


def _sanitize_header_text(value: str, *, max_len: int = 180) -> str:
    return value.replace("\r", " ").replace("\n", " ").strip()[:max_len]


def _redact_sensitive_content(body: str) -> str:
    sanitized = body
    for pat in _SENSITIVE_BODY_PATTERNS:
        sanitized = pat.sub("[REDACTED_FOR_PRIVACY]", sanitized)
    return sanitized


def build_rfc2822_email_raw(
    *,
    sender_email: str,
    recipient_email: str,
    subject: str,
    body_text: str,
    now_utc: datetime | None = None,
) -> tuple[str, str]:
    """Construct an RFC 2822 plain-text email and return (base64url_raw, rfc_message_id)."""
    resolved_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    safe_subject = _sanitize_header_text(subject) or "HOMEGUARD Household Alert"
    safe_body = _redact_sensitive_content(body_text).strip()
    rfc_message_id = email.utils.make_msgid(domain="homeguard.local")

    msg = EmailMessage()
    msg["From"] = _sanitize_header_text(sender_email, max_len=120)
    msg["To"] = _sanitize_header_text(recipient_email, max_len=120)
    msg["Subject"] = safe_subject
    msg["Date"] = email.utils.format_datetime(resolved_now)
    msg["Message-ID"] = rfc_message_id
    msg.set_content(safe_body, subtype="plain", charset="utf-8")

    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    return raw_b64, rfc_message_id


class GmailNotificationService:
    """Sends parent-approved, deduplicated, rate-limited alert emails from guardhome76@gmail.com."""

    def __init__(
        self,
        *,
        settings: GmailSettings,
        oauth_client: GmailOAuthClient,
        repository: GmailRepository,
        transport: HttpTransport | None = None,
        gateway: IntegrationGateway | None = None,
        event_bus: EventBus | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        max_retries: int = 2,
    ) -> None:
        self._settings = settings
        self._oauth = oauth_client
        self._repo = repository
        self._transport: HttpTransport = transport or HttpxTransport()
        self._gateway = gateway or IntegrationGateway(IntegrationGatewaySettings())
        self._event_bus = event_bus
        self._sleep_fn = sleep_fn
        self._max_retries = max(0, max_retries)

    def send_parent_notification(
        self,
        *,
        account_id: str,
        recipient_email: str,
        notification_type: str,
        subject: str,
        body_text: str,
        dedup_key: str | None = None,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
        now_utc: datetime | None = None,
    ) -> GmailNotificationLogRecord:
        normalized_recipient = recipient_email.strip().lower()
        authorized = self._repo.get_authorized_recipients(
            account_id,
            config_recipients=self._settings.authorized_recipients,
        )
        if not normalized_recipient or normalized_recipient not in authorized:
            raise GmailAuthError(
                f"Recipient '{recipient_email}' is not an authorized parent notification address.",
                error_code="GMAIL_RECIPIENT_UNAUTHORIZED",
            )

        sender_email = self._settings.dedicated_account_email.strip().lower()
        resolved_dedup = (
            dedup_key or f"{notification_type}:{normalized_recipient}:{subject}"
        ).strip()
        raw_b64, rfc_msg_id = build_rfc2822_email_raw(
            sender_email=sender_email,
            recipient_email=normalized_recipient,
            subject=subject,
            body_text=body_text,
            now_utc=now_utc,
        )

        # Deduplication & rate-limiting check
        skip_reason = self._repo.check_notification_policy(
            account_id=account_id,
            dedup_key=resolved_dedup,
            dedup_window_sec=self._settings.notification_dedup_window_sec,
            rate_limit_per_hour=self._settings.notification_rate_limit_per_hour,
            now_utc=now_utc,
        )
        if skip_reason is not None:
            rec = self._repo.record_notification_log(
                account_id=account_id,
                notification_type=notification_type,
                dedup_key=resolved_dedup,
                recipient=normalized_recipient,
                sender_email=sender_email,
                subject=_sanitize_header_text(subject),
                rfc_message_id=rfc_msg_id,
                gmail_message_id=None,
                delivery_status=(
                    "SKIPPED_DUPLICATE"
                    if skip_reason == "SKIPPED_DUPLICATE"
                    else "RATE_LIMITED"
                ),
                attempt_count=0,
                error_code=skip_reason,
                error_detail=f"Notification suppressed by {skip_reason.lower()} policy.",
                actor_role=actor_role,
                source_ip=source_ip,
            )
            return rec

        try:
            self._gateway.assert_external_allowed(GMAIL_SEND_ENDPOINT, purpose="gmail_send")
        except EgressBlockedError as exc:
            rec = self._repo.record_notification_log(
                account_id=account_id,
                notification_type=notification_type,
                dedup_key=resolved_dedup,
                recipient=normalized_recipient,
                sender_email=sender_email,
                subject=_sanitize_header_text(subject),
                rfc_message_id=rfc_msg_id,
                gmail_message_id=None,
                delivery_status="FAILED",
                attempt_count=1,
                error_code=exc.error_code,
                error_detail=str(exc),
                actor_role=actor_role,
                source_ip=source_ip,
            )
            raise GmailAuthError(str(exc), error_code=exc.error_code) from exc

        token = self._oauth.ensure_valid_access_token(
            account_id=account_id,
            actor_role=actor_role,
            source_ip=source_ip,
        )

        last_code = "GMAIL_SEND_FAILED"
        last_detail = "Unknown Gmail send error"
        attempts = 0
        for attempt in range(self._max_retries + 1):
            attempts = attempt + 1
            try:
                res = self._transport.post_json(
                    GMAIL_SEND_ENDPOINT,
                    json_body={"raw": raw_b64},
                    headers={"Authorization": f"Bearer {token}"},
                    timeout_sec=self._settings.request_timeout_sec,
                )
            except GmailAuthError as exc:
                last_code = exc.error_code
                last_detail = str(exc)
                if attempt < self._max_retries:
                    self._sleep_fn(0.5 * (2**attempt))
                    continue
                break

            if res.status_code == 401 and attempt < self._max_retries:
                token = self._oauth.ensure_valid_access_token(
                    account_id=account_id,
                    force_refresh=True,
                    actor_role=actor_role,
                    source_ip=source_ip,
                )
                continue

            if res.status_code in {200, 201}:
                gmail_msg_id = str(res.body.get("id") or f"sent-{uuid4().hex[:10]}")
                rec = self._repo.record_notification_log(
                    account_id=account_id,
                    notification_type=notification_type,
                    dedup_key=resolved_dedup,
                    recipient=normalized_recipient,
                    sender_email=sender_email,
                    subject=_sanitize_header_text(subject),
                    rfc_message_id=rfc_msg_id,
                    gmail_message_id=gmail_msg_id,
                    delivery_status="SENT",
                    attempt_count=attempts,
                    actor_role=actor_role,
                    source_ip=source_ip,
                )
                if self._event_bus is not None:
                    self._event_bus.publish(
                        "GmailNotificationUpdated",
                        {
                            "notification_type": notification_type,
                            "delivery_status": "SENT",
                            "recipient": normalized_recipient,
                            "gmail_message_id": gmail_msg_id,
                        },
                    )
                log_diagnostic(
                    logger,
                    logging.INFO,
                    "security_audit",
                    fields={"outcome": "ok"},
                )
                return rec

            last_code = f"GMAIL_HTTP_{res.status_code}"
            last_detail = f"Gmail send returned HTTP {res.status_code}."
            if res.status_code in {429, 500, 502, 503, 504} and attempt < self._max_retries:
                self._sleep_fn(0.5 * (2**attempt))
                continue
            break

        failed_rec = self._repo.record_notification_log(
            account_id=account_id,
            notification_type=notification_type,
            dedup_key=resolved_dedup,
            recipient=normalized_recipient,
            sender_email=sender_email,
            subject=_sanitize_header_text(subject),
            rfc_message_id=rfc_msg_id,
            gmail_message_id=None,
            delivery_status="FAILED",
            attempt_count=attempts,
            error_code=last_code,
            error_detail=last_detail,
            actor_role=actor_role,
            source_ip=source_ip,
        )
        if self._event_bus is not None:
            self._event_bus.publish(
                "GmailNotificationUpdated",
                {
                    "notification_type": notification_type,
                    "delivery_status": "FAILED",
                    "recipient": normalized_recipient,
                    "error_code": last_code,
                },
            )
        return failed_rec
