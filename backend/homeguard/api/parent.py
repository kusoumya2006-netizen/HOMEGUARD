"""Phase 7 authenticated parent control API routes (/api/v1/*) protected by 8-domain RBAC."""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from homeguard.adapters.door.home_assistant_adapter import resolve_door_device_telemetry
from homeguard.api.events import EventBus, get_event_bus
from homeguard.api.intelligence import refresh_intelligence_context
from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import (
    ArrivalStatus,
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
    AuditStorageRequiredError,
    AuthRepository,
    BackupService,
    DoorEventRepository,
    IntelligenceRepository,
    InvalidSessionTransitionError,
    PersistenceError,
    SessionRepository,
    check_storage_healthy,
    open_encrypted_connection,
    scrub_expired_transcripts,
)
from homeguard.safety import (
    SafetyAuthorizationError,
    SafetyCoordinator,
    SafetyTransitionError,
)
from homeguard.security.dependencies import (
    get_session_store,
    require_authenticated_session,
    require_permission,
)
from homeguard.security.rbac import PermissionDomain
from homeguard.security.sessions import AuthSession

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1", tags=["parent"])

_PERM_CONFIRM_ARRIVAL = require_permission(PermissionDomain.CONFIRM_ARRIVAL, mutate=True)
_PERM_STEP_OVERRIDE = require_permission(PermissionDomain.SKIP_OR_VERIFY_STEP, mutate=True)
_PERM_PAUSE_RESUME = require_permission(PermissionDomain.PAUSE_RESUME, mutate=True)
_PERM_ACK_EMERGENCY = require_permission(PermissionDomain.ACK_EMERGENCY, mutate=True)
_PERM_CLEAR_EMERGENCY = require_permission(PermissionDomain.CLEAR_EMERGENCY, mutate=True)
_PERM_ROUTINE_MODIFY = require_permission(PermissionDomain.ROUTINE_MODIFY, mutate=True)
_PERM_BACKUP_RECOVERY = require_permission(PermissionDomain.BACKUP_AND_RECOVERY, mutate=True)
_PERM_AUDIT_READ = require_permission(PermissionDomain.ACCOUNT_AND_SECURITY, mutate=False)
_PERM_ACCOUNT_WRITE = require_permission(PermissionDomain.ACCOUNT_AND_SECURITY, mutate=True)

_DEP_CONFIRM_ARRIVAL = Annotated[AuthSession, Depends(_PERM_CONFIRM_ARRIVAL)]
_DEP_STEP_OVERRIDE = Annotated[AuthSession, Depends(_PERM_STEP_OVERRIDE)]
_DEP_PAUSE_RESUME = Annotated[AuthSession, Depends(_PERM_PAUSE_RESUME)]
_DEP_ACK_EMERGENCY = Annotated[AuthSession, Depends(_PERM_ACK_EMERGENCY)]
_DEP_CLEAR_EMERGENCY = Annotated[AuthSession, Depends(_PERM_CLEAR_EMERGENCY)]
_DEP_ROUTINE_MODIFY = Annotated[AuthSession, Depends(_PERM_ROUTINE_MODIFY)]
_DEP_BACKUP_RECOVERY = Annotated[AuthSession, Depends(_PERM_BACKUP_RECOVERY)]
_DEP_AUDIT_READ = Annotated[AuthSession, Depends(_PERM_AUDIT_READ)]
_DEP_ACCOUNT_WRITE = Annotated[AuthSession, Depends(_PERM_ACCOUNT_WRITE)]


def _client_ip(request: Request) -> str:
    return request.client.host if request.client is not None else "127.0.0.1"


def _get_session_repo(request: Request) -> SessionRepository:
    repo = getattr(request.app.state, "session_repository", None)
    if not isinstance(repo, SessionRepository):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SessionRepository not initialized.",
        )
    return repo


def _get_auth_repo(request: Request) -> AuthRepository:
    repo = getattr(request.app.state, "auth_repository", None)
    if not isinstance(repo, AuthRepository):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AuthRepository not initialized.",
        )
    return repo


def _get_arrival_controller(request: Request) -> ArrivalController:
    ctrl = getattr(request.app.state, "arrival_controller", None)
    if not isinstance(ctrl, ArrivalController):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ArrivalController not initialized.",
        )
    return ctrl


def _get_safety_coordinator(request: Request) -> SafetyCoordinator:
    coord = getattr(request.app.state, "safety_coordinator", None)
    if not isinstance(coord, SafetyCoordinator):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SafetyCoordinator not initialized.",
        )
    return coord


class ConfirmArrivalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin_key: str | None = Field(default=None, max_length=128)


class StepOverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verification_status: Literal["PARENT_VERIFIED", "UNVERIFIED"]
    reason: str = Field(default="parent_dashboard_override", min_length=1, max_length=256)


class UpsertRoutineStepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(min_length=1, max_length=64)
    step_order: int = Field(ge=1, le=50)
    title: str = Field(min_length=1, max_length=120)
    prompt_template: str = Field(min_length=1, max_length=500)
    verification_mode: VerificationStatus
    is_blocking: bool = False
    reminder_interval_sec: int = Field(default=180, ge=60, le=3600)
    max_reminders: int = Field(default=3, ge=1, le=5)
    sensor_id: str | None = Field(default=None, max_length=128)
    expected_sensor_event: str | None = Field(default=None, max_length=128)
    established_physical_fact: str | None = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def _validate_sensor_mapping(self) -> UpsertRoutineStepRequest:
        if self.verification_mode == VerificationStatus.SENSOR_VERIFIED and (
            not (self.sensor_id or "").strip()
            or not (self.expected_sensor_event or "").strip()
            or not (self.established_physical_fact or "").strip()
        ):
            raise ValueError(
                "SENSOR_VERIFIED requires non-empty sensor_id, "
                "expected_sensor_event, and established_physical_fact."
            )
        return self


class ReorderRoutineStepsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_ids: list[str] = Field(min_length=1, max_length=50)


class ClearEmergencyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    origin_key: str | None = Field(default=None, max_length=128)


class CreateRoutineRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    routine_id: str = Field(min_length=2, max_length=64)
    name: str = Field(min_length=2, max_length=120)
    initial_step_title: str = Field(
        default="Put your shoes neatly on the rack",
        min_length=2,
        max_length=120,
    )
    initial_step_prompt: str = Field(
        default="Have you put your shoes neatly on the rack?",
        min_length=2,
        max_length=500,
    )


class HouseholdCleanupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm_phrase: str = Field(min_length=1, max_length=128)
    deactivate_caregivers: bool = False
    archive_unused_routines: bool = False
    scrub_expired_transcripts: bool = False


class ActiveStepView(BaseModel):
    step_id: str
    step_order: int
    title: str
    verification_mode: VerificationStatus
    verification_status: VerificationStatus | None
    reason: str | None
    sensor_id: str | None
    expected_sensor_event: str | None
    established_physical_fact: str | None
    completed_at_utc: str | None


class ActiveSessionSnapshotResponse(BaseModel):
    session_id: str | None
    fsm_state: FsmState
    arrival_status: ArrivalStatus | None
    identity_verified: bool
    degraded_mode: bool
    degraded_error_code: str | None
    recovery_gate_state: str
    current_step_id: str | None
    routine_id: str | None
    started_at_utc: str | None
    ended_at_utc: str | None
    emergency_active: bool
    preempted_from_state: FsmState | None
    alarm_silenced: bool
    storage_unavailable: bool
    durable_persisted: bool
    alert_id: str | None
    help_active: bool
    help_escalated: bool
    mic_state: MicState
    door_adapter_health: str
    latest_door_event: dict[str, Any] | None
    door_device: dict[str, Any] | None = None
    steps: list[ActiveStepView]


@router.get("/sessions/active", response_model=ActiveSessionSnapshotResponse)
async def get_active_session_snapshot(
    request: Request,
    _session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> ActiveSessionSnapshotResponse:
    """Return authoritative live session, step verification, safety, mic, and door state."""
    controller = _get_arrival_controller(request)
    safety = _get_safety_coordinator(request)
    session_repo = _get_session_repo(request)
    status_view = await controller.get_status()
    safety_view = safety.get_state_view()
    em_snap = safety_view.emergency

    steps_view: list[ActiveStepView] = []
    session_obj = status_view.session
    session_id = session_obj.id if session_obj is not None else None
    routine_id = session_obj.routine_id if session_obj is not None else None
    started_at = session_obj.started_at_utc if session_obj is not None else None
    ended_at = session_obj.ended_at_utc if session_obj is not None else None

    if session_id is not None and routine_id is not None:
        try:
            task_steps, step_states = await asyncio.to_thread(
                lambda: (
                    session_repo.get_routine_steps(routine_id),
                    session_repo.get_session_step_states(session_id),
                )
            )
            states = {st.step_id: st for st in step_states}
            for step in task_steps:
                st = states.get(step.id)
                steps_view.append(
                    ActiveStepView(
                        step_id=step.id,
                        step_order=step.step_order,
                        title=step.title,
                        verification_mode=step.verification_mode,
                        verification_status=st.verification_status if st is not None else None,
                        reason=st.reason if st is not None else None,
                        sensor_id=step.sensor_id,
                        expected_sensor_event=step.expected_sensor_event,
                        established_physical_fact=step.established_physical_fact,
                        completed_at_utc=st.completed_at_utc if st is not None else None,
                    )
                )
        except PersistenceError:
            steps_view = []

    speech_worker = getattr(request.app.state, "speech_worker", None)
    mic_state = (
        speech_worker.mic_snapshot().mic_state
        if speech_worker is not None and hasattr(speech_worker, "mic_snapshot")
        else MicState.CAPTURE_INACTIVE
    )

    door_adapter = getattr(request.app.state, "door_adapter", None)
    door_health = "unknown"
    if door_adapter is not None and hasattr(door_adapter, "health_check"):
        try:
            health_res = await door_adapter.health_check()
            nested_state = getattr(health_res, "health_state", None)
            if nested_state is not None:
                door_health = str(getattr(nested_state, "value", nested_state))
            else:
                door_health = str(getattr(health_res, "value", health_res))
        except Exception:
            door_health = "offline"

    latest_door: dict[str, Any] | None = None
    door_repo = getattr(request.app.state, "door_repository", None)
    if isinstance(door_repo, DoorEventRepository):
        try:
            ev = await asyncio.to_thread(door_repo.get_latest_door_event)
            if ev is not None:
                latest_door = {
                    "event_id": ev.id,
                    "event_type": ev.event_type,
                    "disposition": ev.disposition,
                    "occurred_at_utc": ev.occurred_at_utc,
                }
        except PersistenceError:
            latest_door = None

    recovery_coord = getattr(request.app.state, "recovery_coordinator", None)
    recovery_gate_state = (
        recovery_coord.state.value
        if recovery_coord is not None and hasattr(recovery_coord, "state")
        else ("DEGRADED_RECOVERY_MODE" if status_view.degraded_mode else "NORMAL_OPERATION")
    )

    door_device_tel = await resolve_door_device_telemetry(request.app.state)

    return ActiveSessionSnapshotResponse(
        session_id=session_id,
        fsm_state=safety_view.fsm_state if em_snap.active else status_view.fsm_state,
        arrival_status=status_view.arrival_status,
        identity_verified=status_view.identity_verified,
        degraded_mode=status_view.degraded_mode,
        degraded_error_code=status_view.degraded_error_code,
        recovery_gate_state=recovery_gate_state,
        current_step_id=status_view.current_step.id if status_view.current_step else None,
        routine_id=routine_id,
        started_at_utc=started_at,
        ended_at_utc=ended_at,
        emergency_active=em_snap.active,
        preempted_from_state=em_snap.preempted_from_state,
        alarm_silenced=em_snap.alarm_silenced,
        storage_unavailable=em_snap.storage_unavailable,
        durable_persisted=em_snap.durable_persisted,
        alert_id=em_snap.alert_id,
        help_active=safety_view.help_active,
        help_escalated=safety_view.help_escalated,
        mic_state=mic_state,
        door_adapter_health=door_health,
        latest_door_event=latest_door,
        door_device=door_device_tel,
        steps=steps_view,
    )


@router.post("/sessions/{session_id}/confirm-arrival")
async def confirm_arrival(
    session_id: str,
    payload: ConfirmArrivalRequest,
    request: Request,
    session: _DEP_CONFIRM_ARRIVAL,
) -> dict[str, Any]:
    """Upgrade an arrival session to PARENT_CONFIRMED via authenticated parent/caregiver."""
    controller = _get_arrival_controller(request)
    bus: EventBus = get_event_bus(request)
    try:
        updated = await controller.confirm_arrival_by_parent(
            session_id=session_id,
            actor_id=session.account_id,
            actor_role=session.role,
            origin_key=payload.origin_key,
        )
    except ParentAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except InvalidSessionTransitionError as exc:
        await refresh_intelligence_context(
            request,
            trigger="late_confirmation_attempt",
            late_confirmation_attempt=True,
            record_decision_always=True,
        )
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except DegradedRecoveryHaltedError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc

    bus.publish(
        "ArrivalStateChanged",
        {
            "session_id": updated.id,
            "arrival_status": updated.arrival_status.value,
            "fsm_state": updated.fsm_state.value,
            "identity_verified": True,
        },
    )
    await refresh_intelligence_context(
        request,
        trigger="parent_confirm_arrival",
        record_decision_always=True,
    )
    return {
        "session_id": updated.id,
        "arrival_status": updated.arrival_status.value,
        "fsm_state": updated.fsm_state.value,
        "identity_verified": True,
    }


@router.post("/sessions/{session_id}/steps/{step_id}/override")
async def override_step(
    session_id: str,
    step_id: str,
    payload: StepOverrideRequest,
    request: Request,
    session: _DEP_STEP_OVERRIDE,
) -> dict[str, Any]:
    """Explicitly mark a step PARENT_VERIFIED or UNVERIFIED by an authorized parent."""
    controller = _get_arrival_controller(request)
    safety = _get_safety_coordinator(request)
    if safety.is_emergency_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Operation blocked while EMERGENCY_ACTIVE is locked.",
        )
    if controller.is_degraded:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Storage is in DEGRADED_RECOVERY_MODE.",
        )
    repo = _get_session_repo(request)
    bus = get_event_bus(request)
    if payload.verification_status == "PARENT_VERIFIED":
        intel_repo = getattr(request.app.state, "intelligence_repository", None)
        if isinstance(intel_repo, IntelligenceRepository):
            allowed, block_reason = await asyncio.to_thread(
                intel_repo.check_step_completion_allowed,
                session_repo=repo,
                session_id=session_id,
                step_id=step_id,
                emergency_active=safety.is_emergency_active,
            )
            if not allowed:
                await refresh_intelligence_context(request, trigger="step_override_blocked")
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=block_reason or "Routine step is currently blocked.",
                )
    try:
        res = await asyncio.to_thread(
            repo.override_step_by_parent,
            session_id=session_id,
            step_id=step_id,
            verification_status=VerificationStatus(payload.verification_status),
            reason=payload.reason,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc

    controller.sync_persisted_session_state(
        session_id=res.session.id,
        fsm_state=res.session.fsm_state,
        ended=res.session_completed,
    )
    scheduler = getattr(request.app.state, "reminder_scheduler", None)
    if scheduler is not None and hasattr(scheduler, "cancel_step_or_session"):
        scheduler.cancel_step_or_session(
            session_id=res.session.id,
            step_id=None if res.session_completed else step_id,
        )

    bus.publish(
        "StepStatusChanged",
        {
            "session_id": res.session.id,
            "step_id": step_id,
            "verification_status": res.step_state.verification_status.value,
            "fsm_state": res.session.fsm_state.value,
            "session_completed": res.session_completed,
        },
    )
    await refresh_intelligence_context(
        request,
        trigger="step_override",
        record_decision_always=True,
    )
    return {
        "session_id": res.session.id,
        "step_id": step_id,
        "verification_status": res.step_state.verification_status.value,
        "fsm_state": res.session.fsm_state.value,
        "current_step_id": res.session.current_step_id,
        "session_completed": res.session_completed,
    }


@router.post("/sessions/{session_id}/pause")
async def pause_session(
    session_id: str,
    request: Request,
    session: _DEP_PAUSE_RESUME,
) -> dict[str, Any]:
    """Enter PARENT_PAUSED monitoring hold cleanly."""
    controller = _get_arrival_controller(request)
    safety = _get_safety_coordinator(request)
    if safety.is_emergency_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Operation blocked while EMERGENCY_ACTIVE is locked.",
        )
    if controller.is_degraded:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Storage is in DEGRADED_RECOVERY_MODE.",
        )
    repo = _get_session_repo(request)
    bus = get_event_bus(request)
    try:
        updated = await asyncio.to_thread(
            repo.set_parent_paused,
            session_id=session_id,
            paused=True,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc

    controller.sync_persisted_session_state(
        session_id=updated.id,
        fsm_state=updated.fsm_state,
        ended=False,
    )
    bus.publish(
        "ArrivalStateChanged",
        {
            "session_id": updated.id,
            "arrival_status": updated.arrival_status.value,
            "fsm_state": updated.fsm_state.value,
        },
    )
    await refresh_intelligence_context(request, trigger="session_paused")
    return {"session_id": updated.id, "fsm_state": updated.fsm_state.value}


@router.post("/sessions/{session_id}/resume")
async def resume_session(
    session_id: str,
    request: Request,
    session: _DEP_PAUSE_RESUME,
) -> dict[str, Any]:
    """Resume active routine monitoring from PARENT_PAUSED."""
    controller = _get_arrival_controller(request)
    safety = _get_safety_coordinator(request)
    if safety.is_emergency_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Operation blocked while EMERGENCY_ACTIVE is locked.",
        )
    if controller.is_degraded:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Storage is in DEGRADED_RECOVERY_MODE.",
        )
    repo = _get_session_repo(request)
    bus = get_event_bus(request)
    try:
        updated = await asyncio.to_thread(
            repo.set_parent_paused,
            session_id=session_id,
            paused=False,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc

    controller.sync_persisted_session_state(
        session_id=updated.id,
        fsm_state=updated.fsm_state,
        ended=False,
    )
    bus.publish(
        "ArrivalStateChanged",
        {
            "session_id": updated.id,
            "arrival_status": updated.arrival_status.value,
            "fsm_state": updated.fsm_state.value,
        },
    )
    await refresh_intelligence_context(request, trigger="session_resumed")
    return {"session_id": updated.id, "fsm_state": updated.fsm_state.value}


@router.post("/alerts/{alert_id}/ack-emergency")
async def ack_emergency(
    alert_id: str,
    request: Request,
    session: _DEP_ACK_EMERGENCY,
) -> dict[str, Any]:
    """Acknowledge and silence emergency chime in RAM without clearing EMERGENCY_ACTIVE."""
    safety = _get_safety_coordinator(request)
    bus = get_event_bus(request)
    current = safety.get_state_view().emergency
    if current.alert_id is not None and current.alert_id != alert_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    try:
        snap = await safety.acknowledge_emergency(
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except SafetyAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except SafetyTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    bus.publish(
        "EmergencyTriggered",
        {
            "emergency_active": True,
            "alarm_silenced": snap.alarm_silenced,
            "alert_id": snap.alert_id,
            "storage_unavailable": snap.storage_unavailable,
        },
    )
    return {
        "emergency_active": snap.active,
        "alarm_silenced": snap.alarm_silenced,
        "alert_id": snap.alert_id,
        "acknowledged_by": snap.acknowledged_by,
        "storage_unavailable": snap.storage_unavailable,
    }


@router.post("/alerts/{alert_id}/clear-emergency")
async def clear_emergency(
    alert_id: str,
    payload: ClearEmergencyRequest,
    request: Request,
    session: _DEP_CLEAR_EMERGENCY,
) -> dict[str, Any]:
    """Clear EMERGENCY_ACTIVE solely via ADMIN_PARENT + <=5m step-up + durable AUDIT_LOGS."""
    safety = _get_safety_coordinator(request)
    bus = get_event_bus(request)
    current = safety.get_state_view().emergency
    if current.alert_id is not None and current.alert_id != alert_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    try:
        snap = await safety.clear_emergency(
            actor_id=session.account_id,
            actor_role=session.role,
            origin_key=payload.origin_key,
        )
    except SafetyAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except SafetyTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except AuditStorageRequiredError as exc:
        bus.publish("StorageFaultChanged", {"storage_unavailable": True})
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error_code": "AUDIT_STORAGE_REQUIRED", "message": str(exc)},
        ) from exc
    except PersistenceError as exc:
        bus.publish("StorageFaultChanged", {"storage_unavailable": True})
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc

    bus.publish(
        "EmergencyTriggered",
        {"emergency_active": False, "alarm_silenced": False, "alert_id": None},
    )
    await refresh_intelligence_context(
        request,
        trigger="emergency_cleared",
        record_decision_always=True,
    )
    return {
        "emergency_active": snap.active,
        "fsm_state": snap.fsm_state.value,
    }


@router.get("/routines")
async def list_routines(
    request: Request,
    _session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> list[dict[str, Any]]:
    """List routines and ordered TASK_STEPS with sensor verification mappings."""
    repo = _get_session_repo(request)
    try:
        routines = await asyncio.to_thread(repo.list_routines)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage unavailable: {exc.error_code}",
        ) from exc
    return [
        {
            "id": routine.id,
            "child_id": routine.child_id,
            "name": routine.name,
            "window_start_local": routine.window_start_local,
            "window_end_local": routine.window_end_local,
            "cutoff_local": routine.cutoff_local,
            "active": routine.active,
            "steps": [
                {
                    "id": step.id,
                    "step_order": step.step_order,
                    "title": step.title,
                    "prompt_template": step.prompt_template,
                    "verification_mode": step.verification_mode.value,
                    "is_blocking": step.is_blocking,
                    "reminder_interval_sec": step.reminder_interval_sec,
                    "max_reminders": step.max_reminders,
                    "sensor_id": step.sensor_id,
                    "expected_sensor_event": step.expected_sensor_event,
                    "established_physical_fact": step.established_physical_fact,
                }
                for step in steps
            ],
        }
        for routine, steps in routines
    ]


@router.post("/routines")
async def create_routine(
    payload: CreateRoutineRequest,
    request: Request,
    session: _DEP_ROUTINE_MODIFY,
) -> dict[str, Any]:
    """Create a new household routine with one initial step (ADMIN_PARENT)."""
    repo = _get_session_repo(request)
    try:
        routine, steps = await asyncio.to_thread(
            repo.create_routine,
            routine_id=payload.routine_id,
            name=payload.name,
            initial_step_title=payload.initial_step_title,
            initial_step_prompt=payload.initial_step_prompt,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except PersistenceError as exc:
        if exc.error_code == "ROUTINE_ALREADY_EXISTS":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return {
        "id": routine.id,
        "child_id": routine.child_id,
        "name": routine.name,
        "window_start_local": routine.window_start_local,
        "window_end_local": routine.window_end_local,
        "cutoff_local": routine.cutoff_local,
        "active": routine.active,
        "steps": [
            {
                "id": st.id,
                "step_order": st.step_order,
                "title": st.title,
                "prompt_template": st.prompt_template,
                "verification_mode": st.verification_mode.value,
                "is_blocking": st.is_blocking,
                "reminder_interval_sec": st.reminder_interval_sec,
                "max_reminders": st.max_reminders,
                "sensor_id": st.sensor_id,
                "expected_sensor_event": st.expected_sensor_event,
                "established_physical_fact": st.established_physical_fact,
            }
            for st in steps
        ],
    }


@router.post("/routines/{routine_id}/archive")
async def archive_routine(
    routine_id: str,
    request: Request,
    session: _DEP_ROUTINE_MODIFY,
) -> dict[str, Any]:
    """Soft-archive a household routine while preserving historical session evidence."""
    repo = _get_session_repo(request)
    try:
        routine = await asyncio.to_thread(
            repo.set_routine_active,
            routine_id=routine_id,
            active=False,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PersistenceError as exc:
        if exc.error_code in {"LAST_ACTIVE_ROUTINE_PROTECTED", "ACTIVE_SESSION_USING_ROUTINE"}:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return {"id": routine.id, "name": routine.name, "active": routine.active}


@router.post("/routines/{routine_id}/unarchive")
async def unarchive_routine(
    routine_id: str,
    request: Request,
    session: _DEP_ROUTINE_MODIFY,
) -> dict[str, Any]:
    """Restore an archived household routine to active status."""
    repo = _get_session_repo(request)
    try:
        routine = await asyncio.to_thread(
            repo.set_routine_active,
            routine_id=routine_id,
            active=True,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return {"id": routine.id, "name": routine.name, "active": routine.active}


@router.delete("/routines/{routine_id}")
async def delete_routine(
    routine_id: str,
    request: Request,
    session: _DEP_ROUTINE_MODIFY,
) -> dict[str, Any]:
    """Delete an unreferenced routine cleanly while protecting historical session evidence."""
    repo = _get_session_repo(request)
    try:
        await asyncio.to_thread(
            repo.delete_routine,
            routine_id=routine_id,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PersistenceError as exc:
        if exc.error_code in {
            "LAST_ACTIVE_ROUTINE_PROTECTED",
            "ROUTINE_HAS_HISTORICAL_EVIDENCE",
        }:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return {"deleted_routine_id": routine_id, "deleted": True}


@router.post("/routines/{routine_id}/steps")
async def upsert_routine_step(
    routine_id: str,
    payload: UpsertRoutineStepRequest,
    request: Request,
    session: _DEP_ROUTINE_MODIFY,
) -> dict[str, Any]:
    """Create or update a routine step while enforcing strict SENSOR_VERIFIED mappings."""
    repo = _get_session_repo(request)
    try:
        step = await asyncio.to_thread(
            repo.upsert_routine_step,
            routine_id=routine_id,
            step_id=payload.step_id,
            step_order=payload.step_order,
            title=payload.title,
            prompt_template=payload.prompt_template,
            verification_mode=payload.verification_mode,
            is_blocking=payload.is_blocking,
            reminder_interval_sec=payload.reminder_interval_sec,
            max_reminders=payload.max_reminders,
            sensor_id=payload.sensor_id,
            expected_sensor_event=payload.expected_sensor_event,
            established_physical_fact=payload.established_physical_fact,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except PersistenceError as exc:
        if exc.error_code == "STEP_ORDER_CONFLICT":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc

    return {
        "id": step.id,
        "routine_id": step.routine_id,
        "step_order": step.step_order,
        "title": step.title,
        "verification_mode": step.verification_mode.value,
        "sensor_id": step.sensor_id,
        "expected_sensor_event": step.expected_sensor_event,
        "established_physical_fact": step.established_physical_fact,
    }


@router.delete("/routines/{routine_id}/steps/{step_id}")
async def delete_routine_step(
    routine_id: str,
    step_id: str,
    request: Request,
    session: _DEP_ROUTINE_MODIFY,
) -> dict[str, Any]:
    """Delete an unreferenced routine step without erasing historical evidence."""
    repo = _get_session_repo(request)
    try:
        steps = await asyncio.to_thread(
            repo.delete_routine_step,
            routine_id=routine_id,
            step_id=step_id,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except PersistenceError as exc:
        if exc.error_code in {"LAST_STEP_PROTECTED", "STEP_HAS_HISTORICAL_EVIDENCE"}:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc

    return {
        "routine_id": routine_id,
        "deleted_step_id": step_id,
        "steps": [
            {
                "id": step.id,
                "step_order": step.step_order,
                "title": step.title,
                "verification_mode": step.verification_mode.value,
            }
            for step in steps
        ],
    }


@router.post("/routines/{routine_id}/steps/reorder")
async def reorder_routine_steps(
    routine_id: str,
    payload: ReorderRoutineStepsRequest,
    request: Request,
    session: _DEP_ROUTINE_MODIFY,
) -> dict[str, Any]:
    """Atomically reorder steps in a household routine."""
    repo = _get_session_repo(request)
    try:
        steps = await asyncio.to_thread(
            repo.reorder_routine_steps,
            routine_id=routine_id,
            step_ids=payload.step_ids,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc

    return {
        "routine_id": routine_id,
        "steps": [
            {
                "id": step.id,
                "step_order": step.step_order,
                "title": step.title,
                "verification_mode": step.verification_mode.value,
            }
            for step in steps
        ],
    }


@router.post("/backups/export")
async def export_backup(
    request: Request,
    session: _DEP_BACKUP_RECOVERY,
) -> dict[str, Any]:
    """Create an encrypted SQLCipher backup (ADMIN_PARENT + <=5m step-up + CSRF)."""
    backup_service = getattr(request.app.state, "backup_service", None)
    if not isinstance(backup_service, BackupService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="BackupService not initialized.",
        )
    auth_repo = _get_auth_repo(request)
    try:
        def _run_export() -> Any:
            art = backup_service.create_backup()
            auth_repo.append_audit_log(
                actor_id=session.account_id,
                actor_role=session.role,
                source_ip=_client_ip(request),
                action="BACKUP_EXPORTED",
                target_id=art.backup_id,
                before_state={},
                after_state={"scrubbed_rows": art.scrub_result.scrubbed_rows},
                outcome="OK",
            )
            return art

        artifact = await asyncio.to_thread(_run_export)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Backup export failed: {exc.error_code}",
        ) from exc
    log_diagnostic(
        logger,
        logging.INFO,
        "db_backup_exported",
        fields={"backup_id": artifact.backup_id, "outcome": "succeeded"},
    )
    return {
        "backup_id": artifact.backup_id,
        "scrubbed_rows": artifact.scrub_result.scrubbed_rows,
    }


@router.get("/audit-logs")
async def list_audit_logs(
    request: Request,
    _session: _DEP_AUDIT_READ,
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict[str, Any]]:
    """Return immutable parent/system AUDIT_LOGS entries (ADMIN_PARENT + <=5m step-up)."""
    repo = _get_auth_repo(request)
    try:
        records = await asyncio.to_thread(repo.list_audit_logs, limit=limit)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage unavailable: {exc.error_code}",
        ) from exc
    return [
        {
            "event_id": r.event_id,
            "timestamp_utc": r.timestamp_utc,
            "actor_id": r.actor_id,
            "actor_role": r.actor_role,
            "source_ip": r.source_ip,
            "action": r.action,
            "target_id": r.target_id,
            "outcome": r.outcome,
        }
        for r in records
    ]


@router.post("/recovery/authorize")
async def authorize_operational_recovery(
    request: Request,
    session: _DEP_BACKUP_RECOVERY,
) -> dict[str, Any]:
    """Run the 3-gate DEGRADED_RECOVERY_MODE -> IDLE operational recovery check."""
    recovery_coord = getattr(request.app.state, "recovery_coordinator", None)
    bus = get_event_bus(request)
    safety = _get_safety_coordinator(request)
    is_emerg = safety.get_state_view().emergency.active
    if recovery_coord is not None and hasattr(recovery_coord, "authorize_and_reconcile"):
        try:
            report = await recovery_coord.authorize_and_reconcile(
                actor_id=session.account_id,
                actor_role=session.role,
                source_ip=_client_ip(request),
                block_if_emergency_active=is_emerg,
            )
        except PersistenceError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"error_code": exc.error_code, "message": str(exc)},
            ) from exc
        bus.publish(
            "RecoveryGateChanged",
            {
                "recovery_gate_state": report.recovery_gate_state.value,
                "closed_sessions": report.closed_sessions,
                "cancelled_reminders": report.cancelled_reminders,
            },
        )
        return {
            "recovery_gate_state": report.recovery_gate_state.value,
            "closed_sessions": report.closed_sessions,
            "cancelled_reminders": report.cancelled_reminders,
        }

    # Pre-Phase 8 fallback: verify StorageHealthProbe directly when coordinator absent.
    db_path = getattr(request.app.state, "db_path", None)
    key_provider = getattr(request.app.state, "key_provider", None)
    writer = getattr(request.app.state, "writer_coordinator", None)
    settings = request.app.state.settings
    if db_path is None or key_provider is None or writer is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Storage health subsystems not initialized.",
        )
    probe = await asyncio.to_thread(
        check_storage_healthy,
        db_path,
        key_provider.get_primary_dek(),
        writer_lock=writer,
        environment=settings.app.environment,
        max_usage_ratio=settings.persistence.storage_critical_usage_ratio,
    )
    if not (probe.healthy and probe.recovery_ready and probe.capacity_ok):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage health check failed: {probe.detail_code}",
        )
    return {
        "recovery_gate_state": "SESSION_RECONCILIATION_COMPLETE",
        "closed_sessions": 0,
        "cancelled_reminders": 0,
    }


@router.get("/sessions")
async def list_sessions_history(
    request: Request,
    _session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
    limit: int = Query(default=50, ge=1, le=200),
) -> list[dict[str, Any]]:
    """Return read-only completed and active session history with protection metadata."""
    repo = _get_session_repo(request)
    try:
        return await asyncio.to_thread(repo.list_session_history, limit=limit)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage unavailable: {exc.error_code}",
        ) from exc


@router.get("/privacy/overview")
async def get_privacy_overview(
    request: Request,
    _session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> dict[str, Any]:
    """Return Data & Privacy Centre transparency disclosures and non-sensitive counts."""
    repo = _get_session_repo(request)
    try:
        return await asyncio.to_thread(repo.get_data_privacy_overview)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage unavailable: {exc.error_code}",
        ) from exc


@router.post("/privacy/household-cleanup")
async def execute_household_governance_cleanup(
    payload: HouseholdCleanupRequest,
    request: Request,
    session: _DEP_ACCOUNT_WRITE,
) -> dict[str, Any]:
    """Controlled household data governance action (ADMIN_PARENT + step-up + typed confirm).

    Preserves immutable AUDIT_LOGS, historical SESSIONS/SAFETY records, and active ADMIN_PARENT.
    """
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an active administrator parent can perform household governance cleanup.",
        )
    if payload.confirm_phrase.strip().upper() != "CONFIRM HOUSEHOLD CLEANUP":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Type 'CONFIRM HOUSEHOLD CLEANUP' explicitly to authorize cleanup.",
        )
    if not (
        payload.deactivate_caregivers
        or payload.archive_unused_routines
        or payload.scrub_expired_transcripts
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Select at least one governance action.",
        )

    auth_repo = _get_auth_repo(request)
    session_repo = _get_session_repo(request)
    session_store = get_session_store(request)
    pending_store = getattr(request.app.state, "pending_totp_store", None)
    client_ip = _client_ip(request)

    deactivated_caregivers: list[str] = []
    revoked_sessions = 0
    if payload.deactivate_caregivers:
        accounts = await asyncio.to_thread(auth_repo.list_accounts, include_inactive=False)
        for acct in accounts:
            if acct.role == Role.CAREGIVER and acct.id != session.account_id:
                await asyncio.to_thread(
                    auth_repo.deactivate_account,
                    target_account_id=acct.id,
                    actor_id=session.account_id,
                    actor_role=session.role,
                    source_ip=client_ip,
                )
                revoked_sessions += session_store.revoke_account_sessions(acct.id)
                if pending_store is not None and hasattr(pending_store, "discard"):
                    pending_store.discard(acct.id)
                deactivated_caregivers.append(acct.username)

    archived_routines: list[str] = []
    if payload.archive_unused_routines:
        routines = await asyncio.to_thread(session_repo.list_routines)
        active_routines = [r for r, _ in routines if r.active]
        for routine, _steps in routines:
            if (
                routine.active
                and routine.id != "routine-demo-arrival"
                and len(active_routines) - len(archived_routines) > 1
            ):
                try:
                    await asyncio.to_thread(
                        session_repo.set_routine_active,
                        routine_id=routine.id,
                        active=False,
                        actor_id=session.account_id,
                        actor_role=session.role,
                        source_ip=client_ip,
                    )
                    archived_routines.append(routine.id)
                except PersistenceError:
                    continue

    scrubbed_rows = 0
    if payload.scrub_expired_transcripts:
        db_path = getattr(request.app.state, "db_path", None)
        key_provider = getattr(request.app.state, "key_provider", None)
        writer = getattr(request.app.state, "writer_coordinator", None)
        if db_path is not None and key_provider is not None:
            def _run_scrub() -> int:
                conn = open_encrypted_connection(db_path, key_provider.get_primary_dek())
                try:
                    return scrub_expired_transcripts(conn, writer_lock=writer).scrubbed_rows
                finally:
                    conn.close()

            scrubbed_rows = await asyncio.to_thread(_run_scrub)

    await asyncio.to_thread(
        auth_repo.append_audit_log,
        actor_id=session.account_id,
        actor_role=session.role,
        source_ip=client_ip,
        action="HOUSEHOLD_DATA_GOVERNANCE",
        target_id="household",
        before_state={},
        after_state={
            "deactivated_caregivers_count": len(deactivated_caregivers),
            "archived_routines_count": len(archived_routines),
            "scrubbed_rows": scrubbed_rows,
        },
        outcome="OK",
    )
    return {
        "status": "completed",
        "deactivated_caregivers": deactivated_caregivers,
        "revoked_sessions": revoked_sessions,
        "archived_routines": archived_routines,
        "scrubbed_expired_transcript_rows": scrubbed_rows,
        "preserved": [
            "Immutable AUDIT_LOGS trail",
            "Completed session and safety evidence",
            "Current ADMIN_PARENT account",
        ],
    }
