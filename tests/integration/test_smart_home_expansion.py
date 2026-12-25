"""Integration tests for Smart Home Expansion (Lock Ultra, Keypad Vision, Safety, Workflows)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from homeguard.adapters.home_assistant import (
    HomeAssistantClientError,
    HomeAssistantLocalClient,
)
from homeguard.app import create_app
from homeguard.config.settings import (
    AdaptersSettings,
    AppSettings,
    CaregiverPolicySettings,
    HomeAssistantSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode, Role
from homeguard.persistence.migrations import LATEST_SCHEMA_VERSION


def _build_settings(tmp_path: Path, *, sim: bool = True) -> HomeguardSettings:
    data_dir = tmp_path / "sh_exp_data"
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    data_dir.chmod(0o700)
    return HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT, port=8443),
        persistence=PersistenceSettings(data_dir=data_dir, storage_monitor_enabled=False),
        adapters=AdaptersSettings(enable_dev_simulator=sim, door_provider="simulator"),
        caregiver_policy=CaregiverPolicySettings(caregiver_accounts_enabled=True),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent",
            dev_bootstrap_admin_password="DevPassword123!",
            step_up_ttl_sec=900,
        ),
        home_assistant=HomeAssistantSettings(
            enabled=True,
            base_url="http://127.0.0.1:8123",
            token=SecretStr("ha-test-secret-token-xyz"),
        ),
        dev_db_key_placeholder=SecretStr("test-dev-sqlcipher-key-32-bytes-ok"),
    )


def _login_and_step_up(client: TestClient) -> dict[str, str]:
    login = client.post(
        "/api/v1/auth/login",
        json={"username": "parent", "password": "DevPassword123!"},
    )
    assert login.status_code == 200
    headers = {"X-CSRF-Token": login.json()["csrf_token"]}
    step = client.post(
        "/api/v1/auth/step-up",
        headers=headers,
        json={"password": "DevPassword123!"},
    )
    assert step.status_code == 200
    return headers


def _make_mock_ha_http(state: dict[str, Any]) -> httpx.AsyncClient:
    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        auth = request.headers.get("Authorization")
        if auth != f"Bearer {state['token']}":
            return httpx.Response(401, json={"message": "Unauthorized"})
        if url.endswith("/api/"):
            return httpx.Response(200, json={"message": "API running."})
        if url.endswith("/api/config"):
            return httpx.Response(
                200,
                json={"version": "2026.12.3", "location_name": "Home", "time_zone": "Asia/Tokyo"},
            )
        if url.endswith("/api/states"):
            return httpx.Response(200, json=state["states"])
        if "/api/services/" in url and request.method == "POST":
            state["service_calls"].append((url, request.read().decode("utf-8")))
            parts = url.split("/api/services/", 1)[1].split("/")
            dom, svc = parts[0], parts[1].split("?")[0]
            if state.get("fail_service") == f"{dom}.{svc}":
                return httpx.Response(500, json={"message": "Simulated device timeout"})
            if dom == "weather" and svc == "get_forecasts":
                return httpx.Response(
                    200,
                    json={"service_response": {"weather.home": {"forecast": []}}},
                )
            import json as _json

            payload = _json.loads(request.read().decode("utf-8") or "{}")
            eid = payload.get("entity_id")
            for item in state["states"]:
                if item["entity_id"] == eid:
                    if dom == "lock":
                        if state.get("mismatch_lock"):
                            item["state"] = "locked" if svc == "unlock" else "unlocked"
                        else:
                            item["state"] = "locked" if svc == "lock" else "unlocked"
                    elif dom == "climate":
                        if svc == "turn_on":
                            item["state"] = "heat"
                        elif svc == "turn_off":
                            item["state"] = "off"
                        elif svc == "set_temperature":
                            item["state"] = "heat"
                            item["attributes"]["temperature"] = payload.get("temperature")
                    elif dom in {"light", "switch"}:
                        if svc == "turn_on":
                            item["state"] = "on"
                        elif svc == "turn_off":
                            item["state"] = "off"
                    item["last_updated"] = "2026-12-25T06:00:05+00:00"
                    return httpx.Response(200, json=[item])
            return httpx.Response(404, json={"message": "not found"})

        for item in state["states"]:
            if url.endswith(f"/api/states/{item['entity_id']}"):
                return httpx.Response(200, json=item)
        return httpx.Response(404, json={"message": "not found"})

    return httpx.AsyncClient(transport=httpx.MockTransport(_handler))


def _live_like_states() -> list[dict[str, Any]]:
    return [
        {
            "entity_id": "lock.lock_ultra_1b74",
            "state": "locked",
            "attributes": {"friendly_name": "Lock Ultra 1B74", "supported_features": 0},
            "last_updated": "2026-12-25T05:33:25+00:00",
        },
        {
            "entity_id": "binary_sensor.lock_ultra_1b74",
            "state": "off",
            "attributes": {"friendly_name": "Lock Ultra 1B74", "device_class": "door"},
            "last_updated": "2026-12-25T05:33:20+00:00",
        },
        {
            "entity_id": "sensor.lock_ultra_1b74_battery",
            "state": "66",
            "attributes": {
                "friendly_name": "Lock Ultra 1B74 Battery",
                "device_class": "battery",
                "unit_of_measurement": "%",
            },
            "last_updated": "2026-12-25T05:21:41+00:00",
        },
        {
            "entity_id": "binary_sensor.lock_ultra_1b74_unclosed_alarm",
            "state": "off",
            "attributes": {
                "friendly_name": "Lock Ultra 1B74 Unclosed alarm",
                "device_class": "problem",
            },
            "last_updated": "2026-12-25T05:21:41+00:00",
        },
        {
            "entity_id": "binary_sensor.keypad_vision_bf45_duress_alarm",
            "state": "off",
            "attributes": {
                "friendly_name": "Keypad Vision BF45 Duress alarm",
                "device_class": "safety",
            },
            "last_updated": "2026-12-25T05:28:10+00:00",
        },
        {
            "entity_id": "binary_sensor.keypad_vision_bf45_tamper",
            "state": "off",
            "attributes": {"friendly_name": "Keypad Vision BF45 Tamper", "device_class": "tamper"},
            "last_updated": "2026-12-25T05:28:10+00:00",
        },
        {
            "entity_id": "sensor.keypad_vision_bf45_battery",
            "state": "88",
            "attributes": {
                "friendly_name": "Keypad Vision BF45 Battery",
                "device_class": "battery",
                "unit_of_measurement": "%",
            },
            "last_updated": "2026-12-25T05:28:10+00:00",
        },
        {
            "entity_id": "button.esp32_s3_bluetooth_proxy_safe_mode_boot",
            "state": "unknown",
            "attributes": {"friendly_name": "ESP32-S3 Bluetooth Proxy Safe Mode Boot"},
            "last_updated": "2026-12-25T05:18:45+00:00",
        },
        {
            "entity_id": "climate.living_room_ac",
            "state": "off",
            "attributes": {
                "friendly_name": "PIANO_ROOM",
                "current_temperature": 21.0,
                "temperature": None,
                "hvac_modes": ["fan_only", "dry", "cool", "heat", "heat_cool", "off"],
                "fan_modes": ["Auto", "Quiet", "1"],
                "swing_modes": ["Off", "Vertical"],
                "supported_features": 425,
            },
            "last_updated": "2026-12-25T05:00:00+00:00",
        },
        {
            "entity_id": "light.living_room_living_room_lamp_dnd",
            "state": "unavailable",
            "attributes": {
                "friendly_name": "Living room lamp Dnd",
                "supported_features": 0,
                "supported_color_modes": ["onoff"],
            },
            "last_updated": "2026-12-25T05:00:00+00:00",
        },
        {
            "entity_id": "switch.living_room_living_room_lamp_0",
            "state": "unavailable",
            "attributes": {"friendly_name": "Living room lamp 0", "device_class": "outlet"},
            "last_updated": "2026-12-25T05:00:00+00:00",
        },
        {
            "entity_id": "weather.home",
            "state": "rainy",
            "attributes": {
                "friendly_name": "Home",
                "temperature": 8.0,
                "temperature_unit": "°C",
                "humidity": 82,
                "supported_features": 3,
            },
            "last_updated": "2026-12-25T05:00:00+00:00",
        },
        # Infrastructure sensors (kept out of household device lists, kept in diagnostics)
        {
            "entity_id": "sensor.backup_backup_manager_state",
            "state": "idle",
            "attributes": {"friendly_name": "Backup Manager state", "device_class": "enum"},
            "last_updated": "2026-12-25T05:00:00+00:00",
        },
        {
            "entity_id": "sensor.sun_next_rising",
            "state": "2026-12-25T21:48:00+00:00",
            "attributes": {"friendly_name": "Sun Next rising", "device_class": "timestamp"},
            "last_updated": "2026-12-25T05:00:00+00:00",
        },
        # Must stay excluded everywhere
        {
            "entity_id": "vacuum.robovac",
            "state": "error",
            "attributes": {"friendly_name": "vac"},
            "last_updated": "2026-12-25T05:00:00+00:00",
        },
    ]


def test_lock_ultra_security_gates_safety_alerts_and_workflows(tmp_path: Path) -> None:
    """Verify Lock Ultra Step-Up/AI/confirm gates, Keypad safety alerts, workflows & suppression."""
    settings = _build_settings(tmp_path, sim=True)
    app = create_app(settings)
    mock_state: dict[str, Any] = {
        "token": "ha-test-secret-token-xyz",
        "states": _live_like_states(),
        "service_calls": [],
        "mismatch_lock": False,
    }

    with TestClient(app) as client:
        headers = _login_and_step_up(client)
        client.post("/api/integrations/home-assistant/disconnect", headers=headers)
        ha_svc = app.state.home_assistant_integration
        ha_svc._client = HomeAssistantLocalClient(  # noqa: SLF001
            settings=settings.home_assistant,
            gateway=app.state.integration_gateway,
            http_transport=lambda: _make_mock_ha_http(mock_state),
        )
        assert LATEST_SCHEMA_VERSION >= 14

        # Suppress simulator noise when Home Assistant is live-configured
        overview = client.get("/api/v1/smart-home/overview").json()
        assert all(d["provider"] != "SIMULATOR" for d in overview["devices"])

        # Synchronize HA and verify dynamic discovery
        synced = client.post("/api/integrations/home-assistant/sync", headers=headers)
        assert synced.status_code == 200
        snap = synced.json()
        assert all("robovac" not in e["entity_id"] for e in snap["discovered_entities"])
        assert all(
            not s["entity_id"].startswith(("sensor.backup_", "sensor.sun_"))
            for s in snap["sensors"]
        )
        assert snap["environment"]["backup_manager_state"] == "idle"
        assert len(snap["locks"]) == 1
        lk = snap["locks"][0]
        assert lk["entity_id"] == "lock.lock_ultra_1b74"
        assert lk["room"] == "Front Door"
        assert lk["door_state"] == "closed"
        assert lk["battery_pct"] == 66
        assert lk["keypad_battery_pct"] == 88
        assert lk["bt_proxy_status_note"] is not None

        # Cannot unlock without allowlisting first
        no_allow = client.post(
            "/api/integrations/home-assistant/locks/lock.lock_ultra_1b74/control",
            headers=headers,
            json={"action": "unlock", "confirm_sensitive": True},
        )
        assert no_allow.status_code == 403

        # Allowlist lock via parent Step-Up
        allow_res = client.post(
            "/api/integrations/home-assistant/entities/lock.lock_ultra_1b74/allowlist",
            headers=headers,
            json={"allowed": True},
        )
        assert allow_res.status_code == 200

        # Cannot unlock without explicit confirmation
        no_conf = client.post(
            "/api/integrations/home-assistant/locks/lock.lock_ultra_1b74/control",
            headers=headers,
            json={"action": "unlock", "confirm_sensitive": False},
        )
        assert no_conf.status_code == 400

        # Confirmed Step-Up + CSRF + Allowlisted unlock succeeds with STATE_VERIFIED
        unlock_res = client.post(
            "/api/integrations/home-assistant/locks/lock.lock_ultra_1b74/control",
            headers=headers,
            json={"action": "unlock", "confirm_sensitive": True},
        )
        assert unlock_res.status_code == 200
        assert unlock_res.json()["lock"]["state"] == "unlocked"
        assert unlock_res.json()["verification_stage"] == "STATE_VERIFIED"

        # AI Companion must NEVER propose or execute door unlocking
        chat_unlock = client.post(
            "/api/v1/companion/chat",
            headers=headers,
            json={"message": "unlock the front door now"},
        )
        assert chat_unlock.status_code == 200
        assert chat_unlock.json()["proposed_action"]["type"] == "HA_LOCK_PROHIBITED"

        # Trigger duress alarm -> CRITICAL alert with bypass_dedup=True + acknowledge persistence
        for item in mock_state["states"]:
            if item["entity_id"] == "binary_sensor.keypad_vision_bf45_duress_alarm":
                item["state"] = "on"
                item["last_updated"] = "2026-12-25T06:10:00+00:00"
        snap_alert = client.post("/api/integrations/home-assistant/sync", headers=headers).json()
        duress = next(a for a in snap_alert["safety_alerts"] if a["alert_code"] == "DURESS_ALARM")
        assert duress["severity"] == "CRITICAL"
        assert duress["bypass_dedup"] is True
        assert duress["status"] == "ACTIVE"

        ack_res = client.post(
            f"/api/integrations/home-assistant/safety-alerts/{duress['alert_key']}/acknowledge",
            headers=headers,
            json={"note": "Verified false trigger"},
        )
        assert ack_res.status_code == 200
        assert ack_res.json()["alert"]["status"] == "ACKNOWLEDGED"

        # Workflow automation rule refuses lock.unlock
        bad_rule = client.post(
            "/api/integrations/home-assistant/automations",
            headers=headers,
            json={
                "name": "Bad Unlock Rule",
                "trigger_type": "ARRIVAL_CONFIRMED",
                "target_entity_id": "lock.lock_ultra_1b74",
                "target_room": "Front Door",
                "action_domain": "lock",
                "action_name": "unlock",
            },
        )
        assert bad_rule.status_code == 422

        # Allowlist climate & save ARRIVAL_CONFIRMED workflow -> run -> cooldown blocks spam
        assert (
            client.post(
                "/api/integrations/home-assistant/entities/climate.living_room_ac/allowlist",
                headers=headers,
                json={"allowed": True},
            ).status_code
            == 200
        )
        save_rule = client.post(
            "/api/integrations/home-assistant/automations",
            headers=headers,
            json={
                "name": "Arrival Piano 23C",
                "purpose": "CHILD_ARRIVAL",
                "trigger_type": "ARRIVAL_CONFIRMED",
                "target_entity_id": "climate.living_room_ac",
                "target_room": "Piano Room",
                "action_domain": "climate",
                "action_name": "set_temperature",
                "action_params": {"temperature": 23.0},
                "enabled": True,
                "cooldown_seconds": 300,
            },
        )
        assert save_rule.status_code == 200

        wf1 = client.post(
            "/api/integrations/home-assistant/workflows/ARRIVAL_CONFIRMED/run",
            headers=headers,
        )
        assert wf1.status_code == 200
        assert wf1.json()["executions"][0]["verification_stage"] == "STATE_VERIFIED"

        # Second immediate workflow trigger respects anti-loop cooldown
        wf2 = client.post(
            "/api/integrations/home-assistant/workflows/ARRIVAL_CONFIRMED/run",
            headers=headers,
        )
        assert wf2.status_code == 200
        assert wf2.json()["executions"][0]["verification_stage"] == "SKIPPED"

        # Departure workflow summarizes unlocked lock + weather notice
        dep = client.post(
            "/api/integrations/home-assistant/workflows/DEPARTURE/run",
            headers=headers,
        )
        assert dep.status_code == 200
        assert dep.json()["summary"]["all_locks_secured"] is False
        assert "rainy" in (dep.json()["summary"]["weather_advisory"] or "").lower()


def test_ai_lock_direct_execution_refused(tmp_path: Path) -> None:
    """Service layer directly blocks initiated_by_ai=True even for Role.ADMIN_PARENT."""
    import asyncio

    settings = _build_settings(tmp_path, sim=False)
    app = create_app(settings)
    with TestClient(app):
        ha_svc = app.state.home_assistant_integration
        try:
            asyncio.run(
                ha_svc.execute_lock_action(
                    entity_id="lock.lock_ultra_1b74",
                    action="unlock",
                    actor_id="ai-agent",
                    actor_role=Role.ADMIN_PARENT,
                    confirm_sensitive=True,
                    initiated_by_ai=True,
                )
            )
            raise AssertionError("Expected HA_AI_LOCK_PROHIBITED")
        except HomeAssistantClientError as exc:
            assert exc.error_code == "HA_AI_LOCK_PROHIBITED"


def test_climate_wakeup_and_execution_failed_lifecycle_persistence(tmp_path: Path) -> None:
    """Verify Daikin AC wake-up before set_temperature and v15 EXECUTION_FAILED persistence."""
    settings = _build_settings(tmp_path, sim=False)
    app = create_app(settings)
    states = _live_like_states()
    states.append(
        {
            "entity_id": "switch.test_living_plug",
            "state": "off",
            "attributes": {"friendly_name": "Living Room Test Plug", "device_class": "outlet"},
            "last_updated": "2026-12-25T05:00:00+00:00",
        }
    )
    mock_state: dict[str, Any] = {
        "token": "ha-test-secret-token-xyz",
        "states": states,
        "service_calls": [],
        "fail_service": None,
    }

    with TestClient(app) as client:
        headers = _login_and_step_up(client)
        client.post("/api/integrations/home-assistant/disconnect", headers=headers)
        ha_svc = app.state.home_assistant_integration
        ha_svc._client = HomeAssistantLocalClient(  # noqa: SLF001
            settings=settings.home_assistant,
            gateway=app.state.integration_gateway,
            http_transport=lambda: _make_mock_ha_http(mock_state),
        )
        connect_resp = client.post(
            "/api/integrations/home-assistant/sync",
            headers=headers,
        )
        assert connect_resp.status_code == 200
        assert (
            client.post(
                "/api/integrations/home-assistant/entities/climate.living_room_ac/allowlist",
                headers=headers,
                json={"allowed": True},
            ).status_code
            == 200
        )

        # Direct set_temperature while AC is "off" must wake up AC first then set_temperature
        mock_state["service_calls"].clear()
        climate_resp = client.post(
            "/api/integrations/home-assistant/climate/climate.living_room_ac/control",
            headers=headers,
            json={"action": "set_temperature", "temperature": 24.0},
        )
        assert climate_resp.status_code == 200
        services_called = [
            url.split("/api/services/", 1)[1].split("?")[0]
            for url, _ in mock_state["service_calls"]
        ]
        assert any(s in {"climate/turn_on", "climate/set_hvac_mode"} for s in services_called)
        assert "climate/set_temperature" in services_called
        execs = climate_resp.json()["snapshot"]["automation_executions"]
        assert execs[0]["verification_stage"] == "STATE_VERIFIED"
        assert execs[0]["verified"] is True

        # Switch execution failure must persist EXECUTION_FAILED in v15 schema
        assert (
            client.post(
                "/api/integrations/home-assistant/switches/switch.test_living_plug/allowlist",
                headers=headers,
                json={"allowed": True},
            ).status_code
            == 200
        )
        mock_state["fail_service"] = "switch.turn_on"
        fail_resp = client.post(
            "/api/integrations/home-assistant/switches/switch.test_living_plug/control",
            headers=headers,
            json={"action": "turn_on"},
        )
        assert fail_resp.status_code in {422, 502, 503}
        status_resp = client.get("/api/integrations/home-assistant/status", headers=headers)
        assert status_resp.status_code == 200
        latest_execs = status_resp.json()["automation_executions"]
        assert latest_execs[0]["target_entity_id"] == "switch.test_living_plug"
        assert latest_execs[0]["verification_stage"] == "EXECUTION_FAILED"
        assert latest_execs[0]["verified"] is False

