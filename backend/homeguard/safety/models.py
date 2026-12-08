"""Safety domain models, exceptions, and static audio prompt abstractions (Phase 5 MVP)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

from homeguard.domain.enums import FsmState

SUPPORTED_EMERGENCY_PREEMPTION_STATES: tuple[FsmState, ...] = (
    FsmState.IDLE,
    FsmState.ARRIVAL_CONFIRMATION,
    FsmState.SESSION_ACTIVE,
    FsmState.TASK_PROMPTING,
    FsmState.AWAITING_COMPLETION,
    FsmState.REMINDER_COOLDOWN,
    FsmState.HELP_INTERRUPT,
    FsmState.STEP_RESOLVED,
    FsmState.STEP_CANNOT_COMPLETE,
    FsmState.ESCALATED_UNVERIFIED,
    FsmState.ESCALATED_HELP,
    FsmState.PARENT_PAUSED,
    FsmState.SESSION_COMPLETE,
    FsmState.DEGRADED_RECOVERY_MODE,
)

UNSUPPORTED_MVP_STATES: tuple[FsmState, ...] = ()


class SafetyError(Exception):
    """Base error for Phase 5 Help and Emergency safety orchestration."""


class SafetyAuthorizationError(SafetyError):
    """Raised when an unauthorized role attempts emergency ack or clearance."""


class SafetyTransitionError(SafetyError):
    """Raised when a Help or Emergency state transition is invalid for current FSM state."""


@dataclass(frozen=True, slots=True)
class StaticPromptResponse:
    """Deterministic pre-cached / static prompt response (no hardware audio dependency)."""

    clip_id: str
    message: str
    degraded: bool
    playback_mode: Literal["STATIC_PRECACHED", "DEGRADED_FALLBACK"]


HELP_RESPONSE_DEFAULT = StaticPromptResponse(
    clip_id="help_paused_v1",
    message="Tasks are paused. Take your time or tell me when you are ready to continue.",
    degraded=False,
    playback_mode="STATIC_PRECACHED",
)

DEGRADED_HELP_RESPONSE = StaticPromptResponse(
    clip_id="help_degraded_v1",
    message=(
        "Storage is offline right now, so tasks are paused. "
        "Press and hold the button if you need urgent help, or check your parent card."
    ),
    degraded=True,
    playback_mode="DEGRADED_FALLBACK",
)

EMERGENCY_RESPONSE_DEFAULT = StaticPromptResponse(
    clip_id="emergency_active_v1",
    message=(
        "Stop tasks right now. Stay calm, move to a safe spot, "
        "and check your emergency card or wait for your parent."
    ),
    degraded=False,
    playback_mode="STATIC_PRECACHED",
)


@runtime_checkable
class StaticPromptPlayerPort(Protocol):
    """Minimal pre-cached script/prompt playback port for Phase 5 before Phase 6 speech."""

    def play_static(self, prompt: StaticPromptResponse) -> None:
        """Deliver a deterministic pre-cached safety prompt."""
        ...


class InMemoryStaticPromptPlayer:
    """Thread-safe/testable in-memory prompt player recording delivered safety prompts."""

    def __init__(self) -> None:
        self._played: list[StaticPromptResponse] = []

    @property
    def played_prompts(self) -> tuple[StaticPromptResponse, ...]:
        return tuple(self._played)

    @property
    def latest_prompt(self) -> StaticPromptResponse | None:
        return self._played[-1] if self._played else None

    def play_static(self, prompt: StaticPromptResponse) -> None:
        self._played.append(prompt)


@dataclass(frozen=True, slots=True)
class HelpRequestResult:
    """Outcome of requesting Help during an active routine or degraded storage state."""

    session_id: str | None
    fsm_state: FsmState
    durable: bool
    degraded: bool
    routine_paused: bool
    reminders_auto_resumed: bool
    prompt: StaticPromptResponse
    faq_answer: str | None = None


@dataclass(frozen=True, slots=True)
class EmergencyStateSnapshot:
    """Current RAM + durability status of EMERGENCY_ACTIVE."""

    active: bool
    fsm_state: FsmState
    preempted_from_state: FsmState | None
    session_id: str | None
    alarm_silenced: bool
    acknowledged_by: str | None
    acknowledged_at_utc: datetime | None
    storage_unavailable: bool
    durable_persisted: bool
    alert_id: str | None
    triggered_at_utc: datetime | None
    trigger_source: str | None
    physical_hold_duration_ms: float | None
    response_prompt: StaticPromptResponse | None


@dataclass(frozen=True, slots=True)
class SafetyStateView:
    """Combined Help and Emergency state snapshot exposed by SafetyCoordinator."""

    fsm_state: FsmState
    emergency: EmergencyStateSnapshot
    help_active: bool
    help_escalated: bool
    degraded_mode: bool
    storage_unavailable: bool
    last_prompt: StaticPromptResponse | None
    supported_emergency_preemption_states: tuple[FsmState, ...]
    unsupported_mvp_states: tuple[FsmState, ...]
