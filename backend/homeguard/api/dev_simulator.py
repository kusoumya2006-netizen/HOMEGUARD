"""Development and test-only simulator control API routes (disabled in LOCAL_APPLIANCE)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from speech_worker import SpeechWorkerService

from homeguard.adapters.button import ButtonAction, ButtonSimulator, ButtonTapIntent
from homeguard.adapters.door import (
    AdapterHealthState,
    DoorAdapterError,
    DoorEventDisposition,
    DoorEventType,
    DoorNormalizationError,
    DoorPhysicalState,
    SimulatorAdapter,
)
from homeguard.adapters.speech import (
    LocalAudioPlaybackAdapter,
    SimulatedAudioDeviceDriver,
    SimulatedSTTProvider,
)
from homeguard.api.events import get_event_bus
from homeguard.api.intelligence import refresh_intelligence_context
from homeguard.domain.enums import (
    ArrivalStatus,
    EnvironmentMode,
    FsmState,
    MicState,
    Role,
    VerificationStatus,
)
from homeguard.orchestrator import (
    ArrivalController,
    DegradedRecoveryHaltedError,
    ParentAuthorizationError,
)
from homeguard.persistence import (
    DoorEventRepository,
    InvalidSessionTransitionError,
    PersistenceError,
)
from homeguard.safety import (
    AuditStorageRequiredError,
    InMemoryStaticPromptPlayer,
    SafetyAuthorizationError,
    SafetyCoordinator,
    SafetyTransitionError,
)
from homeguard.tasks import VoiceTaskCoordinator

router = APIRouter(prefix="/dev/simulator", tags=["dev-simulator"])


def _get_dev_door_adapter(request: Request) -> SimulatorAdapter:
    settings = getattr(request.app.state, "settings", None)
    if settings is None or settings.app.environment not in (
        EnvironmentMode.DEVELOPMENT,
        EnvironmentMode.TEST,
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    adapter = getattr(request.app.state, "door_adapter", None)
    if not isinstance(adapter, SimulatorAdapter):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Door simulator is not initialized.",
        )
    return adapter


def _get_dev_button_adapter(request: Request) -> ButtonSimulator:
    settings = getattr(request.app.state, "settings", None)
    if settings is None or settings.app.environment not in (
        EnvironmentMode.DEVELOPMENT,
        EnvironmentMode.TEST,
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    adapter = getattr(request.app.state, "button_adapter", None)
    if not isinstance(adapter, ButtonSimulator):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Button simulator is not initialized.",
        )
    return adapter


def _get_dev_arrival_controller(request: Request) -> ArrivalController:
    settings = getattr(request.app.state, "settings", None)
    if settings is None or settings.app.environment not in (
        EnvironmentMode.DEVELOPMENT,
        EnvironmentMode.TEST,
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    controller = getattr(request.app.state, "arrival_controller", None)
    if not isinstance(controller, ArrivalController):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Arrival controller is not initialized.",
        )
    return controller


def _get_dev_safety_coordinator(request: Request) -> SafetyCoordinator:
    settings = getattr(request.app.state, "settings", None)
    if settings is None or settings.app.environment not in (
        EnvironmentMode.DEVELOPMENT,
        EnvironmentMode.TEST,
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    coordinator = getattr(request.app.state, "safety_coordinator", None)
    if not isinstance(coordinator, SafetyCoordinator):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Safety coordinator is not initialized.",
        )
    return coordinator


class DoorSimEventRequest(BaseModel):
    """Payload to simulate a door event through normalization & conditioning."""

    model_config = ConfigDict(extra="allow")

    door_id: str = Field(default="front_door", min_length=1)
    event_type: DoorEventType
    door_state: DoorPhysicalState | None = None
    external_event_id: str | None = None
    sequence_no: int | None = Field(default=None, ge=0)
    occurred_at_utc: datetime | None = None


class DoorSimEventResponse(BaseModel):
    """Result of conditioning a simulated door event."""

    event_id: str
    external_event_id: str
    door_id: str
    event_type: DoorEventType
    door_state: DoorPhysicalState
    sequence_no: int
    disposition: DoorEventDisposition
    persisted: bool
    reason: str


class DoorHeartbeatRequest(BaseModel):
    """Payload to emit an adapter heartbeat."""

    model_config = ConfigDict(extra="forbid")

    external_event_id: str | None = None


class DoorCooldownRequest(BaseModel):
    """Payload to toggle active-session re-entry cooldown state for a door."""

    model_config = ConfigDict(extra="forbid")

    door_id: str = Field(default="front_door", min_length=1)
    active_session: bool
    reset_cooldown: bool = False


class LatestDoorEventView(BaseModel):
    """Summary of the latest persisted door event."""

    event_id: str
    external_event_id: str
    event_type: str
    occurred_at_utc: str
    disposition: str


class DoorStateResponse(BaseModel):
    """Snapshot of a simulated door and adapter health."""

    adapter_id: str
    door_id: str
    door_state: DoorPhysicalState
    health_state: AdapterHealthState
    connected: bool
    last_heartbeat_utc: datetime | None
    active_session_cooldown: bool
    latest_door_event: LatestDoorEventView | None = None


class ButtonSimPressRequest(BaseModel):
    """Payload to simulate a physical push-button tap or >= 3s emergency long-press."""

    model_config = ConfigDict(extra="forbid")

    hold_duration_ms: float = Field(default=150.0, ge=0.0, le=60000.0)
    tap_intent: ButtonTapIntent = ButtonTapIntent.CONFIRM


class ButtonSimPressResponse(BaseModel):
    """Recognized button event response."""

    event_id: str
    action: ButtonAction
    physical_hold_duration_ms: float
    recognized_at_utc: datetime
    source_adapter: str
    button_id: str


class ChildConfirmRequest(BaseModel):
    """Payload to simulate child arrival self-confirmation (unverified identity)."""

    model_config = ConfigDict(extra="forbid")

    session_id: str | None = None
    confirmation_source: str = Field(default="VOICE_AFFIRMATION", min_length=1)


class ChildConfirmResponse(BaseModel):
    """Response after child self-confirmation transitions FSM to SESSION_ACTIVE."""

    session_id: str
    fsm_state: FsmState
    arrival_status: ArrivalStatus
    identity_verified: bool
    current_step_id: str | None
    current_step_title: str | None
    current_prompt: str | None


class ArrivalDismissRequest(BaseModel):
    """Payload to simulate adult dismissal or silence/arrival timeout."""

    model_config = ConfigDict(extra="forbid")

    session_id: str | None = None
    reason: str = Field(default="adult_dismissal", min_length=1)


class ArrivalDismissResponse(BaseModel):
    """Response after failing closed to UNCONFIRMED_DISMISSED."""

    session_id: str
    fsm_state: FsmState
    arrival_status: ArrivalStatus
    identity_verified: bool
    routine_started: bool
    ended_at_utc: str | None


class CompleteTaskRequest(BaseModel):
    """Payload to simulate child-reported task completion (or unverified fallback)."""

    model_config = ConfigDict(extra="forbid")

    session_id: str | None = None
    mark_unverified: bool = False
    reason: str | None = None


class CompleteTaskResponse(BaseModel):
    """Response after persisting a task outcome and advancing or completing routine."""

    session_id: str
    fsm_state: FsmState
    arrival_status: ArrivalStatus
    completed_step_id: str
    verification_status: VerificationStatus
    next_step_id: str | None
    next_step_title: str | None
    next_prompt: str | None
    session_completed: bool


class CompletedStepView(BaseModel):
    """Serialized persisted outcome row from SESSION_STEP_STATES."""

    step_id: str
    verification_status: VerificationStatus
    reason: str | None
    completed_at_utc: str


class RoutineStepView(BaseModel):
    """Task step status view for the demo routine checklist."""

    step_id: str
    step_order: int
    title: str
    prompt_template: str
    status: str
    verification_status: VerificationStatus | None = None
    completed_at_utc: str | None = None


class SessionStatusResponse(BaseModel):
    """Current arrival session, FSM state, and deterministic task status."""

    fsm_state: FsmState
    arrival_status: ArrivalStatus | None
    identity_verified: bool
    degraded_mode: bool
    degraded_error_code: str | None
    session_id: str | None
    current_step_id: str | None
    current_step_title: str | None
    current_prompt: str | None
    completed_steps: list[CompletedStepView]
    total_steps: int
    routine_state: str
    routine_steps: list[RoutineStepView]


@router.post("/door/event", response_model=DoorSimEventResponse)
async def simulate_door_event(
    payload: DoorSimEventRequest,
    request: Request,
) -> DoorSimEventResponse:
    """Inject a simulated door event through normalization, conditioning, and SQLCipher."""
    adapter = _get_dev_door_adapter(request)
    raw_payload: dict[str, Any] = payload.model_dump(exclude_none=True)
    raw_payload["source_adapter"] = adapter.adapter_id
    try:
        decision = await adapter.inject_raw_payload(raw_payload)
    except DoorNormalizationError as exc:
        await refresh_intelligence_context(
            request,
            trigger="door_normalization_error",
            error_detail=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except (PersistenceError, DegradedRecoveryHaltedError, DoorAdapterError) as exc:
        await refresh_intelligence_context(
            request,
            trigger="door_adapter_error",
            error_detail=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    await refresh_intelligence_context(request, trigger="sim_door_event")
    return DoorSimEventResponse(
        event_id=decision.event.event_id,
        external_event_id=decision.event.external_event_id,
        door_id=decision.event.door_id,
        event_type=decision.event.event_type,
        door_state=decision.event.door_state,
        sequence_no=decision.event.sequence_no,
        disposition=decision.disposition,
        persisted=decision.persisted,
        reason=decision.reason,
    )


@router.post("/door/heartbeat", response_model=DoorSimEventResponse)
async def simulate_door_heartbeat(
    request: Request,
    payload: DoorHeartbeatRequest | None = None,
) -> DoorSimEventResponse:
    """Emit an adapter heartbeat for the door simulator."""
    adapter = _get_dev_door_adapter(request)
    ext_id = payload.external_event_id if payload is not None else None
    decision = await adapter.emit_heartbeat(external_event_id=ext_id)
    await refresh_intelligence_context(request, trigger="sim_door_heartbeat")
    return DoorSimEventResponse(
        event_id=decision.event.event_id,
        external_event_id=decision.event.external_event_id,
        door_id=decision.event.door_id,
        event_type=decision.event.event_type,
        door_state=decision.event.door_state,
        sequence_no=decision.event.sequence_no,
        disposition=decision.disposition,
        persisted=decision.persisted,
        reason=decision.reason,
    )


def _read_latest_door_event(
    request: Request,
    adapter_id: str,
) -> LatestDoorEventView | None:
    repo = getattr(request.app.state, "door_repository", None)
    if not isinstance(repo, DoorEventRepository):
        return None
    record = repo.get_latest_door_event(adapter_id)
    if record is None:
        return None
    return LatestDoorEventView(
        event_id=record.id,
        external_event_id=record.external_event_id,
        event_type=record.event_type,
        occurred_at_utc=record.occurred_at_utc,
        disposition=record.disposition,
    )


@router.post("/door/cooldown", response_model=DoorStateResponse)
async def set_door_cooldown_state(
    payload: DoorCooldownRequest,
    request: Request,
) -> DoorStateResponse:
    """Toggle active-session suppression for ``payload.door_id`` in dev/test mode."""
    adapter = _get_dev_door_adapter(request)
    if payload.reset_cooldown:
        adapter.cooldown.clear(payload.door_id)
    adapter.cooldown.set_active_session(payload.door_id, payload.active_session)
    door_state = await adapter.get_door_state(payload.door_id)
    health = await adapter.health_check()
    return DoorStateResponse(
        adapter_id=adapter.adapter_id,
        door_id=payload.door_id,
        door_state=door_state,
        health_state=health.health_state,
        connected=health.connected,
        last_heartbeat_utc=health.last_heartbeat_utc,
        active_session_cooldown=adapter.cooldown.is_session_active(payload.door_id),
        latest_door_event=await asyncio.to_thread(
            _read_latest_door_event, request, adapter.adapter_id
        ),
    )


@router.get("/door/state/{door_id}", response_model=DoorStateResponse)
async def get_door_simulator_state(
    door_id: str,
    request: Request,
) -> DoorStateResponse:
    """Return latest physical door state and active door adapter health."""
    settings = getattr(request.app.state, "settings", None)
    if settings is None or settings.app.environment not in (
        EnvironmentMode.DEVELOPMENT,
        EnvironmentMode.TEST,
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    adapter = getattr(request.app.state, "door_adapter", None)
    if adapter is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Door adapter is not initialized.",
        )
    door_state = await adapter.get_door_state(door_id)
    health = await adapter.health_check()
    cooldown = getattr(adapter, "cooldown", None)
    cooldown_active = (
        bool(cooldown.is_session_active(door_id))
        if cooldown is not None and hasattr(cooldown, "is_session_active")
        else False
    )
    return DoorStateResponse(
        adapter_id=str(getattr(adapter, "adapter_id", health.adapter_id)),
        door_id=door_id,
        door_state=door_state,
        health_state=health.health_state,
        connected=health.connected,
        last_heartbeat_utc=health.last_heartbeat_utc,
        active_session_cooldown=cooldown_active,
        latest_door_event=await asyncio.to_thread(
            _read_latest_door_event, request, str(getattr(adapter, "adapter_id", health.adapter_id))
        ),
    )


@router.post("/button/press", response_model=ButtonSimPressResponse)
async def simulate_button_press(
    payload: ButtonSimPressRequest,
    request: Request,
) -> ButtonSimPressResponse:
    """Simulate a physical push-button tap or >= 3s emergency long-press."""
    button = _get_dev_button_adapter(request)
    event = await button.simulate_press(
        hold_duration_ms=payload.hold_duration_ms,
        tap_intent=payload.tap_intent,
    )
    return ButtonSimPressResponse(
        event_id=event.event_id,
        action=event.action,
        physical_hold_duration_ms=event.physical_hold_duration_ms,
        recognized_at_utc=event.recognized_at_utc,
        source_adapter=event.source_adapter,
        button_id=event.button_id,
    )


@router.post("/arrival/confirm-child", response_model=ChildConfirmResponse)
async def simulate_child_self_confirmation(
    request: Request,
    payload: ChildConfirmRequest | None = None,
) -> ChildConfirmResponse:
    """Simulate child self-confirmation (CHILD_SELF_CONFIRMED, unverified ID) and start Step 1."""
    controller = _get_dev_arrival_controller(request)
    req = payload or ChildConfirmRequest()
    try:
        session, first_step = await controller.confirm_arrival_by_child(
            session_id=req.session_id,
            confirmation_source=req.confirmation_source,
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (PersistenceError, DegradedRecoveryHaltedError, DoorAdapterError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    await refresh_intelligence_context(
        request,
        trigger="child_self_confirm",
        record_decision_always=True,
    )
    return ChildConfirmResponse(
        session_id=session.id,
        fsm_state=session.fsm_state,
        arrival_status=session.arrival_status,
        identity_verified=False,
        current_step_id=first_step.id if first_step is not None else None,
        current_step_title=first_step.title if first_step is not None else None,
        current_prompt=first_step.prompt_template if first_step is not None else None,
    )


@router.post("/arrival/dismiss", response_model=ArrivalDismissResponse)
async def simulate_adult_dismissal(
    request: Request,
    payload: ArrivalDismissRequest | None = None,
) -> ArrivalDismissResponse:
    """Simulate adult dismissal or arrival timeout, failing closed to UNCONFIRMED_DISMISSED."""
    controller = _get_dev_arrival_controller(request)
    req = payload or ArrivalDismissRequest()
    try:
        dismissed = await controller.dismiss_arrival(
            session_id=req.session_id,
            actor="PARENT",
            reason=req.reason,
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (PersistenceError, DegradedRecoveryHaltedError, DoorAdapterError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    await refresh_intelligence_context(
        request,
        trigger="arrival_dismissed",
        record_decision_always=True,
    )
    return ArrivalDismissResponse(
        session_id=dismissed.id,
        fsm_state=dismissed.fsm_state,
        arrival_status=dismissed.arrival_status,
        identity_verified=False,
        routine_started=False,
        ended_at_utc=dismissed.ended_at_utc,
    )


@router.post("/session/complete-task", response_model=CompleteTaskResponse)
async def simulate_child_task_completion(
    request: Request,
    payload: CompleteTaskRequest | None = None,
) -> CompleteTaskResponse:
    """Simulate child-reported task completion (records CHILD_REPORTED or UNVERIFIED)."""
    controller = _get_dev_arrival_controller(request)
    req = payload or CompleteTaskRequest()
    try:
        result = await controller.report_task_completed(
            session_id=req.session_id,
            mark_unverified=req.mark_unverified,
            reason=req.reason,
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ParentAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except (PersistenceError, DegradedRecoveryHaltedError, DoorAdapterError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    await refresh_intelligence_context(request, trigger="child_task_complete")
    return CompleteTaskResponse(
        session_id=result.session.id,
        fsm_state=result.session.fsm_state,
        arrival_status=result.session.arrival_status,
        completed_step_id=result.step_state.step_id,
        verification_status=result.step_state.verification_status,
        next_step_id=result.next_step.id if result.next_step is not None else None,
        next_step_title=result.next_step.title if result.next_step is not None else None,
        next_prompt=result.next_step.prompt_template if result.next_step is not None else None,
        session_completed=result.session_completed,
    )


@router.get("/session/status", response_model=SessionStatusResponse)
async def get_dev_session_status(
    request: Request,
    session_id: str | None = None,
) -> SessionStatusResponse:
    """Return current session, arrival status, FSM state, and routine task progress."""
    controller = _get_dev_arrival_controller(request)
    try:
        view = await controller.get_status(session_id=session_id)
    except (PersistenceError, DegradedRecoveryHaltedError, DoorAdapterError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    completed_by_step = {step.step_id: step for step in view.completed_steps}
    current_step_id = view.current_step.id if view.current_step is not None else None
    routine_steps = [
        RoutineStepView(
            step_id=step.id,
            step_order=step.step_order,
            title=step.title,
            prompt_template=step.prompt_template,
            status=(
                "completed"
                if step.id in completed_by_step
                else ("active" if step.id == current_step_id else "pending")
            ),
            verification_status=(
                completed_by_step[step.id].verification_status
                if step.id in completed_by_step
                else None
            ),
            completed_at_utc=(
                completed_by_step[step.id].completed_at_utc
                if step.id in completed_by_step
                else None
            ),
        )
        for step in view.routine_steps
    ]

    return SessionStatusResponse(
        fsm_state=view.fsm_state,
        arrival_status=view.arrival_status,
        identity_verified=view.identity_verified,
        degraded_mode=view.degraded_mode,
        degraded_error_code=view.degraded_error_code,
        session_id=view.session.id if view.session is not None else None,
        current_step_id=current_step_id,
        current_step_title=view.current_step.title if view.current_step is not None else None,
        current_prompt=view.current_prompt,
        completed_steps=[
            CompletedStepView(
                step_id=step.step_id,
                verification_status=step.verification_status,
                reason=step.reason,
                completed_at_utc=step.completed_at_utc,
            )
            for step in view.completed_steps
        ],
        total_steps=view.total_steps,
        routine_state=(
            "halted"
            if view.degraded_mode or view.fsm_state == FsmState.EMERGENCY_ACTIVE
            else view.routine_state
        ),
        routine_steps=routine_steps,
    )


class HelpRequestPayload(BaseModel):
    """Payload to simulate a child Help request."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="child_help_request", min_length=1)


class HelpPromptView(BaseModel):
    """Serialized static/pre-cached prompt returned to the dev client."""

    clip_id: str
    message: str
    degraded: bool
    playback_mode: str


class HelpActionResponse(BaseModel):
    """Response from simulating Help, resolving Help, or escalating Help."""

    session_id: str | None
    fsm_state: FsmState
    durable: bool
    degraded: bool
    routine_paused: bool
    reminders_auto_resumed: bool
    prompt: HelpPromptView | None = None
    faq_answer: str | None = None
    resumed_step_id: str | None = None
    alert_id: str | None = None


class EmergencyTriggerRequest(BaseModel):
    """Payload to simulate a 3-second emergency button long-press."""

    model_config = ConfigDict(extra="forbid")

    hold_duration_ms: float = Field(default=3000.0, ge=3000.0, le=60000.0)


class EmergencyAckRequest(BaseModel):
    """Dev-only payload for RAM-only emergency alarm silencing."""

    model_config = ConfigDict(extra="forbid")

    actor_id: str = Field(default="dev-parent-1", min_length=1)


class EmergencyStatusResponse(BaseModel):
    """Emergency active state snapshot."""

    active: bool
    fsm_state: FsmState
    preempted_from_state: FsmState | None
    session_id: str | None
    alarm_silenced: bool
    acknowledged_by: str | None
    storage_unavailable: bool
    durable_persisted: bool
    alert_id: str | None
    trigger_source: str | None
    physical_hold_duration_ms: float | None
    response_prompt: HelpPromptView | None


class SafetyStateResponse(BaseModel):
    """Combined Help and Emergency state view."""

    fsm_state: FsmState
    help_active: bool
    help_escalated: bool
    degraded_mode: bool
    storage_unavailable: bool
    emergency: EmergencyStatusResponse
    last_prompt: HelpPromptView | None
    played_prompts: list[HelpPromptView] = Field(default_factory=list)
    supported_emergency_preemption_states: list[FsmState]
    unsupported_mvp_states: list[FsmState]


def _serialize_prompt(prompt: Any) -> HelpPromptView | None:
    if prompt is None:
        return None
    return HelpPromptView(
        clip_id=prompt.clip_id,
        message=prompt.message,
        degraded=prompt.degraded,
        playback_mode=prompt.playback_mode,
    )


def _serialize_emergency(snap: Any) -> EmergencyStatusResponse:
    return EmergencyStatusResponse(
        active=snap.active,
        fsm_state=snap.fsm_state,
        preempted_from_state=snap.preempted_from_state,
        session_id=snap.session_id,
        alarm_silenced=snap.alarm_silenced,
        acknowledged_by=snap.acknowledged_by,
        storage_unavailable=snap.storage_unavailable,
        durable_persisted=snap.durable_persisted,
        alert_id=snap.alert_id,
        trigger_source=snap.trigger_source,
        physical_hold_duration_ms=snap.physical_hold_duration_ms,
        response_prompt=_serialize_prompt(snap.response_prompt),
    )


@router.post("/safety/help", response_model=HelpActionResponse)
async def simulate_help_request(
    request: Request,
    payload: HelpRequestPayload | None = None,
) -> HelpActionResponse:
    """Simulate a child Help request (HELP_INTERRUPT or degraded fallback)."""
    coordinator = _get_dev_safety_coordinator(request)
    req = payload or HelpRequestPayload()
    try:
        result = await coordinator.request_help(reason=req.reason)
    except SafetyTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    await refresh_intelligence_context(request, trigger="help_requested")
    return HelpActionResponse(
        session_id=result.session_id,
        fsm_state=result.fsm_state,
        durable=result.durable,
        degraded=result.degraded,
        routine_paused=result.routine_paused,
        reminders_auto_resumed=result.reminders_auto_resumed,
        prompt=_serialize_prompt(result.prompt),
        faq_answer=result.faq_answer,
    )


@router.post("/safety/help/resolve", response_model=HelpActionResponse)
async def simulate_help_resolve(request: Request) -> HelpActionResponse:
    """Resolve HELP_INTERRUPT back to SESSION_ACTIVE on the paused task."""
    coordinator = _get_dev_safety_coordinator(request)
    try:
        resumed = await coordinator.resolve_help()
    except SafetyTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (AuditStorageRequiredError, PersistenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    await refresh_intelligence_context(request, trigger="help_resolved")
    return HelpActionResponse(
        session_id=resumed.id,
        fsm_state=resumed.fsm_state,
        durable=True,
        degraded=False,
        routine_paused=False,
        reminders_auto_resumed=False,
        resumed_step_id=resumed.current_step_id,
    )


@router.post("/safety/help/escalate", response_model=HelpActionResponse)
async def simulate_help_escalate(request: Request) -> HelpActionResponse:
    """Simulate unresolved Help timeout escalating to ESCALATED_HELP."""
    coordinator = _get_dev_safety_coordinator(request)
    try:
        escalated, alert_id = await coordinator.escalate_help()
    except SafetyTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (AuditStorageRequiredError, PersistenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    await refresh_intelligence_context(request, trigger="help_resolved")
    return HelpActionResponse(
        session_id=escalated.id,
        fsm_state=escalated.fsm_state,
        durable=True,
        degraded=False,
        routine_paused=True,
        reminders_auto_resumed=False,
        alert_id=alert_id,
    )


@router.post("/safety/emergency", response_model=EmergencyStatusResponse)
async def simulate_emergency_long_press(
    request: Request,
    payload: EmergencyTriggerRequest | None = None,
) -> EmergencyStatusResponse:
    """Simulate 3-second emergency long-press via ButtonSimulator."""
    button = _get_dev_button_adapter(request)
    coordinator = _get_dev_safety_coordinator(request)
    req = payload or EmergencyTriggerRequest()
    await button.press_emergency_long_press(req.hold_duration_ms)
    await refresh_intelligence_context(
        request,
        trigger="emergency_triggered",
        record_decision_always=True,
    )
    return _serialize_emergency(coordinator.get_state_view().emergency)


@router.post("/safety/emergency/acknowledge", response_model=EmergencyStatusResponse)
async def simulate_emergency_acknowledge(
    request: Request,
    payload: EmergencyAckRequest | None = None,
) -> EmergencyStatusResponse:
    """RAM-only dev acknowledgement silencing demo alarm without clearing EMERGENCY_ACTIVE."""
    coordinator = _get_dev_safety_coordinator(request)
    req = payload or EmergencyAckRequest()
    try:
        snap = await coordinator.acknowledge_emergency(
            actor_id=req.actor_id,
            actor_role=Role.ADMIN_PARENT,
        )
    except SafetyAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except SafetyTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    await refresh_intelligence_context(request, trigger="emergency_acknowledged")
    return _serialize_emergency(snap)


def _get_dev_voice_coordinator(request: Request) -> VoiceTaskCoordinator:
    settings = getattr(request.app.state, "settings", None)
    if settings is None or settings.app.environment not in (
        EnvironmentMode.DEVELOPMENT,
        EnvironmentMode.TEST,
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    voice = getattr(request.app.state, "voice_coordinator", None)
    if not isinstance(voice, VoiceTaskCoordinator):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Voice task coordinator is not initialized.",
        )
    return voice


class VoiceTurnSimRequest(BaseModel):
    """Simulator payload injecting a child speech turn into the RAM-only voice pipeline."""

    model_config = ConfigDict(extra="forbid")

    session_id: str | None = None
    utterance: str | None = Field(default=None, max_length=256)
    simulate_silence: bool = False
    simulate_stt_failure: bool = False
    simulate_mic_muted: bool = False
    simulate_mic_disconnected: bool = False


class VoicePromptSimResponse(BaseModel):
    """Spoken question prompt for the current active routine task."""

    session_id: str | None
    fsm_state: FsmState
    step_id: str | None
    step_title: str | None
    question_prompt: str
    playback_degraded: bool


class VoiceTurnSimResponse(BaseModel):
    """Deterministic outcome of a simulated child voice turn."""

    status: str
    session_id: str | None
    fsm_state: FsmState
    step_id: str | None
    step_title: str | None
    verification_status: VerificationStatus | None
    spoken_response: str
    playback_degraded: bool
    mic_state: MicState
    buffer_zeroized: bool
    intent: str | None
    retry_count: int = 0
    next_step_id: str | None = None
    next_step_title: str | None = None
    next_question_prompt: str | None = None
    session_completed: bool = False


@router.get("/voice/prompt", response_model=VoicePromptSimResponse)
async def get_dev_voice_prompt(
    request: Request,
    session_id: str | None = None,
) -> VoicePromptSimResponse:
    """Ask the child verbally about the current authoritative routine task step."""
    voice = _get_dev_voice_coordinator(request)
    controller = _get_dev_arrival_controller(request)
    step, question, playback, fsm_state = await voice.prompt_current_task(session_id=session_id)
    view = await controller.get_status(session_id=session_id)
    return VoicePromptSimResponse(
        session_id=view.session.id if view.session is not None else None,
        fsm_state=fsm_state,
        step_id=step.id if step is not None else None,
        step_title=step.title if step is not None else None,
        question_prompt=question,
        playback_degraded=playback.degraded,
    )


@router.post("/voice/turn", response_model=VoiceTurnSimResponse)
async def simulate_dev_voice_turn(
    request: Request,
    payload: VoiceTurnSimRequest,
) -> VoiceTurnSimResponse:
    """Process a simulated voice turn through RAM-only capture, STT, and deterministic FSM."""
    voice = _get_dev_voice_coordinator(request)
    audio_device = getattr(request.app.state, "audio_device", None)
    stt_provider = getattr(request.app.state, "stt_provider", None)
    speech_worker = getattr(request.app.state, "speech_worker", None)
    bus = get_event_bus(request)

    prev_connected = True
    prev_muted = False
    prev_mic_state: MicState | None = (
        speech_worker.mic_snapshot().mic_state
        if isinstance(speech_worker, SpeechWorkerService)
        else None
    )
    if isinstance(audio_device, SimulatedAudioDeviceDriver):
        prev_connected = audio_device.is_connected()
        prev_muted = audio_device.is_hardware_muted()
        audio_device.set_connected(not payload.simulate_mic_disconnected)
        audio_device.set_hardware_muted(payload.simulate_mic_muted)

    queued_before: int | None = None
    if isinstance(stt_provider, SimulatedSTTProvider):
        stt_provider.set_fail(payload.simulate_stt_failure)
        if not payload.simulate_stt_failure and not payload.simulate_mic_muted:
            queued_before = stt_provider.pending_transcript_count
            text_to_queue = "" if payload.simulate_silence else (payload.utterance or "")
            stt_provider.queue_transcript(text_to_queue, confidence=0.92 if text_to_queue else 0.0)

    try:
        frame_bytes = b"\x00" * 640 if payload.simulate_silence else (b"\x11\x22" * 320)
        outcome = await voice.process_voice_turn(frame_bytes, session_id=payload.session_id)
    finally:
        if isinstance(stt_provider, SimulatedSTTProvider):
            if queued_before is not None and stt_provider.pending_transcript_count > queued_before:
                stt_provider.discard_last_queued_transcript()
            stt_provider.set_fail(False)
        if isinstance(audio_device, SimulatedAudioDeviceDriver):
            audio_device.set_connected(prev_connected)
            audio_device.set_hardware_muted(prev_muted)
        if isinstance(speech_worker, SpeechWorkerService):
            window_open = prev_mic_state in (
                MicState.STANDBY_WAKEWORD,
                MicState.ACTIVE_LISTENING,
                MicState.PROCESSING_LOCAL,
            )
            if (
                payload.simulate_mic_muted
                and not prev_muted
                and prev_mic_state != MicState.HARDWARE_MUTED
            ):
                speech_worker.mic_controller.release_hardware_mute(window_open=window_open)
            if (
                (payload.simulate_stt_failure or payload.simulate_mic_disconnected)
                and prev_connected
                and prev_mic_state != MicState.AUDIO_FAULT
            ):
                speech_worker.mic_controller.clear_audio_fault(window_open=window_open)

    if outcome.status == "child_reported_completed" and outcome.step_id is not None:
        bus.publish(
            "StepStatusChanged",
            {
                "session_id": outcome.session_id,
                "step_id": outcome.step_id,
                "verification_status": (
                    outcome.verification_status.value
                    if outcome.verification_status is not None
                    else None
                ),
                "session_completed": outcome.session_completed,
            },
        )
    elif outcome.status == "help_requested":
        bus.publish(
            "HelpRequested",
            {
                "session_id": outcome.session_id,
                "fsm_state": outcome.fsm_state.value,
            },
        )
    elif outcome.status in ("mic_unavailable", "asr_failed"):
        bus.publish("MicStateChanged", {"mic_state": outcome.mic_state.value})

    await refresh_intelligence_context(request, trigger="voice_turn")
    return VoiceTurnSimResponse(
        status=outcome.status,
        session_id=outcome.session_id,
        fsm_state=outcome.fsm_state,
        step_id=outcome.step_id,
        step_title=outcome.step_title,
        verification_status=outcome.verification_status,
        spoken_response=outcome.spoken_response,
        playback_degraded=outcome.playback_degraded,
        mic_state=outcome.mic_state,
        buffer_zeroized=outcome.buffer_zeroized,
        intent=outcome.intent.value if outcome.intent is not None else None,
        retry_count=outcome.retry_count,
        next_step_id=outcome.next_step_id,
        next_step_title=outcome.next_step_title,
        next_question_prompt=outcome.next_question_prompt,
        session_completed=outcome.session_completed,
    )


@router.get("/safety/state", response_model=SafetyStateResponse)
async def get_dev_safety_state(request: Request) -> SafetyStateResponse:
    """Return current Help, Emergency, and storage-availability safety state."""
    coordinator = _get_dev_safety_coordinator(request)
    view = coordinator.get_state_view()
    player = coordinator.prompt_player
    played_history = (
        [
            serialized
            for prompt in player.played_prompts[-10:]
            if (serialized := _serialize_prompt(prompt)) is not None
        ]
        if isinstance(player, InMemoryStaticPromptPlayer | LocalAudioPlaybackAdapter)
        else []
    )
    resolved_last = played_history[-1] if played_history else _serialize_prompt(view.last_prompt)
    return SafetyStateResponse(
        fsm_state=view.fsm_state,
        help_active=view.help_active,
        help_escalated=view.help_escalated,
        degraded_mode=view.degraded_mode,
        storage_unavailable=view.storage_unavailable,
        emergency=_serialize_emergency(view.emergency),
        last_prompt=resolved_last,
        played_prompts=played_history,
        supported_emergency_preemption_states=list(view.supported_emergency_preemption_states),
        unsupported_mvp_states=list(view.unsupported_mvp_states),
    )
