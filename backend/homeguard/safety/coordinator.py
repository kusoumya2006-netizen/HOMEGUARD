"""Phase 5 MVP safety coordinator for HELP_INTERRUPT and EMERGENCY_ACTIVE workflows."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import CaregiverPolicySettings
from homeguard.domain.enums import FsmState, Role
from homeguard.persistence.errors import AuditStorageRequiredError, PersistenceError
from homeguard.persistence.safety_repository import (
    PersistedSafetyRecoveryState,
    SafetyRepository,
)
from homeguard.persistence.session_repository import (
    InvalidSessionTransitionError,
    SessionRecord,
)
from homeguard.safety.models import (
    DEGRADED_HELP_RESPONSE,
    EMERGENCY_RESPONSE_DEFAULT,
    HELP_RESPONSE_DEFAULT,
    SUPPORTED_EMERGENCY_PREEMPTION_STATES,
    UNSUPPORTED_MVP_STATES,
    EmergencyStateSnapshot,
    HelpRequestResult,
    InMemoryStaticPromptPlayer,
    SafetyAuthorizationError,
    SafetyStateView,
    SafetyTransitionError,
    StaticPromptPlayerPort,
    StaticPromptResponse,
)
from homeguard.safety.signals import (
    CalmCheckResolution,
    EmergencyLatencyMeasurement,
    EmergencySignalDecision,
    EmergencySignalInput,
    MultiSignalEmergencyEvaluator,
    measure_latency,
    monotonic_now,
)

logger = logging.getLogger(__name__)


class SafetyCoordinator:
    """Manages HELP_INTERRUPT, ESCALATED_HELP, and fast-path EMERGENCY_ACTIVE state."""

    def __init__(
        self,
        *,
        repository: SafetyRepository,
        prompt_player: StaticPromptPlayerPort | None = None,
        context_provider: Callable[[], tuple[str | None, FsmState, bool]] | None = None,
        on_fsm_update: Callable[[str | None, FsmState], None] | None = None,
        on_db_failure: Callable[[PersistenceError], None] | None = None,
        on_emergency_cleared: Callable[[], None] | None = None,
        on_help_requested: Callable[[str, datetime], object] | None = None,
        on_help_resolved: Callable[[str, datetime], object] | None = None,
        caregiver_policy: CaregiverPolicySettings | None = None,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._repository = repository
        self._prompt_player: StaticPromptPlayerPort = prompt_player or InMemoryStaticPromptPlayer()
        self._context_provider = context_provider or (lambda: (None, FsmState.IDLE, False))
        self._on_fsm_update = on_fsm_update
        self._on_db_failure = on_db_failure
        self._on_emergency_cleared = on_emergency_cleared
        self._on_help_requested = on_help_requested
        self._on_help_resolved = on_help_resolved
        self._caregiver_policy = caregiver_policy or CaregiverPolicySettings()
        self._utc_now_fn = utc_now_fn
        self._lock = asyncio.Lock()

        self._emergency_active = False
        self._preempted_from_state: FsmState | None = None
        self._emergency_session_id: str | None = None
        self._alarm_silenced = False
        self._acknowledged_by: str | None = None
        self._acknowledged_at_utc: datetime | None = None
        self._storage_unavailable = False
        self._durable_persisted = False
        self._alert_id: str | None = None
        self._triggered_at_utc: datetime | None = None
        self._trigger_source: str | None = None
        self._physical_hold_duration_ms: float | None = None
        self._emergency_prompt: StaticPromptResponse | None = None

        self._help_active = False
        self._help_escalated = False
        self._last_prompt: StaticPromptResponse | None = None
        self._signal_evaluator = MultiSignalEmergencyEvaluator()
        self._calm_check_pending = False
        self._last_latency_measurement: EmergencyLatencyMeasurement | None = None

    @property
    def is_calm_check_pending(self) -> bool:
        return self._calm_check_pending

    @property
    def last_latency_measurement(self) -> EmergencyLatencyMeasurement | None:
        return self._last_latency_measurement

    @property
    def is_emergency_active(self) -> bool:
        return self._emergency_active

    @property
    def is_help_active(self) -> bool:
        return self._help_active

    @property
    def is_help_escalated(self) -> bool:
        return self._help_escalated

    @property
    def storage_unavailable(self) -> bool:
        return self._storage_unavailable

    @property
    def prompt_player(self) -> StaticPromptPlayerPort:
        return self._prompt_player

    def mark_storage_unavailable(self) -> None:
        """Record storage unavailability without ever clearing or downgrading EMERGENCY_ACTIVE."""
        self._storage_unavailable = True

    def clear_help_flags_on_session_end(self) -> None:
        """Reset transient help-tracking flags when a session closes outside SafetyCoordinator."""
        self._help_active = False
        self._help_escalated = False

    def rehydrate_from_persistence(self) -> PersistedSafetyRecoveryState | None:
        """Restore active emergency/help safety state from SQLCipher after a restart."""
        try:
            recovered = self._repository.load_active_recovery_state()
        except PersistenceError as exc:
            self._storage_unavailable = True
            if self._on_db_failure is not None:
                self._on_db_failure(exc)
            return None

        if recovered.emergency_active:
            self._emergency_active = True
            self._emergency_session_id = recovered.emergency_session_id
            self._alert_id = recovered.alert_id
            self._preempted_from_state = recovered.preempted_from_state
            self._triggered_at_utc = recovered.triggered_at_utc
            self._trigger_source = recovered.trigger_source
            self._durable_persisted = True
            self._storage_unavailable = False
            self._emergency_prompt = EMERGENCY_RESPONSE_DEFAULT
            self._last_prompt = EMERGENCY_RESPONSE_DEFAULT
            self._help_active = False
            self._help_escalated = recovered.help_escalated
            if self._on_fsm_update is not None:
                self._on_fsm_update(recovered.emergency_session_id, FsmState.EMERGENCY_ACTIVE)
            return recovered

        self._help_active = recovered.help_active
        self._help_escalated = recovered.help_escalated
        if recovered.help_active:
            self._last_prompt = HELP_RESPONSE_DEFAULT
        if (
            recovered.active_session_id is not None
            and recovered.active_fsm_state is not None
            and self._on_fsm_update is not None
        ):
            self._on_fsm_update(recovered.active_session_id, recovered.active_fsm_state)
        return recovered

    def _build_emergency_snapshot(self) -> EmergencyStateSnapshot:
        _, current_fsm, _ = self._context_provider()
        display_fsm = FsmState.EMERGENCY_ACTIVE if self._emergency_active else current_fsm
        return EmergencyStateSnapshot(
            active=self._emergency_active,
            fsm_state=display_fsm,
            preempted_from_state=self._preempted_from_state,
            session_id=self._emergency_session_id,
            alarm_silenced=self._alarm_silenced,
            acknowledged_by=self._acknowledged_by,
            acknowledged_at_utc=self._acknowledged_at_utc,
            storage_unavailable=self._storage_unavailable,
            durable_persisted=self._durable_persisted,
            alert_id=self._alert_id,
            triggered_at_utc=self._triggered_at_utc,
            trigger_source=self._trigger_source,
            physical_hold_duration_ms=self._physical_hold_duration_ms,
            response_prompt=self._emergency_prompt,
        )

    def get_state_view(self) -> SafetyStateView:
        """Return combined Help + Emergency state snapshot synchronously from RAM."""
        _sess_id, current_fsm, controller_degraded = self._context_provider()
        effective_storage_unavailable = self._storage_unavailable or controller_degraded
        display_fsm = (
            FsmState.EMERGENCY_ACTIVE
            if self._emergency_active
            else (
                FsmState.DEGRADED_RECOVERY_MODE
                if controller_degraded
                else current_fsm
            )
        )
        return SafetyStateView(
            fsm_state=display_fsm,
            emergency=EmergencyStateSnapshot(
                active=self._emergency_active,
                fsm_state=display_fsm,
                preempted_from_state=self._preempted_from_state,
                session_id=self._emergency_session_id,
                alarm_silenced=self._alarm_silenced,
                acknowledged_by=self._acknowledged_by,
                acknowledged_at_utc=self._acknowledged_at_utc,
                storage_unavailable=effective_storage_unavailable,
                durable_persisted=self._durable_persisted,
                alert_id=self._alert_id,
                triggered_at_utc=self._triggered_at_utc,
                trigger_source=self._trigger_source,
                physical_hold_duration_ms=self._physical_hold_duration_ms,
                response_prompt=self._emergency_prompt,
            ),
            help_active=self._help_active,
            help_escalated=self._help_escalated,
            degraded_mode=controller_degraded,
            storage_unavailable=effective_storage_unavailable,
            last_prompt=self._last_prompt,
            supported_emergency_preemption_states=SUPPORTED_EMERGENCY_PREEMPTION_STATES,
            unsupported_mvp_states=UNSUPPORTED_MVP_STATES,
        )

    async def request_help(
        self,
        *,
        reason: str = "child_help_request",
        origin_key: str | None = None,
    ) -> HelpRequestResult:
        """Pause active routine in HELP_INTERRUPT, or emit static degraded-help fallback."""
        async with self._lock:
            if self._emergency_active:
                raise SafetyTransitionError(
                    "Emergency is active; Help request is preempted by EMERGENCY_ACTIVE."
                )

            session_id, current_fsm, controller_degraded = self._context_provider()
            if controller_degraded or self._storage_unavailable:
                self._storage_unavailable = True
                self._help_active = False
                self._last_prompt = DEGRADED_HELP_RESPONSE
                self._prompt_player.play_static(DEGRADED_HELP_RESPONSE)
                log_diagnostic(
                    logger,
                    logging.WARNING,
                    "session_state_changed",
                    fields={
                        "fsm_state": FsmState.DEGRADED_RECOVERY_MODE.value,
                        "outcome": "degraded",
                        "error_code": "HELP_STORAGE_UNAVAILABLE",
                    },
                )
                return HelpRequestResult(
                    session_id=session_id,
                    fsm_state=FsmState.DEGRADED_RECOVERY_MODE,
                    durable=False,
                    degraded=True,
                    routine_paused=True,
                    reminders_auto_resumed=False,
                    prompt=DEGRADED_HELP_RESPONSE,
                )

            if session_id is None or current_fsm not in (
                FsmState.SESSION_ACTIVE,
                FsmState.HELP_INTERRUPT,
            ):
                raise SafetyTransitionError(
                    "Help interrupt requires an active SESSION_ACTIVE routine session."
                )

            requested_at = self._utc_now_fn()
            try:
                updated, faq_answer = self._repository.enter_help_interrupt(
                    session_id=session_id,
                    reason=reason,
                    requested_at_utc=requested_at,
                    origin_key=origin_key or str(uuid4()),
                )
            except InvalidSessionTransitionError as exc:
                raise SafetyTransitionError(str(exc)) from exc
            except PersistenceError as exc:
                self._storage_unavailable = True
                self._help_active = False
                if self._on_db_failure is not None:
                    self._on_db_failure(exc)
                self._last_prompt = DEGRADED_HELP_RESPONSE
                self._prompt_player.play_static(DEGRADED_HELP_RESPONSE)
                return HelpRequestResult(
                    session_id=session_id,
                    fsm_state=FsmState.DEGRADED_RECOVERY_MODE,
                    durable=False,
                    degraded=True,
                    routine_paused=True,
                    reminders_auto_resumed=False,
                    prompt=DEGRADED_HELP_RESPONSE,
                )

            if self._on_help_requested is not None:
                try:
                    self._on_help_requested(updated.id, requested_at)
                except PersistenceError as exc:
                    self._storage_unavailable = True
                    if self._on_db_failure is not None:
                        self._on_db_failure(exc)

            self._help_active = True
            self._help_escalated = False
            if self._on_fsm_update is not None:
                self._on_fsm_update(updated.id, FsmState.HELP_INTERRUPT)
            prompt = HELP_RESPONSE_DEFAULT
            self._last_prompt = prompt
            self._prompt_player.play_static(prompt)
            log_diagnostic(
                logger,
                logging.INFO,
                "session_state_changed",
                fields={
                    "session_id": updated.id,
                    "fsm_state": FsmState.HELP_INTERRUPT.value,
                    "outcome": "paused",
                },
            )
            return HelpRequestResult(
                session_id=updated.id,
                fsm_state=updated.fsm_state,
                durable=True,
                degraded=False,
                routine_paused=True,
                reminders_auto_resumed=False,
                prompt=prompt,
                faq_answer=faq_answer,
            )

    async def resolve_help(self, *, origin_key: str | None = None) -> SessionRecord:
        """Resolve HELP_INTERRUPT back to SESSION_ACTIVE on the exact paused task."""
        async with self._lock:
            if self._emergency_active:
                raise SafetyTransitionError("Cannot resolve Help while EMERGENCY_ACTIVE.")
            session_id, current_fsm, controller_degraded = self._context_provider()
            if controller_degraded or self._storage_unavailable:
                raise AuditStorageRequiredError(
                    "Storage is unavailable; cannot durably resolve HELP_INTERRUPT."
                )
            if session_id is None or current_fsm != FsmState.HELP_INTERRUPT:
                raise SafetyTransitionError("No active HELP_INTERRUPT session to resolve.")

            resolved_at = self._utc_now_fn()
            try:
                resumed = self._repository.resolve_help_interrupt(
                    session_id=session_id,
                    resolved_at_utc=resolved_at,
                    origin_key=origin_key or str(uuid4()),
                )
            except InvalidSessionTransitionError as exc:
                raise SafetyTransitionError(str(exc)) from exc
            except PersistenceError as exc:
                self._storage_unavailable = True
                if self._on_db_failure is not None:
                    self._on_db_failure(exc)
                raise

            if self._on_help_resolved is not None:
                try:
                    self._on_help_resolved(resumed.id, resolved_at)
                except PersistenceError as exc:
                    self._storage_unavailable = True
                    if self._on_db_failure is not None:
                        self._on_db_failure(exc)
                    raise

            self._help_active = False
            if self._on_fsm_update is not None:
                self._on_fsm_update(resumed.id, FsmState.SESSION_ACTIVE)
            log_diagnostic(
                logger,
                logging.INFO,
                "session_state_changed",
                fields={
                    "session_id": resumed.id,
                    "fsm_state": FsmState.SESSION_ACTIVE.value,
                    "outcome": "resumed",
                },
            )
            return resumed

    async def escalate_help(
        self,
        *,
        reason: str = "help_idle_timeout",
        origin_key: str | None = None,
    ) -> tuple[SessionRecord, str]:
        """Escalate an unresolved HELP_INTERRUPT to ESCALATED_HELP and record PARENT_ALERTS."""
        async with self._lock:
            if self._emergency_active:
                raise SafetyTransitionError("Cannot escalate Help while EMERGENCY_ACTIVE.")
            session_id, current_fsm, controller_degraded = self._context_provider()
            if controller_degraded or self._storage_unavailable:
                raise AuditStorageRequiredError(
                    "Storage is unavailable; cannot persist ESCALATED_HELP alert."
                )
            if session_id is None or current_fsm != FsmState.HELP_INTERRUPT:
                raise SafetyTransitionError("No active HELP_INTERRUPT session to escalate.")

            try:
                escalated, alert_id = self._repository.escalate_help_interrupt(
                    session_id=session_id,
                    reason=reason,
                    escalated_at_utc=self._utc_now_fn(),
                    origin_key=origin_key or str(uuid4()),
                )
            except InvalidSessionTransitionError as exc:
                raise SafetyTransitionError(str(exc)) from exc
            except PersistenceError as exc:
                self._storage_unavailable = True
                if self._on_db_failure is not None:
                    self._on_db_failure(exc)
                raise

            self._help_active = False
            self._help_escalated = True
            if self._on_fsm_update is not None:
                self._on_fsm_update(escalated.id, FsmState.ESCALATED_HELP)
            log_diagnostic(
                logger,
                logging.WARNING,
                "session_state_changed",
                fields={
                    "session_id": escalated.id,
                    "fsm_state": FsmState.ESCALATED_HELP.value,
                    "outcome": "escalated",
                },
            )
            return escalated, alert_id

    async def trigger_emergency(
        self,
        *,
        trigger_source: str = "LONG_PRESS_EMERGENCY",
        physical_hold_duration_ms: float | None = None,
        origin_key: str | None = None,
    ) -> EmergencyStateSnapshot:
        """Activate EMERGENCY_ACTIVE immediately in RAM regardless of DB/LLM/ASR availability."""
        t_start = monotonic_now()
        async with self._lock:
            session_id, current_fsm, controller_degraded = self._context_provider()
            now_utc = self._utc_now_fn()

            if not self._emergency_active:
                self._emergency_active = True
                self._preempted_from_state = current_fsm
                self._emergency_session_id = session_id
                self._triggered_at_utc = now_utc
                self._trigger_source = trigger_source
                self._physical_hold_duration_ms = physical_hold_duration_ms
                self._alarm_silenced = False
                self._acknowledged_by = None
                self._acknowledged_at_utc = None

            self._help_active = False
            self._calm_check_pending = False
            self._emergency_prompt = EMERGENCY_RESPONSE_DEFAULT
            self._last_prompt = EMERGENCY_RESPONSE_DEFAULT
            self._prompt_player.play_static(EMERGENCY_RESPONSE_DEFAULT)
            t_alarm = monotonic_now()

            if controller_degraded or self._storage_unavailable:
                self._storage_unavailable = True
                self._durable_persisted = False
            else:
                try:
                    alert_id = self._repository.record_emergency_activation(
                        session_id=session_id,
                        preempted_from=current_fsm,
                        trigger_source=trigger_source,
                        triggered_at_utc=now_utc,
                        origin_key=origin_key or str(uuid4()),
                    )
                    self._alert_id = alert_id
                    self._durable_persisted = True
                    self._storage_unavailable = False
                except PersistenceError as exc:
                    self._storage_unavailable = True
                    self._durable_persisted = False
                    if self._on_db_failure is not None:
                        self._on_db_failure(exc)
            t_persist = monotonic_now()
            self._last_latency_measurement = measure_latency(
                trigger_source=trigger_source,
                start_monotonic=t_start,
                alarm_monotonic=t_alarm,
                persist_monotonic=t_persist,
            )

            if self._on_fsm_update is not None:
                self._on_fsm_update(self._emergency_session_id, FsmState.EMERGENCY_ACTIVE)

            log_diagnostic(
                logger,
                logging.CRITICAL,
                "session_state_changed",
                fields={
                    "fsm_state": FsmState.EMERGENCY_ACTIVE.value,
                    "outcome": "escalated",
                },
            )
            return self._build_emergency_snapshot()

    async def acknowledge_emergency(
        self,
        *,
        actor_id: str,
        actor_role: Role,
    ) -> EmergencyStateSnapshot:
        """Silence alarm chime in RAM without clearing EMERGENCY_ACTIVE."""
        allow_caregiver = (
            self._caregiver_policy.caregiver_accounts_enabled
            and self._caregiver_policy.allow_emergency_ack
        )
        if (
            actor_role == Role.ADMIN_PARENT
            or (actor_role == Role.CAREGIVER and allow_caregiver)
        ) and actor_id.strip():
            pass
        else:
            raise SafetyAuthorizationError(
                f"Role {actor_role.value} cannot acknowledge emergency"
            )
        async with self._lock:
            if not self._emergency_active:
                raise SafetyTransitionError("No active EMERGENCY_ACTIVE state to acknowledge.")
            self._alarm_silenced = True
            self._acknowledged_by = actor_id
            self._acknowledged_at_utc = self._utc_now_fn()
            log_diagnostic(
                logger,
                logging.WARNING,
                "security_audit",
                fields={
                    "fsm_state": FsmState.EMERGENCY_ACTIVE.value,
                    "outcome": "paused",
                },
            )
            return self._build_emergency_snapshot()

    async def clear_emergency(
        self,
        *,
        actor_id: str,
        actor_role: Role,
        origin_key: str | None = None,
    ) -> EmergencyStateSnapshot:
        """Clear EMERGENCY_ACTIVE solely after ADMIN_PARENT authorization & durable AUDIT_LOGS."""
        if actor_role != Role.ADMIN_PARENT or not actor_id.strip():
            raise SafetyAuthorizationError(
                f"Role {actor_role.value} cannot clear EMERGENCY_ACTIVE"
            )
        async with self._lock:
            if not self._emergency_active:
                raise SafetyTransitionError("No active EMERGENCY_ACTIVE state to clear.")

            _, _, controller_degraded = self._context_provider()
            if self._storage_unavailable or controller_degraded:
                self._storage_unavailable = True
                log_diagnostic(
                    logger,
                    logging.ERROR,
                    "security_audit",
                    fields={
                        "fsm_state": FsmState.EMERGENCY_ACTIVE.value,
                        "outcome": "blocked",
                        "error_code": "AUDIT_STORAGE_REQUIRED",
                    },
                )
                raise AuditStorageRequiredError()

            try:
                self._repository.clear_emergency_with_audit(
                    session_id=self._emergency_session_id,
                    preempted_from=self._preempted_from_state,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    cleared_at_utc=self._utc_now_fn(),
                    origin_key=origin_key or str(uuid4()),
                )
            except PersistenceError as exc:
                self._storage_unavailable = True
                if self._on_db_failure is not None:
                    self._on_db_failure(exc)
                log_diagnostic(
                    logger,
                    logging.ERROR,
                    "security_audit",
                    fields={
                        "fsm_state": FsmState.EMERGENCY_ACTIVE.value,
                        "outcome": "blocked",
                        "error_code": "AUDIT_STORAGE_REQUIRED",
                    },
                )
                raise AuditStorageRequiredError(str(exc)) from exc

            self._emergency_active = False
            self._preempted_from_state = None
            self._emergency_session_id = None
            self._alarm_silenced = False
            self._acknowledged_by = None
            self._acknowledged_at_utc = None
            self._durable_persisted = False
            self._alert_id = None
            self._triggered_at_utc = None
            self._trigger_source = None
            self._physical_hold_duration_ms = None
            self._emergency_prompt = None
            self._help_active = False
            self._help_escalated = False
            if self._on_emergency_cleared is not None:
                self._on_emergency_cleared()

            log_diagnostic(
                logger,
                logging.INFO,
                "security_audit",
                fields={
                    "fsm_state": FsmState.IDLE.value,
                    "outcome": "cleared",
                },
            )
            return self._build_emergency_snapshot()

    async def evaluate_and_handle_signals(
        self,
        signal_input: EmergencySignalInput,
        *,
        origin_key: str | None = None,
    ) -> EmergencySignalDecision:
        """Evaluate Signals A-D and enter EMERGENCY_ACTIVE or 8s calm verification."""
        decision = self._signal_evaluator.evaluate_signals(signal_input)
        if decision.action == "IMMEDIATE_EMERGENCY":
            await self.trigger_emergency(
                trigger_source=decision.trigger_source or "MULTI_SIGNAL_EMERGENCY",
                physical_hold_duration_ms=signal_input.physical_long_press_ms,
                origin_key=origin_key,
            )
        elif decision.action == "START_8S_CALM_CHECK":
            self._calm_check_pending = True
        return decision

    async def resolve_calm_check(
        self,
        *,
        elapsed_seconds: float,
        continuous_crying: bool = False,
        confirmed_emergency: bool = False,
        explicit_benign_denial: bool = False,
        origin_key: str | None = None,
    ) -> CalmCheckResolution | None:
        """Resolve an active 8-second calm check; ambiguity escalates to EMERGENCY_ACTIVE."""
        if not self._calm_check_pending:
            return None
        outcome = self._signal_evaluator.resolve_calm_check(
            elapsed_seconds=elapsed_seconds,
            continuous_crying=continuous_crying,
            confirmed_emergency=confirmed_emergency,
            explicit_benign_denial=explicit_benign_denial,
        )
        if outcome is None:
            return None
        self._calm_check_pending = False
        if outcome != CalmCheckResolution.EXPLICIT_BENIGN_DENIAL:
            await self.trigger_emergency(
                trigger_source=outcome.value,
                origin_key=origin_key,
            )
        return outcome
