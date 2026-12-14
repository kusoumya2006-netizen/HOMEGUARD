"""Integration tests for post-session IDLE -> offline refusal -> heartbeat -> new arrival."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient

from homeguard.adapters.door.models import AdapterHealthState
from homeguard.app import create_app
from homeguard.config.settings import (
    AppSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode


def _dev_settings(data_dir: Path) -> HomeguardSettings:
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
    )


def _login_parent(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": "parent", "password": "DevPassword123!"},
    )
    assert resp.status_code == 200
    return {"X-CSRF-Token": str(resp.json()["csrf_token"])}


def test_completed_session_idle_offline_heartbeat_and_new_arrival_lifecycle(
    tmp_path: Path,
) -> None:
    """Verify completed -> IDLE -> offline refusal -> heartbeat recovery -> new arrival."""
    app = create_app(_dev_settings(tmp_path / "dev_data"))

    with TestClient(app) as client:
        headers = _login_parent(client)
        adapter = app.state.door_adapter

        # 1. Start Session #1 via simulated door open.
        open1 = client.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "door_state": "OPEN",
                "external_event_id": "post-sess-open-1",
            },
        )
        assert open1.status_code == 200

        child_confirm = client.post(
            "/dev/simulator/arrival/confirm-child",
            json={"confirmation_source": "PARENT_DEMO_CHILD_SIM"},
        )
        assert child_confirm.status_code == 200

        snap1 = client.get("/api/v1/sessions/active", headers=headers)
        assert snap1.status_code == 200
        session_1_id = snap1.json()["session_id"]
        assert session_1_id is not None

        parent_confirm = client.post(
            f"/api/v1/sessions/{session_1_id}/confirm-arrival",
            headers=headers,
            json={},
        )
        assert parent_confirm.status_code == 200
        assert parent_confirm.json()["arrival_status"] == "PARENT_CONFIRMED"

        # 2. Complete initial 3 steps as PARENT_VERIFIED -> Session #1 ends cleanly.
        initial_steps = [s["step_id"] for s in snap1.json()["steps"]]
        assert len(initial_steps) == 3
        for idx, step_id in enumerate(initial_steps):
            ov = client.post(
                f"/api/v1/sessions/{session_1_id}/steps/{step_id}/override",
                headers=headers,
                json={"verification_status": "PARENT_VERIFIED", "reason": "verified"},
            )
            assert ov.status_code == 200
            if idx == len(initial_steps) - 1:
                assert ov.json()["session_completed"] is True
                assert ov.json()["fsm_state"] == "SESSION_COMPLETE"

        # 3. Add and edit a 4th routine step after completion.
        add4 = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers=headers,
            json={
                "step_id": "step-custom-4",
                "step_order": 4,
                "title": "Hang up coat",
                "prompt_template": "Please hang up your coat.",
                "verification_mode": "PARENT_VERIFIED",
            },
        )
        assert add4.status_code == 200
        edit4 = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers=headers,
            json={
                "step_id": "step-custom-4",
                "step_order": 4,
                "title": "Hang the coat neatly",
                "prompt_template": "Please hang your coat neatly.",
                "verification_mode": "PARENT_VERIFIED",
            },
        )
        assert edit4.status_code == 200

        # 4. Default view returns IDLE alongside completed history while adapter stays HEALTHY.
        post_complete_snap = client.get("/api/v1/sessions/active", headers=headers)
        assert post_complete_snap.status_code == 200
        post_data = post_complete_snap.json()
        assert post_data["fsm_state"] == "IDLE"
        assert post_data["arrival_status"] == "PARENT_CONFIRMED"
        assert post_data["session_id"] == session_1_id
        assert post_data["ended_at_utc"] is not None
        verified_cnt = len(
            [s for s in post_data["steps"] if s["verification_status"] == "PARENT_VERIFIED"]
        )
        assert verified_cnt == 3

        door_state_healthy = client.get("/dev/simulator/door/state/front_door")
        assert door_state_healthy.status_code == 200
        assert door_state_healthy.json()["health_state"] == "HEALTHY"
        assert door_state_healthy.json()["active_session_cooldown"] is False

        # 5. Simulate >300s without heartbeat -> watchdog transitions adapter to OFFLINE.
        assert adapter._watchdog._last_heartbeat_mono_sec is not None
        adapter._watchdog._last_heartbeat_mono_sec -= 301.0

        door_state_offline = client.get("/dev/simulator/door/state/front_door")
        assert door_state_offline.status_code == 200
        assert door_state_offline.json()["health_state"] == "OFFLINE"

        # 6. Offline adapter MUST continue rejecting non-heartbeat events with HTTP 503.
        refused_open = client.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "door_state": "OPEN",
                "external_event_id": "post-sess-open-refused",
            },
        )
        assert refused_open.status_code == 503
        assert "offline" in refused_open.json()["detail"].lower()

        # Adapter remains OFFLINE until an explicit heartbeat restores HEALTHY.
        still_offline = client.get("/dev/simulator/door/state/front_door")
        assert still_offline.json()["health_state"] == "OFFLINE"

        # 7. Explicit heartbeat restores HEALTHY without fabricating status.
        hb_resp = client.post("/dev/simulator/door/heartbeat", json={})
        assert hb_resp.status_code == 200
        restored = client.get("/dev/simulator/door/state/front_door")
        assert restored.status_code == 200
        assert restored.json()["health_state"] == AdapterHealthState.HEALTHY.value

        # 8. Reset demo cooldown and start Session #2 cleanly.
        cooldown_reset = client.post(
            "/dev/simulator/door/cooldown",
            json={"door_id": "front_door", "active_session": False, "reset_cooldown": True},
        )
        assert cooldown_reset.status_code == 200

        # Wait past the 750ms physical contact-chatter debounce window before new door open.
        time.sleep(0.8)
        open2 = client.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "door_state": "OPEN",
                "external_event_id": "post-sess-open-2",
            },
        )
        assert open2.status_code == 200
        assert open2.json()["disposition"] == "EMITTED"

        snap2 = client.get("/api/v1/sessions/active", headers=headers)
        assert snap2.status_code == 200
        snap2_data = snap2.json()
        assert snap2_data["session_id"] is not None
        assert snap2_data["session_id"] != session_1_id
        assert snap2_data["fsm_state"] == "ARRIVAL_CONFIRMATION"
        assert snap2_data["arrival_status"] == "DOOR_OPEN_DETECTED"
        assert snap2_data["ended_at_utc"] is None
        assert len(snap2_data["steps"]) == 4
        assert any(
            s["step_id"] == "step-custom-4" and s["title"] == "Hang the coat neatly"
            for s in snap2_data["steps"]
        )

        # 9. Verify Session #1 record and verification evidence remain preserved in SQLCipher.
        sess1_persisted = app.state.session_repository.get_session(session_1_id)
        assert sess1_persisted is not None
        assert sess1_persisted.fsm_state.value == "SESSION_COMPLETE"
        sess1_steps = app.state.session_repository.get_session_step_states(session_1_id)
        assert len(sess1_steps) == 3
        assert all(st.verification_status.value == "PARENT_VERIFIED" for st in sess1_steps)
