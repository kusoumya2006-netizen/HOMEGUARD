"""Phase 8 tests: 15-state FSM matrix, 5-category verification, scheduler, Signals A-D."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import SecretBytes

from homeguard.adapters.door import (
    AdapterHealthState,
    DoorEvent,
    DoorEventType,
    DoorPhysicalState,
)
from homeguard.domain.enums import (
    EnvironmentMode,
    FsmState,
    RecoveryGateState,
    Role,
    VerificationStatus,
)
from homeguard.orchestrator import ArrivalController, OperationalRecoveryCoordinator
from homeguard.persistence import (
    DemoTaskSpec,
    DevLocalKeyProvider,
    PersistenceError,
    PrimaryWriterCoordinator,
    ReminderRepository,
    SafetyRepository,
    SessionRepository,
    apply_migrations,
    open_encrypted_connection,
)
from homeguard.safety import (
    CalmCheckResolution,
    EmergencySignalInput,
    MultiSignalEmergencyEvaluator,
    SafetyCoordinator,
)
from homeguard.tasks import (
    DeterministicRoutineRunner,
    PhysicalSensorEvent,
    ReminderScheduler,
    SensorMappingValidationError,
    evaluate_step_completion,
    validate_sensor_mapping,
)


def _setup_repos(
    tmp_path: Path,
    *,
    commit_fn: object | None = None,
) -> tuple[
    Path,
    DevLocalKeyProvider,
    PrimaryWriterCoordinator,
    SessionRepository,
    SafetyRepository,
    ReminderRepository,
]:
    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    data_dir.chmod(0o700)
    state_dir.chmod(0o700)
    db_path = data_dir / "homeguard.db"
    provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        metadata_state_dir=state_dir,
    )
    writer = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        apply_migrations(conn)
    finally:
        conn.close()
    sess_repo = SessionRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=writer,
        commit_fn=commit_fn,  # type: ignore[arg-type]
    )
    safe_repo = SafetyRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=writer,
        commit_fn=commit_fn,  # type: ignore[arg-type]
    )
    rem_repo = ReminderRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=writer,
    )
    return db_path, provider, writer, sess_repo, safe_repo, rem_repo


def _door_opened_event(suffix: str) -> DoorEvent:
    return DoorEvent(
        event_id=f"door-ev-{suffix}",
        external_event_id=f"ext-{suffix}",
        event_type=DoorEventType.DOOR_OPENED,
        door_state=DoorPhysicalState.OPEN,
        sequence_no=1,
        health_state=AdapterHealthState.HEALTHY,
        occurred_at_utc=datetime(2026, 12, 7, 15, 0, tzinfo=UTC),
        source_adapter="sim-door-1",
        door_id="front-door",
    )


def test_five_category_verification_and_sensor_mapping_strictness(tmp_path: Path) -> None:
    # Reject missing fields or indirect proxy wording
    with pytest.raises(SensorMappingValidationError):
        validate_sensor_mapping(
            verification_mode=VerificationStatus.SENSOR_VERIFIED,
            sensor_id="motion-hall",
            expected_sensor_event="inferred_backpack_near_hook",
            established_physical_fact="backpack_hung",
        )
    with pytest.raises(SensorMappingValidationError):
        validate_sensor_mapping(
            verification_mode=VerificationStatus.SENSOR_VERIFIED,
            sensor_id="hook-1",
            expected_sensor_event="HOOK_LOADED",
            established_physical_fact=None,
        )

    _db_path, _prov, _wr, sess_repo, _safe, _rem = _setup_repos(tmp_path)
    specs = [
        DemoTaskSpec(
            step_id="step-child",
            step_order=1,
            title="Wash Hands",
            prompt_template="Wash your hands",
            verification_mode=VerificationStatus.CHILD_REPORTED,
        ),
        DemoTaskSpec(
            step_id="step-duration",
            step_order=2,
            title="Unload Lunchbox Timer",
            prompt_template="Take 60 seconds to unpack your lunchbox",
            verification_mode=VerificationStatus.DURATION_ELAPSED,
        ),
    ]
    runner = DeterministicRoutineRunner(sess_repo, demo_tasks=specs)
    ctrl = ArrivalController(repository=sess_repo, routine_runner=runner)
    ctrl.initialize()
    sess_repo.upsert_routine_step(
        routine_id="routine-demo-arrival",
        step_id="step-sensor",
        step_order=3,
        title="Hang Backpack",
        prompt_template="Hang backpack on hook",
        verification_mode=VerificationStatus.SENSOR_VERIFIED,
        sensor_id="hook-contact-1",
        expected_sensor_event="HOOK_LOADED",
        established_physical_fact="hook_contact_closed",
    )

    async def _run() -> None:
        res = await ctrl.handle_door_event(_door_opened_event("cat5"))
        assert res.session is not None
        sid = res.session.id
        await ctrl.confirm_arrival_by_child(session_id=sid)

        # Category 1: CHILD_REPORTED
        step1_out = await ctrl.report_task_completed(session_id=sid)
        assert step1_out.step_state.verification_status == VerificationStatus.CHILD_REPORTED

        # Category 2: DURATION_ELAPSED displays exact unverified physical completion badge
        eval2, res2 = await ctrl.complete_duration_elapsed_step(
            step_id="step-duration",
            elapsed_seconds=65.0,
            required_duration_seconds=60.0,
            session_id=sid,
        )
        assert eval2 is not None and res2 is not None
        assert eval2.verification_status == VerificationStatus.DURATION_ELAPSED
        assert eval2.display_badge == "Timer Elapsed (Unverified Physical Completion)"

        # SENSOR_VERIFIED ignores child voice and requires matching PhysicalSensorEvent
        sensor_step = [
            st
            for st in sess_repo.get_routine_steps("routine-demo-arrival")
            if st.id == "step-sensor"
        ][0]
        assert evaluate_step_completion(sensor_step, child_reported=True) is None
        eval3, res3 = await ctrl.process_physical_sensor_event(
            PhysicalSensorEvent(
                sensor_id="hook-contact-1",
                event_name="HOOK_LOADED",
                observed_at_utc=datetime(2026, 12, 7, 15, 5, tzinfo=UTC),
                source_adapter="zigbee-contact",
            ),
            session_id=sid,
        )
        assert eval3 is not None and res3 is not None
        assert eval3.verification_status == VerificationStatus.SENSOR_VERIFIED
        assert eval3.established_physical_fact == "hook_contact_closed"
        assert res3.session_completed is True

    asyncio.run(_run())


def test_persistent_scheduler_help_pause_floor_coalescing_and_cutoff(tmp_path: Path) -> None:
    _db_path, _prov, _wr, sess_repo, safe_repo, rem_repo = _setup_repos(tmp_path)
    ctrl = ArrivalController(repository=sess_repo)
    ctrl.initialize()
    safety = SafetyCoordinator(
        repository=safe_repo,
        context_provider=ctrl.get_safety_context,
        on_fsm_update=ctrl.update_ram_fsm_state,
    )
    ctrl.attach_safety_coordinator(safety)
    scheduler = ReminderScheduler(reminder_repository=rem_repo, session_repository=sess_repo)

    t0 = datetime(2026, 12, 7, 15, 0, tzinfo=UTC)

    async def _run() -> None:
        res = await ctrl.handle_door_event(_door_opened_event("sched"))
        assert res.session is not None
        sid = res.session.id
        _, first_step = await ctrl.confirm_arrival_by_child(session_id=sid)
        assert first_step is not None

        # Schedule 2 overdue jobs simulating missed firings across SIGKILL, plus 1 active pause
        scheduler.schedule_step_reminder(
            session_id=sid, step=first_step, attempt_no=1, delay_seconds=10, now_utc=t0
        )
        scheduler.schedule_step_reminder(
            session_id=sid, step=first_step, attempt_no=2, delay_seconds=15, now_utc=t0
        )
        # Reconcile at t0 + 30s -> coalesces to <= 1 firing!
        tick1 = scheduler.reconcile_startup(now_utc=t0 + timedelta(seconds=30))
        assert len(tick1.fired) == 1
        assert tick1.coalesced_cancelled_count == 1

        # Schedule attempt 3 due in 10s, enter HELP_INTERRUPT, resume -> floor >= 30s!
        scheduler.schedule_step_reminder(
            session_id=sid, step=first_step, attempt_no=3, delay_seconds=10, now_utc=t0
        )
        await safety.request_help()
        paused = scheduler.pause_for_help(session_id=sid, paused_at_utc=t0 + timedelta(seconds=5))
        assert paused == 1
        await safety.resolve_help()
        resumed_at = t0 + timedelta(seconds=40)
        resumed = scheduler.resume_after_help(session_id=sid, resumed_at_utc=resumed_at)
        assert len(resumed) == 1
        due_dt = datetime.fromisoformat(resumed[0].due_at_utc)
        assert (due_dt - resumed_at).total_seconds() >= 30.0

        # Cutoff expiry closes stale session & cancels pending jobs cleanly
        tick_cutoff = scheduler.reconcile_startup(
            now_utc=t0 + timedelta(hours=6),
            cutoff_utc_by_session={sid: t0 + timedelta(hours=5)},
        )
        assert sid in tick_cutoff.expired_session_ids
        assert sess_repo.get_active_session() is None

    asyncio.run(_run())


def test_emergency_preemption_all_14_states_and_10_db_unavailable_states(tmp_path: Path) -> None:
    _db_path, _prov, _wr, sess_repo, safe_repo, _rem = _setup_repos(tmp_path)
    all_non_emergency = [s for s in FsmState if s != FsmState.EMERGENCY_ACTIVE]
    assert len(all_non_emergency) == 14

    async def _test_all_preemptions() -> None:
        for state in all_non_emergency:
            coord = SafetyCoordinator(
                repository=safe_repo,
                context_provider=lambda s=state: (None, s, False),  # type: ignore[misc]
            )
            snap = await coord.trigger_emergency(trigger_source="TEST_MATRIX")
            assert snap.active is True
            assert snap.preempted_from_state == state
            assert coord.last_latency_measurement is not None
            assert coord.last_latency_measurement.within_budget is True

        # Signals A-D + 8-second calm check behavior
        evaluator = MultiSignalEmergencyEvaluator()
        flagged, benign, _ = evaluator.analyze_utterance_locally(
            "I was reading a story about a fire"
        )
        assert flagged is True and benign is True
        dec_benign = evaluator.evaluate_signals(
            EmergencySignalInput(
                keyword_phrase_redacted_flag=flagged,
                benign_context_flag=benign,
            )
        )
        assert dec_benign.action == "NO_EMERGENCY"

        # Real distress without benign framing starts 8s calm check, silence escalates
        coord = SafetyCoordinator(
            repository=safe_repo,
            context_provider=lambda: (None, FsmState.TASK_PROMPTING, False),
        )
        dec_real = await coord.evaluate_and_handle_signals(
            EmergencySignalInput(keyword_phrase_redacted_flag=True, benign_context_flag=False)
        )
        assert dec_real.action == "START_8S_CALM_CHECK"
        assert coord.is_calm_check_pending is True
        res = await coord.resolve_calm_check(elapsed_seconds=8.0)
        assert res == CalmCheckResolution.SILENCE_TIMEOUT_ESCALATE
        assert coord.is_emergency_active is True

        # Test all 10 non-emergency DB_UNAVAILABLE transitions -> DEGRADED_RECOVERY_MODE
        db_fail_states = [
            FsmState.IDLE,
            FsmState.ARRIVAL_CONFIRMATION,
            FsmState.SESSION_ACTIVE,
            FsmState.TASK_PROMPTING,
            FsmState.AWAITING_COMPLETION,
            FsmState.REMINDER_COOLDOWN,
            FsmState.HELP_INTERRUPT,
            FsmState.STEP_RESOLVED,
            FsmState.STEP_CANNOT_COMPLETE,
            FsmState.PARENT_PAUSED,
        ]
        for st in db_fail_states:
            ctrl = ArrivalController(repository=sess_repo)
            ctrl.update_ram_fsm_state(None, st)
            ctrl.mark_degraded_mode(PersistenceError("disk_io", error_code="DB_WRITE_FAILED"))
            view = await ctrl.get_status()
            assert view.degraded_mode is True
            assert view.fsm_state == FsmState.DEGRADED_RECOVERY_MODE

    asyncio.run(_test_all_preemptions())


def test_commit_outcome_unknown_and_three_gate_operational_recovery(tmp_path: Path) -> None:
    fail_commit = [True]

    def _flaky_commit(conn: object, op: str) -> None:
        if fail_commit[0] and op in ("record_step_outcome", "transition_fsm_state"):
            raise RuntimeError("simulated disk hang after COMMIT")
        conn.commit()  # type: ignore[attr-defined]

    db_path, provider, writer, sess_repo, safe_repo, rem_repo = _setup_repos(
        tmp_path,
        commit_fn=_flaky_commit,
    )
    ctrl = ArrivalController(repository=sess_repo)
    ctrl.initialize()
    rec_coord = OperationalRecoveryCoordinator(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=writer,
        environment=EnvironmentMode.TEST,
        on_recovery_completed=ctrl.clear_degraded_recovery_mode,
    )

    async def _run() -> None:
        res = await ctrl.handle_door_event(_door_opened_event("commit-unk"))
        assert res.session is not None
        sid = res.session.id
        await ctrl.confirm_arrival_by_child(session_id=sid)

        with pytest.raises(PersistenceError) as exc_info:
            await ctrl.report_task_completed(session_id=sid)
        assert exc_info.value.error_code == "COMMIT_OUTCOME_UNKNOWN"
        assert ctrl.is_degraded is True
        rec_coord.enter_degraded_recovery_mode()

        # Gate 1 STORAGE_HEALTHY alone MUST NOT exit DEGRADED_RECOVERY_MODE!
        fail_commit[0] = False
        assert rec_coord.verify_storage_healthy_only() is True
        assert rec_coord.state == RecoveryGateState.STORAGE_HEALTHY
        assert ctrl.is_degraded is True

        # Non-ADMIN_PARENT denied on Gate 2
        with pytest.raises(PermissionError):
            await rec_coord.authorize_and_reconcile(
                actor_id="cg-1",
                actor_role=Role.CAREGIVER,
            )

        # Gate 2 & Gate 3 by ADMIN_PARENT closes open session as ENDED_BY_STORAGE_RECOVERY -> IDLE
        report = await rec_coord.authorize_and_reconcile(
            actor_id="admin-1",
            actor_role=Role.ADMIN_PARENT,
        )
        assert report.recovery_gate_state == RecoveryGateState.SESSION_RECONCILIATION_COMPLETE
        assert report.closed_sessions >= 1
        assert report.fsm_state_after == FsmState.IDLE
        final_view = await ctrl.get_status()
        assert final_view.degraded_mode is False
        assert final_view.fsm_state == FsmState.IDLE
        _ = (safe_repo, rem_repo, SecretBytes)

    asyncio.run(_run())
