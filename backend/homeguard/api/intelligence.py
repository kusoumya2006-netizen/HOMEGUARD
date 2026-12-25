"""Authenticated REST API routes for HOMEGUARD Contextual Intelligence & Household Policies."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import asdict
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from homeguard.api.events import get_event_bus
from homeguard.intelligence import ContextualIntelligenceEngine, serialize_context_summary
from homeguard.orchestrator import (
    DegradedRecoveryHaltedError,
    ParentAuthorizationError,
)
from homeguard.persistence import InvalidSessionTransitionError, PersistenceError
from homeguard.persistence.intelligence_repository import StepConditionType
from homeguard.security.dependencies import require_authenticated_session, require_permission
from homeguard.security.rbac import PermissionDomain
from homeguard.security.sessions import AuthSession

router = APIRouter(prefix="/api/v1/intelligence", tags=["intelligence"])

_PERM_CONFIRM_ARRIVAL = require_permission(PermissionDomain.CONFIRM_ARRIVAL, mutate=True)
_PERM_ROUTINE_MODIFY = require_permission(PermissionDomain.ROUTINE_MODIFY, mutate=True)
_PERM_ACCOUNT_WRITE = require_permission(PermissionDomain.ACCOUNT_AND_SECURITY, mutate=True)

_DEP_AUTH = Annotated[AuthSession, Depends(require_authenticated_session)]
_DEP_CONFIRM = Annotated[AuthSession, Depends(_PERM_CONFIRM_ARRIVAL)]
_DEP_ROUTINE_MODIFY = Annotated[AuthSession, Depends(_PERM_ROUTINE_MODIFY)]
_DEP_ADMIN_WRITE = Annotated[AuthSession, Depends(_PERM_ACCOUNT_WRITE)]


def _get_intelligence_engine(request: Request) -> ContextualIntelligenceEngine:
    engine = getattr(request.app.state, "intelligence_engine", None)
    if not isinstance(engine, ContextualIntelligenceEngine):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ContextualIntelligenceEngine not initialized.",
        )
    return engine


async def refresh_intelligence_context(
    request: Request,
    *,
    trigger: str,
    late_confirmation_attempt: bool = False,
    record_decision_always: bool = False,
    error_detail: str | None = None,
) -> None:
    """Safely re-evaluate contextual intelligence after route transitions."""
    engine = getattr(request.app.state, "intelligence_engine", None)
    if not isinstance(engine, ContextualIntelligenceEngine):
        return
    if error_detail is not None:
        engine.record_event_processing_error(error_detail)
    with suppress(Exception):
        await engine.evaluate_context(
            trigger=trigger,
            late_confirmation_attempt=late_confirmation_attempt,
            record_decision_always=record_decision_always,
        )


class UpdatePolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    require_parent_confirm_for_routine: bool | None = None
    allow_automatic_unlock: bool | None = None
    arrival_confirm_timeout_sec: int | None = Field(default=None, ge=30, le=3600)
    routine_overdue_threshold_sec: int | None = Field(default=None, ge=30, le=14400)
    reminder_interval_sec: int | None = Field(default=None, ge=60, le=3600)
    max_reminders: int | None = Field(default=None, ge=1, le=5)
    auto_start_routine_on_confirmed_arrival: bool | None = None
    auto_escalate_unconfirmed_arrival: bool | None = None
    auto_pause_blocked_routine: bool | None = None
    privacy_mode: str | None = Field(default=None, max_length=64)
    session_retention_days: int | None = Field(default=None, ge=1, le=365)
    notification_preferences: dict[str, bool] | None = None

    @model_validator(mode="after")
    def _enforce_no_auto_unlock(self) -> UpdatePolicyRequest:
        if self.allow_automatic_unlock is True:
            raise ValueError(
                "Automatic lock unlocking is prohibited by HOMEGUARD safety policy."
            )
        return self


class UpsertStepRuleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    depends_on_step_id: str | None = Field(default=None, max_length=64)
    requires_parent_confirmation: bool = False
    overdue_after_sec: int = Field(default=900, ge=30, le=14400)
    condition_type: StepConditionType = "ALWAYS"
    condition_value: dict[str, Any] = Field(default_factory=dict)


class ActionDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["APPROVE", "REJECT"]


class ExceptionDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["ACKNOWLEDGED", "RESOLVED", "DISMISSED"]
    note: str | None = Field(default=None, max_length=256)


@router.get("/context")
async def get_intelligence_context(
    request: Request,
    _session: _DEP_AUTH,
) -> dict[str, Any]:
    """Return correlated household signals, exceptions, step gates, actions, & policy."""
    engine = _get_intelligence_engine(request)
    try:
        summary = await engine.evaluate_context(trigger="api_fetch")
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return serialize_context_summary(summary)


@router.post("/evaluate")
async def trigger_intelligence_evaluation(
    request: Request,
    _session: _DEP_CONFIRM,
) -> dict[str, Any]:
    """Force an audited contextual intelligence evaluation cycle."""
    engine = _get_intelligence_engine(request)
    try:
        summary = await engine.evaluate_context(
            trigger="manual_parent_evaluate",
            record_decision_always=True,
        )
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return serialize_context_summary(summary)


@router.get("/policies")
async def get_household_policy(
    request: Request,
    _session: _DEP_AUTH,
) -> dict[str, Any]:
    """Return the active parent-controlled household policy."""
    engine = _get_intelligence_engine(request)
    try:
        policy = await asyncio.to_thread(engine.get_policy)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return asdict(policy)


@router.put("/policies")
async def update_household_policy(
    payload: UpdatePolicyRequest,
    request: Request,
    session: _DEP_ADMIN_WRITE,
) -> dict[str, Any]:
    """Update household policy under ADMIN_PARENT + CSRF + <=5m step-up authorization."""
    engine = _get_intelligence_engine(request)
    client_ip = request.client.host if request.client is not None else "127.0.0.1"
    try:
        updated = await asyncio.to_thread(
            engine.repository.update_policy,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=client_ip,
            require_parent_confirm_for_routine=payload.require_parent_confirm_for_routine,
            arrival_confirm_timeout_sec=payload.arrival_confirm_timeout_sec,
            routine_overdue_threshold_sec=payload.routine_overdue_threshold_sec,
            reminder_interval_sec=payload.reminder_interval_sec,
            max_reminders=payload.max_reminders,
            auto_start_routine_on_confirmed_arrival=(
                payload.auto_start_routine_on_confirmed_arrival
            ),
            auto_escalate_unconfirmed_arrival=payload.auto_escalate_unconfirmed_arrival,
            auto_pause_blocked_routine=payload.auto_pause_blocked_routine,
            privacy_mode=payload.privacy_mode,
            session_retention_days=payload.session_retention_days,
            notification_preferences=payload.notification_preferences,
        )
        summary = await engine.evaluate_context(
            trigger="policy_updated",
            record_decision_always=True,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return {"policy": asdict(updated), "context": serialize_context_summary(summary)}


@router.put("/steps/{step_id}/rule")
async def upsert_task_step_rule(
    step_id: str,
    payload: UpsertStepRuleRequest,
    request: Request,
    session: _DEP_ROUTINE_MODIFY,
) -> dict[str, Any]:
    """Attach prerequisite, parent confirmation, or overdue rule to a routine step."""
    engine = _get_intelligence_engine(request)
    try:
        rule = await asyncio.to_thread(
            engine.repository.upsert_step_rule,
            step_id=step_id,
            depends_on_step_id=payload.depends_on_step_id,
            requires_parent_confirmation=payload.requires_parent_confirmation,
            overdue_after_sec=payload.overdue_after_sec,
            condition_type=payload.condition_type,
            condition_value=payload.condition_value,
            actor_id=session.account_id,
            actor_role=session.role,
        )
        summary = await engine.evaluate_context(
            trigger="step_rule_updated",
            record_decision_always=True,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return {"rule": asdict(rule), "context": serialize_context_summary(summary)}


@router.post("/actions/{action_id}/decide")
async def decide_orchestrated_action(
    action_id: str,
    payload: ActionDecisionRequest,
    request: Request,
    session: _DEP_CONFIRM,
) -> dict[str, Any]:
    """Approve or reject a pending orchestrated action with audited parent intervention."""
    engine = _get_intelligence_engine(request)
    bus = get_event_bus(request)
    try:
        action, summary = await engine.handle_parent_intervention_on_action(
            action_id=action_id,
            decision=payload.decision,
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ParentAuthorizationError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except InvalidSessionTransitionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (DegradedRecoveryHaltedError, PersistenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    if action.action_type == "REQUEST_PARENT_CONFIRMATION" and action.session_id:
        signals = summary.correlation.associated_signals
        bus.publish(
            "ArrivalStateChanged",
            {
                "session_id": action.session_id,
                "arrival_status": signals.get("arrival_status"),
                "fsm_state": signals.get("fsm_state"),
            },
        )
    return {"action": asdict(action), "context": serialize_context_summary(summary)}


@router.post("/exceptions/{exception_id}/decide")
async def decide_household_exception(
    exception_id: str,
    payload: ExceptionDecisionRequest,
    request: Request,
    session: _DEP_CONFIRM,
) -> dict[str, Any]:
    """Acknowledge, resolve, or dismiss a detected household exception."""
    engine = _get_intelligence_engine(request)
    target_status: Literal["ACKNOWLEDGED", "RESOLVED", "DISMISSED"] = payload.decision
    try:
        updated = await asyncio.to_thread(
            engine.decide_exception,
            exception_id=exception_id,
            decision=target_status,
            actor_id=session.account_id,
            actor_role=session.role,
            note=payload.note,
        )
        summary = await engine.evaluate_context(
            trigger="exception_decided",
            record_decision_always=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return {"exception": asdict(updated), "context": serialize_context_summary(summary)}
