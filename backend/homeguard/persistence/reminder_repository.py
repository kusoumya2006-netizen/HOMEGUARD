"""Encrypted SQLCipher repository for durable REMINDER_JOBS & cutoff reconciliation."""

from __future__ import annotations

import json
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from homeguard.domain.enums import FsmState
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    SqlCipherConnection,
    open_encrypted_connection,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.keys import KeyProvider
from homeguard.persistence.session_repository import build_transition_idempotency_key

ReminderStatus = Literal["PENDING", "CLAIMED", "FIRED", "PAUSED_FOR_HELP", "CANCELLED"]


def _utc_iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return ts.astimezone(UTC).isoformat()


def _parse_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@dataclass(frozen=True, slots=True)
class ReminderJobRecord:
    """Persisted row from REMINDER_JOBS."""

    id: str
    session_id: str
    step_id: str
    idempotency_key: str
    attempt_no: int
    remaining_pause_sec: int | None
    due_at_utc: str
    last_fired_at_utc: str | None
    status: ReminderStatus


@dataclass(frozen=True, slots=True)
class ReminderFireResult:
    """Summary of due reminder firing with missed-job coalescing."""

    fired_jobs: tuple[ReminderJobRecord, ...]
    coalesced_cancelled_count: int


class ReminderRepository:
    """SQLCipher-backed persistent scheduler repository for REMINDER_JOBS."""

    def __init__(
        self,
        *,
        db_path: Path,
        key_provider: KeyProvider,
        writer_coordinator: PrimaryWriterCoordinator,
    ) -> None:
        self._db_path = db_path
        self._key_provider = key_provider
        self._writer_coordinator = writer_coordinator

    def _open_conn(self, *, readonly: bool = False) -> SqlCipherConnection:
        return open_encrypted_connection(
            self._db_path,
            self._key_provider.get_primary_dek(),
            readonly=readonly,
        )

    @staticmethod
    def _row_to_job(row: tuple[Any, ...]) -> ReminderJobRecord:
        status_val = str(row[8])
        assert status_val in ("PENDING", "CLAIMED", "FIRED", "PAUSED_FOR_HELP", "CANCELLED")
        return ReminderJobRecord(
            id=str(row[0]),
            session_id=str(row[1]),
            step_id=str(row[2]),
            idempotency_key=str(row[3]),
            attempt_no=int(row[4]),
            remaining_pause_sec=int(row[5]) if row[5] is not None else None,
            due_at_utc=str(row[6]),
            last_fired_at_utc=str(row[7]) if row[7] is not None else None,
            status=status_val,  # type: ignore[arg-type]
        )

    def schedule_reminder(
        self,
        *,
        session_id: str,
        step_id: str,
        attempt_no: int,
        due_at_utc: datetime,
        idempotency_key: str | None = None,
    ) -> ReminderJobRecord:
        """Idempotently schedule a durable PENDING reminder job."""
        if attempt_no < 1:
            raise ValueError("attempt_no must be >= 1")
        due_iso = _utc_iso(due_at_utc)
        resolved_key = idempotency_key or build_transition_idempotency_key(
            session_id,
            step_id,
            f"REMINDER_ATTEMPT_{attempt_no}",
            due_iso,
        )
        job_id = f"rem-{uuid4()}"
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO REMINDER_JOBS (
                        id, session_id, step_id, idempotency_key, attempt_no,
                        remaining_pause_sec, due_at_utc, last_fired_at_utc, status
                    ) VALUES (?, ?, ?, ?, ?, NULL, ?, NULL, 'PENDING');
                    """,
                    (job_id, session_id, step_id, resolved_key, attempt_no, due_iso),
                )
                row = conn.execute(
                    """
                    SELECT id, session_id, step_id, idempotency_key, attempt_no,
                           remaining_pause_sec, due_at_utc, last_fired_at_utc, status
                    FROM REMINDER_JOBS
                    WHERE idempotency_key = ?;
                    """,
                    (resolved_key,),
                ).fetchone()
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to schedule reminder job: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        assert row is not None
        return self._row_to_job(row)

    def list_reminders(self, session_id: str) -> list[ReminderJobRecord]:
        """List all REMINDER_JOBS for ``session_id`` ordered deterministically."""
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, session_id, step_id, idempotency_key, attempt_no,
                       remaining_pause_sec, due_at_utc, last_fired_at_utc, status
                FROM REMINDER_JOBS
                WHERE session_id = ?
                ORDER BY due_at_utc ASC, attempt_no ASC, rowid ASC;
                """,
                (session_id,),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_job(row) for row in rows]

    def claim_and_fire_due_reminders(
        self,
        *,
        now_utc: datetime,
    ) -> ReminderFireResult:
        """Fire overdue PENDING reminders while coalescing to <=1 firing per step."""
        now_iso = _utc_iso(now_utc)
        fired_ids: list[str] = []
        coalesced = 0
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                due_rows = conn.execute(
                    """
                    SELECT r.id, r.session_id, r.step_id, r.idempotency_key, r.attempt_no,
                           r.remaining_pause_sec, r.due_at_utc, r.last_fired_at_utc, r.status
                    FROM REMINDER_JOBS AS r
                    JOIN SESSIONS AS s ON s.id = r.session_id
                    WHERE r.status = 'PENDING'
                      AND r.due_at_utc <= ?
                      AND s.ended_at_utc IS NULL
                      AND s.fsm_state NOT IN ('HELP_INTERRUPT', 'ESCALATED_HELP', 'PARENT_PAUSED',
                                              'EMERGENCY_ACTIVE', 'DEGRADED_RECOVERY_MODE')
                    ORDER BY r.due_at_utc DESC, r.attempt_no DESC;
                    """,
                    (now_iso,),
                ).fetchall()

                seen_step_keys: set[tuple[str, str]] = set()
                for row in due_rows:
                    job = self._row_to_job(row)
                    step_key = (job.session_id, job.step_id)
                    if step_key in seen_step_keys:
                        conn.execute(
                            "UPDATE REMINDER_JOBS SET status = 'CANCELLED' WHERE id = ?;",
                            (job.id,),
                        )
                        coalesced += 1
                        continue

                    seen_step_keys.add(step_key)
                    conn.execute(
                        "UPDATE REMINDER_JOBS SET status = 'CLAIMED' WHERE id = ?;",
                        (job.id,),
                    )
                    conn.execute(
                        """
                        UPDATE REMINDER_JOBS
                        SET status = 'FIRED', last_fired_at_utc = ?
                        WHERE id = ?;
                        """,
                        (now_iso, job.id),
                    )
                    ev_idem = build_transition_idempotency_key(
                        job.session_id,
                        job.step_id,
                        f"REMINDER_FIRED_{job.attempt_no}",
                        job.idempotency_key,
                    )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO SESSION_EVENTS (
                            id, session_id, transition_idempotency_key, event_type, actor,
                            structured_payload_json, transcript_text_nullable,
                            created_at_utc, transcript_expires_at_utc
                        ) VALUES (?, ?, ?, 'REMINDER_SENT', 'SYSTEM', ?, NULL, ?, NULL);
                        """,
                        (
                            f"evt-{uuid4()}",
                            job.session_id,
                            ev_idem,
                            json.dumps(
                                {"step_id": job.step_id, "attempt_no": job.attempt_no},
                                sort_keys=True,
                            ),
                            now_iso,
                        ),
                    )
                    fired_ids.append(job.id)

                fired_jobs: list[ReminderJobRecord] = []
                for fid in fired_ids:
                    frow = conn.execute(
                        """
                        SELECT id, session_id, step_id, idempotency_key, attempt_no,
                               remaining_pause_sec, due_at_utc, last_fired_at_utc, status
                        FROM REMINDER_JOBS WHERE id = ?;
                        """,
                        (fid,),
                    ).fetchone()
                    if frow is not None:
                        fired_jobs.append(self._row_to_job(frow))
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to fire due reminders: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        return ReminderFireResult(
            fired_jobs=tuple(fired_jobs),
            coalesced_cancelled_count=coalesced,
        )

    def pause_for_help(self, *, session_id: str, paused_at_utc: datetime) -> int:
        """Transition active PENDING reminders to PAUSED_FOR_HELP preserving remaining time."""
        paused = paused_at_utc.astimezone(UTC)
        count = 0
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                rows = conn.execute(
                    """
                    SELECT id, due_at_utc
                    FROM REMINDER_JOBS
                    WHERE session_id = ? AND status = 'PENDING';
                    """,
                    (session_id,),
                ).fetchall()
                for row in rows:
                    rem_sec = max(0, int((_parse_utc(str(row[1])) - paused).total_seconds()))
                    conn.execute(
                        """
                        UPDATE REMINDER_JOBS
                        SET status = 'PAUSED_FOR_HELP',
                            remaining_pause_sec = ?
                        WHERE id = ?;
                        """,
                        (rem_sec, str(row[0])),
                    )
                    count += 1
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to pause reminders for help: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        return count

    def resume_after_help(
        self,
        *,
        session_id: str,
        resumed_at_utc: datetime,
        min_grace_seconds: int = 30,
    ) -> list[ReminderJobRecord]:
        """Resume PAUSED_FOR_HELP reminders with >= 30s grace floor (max(remaining, 30s))."""
        resumed = resumed_at_utc.astimezone(UTC)
        resumed_ids: list[str] = []
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                rows = conn.execute(
                    """
                    SELECT id, remaining_pause_sec
                    FROM REMINDER_JOBS
                    WHERE session_id = ? AND status = 'PAUSED_FOR_HELP';
                    """,
                    (session_id,),
                ).fetchall()
                for row in rows:
                    rem = int(row[1]) if row[1] is not None else 0
                    effective_delay = max(rem, min_grace_seconds)
                    new_due_iso = _utc_iso(resumed + timedelta(seconds=effective_delay))
                    conn.execute(
                        """
                        UPDATE REMINDER_JOBS
                        SET status = 'PENDING',
                            due_at_utc = ?,
                            remaining_pause_sec = NULL
                        WHERE id = ?;
                        """,
                        (new_due_iso, str(row[0])),
                    )
                    resumed_ids.append(str(row[0]))

                out: list[ReminderJobRecord] = []
                for rid in resumed_ids:
                    rrow = conn.execute(
                        """
                        SELECT id, session_id, step_id, idempotency_key, attempt_no,
                               remaining_pause_sec, due_at_utc, last_fired_at_utc, status
                        FROM REMINDER_JOBS WHERE id = ?;
                        """,
                        (rid,),
                    ).fetchone()
                    if rrow is not None:
                        out.append(self._row_to_job(rrow))
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to resume reminders after help: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        return out

    def cancel_session_reminders(
        self,
        *,
        session_id: str,
        step_id: str | None = None,
    ) -> int:
        """Cancel any PENDING or PAUSED_FOR_HELP reminders for a step or entire session."""
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                if step_id is not None:
                    cur = conn.execute(
                        """
                        UPDATE REMINDER_JOBS
                        SET status = 'CANCELLED'
                        WHERE session_id = ? AND step_id = ?
                          AND status IN ('PENDING', 'PAUSED_FOR_HELP', 'CLAIMED');
                        """,
                        (session_id, step_id),
                    )
                else:
                    cur = conn.execute(
                        """
                        UPDATE REMINDER_JOBS
                        SET status = 'CANCELLED'
                        WHERE session_id = ?
                          AND status IN ('PENDING', 'PAUSED_FOR_HELP', 'CLAIMED');
                        """,
                        (session_id,),
                    )
                changed = int(cur.rowcount or 0)
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to cancel reminders: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        return changed

    def expire_session_at_cutoff(
        self,
        *,
        session_id: str,
        now_utc: datetime,
        reason: str = "EXPIRED_OFFLINE_RECOVERY",
    ) -> bool:
        """Expire an open session past its evening cutoff and cancel pending reminders."""
        now_iso = _utc_iso(now_utc)
        idem = build_transition_idempotency_key(session_id, None, reason, now_iso)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    "SELECT fsm_state, ended_at_utc FROM SESSIONS WHERE id = ?;",
                    (session_id,),
                ).fetchone()
                if row is None or row[1] is not None:
                    conn.commit()
                    return False

                conn.execute(
                    """
                    UPDATE SESSIONS
                    SET fsm_state = ?,
                        current_step_id = NULL,
                        ended_at_utc = ?,
                        completion_idempotency_key = ?
                    WHERE id = ?;
                    """,
                    (FsmState.SESSION_COMPLETE.value, now_iso, idem, session_id),
                )
                conn.execute(
                    """
                    UPDATE REMINDER_JOBS
                    SET status = 'CANCELLED'
                    WHERE session_id = ?
                      AND status IN ('PENDING', 'PAUSED_FOR_HELP', 'CLAIMED');
                    """,
                    (session_id,),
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
                        idem,
                        json.dumps({"close_reason": reason}, sort_keys=True),
                        now_iso,
                    ),
                )
                conn.commit()
                return True
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to expire session at cutoff: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
