"""Tests for Contextual Intelligence Engine, correlation, policies, and orchestration."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from homeguard.app import create_app
from homeguard.config.settings import (
    AppSettings,
    CaregiverPolicySettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
    TaskDefaultsSettings,
)
from homeguard.domain.enums import (
    EnvironmentMode,
    FsmState,
    Role,
    VerificationStatus,
)
from homeguard.intelligence import ContextualIntelligenceEngine
from homeguard.intelligence.models import HouseholdSignalInput
from homeguard.persistence import open_encrypted_connection
from homeguard.persistence.keys import create_persistent_dev_key_provider
from homeguard.tasks.verification import PhysicalSensorEvent


def _make_settings(
    tmp_path: Path,
    *,
    caregiver_enabled: bool = True,
) -> HomeguardSettings:
    return HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "intel_data",
            storage_monitor_enabled=False,
        ),
        tasks=TaskDefaultsSettings(
            demo_routine_steps=(
                "Put backpack away",
                "Wash hands",
                "Drink water",
            ),
        ),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent",
            dev_bootstrap_admin_password="ParentStrongPass99!",
        ),
        caregiver_policy=CaregiverPolicySettings(
            caregiver_accounts_enabled=caregiver_enabled,
            allow_arrival_confirmation=True,
            allow_task_skip_or_verify=True,
            allow_pause_resume=True,
            allow_emergency_ack=True,
        ),
    )


def _login(
    client: TestClient,
    *,
    username: str = "parent",
    password: str = "ParentStrongPass99!",
) -> tuple[str, dict[str, str]]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 200, resp.text
    csrf = resp.json()["csrf_token"]
    return csrf, {"X-CSRF-Token": csrf}


def test_scenario_a_c_e_h_arrival_policy_dependency_and_parent_intervention(
    tmp_path: Path,
) -> None:
    """Scenarios A, C, E, H: Arrival -> policy confirm gate -> prerequisite -> intervention."""
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    with TestClient(app) as client:
        _, headers = _login(client)
        # Step-up so parent can update policies & step rules
        su = client.post(
            "/api/v1/auth/step-up",
            headers=headers,
            json={"password": "ParentStrongPass99!"},
        )
        assert su.status_code == 200

        # Auto-unlock MUST be strictly forbidden (HTTP 422)
        bad_pol = client.put(
            "/api/v1/intelligence/policies",
            headers=headers,
            json={"allow_automatic_unlock": True},
        )
        assert bad_pol.status_code == 422

        # Scenario C setup: enable parent confirmation gate before routine tasks advance
        pol_res = client.put(
            "/api/v1/intelligence/policies",
            headers=headers,
            json={
                "require_parent_confirm_for_routine": True,
                "auto_start_routine_on_confirmed_arrival": True,
            },
        )
        assert pol_res.status_code == 200
        assert pol_res.json()["policy"]["require_parent_confirm_for_routine"] is True
        assert pol_res.json()["policy"]["allow_automatic_unlock"] is False

        # Configure prerequisite: step 2 depends on step 1
        routines = client.get("/api/v1/routines").json()
        steps = routines[0]["steps"]
        step1_id = steps[0]["id"]
        step2_id = steps[1]["id"]
        step3_id = steps[2]["id"]

        # Self/cyclic dependency must be rejected
        cyc1 = client.put(
            f"/api/v1/intelligence/steps/{step1_id}/rule",
            headers=headers,
            json={
                "depends_on_step_id": step1_id,
                "requires_parent_confirmation": False,
                "overdue_after_sec": 600,
                "condition_type": "PREREQUISITE_COMPLETED",
            },
        )
        assert cyc1.status_code == 422

        rule_res = client.put(
            f"/api/v1/intelligence/steps/{step2_id}/rule",
            headers=headers,
            json={
                "depends_on_step_id": step1_id,
                "requires_parent_confirmation": True,
                "overdue_after_sec": 600,
                "condition_type": "PREREQUISITE_COMPLETED",
            },
        )
        assert rule_res.status_code == 200

        # Multi-hop cycle (step1 -> step2 -> step1) must also be rejected
        cyc2 = client.put(
            f"/api/v1/intelligence/steps/{step1_id}/rule",
            headers=headers,
            json={
                "depends_on_step_id": step2_id,
                "requires_parent_confirmation": False,
                "overdue_after_sec": 600,
                "condition_type": "PREREQUISITE_COMPLETED",
            },
        )
        assert cyc2.status_code == 422

        # Trigger door open -> arrival session starts (DOOR_OPEN_DETECTED)
        d1 = client.post(
            "/dev/simulator/door/event",
            json={"event_type": "DOOR_OPENED", "external_event_id": "intel-door-1"},
        )
        assert d1.status_code == 200
        # Child checks in -> CHILD_SELF_CONFIRMED (identity stays unverified)
        c1 = client.post("/dev/simulator/arrival/confirm-child", json={})
        assert c1.status_code == 200
        session_id = c1.json()["session_id"]
        assert c1.json()["identity_verified"] is False

        # Intelligence engine detects UNCONFIRMED_ARRIVAL, ROUTINE_PENDING_PARENT_CONFIRMATION,
        # and creates PENDING_APPROVAL orchestrated action REQUEST_PARENT_CONFIRMATION
        ctx1 = client.get("/api/v1/intelligence/context").json()
        exc_codes = {ex["code"] for ex in ctx1["open_exceptions"]}
        assert "UNCONFIRMED_ARRIVAL" in exc_codes
        assert "TASK_BLOCKED" in exc_codes
        conflict_codes = {cf["code"] for cf in ctx1["correlation"]["conflicts"]}
        assert "ROUTINE_PENDING_PARENT_CONFIRMATION" in conflict_codes

        pending_actions = [
            a
            for a in ctx1["recent_actions"]
            if a["action_type"] == "REQUEST_PARENT_CONFIRMATION"
            and a["status"] == "PENDING_APPROVAL"
        ]
        assert len(pending_actions) == 1
        req_action_id = pending_actions[0]["id"]

        # Scenario C guard: attempting task completion via child/simulator OR parent override BEFORE
        # parent confirms arrival MUST be blocked cleanly with HTTP 409!
        blocked_child = client.post("/dev/simulator/session/complete-task", json={})
        assert blocked_child.status_code == 409
        blocked_override = client.post(
            f"/api/v1/sessions/{session_id}/steps/{step1_id}/override",
            headers=headers,
            json={"verification_status": "PARENT_VERIFIED", "reason": "premature"},
        )
        assert blocked_override.status_code == 409

        # Scenario H: Approve arrival via orchestrated parent intervention endpoint!
        decide_res = client.post(
            f"/api/v1/intelligence/actions/{req_action_id}/decide",
            headers=headers,
            json={"decision": "APPROVE"},
        )
        assert decide_res.status_code == 200
        assert decide_res.json()["action"]["status"] == "EXECUTED"
        ctx2 = decide_res.json()["context"]
        assert "UNCONFIRMED_ARRIVAL" not in {ex["code"] for ex in ctx2["open_exceptions"]}
        assert any(
            a["action_type"] == "START_ROUTINE" and a["status"] == "EXECUTED"
            for a in ctx2["recent_actions"]
        )

        # Scenario E: Now Step 1 is unblocked, while Step 2 still depends on Step 1!
        # Trying to override Step 2 before Step 1 is satisfied must return HTTP 409
        step2_early = client.post(
            f"/api/v1/sessions/{session_id}/steps/{step2_id}/override",
            headers=headers,
            json={"verification_status": "PARENT_VERIFIED", "reason": "out_of_order"},
        )
        assert step2_early.status_code == 409

        # Complete Step 1 as CHILD_REPORTED (Scenario A/F)
        step1_done = client.post("/dev/simulator/session/complete-task", json={})
        assert step1_done.status_code == 200
        assert step1_done.json()["verification_status"] == VerificationStatus.CHILD_REPORTED.value

        # If parent marks Step 1 UNVERIFIED, Step 2 becomes blocked again!
        unver_step1 = client.post(
            f"/api/v1/sessions/{session_id}/steps/{step1_id}/override",
            headers=headers,
            json={"verification_status": "UNVERIFIED", "reason": "hands_still_dirty"},
        )
        assert unver_step1.status_code == 200
        step2_blocked_again = client.post(
            f"/api/v1/sessions/{session_id}/steps/{step2_id}/override",
            headers=headers,
            json={"verification_status": "PARENT_VERIFIED", "reason": "skip"},
        )
        assert step2_blocked_again.status_code == 409

        # Re-verify Step 1 as PARENT_VERIFIED -> now Step 2 & Step 3 complete cleanly
        assert (
            client.post(
                f"/api/v1/sessions/{session_id}/steps/{step1_id}/override",
                headers=headers,
                json={"verification_status": "PARENT_VERIFIED", "reason": "verified"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/sessions/{session_id}/steps/{step2_id}/override",
                headers=headers,
                json={"verification_status": "PARENT_VERIFIED", "reason": "verified"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/v1/sessions/{session_id}/steps/{step3_id}/override",
                headers=headers,
                json={"verification_status": "PARENT_VERIFIED", "reason": "verified"},
            ).status_code
            == 200
        )

        ctx_end = client.get("/api/v1/intelligence/context").json()
        assert ctx_end["correlation"]["active_session_id"] is None
        assert len(ctx_end["recent_decisions"]) >= 1


def test_scenario_b_and_f_conflicting_lock_and_voice_verification_provenance(
    tmp_path: Path,
) -> None:
    """Scenario B (lock unlocked + door closed) & Scenario F (voice stays CHILD_REPORTED)."""
    settings = _make_settings(tmp_path)
    app = create_app(settings)

    with TestClient(app) as client:
        _, headers = _login(client)
        su = client.post(
            "/api/v1/auth/step-up",
            headers=headers,
            json={"password": "ParentStrongPass99!"},
        )
        assert su.status_code == 200

        # Configure Step 2 as SENSOR_VERIFIED
        routines = client.get("/api/v1/routines").json()
        routine_id = routines[0]["id"]
        step2 = routines[0]["steps"][1]
        up_res = client.post(
            f"/api/v1/routines/{routine_id}/steps",
            headers=headers,
            json={
                "step_id": step2["id"],
                "step_order": step2["step_order"],
                "title": step2["title"],
                "prompt_template": step2["prompt_template"],
                "verification_mode": "SENSOR_VERIFIED",
                "sensor_id": "sink-sensor-1",
                "expected_sensor_event": "WATER_FLOW_DETECTED",
                "established_physical_fact": "Water flow observed at sink",
            },
        )
        assert up_res.status_code == 200

        # Evaluate correlation when synthetic telemetry reports lock UNLOCKED while door CLOSED
        engine: ContextualIntelligenceEngine = app.state.intelligence_engine
        signals = engine._correlator.correlate(  # noqa: SLF001
            HouseholdSignalInput(
                now_utc=datetime.now(tz=UTC),
                policy=engine.get_policy(),
                active_session=None,
                latest_session=None,
                routine_steps=(),
                step_rules={},
                step_states=(),
                reminders=(),
                latest_door_event=None,
                recent_door_events=(),
                door_telemetry={
                    "lock_state": "UNLOCKED",
                    "door_state": "CLOSED",
                    "connection_status": "connected",
                    "source": "HOME_ASSISTANT_SWITCHBOT",
                    "stale": False,
                },
                ha_connected=True,
                ha_configured=True,
                ha_mode="HOME_ASSISTANT_WEBSOCKET",
                emergency_active=False,
                help_active=False,
                help_escalated=False,
                database_ready=True,
                degraded_mode=False,
                fsm_state=FsmState.IDLE,
                arrival_status=None,
            )
        )
        assert any(c.code == "LOCK_UNLOCKED_DOOR_CLOSED" for c in signals.conflicts)
        assert signals.active_session_id is None

        # Scenario F: Start arrival and report Step 1 via voice (canary utterance must NEVER leak)
        canary = "canary-private-child-transcript-xyz91"
        assert (
            client.post(
                "/dev/simulator/door/event",
                json={"event_type": "DOOR_OPENED", "external_event_id": "voice-f-1"},
            ).status_code
            == 200
        )
        assert client.post("/dev/simulator/arrival/confirm-child", json={}).status_code == 200

        vt1 = client.post(
            "/dev/simulator/voice/turn",
            json={"utterance": f"yes I finished {canary}"},
        )
        assert vt1.status_code == 200
        assert vt1.json()["status"] == "child_reported_completed"
        assert vt1.json()["verification_status"] == VerificationStatus.CHILD_REPORTED.value

        # Step 2 is SENSOR_VERIFIED: child voice CANNOT claim SENSOR_VERIFIED!
        vt2 = client.post(
            "/dev/simulator/voice/turn",
            json={"utterance": "yes I washed my hands"},
        )
        assert vt2.status_code == 200
        assert vt2.json()["status"] == "awaiting_non_voice_verification"
        assert vt2.json()["verification_status"] is None

        # Verify canary never stored in intelligence DB tables
        ctx = client.get("/api/v1/intelligence/context").json()
        dumped = json.dumps(ctx)
        assert canary not in dumped

        # Now real PhysicalSensorEvent completes Step 2 as SENSOR_VERIFIED
        import asyncio

        eval_res, persisted = asyncio.run(
            app.state.arrival_controller.process_physical_sensor_event(
                PhysicalSensorEvent(
                    sensor_id="sink-sensor-1",
                    event_name="WATER_FLOW_DETECTED",
                    source_adapter="local-sensor-sim",
                    observed_at_utc=datetime.now(tz=UTC),
                )
            )
        )
        assert eval_res is not None
        assert persisted is not None
        assert persisted.step_state.verification_status == VerificationStatus.SENSOR_VERIFIED


def test_scenario_d_timeout_escalation_late_confirm_overdue_and_restart_recovery(
    tmp_path: Path,
) -> None:
    """Scenarios D, G, H: Timeout escalation, late confirmation conflict, & reboot safety."""
    settings = _make_settings(tmp_path)
    app1 = create_app(settings)

    with TestClient(app1) as client1:
        _, headers1 = _login(client1)
        assert (
            client1.post(
                "/api/v1/auth/step-up",
                headers=headers1,
                json={"password": "ParentStrongPass99!"},
            ).status_code
            == 200
        )
        assert (
            client1.put(
                "/api/v1/intelligence/policies",
                headers=headers1,
                json={
                    "arrival_confirm_timeout_sec": 30,
                    "routine_overdue_threshold_sec": 45,
                    "auto_escalate_unconfirmed_arrival": True,
                },
            ).status_code
            == 200
        )

        # Open door -> active ARRIVAL_CONFIRMATION session
        assert (
            client1.post(
                "/dev/simulator/door/event",
                json={"event_type": "DOOR_OPENED", "external_event_id": "timeout-door-1"},
            ).status_code
            == 200
        )
        snap = client1.get("/api/v1/sessions/active").json()
        session_id = snap["session_id"]

        # Simulate elapsed time +60s past arrival timeout directly via engine
        import asyncio

        engine1: ContextualIntelligenceEngine = app1.state.intelligence_engine
        summary_timeout = asyncio.run(
            engine1.evaluate_context(
                trigger="timer_check",
                now_utc=datetime.now(tz=UTC) + timedelta(seconds=90),
            )
        )
        assert any(ex.code == "ARRIVAL_TIMEOUT" for ex in summary_timeout.open_exceptions)
        assert any(
            act.action_type == "ESCALATE_UNCONFIRMED_ARRIVAL"
            for act in summary_timeout.recent_actions
        )

        # Dismiss expired arrival -> session ends UNCONFIRMED_DISMISSED
        assert client1.post("/dev/simulator/arrival/dismiss", json={}).status_code == 200

        # Late parent confirmation arrives AFTER timeout/dismissal -> 409 + conflict recorded
        late_res = client1.post(
            f"/api/v1/sessions/{session_id}/confirm-arrival",
            headers=headers1,
            json={},
        )
        assert late_res.status_code == 409

        ctx_after_late = client1.get("/api/v1/intelligence/context").json()
        assert any(
            "PARENT_CONFIRM_AFTER_TIMEOUT" in d["evidence"].get("conflicts", [])
            for d in ctx_after_late["recent_decisions"]
        )

        # Acknowledge/Resolve the leftover ARRIVAL_TIMEOUT exception via exception decision endpoint
        timeout_ex = next(
            (ex for ex in ctx_after_late["open_exceptions"] if ex["code"] == "ARRIVAL_TIMEOUT"),
            None,
        )
        if timeout_ex is not None:
            dec_ex = client1.post(
                f"/api/v1/intelligence/exceptions/{timeout_ex['id']}/decide",
                headers=headers1,
                json={"decision": "RESOLVED", "note": "reviewed_after_dismiss"},
            )
            assert dec_ex.status_code == 200
            assert dec_ex.json()["exception"]["status"] == "RESOLVED"

        # Start a new active arrival session & verify restart recovery preserves idempotency
        assert (
            client1.post(
                "/dev/simulator/door/cooldown",
                json={"door_id": "front_door", "active_session": False, "reset_cooldown": True},
            ).status_code
            == 200
        )
        time.sleep(0.85)
        assert (
            client1.post(
                "/dev/simulator/door/event",
                json={"event_type": "DOOR_OPENED", "external_event_id": "restart-door-2"},
            ).status_code
            == 200
        )
        assert client1.post("/dev/simulator/arrival/confirm-child", json={}).status_code == 200

        # Simulate adapter disconnect & invalid duplicate door payload handling
        sim = app1.state.door_adapter
        sim.disconnect(error_code="TEST_BLE_DROP")
        bad_ev = client1.post(
            "/dev/simulator/door/event",
            json={"event_type": "DOOR_OPENED", "door_id": "   ", "external_event_id": "bad-ev-1"},
        )
        assert bad_ev.status_code == 422

        ctx_disc = client1.get("/api/v1/intelligence/context").json()
        disc_codes = {ex["code"] for ex in ctx_disc["open_exceptions"]}
        assert "DEVICE_DISCONNECTED" in disc_codes or "ADAPTER_DISCONNECTED" in disc_codes
        assert "EVENT_PROCESSING_FAILED" in disc_codes
        before_actions_count = len(ctx_disc["recent_actions"])

    # Restart completely into app2 sharing same encrypted persistent SQLCipher data directory!
    app2 = create_app(settings)
    with TestClient(app2) as client2:
        _login(client2)
        ctx_reboot = client2.get("/api/v1/intelligence/context").json()
        assert ctx_reboot["policy"]["arrival_confirm_timeout_sec"] == 30
        assert ctx_reboot["correlation"]["active_session_id"] is not None
        # Idempotent action keys prevent duplicate REQUEST_PARENT_CONFIRMATION after reboot
        req_actions = [
            a
            for a in ctx_reboot["recent_actions"]
            if a["action_type"] == "REQUEST_PARENT_CONFIRMATION"
            and a["session_id"] == ctx_reboot["correlation"]["active_session_id"]
        ]
        assert len(req_actions) == 1
        assert len(ctx_reboot["recent_actions"]) >= before_actions_count


def test_intelligence_rbac_and_migration_v9_schema(tmp_path: Path) -> None:
    """Verify Migration v9 schema tables, unauthenticated/caregiver RBAC, & repository rules."""
    settings = _make_settings(tmp_path, caregiver_enabled=True)
    app = create_app(settings)

    with TestClient(app) as client:
        # Unauthenticated blocked
        assert client.get("/api/v1/intelligence/context").status_code == 401
        assert client.put("/api/v1/intelligence/policies", json={}).status_code == 401

        _, admin_headers = _login(client)
        assert (
            client.post(
                "/api/v1/auth/step-up",
                headers=admin_headers,
                json={"password": "ParentStrongPass99!"},
            ).status_code
            == 200
        )
        # Create caregiver account
        care_create = client.post(
            "/api/v1/auth/accounts",
            headers=admin_headers,
            json={
                "username": "caregiver-intel",
                "password": "CaregiverPass99!",
                "role": Role.CAREGIVER.value,
                "enable_totp": False,
            },
        )
        assert care_create.status_code == 201

    # Caregiver session can read context and confirm arrival, but CANNOT mutate policies/rules
    with TestClient(app) as cg_client:
        _, cg_headers = _login(
            cg_client,
            username="caregiver-intel",
            password="CaregiverPass99!",
        )
        assert cg_client.get("/api/v1/intelligence/context").status_code == 200
        assert (
            cg_client.put(
                "/api/v1/intelligence/policies",
                headers=cg_headers,
                json={"arrival_confirm_timeout_sec": 120},
            ).status_code
            == 403
        )
        assert (
            cg_client.put(
                "/api/v1/intelligence/steps/demo-step-1/rule",
                headers=cg_headers,
                json={"overdue_after_sec": 120},
            ).status_code
            == 403
        )

    # Directly verify Migration v9 tables & DB check constraint on allow_automatic_unlock=0
    db_path = (tmp_path / "intel_data") / "homeguard.db"
    kp = create_persistent_dev_key_provider(
        environment=EnvironmentMode.DEVELOPMENT,
        state_dir=(tmp_path / "intel_data") / "state",
    )
    conn = open_encrypted_connection(db_path, kp.get_primary_dek())
    try:
        tables = {
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table';"
            ).fetchall()
        }
        assert {
            "HOUSEHOLD_POLICIES",
            "TASK_STEP_RULES",
            "INTELLIGENCE_DECISIONS",
            "HOUSEHOLD_EXCEPTIONS",
            "ORCHESTRATED_ACTIONS",
        }.issubset(tables)
        ver = conn.execute("SELECT MAX(version) FROM SCHEMA_MIGRATIONS;").fetchone()
        assert ver is not None and int(ver[0]) >= 9
    finally:
        conn.close()
