"""Orchestrator models and exceptions for Phase 4 MVP arrival FSM."""

from __future__ import annotations

from dataclasses import dataclass

from homeguard.domain.enums import ArrivalStatus, FsmState
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.session_repository import (
    SessionRecord,
    SessionStepStateRecord,
    TaskStepRecord,
)


class ArrivalControllerError(Exception):
    """Base error raised by the Phase 4 MVP arrival orchestrator."""


class ParentAuthorizationError(ArrivalControllerError):
    """Raised when a non-parent or unauthenticated actor tries to set PARENT_CONFIRMED."""


class DegradedRecoveryHaltedError(PersistenceError):
    """Raised when routine/session actions are blocked in DEGRADED_RECOVERY_MODE."""

    def __init__(self, reason_code: str = "DEGRADED_RECOVERY_MODE") -> None:
        super().__init__(
            "Routine and arrival execution halted in DEGRADED_RECOVERY_MODE",
            error_code=reason_code,
        )


@dataclass(frozen=True, slots=True)
class ArrivalHandlingResult:
    """Outcome of handling a canonical DoorEvent in ArrivalController."""

    session: SessionRecord | None
    created: bool
    eligible: bool
    reason: str
    fsm_state: FsmState
    arrival_status: ArrivalStatus | None
    identity_verified: bool
    current_step: TaskStepRecord | None = None
    current_prompt: str | None = None


@dataclass(frozen=True, slots=True)
class SessionStatusView:
    """Snapshot of the current (or latest) arrival session, FSM state, and tasks."""

    fsm_state: FsmState
    arrival_status: ArrivalStatus | None
    identity_verified: bool
    degraded_mode: bool
    degraded_error_code: str | None
    session: SessionRecord | None
    current_step: TaskStepRecord | None
    current_prompt: str | None
    completed_steps: tuple[SessionStepStateRecord, ...]
    total_steps: int
    routine_steps: tuple[TaskStepRecord, ...] = ()
    routine_state: str = "idle"
