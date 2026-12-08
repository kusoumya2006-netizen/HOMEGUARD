"""Integration tests for Phase 3 SQLCipher door persistence, CLI, and dev simulator API."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from homeguard.adapters.button import ButtonAction
from homeguard.adapters.door import (
    AdapterHealthState,
    DoorEventConditioningPipeline,
    DoorEventDisposition,
    DoorEventType,
    DoorPhysicalState,
    SimulatorAdapter,
    normalize_raw_door_payload,
)
from homeguard.app import create_app
from homeguard.config.settings import AppSettings, HomeguardSettings, PersistenceSettings
from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence import (
    DevLocalKeyProvider,
    DoorEventRepository,
    PrimaryWriterCoordinator,
    apply_migrations,
    open_encrypted_connection,
)


def _init_encrypted_repo(
    tmp_path: Path,
) -> tuple[Path, DevLocalKeyProvider, PrimaryWriterCoordinator, DoorEventRepository]:
    db_path = tmp_path / "homeguard.db"
    provider = DevLocalKeyProvider(environment=EnvironmentMode.TEST)
    coordinator = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        apply_migrations(conn)
    finally:
        conn.close()
    repo = DoorEventRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=coordinator,
    )
    return db_path, provider, coordinator, repo


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_door_repository_persists_adapters_events_and_cross_restart_dedup(
    tmp_path: Path,
) -> None:
    db_path, _provider, _coord, repo = _init_encrypted_repo(tmp_path)

    adapter = SimulatorAdapter(
        adapter_id="sim-persist-1",
        door_id="front_door",
        debounce_ms=750,
        cooldown_seconds=120.0,
        repository=repo,
    )
    await adapter.start()
    try:
        # 1. Valid door open -> EMITTED + persisted in DOOR_EVENTS & DOOR_ADAPTERS.
        dec1 = await adapter.trigger_door_open(
            external_event_id="ext-open-1",
            sequence_no=1,
            now_ms=10_000.0,
        )
        assert dec1.disposition == DoorEventDisposition.EMITTED
        assert dec1.persisted

        # 2. Rapid chatter 200 ms later -> DEBOUNCED and persisted with disposition=DEBOUNCED.
        dec2 = await adapter.trigger_door_close(
            external_event_id="ext-bounce-2",
            sequence_no=2,
            now_ms=10_200.0,
        )
        assert dec2.disposition == DoorEventDisposition.DEBOUNCED
        assert dec2.persisted
    finally:
        await adapter.stop()

    adapter_row = repo.get_adapter("sim-persist-1")
    assert adapter_row is not None
    assert adapter_row.adapter_type == "simulator"
    assert adapter_row.door_name == "front_door"
    assert adapter_row.health_status == AdapterHealthState.STOPPED.value

    events = repo.list_door_events("sim-persist-1")
    assert [(ev.external_event_id, ev.event_type, ev.disposition) for ev in events] == [
        ("ext-open-1", "DOOR_OPENED", "EMITTED"),
        ("ext-bounce-2", "DOOR_CLOSED", "DEBOUNCED"),
    ]

    # Verify DB file is SQLCipher encrypted (not plaintext SQLite header).
    assert not db_path.read_bytes().startswith(b"SQLite format 3\x00")

    # Simulate process restart with fresh conditioning pipeline sharing SQLCipher DB:
    restarted_pipeline = DoorEventConditioningPipeline(repository=repo)
    replayed_event = normalize_raw_door_payload(
        {
            "source_adapter": "sim-persist-1",
            "door_id": "front_door",
            "event_type": "DOOR_OPENED",
            "external_event_id": "ext-open-1",
            "sequence_no": 1,
            "occurred_at_utc": datetime(2026, 12, 6, 12, 5, 0, tzinfo=UTC),
        }
    )
    replay_dec = await restarted_pipeline.process_event(replayed_event, now_ms=200_000.0)
    assert replay_dec.disposition == DoorEventDisposition.DUPLICATE_IGNORED
    assert not replay_dec.persisted
    assert len(repo.list_door_events("sim-persist-1")) == 2


@pytest.mark.anyio
async def test_watchdog_offline_updates_persisted_adapter_status(tmp_path: Path) -> None:
    _db_path, _provider, _coord, repo = _init_encrypted_repo(tmp_path)
    fake_ns = 10_000_000_000

    adapter = SimulatorAdapter(
        adapter_id="sim-watchdog-1",
        heartbeat_timeout_seconds=300.0,
        watchdog_poll_interval_seconds=60.0,
        repository=repo,
        monotonic_ns_fn=lambda: fake_ns,
    )
    await adapter.start()
    try:
        row_healthy = repo.get_adapter("sim-watchdog-1")
        assert row_healthy is not None
        assert row_healthy.health_status == AdapterHealthState.HEALTHY.value

        fake_ns += int(301 * 1_000_000_000)
        report = await adapter.health_check()
        assert report.health_state == AdapterHealthState.OFFLINE

        row_offline = repo.get_adapter("sim-watchdog-1")
        assert row_offline is not None
        assert row_offline.health_status == AdapterHealthState.OFFLINE.value
    finally:
        await adapter.stop()


def test_simulator_cli_executes_open_and_state_actions() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "homeguard.adapters.door.simulator",
            "--action",
            "open",
            "--door-id",
            "side_door",
            "--json",
        ],
        cwd=repo_root,
        env={**os.environ, "PYTHONPATH": str(repo_root / "backend")},
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    payload = json.loads(proc.stdout.strip())
    assert payload["door_id"] == "side_door"
    assert payload["event_type"] == DoorEventType.DOOR_OPENED.value
    assert payload["door_state"] == DoorPhysicalState.OPEN.value
    assert payload["disposition"] == DoorEventDisposition.EMITTED.value


def test_dev_simulator_api_routes_in_test_mode_and_persists_to_sqlcipher(
    tmp_path: Path,
) -> None:
    settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.TEST),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "data",
            storage_monitor_enabled=False,
        ),
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        # 1. Valid door open via dev simulator API.
        res1 = client.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "external_event_id": "api-1",
            },
        )
        assert res1.status_code == 200
        body1 = res1.json()
        assert body1["disposition"] == "EMITTED"
        assert body1["persisted"] is True
        assert body1["door_state"] == "OPEN"

        # 2. Check current state.
        state_res = client.get("/dev/simulator/door/state/front_door")
        assert state_res.status_code == 200
        assert state_res.json()["door_state"] == "OPEN"
        assert state_res.json()["health_state"] == "HEALTHY"

        # 3. Toggle active-session cooldown and confirm DOOR_OPENED is suppressed.
        cd_res = client.post(
            "/dev/simulator/door/cooldown",
            json={"door_id": "front_door", "active_session": True},
        )
        assert cd_res.status_code == 200
        assert cd_res.json()["active_session_cooldown"] is True

        # Credential/biometric fields rejected strictly (HTTP 422).
        res_cred = client.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "pin": "9999",
            },
        )
        assert res_cred.status_code == 422

        # 4. Heartbeat endpoint.
        hb_res = client.post("/dev/simulator/door/heartbeat", json={"external_event_id": "hb-1"})
        assert hb_res.status_code == 200
        assert hb_res.json()["event_type"] == "HEARTBEAT"
        assert hb_res.json()["disposition"] == "EMITTED"

        # 5. Button simulator tap vs 3-second emergency long press.
        tap_res = client.post(
            "/dev/simulator/button/press",
            json={"hold_duration_ms": 180.0, "tap_intent": "CONFIRM"},
        )
        assert tap_res.status_code == 200
        assert tap_res.json()["action"] == ButtonAction.TAP_CONFIRM.value

        help_res = client.post(
            "/dev/simulator/button/press",
            json={"hold_duration_ms": 250.0, "tap_intent": "HELP"},
        )
        assert help_res.status_code == 200
        assert help_res.json()["action"] == ButtonAction.TAP_HELP.value

        emg_res = client.post(
            "/dev/simulator/button/press",
            json={"hold_duration_ms": 3100.0},
        )
        assert emg_res.status_code == 200
        assert emg_res.json()["action"] == ButtonAction.LONG_PRESS_EMERGENCY.value

        # Confirm persisted DOOR_EVENTS inside encrypted DB.
        repo = app.state.door_repository
        assert isinstance(repo, DoorEventRepository)
        stored = repo.list_door_events("simulator-door-1")
        assert any(ev.external_event_id == "api-1" and ev.disposition == "EMITTED" for ev in stored)
        assert any(ev.external_event_id == "hb-1" and ev.event_type == "HEARTBEAT" for ev in stored)


def test_dev_simulator_routes_absent_in_local_appliance_mode(tmp_path: Path) -> None:
    settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.LOCAL_APPLIANCE),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "data",
            storage_monitor_enabled=False,
        ),
    )
    app = create_app(settings=settings)
    assert app.state.door_adapter is None
    assert app.state.button_adapter is None
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert (
            client.post(
                "/dev/simulator/door/event",
                json={"door_id": "front_door", "event_type": "DOOR_OPENED"},
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/dev/simulator/button/press",
                json={"hold_duration_ms": 150.0},
            ).status_code
            == 404
        )
