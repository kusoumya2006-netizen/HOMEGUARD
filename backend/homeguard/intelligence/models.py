"""Domain models for HOMEGUARD's contextual intelligence, correlation, and action engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from homeguard.domain.enums import ArrivalStatus, FsmState, VerificationStatus
from homeguard.persistence.door_repository import DoorEventRecord
from homeguard.persistence.intelligence_repository import (
    HouseholdExceptionRecord,
    HouseholdPolicyRecord,
    IntelligenceDecisionRecord,
    OrchestratedActionRecord,
    TaskStepRuleRecord,
)
from homeguard.persistence.reminder_repository import ReminderJobRecord
from homeguard.persistence.session_repository import (
    SessionRecord,
    SessionStepStateRecord,
    TaskStepRecord,
)


@dataclass(frozen=True, slots=True)
class SignalConflict:
    """Identified cross-device or cross-workflow contradiction."""

    code: str
    severity: str
    summary: str
    explanation: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CorrelatedHouseholdSignals:
    """Unified multi-signal correlation context for the active household moment."""

    correlation_key: str
    active_session_id: str | None
    summary: str
    explanation: str
    conflicts: tuple[SignalConflict, ...]
    associated_signals: dict[str, Any]
    duplicate_or_replay_count: int = 0
    offline_event_detected: bool = False
    late_confirmation_detected: bool = False


@dataclass(frozen=True, slots=True)
class RoutineStepDependencyView:
    """Runtime status of a single routine step including dependency blockage & overdue checks."""

    step_id: str
    step_order: int
    title: str
    verification_mode: VerificationStatus
    completed: bool
    verification_status: VerificationStatus | None
    blocked: bool
    blocked_reason: str | None
    depends_on_step_id: str | None
    requires_parent_confirmation: bool
    overdue: bool
    overdue_seconds: int
    reminder_attempts: int
    max_reminders: int
    completed_at_utc: str | None = None


@dataclass(frozen=True, slots=True)
class HouseholdSignalInput:
    """Consolidated point-in-time read of all backend subsystems for contextual evaluation."""

    now_utc: datetime
    policy: HouseholdPolicyRecord
    active_session: SessionRecord | None
    latest_session: SessionRecord | None
    routine_steps: tuple[TaskStepRecord, ...]
    step_rules: dict[str, TaskStepRuleRecord]
    step_states: tuple[SessionStepStateRecord, ...]
    reminders: tuple[ReminderJobRecord, ...]
    latest_door_event: DoorEventRecord | None
    recent_door_events: tuple[DoorEventRecord, ...]
    door_telemetry: dict[str, Any] | None
    ha_connected: bool
    ha_configured: bool
    ha_mode: str
    emergency_active: bool
    help_active: bool
    help_escalated: bool
    database_ready: bool
    degraded_mode: bool
    fsm_state: FsmState
    arrival_status: ArrivalStatus | None
    last_event_processing_error: str | None = None
    late_confirmation_attempt: bool = False


@dataclass(frozen=True, slots=True)
class ContextEvaluationSummary:
    """Complete contextual household intelligence state exposed via API and SSE."""

    evaluated_at_utc: str
    correlation: CorrelatedHouseholdSignals
    policy: HouseholdPolicyRecord
    open_exceptions: tuple[HouseholdExceptionRecord, ...]
    recent_exceptions: tuple[HouseholdExceptionRecord, ...]
    recent_actions: tuple[OrchestratedActionRecord, ...]
    pending_interventions: tuple[OrchestratedActionRecord, ...]
    recent_decisions: tuple[IntelligenceDecisionRecord, ...]
    step_statuses: tuple[RoutineStepDependencyView, ...]
    routine_blocked: bool
    routine_block_reason: str | None
    attention_required: bool
    parent_action_summary: str | None
