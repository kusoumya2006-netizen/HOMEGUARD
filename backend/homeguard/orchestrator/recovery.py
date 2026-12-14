"""Separated 3-gate DEGRADED_RECOVERY_MODE operational recovery coordinator (Phase 8)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import (
    EnvironmentMode,
    FsmState,
    RecoveryGateState,
    Role,
)
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    check_storage_healthy,
    open_encrypted_connection,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.keys import KeyProvider
from homeguard.persistence.session_repository import build_transition_idempotency_key

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class OperationalRecoveryReport:
    """Result of executing the 3-gate operational recovery sequence."""

    recovery_gate_state: RecoveryGateState
    fsm_state_after: FsmState
    closed_sessions: int
    cancelled_reminders: int
    audit_event_id: str | None


class OperationalRecoveryCoordinator:
    """Enforces 3 strict gates before leaving DEGRADED_RECOVERY_MODE -> IDLE.

    Gate 1: ``STORAGE_HEALTHY`` — SQLCipher opens cleanly, quick_check=='ok',
            writable txn succeeds, no `.restore-activating.json` or CLEANUP_PENDING,
            capacity_ok=True. **Never** clears degraded mode on its own.
    Gate 2: ``OPERATIONAL_RECOVERY_AUTHORIZED`` — authenticated ADMIN_PARENT action.
    Gate 3: ``SESSION_RECONCILIATION_COMPLETE`` — open/stale sessions closed as
            ENDED_BY_STORAGE_RECOVERY, active REMINDER_JOBS cancelled, AUDIT_LOGS
            committed, then degraded mode transitions cleanly to IDLE.
    """

    def __init__(
        self,
        *,
        db_path: Path,
        key_provider: KeyProvider,
        writer_coordinator: PrimaryWriterCoordinator,
        environment: EnvironmentMode,
        max_usage_ratio: float = 0.98,
        initial_degraded: bool = False,
        on_recovery_completed: Callable[[], None] | None = None,
    ) -> None:
        self._db_path = db_path
        self._key_provider = key_provider
        self._writer_coordinator = writer_coordinator
        self._environment = environment
        self._max_usage_ratio = max_usage_ratio
        self._state: RecoveryGateState = (
            RecoveryGateState.STORAGE_HEALTHY
            if initial_degraded
            else RecoveryGateState.SESSION_RECONCILIATION_COMPLETE
        )
        self._degraded_active = initial_degraded
        self._on_recovery_completed = on_recovery_completed

    @property
    def state(self) -> RecoveryGateState:
        return self._state

    @property
    def is_degraded_active(self) -> bool:
        return self._degraded_active

    def enter_degraded_recovery_mode(self) -> None:
        """Enter DEGRADED_RECOVERY_MODE and reset gate progress to unverified storage."""
        self._degraded_active = True
        self._state = RecoveryGateState.STORAGE_HEALTHY

    def verify_storage_healthy_only(self) -> bool:
        """Evaluate Gate 1 (STORAGE_HEALTHY). Never exits DEGRADED_RECOVERY_MODE alone."""
        probe = check_storage_healthy(
            self._db_path,
            self._key_provider.get_primary_dek(),
            writer_lock=self._writer_coordinator,
            environment=self._environment,
            max_usage_ratio=self._max_usage_ratio,
        )
        ok = bool(probe.healthy and probe.recovery_ready and probe.capacity_ok)
        if ok:
            self._state = RecoveryGateState.STORAGE_HEALTHY
        log_diagnostic(
            logger,
            logging.INFO if ok else logging.WARNING,
            "recovery_gate_checked",
            fields={
                "recovery_gate_state": self._state.value,
                "outcome": "succeeded" if ok else "failed",
                "error_code": None if ok else probe.detail_code,
            },
        )
        return ok

    async def authorize_and_reconcile(
        self,
        *,
        actor_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
        block_if_emergency_active: bool = False,
    ) -> OperationalRecoveryReport:
        """Run Gate 1 -> Gate 2 (ADMIN_PARENT) -> Gate 3 (Reconcile & IDLE)."""
        if actor_role != Role.ADMIN_PARENT or not actor_id.strip():
            raise PermissionError("Only authenticated ADMIN_PARENT can authorize recovery.")
        if block_if_emergency_active:
            raise PersistenceError(
                "Cannot clear recovery while EMERGENCY_ACTIVE remains un-cleared.",
                error_code="EMERGENCY_STILL_ACTIVE",
            )

        if not await asyncio.to_thread(self.verify_storage_healthy_only):
            raise PersistenceError(
                "Gate 1 STORAGE_HEALTHY failed; remaining in DEGRADED_RECOVERY_MODE.",
                error_code="RECOVERY_STORAGE_UNHEALTHY",
            )

        # Gate 2: Explicit ADMIN_PARENT authorization
        self._state = RecoveryGateState.OPERATIONAL_RECOVERY_AUTHORIZED
        log_diagnostic(
            logger,
            logging.INFO,
            "recovery_gate_checked",
            fields={
                "recovery_gate_state": self._state.value,
                "outcome": "succeeded",
            },
        )

        # Gate 3: Close stale sessions as ENDED_BY_STORAGE_RECOVERY, cancel reminders, audit.
        now_iso = datetime.now(tz=UTC).isoformat()
        audit_id = f"evt-{uuid4()}"

        def _reconcile_in_tx() -> tuple[int, int]:
            closed = 0
            cancelled = 0
            with self._writer_coordinator.acquire():
                conn = open_encrypted_connection(
                    self._db_path,
                    self._key_provider.get_primary_dek(),
                    readonly=False,
                )
                try:
                    conn.execute("BEGIN IMMEDIATE;")
                    open_rows = conn.execute(
                        "SELECT id FROM SESSIONS WHERE ended_at_utc IS NULL;"
                    ).fetchall()
                    for row in open_rows:
                        sid = str(row[0])
                        idem = build_transition_idempotency_key(
                            sid, None, "ENDED_BY_STORAGE_RECOVERY", now_iso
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
                            (FsmState.IDLE.value, now_iso, idem, sid),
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
                                sid,
                                idem,
                                json.dumps(
                                    {"close_reason": "ENDED_BY_STORAGE_RECOVERY"},
                                    sort_keys=True,
                                ),
                                now_iso,
                            ),
                        )
                        closed += 1

                    cur = conn.execute(
                        """
                        UPDATE REMINDER_JOBS
                        SET status = 'CANCELLED'
                        WHERE status IN ('PENDING', 'PAUSED_FOR_HELP', 'CLAIMED');
                        """
                    )
                    cancelled = int(cur.rowcount or 0)

                    audit_idem = build_transition_idempotency_key(
                        "system", None, "OPERATIONAL_RECOVERY_AUTHORIZED", now_iso
                    )
                    conn.execute(
                        """
                        INSERT INTO AUDIT_LOGS (
                            event_id, transition_idempotency_key, timestamp_utc,
                            actor_id, actor_role, source_ip, action, target_id,
                            before_state_json, after_state_json, outcome
                        ) VALUES (?, ?, ?, ?, ?, ?, 'OPERATIONAL_RECOVERY_AUTHORIZED', 'system',
                                  ?, ?, 'OK');
                        """,
                        (
                            audit_id,
                            audit_idem,
                            now_iso,
                            actor_id,
                            actor_role.value,
                            source_ip,
                            json.dumps({"degraded_mode": True}),
                            json.dumps(
                                {
                                    "recovery_gate_state": (
                                        RecoveryGateState.SESSION_RECONCILIATION_COMPLETE.value
                                    ),
                                    "closed_sessions": closed,
                                    "cancelled_reminders": cancelled,
                                },
                                sort_keys=True,
                            ),
                        ),
                    )
                    conn.commit()
                    return closed, cancelled
                except Exception as exc:
                    with suppress(Exception):
                        if conn.in_transaction:
                            conn.rollback()
                    raise PersistenceError(
                        f"Gate 3 session reconciliation failed: {exc}",
                        error_code="RECOVERY_RECONCILIATION_FAILED",
                    ) from exc
                finally:
                    conn.close()

        closed_count, cancelled_count = await asyncio.to_thread(_reconcile_in_tx)

        self._state = RecoveryGateState.SESSION_RECONCILIATION_COMPLETE
        self._degraded_active = False
        if self._on_recovery_completed is not None:
            self._on_recovery_completed()

        log_diagnostic(
            logger,
            logging.INFO,
            "recovery_gate_checked",
            fields={
                "recovery_gate_state": self._state.value,
                "fsm_state": FsmState.IDLE.value,
                "outcome": "recovered",
            },
        )
        return OperationalRecoveryReport(
            recovery_gate_state=self._state,
            fsm_state_after=FsmState.IDLE,
            closed_sessions=closed_count,
            cancelled_reminders=cancelled_count,
            audit_event_id=audit_id,
        )
