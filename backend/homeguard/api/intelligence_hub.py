"""Authenticated Unified Intelligence Hub REST API routes (/api/v1/intelligence-hub/*)."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from homeguard.domain.enums import Role
from homeguard.intelligence_hub import (
    IntelligenceHubRepository,
    IntelPriority,
    UnifiedIntelligenceHubService,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.security.dependencies import (
    require_authenticated_session,
    require_csrf,
    require_permission,
)
from homeguard.security.rbac import PermissionDomain
from homeguard.security.sessions import AuthSession

router = APIRouter(prefix="/api/v1/intelligence-hub", tags=["intelligence-hub"])

_PERM_ROUTINE_MODIFY = require_permission(PermissionDomain.ROUTINE_MODIFY, mutate=True)
_PERM_ACCOUNT_WRITE = require_permission(PermissionDomain.ACCOUNT_AND_SECURITY, mutate=True)

_DEP_AUTH = Annotated[AuthSession, Depends(require_authenticated_session)]
_DEP_CSRF = Annotated[AuthSession, Depends(require_csrf)]
_DEP_ROUTINE_MUTATE = Annotated[AuthSession, Depends(_PERM_ROUTINE_MODIFY)]
_DEP_ADMIN_WRITE = Annotated[AuthSession, Depends(_PERM_ACCOUNT_WRITE)]


def _client_ip(request: Request) -> str:
    return request.client.host if request.client is not None else "127.0.0.1"


def _get_hub_service(request: Request) -> UnifiedIntelligenceHubService:
    svc = getattr(request.app.state, "intelligence_hub", None)
    if not isinstance(svc, UnifiedIntelligenceHubService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="UnifiedIntelligenceHubService not initialized.",
        )
    return svc


def _get_hub_repo(request: Request) -> IntelligenceHubRepository:
    repo = getattr(request.app.state, "intelligence_hub_repository", None)
    if not isinstance(repo, IntelligenceHubRepository):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="IntelligenceHubRepository not initialized.",
        )
    return repo


def _require_admin(session: AuthSession = Depends(require_authenticated_session)) -> AuthSession:  # noqa: B008
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Admin Parent can review or manage Gmail-derived intelligence.",
        )
    return session


class ApproveIntelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    convert_to: Literal["PLANNER", "CALENDAR", "TASK", "CONFIRM_ONLY"] | None = None


class EditIntelItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=2, max_length=140)
    description: str | None = Field(default=None, min_length=2, max_length=300)
    event_date_local: str | None = Field(default=None, max_length=16)
    event_time_local: str | None = Field(default=None, max_length=5)
    deadline_local: str | None = Field(default=None, max_length=16)
    priority: IntelPriority | None = None
    clear_uncertainty: bool = True

    @field_validator("event_date_local", "deadline_local")
    @classmethod
    def _validate_iso_date(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        from datetime import date

        cleaned = value.strip()
        date.fromisoformat(cleaned)
        return cleaned

    @field_validator("event_time_local")
    @classmethod
    def _validate_hhmm(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        parts = value.strip().split(":")
        if (
            len(parts) != 2
            or not parts[0].isdigit()
            or not parts[1].isdigit()
            or not (0 <= int(parts[0]) <= 23)
            or not (0 <= int(parts[1]) <= 59)
        ):
            raise ValueError("event_time_local must be HH:MM (24-hour)")
        return f"{int(parts[0]):02d}:{int(parts[1]):02d}"


class ReminderPreferencesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    deadline_lead_hours: int = Field(default=24, ge=1, le=336)
    birthday_lead_days: int = Field(default=7, ge=1, le=60)
    appointment_lead_hours: int = Field(default=12, ge=1, le=168)
    overdue_alerts_enabled: bool = True
    birthday_prep_suggestions_enabled: bool = True
    email_notifications_enabled: bool = False
    quiet_hours_start_hhmm: str = Field(default="21:30", min_length=5, max_length=5)
    quiet_hours_end_hhmm: str = Field(default="07:00", min_length=5, max_length=5)


class EvaluateRemindersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dispatch_email: bool = False
    recipient_email: str | None = Field(default=None, max_length=254)


@router.get("/overview")
async def get_intelligence_hub_overview(
    request: Request,
    session: _DEP_AUTH,
) -> dict[str, Any]:
    """Return aggregated Unified Intelligence Hub overview across all 7 modules."""
    svc = _get_hub_service(request)
    try:
        overview = await asyncio.to_thread(
            svc.build_overview,
            account_id=session.account_id,
            caller_role=session.role,
        )
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    payload = asdict(overview)
    if session.role != Role.ADMIN_PARENT:
        payload["gmail_extractions"] = []
        payload["pending_confirmations"] = []
    return payload


@router.get("/briefing")
async def get_intelligence_hub_briefing(
    request: Request,
    session: _DEP_AUTH,
) -> dict[str, Any]:
    svc = _get_hub_service(request)
    overview = await asyncio.to_thread(
        svc.build_overview,
        account_id=session.account_id,
        caller_role=session.role,
    )
    return asdict(overview.briefing)


@router.get("/upcoming")
async def get_intelligence_hub_upcoming(
    request: Request,
    session: _DEP_AUTH,
) -> dict[str, Any]:
    svc = _get_hub_service(request)
    overview = await asyncio.to_thread(
        svc.build_overview,
        account_id=session.account_id,
        caller_role=session.role,
    )
    return {"items": [asdict(item) for item in overview.coming_up]}


@router.get("/birthdays")
async def get_intelligence_hub_birthdays(
    request: Request,
    session: _DEP_AUTH,
) -> dict[str, Any]:
    svc = _get_hub_service(request)
    overview = await asyncio.to_thread(
        svc.build_overview,
        account_id=session.account_id,
        caller_role=session.role,
    )
    return {"birthdays": [asdict(b) for b in overview.birthdays]}


@router.get("/deadlines")
async def get_intelligence_hub_deadlines(
    request: Request,
    session: _DEP_AUTH,
) -> dict[str, Any]:
    svc = _get_hub_service(request)
    overview = await asyncio.to_thread(
        svc.build_overview,
        account_id=session.account_id,
        caller_role=session.role,
    )
    return {
        "deadlines": [asdict(d) for d in overview.deadlines],
        "conflicts": [asdict(c) for c in overview.conflicts],
    }


@router.get("/gmail-extractions")
async def get_intelligence_hub_gmail_extractions(
    request: Request,
    session: AuthSession = Depends(_require_admin),  # noqa: B008
) -> dict[str, Any]:
    svc = _get_hub_service(request)
    overview = await asyncio.to_thread(
        svc.build_overview,
        account_id=session.account_id,
        caller_role=session.role,
    )
    return {"items": [asdict(item) for item in overview.gmail_extractions]}


@router.get("/confirmations")
async def get_intelligence_hub_confirmations(
    request: Request,
    session: AuthSession = Depends(_require_admin),  # noqa: B008
) -> dict[str, Any]:
    svc = _get_hub_service(request)
    overview = await asyncio.to_thread(
        svc.build_overview,
        account_id=session.account_id,
        caller_role=session.role,
    )
    return {"pending": [asdict(item) for item in overview.pending_confirmations]}


@router.post("/candidates/{item_id}/approve")
async def approve_intelligence_candidate(
    item_id: str,
    payload: ApproveIntelRequest,
    request: Request,
    session: _DEP_ADMIN_WRITE,
) -> dict[str, Any]:
    svc = _get_hub_service(request)
    try:
        updated = await asyncio.to_thread(
            svc.approve_candidate,
            item_id=item_id,
            account_id=session.account_id,
            actor_role=session.role,
            convert_to=payload.convert_to,
            source_ip=_client_ip(request),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except PersistenceError as exc:
        if exc.error_code == "INTEL_ITEM_NOT_FOUND":
            code = status.HTTP_404_NOT_FOUND
            detail = str(exc)
        elif exc.error_code == "INTEL_ITEM_REJECTED":
            code = status.HTTP_409_CONFLICT
            detail = str(exc)
        else:
            code = status.HTTP_503_SERVICE_UNAVAILABLE
            detail = f"Storage error: {exc.error_code}"
        raise HTTPException(status_code=code, detail=detail) from exc
    return asdict(updated)


@router.post("/candidates/{item_id}/reject")
async def reject_intelligence_candidate(
    item_id: str,
    request: Request,
    session: _DEP_ADMIN_WRITE,
) -> dict[str, Any]:
    repo = _get_hub_repo(request)
    try:
        updated = await asyncio.to_thread(
            repo.set_decision,
            item_id=item_id,
            status="REJECTED",
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except PersistenceError as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if exc.error_code == "INTEL_ITEM_NOT_FOUND"
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return asdict(updated)


@router.patch("/items/{item_id}")
async def edit_intelligence_item(
    item_id: str,
    payload: EditIntelItemRequest,
    request: Request,
    session: _DEP_ADMIN_WRITE,
) -> dict[str, Any]:
    repo = _get_hub_repo(request)
    try:
        updated = await asyncio.to_thread(
            repo.edit_item,
            item_id=item_id,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
            title=payload.title,
            description=payload.description,
            event_date_local=payload.event_date_local,
            event_time_local=payload.event_time_local,
            deadline_local=payload.deadline_local,
            priority=payload.priority,
            clear_uncertainty=payload.clear_uncertainty,
        )
    except PersistenceError as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if exc.error_code == "INTEL_ITEM_NOT_FOUND"
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return asdict(updated)


@router.get("/reminder-preferences")
async def get_hub_reminder_preferences(
    request: Request,
    session: _DEP_AUTH,
) -> dict[str, Any]:
    repo = _get_hub_repo(request)
    prefs = await asyncio.to_thread(repo.get_reminder_preferences, session.account_id)
    return asdict(prefs)


@router.put("/reminder-preferences")
async def update_hub_reminder_preferences(
    payload: ReminderPreferencesRequest,
    request: Request,
    session: _DEP_ADMIN_WRITE,
) -> dict[str, Any]:
    repo = _get_hub_repo(request)
    prefs = await asyncio.to_thread(
        repo.upsert_reminder_preferences,
        account_id=session.account_id,
        actor_role=session.role,
        source_ip=_client_ip(request),
        deadline_lead_hours=payload.deadline_lead_hours,
        birthday_lead_days=payload.birthday_lead_days,
        appointment_lead_hours=payload.appointment_lead_hours,
        overdue_alerts_enabled=payload.overdue_alerts_enabled,
        birthday_prep_suggestions_enabled=payload.birthday_prep_suggestions_enabled,
        email_notifications_enabled=payload.email_notifications_enabled,
        quiet_hours_start_hhmm=payload.quiet_hours_start_hhmm,
        quiet_hours_end_hhmm=payload.quiet_hours_end_hhmm,
    )
    return asdict(prefs)


@router.post("/reminders/evaluate")
async def evaluate_hub_reminders(
    payload: EvaluateRemindersRequest,
    request: Request,
    session: _DEP_ADMIN_WRITE,
) -> dict[str, Any]:
    svc = _get_hub_service(request)
    dispatched = await asyncio.to_thread(
        svc.evaluate_and_dispatch_reminders,
        account_id=session.account_id,
        caller_role=session.role,
        dispatch_email=payload.dispatch_email,
        recipient_email=payload.recipient_email,
    )
    return {"dispatched_count": len(dispatched), "dispatched": dispatched}
