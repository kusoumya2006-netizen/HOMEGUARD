"""Arrival confirmation FSM controller and routine execution coordinator (Phase 4 MVP)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from homeguard.adapters.button.models import ButtonAction, ButtonEvent
from homeguard.adapters.button.ports import ButtonInputPort
from homeguard.adapters.door.models import AdapterHealthState, DoorEvent, DoorEventType
from homeguard.adapters.door.ports import DoorAdapterPort
from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import CaregiverPolicySettings
from homeguard.domain.enums import ArrivalStatus, FsmState, Role
from homeguard.orchestrator.models import (
    ArrivalHandlingResult,
    DegradedRecoveryHaltedError,
    ParentAuthorizationError,
    SessionStatusView,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.session_repository import (
    InvalidSessionTransitionError,
    SessionRecord,
    SessionRepository,
    StepOutcomePersistResult,
    TaskStepRecord,
)
from homeguard.tasks.runner import DeterministicRoutineRunner
from homeguard.tasks.verification import (
    PhysicalSensorEvent,
    StepEvaluationResult,
    evaluate_step_completion,
)

if TYPE_CHECKING:
    from homeguard.api.health import RuntimeStatus
    from homeguard.safety.coordinator import SafetyCoordinator
    from homeguard.safety.models import StaticPromptPlayerPort

from homeguard.safety.models import StaticPromptResponse

logger = logging.getLogger(__name__)


def is_identity_verified_for_status(status: ArrivalStatus | None) -> bool:
    """Only explicit PARENT_CONFIRMED verifies identity; child confirmation never does."""
    return status == ArrivalStatus.PARENT_CONFIRMED


class ArrivalController:
    """Deterministic arrival confirmation FSM + basic routine coordinator."""

    def __init__(
        self,
        *,
        repository: SessionRepository,
        routine_runner: DeterministicRoutineRunner | None = None,
        runtime_status: RuntimeStatus | None = None,
        prompt_player: StaticPromptPlayerPort | None = None,
        default_child_id: str = "child-demo-1",
        default_routine_id: str = "routine-demo-arrival",
        caregiver_policy: CaregiverPolicySettings | None = None,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
        enforce_sensor_freshness: bool = False,
        max_sensor_age_seconds: float = 300.0,
    ) -> None:
        self._repository = repository
        self._runtime_status = runtime_status
        self._prompt_player = prompt_player
        self._default_child_id = default_child_id
        self._default_routine_id = default_routine_id
        self._caregiver_policy = caregiver_policy or CaregiverPolicySettings()
        self._utc_now_fn = utc_now_fn
        self._enforce_sensor_freshness = enforce_sensor_freshness
        self._max_sensor_age_seconds = max_sensor_age_seconds

        self._degraded_mode = False
        self._degraded_error_code: str | None = None
        self._parent_home_override = False
        self._in_arrival_window = True
        self._lock = asyncio.Lock()

        self._door_adapter: DoorAdapterPort | None = None
        self._door_unsub: Callable[[], None] | None = None
        self._button_unsub: Callable[[], None] | None = None
        self._safety_coordinator: SafetyCoordinator | None = None
        self._ram_session_id: str | None = None
        self._ram_fsm_state: FsmState = FsmState.IDLE
        self._step_block_checker: Callable[[str, str], tuple[bool, str | None]] | None = None

        self._runner = routine_runner or DeterministicRoutineRunner(
            repository,
            on_db_failure=self._enter_degraded_recovery_mode,
            utc_now_fn=utc_now_fn,
        )

    def attach_step_block_checker(
        self,
        checker: Callable[[str, str], tuple[bool, str | None]] | None,
    ) -> None:
        """Bind policy/dependency step-completion checker to controller & runner."""
        self._step_block_checker = checker
        self._runner.attach_step_block_checker(checker)

    @property
    def is_degraded(self) -> bool:
        return self._degraded_mode

    @property
    def degraded_error_code(self) -> str | None:
        return self._degraded_error_code

    @property
    def parent_home_override(self) -> bool:
        return self._parent_home_override

    def set_parent_home_override(self, active: bool) -> None:
        """Enable or disable the parent-home suppression flag."""
        self._parent_home_override = active

    def set_arrival_window_open(self, is_open: bool) -> None:
        """Configure whether arrivals are currently within an eligible window."""
        self._in_arrival_window = is_open

    async def _on_door_event(self, event: DoorEvent) -> None:
        await self.handle_door_event(event)

    def attach_door_adapter(self, adapter: DoorAdapterPort) -> Callable[[], None]:
        """Subscribe to canonical DoorEvents from a DoorAdapterPort (e.g. SimulatorAdapter)."""
        if self._door_unsub is not None:
            self._door_unsub()
        self._door_adapter = adapter
        self._door_unsub = adapter.subscribe_events(self._on_door_event)
        return self._door_unsub

    def attach_button_adapter(self, adapter: ButtonInputPort) -> Callable[[], None]:
        """Subscribe to ButtonInputPort TAP_CONFIRM events during ARRIVAL_CONFIRMATION."""
        if self._button_unsub is not None:
            self._button_unsub()
        self._button_unsub = adapter.subscribe(self.handle_button_event)
        return self._button_unsub

    def attach_safety_coordinator(self, coordinator: SafetyCoordinator) -> None:
        """Bind SafetyCoordinator for Help/Emergency button routing and preemption."""
        self._safety_coordinator = coordinator

    def get_safety_context(self) -> tuple[str | None, FsmState, bool]:
        """Return RAM-only ``(session_id, fsm_state, degraded_mode)`` without DB I/O."""
        return (self._ram_session_id, self._ram_fsm_state, self._degraded_mode)

    def update_ram_fsm_state(self, session_id: str | None, fsm_state: FsmState) -> None:
        """Update in-memory FSM mirror after durable Help/Emergency transitions."""
        self._ram_session_id = session_id
        self._ram_fsm_state = fsm_state

    def on_emergency_cleared(self) -> None:
        """Reset RAM session state and cooldown after durable AUDIT_LOGS clearance."""
        self._ram_session_id = None
        self._ram_fsm_state = FsmState.IDLE
        self._sync_door_active_session(
            str(getattr(self._door_adapter, "default_door_id", "front_door")),
            False,
        )

    def sync_persisted_session_state(
        self,
        *,
        session_id: str,
        fsm_state: FsmState,
        ended: bool = False,
    ) -> None:
        """Synchronize RAM session state and door cooldown after parent API updates."""
        door_id = str(getattr(self._door_adapter, "default_door_id", "front_door"))
        if ended or fsm_state in (FsmState.SESSION_COMPLETE, FsmState.IDLE):
            self._ram_session_id = None
            self._ram_fsm_state = FsmState.IDLE
            self._sync_door_active_session(door_id, False)
            return
        self._ram_session_id = session_id
        self._ram_fsm_state = fsm_state
        self._sync_door_active_session(door_id, True)

    def detach_adapters(self) -> None:
        """Unsubscribe from any attached door or button adapters."""
        if self._door_unsub is not None:
            self._door_unsub()
            self._door_unsub = None
        if self._button_unsub is not None:
            self._button_unsub()
            self._button_unsub = None
        self._door_adapter = None

    def initialize(self) -> None:
        """Seed demo routine & rehydrate persisted session/safety state from SQLCipher."""
        try:
            self._runner.seed_default_routine()
            if self._safety_coordinator is not None:
                self._safety_coordinator.rehydrate_from_persistence()
            now_utc = self._utc_now_fn()
            self._repository.expire_prior_day_sessions(now_utc=now_utc)
            active = self._repository.get_active_session(now_utc=now_utc)
            if active is not None:
                self._ram_session_id = active.id
                if (
                    self._safety_coordinator is not None
                    and self._safety_coordinator.is_emergency_active
                ):
                    self._ram_fsm_state = FsmState.EMERGENCY_ACTIVE
                else:
                    self._ram_fsm_state = active.fsm_state
                if self._door_adapter is not None:
                    self._sync_door_active_session(
                        str(getattr(self._door_adapter, "default_door_id", "front_door")),
                        True,
                    )
            elif (
                self._safety_coordinator is not None
                and self._safety_coordinator.is_emergency_active
            ):
                self._ram_session_id = None
                self._ram_fsm_state = FsmState.EMERGENCY_ACTIVE
        except PersistenceError as exc:
            self._enter_degraded_recovery_mode(exc)
            raise

    def mark_degraded_mode(self, exc: PersistenceError) -> None:
        """Transition controller into DEGRADED_RECOVERY_MODE on storage failure."""
        self._enter_degraded_recovery_mode(exc)

    def _enter_degraded_recovery_mode(self, exc: PersistenceError) -> None:
        was_degraded = self._degraded_mode
        err_code = exc.error_code or "DB_UNAVAILABLE"
        self._degraded_mode = True
        self._degraded_error_code = err_code
        emergency_active = (
            self._safety_coordinator is not None and self._safety_coordinator.is_emergency_active
        )
        if self._safety_coordinator is not None:
            self._safety_coordinator.mark_storage_unavailable()
        if not emergency_active:
            self._ram_fsm_state = FsmState.DEGRADED_RECOVERY_MODE
        if self._runtime_status is not None:
            self._runtime_status.database_ready = False
            self._runtime_status.ready = False
            self._runtime_status.database_status = "degraded"
            self._runtime_status.recovery_error_code = err_code
        if not was_degraded:
            log_diagnostic(
                logger,
                logging.ERROR,
                "session_state_changed",
                fields={
                    "fsm_state": (
                        FsmState.EMERGENCY_ACTIVE.value
                        if emergency_active
                        else FsmState.DEGRADED_RECOVERY_MODE.value
                    ),
                    "outcome": "failed",
                    "error_code": err_code,
                },
            )

    def _assert_not_degraded(self) -> None:
        if self._degraded_mode:
            raise DegradedRecoveryHaltedError(
                self._degraded_error_code or "DEGRADED_RECOVERY_MODE"
            )

    def _assert_not_emergency(self) -> None:
        if self._safety_coordinator is not None and self._safety_coordinator.is_emergency_active:
            raise InvalidSessionTransitionError(
                "Operation blocked while EMERGENCY_ACTIVE is locked"
            )

    def _sync_door_active_session(self, door_id: str, active: bool) -> None:
        cooldown = getattr(self._door_adapter, "cooldown", None)
        if cooldown is not None and hasattr(cooldown, "set_active_session"):
            cooldown.set_active_session(door_id, active)

    def _emit_static_prompt(self, clip_id: str, message: str) -> None:
        if self._prompt_player is not None:
            self._prompt_player.play_static(
                StaticPromptResponse(
                    clip_id=clip_id,
                    message=message,
                    degraded=False,
                    playback_mode="STATIC_PRECACHED",
                )
            )

    async def handle_button_event(self, event: ButtonEvent) -> None:
        """Route physical button actions: 3s emergency, help tap, or check-in confirm."""
        if event.action == ButtonAction.LONG_PRESS_EMERGENCY:
            if self._safety_coordinator is not None:
                await self._safety_coordinator.trigger_emergency(
                    trigger_source=ButtonAction.LONG_PRESS_EMERGENCY.value,
                    physical_hold_duration_ms=event.physical_hold_duration_ms,
                    origin_key=event.event_id,
                )
            return

        if event.action == ButtonAction.TAP_HELP:
            if self._safety_coordinator is not None and (
                self._degraded_mode
                or self._ram_fsm_state in (FsmState.SESSION_ACTIVE, FsmState.HELP_INTERRUPT)
            ):
                await self._safety_coordinator.request_help(
                    reason="button_tap_help",
                    origin_key=event.event_id,
                )
            return

        async with self._lock:
            if self._degraded_mode:
                return
            if (
                self._safety_coordinator is not None
                and self._safety_coordinator.is_emergency_active
            ):
                return
            try:
                active = self._repository.get_active_session(now_utc=self._utc_now_fn())
            except PersistenceError as exc:
                self._enter_degraded_recovery_mode(exc)
                raise
            if active is None or active.fsm_state != FsmState.ARRIVAL_CONFIRMATION:
                return
        await self.confirm_arrival_by_child(
            session_id=active.id,
            confirmation_source="CHECKIN_BUTTON",
            origin_key=event.event_id,
        )

    async def handle_door_event(self, event: DoorEvent) -> ArrivalHandlingResult:
        """Process a canonical DoorEvent and create an arrival session when eligible."""
        async with self._lock:
            if (
                self._safety_coordinator is not None
                and self._safety_coordinator.is_emergency_active
            ):
                return ArrivalHandlingResult(
                    session=None,
                    created=False,
                    eligible=False,
                    reason="emergency_active",
                    fsm_state=FsmState.EMERGENCY_ACTIVE,
                    arrival_status=None,
                    identity_verified=False,
                )
            if self._degraded_mode:
                return ArrivalHandlingResult(
                    session=None,
                    created=False,
                    eligible=False,
                    reason="degraded_recovery_mode",
                    fsm_state=FsmState.DEGRADED_RECOVERY_MODE,
                    arrival_status=None,
                    identity_verified=False,
                )

            if event.event_type != DoorEventType.DOOR_OPENED:
                current_status = await self._read_status_unlocked()
                return ArrivalHandlingResult(
                    session=current_status.session,
                    created=False,
                    eligible=False,
                    reason=f"ignored_event_type:{event.event_type.value}",
                    fsm_state=current_status.fsm_state,
                    arrival_status=current_status.arrival_status,
                    identity_verified=current_status.identity_verified,
                    current_step=current_status.current_step,
                    current_prompt=current_status.current_prompt,
                )

            if self._parent_home_override or not self._in_arrival_window:
                current_status = await self._read_status_unlocked()
                return ArrivalHandlingResult(
                    session=current_status.session,
                    created=False,
                    eligible=False,
                    reason=(
                        "parent_home_override_active"
                        if self._parent_home_override
                        else "outside_arrival_window"
                    ),
                    fsm_state=current_status.fsm_state,
                    arrival_status=current_status.arrival_status,
                    identity_verified=current_status.identity_verified,
                    current_step=current_status.current_step,
                    current_prompt=current_status.current_prompt,
                )

            session_id = f"sess-{uuid4()}"
            try:
                self._runner.seed_default_routine()
                now_utc = self._utc_now_fn()
                selected_routine_id = self._repository.select_routine_for_date(
                    default_routine_id=self._default_routine_id,
                    now_utc=now_utc,
                )
                result = self._repository.create_arrival_session(
                    session_id=session_id,
                    child_id=self._default_child_id,
                    routine_id=selected_routine_id,
                    door_event=event,
                    started_at_utc=now_utc,
                )
            except PersistenceError as exc:
                self._enter_degraded_recovery_mode(exc)
                raise

            if result.created and result.session is not None:
                self._ram_session_id = result.session.id
                self._ram_fsm_state = result.session.fsm_state
                if self._safety_coordinator is not None:
                    self._safety_coordinator.clear_help_flags_on_session_end()
                self._sync_door_active_session(event.door_id, True)
                self._emit_static_prompt(
                    "arrival_greeting_v1",
                    "Hi! Welcome home. Please confirm when you are ready to start.",
                )
                log_diagnostic(
                    logger,
                    logging.INFO,
                    "session_state_changed",
                    fields={
                        "session_id": result.session.id,
                        "arrival_status": result.session.arrival_status.value,
                        "fsm_state": result.session.fsm_state.value,
                        "outcome": "succeeded",
                    },
                )

            resolved_fsm = (
                result.session.fsm_state if result.session is not None else FsmState.IDLE
            )
            resolved_arrival = (
                result.session.arrival_status if result.session is not None else None
            )
            return ArrivalHandlingResult(
                session=result.session,
                created=result.created,
                eligible=result.eligible,
                reason=result.reason,
                fsm_state=resolved_fsm,
                arrival_status=resolved_arrival,
                identity_verified=is_identity_verified_for_status(resolved_arrival),
            )

    async def confirm_arrival_by_child(
        self,
        *,
        session_id: str | None = None,
        confirmation_source: str = "VOICE_AFFIRMATION",
        origin_key: str | None = None,
    ) -> tuple[SessionRecord, TaskStepRecord | None]:
        """Establish CHILD_SELF_CONFIRMED (unverified identity) and load Step 1."""
        async with self._lock:
            self._assert_not_emergency()
            self._assert_not_degraded()
            target_id = await self._resolve_target_session_id(session_id)
            try:
                updated_session, first_step = self._repository.confirm_arrival_by_child(
                    session_id=target_id,
                    confirmation_source=confirmation_source,
                    confirmed_at_utc=self._utc_now_fn(),
                    origin_key=origin_key or str(uuid4()),
                )
            except InvalidSessionTransitionError:
                raise
            except PersistenceError as exc:
                self._enter_degraded_recovery_mode(exc)
                raise

            self._ram_session_id = updated_session.id
            self._ram_fsm_state = updated_session.fsm_state
            if first_step is not None:
                self._emit_static_prompt(first_step.id, first_step.prompt_template)

            log_diagnostic(
                logger,
                logging.INFO,
                "session_state_changed",
                fields={
                    "session_id": updated_session.id,
                    "arrival_status": updated_session.arrival_status.value,
                    "fsm_state": updated_session.fsm_state.value,
                    "outcome": "succeeded",
                },
            )
            return updated_session, first_step

    async def confirm_arrival_by_parent(
        self,
        *,
        session_id: str | None = None,
        actor_id: str,
        actor_role: Role,
        origin_key: str | None = None,
    ) -> SessionRecord:
        """Upgrade arrival_status to PARENT_CONFIRMED via authorized ADMIN_PARENT or CAREGIVER."""
        allow_caregiver = (
            self._caregiver_policy.caregiver_accounts_enabled
            and self._caregiver_policy.allow_arrival_confirmation
        )
        if actor_role == Role.ADMIN_PARENT or (actor_role == Role.CAREGIVER and allow_caregiver):
            pass
        else:
            raise ParentAuthorizationError(
                f"Role {actor_role.value} cannot establish PARENT_CONFIRMED"
            )
        if not actor_id.strip():
            raise ParentAuthorizationError("Authenticated parent actor_id is required")

        async with self._lock:
            self._assert_not_degraded()
            target_id = await self._resolve_target_session_id(session_id)
            try:
                updated = self._repository.confirm_arrival_by_parent(
                    session_id=target_id,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    confirmed_at_utc=self._utc_now_fn(),
                    origin_key=origin_key or str(uuid4()),
                    allow_caregiver=allow_caregiver,
                )
            except InvalidSessionTransitionError:
                raise
            except PersistenceError as exc:
                self._enter_degraded_recovery_mode(exc)
                raise

            log_diagnostic(
                logger,
                logging.INFO,
                "session_state_changed",
                fields={
                    "session_id": updated.id,
                    "arrival_status": updated.arrival_status.value,
                    "fsm_state": updated.fsm_state.value,
                    "outcome": "succeeded",
                },
            )
            return updated

    async def dismiss_arrival(
        self,
        *,
        session_id: str | None = None,
        actor: Literal["SYSTEM", "PARENT", "CHILD"] = "PARENT",
        reason: str = "adult_dismissal",
        origin_key: str | None = None,
    ) -> SessionRecord:
        """Fail closed to UNCONFIRMED_DISMISSED and prevent any routine tasks from starting."""
        async with self._lock:
            self._assert_not_emergency()
            self._assert_not_degraded()
            target_id = await self._resolve_target_session_id(session_id)
            try:
                dismissed = self._repository.dismiss_arrival(
                    session_id=target_id,
                    actor=actor,
                    reason=reason,
                    dismissed_at_utc=self._utc_now_fn(),
                    origin_key=origin_key or str(uuid4()),
                )
            except InvalidSessionTransitionError:
                raise
            except PersistenceError as exc:
                self._enter_degraded_recovery_mode(exc)
                raise

            self._ram_session_id = None
            self._ram_fsm_state = FsmState.IDLE

            if self._door_adapter is not None:
                self._sync_door_active_session(
                    str(getattr(self._door_adapter, "default_door_id", "front_door")),
                    False,
                )
            self._emit_static_prompt(
                "arrival_dismissed_v1",
                "Arrival dismissed. Routine tasks will not start.",
            )

            log_diagnostic(
                logger,
                logging.INFO,
                "session_state_changed",
                fields={
                    "session_id": dismissed.id,
                    "arrival_status": dismissed.arrival_status.value,
                    "fsm_state": dismissed.fsm_state.value,
                    "outcome": "rejected",
                },
            )
            return dismissed

    async def handle_arrival_timeout(self, *, session_id: str | None = None) -> SessionRecord:
        """Fail closed on silence/arrival timeout to UNCONFIRMED_DISMISSED."""
        return await self.dismiss_arrival(
            session_id=session_id,
            actor="SYSTEM",
            reason="arrival_confirmation_timeout",
        )

    async def report_task_completed(
        self,
        *,
        session_id: str | None = None,
        mark_unverified: bool = False,
        reason: str | None = None,
        origin_key: str | None = None,
        emit_next_prompt: bool = True,
    ) -> StepOutcomePersistResult:
        """Record child-reported (CHILD_REPORTED) or UNVERIFIED outcome for the current task."""
        async with self._lock:
            self._assert_not_emergency()
            self._assert_not_degraded()
            target_id = await self._resolve_target_session_id(session_id)
            try:
                result = self._runner.complete_current_task_by_child(
                    target_id,
                    mark_unverified=mark_unverified,
                    reason=reason,
                    origin_key=origin_key,
                )
            except InvalidSessionTransitionError:
                raise
            except PersistenceError as exc:
                self._enter_degraded_recovery_mode(exc)
                raise

            if result.session_completed:
                self._ram_session_id = None
                self._ram_fsm_state = FsmState.IDLE
                if emit_next_prompt:
                    self._emit_static_prompt(
                        "routine_complete_v1",
                        "All routine tasks completed! Great job!",
                    )
            else:
                self._ram_session_id = result.session.id
                self._ram_fsm_state = result.session.fsm_state
                if emit_next_prompt and result.next_step is not None:
                    self._emit_static_prompt(
                        result.next_step.id,
                        result.next_step.prompt_template,
                    )

            if result.session_completed and self._door_adapter is not None:
                self._sync_door_active_session(
                    str(getattr(self._door_adapter, "default_door_id", "front_door")),
                    False,
                )

            log_diagnostic(
                logger,
                logging.INFO,
                "session_state_changed",
                fields={
                    "session_id": result.session.id,
                    "arrival_status": result.session.arrival_status.value,
                    "fsm_state": result.session.fsm_state.value,
                    "outcome": "succeeded",
                },
            )
            return result

    async def get_status(self, *, session_id: str | None = None) -> SessionStatusView:
        """Retrieve authoritative persisted session and routine status (or degraded status)."""
        async with self._lock:
            if (
                self._safety_coordinator is not None
                and self._safety_coordinator.is_emergency_active
            ):
                return SessionStatusView(
                    fsm_state=FsmState.EMERGENCY_ACTIVE,
                    arrival_status=None,
                    identity_verified=False,
                    degraded_mode=self._degraded_mode,
                    degraded_error_code=self._degraded_error_code,
                    session=None,
                    current_step=None,
                    current_prompt=None,
                    completed_steps=(),
                    total_steps=0,
                )
            if self._degraded_mode:
                return SessionStatusView(
                    fsm_state=FsmState.DEGRADED_RECOVERY_MODE,
                    arrival_status=None,
                    identity_verified=False,
                    degraded_mode=True,
                    degraded_error_code=self._degraded_error_code,
                    session=None,
                    current_step=None,
                    current_prompt=None,
                    completed_steps=(),
                    total_steps=0,
                )
            try:
                return await self._read_status_unlocked(session_id=session_id)
            except PersistenceError as exc:
                self._enter_degraded_recovery_mode(exc)
                raise

    async def _resolve_target_session_id(self, session_id: str | None) -> str:
        if session_id is not None:
            return session_id
        try:
            active = self._repository.get_active_session(now_utc=self._utc_now_fn())
        except PersistenceError as exc:
            self._enter_degraded_recovery_mode(exc)
            raise
        if active is None:
            raise InvalidSessionTransitionError("No active arrival or routine session exists")
        return active.id

    async def _read_status_unlocked(self, *, session_id: str | None = None) -> SessionStatusView:
        now_utc = self._utc_now_fn()
        session: SessionRecord | None
        if session_id is not None:
            session = self._repository.get_session(session_id)
        else:
            active_session = self._repository.get_active_session(now_utc=now_utc)
            if active_session is None:
                # Clear stale RAM session mirror if midnight rollover retired yesterday's session.
                emergency_locked = (
                    self._safety_coordinator is not None
                    and self._safety_coordinator.is_emergency_active
                )
                if self._ram_session_id is not None and not emergency_locked:
                    self._ram_session_id = None
                    self._ram_fsm_state = FsmState.IDLE
                    self._sync_door_active_session(
                        str(getattr(self._door_adapter, "default_door_id", "front_door")),
                        False,
                    )
            session = active_session or self._repository.get_latest_session_for_date(
                now_utc=now_utc
            )

        if session is None:
            today_routine_id = self._repository.select_routine_for_date(
                default_routine_id=self._default_routine_id,
                now_utc=now_utc,
            )
            default_steps = tuple(self._repository.get_routine_steps(today_routine_id))
            return SessionStatusView(
                fsm_state=FsmState.IDLE,
                arrival_status=None,
                identity_verified=False,
                degraded_mode=False,
                degraded_error_code=None,
                session=None,
                current_step=None,
                current_prompt=None,
                completed_steps=(),
                total_steps=len(default_steps),
                routine_steps=default_steps,
                routine_state="idle",
            )

        routine_steps = tuple(self._repository.get_routine_steps(session.routine_id))
        routine_status = self._runner.get_routine_status(session.id)
        display_fsm = (
            FsmState.IDLE if session.ended_at_utc is not None else session.fsm_state
        )
        # Preserve SESSION_COMPLETE on explicit completed session queries while reporting IDLE
        # once no open session remains for default status views.
        if session_id is not None and session.fsm_state == FsmState.SESSION_COMPLETE:
            display_fsm = FsmState.SESSION_COMPLETE

        if session.fsm_state == FsmState.SESSION_COMPLETE:
            routine_state = "completed"
        elif session.fsm_state in (FsmState.HELP_INTERRUPT, FsmState.PARENT_PAUSED):
            routine_state = "paused"
        elif session.fsm_state in (
            FsmState.ESCALATED_HELP,
            FsmState.ESCALATED_UNVERIFIED,
            FsmState.STEP_CANNOT_COMPLETE,
        ):
            routine_state = "escalated"
        elif session.fsm_state == FsmState.ARRIVAL_CONFIRMATION:
            routine_state = "awaiting_confirmation"
        elif (
            session.fsm_state
            in (
                FsmState.SESSION_ACTIVE,
                FsmState.TASK_PROMPTING,
                FsmState.AWAITING_COMPLETION,
                FsmState.REMINDER_COOLDOWN,
                FsmState.STEP_RESOLVED,
            )
            and session.ended_at_utc is None
        ):
            routine_state = "active"
        elif session.arrival_status == ArrivalStatus.UNCONFIRMED_DISMISSED:
            routine_state = "dismissed"
        else:
            routine_state = "idle"

        return SessionStatusView(
            fsm_state=display_fsm,
            arrival_status=session.arrival_status,
            identity_verified=is_identity_verified_for_status(session.arrival_status),
            degraded_mode=False,
            degraded_error_code=None,
            session=session,
            current_step=routine_status.current_step,
            current_prompt=routine_status.current_prompt,
            completed_steps=routine_status.completed_steps,
            total_steps=routine_status.total_steps,
            routine_steps=routine_steps,
            routine_state=routine_state,
        )

    async def transition_fsm_state(
        self,
        *,
        session_id: str | None = None,
        target_state: FsmState,
        reason: str = "phase8_fsm_transition",
    ) -> SessionRecord:
        """Transition the active session across Phase 8 sub-states (TASK_PROMPTING, etc.)."""
        async with self._lock:
            self._assert_not_emergency()
            self._assert_not_degraded()
            target_id = await self._resolve_target_session_id(session_id)
            try:
                updated = self._repository.transition_fsm_state(
                    session_id=target_id,
                    target_state=target_state,
                    reason=reason,
                )
            except InvalidSessionTransitionError:
                raise
            except PersistenceError as exc:
                self._enter_degraded_recovery_mode(exc)
                raise
            self._ram_session_id = updated.id
            self._ram_fsm_state = updated.fsm_state
            return updated

    async def process_physical_sensor_event(
        self,
        event: PhysicalSensorEvent,
        *,
        session_id: str | None = None,
        origin_key: str | None = None,
    ) -> tuple[StepEvaluationResult | None, StepOutcomePersistResult | None]:
        """Evaluate a PhysicalSensorEvent against the current SENSOR_VERIFIED step."""
        async with self._lock:
            self._assert_not_emergency()
            self._assert_not_degraded()
            target_id = await self._resolve_target_session_id(session_id)
            session = self._repository.get_session(target_id)
            if session is None or session.current_step_id is None:
                return None, None
            steps = {st.id: st for st in self._repository.get_routine_steps(session.routine_id)}
            current_step = steps.get(session.current_step_id)
            if current_step is None:
                return None, None
            if (
                self._door_adapter is not None
                and getattr(self._door_adapter, "adapter_id", None) == event.source_adapter
            ):
                health = await self._door_adapter.health_check()
                if not health.connected or health.health_state in (
                    AdapterHealthState.OFFLINE,
                    AdapterHealthState.STOPPED,
                ):
                    return None, None
            session_started_utc = (
                datetime.fromisoformat(session.started_at_utc)
                if self._enforce_sensor_freshness
                else None
            )
            eval_res = evaluate_step_completion(
                current_step,
                sensor_event=event,
                now_utc=self._utc_now_fn() if self._enforce_sensor_freshness else None,
                session_started_at_utc=session_started_utc,
                max_sensor_age_seconds=self._max_sensor_age_seconds,
            )
            if eval_res is None:
                return None, None
            if self._step_block_checker is not None:
                allowed, block_reason = self._step_block_checker(target_id, current_step.id)
                if not allowed:
                    raise InvalidSessionTransitionError(
                        block_reason or "Routine step is currently blocked."
                    )
            try:
                persisted = self._repository.record_verified_step_outcome(
                    session_id=target_id,
                    step_id=current_step.id,
                    verification_status=eval_res.verification_status,
                    reason=eval_res.reason,
                    origin_key=(
                        origin_key or f"{event.sensor_id}:{event.observed_at_utc.isoformat()}"
                    ),
                    recorded_at_utc=self._utc_now_fn(),
                    established_physical_fact=eval_res.established_physical_fact,
                )
            except PersistenceError as exc:
                self._enter_degraded_recovery_mode(exc)
                raise
            self._ram_session_id = None if persisted.session_completed else persisted.session.id
            self._ram_fsm_state = (
                FsmState.IDLE if persisted.session_completed else persisted.session.fsm_state
            )
            return eval_res, persisted

    async def complete_duration_elapsed_step(
        self,
        *,
        step_id: str,
        elapsed_seconds: float,
        required_duration_seconds: float,
        session_id: str | None = None,
        origin_key: str | None = None,
    ) -> tuple[StepEvaluationResult | None, StepOutcomePersistResult | None]:
        """Complete a DURATION_ELAPSED step with unverified physical completion badge."""
        async with self._lock:
            self._assert_not_emergency()
            self._assert_not_degraded()
            target_id = await self._resolve_target_session_id(session_id)
            session = self._repository.get_session(target_id)
            if session is None or session.current_step_id != step_id:
                return None, None
            steps = {st.id: st for st in self._repository.get_routine_steps(session.routine_id)}
            current_step = steps.get(step_id)
            if current_step is None:
                return None, None
            eval_res = evaluate_step_completion(
                current_step,
                elapsed_seconds=elapsed_seconds,
                required_duration_seconds=required_duration_seconds,
            )
            if eval_res is None:
                return None, None
            if self._step_block_checker is not None:
                allowed, block_reason = self._step_block_checker(target_id, step_id)
                if not allowed:
                    raise InvalidSessionTransitionError(
                        block_reason or "Routine step is currently blocked."
                    )
            try:
                persisted = self._repository.record_verified_step_outcome(
                    session_id=target_id,
                    step_id=step_id,
                    verification_status=eval_res.verification_status,
                    reason=eval_res.reason,
                    origin_key=origin_key or str(uuid4()),
                    recorded_at_utc=self._utc_now_fn(),
                )
            except PersistenceError as exc:
                self._enter_degraded_recovery_mode(exc)
                raise
            self._ram_session_id = None if persisted.session_completed else persisted.session.id
            self._ram_fsm_state = (
                FsmState.IDLE if persisted.session_completed else persisted.session.fsm_state
            )
            return eval_res, persisted

    def clear_degraded_recovery_mode(self) -> None:
        """Clear degraded mode strictly after Gate 3 reconciliation & zero active emergency."""
        if self._safety_coordinator is not None and self._safety_coordinator.is_emergency_active:
            raise DegradedRecoveryHaltedError("EMERGENCY_STILL_ACTIVE")
        self._degraded_mode = False
        self._degraded_error_code = None
        self._ram_session_id = None
        self._ram_fsm_state = FsmState.IDLE
        if self._runtime_status is not None:
            self._runtime_status.database_ready = True
            self._runtime_status.database_status = "ok"
            self._runtime_status.recovery_error_code = None
            self._runtime_status.ready = True
