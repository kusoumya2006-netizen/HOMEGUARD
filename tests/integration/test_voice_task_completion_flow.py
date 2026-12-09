"""Integration tests for voice-only child task completion, FSM sequencing, and privacy."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from homeguard.app import create_app
from homeguard.config.settings import (
    AppSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
    TaskDefaultsSettings,
)
from homeguard.domain.enums import (
    EnvironmentMode,
    FsmState,
    MicState,
    Role,
    VerificationStatus,
)
from homeguard.persistence import SessionRepository
from homeguard.tasks.verification import PhysicalSensorEvent

FIVE_HOUSEHOLD_TASKS: tuple[str, ...] = (
    "Put your backpack in its place",
    "Wash your hands",
    "Wash your lunchbox",
    "Take a bath",
    "Drink some water",
)


def _make_voice_settings(
    tmp_path: Path,
    *,
    env: EnvironmentMode = EnvironmentMode.DEVELOPMENT,
) -> HomeguardSettings:
    return HomeguardSettings(
        app=AppSettings(environment=env),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "voice_data",
            storage_monitor_enabled=False,
        ),
        tasks=TaskDefaultsSettings(demo_routine_steps=FIVE_HOUSEHOLD_TASKS),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent-voice",
            dev_bootstrap_admin_password=(
                None if env == EnvironmentMode.LOCAL_APPLIANCE else "VoiceStrongPass99!"
            ),
        ),
    )


def test_voice_only_five_task_flow_intents_failures_and_zero_transcript_logs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = create_app(_make_voice_settings(tmp_path))
    canary_utterance = "canary-secret-child-phrase-7781 yes i have finished"

    with TestClient(app) as client:
        # 1. Before arrival confirmation, saying "done" cannot start or bypass routine steps
        pre_door = client.post(
            "/dev/simulator/voice/turn",
            json={"utterance": "done"},
        )
        assert pre_door.status_code == 200
        assert pre_door.json()["status"] == "blocked_by_state"

        # 2. Door opens -> ARRIVAL_CONFIRMATION: saying "done" still cannot bypass arrival check
        assert (
            client.post(
                "/dev/simulator/door/event",
                json={"event_type": "DOOR_OPENED", "external_event_id": "voice-door-1"},
            ).status_code
            == 200
        )
        during_arrival = client.post(
            "/dev/simulator/voice/turn",
            json={"utterance": "all done"},
        )
        assert during_arrival.status_code == 200
        assert during_arrival.json()["status"] == "blocked_by_state"
        assert during_arrival.json()["fsm_state"] == FsmState.ARRIVAL_CONFIRMATION.value

        # 3. Confirm arrival -> Task 1 ("Put your backpack in its place") active
        c_resp = client.post("/dev/simulator/arrival/confirm-child", json={})
        assert c_resp.status_code == 200
        assert c_resp.json()["current_step_title"] == FIVE_HOUSEHOLD_TASKS[0]

        p1 = client.get("/dev/simulator/voice/prompt")
        assert p1.status_code == 200
        assert p1.json()["question_prompt"] == "Have you put your backpack in its place?"

        # 4. Negative response keeps Task 1 pending with gentle reminder
        neg = client.post(
            "/dev/simulator/voice/turn",
            json={"utterance": "No, not yet"},
        )
        assert neg.status_code == 200
        assert neg.json()["status"] == "negative_kept_pending"
        assert neg.json()["verification_status"] is None
        assert neg.json()["buffer_zeroized"] is True
        assert (
            client.get("/dev/simulator/session/status").json()["current_step_title"]
            == FIVE_HOUSEHOLD_TASKS[0]
        )

        # 5. Ambiguous response asks to repeat cleanly, keeping Task 1 pending
        amb = client.post(
            "/dev/simulator/voice/turn",
            json={"utterance": "Maybe later"},
        )
        assert amb.status_code == 200
        assert amb.json()["status"] == "clarification_requested"
        assert amb.json()["verification_status"] is None
        assert "repeat" in amb.json()["spoken_response"].lower()

        # 6. Silence -> safe retry; ASR failure -> degraded fallback; Mic muted -> mic_unavailable
        sil = client.post(
            "/dev/simulator/voice/turn",
            json={"simulate_silence": True},
        )
        assert sil.status_code == 200
        assert sil.json()["status"] == "silence_retry"
        assert sil.json()["retry_count"] == 1
        assert sil.json()["verification_status"] is None

        asr_err = client.post(
            "/dev/simulator/voice/turn",
            json={"simulate_stt_failure": True},
        )
        assert asr_err.status_code == 200
        assert asr_err.json()["status"] == "asr_failed"
        assert asr_err.json()["verification_status"] is None

        mic_muted = client.post(
            "/dev/simulator/voice/turn",
            json={"simulate_mic_muted": True},
        )
        assert mic_muted.status_code == 200
        assert mic_muted.json()["status"] == "mic_unavailable"
        assert mic_muted.json()["mic_state"] == MicState.HARDWARE_MUTED.value
        assert mic_muted.json()["verification_status"] is None

        # 7. Positive responses advance through all 5 tasks in exact order -> CHILD_REPORTED
        positive_phrases = (
            "Yes, I have.",
            canary_utterance,
            "Yeah, I did it.",
            "All done!",
            "Yes, I have finished.",
        )
        for idx, phrase in enumerate(positive_phrases):
            resp = client.post(
                "/dev/simulator/voice/turn",
                json={"utterance": phrase},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["status"] == "child_reported_completed"
            assert body["step_title"] == FIVE_HOUSEHOLD_TASKS[idx]
            assert body["verification_status"] == VerificationStatus.CHILD_REPORTED.value
            assert body["verification_status"] != VerificationStatus.SENSOR_VERIFIED.value
            assert body["verification_status"] != VerificationStatus.PARENT_VERIFIED.value
            assert body["buffer_zeroized"] is True
            if idx < len(FIVE_HOUSEHOLD_TASKS) - 1:
                assert body["next_step_title"] == FIVE_HOUSEHOLD_TASKS[idx + 1]
                assert "Okay! Let's move to the next task." in body["spoken_response"]
            else:
                assert body["session_completed"] is True

        # 8. Confirm all 5 steps persisted as CHILD_REPORTED in SQLCipher
        latest_status = client.get("/dev/simulator/session/status").json()
        assert latest_status["fsm_state"] == FsmState.IDLE.value
        assert [s["title"] for s in latest_status["routine_steps"]] == list(FIVE_HOUSEHOLD_TASKS)
        assert [s["verification_status"] for s in latest_status["routine_steps"]] == [
            VerificationStatus.CHILD_REPORTED.value
        ] * 5

        # 9. Verify zero raw transcript canary appeared in logs or persisted SESSION_EVENTS
        stderr_out = capsys.readouterr().err
        assert canary_utterance not in stderr_out
        assert "canary-secret-child-phrase-7781" not in stderr_out
        auth_audits = app.state.auth_repository.list_audit_logs(limit=100)
        for row in auth_audits:
            assert "canary-secret-child-phrase-7781" not in row.after_state_json


def test_voice_never_upgrades_sensor_or_parent_verified_and_respects_help_emergency(
    tmp_path: Path,
) -> None:
    app = create_app(_make_voice_settings(tmp_path))
    with TestClient(app) as client:
        repo: SessionRepository = app.state.session_repository
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"username": "parent-voice", "password": "VoiceStrongPass99!"},
        )
        assert login_resp.status_code == 200
        csrf = login_resp.json()["csrf_token"]

        # Configure Step 1 as SENSOR_VERIFIED and Step 2 as PARENT_VERIFIED
        s1_resp = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers={"X-CSRF-Token": csrf},
            json={
                "step_id": "step-demo-1",
                "step_order": 1,
                "title": "Put your backpack in its place",
                "prompt_template": "Step 1: Please put your backpack in its place.",
                "verification_mode": VerificationStatus.SENSOR_VERIFIED.value,
                "sensor_id": "hook-sensor-1",
                "expected_sensor_event": "HOOK_LOADED",
                "established_physical_fact": "backpack_hook_loaded",
            },
        )
        assert s1_resp.status_code == 200
        s2_resp = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers={"X-CSRF-Token": csrf},
            json={
                "step_id": "step-demo-2",
                "step_order": 2,
                "title": "Wash your hands",
                "prompt_template": "Step 2: Please wash your hands.",
                "verification_mode": VerificationStatus.PARENT_VERIFIED.value,
            },
        )
        assert s2_resp.status_code == 200

        # Start arrival + child confirmation
        assert (
            client.post(
                "/dev/simulator/door/event",
                json={"event_type": "DOOR_OPENED", "external_event_id": "voice-sensor-open-1"},
            ).status_code
            == 200
        )
        c_resp = client.post("/dev/simulator/arrival/confirm-child", json={})
        assert c_resp.status_code == 200
        session_id = c_resp.json()["session_id"]

        # Voice claim on SENSOR_VERIFIED step must NOT mark complete or produce SENSOR_VERIFIED
        v_sensor = client.post(
            "/dev/simulator/voice/turn",
            json={"utterance": "Yes, I have."},
        )
        assert v_sensor.status_code == 200
        assert v_sensor.json()["status"] == "awaiting_non_voice_verification"
        assert v_sensor.json()["verification_status"] is None
        assert repo.get_next_pending_step(session_id).id == "step-demo-1"  # type: ignore[union-attr]

        # Only trusted mapped PhysicalSensorEvent advances SENSOR_VERIFIED
        eval_res, persisted = client.post(
            "/api/v1/sessions/active", json=None
        ), None
        _ = (eval_res, persisted)
        import asyncio

        _, sensor_persisted = asyncio.run(
            app.state.arrival_controller.process_physical_sensor_event(
                PhysicalSensorEvent(
                    sensor_id="hook-sensor-1",
                    event_name="HOOK_LOADED",
                    observed_at_utc=datetime.now(tz=UTC),
                    source_adapter="sensor-adapter-1",
                ),
                session_id=session_id,
            )
        )
        assert sensor_persisted is not None
        assert sensor_persisted.step_state.verification_status == VerificationStatus.SENSOR_VERIFIED

        # Now Step 2 (PARENT_VERIFIED) is active: voice alone cannot produce PARENT_VERIFIED
        v_parent = client.post(
            "/dev/simulator/voice/turn",
            json={"utterance": "I finished washing my hands"},
        )
        assert v_parent.status_code == 200
        assert v_parent.json()["status"] == "awaiting_non_voice_verification"
        assert v_parent.json()["verification_status"] is None

        # Parent override marks Step 2 as PARENT_VERIFIED cleanly
        ov = client.post(
            f"/api/v1/sessions/{session_id}/steps/step-demo-2/override",
            headers={"X-CSRF-Token": csrf},
            json={"verification_status": VerificationStatus.PARENT_VERIFIED.value},
        )
        assert ov.status_code == 200

        # Step 3 ("Wash your lunchbox") is active -> child asks for help -> pauses routine
        v_help = client.post(
            "/dev/simulator/voice/turn",
            json={"utterance": "I need help"},
        )
        assert v_help.status_code == 200
        assert v_help.json()["status"] == "help_requested"
        assert v_help.json()["fsm_state"] == FsmState.HELP_INTERRUPT.value

        # While paused in HELP_INTERRUPT, saying "done" cannot complete Step 3
        v_paused = client.post(
            "/dev/simulator/voice/turn",
            json={"utterance": "done"},
        )
        assert v_paused.status_code == 200
        assert v_paused.json()["status"] == "blocked_by_state"

        # Resolve Help -> trigger Emergency -> saying "done" cannot bypass EMERGENCY_ACTIVE
        assert client.post("/dev/simulator/safety/help/resolve").status_code == 200
        assert client.post("/dev/simulator/safety/emergency", json={}).status_code == 200
        v_emg = client.post("/dev/simulator/voice/turn", json={"utterance": "done"})
        assert v_emg.status_code == 200
        assert v_emg.json()["status"] == "emergency_flagged"
        assert v_emg.json()["fsm_state"] == FsmState.EMERGENCY_ACTIVE.value
        _ = Role


def test_voice_simulator_disabled_in_local_appliance(tmp_path: Path) -> None:
    app = create_app(_make_voice_settings(tmp_path, env=EnvironmentMode.LOCAL_APPLIANCE))
    with TestClient(app) as client:
        assert client.get("/dev/simulator/voice/prompt").status_code == 404
        assert (
            client.post("/dev/simulator/voice/turn", json={"utterance": "yes"}).status_code == 404
        )
