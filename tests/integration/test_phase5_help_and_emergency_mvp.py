"""Focused integration tests for Phase 5 MVP Help and Emergency workflows."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from homeguard.adapters.button import ButtonSimulator
from homeguard.adapters.door import SimulatorAdapter
from homeguard.api.health import RuntimeStatus
from homeguard.app import create_app
from homeguard.config.settings import AppSettings, HomeguardSettings, PersistenceSettings
from homeguard.domain.enums import EnvironmentMode, FsmState, Role
from homeguard.orchestrator import ArrivalController
from homeguard.persistence import (
    DevLocalKeyProvider,
    DoorEventRepository,
    InvalidSessionTransitionError,
    PersistenceError,
    PrimaryWriterCoordinator,
    SafetyRepository,
    SessionRepository,
    SqlCipherConnection,
    apply_migrations,
    open_encrypted_connection,
)
from homeguard.safety import (
    DEGRADED_HELP_RESPONSE,
    EMERGENCY_RESPONSE_DEFAULT,
    HELP_RESPONSE_DEFAULT,
    AuditStorageRequiredError,
    InMemoryStaticPromptPlayer,
    SafetyAuthorizationError,
    SafetyCoordinator,
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _setup_phase5(
    tmp_path: Path,
    *,
    commit_fn: object | None = None,
) -> tuple[
    Path,
    DevLocalKeyProvider,
    SessionRepository,
    SafetyRepository,
    SimulatorAdapter,
    ButtonSimulator,
    ArrivalController,
    SafetyCoordinator,
    InMemoryStaticPromptPlayer,
]:
    db_path = tmp_path / "homeguard.db"
    provider = DevLocalKeyProvider(environment=EnvironmentMode.TEST)
    coordinator = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        apply_migrations(conn)
    finally:
        conn.close()

    door_repo = DoorEventRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=coordinator,
    )
    session_repo = SessionRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=coordinator,
        commit_fn=commit_fn,  # type: ignore[arg-type]
    )
    safety_repo = SafetyRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=coordinator,
        commit_fn=commit_fn,  # type: ignore[arg-type]
    )
    runtime_status = RuntimeStatus(
        started_at_monotonic=0.0,
        started_at_utc=datetime.now(tz=UTC),
        environment=EnvironmentMode.TEST,
        bind_host="127.0.0.1",
        port=8443,
        ready=True,
        database_status="ok",
        database_ready=True,
        recovery_ready=True,
        capacity_ok=True,
    )
    player = InMemoryStaticPromptPlayer()
    arrival_ctrl = ArrivalController(repository=session_repo, runtime_status=runtime_status)
    safety_coord = SafetyCoordinator(
        repository=safety_repo,
        prompt_player=player,
        context_provider=arrival_ctrl.get_safety_context,
        on_fsm_update=arrival_ctrl.update_ram_fsm_state,
        on_db_failure=arrival_ctrl.mark_degraded_mode,
        on_emergency_cleared=arrival_ctrl.on_emergency_cleared,
    )
    arrival_ctrl.attach_safety_coordinator(safety_coord)
    arrival_ctrl.initialize()

    door_adapter = SimulatorAdapter(repository=door_repo)
    button_adapter = ButtonSimulator(long_press_threshold_ms=3000.0)
    arrival_ctrl.attach_door_adapter(door_adapter)
    arrival_ctrl.attach_button_adapter(button_adapter)
    return (
        db_path,
        provider,
        session_repo,
        safety_repo,
        door_adapter,
        button_adapter,
        arrival_ctrl,
        safety_coord,
        player,
    )


def _count_where(
    db_path: Path,
    provider: DevLocalKeyProvider,
    sql: str,
    params: tuple[object, ...] = (),
) -> int:
    conn = open_encrypted_connection(db_path, provider.get_primary_dek(), readonly=True)
    try:
        row = conn.execute(sql, params).fetchone()
    finally:
        conn.close()
    assert row is not None
    return int(row[0])


def test_help_pauses_resumes_and_escalates_via_dev_api(tmp_path: Path) -> None:
    settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.TEST),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "data",
            storage_monitor_enabled=False,
        ),
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        # Door open -> child self-confirms -> complete Step 1 so current step is Step 2.
        assert (
            client.post(
                "/dev/simulator/door/event",
                json={
                    "door_id": "front_door",
                    "event_type": "DOOR_OPENED",
                    "external_event_id": "help-open-1",
                },
            ).status_code
            == 200
        )
        assert client.post("/dev/simulator/arrival/confirm-child", json={}).status_code == 200
        t1 = client.post("/dev/simulator/session/complete-task", json={}).json()
        assert t1["next_step_id"] == "step-demo-2"

        # 1. Request Help -> enters HELP_INTERRUPT, pauses routine, never auto-resumes reminders.
        h_res = client.post("/dev/simulator/safety/help", json={"reason": "where_is_towel"})
        assert h_res.status_code == 200
        h_body = h_res.json()
        assert h_body["fsm_state"] == FsmState.HELP_INTERRUPT.value
        assert h_body["durable"] is True
        assert h_body["degraded"] is False
        assert h_body["routine_paused"] is True
        assert h_body["reminders_auto_resumed"] is False
        assert h_body["prompt"]["clip_id"] == HELP_RESPONSE_DEFAULT.clip_id

        # Routine progression is paused (HTTP 409).
        assert client.post("/dev/simulator/session/complete-task", json={}).status_code == 409

        # 2. Resolve Help -> resumes exact Step 2 ("Wash your hands").
        res_res = client.post("/dev/simulator/safety/help/resolve")
        assert res_res.status_code == 200
        res_body = res_res.json()
        assert res_body["fsm_state"] == FsmState.SESSION_ACTIVE.value
        assert res_body["resumed_step_id"] == "step-demo-2"
        assert res_body["reminders_auto_resumed"] is False

        t2 = client.post("/dev/simulator/session/complete-task", json={})
        assert t2.status_code == 200
        assert t2.json()["completed_step_id"] == "step-demo-2"

        # 3. Request Help again -> escalate timeout -> ESCALATED_HELP + alert_id.
        assert client.post("/dev/simulator/safety/help", json={}).status_code == 200
        esc_res = client.post("/dev/simulator/safety/help/escalate")
        assert esc_res.status_code == 200
        esc_body = esc_res.json()
        assert esc_body["fsm_state"] == FsmState.ESCALATED_HELP.value
        assert esc_body["alert_id"] is not None
        assert client.post("/dev/simulator/session/complete-task", json={}).status_code == 409


@pytest.mark.anyio
async def test_help_falls_back_to_static_degraded_response_when_storage_fails(
    tmp_path: Path,
) -> None:
    fail_ops: set[str] = set()

    def _commit(conn: SqlCipherConnection, operation: str) -> None:
        if operation in fail_ops:
            raise PersistenceError("disk offline", error_code="DB_WRITE_FAILED")
        conn.commit()

    (
        _db_path,
        _provider,
        _sess_repo,
        _safety_repo,
        door_sim,
        btn_sim,
        arrival_ctrl,
        safety_coord,
        player,
    ) = _setup_phase5(tmp_path, commit_fn=_commit)
    await door_sim.start()
    await btn_sim.start()
    try:
        await door_sim.trigger_door_open(external_event_id="deg-help-1", now_ms=10_000.0)
        await arrival_ctrl.confirm_arrival_by_child()

        fail_ops.add("enter_help_interrupt")
        result = await safety_coord.request_help(reason="stuck_on_task")
        assert result.durable is False
        assert result.degraded is True
        assert result.fsm_state == FsmState.DEGRADED_RECOVERY_MODE
        assert result.reminders_auto_resumed is False
        assert result.prompt == DEGRADED_HELP_RESPONSE
        assert player.latest_prompt == DEGRADED_HELP_RESPONSE
    finally:
        arrival_ctrl.detach_adapters()
        await btn_sim.stop()
        await door_sim.stop()


@pytest.mark.anyio
async def test_emergency_fast_path_db_failure_ack_and_clearance_audit(
    tmp_path: Path,
) -> None:
    fail_ops: set[str] = set()

    def _commit(conn: SqlCipherConnection, operation: str) -> None:
        if operation in fail_ops:
            raise PersistenceError("disk failure during emergency", error_code="DB_WRITE_FAILED")
        conn.commit()

    (
        db_path,
        provider,
        _sess_repo,
        _safety_repo,
        door_sim,
        btn_sim,
        arrival_ctrl,
        safety_coord,
        player,
    ) = _setup_phase5(tmp_path, commit_fn=_commit)
    await door_sim.start()
    await btn_sim.start()
    try:
        await door_sim.trigger_door_open(external_event_id="emg-open-1", now_ms=10_000.0)
        await arrival_ctrl.confirm_arrival_by_child()

        # Make DB writes fail when emergency activates -> EMERGENCY_ACTIVE still activates in RAM
        # and sets storage_unavailable = True without downgrading!
        fail_ops.add("record_emergency_activation")
        await btn_sim.press_emergency_long_press(3200.0)

        view = safety_coord.get_state_view()
        assert view.fsm_state == FsmState.EMERGENCY_ACTIVE
        assert view.emergency.active is True
        assert view.emergency.preempted_from_state == FsmState.SESSION_ACTIVE
        assert view.emergency.storage_unavailable is True
        assert view.emergency.durable_persisted is False
        assert player.latest_prompt == EMERGENCY_RESPONSE_DEFAULT

        # Routine execution is strictly preempted while EMERGENCY_ACTIVE.
        with pytest.raises(InvalidSessionTransitionError):
            await arrival_ctrl.report_task_completed()

        # Non-admin role cannot acknowledge or clear emergency.
        with pytest.raises(SafetyAuthorizationError):
            await safety_coord.acknowledge_emergency(
                actor_id="caregiver-1",
                actor_role=Role.CAREGIVER,
            )
        with pytest.raises(SafetyAuthorizationError):
            await safety_coord.clear_emergency(
                actor_id="caregiver-1",
                actor_role=Role.CAREGIVER,
            )

        # RAM-only acknowledgement silences alarm without clearing EMERGENCY_ACTIVE.
        acked = await safety_coord.acknowledge_emergency(
            actor_id="parent-1",
            actor_role=Role.ADMIN_PARENT,
        )
        assert acked.alarm_silenced is True
        assert acked.active is True
        assert acked.fsm_state == FsmState.EMERGENCY_ACTIVE

        # Clearance fails when durable audit storage is unavailable, leaving EMERGENCY_ACTIVE set.
        with pytest.raises(AuditStorageRequiredError) as exc_info:
            await safety_coord.clear_emergency(
                actor_id="parent-1",
                actor_role=Role.ADMIN_PARENT,
            )
        assert exc_info.value.error_code == "AUDIT_STORAGE_REQUIRED"
        assert safety_coord.is_emergency_active is True
    finally:
        arrival_ctrl.detach_adapters()
        await btn_sim.stop()
        await door_sim.stop()

    # Healthy storage path: clearance succeeds ONLY with durable AUDIT_LOGS commit.
    healthy_dir = tmp_path / "healthy"
    healthy_dir.mkdir()
    (
        h_db,
        h_prov,
        _hsess,
        _hsafety,
        h_door,
        h_btn,
        h_ctrl,
        h_coord,
        _hplayer,
    ) = _setup_phase5(healthy_dir)
    await h_door.start()
    await h_btn.start()
    try:
        await h_door.trigger_door_open(external_event_id="emg-open-ok", now_ms=10_000.0)
        await h_ctrl.confirm_arrival_by_child()
        await h_btn.press_emergency_long_press(3000.0)
        assert h_coord.is_emergency_active is True
        assert (
            _count_where(
                h_db,
                h_prov,
                "SELECT COUNT(*) FROM PARENT_ALERTS WHERE category = 'EMERGENCY_ACTIVE';",
            )
            == 1
        )
        cleared = await h_coord.clear_emergency(
            actor_id="parent-1",
            actor_role=Role.ADMIN_PARENT,
        )
        assert cleared.active is False
        assert cleared.fsm_state == FsmState.IDLE
        assert (
            _count_where(
                h_db,
                h_prov,
                "SELECT COUNT(*) FROM AUDIT_LOGS WHERE action = 'CLEAR_EMERGENCY';",
            )
            == 1
        )
    finally:
        h_ctrl.detach_adapters()
        await h_btn.stop()
        await h_door.stop()
    assert _count_where(db_path, provider, "SELECT COUNT(*) FROM AUDIT_LOGS;") == 0


def test_phase5_dev_safety_endpoints_and_appliance_isolation(tmp_path: Path) -> None:
    dev_settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.TEST),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "test_data",
            storage_monitor_enabled=False,
        ),
    )
    app = create_app(settings=dev_settings)
    with TestClient(app) as client:
        # Emergency fast-path via dev endpoint from IDLE works without door/session/LLM.
        emg = client.post("/dev/simulator/safety/emergency", json={"hold_duration_ms": 3100.0})
        assert emg.status_code == 200
        assert emg.json()["active"] is True
        assert emg.json()["fsm_state"] == FsmState.EMERGENCY_ACTIVE.value

        ack = client.post(
            "/dev/simulator/safety/emergency/acknowledge",
            json={"actor_id": "parent-demo"},
        )
        assert ack.status_code == 200
        assert ack.json()["alarm_silenced"] is True
        assert ack.json()["active"] is True

        state = client.get("/dev/simulator/safety/state")
        assert state.status_code == 200
        assert state.json()["fsm_state"] == FsmState.EMERGENCY_ACTIVE.value
        assert state.json()["unsupported_mvp_states"] == []
        supported = state.json()["supported_emergency_preemption_states"]
        assert FsmState.TASK_PROMPTING.value in supported

    # Production LOCAL_APPLIANCE strictly exposes zero dev safety endpoints (404).
    appliance_app = create_app(
        settings=HomeguardSettings(
            app=AppSettings(environment=EnvironmentMode.LOCAL_APPLIANCE),
            persistence=PersistenceSettings(
                data_dir=tmp_path / "appliance_data",
                storage_monitor_enabled=False,
            ),
        )
    )
    with TestClient(appliance_app) as client:
        assert client.post("/dev/simulator/safety/help", json={}).status_code == 404
        assert client.post("/dev/simulator/safety/help/resolve").status_code == 404
        assert client.post("/dev/simulator/safety/help/escalate").status_code == 404
        assert client.post("/dev/simulator/safety/emergency", json={}).status_code == 404
        assert (
            client.post("/dev/simulator/safety/emergency/acknowledge", json={}).status_code
            == 404
        )
        assert client.get("/dev/simulator/safety/state").status_code == 404
