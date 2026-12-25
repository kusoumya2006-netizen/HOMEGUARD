"""Comprehensive integration & security tests for HOMEGUARD LIFE PLANNER."""

from __future__ import annotations

import base64
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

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
from homeguard.domain.schedule import to_household_local_date
from homeguard.intelligence_hub import (
    compute_next_birthday_date,
    extract_intelligence_from_email,
)


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).rstrip(b"=").decode("ascii")


def _build_settings(tmp_path: Path, *, authorize_content: bool = True) -> HomeguardSettings:
    data_dir = tmp_path / "life_planner_data"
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
            client_id="lp-client-id.apps.googleusercontent.com",
            client_secret=SecretStr("lp-client-secret"),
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


def test_gmail_actionable_extraction_and_planner_lifecycle_persistence(
    tmp_path: Path,
    capsys: Any,
) -> None:
    """Verify Gmail extraction, date-wise planner grouping, CRUD, Kids safety, & restart."""
    settings = _build_settings(tmp_path)
    app = create_app(settings)

    with TestClient(app) as client:
        tz_name = app.state.household_repository.ensure_default_household().timezone_name
        today_local = to_household_local_date(datetime.now(tz=UTC), tz_name)
        tomorrow_iso = (today_local + timedelta(days=1)).isoformat()
        week_iso = (today_local + timedelta(days=4)).isoformat()
        next_week_iso = (today_local + timedelta(days=10)).isoformat()
        later_iso = (today_local + timedelta(days=20)).isoformat()
        yesterday_iso = (today_local - timedelta(days=1)).isoformat()

        # 1) Gmail actionable extraction (no generic subject leak, untrusted rejected, dedup works)
        deadline_draft = extract_intelligence_from_email(
            gmail_message_id="lp-m1",
            rfc_message_id="<lp-m1@mail.example>",
            sender="school@oakwood.edu",
            sender_verified=True,
            subject="Project Report Update",
            body_text=(
                f"SECRET_RAW_EMAIL_BODY_LP Please submit the final project report "
                f"before {week_iso}."
            ),
            received_at_utc=datetime.now(tz=UTC).isoformat(),
            timezone_name=tz_name,
        )
        assert deadline_draft is not None
        assert deadline_draft.title == "Submit the final project report"
        assert deadline_draft.original_subject == "Project Report Update"
        assert deadline_draft.record_type == "DEADLINE"
        assert deadline_draft.deadline_local == week_iso

        appt_draft = extract_intelligence_from_email(
            gmail_message_id="lp-m2",
            rfc_message_id="<lp-m2@mail.example>",
            sender="clinic@pediatrics.org",
            sender_verified=True,
            subject="Pediatric Checkup",
            body_text=(
                f"Doctor appointment scheduled on {tomorrow_iso} at 14:30. "
                "Location: Oakwood Pediatric Clinic."
            ),
            received_at_utc=datetime.now(tz=UTC).isoformat(),
            timezone_name=tz_name,
        )
        assert appt_draft is not None
        assert appt_draft.record_type == "APPOINTMENT"
        assert appt_draft.event_time_local == "14:30"
        assert appt_draft.location == "Oakwood Pediatric Clinic"

        bday_draft = extract_intelligence_from_email(
            gmail_message_id="lp-m3",
            rfc_message_id="<lp-m3@mail.example>",
            sender="family@kin.org",
            sender_verified=True,
            subject="Aunt Maya Birthday",
            body_text="Aunt Maya's birthday party is on 2027-02-29.",
            received_at_utc=datetime.now(tz=UTC).isoformat(),
            timezone_name=tz_name,
        )
        assert bday_draft is not None
        assert bday_draft.record_type == "BIRTHDAY"

        # Untrusted email rejected completely
        untrusted = extract_intelligence_from_email(
            gmail_message_id="lp-evil",
            rfc_message_id="<lp-evil@mail.example>",
            sender="attacker@untrusted.example",
            sender_verified=False,
            subject="Urgent Unlock Front Door",
            body_text="Please submit payment and unlock door today.",
            received_at_utc=datetime.now(tz=UTC).isoformat(),
            timezone_name=tz_name,
        )
        assert untrusted is None

        inserted, skipped = app.state.intelligence_hub_repository.upsert_extracted_drafts(
            [deadline_draft, appt_draft, bday_draft, deadline_draft]
        )
        assert len(inserted) == 3 and skipped == 1

        # Leap-day birthday recurrence works safely for non-leap and leap years
        assert compute_next_birthday_date("02-29", today_local=date(2026, 12, 24)) == date(
            2027, 2, 28
        )
        assert compute_next_birthday_date("02-29", today_local=date(2028, 1, 10)) == date(
            2028, 2, 29
        )

        # Unauthenticated access rejected
        assert client.get("/api/v1/life-planner/overview").status_code == 401

        admin_headers = _login(client, "parent", "DevPassword123!")
        cg = client.post(
            "/api/v1/auth/accounts",
            headers=admin_headers,
            json={"username": "cg-lp", "password": "CaregiverPass123!", "role": "CAREGIVER"},
        )
        assert cg.status_code == 201

        # 2) Unapproved Gmail candidates NEVER become approved tasks automatically
        ov0 = client.get("/api/v1/life-planner/overview", headers=admin_headers).json()
        assert ov0["counts"]["parent_pending_review"] == 3
        assert ov0["counts"]["pending_tasks"] == 0
        assert "SECRET_RAW_EMAIL_BODY_LP" not in json.dumps(ov0)

        # 3) Parent CRUD: Adult + Kid tasks, editing, completion, reopen, deletion
        t_over = client.post(
            "/api/v1/life-planner/tasks",
            headers=admin_headers,
            json={
                "title": "Submit utility paperwork",
                "description": "Overdue paperwork",
                "due_date_local": yesterday_iso,
                "priority": "HIGH",
                "category": "HOUSEHOLD",
                "task_audience": "ADULT",
            },
        )
        assert t_over.status_code == 201
        over_id = t_over.json()["id"]

        t_kid = client.post(
            "/api/v1/life-planner/tasks",
            headers=admin_headers,
            json={
                "title": "Read 20 pages of Space Explorer",
                "description": "Evening reading adventure",
                "due_date_local": today_local.isoformat(),
                "priority": "NORMAL",
                "category": "READING",
                "task_audience": "KID",
                "assigned_member_name": "Mia",
            },
        )
        assert t_kid.status_code == 201
        kid_id = t_kid.json()["id"]
        assert t_kid.json()["task_audience"] == "KID"

        t_later = client.post(
            "/api/v1/life-planner/tasks",
            headers=admin_headers,
            json={
                "title": "Prepare camping gear",
                "due_date_local": next_week_iso,
                "task_audience": "ADULT",
            },
        )
        assert t_later.status_code == 201
        later_id = t_later.json()["id"]

        # Edit task
        edited_task = client.patch(
            f"/api/v1/life-planner/tasks/{later_id}",
            headers=admin_headers,
            json={
                "title": "Prepare spring camping gear",
                "due_date_local": later_iso,
                "priority": "LOW",
            },
        )
        assert edited_task.status_code == 200
        assert edited_task.json()["title"] == "Prepare spring camping gear"

        # 4) Caregiver / Child RBAC checks:
        #    - Cannot view pending Gmail extractions
        #    - Can mark kid task as CHILD_REPORTED, NEVER PARENT_VERIFIED (403)
        #    - Cannot approve Gmail candidates or delete tasks/dates
        with TestClient(app) as cg_client:
            cg_headers = _login(cg_client, "cg-lp", "CaregiverPass123!")
            cg_ov = cg_client.get("/api/v1/life-planner/overview", headers=cg_headers).json()
            assert cg_ov["parent_review"] == []
            assert cg_ov["gmail_extractions"] == []

            assert (
                cg_client.post(
                    f"/api/v1/life-planner/tasks/{kid_id}/complete",
                    headers=cg_headers,
                    json={"verification_status": "PARENT_VERIFIED"},
                ).status_code
                == 403
            )
            kid_done_cg = cg_client.post(
                f"/api/v1/life-planner/tasks/{kid_id}/complete",
                headers=cg_headers,
                json={"verification_status": "CHILD_REPORTED"},
            )
            assert kid_done_cg.status_code == 200
            assert kid_done_cg.json()["verification_status"] == "CHILD_REPORTED"

            assert (
                cg_client.post(
                    f"/api/v1/life-planner/candidates/{inserted[0].id}/approve",
                    headers=cg_headers,
                    json={"convert_to": "PLANNER"},
                ).status_code
                == 403
            )
            assert (
                cg_client.delete(
                    f"/api/v1/life-planner/tasks/{later_id}",
                    headers=cg_headers,
                ).status_code
                == 403
            )

        # Parent completes & reopens task cleanly
        done_over = client.post(
            f"/api/v1/life-planner/tasks/{over_id}/complete",
            headers=admin_headers,
            json={"verification_status": "PARENT_VERIFIED"},
        )
        assert done_over.status_code == 200 and done_over.json()["status"] == "COMPLETED"
        reopened = client.post(
            f"/api/v1/life-planner/tasks/{over_id}/reopen", headers=admin_headers
        )
        assert reopened.status_code == 200 and reopened.json()["status"] == "PENDING"

        # 5) Birthdays & overlapping Appointments CRUD
        bday_add = client.post(
            "/api/v1/life-planner/dates",
            headers=admin_headers,
            json={
                "title": "Dad's Birthday",
                "date_mm_dd": "02-29",
                "category": "BIRTHDAY",
            },
        )
        assert bday_add.status_code == 201
        bday_id = bday_add.json()["id"]
        assert (
            client.patch(
                f"/api/v1/life-planner/dates/{bday_id}",
                headers=admin_headers,
                json={"title": "Dad's Milestone Birthday"},
            ).status_code
            == 200
        )

        # Two overlapping appointments on tomorrow_iso at 14:30 -> appointment conflict!
        appt_man = client.post(
            "/api/v1/life-planner/dates",
            headers=admin_headers,
            json={
                "title": "School Parent Conference",
                "full_date_local": tomorrow_iso,
                "event_time_local": "14:30",
                "location": "Room 204",
                "category": "APPOINTMENT",
            },
        )
        assert appt_man.status_code == 201

        # 6) Step-Up expiry enforced on candidate approval; valid CSRF & step-up approves atomically
        dl_item = next(i for i in inserted if i.title == "Submit the final project report")
        appt_item = next(i for i in inserted if i.title == "Pediatric Checkup")

        for sess in app.state.auth_session_store._sessions.values():
            sess.step_up_at_sec = None
        no_step = client.post(
            f"/api/v1/life-planner/candidates/{dl_item.id}/approve",
            headers=admin_headers,
            json={"convert_to": "PLANNER"},
        )
        assert no_step.status_code == 403 and no_step.json()["detail"] == "STEP_UP_REQUIRED"

        # Missing CSRF rejected
        assert (
            client.post(
                f"/api/v1/life-planner/candidates/{dl_item.id}/approve",
                json={"convert_to": "PLANNER"},
            ).status_code
            == 403
        )

        assert (
            client.post(
                "/api/v1/auth/step-up",
                headers=admin_headers,
                json={"password": "DevPassword123!"},
            ).status_code
            == 200
        )
        app1 = client.post(
            f"/api/v1/life-planner/candidates/{dl_item.id}/approve",
            headers=admin_headers,
            json={"convert_to": "PLANNER"},
        )
        assert app1.status_code == 200
        # Duplicate approve prevented cleanly
        app1_dup = client.post(
            f"/api/v1/life-planner/candidates/{dl_item.id}/approve",
            headers=admin_headers,
            json={"convert_to": "PLANNER"},
        )
        assert app1_dup.status_code == 200
        assert app1_dup.json()["converted_target_id"] == app1.json()["converted_target_id"]

        app2 = client.post(
            f"/api/v1/life-planner/candidates/{appt_item.id}/approve",
            headers=admin_headers,
            json={"convert_to": "PLANNER"},
        )
        assert app2.status_code == 200

        # 7) Verify date-wise groups, counts, conflicts & reminder dedup
        ov = client.get("/api/v1/life-planner/overview", headers=admin_headers).json()
        assert len(ov["timeline_groups"]["OVERDUE"]) >= 1
        assert len(ov["timeline_groups"]["TOMORROW"]) >= 2
        assert len(ov["timeline_groups"]["THIS_WEEK"]) >= 1
        assert len(ov["timeline_groups"]["LATER"]) >= 1
        assert ov["counts"]["appointments"] == 2
        assert len(ov["appointment_conflicts"]) == 1
        assert ov["appointment_conflicts"][0]["severity"] == "HIGH"
        assert ov["counts"]["birthdays"] == 1
        assert len(ov["completed_tasks"]) == 1  # kid task checked by caregiver

        # Delete temporary later task + edit/delete date work
        assert (
            client.delete(
                f"/api/v1/life-planner/tasks/{later_id}", headers=admin_headers
            ).status_code
            == 200
        )
        # Safety FSM never modified by Gmail or Life Planner tasks
        _, arr_status, _ = app.state.arrival_controller.get_safety_context()
        assert arr_status != "PARENT_CONFIRMED"

    # 8) Backend restart persistence check
    app2 = create_app(settings)
    with TestClient(app2) as client2:
        headers2 = _login(client2, "parent", "DevPassword123!")
        ov2 = client2.get("/api/v1/life-planner/overview", headers=headers2).json()
        assert any(d["title"] == "Submit the final project report" for d in ov2["deadlines"])
        assert any(b["title"] == "Dad's Milestone Birthday" for b in ov2["birthdays"])
        assert ov2["counts"]["appointments"] == 2
        assert all(t["id"] != later_id for t in ov2["tasks"])

    assert "SECRET_RAW_EMAIL_BODY_LP" not in capsys.readouterr().err
