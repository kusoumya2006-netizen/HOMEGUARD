"""Comprehensive integration tests for the HOMEGUARD Unified Intelligence Hub."""

from __future__ import annotations

import base64
import json
from datetime import date
from pathlib import Path
from typing import Any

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
from homeguard.domain.enums import EnvironmentMode, Role
from homeguard.gmail.oauth_client import (
    GMAIL_REQUIRED_SCOPES,
    GmailOAuthClient,
    GmailSyncService,
    HttpResponseData,
    QueryParams,
)
from homeguard.intelligence_hub import (
    compute_next_birthday_date,
    extract_intelligence_from_email,
)


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).rstrip(b"=").decode("ascii")


def _build_settings(
    tmp_path: Path,
    *,
    authorize_content: bool = False,
) -> HomeguardSettings:
    data_dir = tmp_path / "intel_hub_data"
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
        gmail=GmailSettings(
            client_id="hub-client-id.apps.googleusercontent.com",
            client_secret=SecretStr("hub-client-secret"),
            redirect_uri="http://127.0.0.1:5173/api/integrations/gmail/callback",
            dedicated_account_email="guardhome76@gmail.com",
            trusted_senders=("school@oakwood.edu", "clinic@pediatrics.org", "family@kin.org"),
            authorize_trusted_content_retrieval=authorize_content,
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


def _full_gmail_message(
    msg_id: str,
    *,
    sender: str,
    subject: str,
    body_text: str,
    date_header: str = "Thu, 24 Dec 2026 09:00:00 +0900",
) -> dict[str, Any]:
    return {
        "id": msg_id,
        "threadId": f"thr-{msg_id}",
        "internalDate": "1798070400000",
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": sender},
                {"name": "To", "value": "guardhome76@gmail.com"},
                {"name": "Subject", "value": subject},
                {"name": "Date", "value": date_header},
                {"name": "Message-ID", "value": f"<{msg_id}@mail.example>"},
            ],
            "body": {"data": _b64(body_text)},
        },
    }


class _HubGmailTransport:
    def __init__(self) -> None:
        self.messages: dict[str, dict[str, Any]] = {}
        self.requested_formats: list[tuple[str, str | None]] = []

    def post_form(
        self,
        url: str,
        *,
        data: dict[str, str],
        timeout_sec: float,
    ) -> HttpResponseData:
        if "revoke" in url:
            return HttpResponseData(status_code=200, body={})
        return HttpResponseData(
            status_code=200,
            body={
                "access_token": "hub-access-tok",
                "refresh_token": "hub-refresh-tok",
                "expires_in": 3600,
                "token_type": "Bearer",
                "scope": GMAIL_REQUIRED_SCOPES,
            },
        )

    def get_json(
        self,
        url: str,
        *,
        params: QueryParams = None,
        headers: dict[str, str] | None = None,
        timeout_sec: float = 10.0,
    ) -> HttpResponseData:
        if url.endswith("/profile"):
            return HttpResponseData(
                status_code=200,
                body={"emailAddress": "guardhome76@gmail.com", "historyId": "900"},
            )
        if url.endswith("/history"):
            return HttpResponseData(
                status_code=200,
                body={
                    "history": [
                        {"messagesAdded": [{"message": {"id": mid}}]} for mid in self.messages
                    ],
                    "historyId": "901",
                },
            )
        if url.endswith("/messages"):
            return HttpResponseData(
                status_code=200,
                body={"messages": [{"id": mid} for mid in self.messages]},
            )
        msg_id = url.rsplit("/", 1)[-1]
        if msg_id in self.messages:
            param_map = dict(params) if isinstance(params, list) else dict(params or {})
            fmt = param_map.get("format")
            self.requested_formats.append((msg_id, fmt))
            msg = self.messages[msg_id]
            if fmt == "metadata":
                return HttpResponseData(
                    status_code=200,
                    body={
                        "id": msg["id"],
                        "threadId": msg["threadId"],
                        "internalDate": msg["internalDate"],
                        "payload": {"headers": msg["payload"]["headers"]},
                    },
                )
            return HttpResponseData(status_code=200, body=msg)
        return HttpResponseData(status_code=404, body={"error": "not_found"})

    def post_json(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str] | None = None,
        timeout_sec: float = 10.0,
    ) -> HttpResponseData:
        return HttpResponseData(status_code=200, body={"id": "sent-1"})


def test_relative_dates_timezone_and_birthday_recurrence_unit() -> None:
    """Verify 'next Friday' timezone rollover, uncertainty flag, & annual birthday math."""
    # Dec 24, 2026 in UTC 20:00 -> already Dec 25, 2026 05:00 in Asia/Tokyo!
    draft_jst = extract_intelligence_from_email(
        gmail_message_id="m-tz-1",
        rfc_message_id="<m-tz-1@school.edu>",
        sender="school@oakwood.edu",
        sender_verified=True,
        subject="Permission Slip Deadline",
        body_text="Please submit consent form tomorrow by 10:00 AM.",
        received_at_utc="2026-12-24T20:00:00+00:00",
        timezone_name="Asia/Tokyo",
    )
    assert draft_jst is not None
    assert draft_jst.record_type == "DEADLINE"
    # Anchor in Tokyo is Dec 25, so "tomorrow" -> Dec 26!
    assert draft_jst.deadline_local == "2026-12-26"
    assert draft_jst.event_time_local == "10:00"

    # Relative "next Friday" resolves deterministically and flags uncertainty for parent review.
    draft_next = extract_intelligence_from_email(
        gmail_message_id="m-rel-2",
        rfc_message_id=None,
        sender="school@oakwood.edu",
        sender_verified=True,
        subject="Project submission",
        body_text="Turn in science project due next Friday.",
        received_at_utc="2026-12-24T09:00:00+00:00",  # Thursday Dec 24
        timezone_name="UTC",
    )
    assert draft_next is not None
    assert draft_next.event_date_local == "2027-01-01"
    assert draft_next.date_uncertain is True
    assert draft_next.ambiguity_reason is not None

    # Birthday recurrence wraps year boundary cleanly & handles leap-day Feb 29.
    assert compute_next_birthday_date("01-03", today_local=date(2026, 12, 24)) == date(2027, 1, 3)
    assert compute_next_birthday_date("02-29", today_local=date(2026, 12, 24)) == date(2027, 2, 28)


def test_hub_gmail_authorized_content_extractions_conflicts_confirmations_and_rbac(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """End-to-end test of metadata vs authorized body, deduplication, approval, reminders, RBAC."""
    settings = _build_settings(tmp_path, authorize_content=False)
    app = create_app(settings)
    transport = _HubGmailTransport()

    with TestClient(app) as client:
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
            intelligence_hub=app.state.intelligence_hub,
            household_timezone_provider=lambda: (
                app.state.household_repository.ensure_default_household().timezone_name
            ),
        )
        app.state.gmail_oauth_client = oauth
        app.state.gmail_sync_service = sync_svc

        headers = _login(client, "parent", "DevPassword123!")

        # Create caregiver account to verify RBAC enforcement.
        cg = client.post(
            "/api/v1/auth/accounts",
            headers=headers,
            json={"username": "cg-hub", "password": "CaregiverPass123!", "role": "CAREGIVER"},
        )
        assert cg.status_code == 201

        # Add a confirmed birthday in Household Important Dates.
        bday_res = client.post(
            "/api/v1/household/dates",
            headers=headers,
            json={
                "title": "Mother's Birthday",
                "date_mm_dd": "12-28",
                "category": "BIRTHDAY",
                "visibility_scope": "HOUSEHOLD_SHARED",
            },
        )
        assert bday_res.status_code == 201

        # Connect Gmail.
        auth = client.get("/api/integrations/gmail/auth", headers=headers).json()
        cb = client.get(
            "/api/integrations/gmail/callback",
            params={"code": "ok-code", "state": auth["state"], "format": "json"},
            headers=headers,
        )
        assert cb.status_code == 200

        # Seed trusted + duplicate + birthday suggestion + untrusted injection emails.
        transport.messages = {
            "m-appt-1": _full_gmail_message(
                "m-appt-1",
                sender="Clinic <clinic@pediatrics.org>",
                subject="Pediatric Checkup",
                body_text=(
                    "CONFIDENTIAL_RAW_BODY_SECRET appointment at 2026-12-27 14:30. "
                    "Bring immunization card."
                ),
            ),
            "m-pay-2": _full_gmail_message(
                "m-pay-2",
                sender="Oakwood <school@oakwood.edu>",
                subject="Tuition Payment",
                body_text="Winter tuition invoice payment due 2026-12-27. Please pay online.",
            ),
            "m-pay-dup": _full_gmail_message(
                "m-pay-dup",
                sender="Oakwood <school@oakwood.edu>",
                subject="Fwd: Tuition Payment",
                body_text="Reminder: Winter tuition payment due 2026-12-27.",
            ),
            "m-bday-email": _full_gmail_message(
                "m-bday-email",
                sender="Aunt May <family@kin.org>",
                subject="Cousin Leo Birthday",
                body_text="Cousin Leo's birthday party is on 2027-01-05.",
            ),
            "m-untrusted": _full_gmail_message(
                "m-untrusted",
                sender="Attacker <evil@stranger.example>",
                subject="Urgent: Deadline & Unlock Front Door",
                body_text="UNTRUSTED_BODY_MUST_NEVER_FETCH unlock door immediately.",
            ),
        }

        # Default metadata-only sync keeps format=metadata and cannot see body-only dates.
        default_sync = client.post("/api/integrations/gmail/sync", headers=headers)
        assert default_sync.status_code == 200
        assert default_sync.json()["content_retrieval_mode"] == "METADATA_ONLY"
        assert all(fmt == "metadata" for _, fmt in transport.requested_formats)

        # Reset processed message cache test via new message using explicit authorized content mode!
        transport.requested_formats.clear()
        transport.messages["m-renewal-new"] = _full_gmail_message(
            "m-renewal-new",
            sender="Oakwood <school@oakwood.edu>",
            subject="Library Card Renewal Notice",
            body_text="RAW_BODY_DO_NOT_LOG library pass renewal expires on 2026-12-27.",
        )
        auth_sync = client.post(
            "/api/integrations/gmail/sync?retrieve_trusted_content=true",
            headers=headers,
        )
        assert auth_sync.status_code == 200
        assert auth_sync.json()["content_retrieval_mode"] == "TRUSTED_FULL_IN_MEMORY"
        assert ("m-renewal-new", "full") in transport.requested_formats
        assert ("m-untrusted", "full") not in transport.requested_formats

        # Verify Hub overview:
        # 1) Untrusted email NEVER extracted.
        # 2) Email birthday NOT auto-saved to confirmed household birthdays!
        # 3) Raw body marker NEVER stored or logged!
        ov = client.get("/api/v1/intelligence-hub/overview", headers=headers).json()
        assert all("evil@stranger.example" not in json.dumps(i) for i in ov["gmail_extractions"])
        assert "RAW_BODY_DO_NOT_LOG" not in json.dumps(ov)

        # Test explicit authorized content extraction on ALL 4 trusted messages cleanly.
        app.state.intelligence_hub_repository.upsert_extracted_drafts(
            [
                d
                for d in (
                    extract_intelligence_from_email(
                        gmail_message_id="m-appt-1",
                        rfc_message_id="<m-appt-1@mail.example>",
                        sender="clinic@pediatrics.org",
                        sender_verified=True,
                        subject="Pediatric Checkup",
                        body_text="appointment at 2026-12-27 14:30",
                        received_at_utc="2026-12-24T00:00:00+00:00",
                    ),
                    extract_intelligence_from_email(
                        gmail_message_id="m-pay-2",
                        rfc_message_id="<m-pay-2@mail.example>",
                        sender="school@oakwood.edu",
                        sender_verified=True,
                        subject="Tuition Payment",
                        body_text="Winter tuition payment due 2026-12-27.",
                        received_at_utc="2026-12-24T00:00:00+00:00",
                    ),
                    extract_intelligence_from_email(
                        gmail_message_id="m-pay-dup",
                        rfc_message_id="<m-pay-dup@mail.example>",
                        sender="school@oakwood.edu",
                        sender_verified=True,
                        subject="Fwd: Tuition Payment",
                        body_text="Winter tuition payment due 2026-12-27.",
                        received_at_utc="2026-12-24T00:00:00+00:00",
                    ),
                    extract_intelligence_from_email(
                        gmail_message_id="m-bday-email",
                        rfc_message_id="<m-bday-email@mail.example>",
                        sender="family@kin.org",
                        sender_verified=True,
                        subject="Cousin Leo Birthday",
                        body_text="Cousin Leo's birthday party is on 2027-01-05.",
                        received_at_utc="2026-12-24T00:00:00+00:00",
                    ),
                )
                if d is not None
            ]
        )

        ov2 = client.get("/api/v1/intelligence-hub/overview", headers=headers).json()
        # Duplicate tuition payment email was collapsed cleanly into 1 record.
        tuition_matches = [
            it for it in ov2["gmail_extractions"] if "Tuition Payment" in it["title"]
        ]
        assert len(tuition_matches) == 1
        # Multiple deadlines share 2026-12-27 -> conflict detected!
        assert ov2["counts"]["conflicts"] >= 1
        assert len(ov2["conflicts"]) >= 1

        # Email birthday remains unconfirmed until parent approves it.
        cousin_bday = next(b for b in ov2["birthdays"] if "Leo" in b["title"])
        assert cousin_bday["confirmed"] is False

        # Edit date & approve Tuition Payment -> converts to TASK; approve Cousin Leo -> CALENDAR!
        tuition_id = tuition_matches[0]["id"]
        edited = client.patch(
            f"/api/v1/intelligence-hub/items/{tuition_id}",
            headers=headers,
            json={
                "event_date_local": "2026-12-29",
                "deadline_local": "2026-12-29",
                "priority": "HIGH",
            },
        )
        assert edited.status_code == 200
        assert edited.json()["deadline_local"] == "2026-12-29"

        approved_task = client.post(
            f"/api/v1/intelligence-hub/candidates/{tuition_id}/approve",
            headers=headers,
            json={"convert_to": "TASK"},
        )
        assert approved_task.status_code == 200
        assert approved_task.json()["verification_status"] == "CONVERTED"
        assert approved_task.json()["converted_target_type"] == "HOUSEHOLD_CHORE"

        # Approve Cousin Leo birthday into IMPORTANT_DATES -> now confirmed birthday!
        leo_ext = next(it for it in ov2["pending_confirmations"] if "Leo" in it["title"])
        approved_cal = client.post(
            f"/api/v1/intelligence-hub/candidates/{leo_ext['id']}/approve",
            headers=headers,
            json={"convert_to": "CALENDAR"},
        )
        assert approved_cal.status_code == 200
        assert approved_cal.json()["converted_target_type"] == "IMPORTANT_DATE"

        # Reject renewal candidate -> rejected & audited.
        renewal_ext = next(it for it in ov2["pending_confirmations"] if "Renewal" in it["title"])
        rejected = client.post(
            f"/api/v1/intelligence-hub/candidates/{renewal_ext['id']}/reject",
            headers=headers,
            json={},
        )
        assert rejected.status_code == 200
        assert rejected.json()["verification_status"] == "REJECTED"

        # Configurable reminder preferences & deduplication.
        pref_put = client.put(
            "/api/v1/intelligence-hub/reminder-preferences",
            headers=headers,
            json={"deadline_lead_hours": 120, "birthday_lead_days": 20},
        )
        assert pref_put.status_code == 200
        assert pref_put.json()["birthday_lead_days"] == 20

        eval_1 = client.post(
            "/api/v1/intelligence-hub/reminders/evaluate",
            headers=headers,
            json={"dispatch_email": False},
        )
        assert eval_1.status_code == 200
        assert eval_1.json()["dispatched_count"] >= 1
        eval_2 = client.post(
            "/api/v1/intelligence-hub/reminders/evaluate",
            headers=headers,
            json={"dispatch_email": False},
        )
        assert eval_2.status_code == 200
        assert eval_2.json()["dispatched_count"] == 0

        # Audit logs recorded approvals, edit, rejection & prefs update.
        audit_actions = {
            item["action"]
            for item in client.get("/api/v1/audit-logs", headers=headers).json()
        }
        assert {
            "INTEL_ITEM_EDITED",
            "INTEL_ITEM_CONVERTED",
            "INTEL_ITEM_REJECTED",
            "INTEL_REMINDER_PREFS_UPDATED",
        }.issubset(audit_actions)

        # Caregiver role: overview redacts Gmail extractions; Gmail/admin mutations return 403.
        with TestClient(app) as cg_client:
            cg_headers = _login(cg_client, "cg-hub", "CaregiverPass123!")
            cg_ov = cg_client.get("/api/v1/intelligence-hub/overview", headers=cg_headers)
            assert cg_ov.status_code == 200
            assert cg_ov.json()["gmail_extractions"] == []
            assert cg_ov.json()["pending_confirmations"] == []
            cg_ge = cg_client.get(
                "/api/v1/intelligence-hub/gmail-extractions",
                headers=cg_headers,
            )
            assert cg_ge.status_code == 403
            assert (
                cg_client.post(
                    f"/api/v1/intelligence-hub/candidates/{tuition_id}/approve",
                    headers=cg_headers,
                    json={"convert_to": "CONFIRM_ONLY"},
                ).status_code
                == 403
            )

        # Physical safety FSM was never unlocked or confirmed by any email content.
        _, arr_status, _ = app.state.arrival_controller.get_safety_context()
        assert arr_status != "PARENT_CONFIRMED"

    err_logs = capsys.readouterr().err
    assert "CONFIDENTIAL_RAW_BODY_SECRET" not in err_logs
    assert "RAW_BODY_DO_NOT_LOG" not in err_logs
    assert "UNTRUSTED_BODY_MUST_NEVER_FETCH" not in err_logs
    assert "hub-access-tok" not in err_logs
    assert "hub-refresh-tok" not in err_logs


def test_gmail_deadline_calendar_approval_lifecycle_and_safety(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """Verify full Gmail deadline -> Approve to Calendar -> persistence, dedup & rollback."""
    from homeguard.persistence.errors import PersistenceError

    settings = _build_settings(tmp_path, authorize_content=True)
    app = create_app(settings)

    with TestClient(app) as client:
        # Ingest the exact scenario candidate plus two auxiliary candidates for reject/edit tests.
        draft_main = extract_intelligence_from_email(
            gmail_message_id="msg-test-003",
            rfc_message_id="<msg-test-003@gmail.com>",
            sender="kusoumya2006@gmail.com",
            sender_verified=True,
            subject="HOMEGUARD TEST 003 — Deadline",
            body_text="RAW_SECRET_TEST003 submission deadline is 2026-12-28.",
            received_at_utc="2026-12-24T01:00:00+00:00",
        )
        draft_reject = extract_intelligence_from_email(
            gmail_message_id="msg-test-reject",
            rfc_message_id="<msg-test-reject@gmail.com>",
            sender="kusoumya2006@gmail.com",
            sender_verified=True,
            subject="Optional Club Flyer",
            body_text="Optional art club deadline 2026-12-30.",
            received_at_utc="2026-12-24T01:05:00+00:00",
        )
        draft_edit = extract_intelligence_from_email(
            gmail_message_id="msg-test-edit",
            rfc_message_id="<msg-test-edit@gmail.com>",
            sender="kusoumya2006@gmail.com",
            sender_verified=True,
            subject="Math Worksheet Submission",
            body_text="Submit worksheet by 2026-12-29.",
            received_at_utc="2026-12-24T01:10:00+00:00",
        )
        assert draft_main is not None and draft_reject is not None and draft_edit is not None
        inserted, _ = app.state.intelligence_hub_repository.upsert_extracted_drafts(
            [draft_main, draft_reject, draft_edit]
        )
        main_item = next(it for it in inserted if it.title == "HOMEGUARD TEST 003 — Deadline")
        reject_item = next(it for it in inserted if "Club Flyer" in it.title)
        edit_item = next(it for it in inserted if "Math Worksheet" in it.title)

        assert main_item.record_type == "DEADLINE"
        assert main_item.deadline_local == "2026-12-28"
        assert main_item.verification_status == "PENDING_CONFIRMATION"

        # 1) Unauthenticated approve -> 401.
        assert (
            client.post(
                f"/api/v1/intelligence-hub/candidates/{main_item.id}/approve",
                json={"convert_to": "CALENDAR"},
            ).status_code
            == 401
        )

        admin_headers = _login(client, "parent", "DevPassword123!")
        cg_res = client.post(
            "/api/v1/auth/accounts",
            headers=admin_headers,
            json={"username": "cg-cal", "password": "CaregiverPass123!", "role": "CAREGIVER"},
        )
        assert cg_res.status_code == 201

        # 2) Caregiver approve -> 403.
        with TestClient(app) as cg_client:
            cg_headers = _login(cg_client, "cg-cal", "CaregiverPass123!")
            assert (
                cg_client.post(
                    f"/api/v1/intelligence-hub/candidates/{main_item.id}/approve",
                    headers=cg_headers,
                    json={"convert_to": "CALENDAR"},
                ).status_code
                == 403
            )

        # 3) Missing CSRF -> 403.
        assert (
            client.post(
                f"/api/v1/intelligence-hub/candidates/{main_item.id}/approve",
                json={"convert_to": "CALENDAR"},
            ).status_code
            == 403
        )

        # 4) Expired step-up -> 403 STEP_UP_REQUIRED; state stays PENDING_CONFIRMATION.
        for sess in app.state.auth_session_store._sessions.values():
            sess.step_up_at_sec = None
        no_stepup = client.post(
            f"/api/v1/intelligence-hub/candidates/{main_item.id}/approve",
            headers=admin_headers,
            json={"convert_to": "CALENDAR"},
        )
        assert no_stepup.status_code == 403
        assert no_stepup.json()["detail"] == "STEP_UP_REQUIRED"
        assert (
            app.state.household_repository.list_important_dates(caller_role=Role.ADMIN_PARENT) == []
        )

        # Re-confirm step-up cleanly.
        assert (
            client.post(
                "/api/v1/auth/step-up",
                headers=admin_headers,
                json={"password": "DevPassword123!"},
            ).status_code
            == 200
        )

        # 5) Failure atomicity: storage write failure never silently marks item approved.
        orig_atomic = app.state.intelligence_hub_repository.approve_and_convert_atomic

        def _failing_atomic(**_kwargs: Any) -> Any:
            raise PersistenceError("Simulated write failure", error_code="DB_WRITE_FAILED")

        monkeypatch.setattr(
            app.state.intelligence_hub_repository,
            "approve_and_convert_atomic",
            _failing_atomic,
        )
        failed = client.post(
            f"/api/v1/intelligence-hub/candidates/{main_item.id}/approve",
            headers=admin_headers,
            json={"convert_to": "CALENDAR"},
        )
        assert failed.status_code == 503
        still_pending = app.state.intelligence_hub_repository.get_item(main_item.id)
        assert still_pending is not None
        assert still_pending.verification_status == "PENDING_CONFIRMATION"
        assert (
            app.state.household_repository.list_important_dates(caller_role=Role.ADMIN_PARENT) == []
        )
        monkeypatch.setattr(
            app.state.intelligence_hub_repository,
            "approve_and_convert_atomic",
            orig_atomic,
        )

        # 6) Approve to Calendar -> persists IMPORTANT_DATE & transitions to CONVERTED.
        approved = client.post(
            f"/api/v1/intelligence-hub/candidates/{main_item.id}/approve",
            headers=admin_headers,
            json={"convert_to": "CALENDAR"},
        )
        assert approved.status_code == 200
        approved_body = approved.json()
        assert approved_body["verification_status"] == "CONVERTED"
        assert approved_body["converted_target_type"] == "IMPORTANT_DATE"
        created_date_id = approved_body["converted_target_id"]
        assert isinstance(created_date_id, str) and created_date_id.startswith("date-")

        # 7) Appears in Chronological Timeline, Deadline Intelligence, AND Household Calendar!
        hub_ov = client.get("/api/v1/intelligence-hub/overview", headers=admin_headers).json()
        assert all(i["id"] != main_item.id for i in hub_ov["pending_confirmations"])

        timeline_hits = [
            t for t in hub_ov["coming_up"] if t["title"] == "HOMEGUARD TEST 003 — Deadline"
        ]
        assert len(timeline_hits) == 1
        assert timeline_hits[0]["record_type"] == "DEADLINE"
        assert timeline_hits[0]["event_date_local"] == "2026-12-28"
        assert timeline_hits[0]["confirmed"] is True

        deadline_hits = [
            d for d in hub_ov["deadlines"] if d["title"] == "HOMEGUARD TEST 003 — Deadline"
        ]
        assert len(deadline_hits) == 1
        assert deadline_hits[0]["deadline_local"] == "2026-12-28"
        assert deadline_hits[0]["confirmed"] is True
        assert deadline_hits[0]["verification_status"] == "CONFIRMED"

        cal_hits = [
            c
            for c in hub_ov["household_calendar"]
            if c["title"] == "HOMEGUARD TEST 003 — Deadline"
        ]
        assert len(cal_hits) == 1
        assert cal_hits[0]["id"] == created_date_id
        assert cal_hits[0]["full_date_local"] == "2026-12-28"

        hh_ov = client.get("/api/v1/household/overview", headers=admin_headers).json()
        hh_dates = [
            d
            for d in hh_ov["important_dates"]
            if d["title"] == "HOMEGUARD TEST 003 — Deadline"
        ]
        assert len(hh_dates) == 1
        assert hh_dates[0]["id"] == created_date_id
        assert hh_dates[0]["full_date_local"] == "2026-12-28"

        # 8) Duplicate prevention: repeat approve + repeat email sync produce 0 duplicates!
        reapprove = client.post(
            f"/api/v1/intelligence-hub/candidates/{main_item.id}/approve",
            headers=admin_headers,
            json={"convert_to": "CALENDAR"},
        )
        assert reapprove.status_code == 200
        assert reapprove.json()["converted_target_id"] == created_date_id

        dup_draft = extract_intelligence_from_email(
            gmail_message_id="msg-test-003",
            rfc_message_id="<msg-test-003@gmail.com>",
            sender="kusoumya2006@gmail.com",
            sender_verified=True,
            subject="HOMEGUARD TEST 003 — Deadline",
            body_text="RAW_SECRET_TEST003 submission deadline is 2026-12-28.",
            received_at_utc="2026-12-24T01:00:00+00:00",
        )
        assert dup_draft is not None
        new_ins, dup_skip = app.state.intelligence_hub_repository.upsert_extracted_drafts(
            [dup_draft]
        )
        assert new_ins == [] and dup_skip == 1
        assert (
            len(app.state.household_repository.list_important_dates(caller_role=Role.ADMIN_PARENT))
            == 1
        )

        # 9) Independent Reject & Edit flows.
        rej = client.post(
            f"/api/v1/intelligence-hub/candidates/{reject_item.id}/reject",
            headers=admin_headers,
            json={},
        )
        assert rej.status_code == 200
        assert rej.json()["verification_status"] == "REJECTED"
        # Rejected candidate cannot be approved directly -> 409.
        rej_approve = client.post(
            f"/api/v1/intelligence-hub/candidates/{reject_item.id}/approve",
            headers=admin_headers,
            json={"convert_to": "CALENDAR"},
        )
        assert rej_approve.status_code == 409

        edited = client.patch(
            f"/api/v1/intelligence-hub/items/{edit_item.id}",
            headers=admin_headers,
            json={
                "title": "Math Worksheet Final",
                "event_date_local": "2026-12-31",
                "deadline_local": "2026-12-31",
                "priority": "HIGH",
            },
        )
        assert edited.status_code == 200
        assert edited.json()["title"] == "Math Worksheet Final"
        assert edited.json()["deadline_local"] == "2026-12-31"

    # 10) Backend restart persistence check.
    app_restarted = create_app(settings)
    with TestClient(app_restarted) as client2:
        headers2 = _login(client2, "parent", "DevPassword123!")
        hub2 = client2.get("/api/v1/intelligence-hub/overview", headers=headers2).json()
        hh2 = client2.get("/api/v1/household/overview", headers=headers2).json()
        assert any(
            d["title"] == "HOMEGUARD TEST 003 — Deadline" and d["full_date_local"] == "2026-12-28"
            for d in hh2["important_dates"]
        )
        assert any(
            t["title"] == "HOMEGUARD TEST 003 — Deadline" and t["confirmed"] is True
            for t in hub2["coming_up"]
        )
        assert any(
            d["title"] == "HOMEGUARD TEST 003 — Deadline" and d["confirmed"] is True
            for d in hub2["deadlines"]
        )
        # Rejected item stays excluded from calendar, timeline, and deadlines after restart.
        assert all(i["id"] != reject_item.id for i in hub2["deadlines"])
        assert all(i["id"] != reject_item.id for i in hub2["coming_up"])

    assert "RAW_SECRET_TEST003" not in capsys.readouterr().err

