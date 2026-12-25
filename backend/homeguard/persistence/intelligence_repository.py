"""SQLCipher repository for policies, task dependencies, decisions, exceptions, and actions."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from homeguard.domain.enums import ArrivalStatus, Role, VerificationStatus
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    SqlCipherConnection,
    open_encrypted_connection,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.keys import KeyProvider

if TYPE_CHECKING:
    from homeguard.persistence.session_repository import SessionRepository

ExceptionCategory = Literal["ARRIVAL", "ROUTINE", "SYSTEM"]
ExceptionSeverity = Literal["INFO", "WARNING", "HIGH", "CRITICAL"]
ExceptionStatus = Literal["OPEN", "ACKNOWLEDGED", "RESOLVED", "DISMISSED"]
StepConditionType = Literal[
    "ALWAYS",
    "ARRIVAL_CONFIRMED",
    "PARENT_CONFIRMED",
    "PREREQUISITE_COMPLETED",
]
OrchestratedActionType = Literal[
    "START_ROUTINE",
    "ISSUE_REMINDER",
    "REQUEST_PARENT_CONFIRMATION",
    "ESCALATE_UNCONFIRMED_ARRIVAL",
    "RECORD_DEVICE_FAILURE",
    "PAUSE_BLOCKED_ROUTINE",
    "RESUME_AFTER_RECOVERY",
]
OrchestratedActionStatus = Literal[
    "PENDING_APPROVAL",
    "EXECUTED",
    "FAILED",
    "REJECTED",
    "SUPERSEDED",
]

DEFAULT_NOTIFICATION_PREFS: dict[str, Any] = {
    "in_app_alerts": True,
    "escalate_unconfirmed_arrival": True,
    "notify_device_disconnect": True,
    "notify_routine_overdue": True,
}
DEFAULT_DEVICE_PERMISSIONS: dict[str, Any] = {
    "allow_lock_monitoring": True,
    "allow_door_contact_sensing": True,
    "allow_automatic_unlock": False,
}
DEFAULT_EMERGENCY_RULES: dict[str, Any] = {
    "auto_pause_routines_on_emergency": True,
    "require_step_up_to_clear": True,
    "suppress_non_emergency_prompts": True,
}


def _utc_iso(ts: datetime | None = None) -> str:
    resolved = ts or datetime.now(tz=UTC)
    if resolved.tzinfo is None:
        return resolved.replace(tzinfo=UTC).isoformat()
    return resolved.astimezone(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class HouseholdPolicyRecord:
    """Authoritative parent-controlled household policy row."""

    policy_id: str
    require_parent_confirm_for_routine: bool
    arrival_confirm_timeout_sec: int
    routine_overdue_threshold_sec: int
    reminder_interval_sec: int
    max_reminders: int
    auto_start_routine_on_confirmed_arrival: bool
    auto_escalate_unconfirmed_arrival: bool
    auto_pause_blocked_routine: bool
    allow_automatic_unlock: bool
    notification_preferences: dict[str, Any]
    device_permissions: dict[str, Any]
    emergency_rules: dict[str, Any]
    privacy_mode: str
    session_retention_days: int
    updated_at_utc: str
    updated_by: str


@dataclass(frozen=True, slots=True)
class TaskStepRuleRecord:
    """Dependency & conditional activation rule bound to a TASK_STEPS row."""

    step_id: str
    depends_on_step_id: str | None
    requires_parent_confirmation: bool
    overdue_after_sec: int
    condition_type: StepConditionType
    condition_value: dict[str, Any]
    updated_at_utc: str


@dataclass(frozen=True, slots=True)
class IntelligenceDecisionRecord:
    """Auditable explanation of a contextual correlation, exception, or orchestration decision."""

    id: str
    session_id: str | None
    correlation_key: str
    decision_kind: str
    summary: str
    explanation: str
    evidence: dict[str, Any]
    signals: dict[str, Any]
    outcome: str
    created_at_utc: str


@dataclass(frozen=True, slots=True)
class HouseholdExceptionRecord:
    """Tracked arrival, routine, or system exception with deduplication and lifecycle state."""

    id: str
    dedup_key: str
    category: ExceptionCategory
    code: str
    severity: ExceptionSeverity
    session_id: str | None
    entity_id: str | None
    step_id: str | None
    reason: str
    evidence: dict[str, Any]
    recommended_action: str
    status: ExceptionStatus
    parent_notified: bool
    detected_at_utc: str
    updated_at_utc: str
    resolved_at_utc: str | None
    resolved_by: str | None
    resolution_note: str | None


@dataclass(frozen=True, slots=True)
class OrchestratedActionRecord:
    """Idempotent orchestrated workflow action persisted across backend restarts."""

    id: str
    idempotency_key: str
    action_type: OrchestratedActionType
    trigger_condition: str
    supporting_evidence: dict[str, Any]
    authorization_policy: str
    session_id: str | None
    step_id: str | None
    exception_id: str | None
    status: OrchestratedActionStatus
    failure_reason: str | None
    created_at_utc: str
    executed_at_utc: str | None
    decided_by: str | None


class IntelligenceRepository:
    """Encrypted SQLCipher repository for HOMEGUARD's contextual intelligence layer."""

    def __init__(
        self,
        *,
        db_path: Path,
        key_provider: KeyProvider,
        writer_coordinator: PrimaryWriterCoordinator,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._db_path = db_path
        self._key_provider = key_provider
        self._writer_coordinator = writer_coordinator
        self._utc_now_fn = utc_now_fn

    def _open_conn(self, *, readonly: bool = False) -> SqlCipherConnection:
        dek = self._key_provider.get_primary_dek()
        return open_encrypted_connection(self._db_path, dek, readonly=readonly)

    @staticmethod
    def _row_to_policy(row: tuple[Any, ...]) -> HouseholdPolicyRecord:
        return HouseholdPolicyRecord(
            policy_id=str(row[0]),
            require_parent_confirm_for_routine=bool(row[1]),
            arrival_confirm_timeout_sec=int(row[2]),
            routine_overdue_threshold_sec=int(row[3]),
            reminder_interval_sec=int(row[4]),
            max_reminders=int(row[5]),
            auto_start_routine_on_confirmed_arrival=bool(row[6]),
            auto_escalate_unconfirmed_arrival=bool(row[7]),
            auto_pause_blocked_routine=bool(row[8]),
            allow_automatic_unlock=bool(row[9]),
            notification_preferences=json.loads(str(row[10])),
            device_permissions=json.loads(str(row[11])),
            emergency_rules=json.loads(str(row[12])),
            privacy_mode=str(row[13]),
            session_retention_days=int(row[14]),
            updated_at_utc=str(row[15]),
            updated_by=str(row[16]),
        )

    @staticmethod
    def _row_to_step_rule(row: tuple[Any, ...]) -> TaskStepRuleRecord:
        return TaskStepRuleRecord(
            step_id=str(row[0]),
            depends_on_step_id=str(row[1]) if row[1] is not None else None,
            requires_parent_confirmation=bool(row[2]),
            overdue_after_sec=int(row[3]),
            condition_type=str(row[4]),  # type: ignore[arg-type]
            condition_value=json.loads(str(row[5])),
            updated_at_utc=str(row[6]),
        )

    @staticmethod
    def _row_to_decision(row: tuple[Any, ...]) -> IntelligenceDecisionRecord:
        return IntelligenceDecisionRecord(
            id=str(row[0]),
            session_id=str(row[1]) if row[1] is not None else None,
            correlation_key=str(row[2]),
            decision_kind=str(row[3]),
            summary=str(row[4]),
            explanation=str(row[5]),
            evidence=json.loads(str(row[6])),
            signals=json.loads(str(row[7])),
            outcome=str(row[8]),
            created_at_utc=str(row[9]),
        )

    @staticmethod
    def _row_to_exception(row: tuple[Any, ...]) -> HouseholdExceptionRecord:
        return HouseholdExceptionRecord(
            id=str(row[0]),
            dedup_key=str(row[1]),
            category=str(row[2]),  # type: ignore[arg-type]
            code=str(row[3]),
            severity=str(row[4]),  # type: ignore[arg-type]
            session_id=str(row[5]) if row[5] is not None else None,
            entity_id=str(row[6]) if row[6] is not None else None,
            step_id=str(row[7]) if row[7] is not None else None,
            reason=str(row[8]),
            evidence=json.loads(str(row[9])),
            recommended_action=str(row[10]),
            status=str(row[11]),  # type: ignore[arg-type]
            parent_notified=bool(row[12]),
            detected_at_utc=str(row[13]),
            updated_at_utc=str(row[14]),
            resolved_at_utc=str(row[15]) if row[15] is not None else None,
            resolved_by=str(row[16]) if row[16] is not None else None,
            resolution_note=str(row[17]) if row[17] is not None else None,
        )

    @staticmethod
    def _row_to_action(row: tuple[Any, ...]) -> OrchestratedActionRecord:
        return OrchestratedActionRecord(
            id=str(row[0]),
            idempotency_key=str(row[1]),
            action_type=str(row[2]),  # type: ignore[arg-type]
            trigger_condition=str(row[3]),
            supporting_evidence=json.loads(str(row[4])),
            authorization_policy=str(row[5]),
            session_id=str(row[6]) if row[6] is not None else None,
            step_id=str(row[7]) if row[7] is not None else None,
            exception_id=str(row[8]) if row[8] is not None else None,
            status=str(row[9]),  # type: ignore[arg-type]
            failure_reason=str(row[10]) if row[10] is not None else None,
            created_at_utc=str(row[11]),
            executed_at_utc=str(row[12]) if row[12] is not None else None,
            decided_by=str(row[13]) if row[13] is not None else None,
        )

    def ensure_default_policy(self) -> HouseholdPolicyRecord:
        """Return the persisted default household policy, seeding it if absent."""
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO HOUSEHOLD_POLICIES (
                        policy_id, require_parent_confirm_for_routine,
                        arrival_confirm_timeout_sec, routine_overdue_threshold_sec,
                        reminder_interval_sec, max_reminders,
                        auto_start_routine_on_confirmed_arrival,
                        auto_escalate_unconfirmed_arrival,
                        auto_pause_blocked_routine, allow_automatic_unlock,
                        notification_preferences_json, device_permissions_json,
                        emergency_rules_json, privacy_mode, session_retention_days,
                        updated_at_utc, updated_by
                    ) VALUES (
                        'default', 0, 300, 900, 180, 3, 1, 1, 1, 0,
                        ?, ?, ?, 'ZERO_TRANSCRIPT', 30, ?, 'SYSTEM'
                    );
                    """,
                    (
                        json.dumps(DEFAULT_NOTIFICATION_PREFS, sort_keys=True),
                        json.dumps(DEFAULT_DEVICE_PERMISSIONS, sort_keys=True),
                        json.dumps(DEFAULT_EMERGENCY_RULES, sort_keys=True),
                        now_iso,
                    ),
                )
                row = conn.execute(
                    """
                    SELECT policy_id, require_parent_confirm_for_routine,
                           arrival_confirm_timeout_sec, routine_overdue_threshold_sec,
                           reminder_interval_sec, max_reminders,
                           auto_start_routine_on_confirmed_arrival,
                           auto_escalate_unconfirmed_arrival,
                           auto_pause_blocked_routine, allow_automatic_unlock,
                           notification_preferences_json, device_permissions_json,
                           emergency_rules_json, privacy_mode, session_retention_days,
                           updated_at_utc, updated_by
                    FROM HOUSEHOLD_POLICIES WHERE policy_id = 'default';
                    """
                ).fetchone()
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        assert row is not None
        return self._row_to_policy(row)

    def get_policy(self) -> HouseholdPolicyRecord:
        """Read current household policy, initializing defaults cleanly when missing."""
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT policy_id, require_parent_confirm_for_routine,
                       arrival_confirm_timeout_sec, routine_overdue_threshold_sec,
                       reminder_interval_sec, max_reminders,
                       auto_start_routine_on_confirmed_arrival,
                       auto_escalate_unconfirmed_arrival,
                       auto_pause_blocked_routine, allow_automatic_unlock,
                       notification_preferences_json, device_permissions_json,
                       emergency_rules_json, privacy_mode, session_retention_days,
                       updated_at_utc, updated_by
                FROM HOUSEHOLD_POLICIES WHERE policy_id = 'default';
                """
            ).fetchone()
        finally:
            conn.close()
        if row is not None:
            return self._row_to_policy(row)
        return self.ensure_default_policy()

    def update_policy(
        self,
        *,
        actor_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
        require_parent_confirm_for_routine: bool | None = None,
        arrival_confirm_timeout_sec: int | None = None,
        routine_overdue_threshold_sec: int | None = None,
        reminder_interval_sec: int | None = None,
        max_reminders: int | None = None,
        auto_start_routine_on_confirmed_arrival: bool | None = None,
        auto_escalate_unconfirmed_arrival: bool | None = None,
        auto_pause_blocked_routine: bool | None = None,
        allow_automatic_unlock: bool = False,
        notification_preferences: Mapping[str, Any] | None = None,
        device_permissions: Mapping[str, Any] | None = None,
        emergency_rules: Mapping[str, Any] | None = None,
        privacy_mode: str | None = None,
        session_retention_days: int | None = None,
    ) -> HouseholdPolicyRecord:
        """Persist parent-authorized policy changes atomically with an AUDIT_LOGS entry."""
        if actor_role != Role.ADMIN_PARENT:
            raise PersistenceError(
                "Only an ADMIN_PARENT may modify household policies.",
                error_code="POLICY_FORBIDDEN",
            )
        if allow_automatic_unlock or (
            device_permissions and bool(device_permissions.get("allow_automatic_unlock", False))
        ):
            raise PersistenceError(
                "Automatic lock unlocking is strictly prohibited.",
                error_code="AUTO_UNLOCK_FORBIDDEN",
            )

        current = self.get_policy()
        now_iso = _utc_iso(self._utc_now_fn())
        next_notif = {**current.notification_preferences, **(notification_preferences or {})}
        next_device = {
            **current.device_permissions,
            **(device_permissions or {}),
            "allow_automatic_unlock": False,
        }
        next_emergency = {**current.emergency_rules, **(emergency_rules or {})}
        next_require_parent = (
            current.require_parent_confirm_for_routine
            if require_parent_confirm_for_routine is None
            else bool(require_parent_confirm_for_routine)
        )
        next_arrival_timeout = (
            current.arrival_confirm_timeout_sec
            if arrival_confirm_timeout_sec is None
            else max(10, int(arrival_confirm_timeout_sec))
        )
        next_overdue = (
            current.routine_overdue_threshold_sec
            if routine_overdue_threshold_sec is None
            else max(30, int(routine_overdue_threshold_sec))
        )
        next_rem_int = (
            current.reminder_interval_sec
            if reminder_interval_sec is None
            else max(60, int(reminder_interval_sec))
        )
        next_max_rem = (
            current.max_reminders if max_reminders is None else max(1, min(5, int(max_reminders)))
        )
        next_auto_start = (
            current.auto_start_routine_on_confirmed_arrival
            if auto_start_routine_on_confirmed_arrival is None
            else bool(auto_start_routine_on_confirmed_arrival)
        )
        next_auto_esc = (
            current.auto_escalate_unconfirmed_arrival
            if auto_escalate_unconfirmed_arrival is None
            else bool(auto_escalate_unconfirmed_arrival)
        )
        next_auto_pause = (
            current.auto_pause_blocked_routine
            if auto_pause_blocked_routine is None
            else bool(auto_pause_blocked_routine)
        )
        next_privacy = (
            current.privacy_mode
            if privacy_mode is None
            else privacy_mode.strip() or "ZERO_TRANSCRIPT"
        )
        next_ret = (
            current.session_retention_days
            if session_retention_days is None
            else max(1, int(session_retention_days))
        )

        before_state = {
            "require_parent_confirm_for_routine": current.require_parent_confirm_for_routine,
            "arrival_confirm_timeout_sec": current.arrival_confirm_timeout_sec,
            "routine_overdue_threshold_sec": current.routine_overdue_threshold_sec,
            "max_reminders": current.max_reminders,
        }
        after_state = {
            "require_parent_confirm_for_routine": next_require_parent,
            "arrival_confirm_timeout_sec": next_arrival_timeout,
            "routine_overdue_threshold_sec": next_overdue,
            "max_reminders": next_max_rem,
        }

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    UPDATE HOUSEHOLD_POLICIES
                    SET require_parent_confirm_for_routine = ?,
                        arrival_confirm_timeout_sec = ?,
                        routine_overdue_threshold_sec = ?,
                        reminder_interval_sec = ?,
                        max_reminders = ?,
                        auto_start_routine_on_confirmed_arrival = ?,
                        auto_escalate_unconfirmed_arrival = ?,
                        auto_pause_blocked_routine = ?,
                        allow_automatic_unlock = 0,
                        notification_preferences_json = ?,
                        device_permissions_json = ?,
                        emergency_rules_json = ?,
                        privacy_mode = ?,
                        session_retention_days = ?,
                        updated_at_utc = ?,
                        updated_by = ?
                    WHERE policy_id = 'default';
                    """,
                    (
                        1 if next_require_parent else 0,
                        next_arrival_timeout,
                        next_overdue,
                        next_rem_int,
                        next_max_rem,
                        1 if next_auto_start else 0,
                        1 if next_auto_esc else 0,
                        1 if next_auto_pause else 0,
                        json.dumps(next_notif, sort_keys=True),
                        json.dumps(next_device, sort_keys=True),
                        json.dumps(next_emergency, sort_keys=True),
                        next_privacy,
                        next_ret,
                        now_iso,
                        actor_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (
                        ?, NULL, ?, ?, ?, ?, 'HOUSEHOLD_POLICY_UPDATED', 'default', ?, ?, 'OK'
                    );
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        json.dumps(before_state, sort_keys=True),
                        json.dumps(after_state, sort_keys=True),
                    ),
                )
                conn.commit()
            except ValueError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed updating household policy: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        return self.get_policy()

    def upsert_step_rule(
        self,
        *,
        step_id: str,
        depends_on_step_id: str | None = None,
        requires_parent_confirmation: bool = False,
        overdue_after_sec: int = 900,
        condition_type: StepConditionType = "ALWAYS",
        condition_value: Mapping[str, Any] | None = None,
        actor_id: str | None = None,
        actor_role: Role | None = None,
    ) -> TaskStepRuleRecord:
        """Bind prerequisite dependency or confirmation rules to a routine TASK_STEPS row."""
        if depends_on_step_id is not None and depends_on_step_id == step_id:
            raise ValueError("A step cannot depend on itself.")
        now_iso = _utc_iso(self._utc_now_fn())
        cond_json = json.dumps(dict(condition_value or {}), sort_keys=True)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                if depends_on_step_id is not None:
                    # Guard against multi-hop cyclic dependencies (e.g. A -> B -> A)
                    rule_rows = conn.execute(
                        "SELECT step_id, depends_on_step_id FROM TASK_STEP_RULES;"
                    ).fetchall()
                    parent_map = {
                        str(r[0]): (str(r[1]) if r[1] is not None else None) for r in rule_rows
                    }
                    parent_map[step_id] = depends_on_step_id
                    visited: set[str] = {step_id}
                    cursor: str | None = depends_on_step_id
                    while cursor is not None:
                        if cursor in visited:
                            raise ValueError("Cyclic step dependency detected.")
                        visited.add(cursor)
                        cursor = parent_map.get(cursor)
                conn.execute(
                    """
                    INSERT INTO TASK_STEP_RULES (
                        step_id, depends_on_step_id, requires_parent_confirmation,
                        overdue_after_sec, condition_type, condition_value_json, updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(step_id) DO UPDATE SET
                        depends_on_step_id = excluded.depends_on_step_id,
                        requires_parent_confirmation = excluded.requires_parent_confirmation,
                        overdue_after_sec = excluded.overdue_after_sec,
                        condition_type = excluded.condition_type,
                        condition_value_json = excluded.condition_value_json,
                        updated_at_utc = excluded.updated_at_utc;
                    """,
                    (
                        step_id,
                        depends_on_step_id,
                        1 if requires_parent_confirmation else 0,
                        max(30, int(overdue_after_sec)),
                        condition_type,
                        cond_json,
                        now_iso,
                    ),
                )
                if actor_id is not None and actor_role is not None:
                    conn.execute(
                        """
                        INSERT INTO AUDIT_LOGS (
                            event_id, transition_idempotency_key, timestamp_utc,
                            actor_id, actor_role, source_ip, action, target_id,
                            before_state_json, after_state_json, outcome
                        ) VALUES (
                            ?, NULL, ?, ?, ?, '127.0.0.1', 'TASK_RULE_UPDATED', ?, '{}', ?, 'OK'
                        );
                        """,
                        (
                            f"evt-{uuid4()}",
                            now_iso,
                            actor_id,
                            actor_role.value,
                            step_id,
                            json.dumps(
                                {
                                    "depends_on_step_id": depends_on_step_id,
                                    "requires_parent_confirmation": requires_parent_confirmation,
                                    "condition_type": condition_type,
                                },
                                sort_keys=True,
                            ),
                        ),
                    )
                row = conn.execute(
                    """
                    SELECT step_id, depends_on_step_id, requires_parent_confirmation,
                           overdue_after_sec, condition_type, condition_value_json, updated_at_utc
                    FROM TASK_STEP_RULES WHERE step_id = ?;
                    """,
                    (step_id,),
                ).fetchone()
                conn.commit()
            except ValueError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed updating step dependency rule: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        assert row is not None
        return self._row_to_step_rule(row)

    def list_step_rules(self, routine_id: str | None = None) -> dict[str, TaskStepRuleRecord]:
        """Return step rules keyed by step_id."""
        conn = self._open_conn(readonly=True)
        try:
            if routine_id is None:
                rows = conn.execute(
                    """
                    SELECT step_id, depends_on_step_id, requires_parent_confirmation,
                           overdue_after_sec, condition_type, condition_value_json, updated_at_utc
                    FROM TASK_STEP_RULES;
                    """
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT r.step_id, r.depends_on_step_id, r.requires_parent_confirmation,
                           r.overdue_after_sec, r.condition_type, r.condition_value_json,
                           r.updated_at_utc
                    FROM TASK_STEP_RULES AS r
                    JOIN TASK_STEPS AS ts ON ts.id = r.step_id
                    WHERE ts.routine_id = ?;
                    """,
                    (routine_id,),
                ).fetchall()
        finally:
            conn.close()
        return {str(r[0]): self._row_to_step_rule(r) for r in rows}

    def record_decision(
        self,
        *,
        session_id: str | None,
        correlation_key: str,
        decision_kind: str,
        summary: str,
        explanation: str,
        evidence: Mapping[str, Any],
        signals: Mapping[str, Any],
        outcome: str,
    ) -> IntelligenceDecisionRecord:
        """Persist an auditable decision explanation safely without raw audio/speech."""
        now_iso = _utc_iso(self._utc_now_fn())
        dec_id = f"dec-{uuid4()}"
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO INTELLIGENCE_DECISIONS (
                        id, session_id, correlation_key, decision_kind,
                        summary, explanation, evidence_json, signals_json, outcome, created_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        dec_id,
                        session_id,
                        correlation_key,
                        decision_kind,
                        summary,
                        explanation,
                        json.dumps(dict(evidence), sort_keys=True),
                        json.dumps(dict(signals), sort_keys=True),
                        outcome,
                        now_iso,
                    ),
                )
                row = conn.execute(
                    """
                    SELECT id, session_id, correlation_key, decision_kind,
                           summary, explanation, evidence_json, signals_json,
                           outcome, created_at_utc
                    FROM INTELLIGENCE_DECISIONS WHERE id = ?;
                    """,
                    (dec_id,),
                ).fetchone()
                conn.commit()
            finally:
                conn.close()
        assert row is not None
        return self._row_to_decision(row)

    def list_decisions(self, *, limit: int = 40) -> list[IntelligenceDecisionRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, session_id, correlation_key, decision_kind,
                       summary, explanation, evidence_json, signals_json, outcome, created_at_utc
                FROM INTELLIGENCE_DECISIONS
                ORDER BY created_at_utc DESC, rowid DESC
                LIMIT ?;
                """,
                (max(1, min(200, limit)),),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_decision(r) for r in rows]

    def upsert_open_exception(
        self,
        *,
        dedup_key: str,
        category: ExceptionCategory,
        code: str,
        severity: ExceptionSeverity,
        session_id: str | None,
        entity_id: str | None,
        step_id: str | None,
        reason: str,
        evidence: Mapping[str, Any],
        recommended_action: str,
        parent_notified: bool = False,
    ) -> tuple[HouseholdExceptionRecord, bool]:
        """Insert or update an exception idempotently by ``dedup_key``."""
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute(
                    "SELECT id, status FROM HOUSEHOLD_EXCEPTIONS WHERE dedup_key = ?;",
                    (dedup_key,),
                ).fetchone()
                created_now = False
                if existing is None:
                    exc_id = f"exc-{uuid4()}"
                    created_now = True
                    conn.execute(
                        """
                        INSERT INTO HOUSEHOLD_EXCEPTIONS (
                            id, dedup_key, category, code, severity,
                            session_id, entity_id, step_id, reason,
                            evidence_json, recommended_action, status, parent_notified,
                            detected_at_utc, updated_at_utc, resolved_at_utc,
                            resolved_by, resolution_note
                        ) VALUES (
                            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, NULL, NULL, NULL
                        );
                        """,
                        (
                            exc_id,
                            dedup_key,
                            category,
                            code,
                            severity,
                            session_id,
                            entity_id,
                            step_id,
                            reason,
                            json.dumps(dict(evidence), sort_keys=True),
                            recommended_action,
                            1 if parent_notified else 0,
                            now_iso,
                            now_iso,
                        ),
                    )
                else:
                    exc_id = str(existing[0])
                    if str(existing[1]) == "RESOLVED":
                        created_now = True
                    conn.execute(
                        """
                        UPDATE HOUSEHOLD_EXCEPTIONS
                        SET severity = ?,
                            reason = ?,
                            evidence_json = ?,
                            recommended_action = ?,
                            status = CASE
                                WHEN status = 'DISMISSED' THEN 'DISMISSED'
                                ELSE 'OPEN'
                            END,
                            parent_notified = CASE
                                WHEN parent_notified = 1 OR ? = 1 THEN 1 ELSE 0
                            END,
                            updated_at_utc = ?,
                            resolved_at_utc = CASE
                                WHEN status = 'DISMISSED' THEN resolved_at_utc ELSE NULL
                            END
                        WHERE id = ?;
                        """,
                        (
                            severity,
                            reason,
                            json.dumps(dict(evidence), sort_keys=True),
                            recommended_action,
                            1 if parent_notified else 0,
                            now_iso,
                            exc_id,
                        ),
                    )
                row = conn.execute(
                    """
                    SELECT id, dedup_key, category, code, severity,
                           session_id, entity_id, step_id, reason, evidence_json,
                           recommended_action, status, parent_notified, detected_at_utc,
                           updated_at_utc, resolved_at_utc, resolved_by, resolution_note
                    FROM HOUSEHOLD_EXCEPTIONS WHERE id = ?;
                    """,
                    (exc_id,),
                ).fetchone()
                conn.commit()
            finally:
                conn.close()
        assert row is not None
        return self._row_to_exception(row), created_now

    def resolve_exception_by_dedup_key(
        self,
        *,
        dedup_key: str,
        resolved_by: str = "SYSTEM",
        resolution_note: str = "Condition cleared",
    ) -> HouseholdExceptionRecord | None:
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    "SELECT id, status FROM HOUSEHOLD_EXCEPTIONS WHERE dedup_key = ?;",
                    (dedup_key,),
                ).fetchone()
                if row is None or str(row[1]) in ("RESOLVED", "DISMISSED"):
                    conn.commit()
                    return None
                exc_id = str(row[0])
                conn.execute(
                    """
                    UPDATE HOUSEHOLD_EXCEPTIONS
                    SET status = 'RESOLVED',
                        updated_at_utc = ?,
                        resolved_at_utc = ?,
                        resolved_by = ?,
                        resolution_note = ?
                    WHERE id = ?;
                    """,
                    (now_iso, now_iso, resolved_by, resolution_note, exc_id),
                )
                updated = conn.execute(
                    """
                    SELECT id, dedup_key, category, code, severity,
                           session_id, entity_id, step_id, reason, evidence_json,
                           recommended_action, status, parent_notified, detected_at_utc,
                           updated_at_utc, resolved_at_utc, resolved_by, resolution_note
                    FROM HOUSEHOLD_EXCEPTIONS WHERE id = ?;
                    """,
                    (exc_id,),
                ).fetchone()
                conn.commit()
            finally:
                conn.close()
        return self._row_to_exception(updated) if updated is not None else None

    def decide_exception(
        self,
        *,
        exception_id: str,
        decision: Literal["ACKNOWLEDGED", "RESOLVED", "DISMISSED"],
        actor_id: str,
        actor_role: Role,
        note: str | None = None,
    ) -> HouseholdExceptionRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        resolved_ts = now_iso if decision in ("RESOLVED", "DISMISSED") else None
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    "SELECT status FROM HOUSEHOLD_EXCEPTIONS WHERE id = ?;",
                    (exception_id,),
                ).fetchone()
                if cur is None:
                    raise PersistenceError(
                        f"Exception '{exception_id}' not found.",
                        error_code="EXCEPTION_NOT_FOUND",
                    )
                prev_status = str(cur[0])
                conn.execute(
                    """
                    UPDATE HOUSEHOLD_EXCEPTIONS
                    SET status = ?,
                        updated_at_utc = ?,
                        resolved_at_utc = COALESCE(?, resolved_at_utc),
                        resolved_by = ?,
                        resolution_note = ?
                    WHERE id = ?;
                    """,
                    (decision, now_iso, resolved_ts, actor_id, note, exception_id),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, NULL, ?, ?, ?, '127.0.0.1', 'EXCEPTION_DECISION', ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        actor_id,
                        actor_role.value,
                        exception_id,
                        json.dumps({"status": prev_status}, sort_keys=True),
                        json.dumps({"status": decision, "note": note}, sort_keys=True),
                    ),
                )
                row = conn.execute(
                    """
                    SELECT id, dedup_key, category, code, severity,
                           session_id, entity_id, step_id, reason, evidence_json,
                           recommended_action, status, parent_notified, detected_at_utc,
                           updated_at_utc, resolved_at_utc, resolved_by, resolution_note
                    FROM HOUSEHOLD_EXCEPTIONS WHERE id = ?;
                    """,
                    (exception_id,),
                ).fetchone()
                conn.commit()
            finally:
                conn.close()
        assert row is not None
        return self._row_to_exception(row)

    def list_exceptions(
        self,
        *,
        include_resolved: bool = True,
        limit: int = 100,
    ) -> list[HouseholdExceptionRecord]:
        conn = self._open_conn(readonly=True)
        try:
            where = "" if include_resolved else "WHERE status IN ('OPEN', 'ACKNOWLEDGED')"
            rows = conn.execute(
                f"""
                SELECT id, dedup_key, category, code, severity,
                       session_id, entity_id, step_id, reason, evidence_json,
                       recommended_action, status, parent_notified, detected_at_utc,
                       updated_at_utc, resolved_at_utc, resolved_by, resolution_note
                FROM HOUSEHOLD_EXCEPTIONS
                {where}
                ORDER BY updated_at_utc DESC, rowid DESC
                LIMIT ?;
                """,
                (max(1, min(300, limit)),),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_exception(r) for r in rows]

    def record_action_idempotent(
        self,
        *,
        idempotency_key: str,
        action_type: OrchestratedActionType,
        trigger_condition: str,
        supporting_evidence: Mapping[str, Any],
        authorization_policy: str,
        session_id: str | None,
        step_id: str | None = None,
        exception_id: str | None = None,
        status: OrchestratedActionStatus = "EXECUTED",
        failure_reason: str | None = None,
        decided_by: str | None = "SYSTEM",
        audit_actor_role: Literal["SYSTEM", "ADMIN_PARENT", "CAREGIVER"] = "SYSTEM",
    ) -> tuple[OrchestratedActionRecord, bool]:
        """Record an orchestrated action exactly once per ``idempotency_key``."""
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute(
                    """
                    SELECT id, idempotency_key, action_type, trigger_condition,
                           supporting_evidence_json, authorization_policy, session_id,
                           step_id, exception_id, status, failure_reason,
                           created_at_utc, executed_at_utc, decided_by
                    FROM ORCHESTRATED_ACTIONS WHERE idempotency_key = ?;
                    """,
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    conn.commit()
                    return self._row_to_action(existing), False

                action_id = f"act-{uuid4()}"
                executed_iso = now_iso if status == "EXECUTED" else None
                conn.execute(
                    """
                    INSERT INTO ORCHESTRATED_ACTIONS (
                        id, idempotency_key, action_type, trigger_condition,
                        supporting_evidence_json, authorization_policy, session_id,
                        step_id, exception_id, status, failure_reason,
                        created_at_utc, executed_at_utc, decided_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        action_id,
                        idempotency_key,
                        action_type,
                        trigger_condition,
                        json.dumps(dict(supporting_evidence), sort_keys=True),
                        authorization_policy,
                        session_id,
                        step_id,
                        exception_id,
                        status,
                        failure_reason,
                        now_iso,
                        executed_iso,
                        decided_by,
                    ),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, '127.0.0.1', ?, ?, '{}', ?, ?);
                    """,
                    (
                        f"evt-{uuid4()}",
                        f"orch:{idempotency_key}",
                        now_iso,
                        decided_by or "SYSTEM",
                        audit_actor_role,
                        f"ORCHESTRATED_{action_type}",
                        session_id or "household",
                        json.dumps(
                            {
                                "action_id": action_id,
                                "status": status,
                                "trigger_condition": trigger_condition,
                            },
                            sort_keys=True,
                        ),
                        "OK" if status != "FAILED" else "FAILED",
                    ),
                )
                row = conn.execute(
                    """
                    SELECT id, idempotency_key, action_type, trigger_condition,
                           supporting_evidence_json, authorization_policy, session_id,
                           step_id, exception_id, status, failure_reason,
                           created_at_utc, executed_at_utc, decided_by
                    FROM ORCHESTRATED_ACTIONS WHERE id = ?;
                    """,
                    (action_id,),
                ).fetchone()
                conn.commit()
            finally:
                conn.close()
        assert row is not None
        return self._row_to_action(row), True

    def update_action_status(
        self,
        *,
        action_id: str,
        status: OrchestratedActionStatus,
        decided_by: str,
        actor_role: Role,
        failure_reason: str | None = None,
    ) -> OrchestratedActionRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    "SELECT action_type, status, session_id "
                    "FROM ORCHESTRATED_ACTIONS WHERE id = ?;",
                    (action_id,),
                ).fetchone()
                if cur is None:
                    raise PersistenceError(
                        f"Orchestrated action '{action_id}' not found.",
                        error_code="ACTION_NOT_FOUND",
                    )
                prev_status = str(cur[1])
                exec_ts = now_iso if status == "EXECUTED" else None
                conn.execute(
                    """
                    UPDATE ORCHESTRATED_ACTIONS
                    SET status = ?,
                        failure_reason = ?,
                        executed_at_utc = COALESCE(?, executed_at_utc),
                        decided_by = ?
                    WHERE id = ?;
                    """,
                    (status, failure_reason, exec_ts, decided_by, action_id),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, NULL, ?, ?, ?, '127.0.0.1', ?, ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        decided_by,
                        actor_role.value,
                        f"ORCHESTRATED_{cur[0]}_DECISION",
                        str(cur[2] or action_id),
                        json.dumps({"status": prev_status}, sort_keys=True),
                        json.dumps({"status": status}, sort_keys=True),
                    ),
                )
                row = conn.execute(
                    """
                    SELECT id, idempotency_key, action_type, trigger_condition,
                           supporting_evidence_json, authorization_policy, session_id,
                           step_id, exception_id, status, failure_reason,
                           created_at_utc, executed_at_utc, decided_by
                    FROM ORCHESTRATED_ACTIONS WHERE id = ?;
                    """,
                    (action_id,),
                ).fetchone()
                conn.commit()
            finally:
                conn.close()
        assert row is not None
        return self._row_to_action(row)

    def list_actions(self, *, limit: int = 60) -> list[OrchestratedActionRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, idempotency_key, action_type, trigger_condition,
                       supporting_evidence_json, authorization_policy, session_id,
                       step_id, exception_id, status, failure_reason,
                       created_at_utc, executed_at_utc, decided_by
                FROM ORCHESTRATED_ACTIONS
                ORDER BY created_at_utc DESC, rowid DESC
                LIMIT ?;
                """,
                (max(1, min(300, limit)),),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_action(r) for r in rows]

    def check_step_completion_allowed(
        self,
        *,
        session_repo: SessionRepository,
        session_id: str,
        step_id: str,
        emergency_active: bool = False,
    ) -> tuple[bool, str | None]:
        """Synchronously enforce arrival confirmation policy & step prerequisites."""
        if emergency_active:
            return False, "Blocked while emergency response is active."
        session = session_repo.get_session(session_id)
        if session is None:
            return True, None
        policy = self.get_policy()
        rules = self.list_step_rules(session.routine_id)
        rule = rules.get(step_id)
        req_parent = bool(
            (
                rule is not None
                and (rule.requires_parent_confirmation or rule.condition_type == "PARENT_CONFIRMED")
            )
            or policy.require_parent_confirm_for_routine
        )
        if req_parent and session.arrival_status != ArrivalStatus.PARENT_CONFIRMED:
            return (
                False,
                "Waiting for parent arrival confirmation before activating or advancing task.",
            )
        if rule is not None and rule.depends_on_step_id is not None:
            states = {s.step_id: s for s in session_repo.get_session_step_states(session_id)}
            prereq_state = states.get(rule.depends_on_step_id)
            if (
                prereq_state is None
                or prereq_state.verification_status == VerificationStatus.UNVERIFIED
            ):
                steps = {s.id: s for s in session_repo.get_routine_steps(session.routine_id)}
                prereq = steps.get(rule.depends_on_step_id)
                prereq_title = prereq.title if prereq is not None else rule.depends_on_step_id
                return False, f"Prerequisite task not yet satisfied: {prereq_title}."
        return True, None
