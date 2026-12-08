"""Focused tests for Phase 4 MVP: Arrival FSM, deterministic routine, and DB failure bounds."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from homeguard.adapters.button import ButtonSimulator
from homeguard.adapters.door import (
    AdapterHealthState,
    DoorEvent,
    DoorEventType,
    DoorPhysicalState,
    SimulatorAdapter,
)
from homeguard.api.health import RuntimeStatus
from homeguard.app import create_app
from homeguard.config.settings import (
    AppSettings,
    HomeguardSettings,
    PersistenceSettings,
    TaskDefaultsSettings,
)
from homeguard.domain.enums import (
    ArrivalStatus,
    EnvironmentMode,
    FsmState,
    Role,
    VerificationStatus,
)
from homeguard.orchestrator import (
    ArrivalController,
    DegradedRecoveryHaltedError,
    ParentAuthorizationError,
)
from homeguard.persistence import (
    DevLocalKeyProvider,
    DoorEventRepository,
    InvalidSessionTransitionError,
    PersistenceError,
    PrimaryWriterCoordinator,
    SessionRepository,
    SqlCipherConnection,
    apply_migrations,
    open_encrypted_connection,
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _setup_phase4(
    tmp_path: Path,
    *,
    commit_fn: object | None = None,
) -> tuple[
    Path,
    DevLocalKeyProvider,
    PrimaryWriterCoordinator,
    SessionRepository,
    SimulatorAdapter,
    ButtonSimulator,
    RuntimeStatus,
    ArrivalController,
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
    controller = ArrivalController(
        repository=session_repo,
        runtime_status=runtime_status,
    )
    controller.initialize()

    door_adapter = SimulatorAdapter(
        debounce_ms=750,
        cooldown_seconds=120.0,
        repository=door_repo,
    )
    button_adapter = ButtonSimulator(long_press_threshold_ms=3000.0)
    controller.attach_door_adapter(door_adapter)
    controller.attach_button_adapter(button_adapter)
    return (
        db_path,
        provider,
        coordinator,
        session_repo,
        door_adapter,
        button_adapter,
        runtime_status,
        controller,
    )


def _count_rows(db_path: Path, provider: DevLocalKeyProvider, table: str) -> int:
    conn = open_encrypted_connection(db_path, provider.get_primary_dek(), readonly=True)
    try:
        row = conn.execute(f"SELECT COUNT(*) FROM {table};").fetchone()
    finally:
        conn.close()
    assert row is not None
    return int(row[0])


@pytest.mark.anyio
async def test_door_opened_creates_single_session_and_deduplicates_replays(
    tmp_path: Path,
) -> None:
    db_path, provider, _coord, session_repo, door_sim, _btn, _rt, controller = _setup_phase4(
        tmp_path
    )
    await door_sim.start()
    try:
        # Door close before opening creates no session.
        await door_sim.trigger_door_close(external_event_id="evt-close-0", now_ms=1_000.0)
        assert _count_rows(db_path, provider, "SESSIONS") == 0

        # DOOR_OPENED creates one arrival session awaiting confirmation (no tasks started yet).
        await door_sim.trigger_door_open(external_event_id="evt-open-1", now_ms=10_000.0)
        assert _count_rows(db_path, provider, "SESSIONS") == 1

        status_view = await controller.get_status()
        assert status_view.fsm_state == FsmState.ARRIVAL_CONFIRMATION
        assert status_view.arrival_status == ArrivalStatus.DOOR_OPEN_DETECTED
        assert status_view.identity_verified is False
        assert status_view.current_step is None

        # Duplicate DOOR_OPENED event directly into controller does not create another session.
        assert status_view.session is not None
        duplicate_door_event = DoorEvent(
            event_id="evt-dup-new-uuid",
            occurred_at_utc=datetime.now(tz=UTC),
            door_id="front_door",
            event_type=DoorEventType.DOOR_OPENED,
            door_state=DoorPhysicalState.OPEN,
            sequence_no=2,
            source_adapter=door_sim.adapter_id,
            health_state=AdapterHealthState.HEALTHY,
            external_event_id="evt-open-1",
        )
        dup_result = await controller.handle_door_event(duplicate_door_event)
        assert dup_result.created is False
        assert dup_result.eligible is False
        assert _count_rows(db_path, provider, "SESSIONS") == 1

        # Distinct DOOR_OPENED while session is active also fails to create a duplicate session.
        second_door_event = DoorEvent(
            event_id="evt-second-open",
            occurred_at_utc=datetime.now(tz=UTC),
            door_id="front_door",
            event_type=DoorEventType.DOOR_OPENED,
            door_state=DoorPhysicalState.OPEN,
            sequence_no=3,
            source_adapter=door_sim.adapter_id,
            health_state=AdapterHealthState.HEALTHY,
            external_event_id="evt-open-2",
        )
        second_result = await controller.handle_door_event(second_door_event)
        assert second_result.created is False
        assert second_result.reason == "active_session_already_exists"
        assert _count_rows(db_path, provider, "SESSIONS") == 1
        assert session_repo.get_next_pending_step(status_view.session.id) is not None
    finally:
        controller.detach_adapters()
        await door_sim.stop()


@pytest.mark.anyio
async def test_child_confirmation_vs_parent_confirmation_and_routine_gating(
    tmp_path: Path,
) -> None:
    db_path, provider, _coord, session_repo, door_sim, btn_sim, _rt, controller = _setup_phase4(
        tmp_path
    )
    await door_sim.start()
    await btn_sim.start()
    try:
        await door_sim.trigger_door_open(external_event_id="evt-open-auth", now_ms=10_000.0)
        initial = await controller.get_status()
        assert initial.session is not None

        # Before child self-confirmation, reporting a task fails closed.
        with pytest.raises(InvalidSessionTransitionError):
            await controller.report_task_completed(session_id=initial.session.id)
        assert _count_rows(db_path, provider, "SESSION_STEP_STATES") == 0

        # Check-in button tap triggers CHILD_SELF_CONFIRMED only (never verified identity).
        await btn_sim.press_tap_confirm(150.0)
        after_child = await controller.get_status(session_id=initial.session.id)
        assert after_child.fsm_state == FsmState.SESSION_ACTIVE
        assert after_child.arrival_status == ArrivalStatus.CHILD_SELF_CONFIRMED
        assert after_child.identity_verified is False
        assert after_child.current_step is not None
        assert after_child.current_step.title == "Put your backpack in its place"

        # Caregiver/non-admin role cannot establish PARENT_CONFIRMED.
        with pytest.raises(ParentAuthorizationError):
            await controller.confirm_arrival_by_parent(
                session_id=initial.session.id,
                actor_id="caregiver-1",
                actor_role=Role.CAREGIVER,
            )
        persisted = session_repo.get_session(initial.session.id)
        assert persisted is not None
        assert persisted.arrival_status == ArrivalStatus.CHILD_SELF_CONFIRMED

        # Authenticated ADMIN_PARENT establishes PARENT_CONFIRMED and writes AUDIT_LOGS.
        upgraded = await controller.confirm_arrival_by_parent(
            session_id=initial.session.id,
            actor_id="parent-admin-1",
            actor_role=Role.ADMIN_PARENT,
        )
        assert upgraded.arrival_status == ArrivalStatus.PARENT_CONFIRMED
        assert _count_rows(db_path, provider, "AUDIT_LOGS") == 1
        verified_view = await controller.get_status(session_id=initial.session.id)
        assert verified_view.identity_verified is True
    finally:
        controller.detach_adapters()
        await btn_sim.stop()
        await door_sim.stop()


@pytest.mark.anyio
async def test_adult_dismissal_and_timeout_prevent_routine_execution(tmp_path: Path) -> None:
    db_path, provider, _coord, session_repo, door_sim, _btn, _rt, controller = _setup_phase4(
        tmp_path
    )
    await door_sim.start()
    try:
        await door_sim.trigger_door_open(external_event_id="evt-dismiss-1", now_ms=10_000.0)
        created = await controller.get_status()
        assert created.session is not None

        dismissed = await controller.dismiss_arrival(
            session_id=created.session.id,
            reason="adult_entered",
        )
        assert dismissed.arrival_status == ArrivalStatus.UNCONFIRMED_DISMISSED
        assert dismissed.fsm_state == FsmState.IDLE
        assert dismissed.ended_at_utc is not None
        assert dismissed.current_step_id is None

        # Routine execution and child confirmation remain permanently blocked on dismissed session.
        with pytest.raises(InvalidSessionTransitionError):
            await controller.confirm_arrival_by_child(session_id=dismissed.id)
        with pytest.raises(InvalidSessionTransitionError):
            await controller.report_task_completed(session_id=dismissed.id)
        assert len(session_repo.get_session_step_states(dismissed.id)) == 0
        assert _count_rows(db_path, provider, "SESSION_STEP_STATES") == 0
    finally:
        controller.detach_adapters()
        await door_sim.stop()


def test_dev_api_vertical_slice_full_demo_flow_and_appliance_isolation(tmp_path: Path) -> None:
    settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.TEST),
        tasks=TaskDefaultsSettings(
            demo_routine_steps=(
                "Put your backpack in its place",
                "Wash your hands",
                "Drink some water",
            )
        ),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "data",
            storage_monitor_enabled=False,
        ),
    )
    app = create_app(settings=settings)
    with TestClient(app) as client:
        # 1. Start at IDLE
        s0 = client.get("/dev/simulator/session/status")
        assert s0.status_code == 200
        assert s0.json()["fsm_state"] == FsmState.IDLE.value

        # 2. Simulate DOOR_OPENED -> ARRIVAL_CONFIRMATION / DOOR_OPEN_DETECTED
        d_res = client.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "external_event_id": "demo-open-1",
            },
        )
        assert d_res.status_code == 200
        assert d_res.json()["disposition"] == "EMITTED"

        s1 = client.get("/dev/simulator/session/status")
        assert s1.status_code == 200
        body1 = s1.json()
        session_id = body1["session_id"]
        assert session_id is not None
        assert body1["fsm_state"] == FsmState.ARRIVAL_CONFIRMATION.value
        assert body1["arrival_status"] == ArrivalStatus.DOOR_OPEN_DETECTED.value
        assert body1["identity_verified"] is False
        assert body1["current_step_id"] is None

        # Task completion before confirmation returns 409 conflict.
        premature = client.post("/dev/simulator/session/complete-task", json={})
        assert premature.status_code == 409

        # 3. Child self-confirmation -> SESSION_ACTIVE, CHILD_SELF_CONFIRMED, Step 1 loaded.
        c_res = client.post("/dev/simulator/arrival/confirm-child", json={})
        assert c_res.status_code == 200
        c_body = c_res.json()
        assert c_body["arrival_status"] == ArrivalStatus.CHILD_SELF_CONFIRMED.value
        assert c_body["fsm_state"] == FsmState.SESSION_ACTIVE.value
        assert c_body["identity_verified"] is False
        assert c_body["current_step_title"] == "Put your backpack in its place"

        # 4. Complete Steps 1 & 2 (CHILD_REPORTED), Step 3 (UNVERIFIED) -> SESSION_COMPLETE.
        t1 = client.post("/dev/simulator/session/complete-task", json={}).json()
        assert t1["verification_status"] == VerificationStatus.CHILD_REPORTED.value
        assert t1["next_step_title"] == "Wash your hands"
        assert t1["session_completed"] is False

        t2 = client.post("/dev/simulator/session/complete-task", json={}).json()
        assert t2["verification_status"] == VerificationStatus.CHILD_REPORTED.value
        assert t2["next_step_title"] == "Drink some water"
        assert t2["session_completed"] is False

        t3 = client.post(
            "/dev/simulator/session/complete-task",
            json={"mark_unverified": True, "reason": "skipped_cup_unavailable"},
        ).json()
        assert t3["verification_status"] == VerificationStatus.UNVERIFIED.value
        assert t3["session_completed"] is True
        assert t3["fsm_state"] == FsmState.SESSION_COMPLETE.value

        # Status on explicit session_id preserves recorded outcomes.
        final_view = client.get(
            "/dev/simulator/session/status",
            params={"session_id": session_id},
        ).json()
        assert final_view["fsm_state"] == FsmState.SESSION_COMPLETE.value
        assert [s["verification_status"] for s in final_view["completed_steps"]] == [
            VerificationStatus.CHILD_REPORTED.value,
            VerificationStatus.CHILD_REPORTED.value,
            VerificationStatus.UNVERIFIED.value,
        ]

    # Verify HTTP /dev/simulator/arrival/dismiss fails closed to UNCONFIRMED_DISMISSED.
    dismiss_app = create_app(
        settings=HomeguardSettings(
            app=AppSettings(environment=EnvironmentMode.TEST),
            persistence=PersistenceSettings(
                data_dir=tmp_path / "dismiss_data",
                storage_monitor_enabled=False,
            ),
        )
    )
    with TestClient(dismiss_app) as client:
        open_res = client.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "external_event_id": "demo-dismiss-open",
            },
        )
        assert open_res.status_code == 200
        dismiss_res = client.post(
            "/dev/simulator/arrival/dismiss",
            json={"reason": "parent_at_door"},
        )
        assert dismiss_res.status_code == 200
        d_body = dismiss_res.json()
        assert d_body["arrival_status"] == ArrivalStatus.UNCONFIRMED_DISMISSED.value
        assert d_body["fsm_state"] == FsmState.IDLE.value
        assert d_body["routine_started"] is False
        assert client.post("/dev/simulator/session/complete-task", json={}).status_code == 409

    # LOCAL_APPLIANCE keeps all Phase 4 dev endpoints disabled (404).
    appliance_app = create_app(
        settings=HomeguardSettings(
            app=AppSettings(environment=EnvironmentMode.LOCAL_APPLIANCE),
            persistence=PersistenceSettings(
                data_dir=tmp_path / "appliance",
                storage_monitor_enabled=False,
            ),
        )
    )
    with TestClient(appliance_app) as client:
        assert client.post("/dev/simulator/arrival/confirm-child", json={}).status_code == 404
        assert client.post("/dev/simulator/arrival/dismiss", json={}).status_code == 404
        assert client.post("/dev/simulator/session/complete-task", json={}).status_code == 404
        assert client.get("/dev/simulator/session/status").status_code == 404


@pytest.mark.anyio
async def test_database_failure_does_not_claim_success_and_halts_in_degraded_mode(
    tmp_path: Path,
) -> None:
    fail_on_operations: set[str] = set()

    def _faulty_commit(conn: SqlCipherConnection, operation: str) -> None:
        if operation in fail_on_operations:
            raise PersistenceError(
                f"Injected commit uncertainty on {operation}",
                error_code="COMMIT_OUTCOME_UNKNOWN",
            )
        conn.commit()

    db_path, provider, _coord, session_repo, door_sim, _btn, runtime_status, controller = (
        _setup_phase4(tmp_path, commit_fn=_faulty_commit)
    )
    await door_sim.start()
    try:
        # Normal arrival + confirmation succeeds while DB is healthy.
        await door_sim.trigger_door_open(external_event_id="evt-db-ok", now_ms=10_000.0)
        status_before = await controller.get_status()
        assert status_before.session is not None
        session_id = status_before.session.id
        await controller.confirm_arrival_by_child(session_id=session_id)

        # Inject commit failure on task outcome persistence -> must fail cleanly without claiming
        # completion, roll back the uncommitted step, and halt into DEGRADED_RECOVERY_MODE.
        fail_on_operations.add("record_step_outcome")
        with pytest.raises(PersistenceError) as exc_info:
            await controller.report_task_completed(session_id=session_id)
        assert exc_info.value.error_code == "COMMIT_OUTCOME_UNKNOWN"

        assert controller.is_degraded is True
        assert controller.degraded_error_code == "COMMIT_OUTCOME_UNKNOWN"
        assert runtime_status.ready is False
        assert runtime_status.database_ready is False
        assert runtime_status.database_status == "degraded"
        assert _count_rows(db_path, provider, "SESSION_STEP_STATES") == 0

        # Subsequent task/arrival calls remain halted in DEGRADED_RECOVERY_MODE.
        degraded_status = await controller.get_status()
        assert degraded_status.fsm_state == FsmState.DEGRADED_RECOVERY_MODE
        assert degraded_status.degraded_mode is True

        with pytest.raises(DegradedRecoveryHaltedError):
            await controller.report_task_completed(session_id=session_id)

        # Verify repo did not invent RAM-only durable claim: 0 completed steps stored.
        assert len(session_repo.get_session_step_states(session_id)) == 0
    finally:
        controller.detach_adapters()
        await door_sim.stop()
