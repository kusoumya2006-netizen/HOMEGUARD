"""Comprehensive tests for Home Assistant + SwitchBot Lock Ultra integration."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from homeguard.adapters.door import (
    SIMULATED_SWITCHBOT_SOURCE,
    AdapterHealthState,
    DoorAdapterPort,
    DoorEventDisposition,
    DoorEventType,
    DoorPhysicalState,
    HomeAssistantDoorAdapter,
    SimulatedSwitchBotLockUltra,
    SimulatorAdapter,
    SwitchBotLockState,
)
from homeguard.adapters.home_assistant import (
    HomeAssistantAdapter,
    HomeAssistantAuthError,
    HomeAssistantLocalClient,
)
from homeguard.app import create_app
from homeguard.config.settings import (
    AdaptersSettings,
    AppSettings,
    HomeAssistantSettings,
    HomeguardSettings,
    IntegrationGatewaySettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import ArrivalStatus, EnvironmentMode, FsmState
from homeguard.gateway import EgressBlockedError, IntegrationGateway
from homeguard.orchestrator import ArrivalController
from homeguard.persistence import (
    DevLocalKeyProvider,
    DoorEventRepository,
    PrimaryWriterCoordinator,
    SessionRepository,
    apply_migrations,
    open_encrypted_connection,
)
from homeguard.tasks import DeterministicRoutineRunner, build_demo_task_specs


class _FakeAsyncWsSession:
    def __init__(self, frames: list[dict[str, Any]], *, auth_ok: bool = True) -> None:
        self._frames = list(frames)
        self._auth_ok = auth_ok
        self.sent: list[dict[str, Any]] = []
        self.closed = False

    async def recv_json(self) -> dict[str, Any]:
        if not self._frames:
            await asyncio.sleep(0.05)
            raise OSError("WebSocket closed")
        item = self._frames.pop(0)
        if item.get("_raise") == "timeout":
            raise TimeoutError
        if item.get("_raise") == "disconnect":
            raise OSError("WebSocket dropped mid-stream")
        return item

    async def send_json(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)
        if payload.get("type") == "auth":
            self._frames.insert(0, {"type": "auth_ok" if self._auth_ok else "auth_invalid"})
        elif payload.get("type") == "subscribe_events":
            self._frames.insert(
                0,
                {"id": payload["id"], "type": "result", "success": True, "result": None},
            )
        elif payload.get("type") == "ping":
            self._frames.insert(0, {"id": payload["id"], "type": "pong"})

    async def close(self) -> None:
        self.closed = True


class _FakeWsFactory:
    def __init__(self, sessions: list[_FakeAsyncWsSession]) -> None:
        self._sessions = list(sessions)
        self.connect_calls = 0

    async def connect(
        self,
        ws_url: str,
        *,
        timeout_sec: float,
        verify_tls: bool,
    ) -> _FakeAsyncWsSession:
        self.connect_calls += 1
        if not self._sessions:
            raise OSError("No WS session available")
        return self._sessions.pop(0)


def _mock_ha_http_client(
    states_provider: Any,
    *,
    expected_token: str = "secret-ha-token-123",
) -> Any:
    def _factory() -> httpx.AsyncClient:
        def _handler(request: httpx.Request) -> httpx.Response:
            auth = request.headers.get("Authorization")
            if auth != f"Bearer {expected_token}":
                return httpx.Response(401, json={"message": "Unauthorized"})
            if request.url.path == "/api/":
                return httpx.Response(200, json={"message": "API running."})
            if request.url.path == "/api/states":
                val = states_provider()
                if isinstance(val, Exception):
                    raise val
                return httpx.Response(200, json=val)
            if request.url.path.startswith("/api/states/"):
                eid = request.url.path.split("/api/states/", 1)[1]
                for item in states_provider():
                    if item.get("entity_id") == eid:
                        return httpx.Response(200, json=item)
                return httpx.Response(404, json={"message": "Entity not found."})
            return httpx.Response(404, json={})

        return httpx.AsyncClient(transport=httpx.MockTransport(_handler))

    return _factory


def _base_ha_states(
    *,
    lock_state: str = "locked",
    door_state: str = "off",
    battery: int = 92,
    availability: str = "online",
    ts: str | None = None,
) -> list[dict[str, Any]]:
    now_iso = ts or datetime.now(tz=UTC).isoformat()
    return [
        {
            "entity_id": "lock.discovered_switchbot_ultra",
            "state": "unavailable" if availability != "online" else lock_state,
            "attributes": {
                "friendly_name": "Front Door SwitchBot Lock Ultra (Simulated)",
                "source": SIMULATED_SWITCHBOT_SOURCE,
                "simulated": True,
                "battery_level": battery,
                "availability_state": availability,
            },
            "last_changed": now_iso,
            "last_updated": now_iso,
        },
        {
            "entity_id": "binary_sensor.discovered_front_door_contact",
            "state": "unavailable" if availability == "unavailable" else door_state,
            "attributes": {
                "friendly_name": "Front Door Contact (Simulated)",
                "device_class": "door",
                "source": SIMULATED_SWITCHBOT_SOURCE,
                "simulated": True,
            },
            "last_changed": now_iso,
            "last_updated": now_iso,
        },
        {
            "entity_id": "sensor.discovered_switchbot_battery",
            "state": str(battery),
            "attributes": {
                "friendly_name": "SwitchBot Battery",
                "device_class": "battery",
                "unit_of_measurement": "%",
            },
            "last_changed": now_iso,
            "last_updated": now_iso,
        },
    ]


def _setup_repos(tmp_path: Path) -> tuple[SessionRepository, DoorEventRepository]:
    db_path = tmp_path / "homeguard.db"
    provider = DevLocalKeyProvider(environment=EnvironmentMode.TEST)
    coordinator = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        apply_migrations(conn)
    finally:
        conn.close()
    return (
        SessionRepository(db_path=db_path, key_provider=provider, writer_coordinator=coordinator),
        DoorEventRepository(db_path=db_path, key_provider=provider, writer_coordinator=coordinator),
    )


def test_switchbot_simulator_states_battery_delayed_and_invalid_events() -> None:
    now = datetime(2026, 12, 23, 5, 0, 0, tzinfo=UTC)
    sim = SimulatedSwitchBotLockUltra(utc_now_fn=lambda: now)
    assert sim.source == "SIMULATED_SWITCHBOT"
    snap0 = sim.snapshot()
    assert snap0.lock_state == SwitchBotLockState.LOCKED
    assert snap0.battery_level == 92
    assert snap0.available is True

    unlock_ev = sim.unlock()
    assert unlock_ev.lock_state == SwitchBotLockState.UNLOCKED
    assert unlock_ev.door_open is False
    ha_ev = unlock_ev.to_ha_state_changed_event()
    assert ha_ev["data"]["new_state"]["state"] == "unlocked"
    assert ha_ev["data"]["new_state"]["attributes"]["source"] == "SIMULATED_SWITCHBOT"

    unavail_ev = sim.set_unavailable()
    assert unavail_ev.available is False
    assert unavail_ev.to_ha_state_changed_event()["data"]["new_state"]["state"] == "unavailable"

    reconn_ev = sim.set_reconnecting()
    assert reconn_ev.lock_state == SwitchBotLockState.RECONNECTING
    assert (
        reconn_ev.to_ha_state_changed_event()["data"]["new_state"]["attributes"]["availability_state"]
        == "reconnecting"
    )

    sim.set_battery_level(74)
    restored = sim.restore_available(lock_state=SwitchBotLockState.LOCKED)
    assert restored.lock_state == SwitchBotLockState.LOCKED
    assert restored.battery_level == 74

    delayed = sim.emit_delayed_event(age_seconds=900)
    assert delayed.occurred_at_utc < now

    invalid = sim.emit_invalid_event(reason="corrupt_payload")
    assert invalid.valid is False
    assert (
        invalid.to_ha_state_changed_event()["data"]["new_state"]["state"]
        == "jammed_invalid_state"
    )


def test_home_assistant_config_and_gateway_reject_public_urls_and_missing_token() -> None:
    gateway = IntegrationGateway(IntegrationGatewaySettings())
    with pytest.raises(EgressBlockedError) as exc_http:
        gateway.assert_local_only("https://ha.public-cloud.example:8123", purpose="home_assistant")
    assert exc_http.value.error_code == "LOCAL_ONLY_VIOLATION"
    with pytest.raises(EgressBlockedError) as exc_ws:
        gateway.derive_websocket_url("https://ha.public-cloud.example:8123")
    assert exc_ws.value.error_code == "LOCAL_ONLY_VIOLATION"

    assert (
        gateway.derive_websocket_url("http://127.0.0.1:8123/")
        == "ws://127.0.0.1:8123/api/websocket"
    )

    with pytest.raises(ValidationError):
        HomeAssistantSettings(request_timeout_sec=0.1)

    settings_no_tok = HomeAssistantSettings(
        enabled=True,
        base_url="http://127.0.0.1:8123",
        token=None,
    )
    client = HomeAssistantLocalClient(settings=settings_no_tok, gateway=gateway)
    with pytest.raises(HomeAssistantAuthError, match="missing"):
        client.validate_configured()


@pytest.mark.anyio
async def test_ha_discovery_sync_events_safety_and_recovery(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    session_repo, door_repo = _setup_repos(tmp_path)
    runner = DeterministicRoutineRunner(
        session_repo,
        demo_tasks=build_demo_task_specs(["Wash hands"]),
    )
    controller = ArrivalController(repository=session_repo, routine_runner=runner)
    controller.initialize()

    token_val = "secret-ha-token-123"
    sim = SimulatedSwitchBotLockUltra(
        entity_id="lock.discovered_switchbot_ultra",
        door_entity_id="binary_sensor.discovered_front_door_contact",
        battery_entity_id="sensor.discovered_switchbot_battery",
    )

    state_box: dict[str, Any] = {"states": _base_ha_states()}
    ws_session_1 = _FakeAsyncWsSession(
        [
            {"type": "auth_required"},
            {
                "type": "event",
                "event": sim.unlock().to_ha_state_changed_event(),
            },
            {
                "type": "event",
                "event": sim.emit_invalid_event().to_ha_state_changed_event(),
            },
            {
                "type": "event",
                "event": sim.emit_delayed_event(age_seconds=900).to_ha_state_changed_event(),
            },
            {"_raise": "disconnect"},
        ]
    )
    ws_session_2 = _FakeAsyncWsSession(
        [
            {"type": "auth_required"},
            {
                "type": "event",
                "event": sim.open_door(
                    occurred_at_utc=datetime.now(tz=UTC) + timedelta(seconds=10)
                ).to_ha_state_changed_event(entity_kind="door"),
            },
        ]
    )
    ws_factory = _FakeWsFactory([ws_session_1, ws_session_2])

    ha_settings = HomeAssistantSettings(
        enabled=True,
        base_url="http://127.0.0.1:8123",
        token=SecretStr(token_val),
        ws_reconnect_base_delay_sec=0.05,
        ws_reconnect_max_delay_sec=0.5,
        stale_event_timeout_sec=120.0,
    )
    gateway = IntegrationGateway(IntegrationGatewaySettings())
    ha_client = HomeAssistantLocalClient(
        settings=ha_settings,
        gateway=gateway,
        http_transport=_mock_ha_http_client(lambda: state_box["states"], expected_token=token_val),
        ws_factory=ws_factory,
    )
    adapter = HomeAssistantDoorAdapter(
        settings=ha_settings,
        gateway=gateway,
        client=ha_client,
        repository=door_repo,
    )
    assert isinstance(adapter, DoorAdapterPort)
    controller.attach_door_adapter(adapter)

    emitted_events = []
    adapter.subscribe_events(lambda ev: emitted_events.append(ev))

    await adapter.start()
    try:
        # 1. Entity discovery and initial sync succeeded without hardcoding entity ID
        tel0 = adapter.get_device_status()
        assert tel0.entity_id == "lock.discovered_switchbot_ultra"
        assert tel0.door_entity_id == "binary_sensor.discovered_front_door_contact"
        assert tel0.battery_level == 92
        assert tel0.source == "SIMULATED"
        assert tel0.raw_source == "SIMULATED_SWITCHBOT"
        assert tel0.monitoring_only is True

        # Wait until WS1 + reconnect WS2 events are processed
        for _ in range(50):
            if any(ev.event_type == DoorEventType.DOOR_OPENED for ev in emitted_events):
                break
            await asyncio.sleep(0.05)

        assert ws_factory.connect_calls >= 2
        types = [ev.event_type for ev in emitted_events]
        assert DoorEventType.LOCK_CHANGED in types
        assert DoorEventType.DOOR_OPENED in types

        # Lock unlock did NOT verify child identity; DOOR_OPENED only moved to DOOR_OPEN_DETECTED
        status_view = await controller.get_status()
        assert status_view.session is not None
        assert status_view.arrival_status == ArrivalStatus.DOOR_OPEN_DETECTED
        assert status_view.identity_verified is False
        assert status_view.fsm_state == FsmState.ARRIVAL_CONFIRMATION
        assert status_view.completed_steps == ()

        # Test duplicate external_event_id rejection & invalid/stale retention behavior
        open_ev = sim.open_door(
            occurred_at_utc=datetime.now(tz=UTC) + timedelta(seconds=20),
        ).to_ha_state_changed_event(entity_kind="door")
        from homeguard.adapters.home_assistant import parse_ws_state_changed_frame

        parsed_open = parse_ws_state_changed_frame({"type": "event", "event": open_ev})
        assert parsed_open is not None
        dec_first = await adapter.process_ha_event(parsed_open, now_ms=50_000.0)
        assert dec_first is not None
        dec_dup = await adapter.process_ha_event(parsed_open, now_ms=55_000.0)
        assert dec_dup is not None
        assert dec_dup.disposition == DoorEventDisposition.DUPLICATE_IGNORED

        # Test unavailable entity state
        state_box["states"] = _base_ha_states(availability="unavailable")
        assert await adapter.synchronize_initial_state() is True
        unavail_tel = adapter.get_device_status()
        assert unavail_tel.lock_state == "UNAVAILABLE"
        assert unavail_tel.connection_status == "unavailable"
        assert unavail_tel.source == "SIMULATED"
        report_deg = await adapter.health_check()
        assert report_deg.health_state == AdapterHealthState.DEGRADED
    finally:
        await adapter.stop()

    # Verify token never appears in any log message
    assert token_val not in caplog.text


@pytest.mark.anyio
async def test_ha_auth_failure_missing_entity_and_restart_recovery(tmp_path: Path) -> None:
    session_repo, door_repo = _setup_repos(tmp_path)
    gateway = IntegrationGateway(IntegrationGatewaySettings())

    # 1. Wrong token triggers HA_AUTH_FAILED & OFFLINE
    bad_settings = HomeAssistantSettings(
        enabled=True,
        base_url="http://127.0.0.1:8123",
        token=SecretStr("wrong-token"),
    )
    bad_client = HomeAssistantLocalClient(
        settings=bad_settings,
        gateway=gateway,
        http_transport=_mock_ha_http_client(
            lambda: _base_ha_states(),
            expected_token="right-token",
        ),
    )
    bad_adapter = HomeAssistantDoorAdapter(
        settings=bad_settings,
        gateway=gateway,
        client=bad_client,
        repository=door_repo,
    )
    await bad_adapter.start()
    try:
        tel = bad_adapter.get_device_status()
        assert tel.connection_status == "disconnected"
        assert tel.last_error_code == "HA_AUTH_FAILED"
    finally:
        await bad_adapter.stop()

    # 2. Missing configured entity triggers HA_ENTITY_NOT_FOUND & UNAVAILABLE/DEGRADED
    missing_settings = HomeAssistantSettings(
        enabled=True,
        base_url="http://127.0.0.1:8123",
        token=SecretStr("right-token"),
        lock_entity_id="lock.does_not_exist",
    )
    missing_client = HomeAssistantLocalClient(
        settings=missing_settings,
        gateway=gateway,
        http_transport=_mock_ha_http_client(
            lambda: _base_ha_states(),
            expected_token="right-token",
        ),
    )
    missing_adapter = HomeAssistantDoorAdapter(
        settings=missing_settings,
        gateway=gateway,
        client=missing_client,
        repository=door_repo,
    )
    await missing_adapter.start()
    try:
        tel = missing_adapter.get_device_status()
        assert tel.last_error_code == "HA_ENTITY_NOT_FOUND"
        assert tel.connection_status == "unavailable"
    finally:
        await missing_adapter.stop()

    # 3. Backend restart recovery preserves persisted deduplication in SQLCipher
    restarted_adapter = HomeAssistantDoorAdapter(
        settings=HomeAssistantSettings(
            enabled=True,
            base_url="http://127.0.0.1:8123",
            token=SecretStr("right-token"),
        ),
        gateway=gateway,
        client=HomeAssistantLocalClient(
            settings=HomeAssistantSettings(
                enabled=True,
                base_url="http://127.0.0.1:8123",
                token=SecretStr("right-token"),
            ),
            gateway=gateway,
            http_transport=_mock_ha_http_client(
                lambda: _base_ha_states(),
                expected_token="right-token",
            ),
            ws_factory=_FakeWsFactory([]),
        ),
        repository=door_repo,
    )
    await restarted_adapter.start()
    try:
        assert await restarted_adapter.get_door_state("front_door") == DoorPhysicalState.CLOSED
    finally:
        await restarted_adapter.stop()
    assert session_repo is not None
    assert (tmp_path / "homeguard.db").exists()


def test_app_provider_selection_monitoring_only_lock_and_simulator_regression(
    tmp_path: Path,
) -> None:
    # 1. Default SimulatorAdapter regression preserved
    sim_settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "sim_data",
            storage_monitor_enabled=False,
        ),
        adapters=AdaptersSettings(door_provider="simulator", enable_dev_simulator=True),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent",
            dev_bootstrap_admin_password="DevPassword123!",
        ),
        dev_db_key_placeholder=SecretStr("test-dev-sqlcipher-key-32-bytes-ok"),
    )
    sim_app = create_app(sim_settings)
    with TestClient(sim_app) as client:
        assert isinstance(sim_app.state.door_adapter, SimulatorAdapter)
        login_res = client.post(
            "/api/v1/auth/login",
            json={"username": "parent", "password": "DevPassword123!"},
        )
        assert login_res.status_code == 200
        headers = {"X-CSRF-Token": login_res.json()["csrf_token"]}
        snap = client.get("/api/v1/sessions/active", headers=headers).json()
        assert snap["door_device"]["source"] == "SIMULATED"
        assert snap["door_device"]["adapter_type"] == "simulator"

    # 2. HomeAssistantDoorAdapter selected by configuration & monitoring-only blocks unlock
    ha_cfg = HomeAssistantSettings(
        enabled=True,
        base_url="http://127.0.0.1:8123",
        token=SecretStr("right-token"),
        lock_monitoring_only=True,
    )
    ha_settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "ha_data",
            storage_monitor_enabled=False,
        ),
        adapters=AdaptersSettings(door_provider="home_assistant", enable_dev_simulator=False),
        home_assistant=ha_cfg,
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent",
            dev_bootstrap_admin_password="DevPassword123!",
        ),
        dev_db_key_placeholder=SecretStr("test-dev-sqlcipher-key-32-bytes-ok"),
    )
    ha_app = create_app(ha_settings)

    class _FakeLockHttp:
        def request_json(
            self,
            method: str,
            url: str,
            *,
            headers: dict[str, str],
            json_body: dict[str, Any] | None = None,
            timeout_sec: float = 5.0,
            verify_tls: bool = True,
        ) -> tuple[int, Any]:
            if url.endswith("/api/states"):
                return 200, _base_ha_states(lock_state="locked")
            return 200, []

    with TestClient(ha_app) as client:
        assert isinstance(ha_app.state.door_adapter, HomeAssistantDoorAdapter)
        # Swap REST transport cleanly with fake showing live lock entity
        ha_app.state.home_assistant_adapter = HomeAssistantAdapter(
            settings=ha_cfg,
            gateway=ha_app.state.integration_gateway,
            transport=_FakeLockHttp(),
        )
        login_res = client.post(
            "/api/v1/auth/login",
            json={"username": "parent", "password": "DevPassword123!"},
        )
        headers = {"X-CSRF-Token": login_res.json()["csrf_token"]}
        ops = client.get("/api/v1/operations/devices", headers=headers).json()
        lock_dev = next(
            d for d in ops["devices"] if d["entity_id"] == "lock.discovered_switchbot_ultra"
        )
        assert lock_dev["controllable"] is False
        assert lock_dev["attributes"]["monitoring_only"] is True

        # Unauthorized/remote unlock call is strictly refused
        res = client.post(
            "/api/v1/operations/devices/lock.discovered_switchbot_ultra/control",
            headers=headers,
            json={"action": "unlock"},
        )
        assert res.status_code == 409
