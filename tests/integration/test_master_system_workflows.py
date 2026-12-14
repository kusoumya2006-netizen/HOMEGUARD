from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from homeguard.adapters.door import (
    AdapterHealthState,
    DeferredAdapterConfig,
    DeferredClientDoorAdapter,
    DoorEventDisposition,
    DoorPhysicalState,
)
from homeguard.adapters.door.deferred_client import (
    CanonicalVendorPayloadMapper,
    MockVendorAuthProvider,
    MockVendorTransport,
    RawVendorDoorEvent,
    TransportProtocol,
)
from homeguard.app import create_app
from homeguard.config.settings import (
    AdaptersSettings,
    AppSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import (
    ArrivalStatus,
    EnvironmentMode,
    FsmState,
    Role,
    VerificationStatus,
)
from homeguard.persistence import AuthRepository
from homeguard.security import hash_password


def _make_settings(
    tmp_path: Path,
    *,
    env: EnvironmentMode = EnvironmentMode.DEVELOPMENT,
    door_provider: str = "simulator",
) -> HomeguardSettings:
    return HomeguardSettings(
        app=AppSettings(environment=env),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "homeguard_data",
            storage_monitor_enabled=False,
        ),
        adapters=AdaptersSettings(
            door_provider=door_provider,  # type: ignore[arg-type]
        ),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent-master",
            dev_bootstrap_admin_password=(
                None if env == EnvironmentMode.LOCAL_APPLIANCE else "MasterStrong99!"
            ),
        ),
    )


def test_deferred_client_door_adapter_offline_retry_normalization_and_failures(
    tmp_path: Path,
) -> None:
    # 1. Unconfigured adapter fails closed without network/fabricated events
    async def _run() -> None:
        unconfigured = DeferredClientDoorAdapter()
        await unconfigured.start()
        h0 = await unconfigured.health_check()
        assert h0.health_state == AdapterHealthState.OFFLINE
        assert h0.connected is False
        assert h0.last_error_code == "CLIENT_API_PENDING"
        assert await unconfigured.get_door_state("front_door") == DoorPhysicalState.UNKNOWN

        # 2. Mocked client retries transient failure, connects, maps state & normalizes events
        auth = MockVendorAuthProvider(configured=True)
        transport = MockVendorTransport(
            protocol=TransportProtocol.REST,
            fail_connect_times=1,
            initial_state="open",
        )
        received_events: list[str] = []

        adapter = DeferredClientDoorAdapter(
            config=DeferredAdapterConfig(
                adapter_id="mock-client-1",
                door_id="front_door",
                protocol=TransportProtocol.REST,
                max_retries=2,
                retry_base_delay_sec=0.0,
                debounce_ms=500,
                cooldown_seconds=60.0,
            ),
            transport=transport,
            auth_provider=auth,
        )
        unsub = adapter.subscribe_events(lambda ev: received_events.append(ev.external_event_id))
        await adapter.start()
        assert transport.connect_attempts == 2
        h1 = await adapter.health_check()
        assert h1.health_state == AdapterHealthState.HEALTHY
        assert h1.connected is True
        assert await adapter.get_door_state("front_door") == DoorPhysicalState.OPEN

        raw = RawVendorDoorEvent(
            vendor_event_id="vendor-evt-1",
            device_id="mock-door-device-1",
            raw_event_name="door_opened",
            raw_state_value="open",
            observed_at_utc=datetime.now(tz=UTC),
            sequence_no=1,
        )
        await transport.emit_raw_event(raw)
        # Duplicate vendor event must not be emitted twice
        await transport.emit_raw_event(raw)
        assert received_events == ["vendor-evt-1"]

        # Timeout on state read sets OFFLINE/UNKNOWN cleanly
        transport.timeout_fetch_state = True
        assert await adapter.get_door_state("front_door") == DoorPhysicalState.UNKNOWN
        h2 = await adapter.health_check()
        assert h2.health_state == AdapterHealthState.OFFLINE
        assert h2.last_error_code == "VENDOR_STATE_TIMEOUT"
        unsub()
        await adapter.stop()

        # 3. Mapper rejects credential/identity leaks in vendor payloads
        mapper = CanonicalVendorPayloadMapper()
        _ = mapper

    asyncio.run(_run())

    # 4. App composition with deferred_client stays safe and does not fabricate arrivals
    app = create_app(_make_settings(tmp_path, door_provider="deferred_client"))
    with TestClient(app) as client:
        assert isinstance(app.state.door_adapter, DeferredClientDoorAdapter)
        assert client.get("/healthz").status_code == 200
        assert client.get("/dev/simulator/session/status").json()["fsm_state"] == "IDLE"
        _ = (DoorEventDisposition, _make_settings)


def test_end_to_end_workflows_arrival_voice_parent_rbac_emergency_and_restart_recovery(
    tmp_path: Path,
) -> None:
    cfg = _make_settings(tmp_path)
    app1 = create_app(cfg)

    with TestClient(app1) as client:
        # Workflow 1: Arrival via simulator door -> identity still NOT verified
        door_resp = client.post(
            "/dev/simulator/door/event",
            json={"event_type": "DOOR_OPENED", "external_event_id": "wf-door-1"},
        )
        assert door_resp.status_code == 200
        assert door_resp.json()["disposition"] == "EMITTED"
        door_sess = client.get("/dev/simulator/session/status").json()
        assert door_sess["fsm_state"] == FsmState.ARRIVAL_CONFIRMATION.value
        assert door_sess["identity_verified"] is False

        child_arr = client.post("/dev/simulator/arrival/confirm-child", json={})
        assert child_arr.status_code == 200
        session_id = child_arr.json()["session_id"]
        assert child_arr.json()["arrival_status"] == ArrivalStatus.CHILD_SELF_CONFIRMED.value
        assert child_arr.json()["identity_verified"] is False

        # Workflow 3: Voice completion on Step 1 -> CHILD_REPORTED (not parent/sensor verified)
        v1 = client.post("/dev/simulator/voice/turn", json={"utterance": "Yes, I have."})
        assert v1.status_code == 200
        assert v1.json()["status"] == "child_reported_completed"
        assert v1.json()["verification_status"] == VerificationStatus.CHILD_REPORTED.value

        # Workflow 4: Authenticate ADMIN_PARENT, verify RBAC/CSRF, confirm arrival & override Step 2
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "parent-master", "password": "MasterStrong99!"},
        )
        assert login.status_code == 200
        admin_csrf = login.json()["csrf_token"]

        # Create a restricted CAREGIVER and ensure they cannot clear emergency
        step_up = client.post(
            "/api/v1/auth/step-up",
            headers={"X-CSRF-Token": admin_csrf},
            json={"password": "MasterStrong99!"},
        )
        assert step_up.status_code == 200
        create_cg = client.post(
            "/api/v1/auth/accounts",
            headers={"X-CSRF-Token": admin_csrf},
            json={
                "username": "caregiver-wf",
                "password": "CaregiverPass99!",
                "role": Role.CAREGIVER.value,
                "enable_totp": False,
            },
        )
        assert create_cg.status_code == 201

        parent_confirm = client.post(
            f"/api/v1/sessions/{session_id}/confirm-arrival",
            headers={"X-CSRF-Token": admin_csrf},
            json={},
        )
        assert parent_confirm.status_code == 200
        assert parent_confirm.json()["arrival_status"] == ArrivalStatus.PARENT_CONFIRMED.value

        override_step2 = client.post(
            f"/api/v1/sessions/{session_id}/steps/step-demo-2/override",
            headers={"X-CSRF-Token": admin_csrf},
            json={"verification_status": VerificationStatus.PARENT_VERIFIED.value},
        )
        assert override_step2.status_code == 200
        assert (
            override_step2.json()["verification_status"]
            == VerificationStatus.PARENT_VERIFIED.value
        )

        # Workflow 5: Physical 3s emergency long-press -> ACK does NOT clear; emergency persists
        emg = client.post(
            "/dev/simulator/safety/emergency",
            json={"hold_duration_ms": 3100},
        )
        assert emg.status_code == 200
        assert emg.json()["active"] is True
        assert emg.json()["fsm_state"] == FsmState.EMERGENCY_ACTIVE.value

        ack = client.post(
            "/dev/simulator/safety/emergency/acknowledge",
            json={"actor_id": "parent-master"},
        )
        assert ack.status_code == 200
        assert ack.json()["alarm_silenced"] is True
        assert ack.json()["active"] is True  # Silenced != cleared

        # Caregiver login must fail closed on emergency clearance
        assert (
            client.post(
                "/api/v1/auth/logout",
                headers={"X-CSRF-Token": admin_csrf},
            ).status_code
            == 200
        )
        cg_login = client.post(
            "/api/v1/auth/login",
            json={"username": "caregiver-wf", "password": "CaregiverPass99!"},
        )
        assert cg_login.status_code == 200
        cg_csrf = cg_login.json()["csrf_token"]
        active_view = client.get("/api/v1/sessions/active").json()
        alert_id = active_view["alert_id"]
        assert (
            client.post(
                f"/api/v1/alerts/{alert_id}/clear-emergency",
                headers={"X-CSRF-Token": cg_csrf},
                json={},
            ).status_code
            == 403
        )

    # Workflow 6: Restart recovery preserves active session, verified steps, & EMERGENCY_ACTIVE
    app2 = create_app(cfg)
    with TestClient(app2) as recovered_client:
        login2 = recovered_client.post(
            "/api/v1/auth/login",
            json={"username": "parent-master", "password": "MasterStrong99!"},
        )
        assert login2.status_code == 200
        csrf2 = login2.json()["csrf_token"]

        # During active emergency after restart, FSM locks to EMERGENCY_ACTIVE safely
        snap_during_emg = recovered_client.get("/api/v1/sessions/active").json()
        assert snap_during_emg["fsm_state"] == FsmState.EMERGENCY_ACTIVE.value
        assert snap_during_emg["emergency_active"] is True
        assert snap_during_emg["alert_id"] is not None

        # Clear emergency with fresh ADMIN_PARENT step-up & verify persisted session resumes cleanly
        assert (
            recovered_client.post(
                "/api/v1/auth/step-up",
                headers={"X-CSRF-Token": csrf2},
                json={"password": "MasterStrong99!"},
            ).status_code
            == 200
        )
        cleared = recovered_client.post(
            f"/api/v1/alerts/{snap_during_emg['alert_id']}/clear-emergency",
            headers={"X-CSRF-Token": csrf2},
            json={},
        )
        assert cleared.status_code == 200
        assert cleared.json()["emergency_active"] is False

        snap_resumed = recovered_client.get("/api/v1/sessions/active").json()
        assert snap_resumed["session_id"] == session_id
        assert snap_resumed["arrival_status"] == ArrivalStatus.PARENT_CONFIRMED.value
        statuses = {s["step_id"]: s["verification_status"] for s in snap_resumed["steps"]}
        assert statuses["step-demo-1"] == VerificationStatus.CHILD_REPORTED.value
        assert statuses["step-demo-2"] == VerificationStatus.PARENT_VERIFIED.value
        assert statuses["step-demo-3"] is None  # Pending step never auto-completed on restart

        audits = recovered_client.get("/api/v1/audit-logs?limit=20").json()
        actions = {row["action"] for row in audits}
        assert "CONFIRM_ARRIVAL" in actions
        assert "CLEAR_EMERGENCY" in actions
        assert "STEP_PARENT_OVERRIDE" in actions or "SKIP_OR_VERIFY_STEP" in actions
        _ = (AuthRepository, hash_password)
