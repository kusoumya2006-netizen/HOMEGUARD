from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from homeguard.adapters.door.models import (
    AdapterHealthState,
    DoorEvent,
    DoorEventType,
    DoorPhysicalState,
)
from homeguard.app import create_app
from homeguard.config.settings import (
    AppSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode, FsmState, Role, VerificationStatus
from homeguard.domain.schedule import to_household_local_date
from homeguard.orchestrator.arrival_controller import ArrivalController
from homeguard.persistence.connection import PrimaryWriterCoordinator, open_encrypted_connection
from homeguard.persistence.household_repository import HouseholdRepository
from homeguard.persistence.keys import DevLocalKeyProvider
from homeguard.persistence.migrations import apply_migrations
from homeguard.persistence.session_repository import SessionRepository
from homeguard.tasks.runner import DeterministicRoutineRunner


class _MutableClock:
    def __init__(self, initial_utc: datetime) -> None:
        self.now = initial_utc.astimezone(UTC)

    def __call__(self) -> datetime:
        return self.now

    def set(self, ts: datetime) -> None:
        self.now = ts.astimezone(UTC)


def _setup_repos(
    tmp_path: Path, clock: _MutableClock
) -> tuple[
    Path, DevLocalKeyProvider, SessionRepository, HouseholdRepository, ArrivalController
]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / "homeguard.db"
    key_provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=os.urandom(32),
        backup_master_key=os.urandom(32),
    )
    conn = open_encrypted_connection(db_path, key_provider.get_primary_dek())
    try:
        apply_migrations(conn)
    finally:
        conn.close()

    writer = PrimaryWriterCoordinator()
    sess_repo = SessionRepository(
        db_path=db_path,
        key_provider=key_provider,
        writer_coordinator=writer,
        utc_now_fn=clock,
    )
    hh_repo = HouseholdRepository(
        db_path=db_path,
        key_provider=key_provider,
        writer_coordinator=writer,
        utc_now_fn=clock,
    )
    hh_repo.ensure_default_household()
    runner = DeterministicRoutineRunner(sess_repo, utc_now_fn=clock)
    controller = ArrivalController(
        repository=sess_repo,
        routine_runner=runner,
        utc_now_fn=clock,
    )
    controller.initialize()
    return db_path, key_provider, sess_repo, hh_repo, controller


def _door_open_event(external_id: str, occurred_at_utc: datetime, seq: int = 1) -> DoorEvent:
    return DoorEvent(
        event_id=f"door-evt-{external_id}",
        external_event_id=external_id,
        source_adapter="simulator-door-1",
        door_id="front_door",
        event_type=DoorEventType.DOOR_OPENED,
        door_state=DoorPhysicalState.OPEN,
        sequence_no=seq,
        occurred_at_utc=occurred_at_utc.astimezone(UTC),
        health_state=AdapterHealthState.HEALTHY,
    )


def test_yesterday_verified_session_resets_cleanly_on_new_household_day(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        # Household is in Asia/Tokyo (UTC+9): Day 1 = 2026-12-16 15:00 JST = 06:00Z
        tokyo = ZoneInfo("Asia/Tokyo")
        clock = _MutableClock(datetime(2026, 12, 16, 15, 0, tzinfo=tokyo))
        _db_path, _kp, sess_repo, hh_repo, controller = _setup_repos(tmp_path, clock)
        hh_repo.upsert_household(
            name="Tanaka Home",
            timezone_name="Asia/Tokyo",
            actor_id="parent-1",
            actor_role=Role.ADMIN_PARENT,
        )

        # Day 1 arrival + parent verification of all 3 routine steps -> SESSION_COMPLETE.
        res1 = await controller.handle_door_event(_door_open_event("day1-open", clock()))
        assert res1.created is True
        sess1 = res1.session
        assert sess1 is not None
        await controller.confirm_arrival_by_child(session_id=sess1.id)
        await controller.confirm_arrival_by_parent(
            session_id=sess1.id,
            actor_id="parent-1",
            actor_role=Role.ADMIN_PARENT,
        )
        steps = sess_repo.get_routine_steps(sess1.routine_id)
        for st in steps:
            sess_repo.override_step_by_parent(
                session_id=sess1.id,
                step_id=st.id,
                verification_status=VerificationStatus.PARENT_VERIFIED,
                reason="day1 verified",
                actor_id="parent-1",
                actor_role=Role.ADMIN_PARENT,
                recorded_at_utc=clock(),
            )
        controller.sync_persisted_session_state(
            session_id=sess1.id,
            fsm_state=FsmState.SESSION_COMPLETE,
            ended=True,
        )

        # Same day: post-session status still shows Day 1 completed provenance.
        same_day_status = await controller.get_status()
        assert same_day_status.session is not None
        assert same_day_status.session.id == sess1.id
        assert len(same_day_status.completed_steps) == len(steps)

        # Midnight rollover to Day 2 in Tokyo (2026-12-17 00:05 JST = 2026-12-16 15:05Z UTC).
        clock.set(datetime(2026, 12, 17, 0, 5, tzinfo=tokyo))
        day2_pre_door = await controller.get_status()
        assert day2_pre_door.fsm_state == FsmState.IDLE
        assert day2_pre_door.session is None
        assert day2_pre_door.arrival_status is None
        assert day2_pre_door.completed_steps == ()
        assert len(day2_pre_door.routine_steps) == len(steps)

        # Start Day 2 session -> clean arrival, 0 inherited verifications, Day 1 in history.
        res2 = await controller.handle_door_event(_door_open_event("day2-open", clock()))
        assert res2.created is True
        sess2 = res2.session
        assert sess2 is not None and sess2.id != sess1.id
        assert sess2.household_date_local == "2026-12-17"
        assert sess_repo.get_session_step_states(sess2.id) == []

        # Complete Step 1 on Day 2 as CHILD_REPORTED; Day 1 PARENT_VERIFIED stays untouched.
        await controller.confirm_arrival_by_child(session_id=sess2.id)
        sess_repo.record_step_outcome(
            session_id=sess2.id,
            step_id=steps[0].id,
            verification_status=VerificationStatus.CHILD_REPORTED,
            reason="day2 voice report",
            origin_key="day2-step1",
            recorded_at_utc=clock(),
        )
        assert all(
            st.verification_status == VerificationStatus.PARENT_VERIFIED
            for st in sess_repo.get_session_step_states(sess1.id)
        )
        day2_states = sess_repo.get_session_step_states(sess2.id)
        assert len(day2_states) == 1
        assert day2_states[0].verification_status == VerificationStatus.CHILD_REPORTED

        history = sess_repo.list_session_history()
        assert [h["session_id"] for h in history] == [sess2.id, sess1.id]

    asyncio.run(_run())


def test_stale_open_prior_day_session_expires_without_completing_tasks(
    tmp_path: Path,
) -> None:
    async def _run() -> None:
        ny = ZoneInfo("America/New_York")
        clock = _MutableClock(datetime(2026, 12, 16, 16, 0, tzinfo=ny))
        _db_path, _kp, sess_repo, hh_repo, controller = _setup_repos(tmp_path, clock)
        hh_repo.upsert_household(
            name="NY Home",
            timezone_name="America/New_York",
            actor_id="parent-1",
            actor_role=Role.ADMIN_PARENT,
        )

        res1 = await controller.handle_door_event(_door_open_event("ny-day1", clock()))
        assert res1.session is not None
        sess1_id = res1.session.id
        await controller.confirm_arrival_by_child(session_id=sess1_id)
        steps = sess_repo.get_routine_steps(res1.session.routine_id)
        sess_repo.override_step_by_parent(
            session_id=sess1_id,
            step_id=steps[0].id,
            verification_status=VerificationStatus.PARENT_VERIFIED,
            reason="step 1 only",
            actor_id="parent-1",
            actor_role=Role.ADMIN_PARENT,
            recorded_at_utc=clock(),
        )

        # Roll past midnight without finishing Session 1, then trigger app initialize.
        clock.set(datetime(2026, 12, 17, 7, 30, tzinfo=ny))
        controller.initialize()

        expired_sess1 = sess_repo.get_session(sess1_id)
        assert expired_sess1 is not None
        assert expired_sess1.ended_at_utc is not None
        # Day rollover NEVER marks an incomplete session SESSION_COMPLETE or finishes steps.
        assert expired_sess1.fsm_state != FsmState.SESSION_COMPLETE
        assert len(sess_repo.get_session_step_states(sess1_id)) == 1

        # Door open on Day 2 creates a fresh session rather than reusing yesterday's.
        res2 = await controller.handle_door_event(_door_open_event("ny-day2", clock()))
        assert res2.created is True
        assert res2.session is not None
        assert res2.session.id != sess1_id
        assert sess_repo.get_session_step_states(res2.session.id) == []

    asyncio.run(_run())


def test_occurrence_lifecycle_for_daily_weekly_custom_once_and_dst_boundaries(
    tmp_path: Path,
) -> None:
    ny = ZoneInfo("America/New_York")
    # Start on Sunday 2026-03-08 (US DST spring-forward date, 23h day) at 10:00 EDT.
    clock = _MutableClock(datetime(2026, 3, 8, 10, 0, tzinfo=ny))
    db_path, _kp, _sess_repo, hh_repo, _ctrl = _setup_repos(tmp_path, clock)
    hh_repo.upsert_household(
        name="DST Home",
        timezone_name="America/New_York",
        actor_id="parent-1",
        actor_role=Role.ADMIN_PARENT,
    )

    daily = hh_repo.create_chore(
        title="Wash lunchbox",
        assigned_member_name="Alex",
        recurrence="DAILY",
    )
    weekly_mon = hh_repo.create_chore(
        title="Take out recycling",
        assigned_member_name="Alex",
        recurrence="WEEKLY",
        weekday="MON",
    )
    custom_mwf = hh_repo.create_chore(
        title="Piano practice",
        assigned_member_name="Alex",
        recurrence="CUSTOM",
        recurrence_days="MON,WED,FRI",
    )
    once_task = hh_repo.create_chore(
        title="Sign field trip slip",
        assigned_member_name="Alex",
        recurrence="ONCE",
    )

    # Sunday (Mar 8): daily + once scheduled; MON / MWF not scheduled today.
    sun_list = {c.id: c for c in hh_repo.list_chores()}
    assert sun_list[daily.id].scheduled_today is True
    assert sun_list[daily.id].status == "PENDING"
    assert sun_list[weekly_mon.id].scheduled_today is False
    assert sun_list[custom_mwf.id].scheduled_today is False
    assert sun_list[once_task.id].status == "PENDING"

    # Timer expiration / UNVERIFIED cannot mark any chore completed!
    still_pending = hh_repo.complete_chore(
        chore_id=daily.id,
        completed_by="timer",
        verification_status=VerificationStatus.DURATION_ELAPSED,
    )
    assert still_pending.status == "PENDING"
    assert still_pending.verification_status == VerificationStatus.DURATION_ELAPSED

    # Parent verifies daily & once tasks on Sunday.
    done_daily_sun = hh_repo.complete_chore(
        chore_id=daily.id,
        completed_by="parent",
        verification_status=VerificationStatus.PARENT_VERIFIED,
    )
    done_once = hh_repo.complete_chore(
        chore_id=once_task.id,
        completed_by="parent",
        verification_status=VerificationStatus.PARENT_VERIFIED,
    )
    assert done_daily_sun.status == "COMPLETED"
    assert done_once.status == "COMPLETED"

    # Monday 2026-03-09 (23 hours after DST spring-forward):
    # - daily resets cleanly to PENDING
    # - weekly MON & custom MWF generate fresh PENDING occurrences
    # - ONCE remains COMPLETED and does not regenerate
    clock.set(datetime(2026, 3, 9, 8, 0, tzinfo=ny))
    # Repeated initialization must NOT create duplicate occurrences!
    hh_repo.ensure_chore_occurrences_for_date()
    hh_repo.ensure_chore_occurrences_for_date()
    mon_list = {c.id: c for c in hh_repo.list_chores()}

    assert mon_list[daily.id].status == "PENDING"
    assert mon_list[daily.id].verification_status == VerificationStatus.UNVERIFIED
    assert mon_list[daily.id].occurrence_date_local == "2026-03-09"
    assert mon_list[weekly_mon.id].scheduled_today is True
    assert mon_list[weekly_mon.id].status == "PENDING"
    assert mon_list[custom_mwf.id].scheduled_today is True
    assert mon_list[custom_mwf.id].status == "PENDING"
    assert mon_list[once_task.id].status == "COMPLETED"

    # Complete weekly_mon on Monday; Tuesday 2026-03-10 must not inherit COMPLETED status.
    hh_repo.complete_chore(
        chore_id=weekly_mon.id,
        completed_by="parent",
        verification_status=VerificationStatus.PARENT_VERIFIED,
    )
    clock.set(datetime(2026, 3, 10, 9, 0, tzinfo=ny))
    tue_list = {c.id: c for c in hh_repo.list_chores()}
    assert tue_list[weekly_mon.id].scheduled_today is False
    assert tue_list[weekly_mon.id].status == "PENDING"
    assert tue_list[custom_mwf.id].scheduled_today is False
    assert tue_list[daily.id].status == "PENDING"

    # Next Monday 2026-03-16 -> weekly_mon generates a fresh PENDING occurrence.
    clock.set(datetime(2026, 3, 16, 9, 0, tzinfo=ny))
    next_mon_list = {c.id: c for c in hh_repo.list_chores()}
    assert next_mon_list[weekly_mon.id].scheduled_today is True
    assert next_mon_list[weekly_mon.id].status == "PENDING"
    assert next_mon_list[weekly_mon.id].occurrence_date_local == "2026-03-16"

    # DST fall-back check: 2026-11-01 01:30 EDT and 01:30 EST are both 2026-11-01.
    fallback_edt = datetime(2026, 11, 1, 5, 30, tzinfo=UTC)  # 01:30 EDT
    fallback_est = datetime(2026, 11, 1, 6, 30, tzinfo=UTC)  # 01:30 EST
    assert to_household_local_date(fallback_edt, "America/New_York").isoformat() == "2026-11-01"
    assert to_household_local_date(fallback_est, "America/New_York").isoformat() == "2026-11-01"
    clock.set(fallback_edt)
    hh_repo.list_chores()
    hh_repo.complete_chore(
        chore_id=daily.id,
        completed_by="parent",
        verification_status=VerificationStatus.SENSOR_VERIFIED,
    )
    clock.set(fallback_est)
    # 1h later after fall-back is still 2026-11-01 (no spurious double reset).
    same_fallback_day = {c.id: c for c in hh_repo.list_chores()}
    assert same_fallback_day[daily.id].status == "COMPLETED"
    assert same_fallback_day[daily.id].verification_status == VerificationStatus.SENSOR_VERIFIED

    # Historical completions stay in CHORE_OCCURRENCES with zero duplicate day entries.
    history = hh_repo.list_chore_history(limit=100)
    sun_daily_hist = [
        h for h in history if h.chore_id == daily.id and h.occurrence_date_local == "2026-03-08"
    ]
    assert len(sun_daily_hist) == 1
    assert sun_daily_hist[0].status == "COMPLETED"
    assert sun_daily_hist[0].verification_status == VerificationStatus.PARENT_VERIFIED

    conn = open_encrypted_connection(db_path, _kp.get_primary_dek(), readonly=True)
    try:
        dupes = conn.execute(
            """
            SELECT chore_id, occurrence_date_local, count(*)
            FROM CHORE_OCCURRENCES
            GROUP BY chore_id, occurrence_date_local
            HAVING count(*) > 1;
            """
        ).fetchall()
        assert dupes == []
    finally:
        conn.close()


def test_weekday_mask_routine_selection_and_http_chore_history_endpoint(
    tmp_path: Path,
) -> None:
    from fastapi.testclient import TestClient

    clock = _MutableClock(datetime(2026, 12, 16, 15, 0, tzinfo=UTC))  # Wednesday in UTC
    _db, _kp, sess_repo, hh_repo, _ctrl = _setup_repos(tmp_path / "unit", clock)
    hh_repo.upsert_household(
        name="UTC Home",
        timezone_name="UTC",
        actor_id="parent-1",
        actor_role=Role.ADMIN_PARENT,
    )
    # Set default routine to Monday-only (bit 0 = 1) and add a Wednesday routine (bit 2 = 4).
    conn = open_encrypted_connection(tmp_path / "unit" / "homeguard.db", _kp.get_primary_dek())
    try:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("UPDATE ROUTINES SET weekday_mask = 1 WHERE id = 'routine-demo-arrival';")
        conn.execute("COMMIT;")
    finally:
        conn.close()

    sess_repo.create_routine(
        routine_id="routine-wednesday",
        name="Wednesday Robotics",
    )
    conn = open_encrypted_connection(tmp_path / "unit" / "homeguard.db", _kp.get_primary_dek())
    try:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("UPDATE ROUTINES SET weekday_mask = 4 WHERE id = 'routine-wednesday';")
        conn.execute("COMMIT;")
    finally:
        conn.close()
    # Wednesday matches bit 2 -> selects routine-wednesday.
    assert (
        sess_repo.select_routine_for_date(
            default_routine_id="routine-demo-arrival",
            now_utc=datetime(2026, 12, 16, 15, 0, tzinfo=UTC),
        )
        == "routine-wednesday"
    )
    # Monday matches bit 0 -> selects default routine-demo-arrival.
    assert (
        sess_repo.select_routine_for_date(
            default_routine_id="routine-demo-arrival",
            now_utc=datetime(2026, 12, 14, 15, 0, tzinfo=UTC),
        )
        == "routine-demo-arrival"
    )

    app_settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "app_data",
            storage_monitor_enabled=False,
        ),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent",
            dev_bootstrap_admin_password="DevPassword123!",
        ),
    )
    with TestClient(create_app(app_settings)) as client:
        login = client.post(
            "/api/v1/auth/login",
            json={"username": "parent", "password": "DevPassword123!"},
        )
        assert login.status_code == 200
        headers = {"X-CSRF-Token": str(login.json()["csrf_token"])}

        bad_tz = client.put(
            "/api/v1/household/profile",
            headers=headers,
            json={"name": "Home", "locale": "en-US", "timezone_name": "Invalid/Zone_Name"},
        )
        assert bad_tz.status_code == 422

        ok_tz = client.put(
            "/api/v1/household/profile",
            headers=headers,
            json={"name": "Home", "locale": "en-US", "timezone_name": "Asia/Tokyo"},
        )
        assert ok_tz.status_code == 200
        assert ok_tz.json()["timezone_name"] == "Asia/Tokyo"

        chore_resp = client.post(
            "/api/v1/household/chores",
            headers=headers,
            json={
                "title": "Sweep entryway",
                "assigned_member_name": "Alex",
                "recurrence": "CUSTOM",
                "recurrence_days": "MON,TUE,WED,THU,FRI,SAT,SUN",
            },
        )
        assert chore_resp.status_code == 201
        chore_id = chore_resp.json()["id"]

        timer_refused = client.post(
            f"/api/v1/household/chores/{chore_id}/complete",
            headers=headers,
            json={"verification_status": "DURATION_ELAPSED"},
        )
        assert timer_refused.status_code == 200
        assert timer_refused.json()["status"] == "PENDING"

        verified_resp = client.post(
            f"/api/v1/household/chores/{chore_id}/complete",
            headers=headers,
            json={"verification_status": "PARENT_VERIFIED"},
        )
        assert verified_resp.status_code == 200
        assert verified_resp.json()["status"] == "COMPLETED"
        assert verified_resp.json()["verification_status"] == "PARENT_VERIFIED"

        hist_resp = client.get("/api/v1/household/chores/history")
        assert hist_resp.status_code == 200
        assert any(
            h["chore_id"] == chore_id and h["verification_status"] == "PARENT_VERIFIED"
            for h in hist_resp.json()
        )

        ov_resp = client.get("/api/v1/household/overview")
        assert ov_resp.status_code == 200
        assert "chore_history" in ov_resp.json()
