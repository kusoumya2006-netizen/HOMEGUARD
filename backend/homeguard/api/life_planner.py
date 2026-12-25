"""Authenticated HOMEGUARD Life Planner REST API routes (/api/v1/life-planner/*)."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from homeguard.domain.enums import Role, VerificationStatus
from homeguard.intelligence_hub import UnifiedIntelligenceHubService
from homeguard.life_planner import LifePlannerService
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.household_repository import (
    ChoreRecurrence,
    HouseholdRepository,
    ImportantDateCategory,
    VisibilityScope,
)
from homeguard.security.dependencies import (
    require_authenticated_session,
    require_csrf,
    require_permission,
)
from homeguard.security.rbac import PermissionDomain
from homeguard.security.sessions import AuthSession

router = APIRouter(prefix="/api/v1/life-planner", tags=["life-planner"])

_PERM_ROUTINE_MODIFY = require_permission(PermissionDomain.ROUTINE_MODIFY, mutate=True)
_PERM_ACCOUNT_WRITE = require_permission(PermissionDomain.ACCOUNT_AND_SECURITY, mutate=True)

_DEP_AUTH = Annotated[AuthSession, Depends(require_authenticated_session)]
_DEP_CSRF = Annotated[AuthSession, Depends(require_csrf)]
_DEP_ROUTINE_MUTATE = Annotated[AuthSession, Depends(_PERM_ROUTINE_MODIFY)]
_DEP_ADMIN_WRITE = Annotated[AuthSession, Depends(_PERM_ACCOUNT_WRITE)]


def _client_ip(request: Request) -> str:
    return request.client.host if request.client is not None else "127.0.0.1"


def _require_admin_basic(
    session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
    _: AuthSession = Depends(require_csrf),  # noqa: B008
) -> AuthSession:
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Admin Parent can perform this Life Planner action.",
        )
    return session


def _get_planner_service(request: Request) -> LifePlannerService:
    svc = getattr(request.app.state, "life_planner", None)
    if not isinstance(svc, LifePlannerService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LifePlannerService not initialized.",
        )
    return svc


def _get_household_repo(request: Request) -> HouseholdRepository:
    repo = getattr(request.app.state, "household_repository", None)
    if not isinstance(repo, HouseholdRepository):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="HouseholdRepository not initialized.",
        )
    return repo


def _get_hub_service(request: Request) -> UnifiedIntelligenceHubService:
    svc = getattr(request.app.state, "intelligence_hub", None)
    if not isinstance(svc, UnifiedIntelligenceHubService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="UnifiedIntelligenceHubService not initialized.",
        )
    return svc


class CreatePlannerTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=140)
    description: str | None = Field(default=None, max_length=300)
    due_date_local: str | None = Field(default=None, max_length=16)
    priority: Literal["LOW", "NORMAL", "HIGH", "CRITICAL"] = "NORMAL"
    category: str = Field(default="HOUSEHOLD", min_length=2, max_length=40)
    task_audience: Literal["ADULT", "KID"] = "ADULT"
    assigned_member_name: str = Field(default="Parent", min_length=1, max_length=80)
    assigned_member_id: str | None = Field(default=None, max_length=64)
    recurrence: ChoreRecurrence = "ONCE"
    weekday: str = Field(default="UNSCHEDULED", max_length=32)
    age_appropriate_note: str | None = Field(default=None, max_length=160)

    @field_validator("due_date_local")
    @classmethod
    def _validate_due_date(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        cleaned = value.strip()
        date.fromisoformat(cleaned)
        return cleaned


class UpdatePlannerTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=2, max_length=140)
    description: str | None = Field(default=None, max_length=300)
    due_date_local: str | None = Field(default=None, max_length=16)
    priority: Literal["LOW", "NORMAL", "HIGH", "CRITICAL"] | None = None
    category: str | None = Field(default=None, min_length=2, max_length=40)
    task_audience: Literal["ADULT", "KID"] | None = None
    assigned_member_name: str | None = Field(default=None, min_length=1, max_length=80)
    age_appropriate_note: str | None = Field(default=None, max_length=160)

    @field_validator("due_date_local")
    @classmethod
    def _validate_due_date(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        cleaned = value.strip()
        date.fromisoformat(cleaned)
        return cleaned


class CompletePlannerTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verification_status: VerificationStatus = VerificationStatus.PARENT_VERIFIED


class CreatePlannerDateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=120)
    date_mm_dd: str | None = Field(default=None, max_length=16)
    full_date_local: str | None = Field(default=None, max_length=16)
    event_time_local: str | None = Field(default=None, max_length=5)
    location: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=300)
    category: ImportantDateCategory = "FAMILY_EVENT"
    member_id: str | None = Field(default=None, max_length=64)
    visibility_scope: VisibilityScope = "HOUSEHOLD_SHARED"


class UpdatePlannerDateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=2, max_length=120)
    date_mm_dd: str | None = Field(default=None, max_length=16)
    full_date_local: str | None = Field(default=None, max_length=16)
    event_time_local: str | None = Field(default=None, max_length=5)
    location: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=300)
    category: ImportantDateCategory | None = None
    visibility_scope: VisibilityScope | None = None


class ApprovePlannerCandidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    convert_to: Literal["PLANNER", "CALENDAR", "TASK", "CONFIRM_ONLY"] = "PLANNER"


@router.get("/overview")
async def get_life_planner_overview(
    request: Request,
    session: _DEP_AUTH,
) -> dict[str, Any]:
    svc = _get_planner_service(request)
    overview = await asyncio.to_thread(
        svc.build_overview,
        account_id=session.account_id,
        caller_role=session.role,
    )
    return asdict(overview)


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
async def create_planner_task(
    payload: CreatePlannerTaskRequest,
    request: Request,
    _session: _DEP_ROUTINE_MUTATE,
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    rec = await asyncio.to_thread(
        repo.create_chore,
        title=payload.title,
        assigned_member_name=payload.assigned_member_name,
        assigned_member_id=payload.assigned_member_id,
        recurrence=payload.recurrence,
        weekday=payload.weekday,
        age_appropriate_note=payload.age_appropriate_note,
        due_date_local=payload.due_date_local,
        description=payload.description,
        priority=payload.priority,
        category=payload.category,
        task_audience=payload.task_audience,
        source_type="MANUAL",
    )
    out = asdict(rec)
    if rec.verification_status is not None:
        out["verification_status"] = rec.verification_status.value
    return out


@router.patch("/tasks/{task_id}")
async def update_planner_task(
    task_id: str,
    payload: UpdatePlannerTaskRequest,
    request: Request,
    _session: _DEP_ROUTINE_MUTATE,
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    try:
        rec = await asyncio.to_thread(
            repo.update_chore,
            chore_id=task_id,
            title=payload.title,
            description=payload.description,
            due_date_local=payload.due_date_local,
            priority=payload.priority,
            category=payload.category,
            task_audience=payload.task_audience,
            assigned_member_name=payload.assigned_member_name,
            age_appropriate_note=payload.age_appropriate_note,
        )
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    out = asdict(rec)
    if rec.verification_status is not None:
        out["verification_status"] = rec.verification_status.value
    return out


@router.delete("/tasks/{task_id}")
async def delete_planner_task(
    task_id: str,
    request: Request,
    session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    try:
        await asyncio.to_thread(
            repo.delete_chore,
            chore_id=task_id,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"deleted_task_id": task_id}


@router.post("/tasks/{task_id}/complete")
async def complete_planner_task(
    task_id: str,
    request: Request,
    session: _DEP_CSRF,
    payload: CompletePlannerTaskRequest | None = Body(default=None),  # noqa: B008
) -> dict[str, Any]:
    requested = (
        payload.verification_status
        if payload is not None
        else (
            VerificationStatus.PARENT_VERIFIED
            if session.role == Role.ADMIN_PARENT
            else VerificationStatus.CHILD_REPORTED
        )
    )
    # Children/caregivers can report CHILD_REPORTED, never self-verify PARENT_VERIFIED.
    if session.role != Role.ADMIN_PARENT and requested == VerificationStatus.PARENT_VERIFIED:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Admin Parent can mark a task as PARENT_VERIFIED.",
        )
    repo = _get_household_repo(request)
    try:
        rec = await asyncio.to_thread(
            repo.complete_chore,
            chore_id=task_id,
            completed_by=session.username,
            verification_status=requested,
        )
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    out = asdict(rec)
    if rec.verification_status is not None:
        out["verification_status"] = rec.verification_status.value
    return out


@router.post("/tasks/{task_id}/reopen")
async def reopen_planner_task(
    task_id: str,
    request: Request,
    session: _DEP_ROUTINE_MUTATE,
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    try:
        rec = await asyncio.to_thread(
            repo.reopen_chore,
            chore_id=task_id,
            reopened_by=session.username,
        )
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    out = asdict(rec)
    if rec.verification_status is not None:
        out["verification_status"] = rec.verification_status.value
    return out


@router.post("/dates", status_code=status.HTTP_201_CREATED)
async def create_planner_date(
    payload: CreatePlannerDateRequest,
    request: Request,
    _session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    full_iso = payload.full_date_local.strip() if payload.full_date_local else None
    if full_iso:
        date.fromisoformat(full_iso)
    mm_dd = (
        payload.date_mm_dd.strip()
        if payload.date_mm_dd and payload.date_mm_dd.strip()
        else (full_iso[5:10] if full_iso and len(full_iso) >= 10 else "")
    )
    if not mm_dd:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Either date_mm_dd or full_date_local is required.",
        )
    repo = _get_household_repo(request)
    rec = await asyncio.to_thread(
        repo.add_important_date,
        title=payload.title,
        date_mm_dd=mm_dd,
        full_date_local=full_iso,
        category=payload.category,
        member_id=payload.member_id,
        visibility_scope=payload.visibility_scope,
        event_time_local=payload.event_time_local,
        location=payload.location,
        description=payload.description,
        source_type="MANUAL",
    )
    return asdict(rec)


@router.patch("/dates/{date_id}")
async def update_planner_date(
    date_id: str,
    payload: UpdatePlannerDateRequest,
    request: Request,
    session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    try:
        rec = await asyncio.to_thread(
            repo.update_important_date,
            date_id=date_id,
            title=payload.title,
            date_mm_dd=payload.date_mm_dd,
            full_date_local=payload.full_date_local,
            category=payload.category,
            visibility_scope=payload.visibility_scope,
            event_time_local=payload.event_time_local,
            location=payload.location,
            description=payload.description,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return asdict(rec)


@router.delete("/dates/{date_id}")
async def delete_planner_date(
    date_id: str,
    request: Request,
    session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    try:
        await asyncio.to_thread(
            repo.delete_important_date,
            date_id=date_id,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"deleted_date_id": date_id}


@router.post("/candidates/{item_id}/approve")
async def approve_planner_candidate(
    item_id: str,
    payload: ApprovePlannerCandidateRequest,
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
