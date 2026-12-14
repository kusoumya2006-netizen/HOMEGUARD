"""Regression tests for the software-only Virtual Hardware Lab (Aiphone & SwitchBot)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from homeguard.app import create_app
from homeguard.config.settings import (
    AppSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode

_TEST_USER = "parent"
_TEST_PASS = "HomeguardVLab!2026"


def _login_headers(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": _TEST_USER, "password": _TEST_PASS},
    )
    assert resp.status_code == 200, resp.text
    return {"X-CSRF-Token": str(resp.json()["csrf_token"])}


def test_virtual_hardware_lab_aiphone_and_switchbot_isolation(tmp_path: Path) -> None:
    """Verify Aiphone & SwitchBot simulations, offline refusals, and main DB isolation."""
    settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "household_vlab",
            storage_monitor_enabled=False,
        ),
        security=SecuritySettings(
            dev_bootstrap_admin_username=_TEST_USER,
            dev_bootstrap_admin_password=_TEST_PASS,
        ),
    )
    app = create_app(settings)
    with TestClient(app) as client:
        headers = _login_headers(client)
        base_sessions = client.get("/api/v1/privacy/overview", headers=headers).json()["counts"][
            "sessions_preserved"
        ]

        # 1. Aiphone JQ-1ME lifecycle stays isolated from DoorAdapterPort & Arrival FSM
        r_call = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "aiphone_incoming_call"},
        )
        assert r_call.status_code == 200
        assert r_call.json()["hardware_lab"]["simulated_only"] is True
        assert r_call.json()["hardware_lab"]["aiphone"]["state"] == "INCOMING_CALL"
        assert r_call.json()["fsm_state"] == "IDLE"
        assert r_call.json()["session_id"] is None

        r_acc = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "aiphone_accept"},
        )
        assert r_acc.status_code == 200
        assert r_acc.json()["hardware_lab"]["aiphone"]["state"] == "ACCEPTED"

        r_end = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "aiphone_end"},
        )
        assert r_end.status_code == 200
        assert r_end.json()["hardware_lab"]["aiphone"]["state"] == "ENDED"

        r_unavail = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "aiphone_unavailable"},
        )
        assert r_unavail.status_code == 200
        assert r_unavail.json()["hardware_lab"]["aiphone"]["state"] == "UNAVAILABLE"
        blocked_call = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "aiphone_incoming_call"},
        )
        assert blocked_call.status_code == 409

        r_rec = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "aiphone_recover"},
        )
        assert r_rec.status_code == 200
        assert r_rec.json()["hardware_lab"]["aiphone"]["state"] == "RECOVERED"

        r_idle = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "aiphone_reset_idle"},
        )
        assert r_idle.status_code == 200
        assert r_idle.json()["hardware_lab"]["aiphone"]["state"] == "IDLE"
        assert r_idle.json()["fsm_state"] == "IDLE"

        # 2. SwitchBot lock/unlock + door open -> DoorAdapterPort -> Arrival FSM
        r_unlock = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "switchbot_unlock"},
        )
        assert r_unlock.status_code == 200
        assert r_unlock.json()["hardware_lab"]["switchbot"]["lock_state"] == "UNLOCKED"
        assert r_unlock.json()["fsm_state"] == "IDLE"

        r_open = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "switchbot_door_open"},
        )
        assert r_open.status_code == 200
        assert r_open.json()["hardware_lab"]["switchbot"]["door_state"] == "OPEN"
        assert r_open.json()["fsm_state"] == "ARRIVAL_CONFIRMATION"
        assert r_open.json()["arrival_status"] == "DOOR_OPEN_DETECTED"
        assert r_open.json()["identity_verified"] is False

        r_close = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "switchbot_door_close"},
        )
        assert r_close.status_code == 200
        assert r_close.json()["hardware_lab"]["switchbot"]["door_state"] == "CLOSED"

        r_lock = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "switchbot_lock"},
        )
        assert r_lock.status_code == 200
        assert r_lock.json()["hardware_lab"]["switchbot"]["lock_state"] == "LOCKED"

        # 3. Disconnect & heartbeat timeout fail-closed (503) + recovery
        r_disc = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "switchbot_disconnect"},
        )
        assert r_disc.status_code == 200
        assert r_disc.json()["hardware_lab"]["switchbot"]["connected"] is False

        blocked_unlock = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "switchbot_unlock"},
        )
        assert blocked_unlock.status_code == 503

        r_hb_recover = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "switchbot_recover"},
        )
        assert r_hb_recover.status_code == 200
        assert r_hb_recover.json()["hardware_lab"]["switchbot"]["connected"] is True
        assert r_hb_recover.json()["hardware_lab"]["switchbot"]["health_state"] == "HEALTHY"

        r_timeout = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "switchbot_heartbeat_timeout"},
        )
        assert r_timeout.status_code == 200
        assert r_timeout.json()["hardware_lab"]["switchbot"]["health_state"] == "OFFLINE"
        assert r_timeout.json()["hardware_lab"]["switchbot"]["connected"] is False

        blocked_open_timeout = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "switchbot_door_open"},
        )
        assert blocked_open_timeout.status_code == 503

        state_after = client.get("/api/v1/experience/demo", headers=headers).json()
        events = state_after["hardware_lab"]["events"]
        assert len(events) >= 10
        assert all(ev["simulated"] is True for ev in events)
        assert any("REJECTED" in ev["processing_result"] for ev in events)
        assert all(
            {
                "event_source",
                "timestamp_utc",
                "adapter_status",
                "processing_result",
                "fsm_transition",
            }.issubset(ev.keys())
            for ev in events
        )

        # Primary household DB remains completely untouched
        after_sessions = client.get("/api/v1/privacy/overview", headers=headers).json()["counts"][
            "sessions_preserved"
        ]
        assert after_sessions == base_sessions
