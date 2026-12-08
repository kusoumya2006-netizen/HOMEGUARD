"""Encrypted SQLCipher repository for Phase 5 Help interrupts & Emergency audit trail."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from homeguard.domain.enums import FsmState, Role
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    SqlCipherConnection,
    open_encrypted_connection,
)
from homeguard.persistence.errors import AuditStorageRequiredError, PersistenceError
from homeguard.persistence.keys import KeyProvider
from homeguard.persistence.session_repository import (
    InvalidSessionTransitionError,
    SessionRecord,
    SessionRepository,
    build_transition_idempotency_key,
)


def _utc_iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return ts.astimezone(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class PersistedSafetyRecoveryState:
    """Durable Help and Emergency recovery snapshot loaded across restarts."""

    emergency_active: bool
    emergency_session_id: str | None
    alert_id: str | None
    preempted_from_state: FsmState | None
    triggered_at_utc: datetime | None
    trigger_source: str | None
    help_active: bool
    help_escalated: bool
    active_session_id: str | None
    active_fsm_state: FsmState | None


class SafetyRepository:
    """SQLCipher persistence for HELP_INTERRUPT, ESCALATED_HELP, alerts, and CLEAR_EMERGENCY."""

    def __init__(
        self,
        *,
        db_path: Path,
        key_provider: KeyProvider,
        writer_coordinator: PrimaryWriterCoordinator,
        commit_fn: Callable[[SqlCipherConnection, str], None] | None = None,
    ) -> None:
        self._db_path = db_path
        self._key_provider = key_provider
        self._writer_coordinator = writer_coordinator
        self._commit_fn = commit_fn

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

    def _fetch_session(self, conn: SqlCipherConnection, session_id: str) -> SessionRecord:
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
        return SessionRepository._row_to_session(row)

    def enter_help_interrupt(
        self,
        *,
        session_id: str,
        reason: str,
        requested_at_utc: datetime,
        origin_key: str,
    ) -> tuple[SessionRecord, str | None]:
        """Atomically enter HELP_INTERRUPT from SESSION_ACTIVE while preserving current_step_id."""
        now_iso = _utc_iso(requested_at_utc)
        idem_key = build_transition_idempotency_key(
            session_id,
            None,
            "HELP_INTERRUPT",
            origin_key,
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                session = self._fetch_session(conn, session_id)
                if session.ended_at_utc is not None or session.fsm_state not in (
                    FsmState.SESSION_ACTIVE,
                    FsmState.HELP_INTERRUPT,
                ):
                    raise InvalidSessionTransitionError(
                        "HELP_INTERRUPT is only valid while a routine session is SESSION_ACTIVE"
                    )

                faq_row = conn.execute(
                    """
                    SELECT approved_answer
                    FROM HOUSEHOLD_FAQ
                    WHERE active = 1
                    ORDER BY rowid ASC
                    LIMIT 1;
                    """
                ).fetchone()
                faq_answer = str(faq_row[0]) if faq_row is not None else None

                conn.execute(
                    """
                    UPDATE SESSIONS
                    SET fsm_state = ?
                    WHERE id = ?;
                    """,
                    (FsmState.HELP_INTERRUPT.value, session_id),
                )
                payload_json = json.dumps(
                    {
                        "fsm_state": FsmState.HELP_INTERRUPT.value,
                        "paused_step_id": session.current_step_id,
                        "reason": reason,
                        "reminders_auto_resumed": False,
                    },
                    sort_keys=True,
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO SESSION_EVENTS (
                        id, session_id, transition_idempotency_key, event_type, actor,
                        structured_payload_json, transcript_text_nullable,
                        created_at_utc, transcript_expires_at_utc
                    ) VALUES (?, ?, ?, 'HELP_QUESTION', 'CHILD', ?, NULL, ?, NULL);
                    """,
                    (f"evt-{uuid4()}", session_id, idem_key, payload_json, now_iso),
                )
                updated = self._fetch_session(conn, session_id)
                self._commit(conn, "enter_help_interrupt")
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
                    f"Failed to persist HELP_INTERRUPT: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        return updated, faq_answer

    def resolve_help_interrupt(
        self,
        *,
        session_id: str,
        resolved_at_utc: datetime,
        origin_key: str,
    ) -> SessionRecord:
        """Resolve HELP_INTERRUPT back to SESSION_ACTIVE without dropping current_step_id."""
        now_iso = _utc_iso(resolved_at_utc)
        idem_key = build_transition_idempotency_key(
            session_id,
            None,
            "HELP_RESOLVED",
            origin_key,
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                session = self._fetch_session(conn, session_id)
                if session.ended_at_utc is not None or session.fsm_state != FsmState.HELP_INTERRUPT:
                    raise InvalidSessionTransitionError(
                        "Cannot resolve help unless session is currently in HELP_INTERRUPT"
                    )
                conn.execute(
                    """
                    UPDATE SESSIONS
                    SET fsm_state = ?
                    WHERE id = ?;
                    """,
                    (FsmState.SESSION_ACTIVE.value, session_id),
                )
                payload_json = json.dumps(
                    {
                        "action": "HELP_RESOLVED",
                        "resumed_step_id": session.current_step_id,
                        "reminders_auto_resumed": False,
                    },
                    sort_keys=True,
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO SESSION_EVENTS (
                        id, session_id, transition_idempotency_key, event_type, actor,
                        structured_payload_json, transcript_text_nullable,
                        created_at_utc, transcript_expires_at_utc
                    ) VALUES (?, ?, ?, 'FAQ_ANSWER', 'SYSTEM', ?, NULL, ?, NULL);
                    """,
                    (f"evt-{uuid4()}", session_id, idem_key, payload_json, now_iso),
                )
                updated = self._fetch_session(conn, session_id)
                self._commit(conn, "resolve_help_interrupt")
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
                    f"Failed to persist HELP_RESOLVED: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        return updated

    def escalate_help_interrupt(
        self,
        *,
        session_id: str,
        reason: str,
        escalated_at_utc: datetime,
        origin_key: str,
    ) -> tuple[SessionRecord, str]:
        """Escalate an unresolved HELP_INTERRUPT to ESCALATED_HELP and record a parent alert."""
        now_iso = _utc_iso(escalated_at_utc)
        idem_key = build_transition_idempotency_key(
            session_id,
            None,
            "ESCALATED_HELP",
            origin_key,
        )
        alert_id = f"alert-{uuid4()}"
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                session = self._fetch_session(conn, session_id)
                if session.ended_at_utc is not None or session.fsm_state != FsmState.HELP_INTERRUPT:
                    raise InvalidSessionTransitionError(
                        "Cannot escalate help unless session is currently in HELP_INTERRUPT"
                    )
                conn.execute(
                    """
                    UPDATE SESSIONS
                    SET fsm_state = ?
                    WHERE id = ?;
                    """,
                    (FsmState.ESCALATED_HELP.value, session_id),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO PARENT_ALERTS (
                        id, session_id, transition_idempotency_key, severity,
                        category, message, acknowledged_by, acknowledged_at_utc,
                        created_at_utc
                    ) VALUES (?, ?, ?, 'HIGH', 'ESCALATED_HELP', ?, NULL, NULL, ?);
                    """,
                    (
                        alert_id,
                        session_id,
                        idem_key,
                        f"Child help request unresolved ({reason})",
                        now_iso,
                    ),
                )
                updated = self._fetch_session(conn, session_id)
                self._commit(conn, "escalate_help_interrupt")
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
                    f"Failed to escalate help interrupt: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        return updated, alert_id

    def record_emergency_activation(
        self,
        *,
        session_id: str | None,
        preempted_from: FsmState,
        trigger_source: str,
        triggered_at_utc: datetime,
        origin_key: str,
    ) -> str:
        """Best-effort durable recording of EMERGENCY_ACTIVE alert/session transition."""
        now_iso = _utc_iso(triggered_at_utc)
        target_key = session_id if session_id is not None else "global"
        idem_key = build_transition_idempotency_key(
            target_key,
            None,
            "EMERGENCY_TRIGGER",
            origin_key,
        )
        alert_id = f"alert-{uuid4()}"
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                resolved_session_id: str | None = None
                if session_id is not None:
                    row = conn.execute(
                        "SELECT id, ended_at_utc FROM SESSIONS WHERE id = ?;",
                        (session_id,),
                    ).fetchone()
                    if row is not None:
                        resolved_session_id = str(row[0])
                        if row[1] is None:
                            conn.execute(
                                "UPDATE SESSIONS SET fsm_state = ? WHERE id = ?;",
                                (FsmState.EMERGENCY_ACTIVE.value, resolved_session_id),
                            )
                        payload_json = json.dumps(
                            {
                                "trigger_source": trigger_source,
                                "preempted_from_state": preempted_from.value,
                            },
                            sort_keys=True,
                        )
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO SESSION_EVENTS (
                                id, session_id, transition_idempotency_key, event_type, actor,
                                structured_payload_json, transcript_text_nullable,
                                created_at_utc, transcript_expires_at_utc
                            ) VALUES (?, ?, ?, 'EMERGENCY_TRIGGER', 'CHILD', ?, NULL, ?, NULL);
                            """,
                            (
                                f"evt-{uuid4()}",
                                resolved_session_id,
                                idem_key,
                                payload_json,
                                now_iso,
                            ),
                        )

                conn.execute(
                    """
                    INSERT OR IGNORE INTO PARENT_ALERTS (
                        id, session_id, transition_idempotency_key, severity,
                        category, message, acknowledged_by, acknowledged_at_utc,
                        created_at_utc
                    ) VALUES (?, ?, ?, 'CRITICAL', 'EMERGENCY_ACTIVE', ?, NULL, NULL, ?);
                    """,
                    (
                        alert_id,
                        resolved_session_id,
                        idem_key,
                        f"Emergency triggered via {trigger_source}",
                        now_iso,
                    ),
                )
                self._commit(conn, "record_emergency_activation")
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
                    f"Failed to persist emergency activation: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        return alert_id

    def clear_emergency_with_audit(
        self,
        *,
        session_id: str | None,
        preempted_from: FsmState | None,
        actor_id: str,
        actor_role: Role,
        cleared_at_utc: datetime,
        origin_key: str,
    ) -> None:
        """Clear EMERGENCY_ACTIVE atomically with mandatory durable AUDIT_LOGS commit."""
        if actor_role != Role.ADMIN_PARENT or not actor_id.strip():
            raise InvalidSessionTransitionError(
                "Only authenticated ADMIN_PARENT may clear EMERGENCY_ACTIVE"
            )
        now_iso = _utc_iso(cleared_at_utc)
        target_id = session_id if session_id is not None else "global"
        idem_key = build_transition_idempotency_key(
            target_id,
            None,
            "CLEAR_EMERGENCY",
            origin_key,
        )

        with self._writer_coordinator.acquire():
            try:
                conn = self._open_conn(readonly=False)
            except PersistenceError as exc:
                raise AuditStorageRequiredError(
                    f"Cannot open durable audit storage for CLEAR_EMERGENCY: {exc}"
                ) from exc

            try:
                conn.execute("BEGIN IMMEDIATE;")
                if session_id is not None:
                    row = conn.execute(
                        "SELECT id, ended_at_utc FROM SESSIONS WHERE id = ?;",
                        (session_id,),
                    ).fetchone()
                    if row is not None and row[1] is None:
                        conn.execute(
                            """
                            UPDATE SESSIONS
                            SET fsm_state = ?,
                                current_step_id = NULL,
                                ended_at_utc = ?
                            WHERE id = ?;
                            """,
                            (FsmState.IDLE.value, now_iso, session_id),
                        )

                before_state = {
                    "fsm_state": FsmState.EMERGENCY_ACTIVE.value,
                    "preempted_from_state": preempted_from.value if preempted_from else None,
                }
                after_state = {"fsm_state": FsmState.IDLE.value}
                conn.execute(
                    """
                    INSERT OR IGNORE INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, '127.0.0.1', 'CLEAR_EMERGENCY', ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role.value,
                        target_id,
                        json.dumps(before_state, sort_keys=True),
                        json.dumps(after_state, sort_keys=True),
                    ),
                )
                self._commit(conn, "clear_emergency_with_audit")
            except PersistenceError as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise AuditStorageRequiredError(
                    f"Durable audit write failed for CLEAR_EMERGENCY: {exc}"
                ) from exc
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise AuditStorageRequiredError(
                    f"Durable audit write failed for CLEAR_EMERGENCY: {exc}"
                ) from exc
            finally:
                conn.close()

    def load_active_recovery_state(self) -> PersistedSafetyRecoveryState:
        """Read durable Help/Emergency and active-session state for crash recovery."""
        try:
            conn = self._open_conn(readonly=True)
        except PersistenceError:
            raise
        except Exception as exc:
            raise PersistenceError(
                f"Failed to open SQLCipher for safety recovery: {exc}",
                error_code="DB_UNAVAILABLE",
            ) from exc

        try:
            open_row = conn.execute(
                """
                SELECT id, child_id, routine_id, trigger_door_event_id, arrival_status,
                       fsm_state, current_step_id, completion_idempotency_key,
                       started_at_utc, ended_at_utc
                FROM SESSIONS
                WHERE ended_at_utc IS NULL
                ORDER BY started_at_utc DESC
                LIMIT 1;
                """
            ).fetchone()
            open_session = SessionRepository._row_to_session(open_row) if open_row else None

            if open_session is not None and open_session.fsm_state == FsmState.EMERGENCY_ACTIVE:
                alert_row = conn.execute(
                    """
                    SELECT id, message, created_at_utc
                    FROM PARENT_ALERTS
                    WHERE session_id = ? AND category = 'EMERGENCY_ACTIVE'
                    ORDER BY rowid DESC
                    LIMIT 1;
                    """,
                    (open_session.id,),
                ).fetchone()
                evt_row = conn.execute(
                    """
                    SELECT structured_payload_json, created_at_utc
                    FROM SESSION_EVENTS
                    WHERE session_id = ? AND event_type = 'EMERGENCY_TRIGGER'
                    ORDER BY rowid DESC
                    LIMIT 1;
                    """,
                    (open_session.id,),
                ).fetchone()
                preempted_from: FsmState | None = None
                trigger_source: str | None = None
                if evt_row is not None and evt_row[0] is not None:
                    with suppress(Exception):
                        payload = json.loads(str(evt_row[0]))
                        raw_pre = payload.get("preempted_from_state")
                        if isinstance(raw_pre, str):
                            preempted_from = FsmState(raw_pre)
                        raw_src = payload.get("trigger_source")
                        if isinstance(raw_src, str):
                            trigger_source = raw_src
                if trigger_source is None and alert_row is not None:
                    msg = str(alert_row[1])
                    prefix = "Emergency triggered via "
                    if msg.startswith(prefix):
                        trigger_source = msg[len(prefix) :]
                triggered_at: datetime | None = None
                raw_ts = (
                    str(alert_row[2])
                    if alert_row is not None
                    else (str(evt_row[1]) if evt_row is not None else None)
                )
                if raw_ts is not None:
                    with suppress(ValueError):
                        triggered_at = datetime.fromisoformat(raw_ts).astimezone(UTC)

                return PersistedSafetyRecoveryState(
                    emergency_active=True,
                    emergency_session_id=open_session.id,
                    alert_id=str(alert_row[0]) if alert_row is not None else None,
                    preempted_from_state=preempted_from,
                    triggered_at_utc=triggered_at,
                    trigger_source=trigger_source,
                    help_active=False,
                    help_escalated=False,
                    active_session_id=open_session.id,
                    active_fsm_state=FsmState.EMERGENCY_ACTIVE,
                )

            # Check un-sessioned EMERGENCY_ACTIVE alerts not followed by global CLEAR_EMERGENCY.
            global_alert = conn.execute(
                """
                SELECT id, message, created_at_utc
                FROM PARENT_ALERTS
                WHERE session_id IS NULL AND category = 'EMERGENCY_ACTIVE'
                ORDER BY rowid DESC
                LIMIT 1;
                """
            ).fetchone()
            if global_alert is not None:
                alert_ts = datetime.fromisoformat(str(global_alert[2])).astimezone(UTC)
                clear_row = conn.execute(
                    """
                    SELECT timestamp_utc
                    FROM AUDIT_LOGS
                    WHERE action = 'CLEAR_EMERGENCY' AND target_id = 'global'
                    ORDER BY rowid DESC
                    LIMIT 1;
                    """
                ).fetchone()
                cleared = False
                if clear_row is not None:
                    with suppress(ValueError):
                        clear_ts = datetime.fromisoformat(str(clear_row[0])).astimezone(UTC)
                        cleared = clear_ts >= alert_ts
                if not cleared:
                    msg = str(global_alert[1])
                    prefix = "Emergency triggered via "
                    src = msg[len(prefix) :] if msg.startswith(prefix) else None
                    return PersistedSafetyRecoveryState(
                        emergency_active=True,
                        emergency_session_id=None,
                        alert_id=str(global_alert[0]),
                        preempted_from_state=FsmState.IDLE,
                        triggered_at_utc=alert_ts,
                        trigger_source=src,
                        help_active=False,
                        help_escalated=False,
                        active_session_id=open_session.id if open_session is not None else None,
                        active_fsm_state=(
                            open_session.fsm_state if open_session is not None else None
                        ),
                    )

            if open_session is not None:
                return PersistedSafetyRecoveryState(
                    emergency_active=False,
                    emergency_session_id=None,
                    alert_id=None,
                    preempted_from_state=None,
                    triggered_at_utc=None,
                    trigger_source=None,
                    help_active=open_session.fsm_state == FsmState.HELP_INTERRUPT,
                    help_escalated=open_session.fsm_state == FsmState.ESCALATED_HELP,
                    active_session_id=open_session.id,
                    active_fsm_state=open_session.fsm_state,
                )

            return PersistedSafetyRecoveryState(
                emergency_active=False,
                emergency_session_id=None,
                alert_id=None,
                preempted_from_state=None,
                triggered_at_utc=None,
                trigger_source=None,
                help_active=False,
                help_escalated=False,
                active_session_id=None,
                active_fsm_state=None,
            )
        except PersistenceError:
            raise
        except Exception as exc:
            raise PersistenceError(
                f"Failed to load safety recovery state: {exc}",
                error_code="DB_READ_FAILED",
            ) from exc
        finally:
            conn.close()
