"""Integration tests for complete routine CRUD, historical evidence protection, & safety bounds."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from homeguard.adapters.ai import DeterministicIntentClassifier
from homeguard.app import create_app
from homeguard.config.settings import (
    AppSettings,
    CaregiverPolicySettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode, Role


def _build_settings(
    data_dir: Path,
    *,
    caregiver_enabled: bool = True,
) -> HomeguardSettings:
    return HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(
            data_dir=data_dir,
            storage_monitor_enabled=False,
        ),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent",
            dev_bootstrap_admin_password="DevPassword123!",
        ),
        caregiver_policy=CaregiverPolicySettings(
            caregiver_accounts_enabled=caregiver_enabled,
            allow_arrival_confirmation=True,
            allow_task_skip_or_verify=True,
            allow_pause_resume=True,
            allow_emergency_ack=True,
        ),
    )


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 200
    return {"X-CSRF-Token": str(resp.json()["csrf_token"])}


def test_complete_routine_crud_reorder_and_history_protection(tmp_path: Path) -> None:
    """Test create, read, edit, reorder, delete protection, RBAC, & restart persistence."""
    data_dir = tmp_path / "crud_data"
    settings = _build_settings(data_dir)
    app1 = create_app(settings)

    with TestClient(app1) as client:
        admin_headers = _login(client, "parent", "DevPassword123!")

        # Create a caregiver account to verify RBAC denies routine mutations.
        cg_resp = client.post(
            "/api/v1/auth/accounts",
            headers=admin_headers,
            json={
                "username": "caregiver1",
                "password": "CaregiverPass123!",
                "role": Role.CAREGIVER.value,
                "enable_totp": False,
            },
        )
        assert cg_resp.status_code == 201

        # 1. Read default routine steps.
        init_routines = client.get("/api/v1/routines", headers=admin_headers)
        assert init_routines.status_code == 200
        init_steps = init_routines.json()[0]["steps"]
        assert len(init_steps) == 3

        # 2. Duplicate step_order on a different step_id returns 409 STEP_ORDER_CONFLICT.
        dup_order = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers=admin_headers,
            json={
                "step_id": "step-order-dup",
                "step_order": 1,
                "title": "Duplicate order",
                "prompt_template": "Should fail.",
                "verification_mode": "PARENT_VERIFIED",
            },
        )
        assert dup_order.status_code == 409

        # 3. Create 4th unexecuted step + 5th unexecuted step.
        add4 = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers=admin_headers,
            json={
                "step_id": "step-custom-4",
                "step_order": 4,
                "title": "Put shoes away",
                "prompt_template": "Put your shoes on the rack.",
                "verification_mode": "CHILD_REPORTED",
            },
        )
        assert add4.status_code == 200
        add5 = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers=admin_headers,
            json={
                "step_id": "step-custom-5",
                "step_order": 5,
                "title": "Hang coat",
                "prompt_template": "Hang your coat on the hook.",
                "verification_mode": "PARENT_VERIFIED",
            },
        )
        assert add5.status_code == 200

        # 4. Edit step-custom-4.
        edit4 = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers=admin_headers,
            json={
                "step_id": "step-custom-4",
                "step_order": 4,
                "title": "Put shoes in cubby",
                "prompt_template": "Put your shoes neatly in your cubby.",
                "verification_mode": "PARENT_VERIFIED",
            },
        )
        assert edit4.status_code == 200
        assert edit4.json()["title"] == "Put shoes in cubby"

        # 5. Reorder steps cleanly; invalid reorder rejected with 422.
        bad_reorder = client.post(
            "/api/v1/routines/routine-demo-arrival/steps/reorder",
            headers=admin_headers,
            json={"step_ids": ["step-custom-4"]},
        )
        assert bad_reorder.status_code == 422

        new_order = [
            "step-custom-4",
            init_steps[0]["id"],
            init_steps[1]["id"],
            init_steps[2]["id"],
            "step-custom-5",
        ]
        reordered = client.post(
            "/api/v1/routines/routine-demo-arrival/steps/reorder",
            headers=admin_headers,
            json={"step_ids": new_order},
        )
        assert reordered.status_code == 200
        assert [s["id"] for s in reordered.json()["steps"]] == new_order
        assert [s["step_order"] for s in reordered.json()["steps"]] == [1, 2, 3, 4, 5]

        # 6. Execute Session #1 recording historical evidence on the first step (step-custom-4).
        door_resp = client.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "door_state": "OPEN",
                "external_event_id": "crud-open-1",
            },
        )
        assert door_resp.status_code == 200
        snap = client.get("/api/v1/sessions/active", headers=admin_headers).json()
        sid = snap["session_id"]
        assert client.post(
            f"/api/v1/sessions/{sid}/confirm-arrival",
            headers=admin_headers,
            json={},
        ).status_code == 200
        assert client.post(
            f"/api/v1/sessions/{sid}/steps/step-custom-4/override",
            headers=admin_headers,
            json={"verification_status": "PARENT_VERIFIED", "reason": "verified"},
        ).status_code == 200

        # Attempt deleting step-custom-4 MUST fail with 409 preserving evidence.
        del_protected = client.delete(
            "/api/v1/routines/routine-demo-arrival/steps/step-custom-4",
            headers=admin_headers,
        )
        assert del_protected.status_code == 409
        assert "historical" in del_protected.json()["detail"].lower()

        # Deleting unreferenced step-custom-5 succeeds and compacts ordering cleanly.
        del_ok = client.delete(
            "/api/v1/routines/routine-demo-arrival/steps/step-custom-5",
            headers=admin_headers,
        )
        assert del_ok.status_code == 200
        assert [s["id"] for s in del_ok.json()["steps"]] == new_order[:-1]
        assert [s["step_order"] for s in del_ok.json()["steps"]] == [1, 2, 3, 4]

        # Audit log records ROUTINE_STEP_UPSERT, ROUTINE_STEPS_REORDERED, DENIED, DELETED.
        logs = client.get("/api/v1/audit-logs?limit=100", headers=admin_headers).json()
        actions = {(r["action"], r["outcome"]) for r in logs}
        assert ("ROUTINE_STEP_UPSERT", "OK") in actions
        assert ("ROUTINE_STEPS_REORDERED", "OK") in actions
        assert ("ROUTINE_STEP_DELETE", "DENIED") in actions
        assert ("ROUTINE_STEP_DELETED", "OK") in actions

        # Caregiver cannot delete or reorder routine steps even when caregiver policy enabled.
        with TestClient(app1) as cg_client:
            cg_headers = _login(cg_client, "caregiver1", "CaregiverPass123!")
            assert cg_client.post(
                "/api/v1/routines/routine-demo-arrival/steps/reorder",
                headers=cg_headers,
                json={"step_ids": new_order[:-1]},
            ).status_code == 403
            assert cg_client.delete(
                f"/api/v1/routines/routine-demo-arrival/steps/{init_steps[0]['id']}",
                headers=cg_headers,
            ).status_code == 403

    # Verify persistence after full backend restart.
    app2 = create_app(settings)
    with TestClient(app2) as client2:
        headers2 = _login(client2, "parent", "DevPassword123!")
        after_routines = client2.get("/api/v1/routines", headers=headers2).json()
        assert [s["id"] for s in after_routines[0]["steps"]] == new_order[:-1]
        after_snap = client2.get("/api/v1/sessions/active", headers=headers2).json()
        verified = [s for s in after_snap["steps"] if s["step_id"] == "step-custom-4"]
        assert len(verified) == 1
        assert verified[0]["verification_status"] == "PARENT_VERIFIED"


@pytest.mark.parametrize(
    "utterance",
    ["Yes, I finished washing my hands completely", "secret child banana phrase"],
)
def test_safety_privacy_and_llm_isolation_boundaries(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    utterance: str,
) -> None:
    """Verify voice/LLM cannot verify sensors, door open never verifies identity, & zero leaks."""
    app = create_app(_build_settings(tmp_path / "safety_data"))

    with TestClient(app) as client:
        # 1. Unauthenticated parent endpoints fail closed with 401.
        assert client.get("/api/v1/routines").status_code == 401

        # 2. Door open does NOT establish identity.
        door_open = client.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "door_state": "OPEN",
                "external_event_id": "safety-open-1",
            },
        )
        assert door_open.status_code == 200
        dev_status = client.get("/dev/simulator/session/status").json()
        assert dev_status["arrival_status"] == "DOOR_OPEN_DETECTED"
        assert dev_status["identity_verified"] is False

        # 3. Deterministic/AI fallback only interprets intent; cannot verify physical tasks.
        classifier = DeterministicIntentClassifier()
        ai_res = classifier.classify_intent("Wash your hands", utterance)
        assert not hasattr(ai_res, "verification_status")

        # 4. Physical long-press emergency bypasses LLM & locks EMERGENCY_ACTIVE cleanly.
        assert client.post("/dev/simulator/arrival/confirm-child", json={}).status_code == 200
        admin_headers = _login(client, "parent", "DevPassword123!")
        snap = client.get("/api/v1/sessions/active", headers=admin_headers).json()
        sid = snap["session_id"]
        assert client.post(
            f"/api/v1/sessions/{sid}/confirm-arrival",
            headers=admin_headers,
            json={},
        ).status_code == 200

        v_turn = client.post(
            "/dev/simulator/voice/turn",
            json={"utterance": utterance},
        )
        assert v_turn.status_code == 200
        v_data = v_turn.json()
        if "yes" in utterance.lower():
            assert v_data["verification_status"] == "CHILD_REPORTED"
        else:
            assert v_data["verification_status"] is None
        assert v_data["verification_status"] not in ("SENSOR_VERIFIED", "PARENT_VERIFIED")

        # Trigger physical button long-press emergency simulator endpoint.
        emg_resp = client.post(
            "/dev/simulator/safety/emergency",
            json={"hold_duration_ms": 3200},
        )
        assert emg_resp.status_code == 200
        assert emg_resp.json()["active"] is True
        assert emg_resp.json()["fsm_state"] == "EMERGENCY_ACTIVE"

    captured_err = capsys.readouterr().err
    assert utterance not in captured_err
    for line in captured_err.splitlines():
        if line.strip().startswith("{"):
            serialized_lower = json.dumps(json.loads(line)).lower()
            assert "transcript" not in serialized_lower or "zero" in serialized_lower


def test_routine_step_request_bounds_match_db_constraints(tmp_path: Path) -> None:
    """Ensure API validation aligns with TASK_STEPS SQLCipher CHECK bounds."""
    settings = _build_settings(tmp_path / "bounds_data")
    app = create_app(settings)
    with TestClient(app) as client:
        headers = _login(client, "parent", "DevPassword123!")

        too_fast_interval = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers=headers,
            json={
                "step_id": "step-custom-bounds-1",
                "step_order": 4,
                "title": "Check jacket",
                "prompt_template": "Did you check your jacket?",
                "verification_mode": "CHILD_REPORTED",
                "reminder_interval_sec": 30,
                "max_reminders": 3,
            },
        )
        assert too_fast_interval.status_code == 422

        zero_reminders = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers=headers,
            json={
                "step_id": "step-custom-bounds-2",
                "step_order": 4,
                "title": "Check jacket",
                "prompt_template": "Did you check your jacket?",
                "verification_mode": "CHILD_REPORTED",
                "reminder_interval_sec": 60,
                "max_reminders": 0,
            },
        )
        assert zero_reminders.status_code == 422

        valid_boundary = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers=headers,
            json={
                "step_id": "step-custom-bounds-3",
                "step_order": 4,
                "title": "Check jacket",
                "prompt_template": "Did you check your jacket?",
                "verification_mode": "CHILD_REPORTED",
                "reminder_interval_sec": 60,
                "max_reminders": 1,
            },
        )
        assert valid_boundary.status_code == 200
        assert valid_boundary.json()["id"] == "step-custom-bounds-3"
