"""Encrypted SQLCipher repository for arrival sessions, routines, and step states."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from homeguard.adapters.door.models import DoorEvent
from homeguard.domain.enums import (
    ArrivalStatus,
    FsmState,
    Role,
    VerificationStatus,
)
from homeguard.domain.schedule import (
    local_date_str,
    routine_matches_date,
    to_household_local_date,
)
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    SqlCipherConnection,
    open_encrypted_connection,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.keys import KeyProvider


def _utc_iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return ts.astimezone(UTC).isoformat()


def build_transition_idempotency_key(
    session_id: str,
    step_id: str | None,
    transition_type: str,
    origin_key: str,
) -> str:
    """Build deterministic SHA-256 transition idempotency key per architecture.md §3.2."""
    step_part = step_id if step_id is not None else "none"
    material = f"{session_id}:{step_part}:{transition_type}:{origin_key}"
    return hashlib.sha256(material.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class ChildRecord:
    """Persisted row from CHILDREN."""

    id: str
    display_name: str
    age_years: int
    tts_rate: float
    active: bool


@dataclass(frozen=True, slots=True)
class RoutineRecord:
    """Persisted row from ROUTINES."""

    id: str
    child_id: str
    name: str
    weekday_mask: int
    window_start_local: str
    window_end_local: str
    cutoff_local: str
    active: bool


@dataclass(frozen=True, slots=True)
class TaskStepRecord:
    """Persisted row from TASK_STEPS."""

    id: str
    routine_id: str
    step_order: int
    title: str
    prompt_template: str
    verification_mode: VerificationStatus
    is_blocking: bool
    reminder_interval_sec: int
    max_reminders: int
    sensor_id: str | None = None
    expected_sensor_event: str | None = None
    established_physical_fact: str | None = None


@dataclass(frozen=True, slots=True)
class SessionRecord:
    """Persisted row from SESSIONS."""

    id: str
    child_id: str
    routine_id: str
    trigger_door_event_id: str | None
    arrival_status: ArrivalStatus
    fsm_state: FsmState
    current_step_id: str | None
    completion_idempotency_key: str | None
    started_at_utc: str
    ended_at_utc: str | None
    household_date_local: str | None = None


@dataclass(frozen=True, slots=True)
class SessionStepStateRecord:
    """Persisted row from SESSION_STEP_STATES."""

    id: str
    session_id: str
    step_id: str
    transition_idempotency_key: str
    verification_status: VerificationStatus
    reason: str | None
    completed_at_utc: str


@dataclass(frozen=True, slots=True)
class DemoTaskSpec:
    """Configurable task template seeded into TASK_STEPS for the Phase 4 MVP demo."""

    step_id: str
    step_order: int
    title: str
    prompt_template: str
    verification_mode: VerificationStatus = VerificationStatus.CHILD_REPORTED


@dataclass(frozen=True, slots=True)
class ArrivalSessionCreateResult:
    """Result of idempotent arrival session creation from a DoorEvent."""

    session: SessionRecord | None
    created: bool
    eligible: bool
    reason: str


@dataclass(frozen=True, slots=True)
class StepOutcomePersistResult:
    """Result of recording a task step outcome and updating session state."""

    session: SessionRecord
    step_state: SessionStepStateRecord
    next_step: TaskStepRecord | None
    inserted: bool
    session_completed: bool


class InvalidSessionTransitionError(PersistenceError):
    """Raised when a requested session or step transition violates FSM state rules."""

    def __init__(self, message: str) -> None:
        super().__init__(message, error_code="INVALID_SESSION_TRANSITION")


class SessionRepository:
    """SQLCipher-backed repository for arrival sessions, routines, and task outcomes."""

    def __init__(
        self,
        *,
        db_path: Path,
        key_provider: KeyProvider,
        writer_coordinator: PrimaryWriterCoordinator,
        commit_fn: Callable[[SqlCipherConnection, str], None] | None = None,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._db_path = db_path
        self._key_provider = key_provider
        self._writer_coordinator = writer_coordinator
        self._commit_fn = commit_fn
        self._utc_now_fn = utc_now_fn

    def _open_conn(self, *, readonly: bool = False) -> SqlCipherConnection:
        dek = self._key_provider.get_primary_dek()
        return open_encrypted_connection(self._db_path, dek, readonly=readonly)

    def _commit(self, conn: SqlCipherConnection, operation: str) -> None:
        try:
            if self._commit_fn is not None:
                self._commit_fn(conn, operation)
            else:
                conn.commit()
        except PersistenceError:
            raise
        except Exception as exc:
            raise PersistenceError(
                f"SQLCipher commit outcome unknown during {operation}: {exc}",
                error_code="COMMIT_OUTCOME_UNKNOWN",
            ) from exc

    @staticmethod
    def _row_to_session(row: tuple[Any, ...]) -> SessionRecord:
        return SessionRecord(
            id=str(row[0]),
            child_id=str(row[1]),
            routine_id=str(row[2]),
            trigger_door_event_id=str(row[3]) if row[3] is not None else None,
            arrival_status=ArrivalStatus(str(row[4])),
            fsm_state=FsmState(str(row[5])),
            current_step_id=str(row[6]) if row[6] is not None else None,
            completion_idempotency_key=str(row[7]) if row[7] is not None else None,
            started_at_utc=str(row[8]),
            ended_at_utc=str(row[9]) if row[9] is not None else None,
            household_date_local=str(row[10]) if len(row) > 10 and row[10] is not None else None,
        )

    @staticmethod
    def _get_household_timezone_conn(conn: SqlCipherConnection) -> str:
        with suppress(Exception):
            row = conn.execute(
                "SELECT timezone_name FROM HOUSEHOLDS WHERE id = 'household-primary' LIMIT 1;"
            ).fetchone()
            if row is not None and row[0]:
                return str(row[0])
        return "Local"

    def _close_prior_day_sessions_conn(
        self,
        conn: SqlCipherConnection,
        *,
        now_utc: datetime,
    ) -> int:
        tz_name = self._get_household_timezone_conn(conn)
        today_local = to_household_local_date(now_utc, tz_name)
        now_iso = _utc_iso(now_utc)
        open_rows = conn.execute(
            """
            SELECT s.id, s.started_at_utc, sd.household_date_local, s.fsm_state
            FROM SESSIONS AS s
            LEFT JOIN SESSION_DATES AS sd ON sd.session_id = s.id
            WHERE s.ended_at_utc IS NULL AND s.fsm_state != 'EMERGENCY_ACTIVE';
            """
        ).fetchall()
        closed_count = 0
        for row in open_rows:
            sess_id = str(row[0])
            started_iso = str(row[1])
            stored_date = str(row[2]) if row[2] is not None else None
            sess_date = (
                to_household_local_date(started_iso, tz_name)
                if stored_date is None
                else to_household_local_date(f"{stored_date}T12:00:00+00:00", "UTC")
            )
            if sess_date < today_local:
                # Close stale prior-day session without fabricating task completion.
                conn.execute(
                    "UPDATE SESSIONS SET ended_at_utc = ?, current_step_id = NULL WHERE id = ?;",
                    (now_iso, sess_id),
                )
                end_key = build_transition_idempotency_key(
                    sess_id,
                    None,
                    "SESSION_END",
                    f"day_rollover:{today_local.isoformat()}",
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO SESSION_EVENTS (
                        id, session_id, transition_idempotency_key, event_type, actor,
                        structured_payload_json, transcript_text_nullable,
                        created_at_utc, transcript_expires_at_utc
                    ) VALUES (?, ?, ?, 'SESSION_END', 'SYSTEM', ?, NULL, ?, NULL);
                    """,
                    (
                        f"evt-{uuid4()}",
                        sess_id,
                        end_key,
                        json.dumps(
                            {
                                "reason": "household_day_rollover",
                                "rolled_over_to_date": today_local.isoformat(),
                                "preserved_fsm_state": str(row[3]),
                            },
                            sort_keys=True,
                        ),
                        now_iso,
                    ),
                )
                closed_count += 1
        return closed_count

    def expire_prior_day_sessions(self, *, now_utc: datetime | None = None) -> int:
        """Close stale un-ended non-emergency sessions from earlier household calendar days."""
        effective_now = now_utc or self._utc_now_fn()
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                closed = self._close_prior_day_sessions_conn(conn, now_utc=effective_now)
                self._commit(conn, "expire_prior_day_sessions")
                return closed
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()

    @staticmethod
    def _row_to_step(row: tuple[Any, ...]) -> TaskStepRecord:
        return TaskStepRecord(
            id=str(row[0]),
            routine_id=str(row[1]),
            step_order=int(row[2]),
            title=str(row[3]),
            prompt_template=str(row[4]),
            verification_mode=VerificationStatus(str(row[5])),
            is_blocking=bool(int(row[6])),
            reminder_interval_sec=int(row[7]),
            max_reminders=int(row[8]),
            sensor_id=str(row[9]) if len(row) >= 12 and row[9] is not None else None,
            expected_sensor_event=str(row[10]) if len(row) >= 12 and row[10] is not None else None,
            established_physical_fact=(
                str(row[11]) if len(row) >= 12 and row[11] is not None else None
            ),
        )

    @staticmethod
    def _row_to_step_state(row: tuple[Any, ...]) -> SessionStepStateRecord:
        return SessionStepStateRecord(
            id=str(row[0]),
            session_id=str(row[1]),
            step_id=str(row[2]),
            transition_idempotency_key=str(row[3]),
            verification_status=VerificationStatus(str(row[4])),
            reason=str(row[5]) if row[5] is not None else None,
            completed_at_utc=str(row[6]),
        )

    def ensure_demo_routine(
        self,
        steps: Sequence[DemoTaskSpec],
        *,
        child_id: str = "child-demo-1",
        child_display_name: str = "Alex",
        routine_id: str = "routine-demo-arrival",
        routine_name: str = "After-School Routine",
    ) -> tuple[ChildRecord, RoutineRecord, list[TaskStepRecord]]:
        """Idempotently ensure the demo child, routine, and deterministic TASK_STEPS exist."""
        if not steps:
            raise ValueError("steps must contain at least one task")

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO CHILDREN (id, display_name, age_years, tts_rate, active)
                    VALUES (?, ?, 8, 1.0, 1);
                    """,
                    (child_id, child_display_name),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO ROUTINES (
                        id, child_id, name, weekday_mask, window_start_local,
                        window_end_local, cutoff_local, active
                    ) VALUES (?, ?, ?, 127, '14:00', '19:00', '20:30', 1);
                    """,
                    (routine_id, child_id, routine_name),
                )
                existing_steps = conn.execute(
                    """
                    SELECT id, routine_id, step_order, title, prompt_template,
                           verification_mode, is_blocking, reminder_interval_sec, max_reminders
                    FROM TASK_STEPS
                    WHERE routine_id = ?
                    ORDER BY step_order ASC;
                    """,
                    (routine_id,),
                ).fetchall()
                if not existing_steps:
                    for spec in steps:
                        if spec.verification_mode == VerificationStatus.SENSOR_VERIFIED:
                            raise ValueError(
                                "DemoTaskSpec cannot use SENSOR_VERIFIED without hardware mapping"
                            )
                        conn.execute(
                            """
                            INSERT INTO TASK_STEPS (
                                id, routine_id, step_order, title, prompt_template,
                                verification_mode, sensor_id, expected_sensor_event,
                                established_physical_fact, is_blocking,
                                reminder_interval_sec, max_reminders
                            ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, NULL, 0, 180, 3);
                            """,
                            (
                                spec.step_id,
                                routine_id,
                                spec.step_order,
                                spec.title,
                                spec.prompt_template,
                                spec.verification_mode.value,
                            ),
                        )

                child_row = conn.execute(
                    """
                    SELECT id, display_name, age_years, tts_rate, active
                    FROM CHILDREN WHERE id = ?;
                    """,
                    (child_id,),
                ).fetchone()
                routine_row = conn.execute(
                    """
                    SELECT id, child_id, name, weekday_mask, window_start_local,
                           window_end_local, cutoff_local, active
                    FROM ROUTINES WHERE id = ?;
                    """,
                    (routine_id,),
                ).fetchone()
                step_rows = conn.execute(
                    """
                    SELECT id, routine_id, step_order, title, prompt_template,
                           verification_mode, is_blocking, reminder_interval_sec, max_reminders
                    FROM TASK_STEPS
                    WHERE routine_id = ?
                    ORDER BY step_order ASC;
                    """,
                    (routine_id,),
                ).fetchall()
                self._commit(conn, "ensure_demo_routine")
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to seed demo routine: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

        assert child_row is not None
        assert routine_row is not None
        child = ChildRecord(
            id=str(child_row[0]),
            display_name=str(child_row[1]),
            age_years=int(child_row[2]),
            tts_rate=float(child_row[3]),
            active=bool(int(child_row[4])),
        )
        routine = RoutineRecord(
            id=str(routine_row[0]),
            child_id=str(routine_row[1]),
            name=str(routine_row[2]),
            weekday_mask=int(routine_row[3]),
            window_start_local=str(routine_row[4]),
            window_end_local=str(routine_row[5]),
            cutoff_local=str(routine_row[6]),
            active=bool(int(routine_row[7])),
        )
        return child, routine, [self._row_to_step(row) for row in step_rows]

    def get_active_session(self, *, now_utc: datetime | None = None) -> SessionRecord | None:
        """Return the active (un-ended) session for the current household day, if one exists."""
        conn = self._open_conn(readonly=True)
        try:
            tz_name = self._get_household_timezone_conn(conn)
            today_local = to_household_local_date(now_utc or self._utc_now_fn(), tz_name)
            row = conn.execute(
                """
                SELECT s.id, s.child_id, s.routine_id, s.trigger_door_event_id,
                       s.arrival_status, s.fsm_state, s.current_step_id,
                       s.completion_idempotency_key, s.started_at_utc, s.ended_at_utc,
                       sd.household_date_local
                FROM SESSIONS AS s
                LEFT JOIN SESSION_DATES AS sd ON sd.session_id = s.id
                WHERE s.ended_at_utc IS NULL
                ORDER BY s.started_at_utc DESC, s.rowid DESC
                LIMIT 1;
                """
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        sess = self._row_to_session(row)
        if sess.fsm_state != FsmState.EMERGENCY_ACTIVE:
            sess_date = (
                to_household_local_date(sess.started_at_utc, tz_name)
                if not sess.household_date_local
                else to_household_local_date(f"{sess.household_date_local}T12:00:00+00:00", "UTC")
            )
            if sess_date < today_local:
                return None
        return sess

    def get_latest_session(self) -> SessionRecord | None:
        """Return the most recent session (active or ended)."""
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT s.id, s.child_id, s.routine_id, s.trigger_door_event_id,
                       s.arrival_status, s.fsm_state, s.current_step_id,
                       s.completion_idempotency_key, s.started_at_utc, s.ended_at_utc,
                       sd.household_date_local
                FROM SESSIONS AS s
                LEFT JOIN SESSION_DATES AS sd ON sd.session_id = s.id
                ORDER BY s.started_at_utc DESC, s.rowid DESC
                LIMIT 1;
                """
            ).fetchone()
        finally:
            conn.close()
        return self._row_to_session(row) if row is not None else None

    def get_latest_session_for_date(
        self,
        *,
        now_utc: datetime | None = None,
    ) -> SessionRecord | None:
        """Return today's most recent session without leaking yesterday's completed tasks."""
        conn = self._open_conn(readonly=True)
        try:
            tz_name = self._get_household_timezone_conn(conn)
            today_str = local_date_str(now_utc or self._utc_now_fn(), tz_name)
            rows = conn.execute(
                """
                SELECT s.id, s.child_id, s.routine_id, s.trigger_door_event_id,
                       s.arrival_status, s.fsm_state, s.current_step_id,
                       s.completion_idempotency_key, s.started_at_utc, s.ended_at_utc,
                       sd.household_date_local
                FROM SESSIONS AS s
                LEFT JOIN SESSION_DATES AS sd ON sd.session_id = s.id
                ORDER BY s.started_at_utc DESC, s.rowid DESC
                LIMIT 10;
                """
            ).fetchall()
        finally:
            conn.close()
        for row in rows:
            sess = self._row_to_session(row)
            sess_date_str = sess.household_date_local or local_date_str(
                sess.started_at_utc, tz_name
            )
            if sess_date_str == today_str:
                return sess
        return None

    def select_routine_for_date(
        self,
        *,
        default_routine_id: str,
        now_utc: datetime | None = None,
    ) -> str:
        """Select an active routine matching today's weekday in the household timezone."""
        conn = self._open_conn(readonly=True)
        try:
            tz_name = self._get_household_timezone_conn(conn)
            today_local = to_household_local_date(now_utc or self._utc_now_fn(), tz_name)
            rows = conn.execute(
                """
                SELECT id, weekday_mask
                FROM ROUTINES
                WHERE active = 1
                ORDER BY CASE WHEN id = ? THEN 0 ELSE 1 END, id ASC;
                """,
                (default_routine_id,),
            ).fetchall()
        finally:
            conn.close()
        for row in rows:
            if routine_matches_date(int(row[1]), today_local):
                return str(row[0])
        return default_routine_id

    def get_session(self, session_id: str) -> SessionRecord | None:
        """Fetch a session by ID."""
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                       fsm_state, current_step_id, completion_idempotency_key,
                       started_at_utc, ended_at_utc
                FROM SESSIONS
                WHERE id = ?;
                """,
                (session_id,),
            ).fetchone()
        finally:
            conn.close()
        return self._row_to_session(row) if row is not None else None

    def get_routine_steps(self, routine_id: str) -> list[TaskStepRecord]:
        """List all steps for ``routine_id`` in deterministic ``step_order ASC`` order."""
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, routine_id, step_order, title, prompt_template,
                       verification_mode, is_blocking, reminder_interval_sec, max_reminders,
                       sensor_id, expected_sensor_event, established_physical_fact
                FROM TASK_STEPS
                WHERE routine_id = ?
                ORDER BY step_order ASC;
                """,
                (routine_id,),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_step(row) for row in rows]

    def get_session_step_states(self, session_id: str) -> list[SessionStepStateRecord]:
        """List recorded task outcomes for ``session_id`` ordered chronologically."""
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, session_id, step_id, transition_idempotency_key,
                       verification_status, reason, completed_at_utc
                FROM SESSION_STEP_STATES
                WHERE session_id = ?
                ORDER BY completed_at_utc ASC, rowid ASC;
                """,
                (session_id,),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_step_state(row) for row in rows]

    def get_next_pending_step(self, session_id: str) -> TaskStepRecord | None:
        """Deterministically load the first step in the session routine without a recorded state."""
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT ts.id, ts.routine_id, ts.step_order, ts.title, ts.prompt_template,
                       ts.verification_mode, ts.is_blocking, ts.reminder_interval_sec,
                       ts.max_reminders, ts.sensor_id, ts.expected_sensor_event,
                       ts.established_physical_fact
                FROM SESSIONS AS s
                JOIN TASK_STEPS AS ts ON ts.routine_id = s.routine_id
                LEFT JOIN SESSION_STEP_STATES AS sss
                    ON sss.session_id = s.id AND sss.step_id = ts.id
                WHERE s.id = ? AND sss.id IS NULL
                ORDER BY ts.step_order ASC
                LIMIT 1;
                """,
                (session_id,),
            ).fetchone()
        finally:
            conn.close()
        return self._row_to_step(row) if row is not None else None

    def create_arrival_session(
        self,
        *,
        session_id: str,
        child_id: str,
        routine_id: str,
        door_event: DoorEvent,
        started_at_utc: datetime,
        adapter_type: str = "simulator",
    ) -> ArrivalSessionCreateResult:
        """Persist an arrival session from a DoorEvent atomically and idempotently."""
        occurred_iso = _utc_iso(door_event.occurred_at_utc)
        started_iso = _utc_iso(started_at_utc)

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                tz_name = self._get_household_timezone_conn(conn)
                household_date_str = local_date_str(started_at_utc, tz_name)
                self._close_prior_day_sessions_conn(conn, now_utc=started_at_utc)
                conn.execute(
                    """
                    INSERT OR IGNORE INTO DOOR_ADAPTERS (
                        id, adapter_type, door_name, config_enc_json,
                        last_heartbeat_utc, health_status
                    ) VALUES (?, ?, ?, '{}', ?, ?);
                    """,
                    (
                        door_event.source_adapter,
                        adapter_type,
                        door_event.door_id,
                        occurred_iso,
                        door_event.health_state.value,
                    ),
                )

                door_row = conn.execute(
                    """
                    SELECT id
                    FROM DOOR_EVENTS
                    WHERE adapter_id = ? AND external_event_id = ?;
                    """,
                    (door_event.source_adapter, door_event.external_event_id),
                ).fetchone()
                if door_row is not None:
                    persisted_door_event_id = str(door_row[0])
                else:
                    persisted_door_event_id = door_event.event_id
                    conn.execute(
                        """
                        INSERT INTO DOOR_EVENTS (
                            id, adapter_id, external_event_id, event_type,
                            occurred_at_utc, disposition
                        ) VALUES (?, ?, ?, ?, ?, 'EMITTED');
                        """,
                        (
                            persisted_door_event_id,
                            door_event.source_adapter,
                            door_event.external_event_id,
                            door_event.event_type.value,
                            occurred_iso,
                        ),
                    )

                existing_by_door = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS
                    WHERE trigger_door_event_id = ?
                    LIMIT 1;
                    """,
                    (persisted_door_event_id,),
                ).fetchone()
                if existing_by_door is not None:
                    self._commit(conn, "create_arrival_session_idempotent")
                    return ArrivalSessionCreateResult(
                        session=self._row_to_session(existing_by_door),
                        created=False,
                        eligible=False,
                        reason="duplicate_door_event",
                    )

                active_row = conn.execute(
                    """
                    SELECT s.id, s.child_id, s.routine_id, s.trigger_door_event_id,
                           s.arrival_status, s.fsm_state, s.current_step_id,
                           s.completion_idempotency_key, s.started_at_utc, s.ended_at_utc,
                           sd.household_date_local
                    FROM SESSIONS AS s
                    LEFT JOIN SESSION_DATES AS sd ON sd.session_id = s.id
                    WHERE s.ended_at_utc IS NULL
                    LIMIT 1;
                    """
                ).fetchone()
                if active_row is not None:
                    self._commit(conn, "create_arrival_session_active_exists")
                    return ArrivalSessionCreateResult(
                        session=self._row_to_session(active_row),
                        created=False,
                        eligible=False,
                        reason="active_session_already_exists",
                    )

                conn.execute(
                    """
                    INSERT INTO SESSIONS (
                        id, child_id, routine_id, trigger_door_event_id,
                        arrival_status, fsm_state, current_step_id,
                        completion_idempotency_key, started_at_utc, ended_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, NULL);
                    """,
                    (
                        session_id,
                        child_id,
                        routine_id,
                        persisted_door_event_id,
                        ArrivalStatus.DOOR_OPEN_DETECTED.value,
                        FsmState.ARRIVAL_CONFIRMATION.value,
                        started_iso,
                    ),
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO SESSION_DATES (session_id, household_date_local)
                    VALUES (?, ?);
                    """,
                    (session_id, household_date_str),
                )

                arrival_idem_key = build_transition_idempotency_key(
                    session_id,
                    None,
                    "ARRIVAL_PROMPT",
                    persisted_door_event_id,
                )
                payload_json = json.dumps(
                    {
                        "arrival_status": ArrivalStatus.DOOR_OPEN_DETECTED.value,
                        "fsm_state": FsmState.ARRIVAL_CONFIRMATION.value,
                        "door_id": door_event.door_id,
                    },
                    sort_keys=True,
                )
                conn.execute(
                    """
                    INSERT INTO SESSION_EVENTS (
                        id, session_id, transition_idempotency_key, event_type, actor,
                        structured_payload_json, transcript_text_nullable,
                        created_at_utc, transcript_expires_at_utc
                    ) VALUES (?, ?, ?, 'ARRIVAL_PROMPT', 'SYSTEM', ?, NULL, ?, NULL);
                    """,
                    (
                        f"evt-{uuid4()}",
                        session_id,
                        arrival_idem_key,
                        payload_json,
                        started_iso,
                    ),
                )

                created_row = conn.execute(
                    """
                    SELECT s.id, s.child_id, s.routine_id, s.trigger_door_event_id,
                           s.arrival_status, s.fsm_state, s.current_step_id,
                           s.completion_idempotency_key, s.started_at_utc, s.ended_at_utc,
                           sd.household_date_local
                    FROM SESSIONS AS s
                    LEFT JOIN SESSION_DATES AS sd ON sd.session_id = s.id
                    WHERE s.id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                self._commit(conn, "create_arrival_session")
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to persist arrival session: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

        assert created_row is not None
        return ArrivalSessionCreateResult(
            session=self._row_to_session(created_row),
            created=True,
            eligible=True,
            reason="arrival_session_created",
        )

    def confirm_arrival_by_child(
        self,
        *,
        session_id: str,
        confirmation_source: str,
        confirmed_at_utc: datetime,
        origin_key: str,
    ) -> tuple[SessionRecord, TaskStepRecord | None]:
        """Record CHILD_SELF_CONFIRMED (unverified ID) and start Step 1 deterministically."""
        confirmed_iso = _utc_iso(confirmed_at_utc)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS
                    WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                if row is None:
                    raise InvalidSessionTransitionError(f"Session not found: {session_id}")
                session = self._row_to_session(row)

                if (
                    session.ended_at_utc is not None
                    or session.arrival_status == ArrivalStatus.UNCONFIRMED_DISMISSED
                    or session.fsm_state != FsmState.ARRIVAL_CONFIRMATION
                ):
                    raise InvalidSessionTransitionError(
                        "Child self-confirmation is only valid while session is in "
                        "ARRIVAL_CONFIRMATION"
                    )

                step_row = conn.execute(
                    """
                    SELECT ts.id, ts.routine_id, ts.step_order, ts.title, ts.prompt_template,
                           ts.verification_mode, ts.is_blocking, ts.reminder_interval_sec,
                           ts.max_reminders
                    FROM TASK_STEPS AS ts
                    LEFT JOIN SESSION_STEP_STATES AS sss
                        ON sss.session_id = ? AND sss.step_id = ts.id
                    WHERE ts.routine_id = ? AND sss.id IS NULL
                    ORDER BY ts.step_order ASC
                    LIMIT 1;
                    """,
                    (session_id, session.routine_id),
                ).fetchone()
                first_step = self._row_to_step(step_row) if step_row is not None else None

                next_fsm = (
                    FsmState.SESSION_ACTIVE.value
                    if first_step is not None
                    else FsmState.SESSION_COMPLETE.value
                )
                ended_at = None if first_step is not None else confirmed_iso
                next_step_id = first_step.id if first_step is not None else None

                conn.execute(
                    """
                    UPDATE SESSIONS
                    SET arrival_status = ?,
                        fsm_state = ?,
                        current_step_id = ?,
                        ended_at_utc = ?
                    WHERE id = ?;
                    """,
                    (
                        ArrivalStatus.CHILD_SELF_CONFIRMED.value,
                        next_fsm,
                        next_step_id,
                        ended_at,
                        session_id,
                    ),
                )

                idem_key = build_transition_idempotency_key(
                    session_id,
                    next_step_id,
                    "CHILD_SELF_CONFIRMED",
                    origin_key,
                )
                payload_json = json.dumps(
                    {
                        "arrival_status": ArrivalStatus.CHILD_SELF_CONFIRMED.value,
                        "confirmation_source": confirmation_source,
                        "identity_verified": False,
                        "first_step_id": next_step_id,
                    },
                    sort_keys=True,
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO SESSION_EVENTS (
                        id, session_id, transition_idempotency_key, event_type, actor,
                        structured_payload_json, transcript_text_nullable,
                        created_at_utc, transcript_expires_at_utc
                    ) VALUES (?, ?, ?, 'CHILD_UTTERANCE', 'CHILD', ?, NULL, ?, NULL);
                    """,
                    (
                        f"evt-{uuid4()}",
                        session_id,
                        idem_key,
                        payload_json,
                        confirmed_iso,
                    ),
                )

                updated_row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS
                    WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                self._commit(conn, "confirm_arrival_by_child")
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to confirm arrival by child: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

        assert updated_row is not None
        return self._row_to_session(updated_row), first_step

    def confirm_arrival_by_parent(
        self,
        *,
        session_id: str,
        actor_id: str,
        actor_role: Role,
        confirmed_at_utc: datetime,
        origin_key: str,
        allow_caregiver: bool = False,
    ) -> SessionRecord:
        """Upgrade an un-dismissed session to PARENT_CONFIRMED via authorized parent."""
        if actor_role == Role.ADMIN_PARENT or (actor_role == Role.CAREGIVER and allow_caregiver):
            pass
        else:
            raise InvalidSessionTransitionError(
                "Only authenticated ADMIN_PARENT or authorized CAREGIVER may establish "
                "PARENT_CONFIRMED"
            )
        if not actor_id.strip():
            raise InvalidSessionTransitionError("actor_id must be non-empty")

        confirmed_iso = _utc_iso(confirmed_at_utc)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS
                    WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                if row is None:
                    raise InvalidSessionTransitionError(f"Session not found: {session_id}")
                session = self._row_to_session(row)
                if session.arrival_status == ArrivalStatus.UNCONFIRMED_DISMISSED:
                    raise InvalidSessionTransitionError(
                        "Cannot parent-confirm a dismissed arrival session"
                    )

                before_state = {
                    "arrival_status": session.arrival_status.value,
                    "fsm_state": session.fsm_state.value,
                }
                conn.execute(
                    """
                    UPDATE SESSIONS
                    SET arrival_status = ?
                    WHERE id = ?;
                    """,
                    (ArrivalStatus.PARENT_CONFIRMED.value, session_id),
                )
                audit_idem = build_transition_idempotency_key(
                    session_id,
                    None,
                    "PARENT_CONFIRMED",
                    origin_key,
                )
                after_state = {
                    "arrival_status": ArrivalStatus.PARENT_CONFIRMED.value,
                    "fsm_state": session.fsm_state.value,
                }
                conn.execute(
                    """
                    INSERT OR IGNORE INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, '127.0.0.1', 'CONFIRM_ARRIVAL', ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        audit_idem,
                        confirmed_iso,
                        actor_id,
                        actor_role.value,
                        session_id,
                        json.dumps(before_state, sort_keys=True),
                        json.dumps(after_state, sort_keys=True),
                    ),
                )
                updated_row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS
                    WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                self._commit(conn, "confirm_arrival_by_parent")
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to confirm arrival by parent: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

        assert updated_row is not None
        return self._row_to_session(updated_row)

    def dismiss_arrival(
        self,
        *,
        session_id: str,
        actor: Literal["SYSTEM", "PARENT", "CHILD"],
        reason: str,
        dismissed_at_utc: datetime,
        origin_key: str,
    ) -> SessionRecord:
        """Fail closed to UNCONFIRMED_DISMISSED and return persisted session state to IDLE."""
        dismissed_iso = _utc_iso(dismissed_at_utc)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS
                    WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                if row is None:
                    raise InvalidSessionTransitionError(f"Session not found: {session_id}")
                session = self._row_to_session(row)
                if (
                    session.ended_at_utc is not None
                    or session.fsm_state != FsmState.ARRIVAL_CONFIRMATION
                ):
                    raise InvalidSessionTransitionError(
                        "Dismissal is only permitted during ARRIVAL_CONFIRMATION"
                    )

                conn.execute(
                    """
                    UPDATE SESSIONS
                    SET arrival_status = ?,
                        fsm_state = ?,
                        current_step_id = NULL,
                        ended_at_utc = ?
                    WHERE id = ?;
                    """,
                    (
                        ArrivalStatus.UNCONFIRMED_DISMISSED.value,
                        FsmState.IDLE.value,
                        dismissed_iso,
                        session_id,
                    ),
                )

                idem_key = build_transition_idempotency_key(
                    session_id,
                    None,
                    "UNCONFIRMED_DISMISSED",
                    origin_key,
                )
                payload_json = json.dumps(
                    {
                        "arrival_status": ArrivalStatus.UNCONFIRMED_DISMISSED.value,
                        "reason": reason,
                        "routine_started": False,
                    },
                    sort_keys=True,
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO SESSION_EVENTS (
                        id, session_id, transition_idempotency_key, event_type, actor,
                        structured_payload_json, transcript_text_nullable,
                        created_at_utc, transcript_expires_at_utc
                    ) VALUES (?, ?, ?, 'SESSION_END', ?, ?, NULL, ?, NULL);
                    """,
                    (
                        f"evt-{uuid4()}",
                        session_id,
                        idem_key,
                        actor,
                        payload_json,
                        dismissed_iso,
                    ),
                )

                updated_row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS
                    WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                self._commit(conn, "dismiss_arrival")
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to dismiss arrival session: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

        assert updated_row is not None
        return self._row_to_session(updated_row)

    def record_step_outcome(
        self,
        *,
        session_id: str,
        step_id: str,
        verification_status: VerificationStatus,
        reason: str,
        origin_key: str,
        recorded_at_utc: datetime,
    ) -> StepOutcomePersistResult:
        """Record CHILD_REPORTED or UNVERIFIED outcome atomically and advance/complete session."""
        if verification_status not in (
            VerificationStatus.CHILD_REPORTED,
            VerificationStatus.UNVERIFIED,
        ):
            raise ValueError(
                "Phase 4 MVP child routine runner only permits CHILD_REPORTED or UNVERIFIED "
                f"(rejected {verification_status.value})"
            )

        recorded_iso = _utc_iso(recorded_at_utc)
        idem_key = build_transition_idempotency_key(
            session_id,
            step_id,
            f"STEP_{verification_status.value}",
            origin_key,
        )

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                session_row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS
                    WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                if session_row is None:
                    raise InvalidSessionTransitionError(f"Session not found: {session_id}")
                session = self._row_to_session(session_row)

                existing_idem_row = conn.execute(
                    """
                    SELECT id, session_id, step_id, transition_idempotency_key,
                           verification_status, reason, completed_at_utc
                    FROM SESSION_STEP_STATES
                    WHERE session_id = ? AND step_id = ? AND transition_idempotency_key = ?;
                    """,
                    (session_id, step_id, idem_key),
                ).fetchone()
                if existing_idem_row is not None:
                    next_row = conn.execute(
                        """
                        SELECT id, routine_id, step_order, title, prompt_template,
                               verification_mode, is_blocking, reminder_interval_sec,
                               max_reminders
                        FROM TASK_STEPS
                        WHERE id = ?;
                        """,
                        (session.current_step_id,),
                    ).fetchone()
                    self._commit(conn, "record_step_outcome_idempotent")
                    return StepOutcomePersistResult(
                        session=session,
                        step_state=self._row_to_step_state(existing_idem_row),
                        next_step=self._row_to_step(next_row) if next_row is not None else None,
                        inserted=False,
                        session_completed=session.fsm_state == FsmState.SESSION_COMPLETE,
                    )

                if (
                    session.ended_at_utc is not None
                    or session.arrival_status
                    not in (ArrivalStatus.CHILD_SELF_CONFIRMED, ArrivalStatus.PARENT_CONFIRMED)
                    or session.fsm_state != FsmState.SESSION_ACTIVE
                ):
                    raise InvalidSessionTransitionError(
                        "Task outcomes cannot be recorded unless session is SESSION_ACTIVE "
                        "after confirmation"
                    )

                if session.current_step_id != step_id:
                    raise InvalidSessionTransitionError(
                        f"Expected current step {session.current_step_id!r}, got {step_id!r}"
                    )

                state_id = f"step-{uuid4()}"
                conn.execute(
                    """
                    INSERT INTO SESSION_STEP_STATES (
                        id, session_id, step_id, transition_idempotency_key,
                        verification_status, reason, completed_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        state_id,
                        session_id,
                        step_id,
                        idem_key,
                        verification_status.value,
                        reason,
                        recorded_iso,
                    ),
                )

                next_row = conn.execute(
                    """
                    SELECT ts.id, ts.routine_id, ts.step_order, ts.title, ts.prompt_template,
                           ts.verification_mode, ts.is_blocking, ts.reminder_interval_sec,
                           ts.max_reminders
                    FROM TASK_STEPS AS ts
                    LEFT JOIN SESSION_STEP_STATES AS sss
                        ON sss.session_id = ? AND sss.step_id = ts.id
                    WHERE ts.routine_id = ? AND sss.id IS NULL
                    ORDER BY ts.step_order ASC
                    LIMIT 1;
                    """,
                    (session_id, session.routine_id),
                ).fetchone()
                next_step = self._row_to_step(next_row) if next_row is not None else None
                session_completed = next_step is None

                if next_step is not None:
                    conn.execute(
                        """
                        UPDATE SESSIONS
                        SET current_step_id = ?
                        WHERE id = ?;
                        """,
                        (next_step.id, session_id),
                    )
                else:
                    completion_idem_key = build_transition_idempotency_key(
                        session_id,
                        step_id,
                        "SESSION_COMPLETE",
                        origin_key,
                    )
                    conn.execute(
                        """
                        UPDATE SESSIONS
                        SET fsm_state = ?,
                            current_step_id = NULL,
                            ended_at_utc = ?,
                            completion_idempotency_key = ?
                        WHERE id = ?;
                        """,
                        (
                            FsmState.SESSION_COMPLETE.value,
                            recorded_iso,
                            completion_idem_key,
                            session_id,
                        ),
                    )
                    payload_json = json.dumps(
                        {
                            "fsm_state": FsmState.SESSION_COMPLETE.value,
                            "arrival_status": session.arrival_status.value,
                            "final_step_id": step_id,
                        },
                        sort_keys=True,
                    )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO SESSION_EVENTS (
                            id, session_id, transition_idempotency_key, event_type, actor,
                            structured_payload_json, transcript_text_nullable,
                            created_at_utc, transcript_expires_at_utc
                        ) VALUES (?, ?, ?, 'SESSION_END', 'SYSTEM', ?, NULL, ?, NULL);
                        """,
                        (
                            f"evt-{uuid4()}",
                            session_id,
                            completion_idem_key,
                            payload_json,
                            recorded_iso,
                        ),
                    )

                updated_session_row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS
                    WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                inserted_step_row = conn.execute(
                    """
                    SELECT id, session_id, step_id, transition_idempotency_key,
                           verification_status, reason, completed_at_utc
                    FROM SESSION_STEP_STATES
                    WHERE id = ?;
                    """,
                    (state_id,),
                ).fetchone()
                self._commit(conn, "record_step_outcome")
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to record step outcome: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

        assert updated_session_row is not None
        assert inserted_step_row is not None
        return StepOutcomePersistResult(
            session=self._row_to_session(updated_session_row),
            step_state=self._row_to_step_state(inserted_step_row),
            next_step=next_step,
            inserted=True,
            session_completed=session_completed,
        )

    def list_routines(self) -> list[tuple[RoutineRecord, list[TaskStepRecord]]]:
        """List all persisted routines paired with their ordered TASK_STEPS."""
        conn = self._open_conn(readonly=True)
        try:
            routine_rows = conn.execute(
                """
                SELECT id, child_id, name, weekday_mask, window_start_local,
                       window_end_local, cutoff_local, active
                FROM ROUTINES
                ORDER BY id ASC;
                """
            ).fetchall()
            results: list[tuple[RoutineRecord, list[TaskStepRecord]]] = []
            for r_row in routine_rows:
                routine = RoutineRecord(
                    id=str(r_row[0]),
                    child_id=str(r_row[1]),
                    name=str(r_row[2]),
                    weekday_mask=int(r_row[3]),
                    window_start_local=str(r_row[4]),
                    window_end_local=str(r_row[5]),
                    cutoff_local=str(r_row[6]),
                    active=bool(int(r_row[7])),
                )
                step_rows = conn.execute(
                    """
                    SELECT id, routine_id, step_order, title, prompt_template,
                           verification_mode, is_blocking, reminder_interval_sec, max_reminders,
                           sensor_id, expected_sensor_event, established_physical_fact
                    FROM TASK_STEPS
                    WHERE routine_id = ?
                    ORDER BY step_order ASC;
                    """,
                    (routine.id,),
                ).fetchall()
                results.append((routine, [self._row_to_step(row) for row in step_rows]))
            return results
        finally:
            conn.close()

    def upsert_routine_step(
        self,
        *,
        routine_id: str,
        step_id: str,
        step_order: int,
        title: str,
        prompt_template: str,
        verification_mode: VerificationStatus,
        is_blocking: bool = False,
        reminder_interval_sec: int = 180,
        max_reminders: int = 3,
        sensor_id: str | None = None,
        expected_sensor_event: str | None = None,
        established_physical_fact: str | None = None,
        actor_id: str = "system",
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> TaskStepRecord:
        """Create or update a TASK_STEPS row enforcing strict SENSOR_VERIFIED mapping rules."""
        if verification_mode == VerificationStatus.SENSOR_VERIFIED and (
            not (sensor_id or "").strip()
            or not (expected_sensor_event or "").strip()
            or not (established_physical_fact or "").strip()
        ):
                raise ValueError(
                    "SENSOR_VERIFIED step requires non-empty sensor_id, "
                    "expected_sensor_event, and established_physical_fact"
                )
        now_iso = _utc_iso(datetime.now(tz=UTC))
        idem_key = build_transition_idempotency_key(
            routine_id,
            step_id,
            "ROUTINE_STEP_UPSERT",
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                routine_exists = conn.execute(
                    "SELECT 1 FROM ROUTINES WHERE id = ?;",
                    (routine_id,),
                ).fetchone()
                if routine_exists is None:
                    raise InvalidSessionTransitionError(f"Routine not found: {routine_id}")
                order_conflict = conn.execute(
                    """
                    SELECT id FROM TASK_STEPS
                    WHERE routine_id = ? AND step_order = ? AND id != ?;
                    """,
                    (routine_id, step_order, step_id),
                ).fetchone()
                if order_conflict is not None:
                    raise PersistenceError(
                        f"Step order {step_order} is already assigned to "
                        f"step '{order_conflict[0]}'.",
                        error_code="STEP_ORDER_CONFLICT",
                    )
                conn.execute(
                    """
                    INSERT INTO TASK_STEPS (
                        id, routine_id, step_order, title, prompt_template,
                        verification_mode, sensor_id, expected_sensor_event,
                        established_physical_fact, is_blocking,
                        reminder_interval_sec, max_reminders
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        step_order = excluded.step_order,
                        title = excluded.title,
                        prompt_template = excluded.prompt_template,
                        verification_mode = excluded.verification_mode,
                        sensor_id = excluded.sensor_id,
                        expected_sensor_event = excluded.expected_sensor_event,
                        established_physical_fact = excluded.established_physical_fact,
                        is_blocking = excluded.is_blocking,
                        reminder_interval_sec = excluded.reminder_interval_sec,
                        max_reminders = excluded.max_reminders;
                    """,
                    (
                        step_id,
                        routine_id,
                        step_order,
                        title.strip(),
                        prompt_template.strip(),
                        verification_mode.value,
                        sensor_id.strip() if sensor_id else None,
                        expected_sensor_event.strip() if expected_sensor_event else None,
                        established_physical_fact.strip() if established_physical_fact else None,
                        1 if is_blocking else 0,
                        reminder_interval_sec,
                        max_reminders,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'ROUTINE_STEP_UPSERT', ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        step_id,
                        json.dumps(
                            {
                                "routine_id": routine_id,
                                "verification_mode": verification_mode.value,
                                "step_order": step_order,
                            },
                            sort_keys=True,
                        ),
                    ),
                )
                row = conn.execute(
                    """
                    SELECT id, routine_id, step_order, title, prompt_template,
                           verification_mode, is_blocking, reminder_interval_sec, max_reminders,
                           sensor_id, expected_sensor_event, established_physical_fact
                    FROM TASK_STEPS
                    WHERE id = ?;
                    """,
                    (step_id,),
                ).fetchone()
                self._commit(conn, "upsert_routine_step")
            except (InvalidSessionTransitionError, PersistenceError, ValueError):
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                msg = str(exc).lower()
                if "check constraint failed" in msg:
                    raise ValueError(f"Routine step violates schema bounds: {exc}") from exc
                err_code = "DB_LOCKED" if ("locked" in msg or "busy" in msg) else "DB_WRITE_FAILED"
                raise PersistenceError(
                    f"Failed to upsert routine step: {exc}",
                    error_code=err_code,
                ) from exc
            finally:
                conn.close()
        assert row is not None
        return self._row_to_step(row)

    def delete_routine_step(
        self,
        *,
        routine_id: str,
        step_id: str,
        actor_id: str = "system",
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> list[TaskStepRecord]:
        """Delete an unreferenced routine step while strictly protecting historical evidence."""
        clean_step_id = step_id.strip()
        if not clean_step_id:
            raise ValueError("step_id must be non-empty")
        now_iso = _utc_iso(datetime.now(tz=UTC))
        idem_key = build_transition_idempotency_key(
            routine_id,
            clean_step_id,
            "ROUTINE_STEP_DELETE",
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                routine_exists = conn.execute(
                    "SELECT 1 FROM ROUTINES WHERE id = ?;",
                    (routine_id,),
                ).fetchone()
                if routine_exists is None:
                    raise InvalidSessionTransitionError(f"Routine not found: {routine_id}")

                existing = conn.execute(
                    """
                    SELECT id, step_order, title, verification_mode
                    FROM TASK_STEPS
                    WHERE routine_id = ? AND id = ?;
                    """,
                    (routine_id, clean_step_id),
                ).fetchone()
                if existing is None:
                    raise InvalidSessionTransitionError(
                        f"Routine step not found: {clean_step_id}"
                    )

                step_count_row = conn.execute(
                    "SELECT count(*) FROM TASK_STEPS WHERE routine_id = ?;",
                    (routine_id,),
                ).fetchone()
                if int(step_count_row[0]) <= 1 if step_count_row is not None else True:
                    raise PersistenceError(
                        "Cannot delete the last remaining step of a routine.",
                        error_code="LAST_STEP_PROTECTED",
                    )

                has_step_history = conn.execute(
                    "SELECT 1 FROM SESSION_STEP_STATES WHERE step_id = ? LIMIT 1;",
                    (clean_step_id,),
                ).fetchone()
                has_session_ref = conn.execute(
                    "SELECT 1 FROM SESSIONS WHERE current_step_id = ? LIMIT 1;",
                    (clean_step_id,),
                ).fetchone()
                has_reminder_ref = conn.execute(
                    "SELECT 1 FROM REMINDER_JOBS WHERE step_id = ? LIMIT 1;",
                    (clean_step_id,),
                ).fetchone()
                if (
                    has_step_history is not None
                    or has_session_ref is not None
                    or has_reminder_ref is not None
                ):
                    conn.execute(
                        """
                        INSERT INTO AUDIT_LOGS (
                            event_id, transition_idempotency_key, timestamp_utc,
                            actor_id, actor_role, source_ip, action, target_id,
                            before_state_json, after_state_json, outcome
                        ) VALUES (?, ?, ?, ?, ?, ?, 'ROUTINE_STEP_DELETE', ?, ?, ?, 'DENIED');
                        """,
                        (
                            f"evt-{uuid4()}",
                            idem_key,
                            now_iso,
                            actor_id,
                            actor_role.value,
                            source_ip,
                            clean_step_id,
                            json.dumps(
                                {
                                    "routine_id": routine_id,
                                    "step_order": int(existing[1]),
                                    "title": str(existing[2]),
                                },
                                sort_keys=True,
                            ),
                            json.dumps(
                                {"reason": "step_has_historical_evidence"},
                                sort_keys=True,
                            ),
                        ),
                    )
                    self._commit(conn, "delete_routine_step_denied")
                    raise PersistenceError(
                        "Cannot delete routine step because historical session or "
                        "verification evidence references it.",
                        error_code="STEP_HAS_HISTORICAL_EVIDENCE",
                    )

                conn.execute(
                    "DELETE FROM TASK_STEPS WHERE routine_id = ? AND id = ?;",
                    (routine_id, clean_step_id),
                )
                remaining_rows = conn.execute(
                    """
                    SELECT id FROM TASK_STEPS
                    WHERE routine_id = ?
                    ORDER BY step_order ASC, id ASC;
                    """,
                    (routine_id,),
                ).fetchall()
                conn.execute(
                    "UPDATE TASK_STEPS SET step_order = step_order + 10000 WHERE routine_id = ?;",
                    (routine_id,),
                )
                for idx, rem_row in enumerate(remaining_rows, start=1):
                    conn.execute(
                        "UPDATE TASK_STEPS SET step_order = ? WHERE id = ? AND routine_id = ?;",
                        (idx, str(rem_row[0]), routine_id),
                    )

                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'ROUTINE_STEP_DELETED', ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        clean_step_id,
                        json.dumps(
                            {
                                "routine_id": routine_id,
                                "step_order": int(existing[1]),
                                "title": str(existing[2]),
                                "verification_mode": str(existing[3]),
                            },
                            sort_keys=True,
                        ),
                        json.dumps(
                            {"remaining_count": len(remaining_rows)},
                            sort_keys=True,
                        ),
                    ),
                )
                updated_rows = conn.execute(
                    """
                    SELECT id, routine_id, step_order, title, prompt_template,
                           verification_mode, is_blocking, reminder_interval_sec, max_reminders,
                           sensor_id, expected_sensor_event, established_physical_fact
                    FROM TASK_STEPS
                    WHERE routine_id = ?
                    ORDER BY step_order ASC;
                    """,
                    (routine_id,),
                ).fetchall()
                self._commit(conn, "delete_routine_step")
                return [self._row_to_step(row) for row in updated_rows]
            except (InvalidSessionTransitionError, PersistenceError, ValueError):
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                msg = str(exc).lower()
                err_code = "DB_LOCKED" if ("locked" in msg or "busy" in msg) else "DB_WRITE_FAILED"
                raise PersistenceError(
                    f"Failed to delete routine step: {exc}",
                    error_code=err_code,
                ) from exc
            finally:
                conn.close()

    def reorder_routine_steps(
        self,
        *,
        routine_id: str,
        step_ids: Sequence[str],
        actor_id: str = "system",
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> list[TaskStepRecord]:
        """Atomically reorder all TASK_STEPS in ``routine_id`` matching ``step_ids``."""
        cleaned = [sid.strip() for sid in step_ids if sid.strip()]
        if not cleaned or len(cleaned) != len(step_ids) or len(cleaned) != len(set(cleaned)):
            raise ValueError("step_ids must contain unique non-empty routine step IDs.")

        now_iso = _utc_iso(datetime.now(tz=UTC))
        idem_key = build_transition_idempotency_key(
            routine_id,
            routine_id,
            "ROUTINE_STEPS_REORDERED",
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                routine_exists = conn.execute(
                    "SELECT 1 FROM ROUTINES WHERE id = ?;",
                    (routine_id,),
                ).fetchone()
                if routine_exists is None:
                    raise InvalidSessionTransitionError(f"Routine not found: {routine_id}")

                existing_rows = conn.execute(
                    """
                    SELECT id, step_order
                    FROM TASK_STEPS
                    WHERE routine_id = ?
                    ORDER BY step_order ASC;
                    """,
                    (routine_id,),
                ).fetchall()
                existing_ids = [str(r[0]) for r in existing_rows]
                if set(cleaned) != set(existing_ids):
                    raise ValueError(
                        "step_ids must include every existing step ID in the routine exactly once."
                    )

                conn.execute(
                    "UPDATE TASK_STEPS SET step_order = step_order + 10000 WHERE routine_id = ?;",
                    (routine_id,),
                )
                for idx, sid in enumerate(cleaned, start=1):
                    conn.execute(
                        "UPDATE TASK_STEPS SET step_order = ? WHERE id = ? AND routine_id = ?;",
                        (idx, sid, routine_id),
                    )

                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'ROUTINE_STEPS_REORDERED', ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        routine_id,
                        json.dumps({"step_ids": existing_ids}, sort_keys=True),
                        json.dumps({"step_ids": cleaned}, sort_keys=True),
                    ),
                )
                updated_rows = conn.execute(
                    """
                    SELECT id, routine_id, step_order, title, prompt_template,
                           verification_mode, is_blocking, reminder_interval_sec, max_reminders,
                           sensor_id, expected_sensor_event, established_physical_fact
                    FROM TASK_STEPS
                    WHERE routine_id = ?
                    ORDER BY step_order ASC;
                    """,
                    (routine_id,),
                ).fetchall()
                self._commit(conn, "reorder_routine_steps")
                return [self._row_to_step(row) for row in updated_rows]
            except (InvalidSessionTransitionError, PersistenceError, ValueError):
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                msg = str(exc).lower()
                err_code = "DB_LOCKED" if ("locked" in msg or "busy" in msg) else "DB_WRITE_FAILED"
                raise PersistenceError(
                    f"Failed to reorder routine steps: {exc}",
                    error_code=err_code,
                ) from exc
            finally:
                conn.close()

    def override_step_by_parent(
        self,
        *,
        session_id: str,
        step_id: str,
        verification_status: VerificationStatus,
        reason: str,
        actor_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
        recorded_at_utc: datetime | None = None,
    ) -> StepOutcomePersistResult:
        """Allow an authorized parent/caregiver to set PARENT_VERIFIED or UNVERIFIED on a step."""
        if verification_status not in (
            VerificationStatus.PARENT_VERIFIED,
            VerificationStatus.UNVERIFIED,
        ):
            raise ValueError(
                "Parent override only supports PARENT_VERIFIED or UNVERIFIED"
            )
        ts = recorded_at_utc or datetime.now(tz=UTC)
        recorded_iso = _utc_iso(ts)
        idem_key = build_transition_idempotency_key(
            session_id,
            step_id,
            f"PARENT_OVERRIDE_{verification_status.value}",
            recorded_iso,
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                session_row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS
                    WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                if session_row is None:
                    raise InvalidSessionTransitionError(f"Session not found: {session_id}")
                session = self._row_to_session(session_row)
                if session.ended_at_utc is not None:
                    raise InvalidSessionTransitionError(
                        "Cannot override steps on an ended session"
                    )

                existing_row = conn.execute(
                    """
                    SELECT id, session_id, step_id, transition_idempotency_key,
                           verification_status, reason, completed_at_utc
                    FROM SESSION_STEP_STATES
                    WHERE session_id = ? AND step_id = ?;
                    """,
                    (session_id, step_id),
                ).fetchone()
                if existing_row is not None:
                    state_id = str(existing_row[0])
                    before_status = str(existing_row[4])
                    conn.execute(
                        """
                        UPDATE SESSION_STEP_STATES
                        SET verification_status = ?, reason = ?, completed_at_utc = ?
                        WHERE id = ?;
                        """,
                        (verification_status.value, reason, recorded_iso, state_id),
                    )
                    inserted = False
                else:
                    state_id = f"step-{uuid4()}"
                    before_status = "PENDING"
                    conn.execute(
                        """
                        INSERT INTO SESSION_STEP_STATES (
                            id, session_id, step_id, transition_idempotency_key,
                            verification_status, reason, completed_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            state_id,
                            session_id,
                            step_id,
                            idem_key,
                            verification_status.value,
                            reason,
                            recorded_iso,
                        ),
                    )
                    inserted = True

                next_row = conn.execute(
                    """
                    SELECT ts.id, ts.routine_id, ts.step_order, ts.title, ts.prompt_template,
                           ts.verification_mode, ts.is_blocking, ts.reminder_interval_sec,
                           ts.max_reminders, ts.sensor_id, ts.expected_sensor_event,
                           ts.established_physical_fact
                    FROM TASK_STEPS AS ts
                    LEFT JOIN SESSION_STEP_STATES AS sss
                        ON sss.session_id = ? AND sss.step_id = ts.id
                    WHERE ts.routine_id = ? AND sss.id IS NULL
                    ORDER BY ts.step_order ASC
                    LIMIT 1;
                    """,
                    (session_id, session.routine_id),
                ).fetchone()
                next_step = self._row_to_step(next_row) if next_row is not None else None
                session_completed = next_step is None and session.current_step_id == step_id

                if session.current_step_id == step_id:
                    if next_step is not None:
                        conn.execute(
                            "UPDATE SESSIONS SET current_step_id = ? WHERE id = ?;",
                            (next_step.id, session_id),
                        )
                    else:
                        completion_idem = build_transition_idempotency_key(
                            session_id, step_id, "SESSION_COMPLETE", recorded_iso
                        )
                        conn.execute(
                            """
                            UPDATE SESSIONS
                            SET fsm_state = ?, current_step_id = NULL, ended_at_utc = ?,
                                completion_idempotency_key = ?
                            WHERE id = ?;
                            """,
                            (
                                FsmState.SESSION_COMPLETE.value,
                                recorded_iso,
                                completion_idem,
                                session_id,
                            ),
                        )

                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'STEP_PARENT_OVERRIDE', ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        recorded_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        step_id,
                        json.dumps({"verification_status": before_status}),
                        json.dumps(
                            {
                                "session_id": session_id,
                                "verification_status": verification_status.value,
                                "reason": reason,
                            },
                            sort_keys=True,
                        ),
                    ),
                )

                updated_session_row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                updated_step_row = conn.execute(
                    """
                    SELECT id, session_id, step_id, transition_idempotency_key,
                           verification_status, reason, completed_at_utc
                    FROM SESSION_STEP_STATES WHERE id = ?;
                    """,
                    (state_id,),
                ).fetchone()
                self._commit(conn, "override_step_by_parent")
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to override step: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

        assert updated_session_row is not None and updated_step_row is not None
        return StepOutcomePersistResult(
            session=self._row_to_session(updated_session_row),
            step_state=self._row_to_step_state(updated_step_row),
            next_step=next_step,
            inserted=inserted,
            session_completed=session_completed,
        )

    def set_parent_paused(
        self,
        *,
        session_id: str,
        paused: bool,
        actor_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
    ) -> SessionRecord:
        """Pause or resume routine monitoring atomically via PARENT_PAUSED."""
        now_iso = _utc_iso(datetime.now(tz=UTC))
        action = "SESSION_PARENT_PAUSE" if paused else "SESSION_PARENT_RESUME"
        idem_key = build_transition_idempotency_key(session_id, None, action, now_iso)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                if row is None:
                    raise InvalidSessionTransitionError(f"Session not found: {session_id}")
                session = self._row_to_session(row)
                if session.ended_at_utc is not None:
                    raise InvalidSessionTransitionError("Session has already ended")
                if paused:
                    if session.fsm_state == FsmState.EMERGENCY_ACTIVE:
                        raise InvalidSessionTransitionError("Cannot parent-pause during emergency")
                    target_fsm = FsmState.PARENT_PAUSED
                else:
                    if session.fsm_state != FsmState.PARENT_PAUSED:
                        raise InvalidSessionTransitionError(
                            f"Cannot resume from {session.fsm_state.value}"
                        )
                    target_fsm = FsmState.SESSION_ACTIVE

                conn.execute(
                    "UPDATE SESSIONS SET fsm_state = ? WHERE id = ?;",
                    (target_fsm.value, session_id),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        action,
                        session_id,
                        json.dumps({"fsm_state": session.fsm_state.value}),
                        json.dumps({"fsm_state": target_fsm.value}),
                    ),
                )
                updated_row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                self._commit(conn, "set_parent_paused")
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to toggle parent pause: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        assert updated_row is not None
        return self._row_to_session(updated_row)

    def transition_fsm_state(
        self,
        *,
        session_id: str,
        target_state: FsmState,
        reason: str = "fsm_transition",
    ) -> SessionRecord:
        """Transition an open session across any canonical non-terminal FSM state."""
        allowed = {
            FsmState.SESSION_ACTIVE,
            FsmState.TASK_PROMPTING,
            FsmState.AWAITING_COMPLETION,
            FsmState.REMINDER_COOLDOWN,
            FsmState.STEP_RESOLVED,
            FsmState.STEP_CANNOT_COMPLETE,
            FsmState.ESCALATED_UNVERIFIED,
            FsmState.PARENT_PAUSED,
        }
        if target_state not in allowed:
            raise InvalidSessionTransitionError(
                f"Cannot transition directly to {target_state.value} via transition_fsm_state"
            )
        now_iso = _utc_iso(datetime.now(tz=UTC))
        idem_key = build_transition_idempotency_key(
            session_id,
            None,
            f"FSM_{target_state.value}",
            now_iso,
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                if row is None:
                    raise InvalidSessionTransitionError(f"Session not found: {session_id}")
                session = self._row_to_session(row)
                if session.ended_at_utc is not None:
                    raise InvalidSessionTransitionError("Session has already ended")
                if session.arrival_status not in (
                    ArrivalStatus.CHILD_SELF_CONFIRMED,
                    ArrivalStatus.PARENT_CONFIRMED,
                ):
                    raise InvalidSessionTransitionError(
                        "Cannot transition routine FSM prior to arrival confirmation"
                    )
                conn.execute(
                    "UPDATE SESSIONS SET fsm_state = ? WHERE id = ?;",
                    (target_state.value, session_id),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO SESSION_EVENTS (
                        id, session_id, transition_idempotency_key, event_type, actor,
                        structured_payload_json, transcript_text_nullable,
                        created_at_utc, transcript_expires_at_utc
                    ) VALUES (?, ?, ?, 'ARRIVAL_PROMPT', 'SYSTEM', ?, NULL, ?, NULL);
                    """,
                    (
                        f"evt-{uuid4()}",
                        session_id,
                        idem_key,
                        json.dumps({"fsm_state": target_state.value, "reason": reason}),
                        now_iso,
                    ),
                )
                updated = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                self._commit(conn, "transition_fsm_state")
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to transition FSM state: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        assert updated is not None
        return self._row_to_session(updated)

    def record_verified_step_outcome(
        self,
        *,
        session_id: str,
        step_id: str,
        verification_status: VerificationStatus,
        reason: str,
        origin_key: str,
        recorded_at_utc: datetime,
        established_physical_fact: str | None = None,
    ) -> StepOutcomePersistResult:
        """Record any of the 5 verification categories and advance session deterministically."""
        if verification_status == VerificationStatus.SENSOR_VERIFIED and not (
            established_physical_fact or ""
        ).strip():
            raise ValueError(
                "SENSOR_VERIFIED outcome requires explicit established_physical_fact"
            )
        recorded_iso = _utc_iso(recorded_at_utc)
        idem_key = build_transition_idempotency_key(
            session_id,
            step_id,
            f"VERIFIED_{verification_status.value}",
            origin_key,
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                session_row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                if session_row is None:
                    raise InvalidSessionTransitionError(f"Session not found: {session_id}")
                session = self._row_to_session(session_row)
                if session.ended_at_utc is not None or session.fsm_state not in (
                    FsmState.SESSION_ACTIVE,
                    FsmState.TASK_PROMPTING,
                    FsmState.AWAITING_COMPLETION,
                    FsmState.REMINDER_COOLDOWN,
                    FsmState.STEP_RESOLVED,
                    FsmState.STEP_CANNOT_COMPLETE,
                    FsmState.ESCALATED_UNVERIFIED,
                ):
                    raise InvalidSessionTransitionError(
                        f"Cannot record step outcome in FSM state {session.fsm_state.value}"
                    )
                if session.current_step_id != step_id:
                    raise InvalidSessionTransitionError(
                        f"Expected current step {session.current_step_id!r}, got {step_id!r}"
                    )

                state_id = f"step-{uuid4()}"
                conn.execute(
                    """
                    INSERT INTO SESSION_STEP_STATES (
                        id, session_id, step_id, transition_idempotency_key,
                        verification_status, reason, completed_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        state_id,
                        session_id,
                        step_id,
                        idem_key,
                        verification_status.value,
                        reason,
                        recorded_iso,
                    ),
                )
                next_row = conn.execute(
                    """
                    SELECT ts.id, ts.routine_id, ts.step_order, ts.title, ts.prompt_template,
                           ts.verification_mode, ts.is_blocking, ts.reminder_interval_sec,
                           ts.max_reminders, ts.sensor_id, ts.expected_sensor_event,
                           ts.established_physical_fact
                    FROM TASK_STEPS AS ts
                    LEFT JOIN SESSION_STEP_STATES AS sss
                        ON sss.session_id = ? AND sss.step_id = ts.id
                    WHERE ts.routine_id = ? AND sss.id IS NULL
                    ORDER BY ts.step_order ASC
                    LIMIT 1;
                    """,
                    (session_id, session.routine_id),
                ).fetchone()
                next_step = self._row_to_step(next_row) if next_row is not None else None
                session_completed = next_step is None

                if next_step is not None:
                    conn.execute(
                        "UPDATE SESSIONS SET current_step_id = ?, fsm_state = ? WHERE id = ?;",
                        (next_step.id, FsmState.SESSION_ACTIVE.value, session_id),
                    )
                else:
                    comp_idem = build_transition_idempotency_key(
                        session_id, step_id, "SESSION_COMPLETE", origin_key
                    )
                    conn.execute(
                        """
                        UPDATE SESSIONS
                        SET fsm_state = ?, current_step_id = NULL, ended_at_utc = ?,
                            completion_idempotency_key = ?
                        WHERE id = ?;
                        """,
                        (FsmState.SESSION_COMPLETE.value, recorded_iso, comp_idem, session_id),
                    )
                updated_session_row = conn.execute(
                    """
                    SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                           fsm_state, current_step_id, completion_idempotency_key,
                           started_at_utc, ended_at_utc
                    FROM SESSIONS WHERE id = ?;
                    """,
                    (session_id,),
                ).fetchone()
                inserted_step_row = conn.execute(
                    """
                    SELECT id, session_id, step_id, transition_idempotency_key,
                           verification_status, reason, completed_at_utc
                    FROM SESSION_STEP_STATES WHERE id = ?;
                    """,
                    (state_id,),
                ).fetchone()
                self._commit(conn, "record_verified_step_outcome")
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to record verified step outcome: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        assert updated_session_row is not None and inserted_step_row is not None
        return StepOutcomePersistResult(
            session=self._row_to_session(updated_session_row),
            step_state=self._row_to_step_state(inserted_step_row),
            next_step=next_step,
            inserted=True,
            session_completed=session_completed,
        )

    def create_routine(
        self,
        *,
        routine_id: str,
        name: str,
        initial_step_title: str = "Put your shoes neatly on the rack",
        initial_step_prompt: str = "Have you put your shoes neatly on the rack?",
        child_id: str = "child-demo-1",
        window_start_local: str = "14:00",
        window_end_local: str = "19:00",
        cutoff_local: str = "20:30",
        actor_id: str = "system",
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> tuple[RoutineRecord, list[TaskStepRecord]]:
        """Create a new household routine with one initial step and immutable audit record."""
        clean_id = routine_id.strip()
        clean_name = name.strip()
        if not clean_id or not clean_name:
            raise ValueError("routine_id and name must be non-empty")
        step_title = initial_step_title.strip() or "Initial routine step"
        step_prompt = initial_step_prompt.strip() or f"Have you completed {step_title.lower()}?"
        step_id = f"step-{uuid4().hex[:10]}"
        now_iso = _utc_iso(datetime.now(tz=UTC))
        idem_key = build_transition_idempotency_key(
            clean_id,
            None,
            "ROUTINE_CREATED",
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                dup = conn.execute(
                    "SELECT 1 FROM ROUTINES WHERE id = ?;",
                    (clean_id,),
                ).fetchone()
                if dup is not None:
                    raise PersistenceError(
                        f"Routine '{clean_id}' already exists.",
                        error_code="ROUTINE_ALREADY_EXISTS",
                    )
                child_exists = conn.execute(
                    "SELECT 1 FROM CHILDREN WHERE id = ?;",
                    (child_id,),
                ).fetchone()
                if child_exists is None:
                    conn.execute(
                        """
                        INSERT INTO CHILDREN (id, display_name, age_years, tts_rate, active)
                        VALUES (?, 'Child', 8, 1.0, 1);
                        """,
                        (child_id,),
                    )
                conn.execute(
                    """
                    INSERT INTO ROUTINES (
                        id, child_id, name, weekday_mask, window_start_local,
                        window_end_local, cutoff_local, active
                    ) VALUES (?, ?, ?, 127, ?, ?, ?, 1);
                    """,
                    (
                        clean_id,
                        child_id,
                        clean_name,
                        window_start_local,
                        window_end_local,
                        cutoff_local,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO TASK_STEPS (
                        id, routine_id, step_order, title, prompt_template,
                        verification_mode, sensor_id, expected_sensor_event,
                        established_physical_fact, is_blocking,
                        reminder_interval_sec, max_reminders
                    ) VALUES (?, ?, 1, ?, ?, 'CHILD_REPORTED', NULL, NULL, NULL, 0, 180, 3);
                    """,
                    (step_id, clean_id, step_title, step_prompt),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'ROUTINE_CREATED', ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        clean_id,
                        json.dumps({"name": clean_name, "active": True}, sort_keys=True),
                    ),
                )
                r_row = conn.execute(
                    """
                    SELECT id, child_id, name, weekday_mask, window_start_local,
                           window_end_local, cutoff_local, active
                    FROM ROUTINES WHERE id = ?;
                    """,
                    (clean_id,),
                ).fetchone()
                s_rows = conn.execute(
                    """
                    SELECT id, routine_id, step_order, title, prompt_template,
                           verification_mode, is_blocking, reminder_interval_sec,
                           max_reminders, sensor_id, expected_sensor_event,
                           established_physical_fact
                    FROM TASK_STEPS WHERE routine_id = ? ORDER BY step_order ASC;
                    """,
                    (clean_id,),
                ).fetchall()
                self._commit(conn, "create_routine")
            except (PersistenceError, ValueError):
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to create routine: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        assert r_row is not None
        routine = RoutineRecord(
            id=str(r_row[0]),
            child_id=str(r_row[1]),
            name=str(r_row[2]),
            weekday_mask=int(r_row[3]),
            window_start_local=str(r_row[4]),
            window_end_local=str(r_row[5]),
            cutoff_local=str(r_row[6]),
            active=bool(int(r_row[7])),
        )
        return routine, [self._row_to_step(row) for row in s_rows]

    def set_routine_active(
        self,
        *,
        routine_id: str,
        active: bool,
        actor_id: str = "system",
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> RoutineRecord:
        """Archive (`active=False`) or restore (`active=True`) a routine safely."""
        clean_id = routine_id.strip()
        if not clean_id:
            raise ValueError("routine_id must be non-empty")
        now_iso = _utc_iso(datetime.now(tz=UTC))
        action_name = "ROUTINE_RESTORED" if active else "ROUTINE_ARCHIVED"
        idem_key = build_transition_idempotency_key(
            clean_id,
            None,
            action_name,
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute(
                    """
                    SELECT id, child_id, name, weekday_mask, window_start_local,
                           window_end_local, cutoff_local, active
                    FROM ROUTINES WHERE id = ?;
                    """,
                    (clean_id,),
                ).fetchone()
                if existing is None:
                    raise InvalidSessionTransitionError(f"Routine not found: {clean_id}")
                was_active = bool(int(existing[7]))
                if not active and was_active:
                    other_active = conn.execute(
                        "SELECT count(*) FROM ROUTINES WHERE active = 1 AND id != ?;",
                        (clean_id,),
                    ).fetchone()
                    if int(other_active[0]) < 1 if other_active is not None else True:
                        raise PersistenceError(
                            "Cannot archive the last active household routine.",
                            error_code="LAST_ACTIVE_ROUTINE_PROTECTED",
                        )
                    open_session = conn.execute(
                        """
                        SELECT id FROM SESSIONS
                        WHERE routine_id = ? AND ended_at_utc IS NULL
                        LIMIT 1;
                        """,
                        (clean_id,),
                    ).fetchone()
                    if open_session is not None:
                        raise PersistenceError(
                            "Cannot archive a routine while an arrival session using it is open.",
                            error_code="ACTIVE_SESSION_USING_ROUTINE",
                        )
                conn.execute(
                    "UPDATE ROUTINES SET active = ? WHERE id = ?;",
                    (1 if active else 0, clean_id),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        action_name,
                        clean_id,
                        json.dumps({"active": was_active}, sort_keys=True),
                        json.dumps({"active": active}, sort_keys=True),
                    ),
                )
                updated = conn.execute(
                    """
                    SELECT id, child_id, name, weekday_mask, window_start_local,
                           window_end_local, cutoff_local, active
                    FROM ROUTINES WHERE id = ?;
                    """,
                    (clean_id,),
                ).fetchone()
                self._commit(conn, "set_routine_active")
            except (InvalidSessionTransitionError, PersistenceError, ValueError):
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed updating routine archive state: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        assert updated is not None
        return RoutineRecord(
            id=str(updated[0]),
            child_id=str(updated[1]),
            name=str(updated[2]),
            weekday_mask=int(updated[3]),
            window_start_local=str(updated[4]),
            window_end_local=str(updated[5]),
            cutoff_local=str(updated[6]),
            active=bool(int(updated[7])),
        )

    def delete_routine(
        self,
        *,
        routine_id: str,
        actor_id: str = "system",
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> None:
        """Delete an eligible unreferenced routine without harming historical evidence."""
        clean_id = routine_id.strip()
        if not clean_id:
            raise ValueError("routine_id must be non-empty")
        now_iso = _utc_iso(datetime.now(tz=UTC))
        idem_key = build_transition_idempotency_key(
            clean_id,
            None,
            "ROUTINE_DELETE",
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute(
                    "SELECT id, name, active FROM ROUTINES WHERE id = ?;",
                    (clean_id,),
                ).fetchone()
                if existing is None:
                    raise InvalidSessionTransitionError(f"Routine not found: {clean_id}")
                is_active = bool(int(existing[2]))
                if is_active:
                    other_active = conn.execute(
                        "SELECT count(*) FROM ROUTINES WHERE active = 1 AND id != ?;",
                        (clean_id,),
                    ).fetchone()
                    if int(other_active[0]) < 1 if other_active is not None else True:
                        raise PersistenceError(
                            "Cannot delete the last active household routine.",
                            error_code="LAST_ACTIVE_ROUTINE_PROTECTED",
                        )
                has_sessions = conn.execute(
                    "SELECT 1 FROM SESSIONS WHERE routine_id = ? LIMIT 1;",
                    (clean_id,),
                ).fetchone()
                has_reminders = conn.execute(
                    """
                    SELECT 1 FROM REMINDER_JOBS AS rj
                    JOIN TASK_STEPS AS ts ON ts.id = rj.step_id
                    WHERE ts.routine_id = ?
                    LIMIT 1;
                    """,
                    (clean_id,),
                ).fetchone()
                if has_sessions is not None or has_reminders is not None:
                    conn.execute(
                        """
                        INSERT INTO AUDIT_LOGS (
                            event_id, transition_idempotency_key, timestamp_utc,
                            actor_id, actor_role, source_ip, action, target_id,
                            before_state_json, after_state_json, outcome
                        ) VALUES (?, ?, ?, ?, ?, ?, 'ROUTINE_DELETE', ?, ?, ?, 'DENIED');
                        """,
                        (
                            f"evt-{uuid4()}",
                            idem_key,
                            now_iso,
                            actor_id,
                            actor_role.value,
                            source_ip,
                            clean_id,
                            json.dumps({"routine_id": clean_id}, sort_keys=True),
                            json.dumps({"reason": "historical_evidence_present"}, sort_keys=True),
                        ),
                    )
                    self._commit(conn, "delete_routine_denied")
                    raise PersistenceError(
                        "Routine has historical session or safety evidence and cannot be deleted. "
                        "Archive the routine instead to preserve historical records.",
                        error_code="ROUTINE_HAS_HISTORICAL_EVIDENCE",
                    )

                conn.execute("DELETE FROM ROUTINES WHERE id = ?;", (clean_id,))
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'ROUTINE_DELETED', ?, ?, '{}', 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        clean_id,
                        json.dumps({"name": str(existing[1])}, sort_keys=True),
                    ),
                )
                self._commit(conn, "delete_routine")
            except (InvalidSessionTransitionError, PersistenceError, ValueError):
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed deleting routine: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

    def list_session_history(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """Return read-only session history preserving audit and safety provenance."""
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT s.id, s.routine_id, COALESCE(r.name, s.routine_id), s.arrival_status,
                       s.fsm_state, s.started_at_utc, s.ended_at_utc,
                       (SELECT count(*) FROM SESSION_STEP_STATES AS st WHERE st.session_id = s.id),
                       (SELECT count(*) FROM SESSION_EVENTS AS se WHERE se.session_id = s.id),
                       sd.household_date_local
                FROM SESSIONS AS s
                LEFT JOIN ROUTINES AS r ON r.id = s.routine_id
                LEFT JOIN SESSION_DATES AS sd ON sd.session_id = s.id
                ORDER BY s.started_at_utc DESC
                LIMIT ?;
                """,
                (max(1, min(limit, 200)),),
            ).fetchall()
            return [
                {
                    "session_id": str(row[0]),
                    "routine_id": str(row[1]),
                    "routine_name": str(row[2]),
                    "arrival_status": str(row[3]),
                    "fsm_state": str(row[4]),
                    "started_at_utc": str(row[5]),
                    "ended_at_utc": str(row[6]) if row[6] is not None else None,
                    "completed_step_count": int(row[7]),
                    "session_event_count": int(row[8]),
                    "household_date_local": str(row[9]) if row[9] is not None else None,
                    "protected_by_audit_history": True,
                }
                for row in rows
            ]
        finally:
            conn.close()

    def get_data_privacy_overview(self) -> dict[str, Any]:
        """Return non-sensitive storage, encryption, and retention metadata for Settings."""
        conn = self._open_conn(readonly=True)
        try:
            active_routines = int(
                conn.execute("SELECT count(*) FROM ROUTINES WHERE active = 1;").fetchone()[0]  # type: ignore[index]
            )
            archived_routines = int(
                conn.execute("SELECT count(*) FROM ROUTINES WHERE active = 0;").fetchone()[0]  # type: ignore[index]
            )
            session_count = int(conn.execute("SELECT count(*) FROM SESSIONS;").fetchone()[0])  # type: ignore[index]
            audit_count = int(conn.execute("SELECT count(*) FROM AUDIT_LOGS;").fetchone()[0])  # type: ignore[index]
            active_accounts = int(
                conn.execute("SELECT count(*) FROM PARENT_ACCOUNTS WHERE active = 1;").fetchone()[0]  # type: ignore[index]
            )
            policy_row = conn.execute(
                "SELECT value_json FROM SYSTEM_STATE WHERE key = 'privacy_policy';"
            ).fetchone()
            policy_data: dict[str, Any] = (
                json.loads(str(policy_row[0])) if policy_row is not None else {}
            )
            return {
                "counts": {
                    "active_routines": active_routines,
                    "archived_routines": archived_routines,
                    "sessions_preserved": session_count,
                    "immutable_audit_events": audit_count,
                    "active_accounts": active_accounts,
                },
                "zero_transcript_mode": bool(policy_data.get("zero_transcript_mode", True)),
                "transcript_ttl_days": int(policy_data.get("transcript_ttl_days", 0)),
                "encryption": "SQLCipher AES-256 encrypted local database (0700 directory)",
                "demo_separation": (
                    "Experience Centre demos use a disposable ephemeral SQLCipher temp directory "
                    "and never alter household records."
                ),
                "never_logged_or_retained": [
                    "Raw child audio recordings and PCM buffers",
                    "Voice transcripts in Zero-Transcript Privacy Mode",
                    "Account passwords, Argon2id hashes, TOTP secrets, tokens, and DB keys",
                ],
                "stored_categories": [
                    {
                        "category": "Arrival & Routine State",
                        "purpose": "Track active/completed arrival status and step provenance",
                        "deletable": (
                            "Historical sessions are preserved; unused steps/routines "
                            "can be deleted safely"
                        ),
                    },
                    {
                        "category": "Immutable Safety & Audit Trail",
                        "purpose": "Preserve tamper-evident safety, emergency, and access logs",
                        "deletable": (
                            "Protected by SQLCipher append-only triggers (read-only)"
                        ),
                    },
                    {
                        "category": "Parent & Caregiver Accounts",
                        "purpose": "Enforce local RBAC permissions and two-factor auth",
                        "deletable": (
                            "Caregiver access can be soft-deactivated while keeping history"
                        ),
                    },
                ],
            }
        finally:
            conn.close()
