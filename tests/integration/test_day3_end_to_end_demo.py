"""Day 3 end-to-end integration test across arrival, routine, Help, emergency, and prompt output."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from homeguard.app import create_app
from homeguard.config.settings import AppSettings, HomeguardSettings, PersistenceSettings
from homeguard.domain.enums import ArrivalStatus, EnvironmentMode, FsmState, VerificationStatus


def test_day3_complete_demo_flow_and_dismissal_isolation(tmp_path: Path) -> None:
    settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "dev_demo",
            storage_monitor_enabled=False,
        ),
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        # 1. Initial IDLE status lists all 3 pending demo tasks.
        s0 = client.get("/dev/simulator/session/status").json()
        assert s0["fsm_state"] == FsmState.IDLE.value
        assert s0["routine_state"] == "idle"
        assert [step["status"] for step in s0["routine_steps"]] == [
            "pending",
            "pending",
            "pending",
        ]

        # 2. Simulate door opening -> ARRIVAL_CONFIRMATION / DOOR_OPEN_DETECTED + arrival prompt.
        d1 = client.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "external_event_id": "day3-open-1",
            },
        )
        assert d1.status_code == 200
        door_state = client.get("/dev/simulator/door/state/front_door").json()
        assert door_state["door_state"] == "OPEN"
        assert door_state["latest_door_event"]["event_type"] == "DOOR_OPENED"
        assert door_state["latest_door_event"]["disposition"] == "EMITTED"

        s1 = client.get("/dev/simulator/session/status").json()
        assert s1["fsm_state"] == FsmState.ARRIVAL_CONFIRMATION.value
        assert s1["arrival_status"] == ArrivalStatus.DOOR_OPEN_DETECTED.value
        assert s1["routine_state"] == "awaiting_confirmation"

        # 3. Child self-confirmation -> CHILD_SELF_CONFIRMED (UNVERIFIED ID), Step 1 active.
        c1 = client.post("/dev/simulator/arrival/confirm-child", json={})
        assert c1.status_code == 200
        assert c1.json()["arrival_status"] == ArrivalStatus.CHILD_SELF_CONFIRMED.value
        assert c1.json()["identity_verified"] is False

        s2 = client.get("/dev/simulator/session/status").json()
        assert s2["fsm_state"] == FsmState.SESSION_ACTIVE.value
        assert s2["routine_state"] == "active"
        assert [step["status"] for step in s2["routine_steps"]] == [
            "active",
            "pending",
            "pending",
        ]

        # 4. Complete Step 1 -> CHILD_REPORTED, Step 2 active.
        t1 = client.post("/dev/simulator/session/complete-task", json={})
        assert t1.status_code == 200
        assert t1.json()["verification_status"] == VerificationStatus.CHILD_REPORTED.value
        assert t1.json()["next_step_id"] == "step-demo-2"

        # 5. Request Help -> HELP_INTERRUPT pauses routine.
        h1 = client.post("/dev/simulator/safety/help", json={"reason": "demo_help"})
        assert h1.status_code == 200
        assert h1.json()["fsm_state"] == FsmState.HELP_INTERRUPT.value
        s_help = client.get("/dev/simulator/session/status").json()
        assert s_help["routine_state"] == "paused"
        assert client.post("/dev/simulator/session/complete-task", json={}).status_code == 409

        # 6. Resolve Help -> resumes exact paused Step 2, complete Step 2 -> Step 3 active.
        r1 = client.post("/dev/simulator/safety/help/resolve")
        assert r1.status_code == 200
        assert r1.json()["resumed_step_id"] == "step-demo-2"
        t2 = client.post("/dev/simulator/session/complete-task", json={})
        assert t2.status_code == 200
        assert t2.json()["completed_step_id"] == "step-demo-2"

        # 7. Trigger 3s emergency long-press -> EMERGENCY_ACTIVE preempts routine.
        e1 = client.post("/dev/simulator/safety/emergency", json={"hold_duration_ms": 3100.0})
        assert e1.status_code == 200
        assert e1.json()["active"] is True
        assert client.post("/dev/simulator/session/complete-task", json={}).status_code == 409

        # 8. Acknowledge emergency -> alarm silenced in RAM, EMERGENCY_ACTIVE remains active.
        ack = client.post(
            "/dev/simulator/safety/emergency/acknowledge",
            json={"actor_id": "parent-demo-1"},
        )
        assert ack.status_code == 200
        assert ack.json()["alarm_silenced"] is True
        assert ack.json()["active"] is True

        safety_view = client.get("/dev/simulator/safety/state").json()
        assert safety_view["fsm_state"] == FsmState.EMERGENCY_ACTIVE.value
        assert safety_view["emergency"]["active"] is True
        assert safety_view["emergency"]["alarm_silenced"] is True
        clip_ids = [p["clip_id"] for p in safety_view["played_prompts"]]
        assert "arrival_greeting_v1" in clip_ids
        assert "help_paused_v1" in clip_ids
        assert "emergency_active_v1" in clip_ids

    # 9. Verify dismissal path prevents routine execution.
    dismiss_app = create_app(
        settings=HomeguardSettings(
            app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
            persistence=PersistenceSettings(
                data_dir=tmp_path / "dismiss_demo",
                storage_monitor_enabled=False,
            ),
        )
    )
    with TestClient(dismiss_app) as client:
        assert (
            client.post(
                "/dev/simulator/door/event",
                json={
                    "door_id": "front_door",
                    "event_type": "DOOR_OPENED",
                    "external_event_id": "day3-dismiss-1",
                },
            ).status_code
            == 200
        )
        dis = client.post(
            "/dev/simulator/arrival/dismiss",
            json={"reason": "parent_home"},
        )
        assert dis.status_code == 200
        assert dis.json()["arrival_status"] == ArrivalStatus.UNCONFIRMED_DISMISSED.value
        assert client.post("/dev/simulator/session/complete-task", json={}).status_code == 409
