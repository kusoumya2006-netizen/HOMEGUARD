"""Integration tests for Home Assistant REST, WebSocket events, & Phase 3 joint invariants."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from homeguard.adapters.home_assistant import (
    HomeAssistantClientError,
    HomeAssistantIntegrationService,
    HomeAssistantLocalClient,
    parse_ws_state_changed_frame,
)
from homeguard.adapters.home_assistant.home_assistant_client import HaAsyncWebSocketSession
from homeguard.app import create_app
from homeguard.config.settings import (
    AdaptersSettings,
    AppSettings,
    CaregiverPolicySettings,
    HomeAssistantSettings,
    HomeguardSettings,
    IntegrationGatewaySettings,
    PersistenceSettings,
    SecuritySettings,
    load_settings,
)
from homeguard.domain.enums import EnvironmentMode, Role
from homeguard.gateway import IntegrationGateway


def _build_settings(
    tmp_path: Path,
    *,
    ha: HomeAssistantSettings | None = None,
) -> HomeguardSettings:
    data_dir = tmp_path / "ha_int_data"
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
        home_assistant=ha
        or HomeAssistantSettings(
            enabled=True,
            base_url="http://192.168.64.3:80",
            token=SecretStr("ha-long-lived-secret-token-xyz"),
            ws_reconnect_base_delay_sec=0.05,
            ws_reconnect_max_delay_sec=0.5,
            door_entity_id="binary_sensor.front_door_contact",
            lock_entity_id="lock.front_door",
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


def _make_ha_http_client(state: dict[str, Any]) -> httpx.AsyncClient:
    """Build real httpx.AsyncClient backed by in-memory MockTransport."""

    def _handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        state["rest_calls"].append(url)
        expected_auth = f"Bearer {state['expected_token']}"
        if request.headers.get("Authorization") != expected_auth:
            return httpx.Response(401, json={"message": "Unauthorized"})
        if state.get("offline"):
            raise httpx.ConnectError("Connection refused", request=request)
        if url.endswith("/api/"):
            return httpx.Response(200, json={"message": "API running."})
        if url.endswith("/api/config"):
            return httpx.Response(
                200,
                json={"location_name": "Home VM", "version": "2026.12.3", "time_zone": "UTC"},
            )
        if url.endswith("/api/states"):
            return httpx.Response(200, json=state["states"])
        for item in state["states"]:
            if url.endswith(f"/api/states/{item['entity_id']}"):
                return httpx.Response(200, json=item)
        return httpx.Response(404, json={"message": "Entity not found"})

    return httpx.AsyncClient(transport=httpx.MockTransport(_handler))


class _ScriptedWsSession:
    def __init__(self, frames: list[dict[str, Any]]) -> None:
        self._frames = list(frames)
        self.sent: list[dict[str, Any]] = []
        self.closed = False

    async def recv_json(self) -> dict[str, Any]:
        if not self._frames:
            await asyncio.sleep(0.05)
            raise OSError("socket disconnected")
        return self._frames.pop(0)

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)

    async def close(self) -> None:
        self.closed = True


class _FakeWsFactory:
    def __init__(self, sessions: list[list[dict[str, Any]]]) -> None:
        self._sessions = list(sessions)
        self.connect_urls: list[str] = []
        self.opened: list[_ScriptedWsSession] = []

    async def connect(
        self,
        ws_url: str,
        *,
        timeout_sec: float,
        verify_tls: bool,
    ) -> HaAsyncWebSocketSession:
        self.connect_urls.append(ws_url)
        frames = self._sessions.pop(0) if self._sessions else []
        sess = _ScriptedWsSession(frames)
        self.opened.append(sess)
        return sess


def test_env_bridge_supports_home_assistant_url_and_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """HOME_ASSISTANT_URL and HOME_ASSISTANT_TOKEN map cleanly into HomeAssistantSettings."""
    monkeypatch.setenv("HOME_ASSISTANT_URL", "http://192.168.64.3")
    monkeypatch.setenv("HOME_ASSISTANT_TOKEN", "test-ha-env-token-123")
    monkeypatch.delenv("HOMEGUARD_HOME_ASSISTANT__BASE_URL", raising=False)
    monkeypatch.delenv("HOMEGUARD_HOME_ASSISTANT__TOKEN", raising=False)
    monkeypatch.delenv("HOMEGUARD_HOME_ASSISTANT__ENABLED", raising=False)

    loaded = load_settings()
    assert loaded.home_assistant.enabled is True
    assert loaded.home_assistant.base_url == "http://192.168.64.3"
    assert loaded.home_assistant.token is not None
    assert loaded.home_assistant.token.get_secret_value() == "test-ha-env-token-123"


def test_ha_rest_discovery_invalid_token_rbac_and_no_secret_leaks(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify HA /api/, /api/config, /api/states, invalid token handling, & RBAC."""
    settings = _build_settings(tmp_path)
    app = create_app(settings)
    rest_state: dict[str, Any] = {
        "expected_token": "ha-long-lived-secret-token-xyz",
        "offline": False,
        "rest_calls": [],
        "states": [
            {
                "entity_id": "binary_sensor.front_door_contact",
                "state": "off",
                "attributes": {"friendly_name": "Front Door", "device_class": "door"},
                "last_updated": "2026-12-24T02:00:00+00:00",
            },
            {
                "entity_id": "binary_sensor.hallway_motion",
                "state": "on",
                "attributes": {"friendly_name": "Hallway Motion", "device_class": "motion"},
                "last_updated": "2026-12-24T02:00:05+00:00",
            },
            {
                "entity_id": "binary_sensor.living_occupancy",
                "state": "on",
                "attributes": {"friendly_name": "Living Occupancy", "device_class": "occupancy"},
                "last_updated": "2026-12-24T02:00:06+00:00",
            },
            {
                "entity_id": "lock.front_door",
                "state": "locked",
                "attributes": {"friendly_name": "Front Lock", "pin_code": "9999"},
                "last_updated": "2026-12-24T02:00:07+00:00",
            },
        ],
    }

    with TestClient(app) as client:
        svc = HomeAssistantIntegrationService(
            settings=settings.home_assistant,
            gateway=app.state.integration_gateway,
            client=HomeAssistantLocalClient(
                settings=settings.home_assistant,
                gateway=app.state.integration_gateway,
                http_transport=lambda: _make_ha_http_client(rest_state),
            ),
            smart_repo=app.state.smart_home_repository,
            event_bus=app.state.event_bus,
        )
        app.state.home_assistant_integration = svc
        headers = _login(client, "parent", "DevPassword123!")

        # Create caregiver to verify mutation boundaries.
        cg = client.post(
            "/api/v1/auth/accounts",
            headers=headers,
            json={"username": "cg-ha", "password": "CaregiverPass123!", "role": "CAREGIVER"},
        )
        assert cg.status_code == 201

        test_res = client.post("/api/integrations/home-assistant/test", headers=headers)
        assert test_res.status_code == 200
        body = test_res.json()
        assert body["ok"] is True
        assert body["ha_version"] == "2026.12.3"
        assert body["location_name"] == "Home VM"
        assert body["total_entity_count"] == 4
        assert body["available_device_count"] == 4
        assert "ha-long-lived-secret-token-xyz" not in json.dumps(body)
        assert "9999" not in json.dumps(body)

        sync_res = client.post("/api/integrations/home-assistant/sync", headers=headers)
        assert sync_res.status_code == 200
        sync_body = sync_res.json()
        cats = {e["entity_id"]: e["category"] for e in sync_body["relevant_sensors"]}
        assert cats == {
            "binary_sensor.front_door_contact": "DOOR",
            "binary_sensor.hallway_motion": "MOTION",
            "binary_sensor.living_occupancy": "OCCUPANCY",
            "lock.front_door": "LOCK",
        }

        # Invalid token flips status cleanly to AUTH_FAILED.
        rest_state["expected_token"] = "rotated-different-token"
        bad_test = client.post("/api/integrations/home-assistant/test", headers=headers)
        assert bad_test.status_code == 200
        assert bad_test.json()["ok"] is False
        assert bad_test.json()["connection_status"] == "AUTH_FAILED"

        # Caregiver cannot invoke mutating HA lifecycle controls; CSRF enforced on admin.
        assert (
            client.post("/api/integrations/home-assistant/sync", headers={}).status_code
            == 403
        )
        with TestClient(app) as cg_client:
            cg_headers = _login(cg_client, "cg-ha", "CaregiverPass123!")
            st_cg = cg_client.get(
                "/api/integrations/home-assistant/status",
                headers=cg_headers,
            )
            assert st_cg.status_code == 200
            mut_cg = cg_client.post(
                "/api/integrations/home-assistant/test",
                headers=cg_headers,
            )
            assert mut_cg.status_code == 403

    err_logs = capsys.readouterr().err
    assert "ha-long-lived-secret-token-xyz" not in err_logs


def test_ha_websocket_auth_events_dedup_reconnection_and_safety_boundaries(
    tmp_path: Path,
) -> None:
    """Verify WS auth, state_changed normalization, deduplication, reconnect & safety."""
    asyncio.run(_run_ws_integration_case(tmp_path))


async def _run_ws_integration_case(tmp_path: Path) -> None:
    settings = _build_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app):
        duplicate_frame = {
            "type": "event",
            "event": {
                "event_type": "state_changed",
                "time_fired": "2026-12-24T02:10:00+00:00",
                "context": {"id": "ctx-door-open-1"},
                "data": {
                    "entity_id": "binary_sensor.front_door_contact",
                    "old_state": {"entity_id": "binary_sensor.front_door_contact", "state": "off"},
                    "new_state": {
                        "entity_id": "binary_sensor.front_door_contact",
                        "state": "on",
                        "last_changed": "2026-12-24T02:10:00+00:00",
                        "attributes": {"friendly_name": "Front Door", "device_class": "door"},
                    },
                },
            },
        }
        motion_frame = {
            "type": "event",
            "event": {
                "event_type": "state_changed",
                "time_fired": "2026-12-24T02:10:05+00:00",
                "context": {"id": "ctx-motion-1"},
                "data": {
                    "entity_id": "binary_sensor.hallway_motion",
                    "old_state": {"entity_id": "binary_sensor.hallway_motion", "state": "off"},
                    "new_state": {
                        "entity_id": "binary_sensor.hallway_motion",
                        "state": "on",
                        "last_changed": "2026-12-24T02:10:05+00:00",
                        "attributes": {"friendly_name": "Hallway Motion", "device_class": "motion"},
                    },
                },
            },
        }
        unavailable_frame = {
            "type": "event",
            "event": {
                "event_type": "state_changed",
                "time_fired": "2026-12-24T02:10:15+00:00",
                "context": {"id": "ctx-unavail-1"},
                "data": {
                    "entity_id": "lock.front_door",
                    "old_state": {"entity_id": "lock.front_door", "state": "locked"},
                    "new_state": {
                        "entity_id": "lock.front_door",
                        "state": "unavailable",
                        "last_changed": "2026-12-24T02:10:15+00:00",
                        "attributes": {"friendly_name": "Front Lock"},
                    },
                },
            },
        }

        ws_factory = _FakeWsFactory(
            [
                [
                    {"type": "auth_required"},
                    {"type": "auth_ok"},
                    {"id": 1, "type": "result", "success": True},
                    duplicate_frame,
                    duplicate_frame,  # identical event must be deduplicated
                    motion_frame,
                ],  # disconnects after yielding, triggering reconnect
                [
                    {"type": "auth_required"},
                    {"type": "auth_ok"},
                    {"id": 1, "type": "result", "success": True},
                    unavailable_frame,
                ],
            ]
        )
        rest_state: dict[str, Any] = {
            "expected_token": "ha-long-lived-secret-token-xyz",
            "offline": False,
            "rest_calls": [],
            "states": [],
        }
        received_callbacks: list[str] = []
        gw = IntegrationGateway(IntegrationGatewaySettings())
        svc = HomeAssistantIntegrationService(
            settings=settings.home_assistant,
            gateway=gw,
            client=HomeAssistantLocalClient(
                settings=settings.home_assistant,
                gateway=gw,
                http_transport=lambda: _make_ha_http_client(rest_state),
                ws_factory=ws_factory,
            ),
            smart_repo=app.state.smart_home_repository,
            event_bus=app.state.event_bus,
            on_normalized_event=lambda ev: received_callbacks.append(ev.event_type),
        )

        snap = await svc.connect()
        for _ in range(40):
            if len(received_callbacks) >= 3:
                break
            await asyncio.sleep(0.05)

        await svc.disconnect()
        assert ws_factory.connect_urls[0] == "ws://192.168.64.3:80/api/websocket"
        assert received_callbacks == [
            "HA_DOOR_OPENED",
            "HA_MOTION_DETECTED",
            "HA_DEVICE_UNAVAILABLE",
        ]
        # Verify WebSocket auth + subscribe_events handshake frames were sent cleanly.
        first_sent = ws_factory.opened[0].sent
        assert first_sent[0] == {"type": "auth", "access_token": "ha-long-lived-secret-token-xyz"}
        assert first_sent[1]["type"] == "subscribe_events"
        assert first_sent[1]["event_type"] == "state_changed"
        assert len(ws_factory.opened) >= 2  # proved automatic reconnection on drop

        # HA events never independently bypass parent confirmation or verify arrival.
        _, arr_status, _ = app.state.arrival_controller.get_safety_context()
        assert arr_status != "PARENT_CONFIRMED"
        assert snap.lock_monitoring_only is True


def test_phase3_joint_gmail_and_home_assistant_isolation(tmp_path: Path) -> None:
    """Gmail and Home Assistant preserve independent status, provenance, & safety boundaries."""
    settings = _build_settings(tmp_path)
    app = create_app(settings)
    rest_state: dict[str, Any] = {
        "expected_token": "ha-long-lived-secret-token-xyz",
        "offline": False,
        "rest_calls": [],
        "states": [
            {
                "entity_id": "binary_sensor.front_door_contact",
                "state": "on",
                "attributes": {"friendly_name": "Front Door", "device_class": "door"},
            }
        ],
    }

    with TestClient(app) as client:
        svc = HomeAssistantIntegrationService(
            settings=settings.home_assistant,
            gateway=app.state.integration_gateway,
            client=HomeAssistantLocalClient(
                settings=settings.home_assistant,
                gateway=app.state.integration_gateway,
                http_transport=lambda: _make_ha_http_client(rest_state),
            ),
            smart_repo=app.state.smart_home_repository,
            event_bus=app.state.event_bus,
        )
        app.state.home_assistant_integration = svc
        headers = _login(client, "parent", "DevPassword123!")

        # Sync HA while Gmail remains DISCONNECTED (independent connection states).
        ha_sync = client.post("/api/integrations/home-assistant/sync", headers=headers)
        assert ha_sync.status_code == 200
        assert ha_sync.json()["connected"] is True

        gmail_st = client.get("/api/integrations/gmail/status", headers=headers)
        assert gmail_st.status_code == 200
        assert gmail_st.json()["status"] == "DISCONNECTED"

        # Intelligence inputs reflect HA connected while arrival & emergency policies hold.
        ctx = client.get("/api/v1/intelligence/context", headers=headers)
        assert ctx.status_code == 200
        assert "correlation" in ctx.json()
        intel_inputs = asyncio.run(
            app.state.intelligence_engine._collect_inputs(now_utc=app.state.home_assistant_integration._utc_now_fn())
        )
        assert intel_inputs.ha_connected is True
        assert intel_inputs.ha_mode == "HOME_ASSISTANT_LIVE"


def test_ha_env_settings_meross_discovery_allowlist_control_and_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: Any,
) -> None:
    """Verify HOMEGUARD_HA_* settings, Meross discovery, allowlist, ON/OFF, errors, & audits."""
    monkeypatch.setenv("HOMEGUARD_HA_ENABLED", "true")
    monkeypatch.setenv("HOMEGUARD_HA_BASE_URL", "http://192.168.64.3")
    monkeypatch.setenv("HOMEGUARD_HA_TOKEN", "meross-super-secret-ha-token")
    monkeypatch.setenv("HOMEGUARD_HA_MEROSS_ENTITY_ID", "switch.living_room_living_room_lamp_0")
    loaded = load_settings()
    assert loaded.home_assistant.enabled is True
    assert loaded.home_assistant.base_url == "http://192.168.64.3"
    assert loaded.home_assistant.token is not None
    assert loaded.home_assistant.token.get_secret_value() == "meross-super-secret-ha-token"
    assert loaded.home_assistant.meross_entity_id == "switch.living_room_living_room_lamp_0"

    settings = _build_settings(
        tmp_path,
        ha=HomeAssistantSettings(
            enabled=True,
            base_url="http://192.168.64.3:80",
            token=SecretStr("ha-meross-token-xyz"),
            ws_reconnect_base_delay_sec=0.05,
            ws_reconnect_max_delay_sec=0.5,
            meross_entity_id=None,  # Prove dynamic discovery without hardcoded name
        ),
    )

    ha_state: dict[str, Any] = {
        "expected_token": "ha-meross-token-xyz",
        "mode": "ok",  # "ok" | "timeout" | "bad_token"
        "services": [],
        "states": [
            {
                "entity_id": "switch.living_room_living_room_lamp_0",
                "state": "on",
                "attributes": {"friendly_name": "Living room lamp 0", "device_class": "outlet"},
                "last_updated": "2026-12-24T05:00:00Z",
            },
            {
                "entity_id": "switch.living_room_ac_power",
                "state": "off",
                "attributes": {"friendly_name": "Living Room AC Power"},
                "last_updated": "2026-12-24T05:00:00Z",
            },
        ],
    }

    def _switch_http_client() -> httpx.AsyncClient:
        def _handler(request: httpx.Request) -> httpx.Response:
            if request.headers.get("Authorization") != f"Bearer {ha_state['expected_token']}":
                return httpx.Response(401, json={"message": "Unauthorized"})
            if ha_state["mode"] == "timeout":
                raise httpx.ReadTimeout("HA request timed out", request=request)
            url = str(request.url)
            if url.endswith("/api/"):
                return httpx.Response(200, json={"message": "API running."})
            if url.endswith("/api/config"):
                return httpx.Response(
                    200,
                    json={"location_name": "Home VM", "version": "2026.12.3", "time_zone": "UTC"},
                )
            if url.endswith("/api/states"):
                return httpx.Response(200, json=ha_state["states"])
            if url.endswith("/api/services/switch/turn_off"):
                body = json.loads(request.content.decode("utf-8"))
                eid = body["entity_id"]
                ha_state["services"].append(("turn_off", eid))
                for it in ha_state["states"]:
                    if it["entity_id"] == eid:
                        it["state"] = "off"
                return httpx.Response(200, json=[])
            if url.endswith("/api/services/switch/turn_on"):
                body = json.loads(request.content.decode("utf-8"))
                eid = body["entity_id"]
                ha_state["services"].append(("turn_on", eid))
                for it in ha_state["states"]:
                    if it["entity_id"] == eid:
                        it["state"] = "on"
                return httpx.Response(200, json=[])
            for it in ha_state["states"]:
                if url.endswith(f"/api/states/{it['entity_id']}"):
                    return httpx.Response(200, json=it)
            return httpx.Response(404, json={"message": "Not found"})

        return httpx.AsyncClient(transport=httpx.MockTransport(_handler))

    app = create_app(settings)
    with TestClient(app) as client:
        svc = HomeAssistantIntegrationService(
            settings=settings.home_assistant,
            gateway=app.state.integration_gateway,
            client=HomeAssistantLocalClient(
                settings=settings.home_assistant,
                gateway=app.state.integration_gateway,
                http_transport=_switch_http_client,
            ),
            smart_repo=app.state.smart_home_repository,
            event_bus=app.state.event_bus,
        )
        app.state.home_assistant_integration = svc

        # 1) Unauthenticated rejected
        assert client.get("/api/integrations/home-assistant/switches").status_code == 401

        headers = _login(client, "parent", "DevPassword123!")

        # 2) Dynamic discovery finds Meross MSS110 outlet switch without hardcoded name
        disc = client.get(
            "/api/integrations/home-assistant/switches?sync=true",
            headers=headers,
        )
        assert disc.status_code == 200
        switches = disc.json()["switches"]
        lamp = next(
            s for s in switches if s["entity_id"] == "switch.living_room_living_room_lamp_0"
        )
        ac_sw = next(s for s in switches if s["entity_id"] == "switch.living_room_ac_power")
        assert lamp["is_meross_candidate"] is True
        assert lamp["allowlisted"] is False
        assert ac_sw["is_meross_candidate"] is False
        assert "ha-meross-token-xyz" not in json.dumps(disc.json())

        # 3) Non-allowlisted switch rejected (403) + AI-initiated switch blocked
        assert (
            client.post(
                "/api/integrations/home-assistant/switches/switch.living_room_living_room_lamp_0/control",
                headers=headers,
                json={"action": "turn_off"},
            ).status_code
            == 403
        )
        with pytest.raises(Exception, match="prohibited"):
            asyncio.run(
                svc.execute_switch_action(
                    entity_id="switch.living_room_living_room_lamp_0",
                    action="turn_off",
                    actor_id="ai-guide",
                    actor_role=app.state.auth_session_store._sessions[
                        next(iter(app.state.auth_session_store._sessions))
                    ].role,
                    initiated_by_ai=True,
                )
            )

        # 4) Missing CSRF and Caregiver role rejected (403)
        assert (
            client.post(
                "/api/integrations/home-assistant/switches/switch.living_room_living_room_lamp_0/allowlist",
                json={"allowed": True},
            ).status_code
            == 403
        )
        cg_res = client.post(
            "/api/v1/auth/accounts",
            headers=headers,
            json={"username": "cg-ha", "password": "CaregiverPass123!", "role": "CAREGIVER"},
        )
        assert cg_res.status_code == 201
        client.post("/api/v1/auth/logout", headers=headers)
        cg_headers = _login(client, "cg-ha", "CaregiverPass123!")
        assert (
            client.post(
                "/api/integrations/home-assistant/switches/switch.living_room_living_room_lamp_0/control",
                headers=cg_headers,
                json={"action": "turn_off"},
            ).status_code
            == 403
        )
        client.post("/api/v1/auth/logout", headers=cg_headers)
        headers = _login(client, "parent", "DevPassword123!")

        # 5) Parent allowlists lamp switch & step-up is enforced before control
        al = client.post(
            "/api/integrations/home-assistant/switches/switch.living_room_living_room_lamp_0/allowlist",
            headers=headers,
            json={"allowed": True},
        )
        assert al.status_code == 200
        assert "switch.living_room_living_room_lamp_0" in al.json()["allowed_switch_entity_ids"]

        for sess in app.state.auth_session_store._sessions.values():
            sess.step_up_at_sec = None
        no_step = client.post(
            "/api/integrations/home-assistant/switches/switch.living_room_living_room_lamp_0/control",
            headers=headers,
            json={"action": "turn_off"},
        )
        assert no_step.status_code == 403 and no_step.json()["detail"] == "STEP_UP_REQUIRED"

        assert (
            client.post(
                "/api/v1/auth/step-up",
                headers=headers,
                json={"password": "DevPassword123!"},
            ).status_code
            == 200
        )

        # 6) Authorized turn_off & turn_on work cleanly & write audit logs; AC remains blocked
        off_res = client.post(
            "/api/integrations/home-assistant/switches/switch.living_room_living_room_lamp_0/control",
            headers=headers,
            json={"action": "turn_off"},
        )
        assert off_res.status_code == 200
        assert off_res.json()["switch"]["state"] == "off"
        on_res = client.post(
            "/api/integrations/home-assistant/switches/switch.living_room_living_room_lamp_0/control",
            headers=headers,
            json={"action": "turn_on"},
        )
        assert on_res.status_code == 200
        assert on_res.json()["switch"]["state"] == "on"
        assert ha_state["services"] == [
            ("turn_off", "switch.living_room_living_room_lamp_0"),
            ("turn_on", "switch.living_room_living_room_lamp_0"),
        ]
        # Non-allowlisted AC switch remains blocked
        assert (
            client.post(
                "/api/integrations/home-assistant/switches/switch.living_room_ac_power/control",
                headers=headers,
                json={"action": "turn_off"},
            ).status_code
            == 403
        )

        # 7) Unavailable device returns 503 safely
        ha_state["states"][0]["state"] = "unavailable"
        assert (
            client.get(
                "/api/integrations/home-assistant/switches?sync=true",
                headers=headers,
            ).status_code
            == 200
        )
        unavail = client.post(
            "/api/integrations/home-assistant/switches/switch.living_room_living_room_lamp_0/control",
            headers=headers,
            json={"action": "turn_off"},
        )
        assert unavail.status_code == 503

        # 8) Connection timeout & invalid token fail cleanly while emergency workflow stays alive
        ha_state["states"][0]["state"] = "on"
        client.get("/api/integrations/home-assistant/switches?sync=true", headers=headers)
        ha_state["mode"] = "timeout"
        to_res = client.post(
            "/api/integrations/home-assistant/switches/switch.living_room_living_room_lamp_0/control",
            headers=headers,
            json={"action": "turn_off"},
        )
        assert to_res.status_code == 503

        ha_state["mode"] = "ok"
        ha_state["expected_token"] = "rotated-different-token"
        bad_tok = client.post(
            "/api/integrations/home-assistant/switches/switch.living_room_living_room_lamp_0/control",
            headers=headers,
            json={"action": "turn_off"},
        )
        assert bad_tok.status_code == 502

        # Emergency simulator trigger remains 100% functional during HA failure
        em_res = client.post(
            "/dev/simulator/safety/emergency",
            json={"hold_duration_ms": 3100},
        )
        assert em_res.status_code == 200
        assert em_res.json()["active"] is True

        # Audit logs recorded allowlist & switch control + denial actions
        audits = {
            a["action"]
            for a in client.get("/api/v1/audit-logs", headers=headers).json()
        }
        assert {
            "HA_SWITCH_ALLOWLIST_UPDATED",
            "HA_SWITCH_CONTROL",
            "HA_SWITCH_CONTROL_DENIED",
            "HA_SWITCH_CONTROL_FAILED",
        }.issubset(audits)

    err_logs = capsys.readouterr().err
    assert "ha-meross-token-xyz" not in err_logs
    assert "meross-super-secret-ha-token" not in err_logs
    assert "rotated-different-token" not in err_logs


def test_full_ha_parity_excluding_robovac_and_ai_proposals(
    tmp_path: Path,
    capsys: Any,
) -> None:
    """Verify full HA parity (ACs, Meross, lights, sensors, weather, cameras), no RoboVac."""
    settings = _build_settings(
        tmp_path,
        ha=HomeAssistantSettings(
            enabled=True,
            base_url="http://192.168.64.3:80",
            token=SecretStr("ha-full-secret-token"),
            ws_reconnect_base_delay_sec=0.05,
            ws_reconnect_max_delay_sec=0.5,
        ),
    )

    ha_state: dict[str, Any] = {
        "service_calls": [],
        "states": [
            {
                "entity_id": "climate.living_room_ac",
                "state": "heat",
                "attributes": {
                    "friendly_name": "PIANO_ROOM",
                    "hvac_action": "heating",
                    "current_temperature": 21.0,
                    "temperature": 20.0,
                    "min_temp": 7,
                    "max_temp": 35,
                    "target_temp_step": 1,
                    "temperature_unit": "°C",
                    "hvac_modes": ["fan_only", "dry", "cool", "heat", "heat_cool", "off"],
                    "fan_mode": "1",
                    "fan_modes": ["Auto", "Quiet", "1", "2", "3", "4", "5"],
                    "swing_mode": "3D",
                    "swing_modes": ["Off", "Vertical", "Horizontal", "3D"],
                    "supported_features": 425,
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "climate.living_room_ac1",
                "state": "off",
                "attributes": {
                    "friendly_name": "OFFICE_ROOM",
                    "hvac_action": "off",
                    "current_temperature": 23.0,
                    "temperature": None,
                    "min_temp": 7,
                    "max_temp": 35,
                    "target_temp_step": 1,
                    "temperature_unit": "°C",
                    "hvac_modes": ["fan_only", "dry", "cool", "heat", "heat_cool", "off"],
                    "fan_mode": "Auto",
                    "fan_modes": ["Auto", "Quiet", "1", "2", "3", "4", "5"],
                    "swing_mode": "Off",
                    "swing_modes": ["Off", "Vertical", "Horizontal", "3D"],
                    "supported_features": 425,
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "climate.living_room_ac2",
                "state": "heat",
                "attributes": {
                    "friendly_name": "LIVING_ROOM",
                    "hvac_action": "heating",
                    "current_temperature": 26.0,
                    "temperature": 25.5,
                    "min_temp": 7,
                    "max_temp": 35,
                    "target_temp_step": 1,
                    "temperature_unit": "°C",
                    "hvac_modes": ["fan_only", "dry", "cool", "heat", "heat_cool", "off"],
                    "fan_mode": "Auto",
                    "fan_modes": ["Auto", "Quiet", "1", "2", "3", "4", "5"],
                    "swing_mode": "Horizontal",
                    "swing_modes": ["Off", "Vertical", "Horizontal", "3D"],
                    "supported_features": 425,
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "sensor.living_room_ac_inside_temperature",
                "state": "21.0",
                "attributes": {
                    "friendly_name": "PIANO_ROOM Inside temperature",
                    "device_class": "temperature",
                    "unit_of_measurement": "°C",
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "sensor.living_room_ac_humidity",
                "state": "30.0",
                "attributes": {
                    "friendly_name": "PIANO_ROOM Humidity",
                    "device_class": "humidity",
                    "unit_of_measurement": "%",
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "sensor.living_room_ac_compressor_estimated_power_consumption",
                "state": "0.21",
                "attributes": {
                    "friendly_name": "PIANO_ROOM Compressor estimated power consumption",
                    "device_class": "power",
                    "unit_of_measurement": "kW",
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "sensor.living_room_ac_energy_consumption_today",
                "state": "2.2",
                "attributes": {
                    "friendly_name": "PIANO_ROOM Energy consumption (today)",
                    "device_class": "energy",
                    "unit_of_measurement": "kWh",
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "sensor.living_room_ac2_compressor_estimated_power_consumption",
                "state": "0.35",
                "attributes": {
                    "friendly_name": "LIVING_ROOM Power",
                    "device_class": "power",
                    "unit_of_measurement": "kW",
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "sensor.living_room_ac2_energy_consumption_today",
                "state": "4.1",
                "attributes": {
                    "friendly_name": "LIVING_ROOM Energy",
                    "device_class": "energy",
                    "unit_of_measurement": "kWh",
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "switch.living_room_ac_power",
                "state": "on",
                "attributes": {"friendly_name": "PIANO_ROOM Power"},
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "switch.living_room_living_room_lamp_0",
                "state": "on",
                "attributes": {"friendly_name": "Living room lamp 0", "device_class": "outlet"},
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "light.living_room_living_room_lamp_dnd",
                "state": "on",
                "attributes": {
                    "friendly_name": "Living room lamp Dnd",
                    "color_mode": "onoff",
                    "supported_color_modes": ["onoff"],
                    "supported_features": 0,
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "light.hall_ceiling_rgb",
                "state": "on",
                "attributes": {
                    "friendly_name": "Hallway Ceiling Light",
                    "color_mode": "rgb",
                    "brightness": 204,
                    "color_temp_kelvin": 3500,
                    "min_color_temp_kelvin": 2200,
                    "max_color_temp_kelvin": 6000,
                    "rgb_color": [255, 200, 120],
                    "supported_color_modes": ["color_temp", "rgb"],
                    "supported_features": 0,
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "sensor.living_room_living_room_lamp_signal_strength",
                "state": "100.0",
                "attributes": {
                    "friendly_name": "Living room lamp Signal strength",
                    "unit_of_measurement": "%",
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "camera.entry_porch_cam",
                "state": "idle",
                "attributes": {
                    "friendly_name": "Entry Porch Camera",
                    "motion_detection": True,
                    "supported_features": 2,
                    "entity_picture": "/api/camera_proxy/secret-token-image",
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            # RoboVac entities MUST be completely excluded
            {
                "entity_id": "vacuum.robovac",
                "state": "error",
                "attributes": {"friendly_name": "RoboVac", "error": "IP Address not set"},
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "sensor.robovac_battery",
                "state": "unavailable",
                "attributes": {"friendly_name": "RoboVac Battery", "device_class": "battery"},
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "weather.home",
                "state": "partlycloudy",
                "attributes": {
                    "friendly_name": "Home",
                    "temperature": 7.4,
                    "humidity": 73,
                    "pressure": 1024.0,
                    "wind_speed": 9.0,
                    "uv_index": 0.0,
                    "supported_features": 3,
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "zone.home",
                "state": "0",
                "attributes": {
                    "friendly_name": "Home",
                    "latitude": 35.6755937,
                    "longitude": 139.8551678,
                },
                "last_updated": "2026-12-24T10:50:00Z",
            },
            {
                "entity_id": "person.sidsidhi",
                "state": "unknown",
                "attributes": {"friendly_name": "PrivatePersonName", "user_id": "u-secret-99"},
                "last_updated": "2026-12-24T10:50:00Z",
            },
        ],
    }

    def _full_http_client() -> httpx.AsyncClient:
        def _handler(request: httpx.Request) -> httpx.Response:
            if request.headers.get("Authorization") != "Bearer ha-full-secret-token":
                return httpx.Response(401, json={"message": "Unauthorized"})
            url = str(request.url)
            if url.endswith("/api/config"):
                return httpx.Response(200, json={"version": "2026.12.3", "location_name": "Home"})
            if url.endswith("/api/states"):
                return httpx.Response(200, json=ha_state["states"])
            if "/api/states/" in url:
                eid = url.rsplit("/api/states/", 1)[1]
                for st in ha_state["states"]:
                    if st["entity_id"] == eid:
                        return httpx.Response(200, json=st)
                return httpx.Response(404, json={"message": "Not found"})
            if "/api/services/weather/get_forecasts" in url:
                body = json.loads(request.content.decode("utf-8"))
                ftype = body.get("type", "daily")
                fc = (
                    [
                        {
                            "condition": "rainy",
                            "datetime": "2026-12-25T03:00:00+00:00",
                            "temperature": 7.1,
                            "templow": 4.0,
                            "humidity": 92,
                        }
                    ]
                    if ftype == "daily"
                    else [
                        {
                            "condition": "partlycloudy",
                            "datetime": "2026-12-24T15:00:00+00:00",
                            "temperature": 6.5,
                            "humidity": 75,
                        }
                    ]
                )
                return httpx.Response(
                    200,
                    json={
                        "changed_states": [],
                        "service_response": {"weather.home": {"forecast": fc}},
                    },
                )
            if "/api/services/" in url:
                tail = url.split("/api/services/", 1)[1]
                domain, svc = tail.split("/", 1)
                body = json.loads(request.content.decode("utf-8"))
                eid = body["entity_id"]
                ha_state["service_calls"].append((domain, svc, eid, body))
                for st in ha_state["states"]:
                    if st["entity_id"] == eid:
                        if domain == "climate":
                            if svc == "set_temperature":
                                st["attributes"]["temperature"] = body["temperature"]
                            elif svc == "set_hvac_mode":
                                st["state"] = body["hvac_mode"]
                            elif svc == "set_fan_mode":
                                st["attributes"]["fan_mode"] = body["fan_mode"]
                            elif svc == "set_swing_mode":
                                st["attributes"]["swing_mode"] = body["swing_mode"]
                            elif svc == "turn_off":
                                st["state"] = "off"
                            elif svc == "turn_on":
                                st["state"] = "heat"
                        elif domain == "switch":
                            st["state"] = (
                                "off"
                                if (svc == "turn_off" or (svc == "toggle" and st["state"] == "on"))
                                else "on"
                            )
                        elif domain == "light":
                            if svc == "turn_off" or (svc == "toggle" and st["state"] == "on"):
                                st["state"] = "off"
                            else:
                                st["state"] = "on"
                                if "brightness_pct" in body:
                                    st["attributes"]["brightness"] = round(
                                        body["brightness_pct"] * 255 / 100
                                    )
                                if "color_temp_kelvin" in body:
                                    st["attributes"]["color_temp_kelvin"] = body[
                                        "color_temp_kelvin"
                                    ]
                                if "rgb_color" in body:
                                    st["attributes"]["rgb_color"] = body["rgb_color"]
                        elif domain == "camera":
                            if svc == "disable_motion_detection":
                                st["attributes"]["motion_detection"] = False
                            elif svc == "enable_motion_detection":
                                st["attributes"]["motion_detection"] = True
                            elif svc == "turn_off":
                                st["state"] = "off"
                            elif svc == "turn_on":
                                st["state"] = "idle"
                return httpx.Response(200, json=[])
            return httpx.Response(200, json={"message": "API running."})

        return httpx.AsyncClient(transport=httpx.MockTransport(_handler))

    app = create_app(settings)
    with TestClient(app) as client:
        ha_svc = app.state.home_assistant_integration
        ha_svc._client._http_transport = _full_http_client

        headers = _login(client, "parent", "DevPassword123!")
        assert (
            client.post(
                "/api/v1/auth/step-up",
                headers=headers,
                json={"password": "DevPassword123!"},
            ).status_code
            == 200
        )

        # 1) Sync: RoboVac & Cameras completely excluded; forecasts, rooms & capabilities synced
        sync_res = client.post("/api/integrations/home-assistant/sync", headers=headers)
        assert sync_res.status_code == 200
        snap = sync_res.json()
        assert "vacuums" not in snap
        assert all("robovac" not in e["entity_id"].lower() for e in snap["discovered_entities"])
        assert all(not e["entity_id"].startswith("vacuum.") for e in snap["discovered_entities"])
        assert all(not e["entity_id"].startswith("camera.") for e in snap["discovered_entities"])
        assert len(snap["cameras"]) == 0
        assert len(snap["climates"]) == 3
        assert len(snap["lights"]) == 2
        assert snap["weather"]["daily_forecast"][0]["condition"] == "rainy"
        assert snap["weather"]["hourly_forecast"][0]["temperature"] == 6.5
        room_names = [r["room"] for r in snap["rooms"]]
        assert {"Piano Room", "Office Room", "Living Room", "Hallway"}.issubset(set(room_names))
        sw_by_id = {s["entity_id"]: s for s in snap["switches"]}
        assert sw_by_id["switch.living_room_ac_power"]["power_kw"] == pytest.approx(0.21)
        assert sw_by_id["switch.living_room_ac_power"]["energy_kwh_today"] == pytest.approx(2.2)
        assert (
            client.get("/api/integrations/home-assistant/vacuums", headers=headers).status_code
            == 404
        )
        assert (
            client.get("/api/integrations/home-assistant/cameras", headers=headers).status_code
            == 404
        )

        # Privacy redaction across coordinates, user_id, and camera stream/entity_picture
        snap_text = json.dumps(snap)
        assert "35.6755937" not in snap_text
        assert "139.8551678" not in snap_text
        assert "u-secret-99" not in snap_text
        assert "PrivatePersonName" not in snap_text
        assert "secret-token-image" not in snap_text

        # 2) Full climate capability parity + dynamic validation
        assert (
            client.post(
                "/api/integrations/home-assistant/entities/vacuum.robovac/allowlist",
                headers=headers,
                json={"allowed": True},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/integrations/home-assistant/entities/climate.living_room_ac/allowlist",
                headers=headers,
                json={"allowed": True},
            ).status_code
            == 200
        )
        for body in (
            {"action": "set_hvac_mode", "hvac_mode": "cool"},
            {"action": "set_fan_mode", "fan_mode": "Quiet"},
            {"action": "set_swing_mode", "swing_mode": "Vertical"},
        ):
            r = client.post(
                "/api/integrations/home-assistant/climate/climate.living_room_ac/control",
                headers=headers,
                json=body,
            )
            assert r.status_code == 200
        assert (
            client.post(
                "/api/integrations/home-assistant/climate/climate.living_room_ac/control",
                headers=headers,
                json={"action": "set_preset_mode", "preset_mode": "eco"},
            ).status_code
            == 400
        )

        # 3) Dynamic Light capability parity (onoff-only DND rejects brightness; RGB/CCT works)
        for lid in (
            "light.living_room_living_room_lamp_dnd",
            "light.hall_ceiling_rgb",
        ):
            assert (
                client.post(
                    f"/api/integrations/home-assistant/entities/{lid}/allowlist",
                    headers=headers,
                    json={"allowed": True},
                ).status_code
                == 200
            )
        assert (
            client.post(
                "/api/integrations/home-assistant/lights/light.living_room_living_room_lamp_dnd/control",
                headers=headers,
                json={"action": "turn_on", "brightness_pct": 50},
            ).status_code
            == 400
        )
        rgb_ok = client.post(
            "/api/integrations/home-assistant/lights/light.hall_ceiling_rgb/control",
            headers=headers,
            json={
                "action": "turn_on",
                "brightness_pct": 60,
                "color_temp_kelvin": 3000,
                "rgb_color": [120, 180, 255],
            },
        )
        assert rgb_ok.status_code == 200
        assert rgb_ok.json()["light"]["brightness_pct"] == 60
        assert rgb_ok.json()["light"]["rgb_color"] == [120, 180, 255]

        # 4) Meross toggle + Camera exclusion check
        assert (
            client.post(
                "/api/integrations/home-assistant/entities/switch.living_room_living_room_lamp_0/allowlist",
                headers=headers,
                json={"allowed": True},
            ).status_code
            == 200
        )
        tog = client.post(
            "/api/integrations/home-assistant/switches/switch.living_room_living_room_lamp_0/control",
            headers=headers,
            json={"action": "toggle"},
        )
        assert tog.status_code == 200 and tog.json()["switch"]["state"] == "off"

        assert (
            client.post(
                "/api/integrations/home-assistant/entities/camera.entry_porch_cam/allowlist",
                headers=headers,
                json={"allowed": True},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/integrations/home-assistant/cameras/camera.entry_porch_cam/control",
                headers=headers,
                json={"action": "disable_motion_detection"},
            ).status_code
            == 404
        )

        # 5) Bidirectional WS state update from HA reflects live in HOMEGUARD snapshot
        ws_frame = {
            "type": "event",
            "event": {
                "event_type": "state_changed",
                "time_fired": "2026-12-24T11:05:00+00:00",
                "context": {"id": "ctx-live-ws-1"},
                "data": {
                    "entity_id": "switch.living_room_living_room_lamp_0",
                    "old_state": {
                        "entity_id": "switch.living_room_living_room_lamp_0",
                        "state": "off",
                        "attributes": {
                            "friendly_name": "Living room lamp 0",
                            "device_class": "outlet",
                        },
                    },
                    "new_state": {
                        "entity_id": "switch.living_room_living_room_lamp_0",
                        "state": "on",
                        "attributes": {
                            "friendly_name": "Living room lamp 0",
                            "device_class": "outlet",
                        },
                        "last_updated": "2026-12-24T11:05:00+00:00",
                    },
                },
            },
        }
        parsed_ws = parse_ws_state_changed_frame(ws_frame)
        assert parsed_ws is not None
        asyncio.run(ha_svc.process_ws_event(parsed_ws))
        sw_list = client.get("/api/integrations/home-assistant/switches", headers=headers).json()[
            "switches"
        ]
        sw_after_ws = {s["entity_id"]: s for s in sw_list}
        assert sw_after_ws["switch.living_room_living_room_lamp_0"]["state"] == "on"

        # 6) AI safety & Companion natural-language climate/fan/light parity via Step-Up proposal
        with pytest.raises(HomeAssistantClientError) as ai_exc:
            asyncio.run(
                ha_svc.execute_climate_action(
                    entity_id="climate.living_room_ac",
                    action="set_temperature",
                    temperature=22.0,
                    actor_id="ai-companion",
                    actor_role=Role.ADMIN_PARENT,
                    initiated_by_ai=True,
                )
            )
        assert ai_exc.value.error_code == "HA_AI_ACTION_PROHIBITED"

        tel_chat = client.post(
            "/api/v1/companion/chat",
            headers=headers,
            json={"message": "What is the weather forecast and PIANO_ROOM temperature today?"},
        )
        assert tel_chat.status_code == 200
        assert "PIANO_ROOM" in tel_chat.json()["reply"]
        assert "Weather (weather.home)" in tel_chat.json()["reply"]

        child_chat = client.post(
            "/api/v1/companion/chat",
            headers=headers,
            json={"message": "Set PIANO_ROOM climate to 22 degrees", "member_audience": "child"},
        )
        assert child_chat.status_code == 200
        assert child_chat.json()["executed_action"] is None
        assert child_chat.json()["proposed_action"]["type"] == "HA_DEVICE_ACTION_REQUIRES_PARENT"

        prop_chat = client.post(
            "/api/v1/companion/chat",
            headers=headers,
            json={"message": "Set PIANO_ROOM climate to 22 degrees", "member_audience": "parent"},
        )
        assert prop_chat.status_code == 200
        pa = prop_chat.json()["proposed_action"]
        assert prop_chat.json()["executed_action"] is None
        assert pa["action_kind"] == "HA_DEVICE_CONTROL"

        applied = client.post(
            "/api/v1/companion/recommendations/apply",
            headers=headers,
            json={"action_kind": pa["action_kind"], "action_payload": pa["action_payload"]},
        )
        assert applied.status_code == 200
        assert applied.json()["entity"]["target_temperature"] == 22.0

        audits = {
            a["action"]
            for a in client.get("/api/v1/audit-logs", headers=headers).json()
        }
        assert {
            "HA_ENTITY_ALLOWLIST_UPDATED",
            "HA_CLIMATE_CONTROL",
            "HA_CLIMATE_CONTROL_DENIED",
            "HA_LIGHT_CONTROL",
            "HA_SWITCH_CONTROL",
        }.issubset(audits)
        assert "HA_CAMERA_CONTROL" not in audits

    assert "ha-full-secret-token" not in capsys.readouterr().err
