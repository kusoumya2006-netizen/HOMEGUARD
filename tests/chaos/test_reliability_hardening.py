"""Phase 7 reliability hardening & fault-injection regression suite."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from homeguard.adapters.door import (
    AdapterHealthState,
    DoorAdapterError,
    DoorEvent,
    DoorEventConditioningPipeline,
    DoorEventDisposition,
    DoorEventType,
    DoorPhysicalState,
    SimulatorAdapter,
)
from homeguard.domain.enums import EnvironmentMode, FsmState, Role, VerificationStatus
from homeguard.orchestrator import ArrivalController, OperationalRecoveryCoordinator
from homeguard.persistence import (
    BackupMetadataError,
    BackupService,
    BackupVerificationError,
    DevLocalKeyProvider,
    PersistenceError,
    PrimaryWriterCoordinator,
    ReminderRepository,
    SafetyRepository,
    SessionRepository,
    apply_migrations,
    open_encrypted_connection,
)
from homeguard.safety import AuditStorageRequiredError, SafetyCoordinator
from homeguard.tasks import DeterministicRoutineRunner, PhysicalSensorEvent, ReminderScheduler


def _setup_environment(
    tmp_path: Path,
) -> tuple[
    Path,
    Path,
    DevLocalKeyProvider,
    PrimaryWriterCoordinator,
    SessionRepository,
    SafetyRepository,
    ReminderRepository,
]:
    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    for folder in (data_dir, state_dir):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.chmod(0o700)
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
    )
    safe_repo = SafetyRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=writer,
    )
    rem_repo = ReminderRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=writer,
    )
    return db_path, state_dir, provider, writer, sess_repo, safe_repo, rem_repo


def _door_opened_event(
    suffix: str,
    *,
    seq: int = 1,
    occurred_at_utc: datetime | None = None,
) -> DoorEvent:
    return DoorEvent(
        event_id=f"door-{suffix}-{seq}",
        external_event_id=f"ext-{suffix}-{seq}",
        source_adapter="simulator-door-1",
        door_id="front_door",
        event_type=DoorEventType.DOOR_OPENED,
        door_state=DoorPhysicalState.OPEN,
        health_state=AdapterHealthState.HEALTHY,
        occurred_at_utc=occurred_at_utc or datetime.now(tz=UTC),
        sequence_no=seq,
    )


def _wire_stack(
    *,
    sess_repo: SessionRepository,
    safe_repo: SafetyRepository,
    rem_repo: ReminderRepository,
    now_fn: object | None = None,
) -> tuple[ArrivalController, SafetyCoordinator, ReminderScheduler]:
    utc_fn = now_fn or (lambda: datetime.now(tz=UTC))
    scheduler = ReminderScheduler(
        reminder_repository=rem_repo,
        session_repository=sess_repo,
        utc_now_fn=utc_fn,  # type: ignore[arg-type]
    )
    runner = DeterministicRoutineRunner(sess_repo)
    ctrl = ArrivalController(
        repository=sess_repo,
        routine_runner=runner,
        enforce_sensor_freshness=True,
        utc_now_fn=utc_fn,  # type: ignore[arg-type]
    )
    safety = SafetyCoordinator(
        repository=safe_repo,
        context_provider=ctrl.get_safety_context,
        on_fsm_update=ctrl.update_ram_fsm_state,
        on_emergency_cleared=ctrl.on_emergency_cleared,
        on_help_requested=lambda sid, ts: scheduler.pause_for_help(
            session_id=sid, paused_at_utc=ts
        ),
        on_help_resolved=lambda sid, ts: scheduler.resume_after_help(
            session_id=sid, resumed_at_utc=ts
        ),
        utc_now_fn=utc_fn,  # type: ignore[arg-type]
    )
    ctrl.attach_safety_coordinator(safety)
    ctrl.initialize()
    return ctrl, safety, scheduler


def test_crash_restart_preserves_session_emergency_and_allows_parent_clearance(
    tmp_path: Path,
) -> None:
    _db_path, _state_dir, _prov, _wr, sess_repo, safe_repo, rem_repo = _setup_environment(
        tmp_path
    )

    async def _run() -> None:
        ctrl1, safety1, _ = _wire_stack(
            sess_repo=sess_repo,
            safe_repo=safe_repo,
            rem_repo=rem_repo,
        )
        res = await ctrl1.handle_door_event(_door_opened_event("em-restart"))
        assert res.session is not None
        await ctrl1.confirm_arrival_by_child(session_id=res.session.id)
        snap = await safety1.trigger_emergency(
            trigger_source="LONG_PRESS_EMERGENCY",
            physical_hold_duration_ms=3200.0,
        )
        assert snap.active is True
        assert snap.alert_id is not None

        # Simulate full process restart: brand-new ArrivalController & SafetyCoordinator
        ctrl2, safety2, _ = _wire_stack(
            sess_repo=sess_repo,
            safe_repo=safe_repo,
            rem_repo=rem_repo,
        )
        view2 = safety2.get_state_view()
        assert view2.emergency.active is True
        assert view2.fsm_state == FsmState.EMERGENCY_ACTIVE
        assert view2.emergency.session_id == res.session.id
        assert view2.emergency.alert_id == snap.alert_id

        # New arrival must remain blocked while persisted EMERGENCY_ACTIVE is uncleared
        blocked = await ctrl2.handle_door_event(_door_opened_event("em-restart-2", seq=2))
        assert blocked.created is False
        assert blocked.reason == "emergency_active"

        # Authenticated ADMIN_PARENT clearance works cleanly using rehydrated alert/session
        cleared = await safety2.clear_emergency(
            actor_id="parent-1",
            actor_role=Role.ADMIN_PARENT,
        )
        assert cleared.active is False
        assert (await ctrl2.get_status()).fsm_state == FsmState.IDLE

    asyncio.run(_run())


def test_crash_restart_preserves_unsessioned_emergency_until_cleared(
    tmp_path: Path,
) -> None:
    _db_path, _state_dir, _prov, _wr, sess_repo, safe_repo, rem_repo = _setup_environment(
        tmp_path
    )

    async def _run() -> None:
        _ctrl1, safety1, _ = _wire_stack(
            sess_repo=sess_repo,
            safe_repo=safe_repo,
            rem_repo=rem_repo,
        )
        snap = await safety1.trigger_emergency(trigger_source="VOICE_PANIC_FALLBACK")
        assert snap.active is True
        assert snap.session_id is None
        assert snap.alert_id is not None

        # Restart with no open SESSIONS row -> global PARENT_ALERTS row must still lock RAM
        ctrl2, safety2, _ = _wire_stack(
            sess_repo=sess_repo,
            safe_repo=safe_repo,
            rem_repo=rem_repo,
        )
        assert safety2.is_emergency_active is True
        assert safety2.get_state_view().emergency.alert_id == snap.alert_id
        assert (await ctrl2.get_status()).fsm_state == FsmState.EMERGENCY_ACTIVE

        await safety2.clear_emergency(actor_id="parent-1", actor_role=Role.ADMIN_PARENT)

        # Subsequent restart after clearance stays cleanly IDLE
        _ctrl3, safety3, _ = _wire_stack(
            sess_repo=sess_repo,
            safe_repo=safe_repo,
            rem_repo=rem_repo,
        )
        assert safety3.is_emergency_active is False

    asyncio.run(_run())


def test_help_interrupt_pauses_resumes_scheduler_and_survives_restart(
    tmp_path: Path,
) -> None:
    db_path, _state_dir, prov, writer, sess_repo, safe_repo, rem_repo = _setup_environment(
        tmp_path
    )
    t0 = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)
    clock = [t0]

    async def _run() -> None:
        ctrl1, safety1, sched1 = _wire_stack(
            sess_repo=sess_repo,
            safe_repo=safe_repo,
            rem_repo=rem_repo,
            now_fn=lambda: clock[0],
        )
        opened = await ctrl1.handle_door_event(_door_opened_event("help-sched"))
        assert opened.session is not None
        sid = opened.session.id
        _, first_step = await ctrl1.confirm_arrival_by_child(session_id=sid)
        assert first_step is not None

        sched1.schedule_step_reminder(
            session_id=sid,
            step=first_step,
            attempt_no=1,
            delay_seconds=10,
            now_utc=clock[0],
        )
        clock[0] = t0 + timedelta(seconds=3)
        help_res = await safety1.request_help(reason="where_are_shoes")
        assert help_res.fsm_state == FsmState.HELP_INTERRUPT

        # Verify REMINDER_JOBS persisted as PAUSED_FOR_HELP via Help hook
        jobs_paused = rem_repo.list_reminders(sid)
        assert len(jobs_paused) == 1
        assert jobs_paused[0].status == "PAUSED_FOR_HELP"

        # Restart mid-HELP_INTERRUPT -> SafetyCoordinator restores help_active without new alert
        ctrl2, safety2, _sched2 = _wire_stack(
            sess_repo=sess_repo,
            safe_repo=safe_repo,
            rem_repo=rem_repo,
            now_fn=lambda: clock[0],
        )
        assert safety2.is_help_active is True
        assert (await ctrl2.get_status()).fsm_state == FsmState.HELP_INTERRUPT

        # Resolving after restart resumes paused reminder with >= 30s grace floor
        clock[0] = t0 + timedelta(seconds=40)
        resumed_sess = await safety2.resolve_help()
        assert resumed_sess.fsm_state == FsmState.SESSION_ACTIVE
        jobs_resumed = rem_repo.list_reminders(sid)
        assert len(jobs_resumed) == 1
        assert jobs_resumed[0].status == "PENDING"
        rem_delta = (datetime.fromisoformat(jobs_resumed[0].due_at_utc) - clock[0]).total_seconds()
        assert rem_delta >= 30.0

        # Enter Help & escalate -> restart preserves help_escalated without duplicate alerts
        await safety2.request_help(reason="second_question")
        await safety2.escalate_help(reason="timeout")
        _ctrl3, safety3, _ = _wire_stack(
            sess_repo=sess_repo,
            safe_repo=safe_repo,
            rem_repo=rem_repo,
            now_fn=lambda: clock[0],
        )
        assert safety3.is_help_escalated is True
        conn = open_encrypted_connection(db_path, prov.get_primary_dek(), readonly=True)
        try:
            with writer.acquire():
                esc_count = conn.execute(
                    "SELECT COUNT(*) FROM PARENT_ALERTS "
                    "WHERE session_id = ? AND category = 'ESCALATED_HELP';",
                    (sid,),
                ).fetchone()
            assert esc_count is not None and int(esc_count[0]) == 1
        finally:
            conn.close()

    asyncio.run(_run())


def test_door_pipeline_isolates_subscriber_failures_and_drops_duplicates() -> None:
    pipeline = DoorEventConditioningPipeline()
    delivered_healthy: list[str] = []

    def _failing_subscriber(_event: DoorEvent) -> None:
        raise RuntimeError("transient downstream failure")

    async def _healthy_subscriber(event: DoorEvent) -> None:
        delivered_healthy.append(event.event_id)

    pipeline.subscribe(_failing_subscriber)
    pipeline.subscribe(_healthy_subscriber)

    async def _run() -> None:
        ev1 = _door_opened_event("pipe-iso", seq=10)
        d1 = await pipeline.process_event(ev1, now_ms=1000.0)
        assert d1.disposition == DoorEventDisposition.EMITTED
        assert delivered_healthy == ["door-pipe-iso-10"]

        # Duplicate external ID and out-of-order lower sequence number rejected safely
        d_dup = await pipeline.process_event(ev1, now_ms=1500.0)
        assert d_dup.disposition == DoorEventDisposition.DUPLICATE_IGNORED
        d_ooo = await pipeline.process_event(
            DoorEvent(
                event_id="door-pipe-iso-9",
                external_event_id="ext-pipe-iso-9",
                source_adapter="simulator-door-1",
                door_id="front_door",
                event_type=DoorEventType.DOOR_CLOSED,
                door_state=DoorPhysicalState.CLOSED,
                health_state=AdapterHealthState.HEALTHY,
                occurred_at_utc=datetime.now(tz=UTC),
                sequence_no=9,
            ),
            now_ms=2000.0,
        )
        assert d_ooo.disposition == DoorEventDisposition.DUPLICATE_IGNORED
        assert d_ooo.reason == "non_monotonic_sequence"
        assert delivered_healthy == ["door-pipe-iso-10"]

    asyncio.run(_run())


def test_stale_future_and_disconnected_sensor_events_refused_for_sensor_verified(
    tmp_path: Path,
) -> None:
    _db_path, _state_dir, _prov, _wr, sess_repo, safe_repo, rem_repo = _setup_environment(
        tmp_path
    )
    t0 = datetime(2026, 12, 8, 16, 0, tzinfo=UTC)
    clock = [t0]

    runner = DeterministicRoutineRunner(sess_repo)
    ctrl = ArrivalController(
        repository=sess_repo,
        routine_runner=runner,
        enforce_sensor_freshness=True,
        max_sensor_age_seconds=120.0,
        utc_now_fn=lambda: clock[0],
    )
    safety = SafetyCoordinator(
        repository=safe_repo,
        context_provider=ctrl.get_safety_context,
        on_fsm_update=ctrl.update_ram_fsm_state,
        utc_now_fn=lambda: clock[0],
    )
    ctrl.attach_safety_coordinator(safety)
    ctrl.initialize()
    sess_repo.upsert_routine_step(
        routine_id="routine-demo-arrival",
        step_id="step-demo-1",
        step_order=1,
        title="Hang Backpack",
        prompt_template="Hang backpack on hook",
        verification_mode=VerificationStatus.SENSOR_VERIFIED,
        sensor_id="hook-contact-1",
        expected_sensor_event="HOOK_LOADED",
        established_physical_fact="hook_contact_closed",
    )

    async def _run() -> None:
        opened = await ctrl.handle_door_event(
            _door_opened_event("sensor-stale", occurred_at_utc=t0)
        )
        assert opened.session is not None
        sid = opened.session.id
        await ctrl.confirm_arrival_by_child(session_id=sid)

        # 1. Pre-session reading rejected
        eval_pre, res_pre = await ctrl.process_physical_sensor_event(
            PhysicalSensorEvent(
                sensor_id="hook-contact-1",
                event_name="HOOK_LOADED",
                observed_at_utc=t0 - timedelta(seconds=5),
                source_adapter="simulator-door-1",
            ),
            session_id=sid,
        )
        assert eval_pre is None and res_pre is None

        # 2. Future-skewed (>30s) reading rejected
        eval_fut, res_fut = await ctrl.process_physical_sensor_event(
            PhysicalSensorEvent(
                sensor_id="hook-contact-1",
                event_name="HOOK_LOADED",
                observed_at_utc=t0 + timedelta(seconds=60),
                source_adapter="simulator-door-1",
            ),
            session_id=sid,
        )
        assert eval_fut is None and res_fut is None

        # 3. Stale (>120s old) reading rejected
        clock[0] = t0 + timedelta(seconds=200)
        eval_old, res_old = await ctrl.process_physical_sensor_event(
            PhysicalSensorEvent(
                sensor_id="hook-contact-1",
                event_name="HOOK_LOADED",
                observed_at_utc=t0 + timedelta(seconds=10),
                source_adapter="simulator-door-1",
            ),
            session_id=sid,
        )
        assert eval_old is None and res_old is None

        # 4. Disconnected adapter rejected even with fresh timestamp
        adapter = SimulatorAdapter(adapter_id="simulator-door-1")
        ctrl.attach_door_adapter(adapter)  # not started => health_state=STOPPED, connected=False
        eval_disc, res_disc = await ctrl.process_physical_sensor_event(
            PhysicalSensorEvent(
                sensor_id="hook-contact-1",
                event_name="HOOK_LOADED",
                observed_at_utc=clock[0],
                source_adapter="simulator-door-1",
            ),
            session_id=sid,
        )
        assert eval_disc is None and res_disc is None

        # 5. Connected healthy adapter with fresh observation succeeds cleanly
        await adapter.start()
        try:
            eval_ok, res_ok = await ctrl.process_physical_sensor_event(
                PhysicalSensorEvent(
                    sensor_id="hook-contact-1",
                    event_name="HOOK_LOADED",
                    observed_at_utc=clock[0],
                    source_adapter="simulator-door-1",
                ),
                session_id=sid,
            )
            assert eval_ok is not None and res_ok is not None
            assert eval_ok.verification_status == VerificationStatus.SENSOR_VERIFIED
        finally:
            await adapter.stop()

    asyncio.run(_run())


def test_db_outage_retains_emergency_and_blocks_recovery_until_cleared(
    tmp_path: Path,
) -> None:
    db_path, _state_dir, prov, writer, sess_repo, safe_repo, rem_repo = _setup_environment(
        tmp_path
    )
    failing_safe_repo = SafetyRepository(
        db_path=db_path,
        key_provider=prov,
        writer_coordinator=writer,
        commit_fn=lambda _conn, _op: (_ for _ in ()).throw(
            PersistenceError("disk offline", error_code="DB_UNAVAILABLE")
        ),
    )

    async def _run() -> None:
        ctrl = ArrivalController(repository=sess_repo)
        safety = SafetyCoordinator(
            repository=failing_safe_repo,
            context_provider=ctrl.get_safety_context,
            on_fsm_update=ctrl.update_ram_fsm_state,
            on_db_failure=ctrl.mark_degraded_mode,
        )
        ctrl.attach_safety_coordinator(safety)
        ctrl.initialize()

        snap = await safety.trigger_emergency(trigger_source="LONG_PRESS_EMERGENCY")
        assert snap.active is True
        assert snap.storage_unavailable is True
        assert snap.durable_persisted is False

        with pytest.raises(AuditStorageRequiredError):
            await safety.clear_emergency(actor_id="parent-1", actor_role=Role.ADMIN_PARENT)
        assert safety.is_emergency_active is True

        rec = OperationalRecoveryCoordinator(
            db_path=db_path,
            key_provider=prov,
            writer_coordinator=writer,
            environment=EnvironmentMode.TEST,
            initial_degraded=True,
        )
        with pytest.raises(PersistenceError) as exc_info:
            await rec.authorize_and_reconcile(
                actor_id="parent-1",
                actor_role=Role.ADMIN_PARENT,
                block_if_emergency_active=safety.is_emergency_active,
            )
        assert exc_info.value.error_code == "EMERGENCY_STILL_ACTIVE"

    asyncio.run(_run())


def test_backup_corruption_wrong_key_and_interrupted_restore_rollback(
    tmp_path: Path,
) -> None:
    db_path, state_dir, prov, writer, sess_repo, _safe_repo, _rem = _setup_environment(tmp_path)
    staging_dir = tmp_path / "staging"
    backup_dir = tmp_path / "backups"
    other_state = tmp_path / "other_state"
    for d in (staging_dir, backup_dir, other_state):
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        d.chmod(0o700)

    # Seed pre-backup row & backup
    DeterministicRoutineRunner(sess_repo).seed_default_routine()
    backup_svc = BackupService(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        local_staging_dir=staging_dir,
        backup_dir=backup_dir,
        key_provider=prov,
        writer_coordinator=writer,
    )
    artifact = backup_svc.create_backup()

    # Record post-backup marker row in live DB so rollback preserves it cleanly
    async def _seed_live() -> str:
        ctrl = ArrivalController(repository=sess_repo)
        ctrl.initialize()
        res = await ctrl.handle_door_event(_door_opened_event("live-sentinel"))
        assert res.session is not None
        return res.session.id

    live_sid = asyncio.run(_seed_live())

    # 1. Wrong key fails verification without modifying DB
    wrong_prov = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        metadata_state_dir=other_state,
    )
    wrong_svc = BackupService(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        local_staging_dir=staging_dir,
        backup_dir=backup_dir,
        key_provider=wrong_prov,
        writer_coordinator=writer,
    )
    with pytest.raises((BackupMetadataError, BackupVerificationError)):
        wrong_svc.verify_backup(artifact.backup_id)

    # 2. Interrupted restore after ACTIVATING marker (simulated SIGKILL) rolls back on reconcile
    def _crash_hook(phase: str) -> None:
        if phase == "after_preserve_originals":
            raise SystemExit("simulated sigkill during restore")

    with pytest.raises(SystemExit, match="simulated sigkill"):
        backup_svc.restore_backup(
            artifact.backup_id,
            target_db_path=db_path,
            stage_hook=_crash_hook,
        )

    reconciled = backup_svc.reconcile_restore_activation(target_db_path=db_path)
    assert reconciled.recovered is True
    assert reconciled.action_taken == "rolled_back_to_previous"
    assert sess_repo.get_session(live_sid) is not None

    # 3. Corrupted backup payload fails hash check before touching live DB
    payload_bytes = artifact.payload_path.read_bytes()
    artifact.payload_path.write_bytes(payload_bytes[:-16] + b"\x00" * 16)
    with pytest.raises(BackupVerificationError) as verr:
        backup_svc.restore_backup(artifact.backup_id, target_db_path=db_path)
    assert verr.value.error_code == "BACKUP_HASH_MISMATCH"
    assert sess_repo.get_session(live_sid) is not None

    # 4. Tampered metadata HMAC fails metadata verification
    meta_doc = json.loads(artifact.metadata_path.read_text(encoding="utf-8"))
    meta_doc["payload_size_bytes"] = meta_doc["payload_size_bytes"] + 1
    artifact.metadata_path.write_text(json.dumps(meta_doc), encoding="utf-8")
    with pytest.raises((BackupMetadataError, BackupVerificationError)):
        backup_svc.verify_backup(artifact.backup_id)
    assert sess_repo.get_session(live_sid) is not None
    assert (state_dir / "homeguard.keys.json").exists() or state_dir.exists()

    # 5. Incomplete backup (missing payload file) is rejected without altering DB
    artifact2 = backup_svc.create_backup()
    artifact2.payload_path.unlink()
    with pytest.raises(PersistenceError):
        backup_svc.verify_backup(artifact2.backup_id)
    assert sess_repo.get_session(live_sid) is not None


def test_restart_during_active_arrival_and_incomplete_routine_preserves_state(
    tmp_path: Path,
) -> None:
    _db_path, _state_dir, _prov, _wr, sess_repo, safe_repo, rem_repo = _setup_environment(
        tmp_path
    )

    async def _run() -> None:
        ctrl1, _safety1, _sched1 = _wire_stack(
            sess_repo=sess_repo,
            safe_repo=safe_repo,
            rem_repo=rem_repo,
        )
        opened = await ctrl1.handle_door_event(_door_opened_event("active-arr"))
        assert opened.created is True and opened.session is not None
        sid = opened.session.id

        # Restart mid-ARRIVAL_CONFIRMATION: duplicate door open must NOT create 2nd session
        ctrl2, _safety2, _sched2 = _wire_stack(
            sess_repo=sess_repo,
            safe_repo=safe_repo,
            rem_repo=rem_repo,
        )
        view_arr = await ctrl2.get_status()
        assert view_arr.fsm_state == FsmState.ARRIVAL_CONFIRMATION
        assert view_arr.identity_verified is False
        dup_open = await ctrl2.handle_door_event(_door_opened_event("active-arr-2", seq=2))
        assert dup_open.created is False
        assert dup_open.session is not None and dup_open.session.id == sid

        # Child confirms & finishes step 1 only, then backend restarts mid-routine
        _, step1 = await ctrl2.confirm_arrival_by_child(session_id=sid)
        assert step1 is not None
        out1 = await ctrl2.report_task_completed(session_id=sid)
        assert out1.session_completed is False
        assert out1.next_step is not None
        expected_step2 = out1.next_step.id

        ctrl3, _safety3, _sched3 = _wire_stack(
            sess_repo=sess_repo,
            safe_repo=safe_repo,
            rem_repo=rem_repo,
        )
        resumed_view = await ctrl3.get_status()
        assert resumed_view.session is not None and resumed_view.session.id == sid
        assert resumed_view.fsm_state == FsmState.SESSION_ACTIVE
        assert resumed_view.current_step is not None
        assert resumed_view.current_step.id == expected_step2
        assert len(resumed_view.completed_steps) == 1

        # Sync helper clears RAM session and door cooldown when parent closes session
        adapter = SimulatorAdapter(adapter_id="simulator-door-1")
        ctrl3.attach_door_adapter(adapter)
        ctrl3.sync_persisted_session_state(
            session_id=sid,
            fsm_state=FsmState.SESSION_COMPLETE,
            ended=True,
        )
        assert ctrl3.get_safety_context() == (None, FsmState.IDLE, False)

    asyncio.run(_run())


def test_simulator_adapter_refuses_events_when_disconnected_or_stale_heartbeat() -> None:
    fake_ns = 1_000_000_000_000

    def _clock_ns() -> int:
        return fake_ns

    adapter = SimulatorAdapter(
        heartbeat_timeout_seconds=30.0,
        watchdog_poll_interval_seconds=60.0,
        monotonic_ns_fn=_clock_ns,
    )

    async def _run() -> None:
        nonlocal fake_ns
        await adapter.start()
        try:
            # Explicit disconnect refuses non-heartbeat door events
            adapter.disconnect()
            with pytest.raises(DoorAdapterError, match="disconnected or offline"):
                await adapter.trigger_door_open(now_ms=10_000.0)

            # Heartbeat restores HEALTHY connectivity
            hb = await adapter.emit_heartbeat()
            assert hb.disposition == DoorEventDisposition.EMITTED
            ok_dec = await adapter.trigger_door_open(now_ms=15_000.0)
            assert ok_dec.disposition == DoorEventDisposition.EMITTED

            # Advance clock past heartbeat timeout -> non-heartbeat refused synchronously
            fake_ns += int(45 * 1_000_000_000)
            with pytest.raises(DoorAdapterError, match="disconnected or offline"):
                await adapter.trigger_door_close(now_ms=25_000.0)
        finally:
            await adapter.stop()

    asyncio.run(_run())
