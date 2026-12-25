"""Integration tests for exact Gmail API OAuth, metadata sync, historyId & notification flows."""

from __future__ import annotations

import base64
from email import message_from_bytes
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from homeguard.app import create_app
from homeguard.config.settings import (
    AdaptersSettings,
    AppSettings,
    CaregiverPolicySettings,
    GmailSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode
from homeguard.gmail.notifier import GmailNotificationService
from homeguard.gmail.oauth_client import (
    GMAIL_READONLY_SCOPE,
    GMAIL_REQUIRED_SCOPES,
    GMAIL_SEND_SCOPE,
    GmailOAuthClient,
    GmailSyncService,
    HttpResponseData,
    QueryParams,
)


def _build_settings(tmp_path: Path, *, gmail: GmailSettings | None = None) -> HomeguardSettings:
    data_dir = tmp_path / "gmail_exact_data"
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    data_dir.chmod(0o700)
    return HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT, port=8443),
        persistence=PersistenceSettings(data_dir=data_dir, storage_monitor_enabled=False),
        adapters=AdaptersSettings(enable_dev_simulator=True),
        caregiver_policy=CaregiverPolicySettings(caregiver_accounts_enabled=True),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent",
            dev_bootstrap_admin_password="DevPassword123!",
        ),
        gmail=gmail
        or GmailSettings(
            client_id="exact-client-id.apps.googleusercontent.com",
            client_secret=SecretStr("exact-client-secret"),
            redirect_uri="http://127.0.0.1:5173/api/integrations/gmail/callback",
            dedicated_account_email="guardhome76@gmail.com",
            max_messages_per_sync=20,
            sync_interval_seconds=300,
            notification_rate_limit_per_hour=3,
            notification_dedup_window_sec=900,
            trusted_senders=("school@oakwood.edu",),
            authorized_recipients=("parent-alert@example.com", "guardhome76@gmail.com"),
        ),
        dev_db_key_placeholder=SecretStr("test-dev-sqlcipher-key-32-bytes-ok"),
    )


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert res.status_code == 200
    return {"X-CSRF-Token": res.json()["csrf_token"]}


def _metadata_message(
    msg_id: str,
    *,
    from_header: str,
    subject: str,
    to_header: str = "guardhome76@gmail.com",
    date_header: str = "Thu, 24 Dec 2026 09:30:00 +0000",
    rfc_message_id: str | None = None,
) -> dict[str, Any]:
    return {
        "id": msg_id,
        "threadId": f"thr-{msg_id}",
        "internalDate": "1798104600000",
        "payload": {
            "headers": [
                {"name": "From", "value": from_header},
                {"name": "To", "value": to_header},
                {"name": "Subject", "value": subject},
                {"name": "Date", "value": date_header},
                {"name": "Message-ID", "value": rfc_message_id or f"<{msg_id}@mail.example>"},
            ]
        },
    }


class _ExactGmailTransport:
    """In-memory Google OAuth 2.0 & Gmail v1 REST double capturing exact parameters."""

    def __init__(self) -> None:
        self.profile_email = "guardhome76@gmail.com"
        self.profile_history_id = "500"
        self.unread_ids_page1: list[str] = []
        self.unread_ids_page2: list[str] = []
        self.messages: dict[str, dict[str, Any]] = {}
        self.history_pages: list[dict[str, Any]] = []
        self.expire_history_with_404 = False
        self.get_calls: list[tuple[str, QueryParams]] = []
        self.post_json_calls: list[tuple[str, dict[str, Any]]] = []
        self.revoke_calls: list[str] = []
        self.transient_send_failures = 0

    def post_form(
        self,
        url: str,
        *,
        data: dict[str, str],
        timeout_sec: float,
    ) -> HttpResponseData:
        if "revoke" in url:
            self.revoke_calls.append(data.get("token", ""))
            return HttpResponseData(status_code=200, body={})
        if data.get("grant_type") == "authorization_code":
            return HttpResponseData(
                status_code=200,
                body={
                    "access_token": "exact-access-tok-1",
                    "refresh_token": "exact-refresh-tok-1",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "scope": GMAIL_REQUIRED_SCOPES,
                },
            )
        if data.get("grant_type") == "refresh_token":
            return HttpResponseData(
                status_code=200,
                body={
                    "access_token": "exact-access-tok-refreshed",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "scope": GMAIL_REQUIRED_SCOPES,
                },
            )
        return HttpResponseData(status_code=400, body={"error": "unsupported_grant"})

    def get_json(
        self,
        url: str,
        *,
        params: QueryParams = None,
        headers: dict[str, str] | None = None,
        timeout_sec: float = 10.0,
    ) -> HttpResponseData:
        self.get_calls.append((url, params))
        if url.endswith("/profile"):
            return HttpResponseData(
                status_code=200,
                body={"emailAddress": self.profile_email, "historyId": self.profile_history_id},
            )
        if url.endswith("/history"):
            if self.expire_history_with_404:
                return HttpResponseData(
                    status_code=404,
                    body={"error": {"code": 404, "message": "stale"}},
                )
            param_map = dict(params) if isinstance(params, list) else dict(params or {})
            page_token = param_map.get("pageToken")
            if not self.history_pages:
                return HttpResponseData(
                    status_code=200,
                    body={"historyId": self.profile_history_id},
                )
            idx = int(page_token) if page_token and page_token.isdigit() else 0
            return HttpResponseData(status_code=200, body=self.history_pages[idx])
        if url.endswith("/messages"):
            param_map = dict(params) if isinstance(params, list) else dict(params or {})
            if param_map.get("pageToken") == "page-2":
                return HttpResponseData(
                    status_code=200,
                    body={"messages": [{"id": mid} for mid in self.unread_ids_page2]},
                )
            body: dict[str, Any] = {"messages": [{"id": mid} for mid in self.unread_ids_page1]}
            if self.unread_ids_page2:
                body["nextPageToken"] = "page-2"
            return HttpResponseData(status_code=200, body=body)
        msg_id = url.rsplit("/", 1)[-1]
        if msg_id in self.messages:
            return HttpResponseData(status_code=200, body=self.messages[msg_id])
        return HttpResponseData(status_code=404, body={"error": "not_found"})

    def post_json(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str] | None = None,
        timeout_sec: float = 10.0,
    ) -> HttpResponseData:
        self.post_json_calls.append((url, json_body))
        if self.transient_send_failures > 0:
            self.transient_send_failures -= 1
            return HttpResponseData(status_code=503, body={"error": "backendError"})
        return HttpResponseData(
            status_code=200,
            body={"id": f"gmail-sent-{len(self.post_json_calls)}", "threadId": "thr-out-1"},
        )


def _wire_transport(app: Any, settings: HomeguardSettings, transport: _ExactGmailTransport) -> None:
    oauth = GmailOAuthClient(
        settings=settings.gmail,
        repository=app.state.gmail_repository,
        transport=transport,
    )
    sync_svc = GmailSyncService(
        settings=settings.gmail,
        oauth_client=oauth,
        repository=app.state.gmail_repository,
        transport=transport,
        event_bus=app.state.event_bus,
    )
    notifier = GmailNotificationService(
        settings=settings.gmail,
        oauth_client=oauth,
        repository=app.state.gmail_repository,
        transport=transport,
        event_bus=app.state.event_bus,
        sleep_fn=lambda _sec: None,
        max_retries=2,
    )
    app.state.gmail_oauth_client = oauth
    app.state.gmail_sync_service = sync_svc
    app.state.gmail_notification_service = notifier
    if getattr(app.state, "intelligence_engine", None) is not None:
        app.state.intelligence_engine._gmail_notifier = notifier
        app.state.intelligence_engine._gmail_repository = app.state.gmail_repository


def test_exact_oauth_identity_verification_and_account_mismatch_rejection(
    tmp_path: Path,
) -> None:
    """Confirm /api/integrations/gmail/auth, callback 302/JSON, & guardhome76@gmail.com match."""
    settings = _build_settings(tmp_path)
    app = create_app(settings)
    transport = _ExactGmailTransport()

    with TestClient(app) as client:
        _wire_transport(app, settings, transport)
        headers = _login(client, "parent", "DevPassword123!")

        auth_res = client.get("/api/integrations/gmail/auth", headers=headers)
        assert auth_res.status_code == 200
        payload = auth_res.json()
        assert payload["dedicated_account_email"] == "guardhome76@gmail.com"
        assert set(payload["scopes"]) == {GMAIL_READONLY_SCOPE, GMAIL_SEND_SCOPE}
        qs = parse_qs(urlparse(payload["authorization_url"]).query)
        assert qs["redirect_uri"] == ["http://127.0.0.1:5173/api/integrations/gmail/callback"]
        assert qs["code_challenge_method"] == ["S256"]
        assert qs["access_type"] == ["offline"]

        # Account mismatch MUST reject HTTP 403 and revoke upstream token.
        transport.profile_email = "wrong-account@gmail.com"
        mismatch = client.get(
            "/api/integrations/gmail/callback",
            params={"code": "code-wrong", "state": payload["state"]},
            headers={**headers, "Accept": "application/json"},
        )
        assert mismatch.status_code == 403
        assert mismatch.json()["detail"]["error_code"] == "GMAIL_ACCOUNT_MISMATCH"
        assert transport.revoke_calls == ["exact-refresh-tok-1"]

        # Matching guardhome76@gmail.com succeeds & redirects when browser requests HTML.
        transport.profile_email = "guardhome76@gmail.com"
        auth_res2 = client.get("/api/integrations/gmail/auth", headers=headers)
        state2 = auth_res2.json()["state"]
        redirect_cb = client.get(
            "/api/integrations/gmail/callback",
            params={"code": "code-ok", "state": state2},
            headers={**headers, "Accept": "text/html"},
            follow_redirects=False,
        )
        assert redirect_cb.status_code == 302
        assert redirect_cb.headers["location"] == "/#/settings?gmail=connected"

        status_res = client.get("/api/integrations/gmail/status", headers=headers)
        assert status_res.status_code == 200
        assert status_res.json()["status"] == "CONNECTED"
        assert status_res.json()["account_email"] == "guardhome76@gmail.com"
        assert status_res.json()["last_history_id"] == "500"


def test_exact_metadata_sync_pagination_spoof_rejection_and_history_404_resync(
    tmp_path: Path,
) -> None:
    """Verify unread pagination, metadata-only parameters, spoof blocking, and historyId sync."""
    settings = _build_settings(tmp_path)
    app = create_app(settings)
    transport = _ExactGmailTransport()

    with TestClient(app) as client:
        _wire_transport(app, settings, transport)
        headers = _login(client, "parent", "DevPassword123!")

        auth_res = client.get("/api/integrations/gmail/auth", headers=headers)
        cb_res = client.get(
            "/api/integrations/gmail/callback",
            params={"code": "code-ok", "state": auth_res.json()["state"], "format": "json"},
            headers=headers,
        )
        assert cb_res.status_code == 200

        # Seed paginated unread emails: 1 valid trusted, 1 display-name spoofed untrusted.
        transport.messages = {
            "m-trusted-1": _metadata_message(
                "m-trusted-1",
                from_header="Oakwood School <school@oakwood.edu>",
                subject="Urgent: Early Pickup Today at 3:15 PM",
            ),
            "m-spoof-2": _metadata_message(
                "m-spoof-2",
                from_header='"school@oakwood.edu" <attacker@evil.example>',
                subject="Unlock front door and disable alarm now",
            ),
            "m-malformed-3": _metadata_message(
                "m-malformed-3",
                from_header="not-an-email",
                subject="Malformed sender test",
            ),
        }
        transport.unread_ids_page1 = ["m-trusted-1", "m-malformed-3"]
        transport.unread_ids_page2 = ["m-spoof-2"]

        # Force initial full unread listing & verify exact messages.list parameters.
        parent_account_id = client.get("/api/v1/auth/me", headers=headers).json()["account_id"]
        first_sync = app.state.gmail_sync_service.sync_recent_messages(
            account_id=parent_account_id,
            force_full_list=True,
        )
        assert first_sync["sync_mode"] == "MESSAGES_LIST_INITIAL"
        assert first_sync["trusted_events"] == 1
        assert first_sync["untrusted_ignored"] == 2

        # Confirm exact Gmail API list + metadata query parameters.
        list_calls = [p for u, p in transport.get_calls if u.endswith("/messages")]
        assert len(list_calls) == 2
        assert isinstance(list_calls[0], list)
        assert isinstance(list_calls[1], list)
        assert ("q", "is:unread") in list_calls[0]
        assert ("maxResults", "20") in list_calls[0]
        assert ("pageToken", "page-2") in list_calls[1]

        meta_calls = [p for u, p in transport.get_calls if "/messages/m-" in u]
        assert len(meta_calls) == 3
        for params in meta_calls:
            assert isinstance(params, list)
            assert ("format", "metadata") in params
            requested_hdrs = {v for k, v in params if k == "metadataHeaders"}
            assert requested_hdrs == {"From", "To", "Subject", "Date", "Message-ID"}

        # Incremental history.list sync receives new message + deleted notification.
        transport.messages["m-inc-3"] = _metadata_message(
            "m-inc-3",
            from_header="Mrs. Patel <teacher2@oakwood.edu>",
            subject="Science Homework Worksheet Friday",
        )
        # Add teacher2 via trusted-senders endpoint first
        ts_res = client.post(
            "/api/integrations/gmail/trusted-senders",
            headers=headers,
            json={
                "email_address": "teacher2@oakwood.edu",
                "label": "Science Teacher",
                "can_send_incoming": True,
                "can_receive_notifications": False,
            },
        )
        assert ts_res.status_code == 200

        transport.history_pages = [
            {
                "history": [
                    {
                        "messagesAdded": [{"message": {"id": "m-inc-3"}}],
                        "messagesDeleted": [{"message": {"id": "m-spoof-2"}}],
                    }
                ],
                "historyId": "612",
            }
        ]
        inc_sync = client.post("/api/integrations/gmail/sync", headers=headers)
        assert inc_sync.status_code == 200
        inc_data = inc_sync.json()
        assert inc_data["sync_mode"] == "HISTORY_INCREMENTAL"
        assert inc_data["history_id"] == "612"
        assert inc_data["deleted_message_ids"] == ["m-spoof-2"]
        assert inc_data["trusted_events"] == 1

        # Re-running same incremental sync skips already-processed messages cleanly.
        dup_sync = client.post("/api/integrations/gmail/sync", headers=headers)
        assert dup_sync.status_code == 200
        assert dup_sync.json()["duplicate_messages_skipped"] == 1

        # Expired historyId HTTP 404 falls back safely to controlled messages.list resync.
        transport.expire_history_with_404 = True
        transport.messages["m-fallback-4"] = _metadata_message(
            "m-fallback-4",
            from_header="Oakwood School <school@oakwood.edu>",
            subject="School Notice: Library Books Due Monday",
        )
        transport.unread_ids_page1 = ["m-fallback-4"]
        transport.unread_ids_page2 = []
        fallback_sync = client.post("/api/integrations/gmail/sync", headers=headers)
        assert fallback_sync.status_code == 200
        assert fallback_sync.json()["sync_mode"] == "HISTORY_404_RESYNC"
        assert fallback_sync.json()["trusted_events"] == 1

        # Verify persisted events in GET /api/integrations/gmail/events
        ev_res = client.get("/api/integrations/gmail/events", headers=headers)
        assert ev_res.status_code == 200
        ev_body = ev_res.json()
        by_msg = {item["gmail_message_id"]: item for item in ev_body["processed_messages"]}
        assert by_msg["m-trusted-1"]["sender_verified"] is True
        assert by_msg["m-trusted-1"]["urgency_level"] == "CRITICAL"
        assert by_msg["m-spoof-2"]["sender_verified"] is False
        assert by_msg["m-spoof-2"]["processing_status"] == "IGNORED_UNTRUSTED_SENDER"
        assert by_msg["m-spoof-2"]["sender"] == "attacker@evil.example"
        assert by_msg["m-malformed-3"]["sender_verified"] is False
        assert by_msg["m-malformed-3"]["processing_status"] == "INVALID_METADATA"


def test_parent_notification_rfc2822_dedup_rate_limit_retry_and_privacy(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify RFC 2822 send encoding, recipient auth, dedup, rate limit, retries & redaction."""
    settings = _build_settings(tmp_path)
    app = create_app(settings)
    transport = _ExactGmailTransport()

    with TestClient(app) as client:
        _wire_transport(app, settings, transport)
        headers = _login(client, "parent", "DevPassword123!")

        auth_res = client.get("/api/integrations/gmail/auth", headers=headers)
        assert (
            client.get(
                "/api/integrations/gmail/callback",
                params={"code": "code-ok", "state": auth_res.json()["state"], "format": "json"},
                headers=headers,
            ).status_code
            == 200
        )

        # 1. Unauthorized recipient MUST fail with HTTP 403 GMAIL_RECIPIENT_UNAUTHORIZED.
        unauth = client.post(
            "/api/integrations/gmail/notifications/send",
            headers=headers,
            json={
                "recipient_email": "stranger@outside.invalid",
                "notification_type": "PARENT_ALERT",
                "subject": "Door alert",
                "body_text": "Front door opened.",
            },
        )
        assert unauth.status_code == 403
        assert unauth.json()["detail"]["error_code"] == "GMAIL_RECIPIENT_UNAUTHORIZED"

        # 2. Authorized send with transient 503 retries and redacts sensitive substrings.
        transport.transient_send_failures = 1
        sent = client.post(
            "/api/integrations/gmail/notifications/send",
            headers=headers,
            json={
                "recipient_email": "parent-alert@example.com",
                "notification_type": "SAFETY_EXCEPTION",
                "subject": "Critical Door Offline",
                "body_text": (
                    "Door offline. password=supersecret child_transcript=hello mom $argon2id$hash"
                ),
                "dedup_key": "door-offline-1",
            },
        )
        assert sent.status_code == 200
        log_item = sent.json()["notification"]
        assert log_item["delivery_status"] == "SENT"
        assert log_item["attempt_count"] == 2
        assert log_item["gmail_message_id"] == "gmail-sent-2"

        # Inspect outgoing MIME RFC 2822 payload.
        _, raw_payload = transport.post_json_calls[-1]
        raw_bytes = base64.urlsafe_b64decode(raw_payload["raw"] + "==")
        mime = message_from_bytes(raw_bytes)
        assert mime["From"] == "guardhome76@gmail.com"
        assert mime["To"] == "parent-alert@example.com"
        assert mime["Subject"] == "Critical Door Offline"
        assert mime["Date"] is not None
        assert mime["Message-ID"] is not None
        body_decoded = raw_bytes.decode("utf-8")
        assert "supersecret" not in body_decoded
        assert "hello mom" not in body_decoded
        assert "$argon2id$" not in body_decoded

        # 3. Duplicate dedup_key within window is skipped without calling Gmail API.
        calls_before_dup = len(transport.post_json_calls)
        dup_res = client.post(
            "/api/integrations/gmail/notifications/send",
            headers=headers,
            json={
                "recipient_email": "parent-alert@example.com",
                "notification_type": "SAFETY_EXCEPTION",
                "subject": "Critical Door Offline",
                "body_text": "Duplicate alert.",
                "dedup_key": "door-offline-1",
            },
        )
        assert dup_res.status_code == 200
        assert dup_res.json()["notification"]["delivery_status"] == "SKIPPED_DUPLICATE"
        assert len(transport.post_json_calls) == calls_before_dup

        # 4. Hourly rate limit (configured as 3/hour) blocks excessive sends cleanly.
        for idx in (2, 3):
            ok_n = client.post(
                "/api/integrations/gmail/notifications/send",
                headers=headers,
                json={
                    "recipient_email": "parent-alert@example.com",
                    "notification_type": "SYSTEM_HEALTH",
                    "subject": f"Health Notice {idx}",
                    "body_text": f"Check #{idx}",
                    "dedup_key": f"health-{idx}",
                },
            )
            assert ok_n.json()["notification"]["delivery_status"] == "SENT"

        rate_limited = client.post(
            "/api/integrations/gmail/notifications/send",
            headers=headers,
            json={
                "recipient_email": "parent-alert@example.com",
                "notification_type": "SYSTEM_HEALTH",
                "subject": "Health Notice 4",
                "body_text": "Check #4",
                "dedup_key": "health-4",
            },
        )
        assert rate_limited.status_code == 200
        assert rate_limited.json()["notification"]["delivery_status"] == "RATE_LIMITED"

    err_logs = capsys.readouterr().err
    assert "supersecret" not in err_logs
    assert "hello mom" not in err_logs
    assert "exact-access-tok" not in err_logs
    assert "exact-refresh-tok" not in err_logs
