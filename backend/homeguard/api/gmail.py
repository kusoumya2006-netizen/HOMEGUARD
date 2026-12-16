"""Authenticated parent Gmail integration & Weekly Routine Intelligence routes."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from homeguard.config.settings import HomeguardSettings
from homeguard.domain.enums import Role, VerificationStatus
from homeguard.gmail import (
    GMAIL_READONLY_SCOPE,
    GmailAuthError,
    GmailOAuthClient,
    GmailOAuthNotConfiguredError,
    GmailRepository,
    GmailSyncService,
    ProposedWeeklyTaskRecord,
    RecurrencePattern,
    TaskWeekday,
    build_weekly_plan,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.security.dependencies import require_authenticated_session, require_permission
from homeguard.security.rbac import PermissionDomain
from homeguard.security.sessions import AuthSession

router = APIRouter(prefix="/api/v1/gmail", tags=["gmail"])

_PERM_ACCOUNT_WRITE = require_permission(PermissionDomain.ACCOUNT_AND_SECURITY, mutate=True)
_PERM_ROUTINE_MODIFY = require_permission(PermissionDomain.ROUTINE_MODIFY, mutate=True)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client is not None else "127.0.0.1"


def _require_admin(session: AuthSession = Depends(require_authenticated_session)) -> AuthSession:  # noqa: B008
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Admin Parent can access Gmail integration and weekly proposals.",
        )
    return session


def _get_gmail_repo(request: Request) -> GmailRepository:
    repo = getattr(request.app.state, "gmail_repository", None)
    if not isinstance(repo, GmailRepository):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GmailRepository not initialized.",
        )
    return repo


def _get_gmail_oauth(request: Request) -> GmailOAuthClient:
    client = getattr(request.app.state, "gmail_oauth_client", None)
    if not isinstance(client, GmailOAuthClient):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GmailOAuthClient not initialized.",
        )
    return client


def _get_gmail_sync(request: Request) -> GmailSyncService:
    svc = getattr(request.app.state, "gmail_sync_service", None)
    if not isinstance(svc, GmailSyncService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GmailSyncService not initialized.",
        )
    return svc


def _serialize_task(task: ProposedWeeklyTaskRecord) -> dict[str, Any]:
    return {
        "id": task.id,
        "source_message_id": task.source_message_id,
        "source_reference": task.source_reference,
        "title": task.title,
        "description": task.description,
        "category": task.category,
        "activity_kind": task.activity_kind,
        "weekday": task.weekday,
        "due_date_local": task.due_date_local,
        "scheduled_time_local": task.scheduled_time_local,
        "duration_minutes": task.duration_minutes,
        "recurrence": task.recurrence,
        "confidence": task.confidence,
        "ambiguity_note": task.ambiguity_note,
        "status": task.status,
        "approved_routine_id": task.approved_routine_id,
        "approved_step_id": task.approved_step_id,
        "extracted_at_utc": task.extracted_at_utc,
        "reviewed_at_utc": task.reviewed_at_utc,
    }


class OAuthCallbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=4, max_length=1024)
    state: str = Field(min_length=8, max_length=256)


class DisconnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delete_local_data: bool = True


class EditProposedTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, min_length=2, max_length=300)
    weekday: TaskWeekday | None = None
    due_date_local: str | None = Field(default=None, max_length=16)
    clear_due_date: bool = False
    scheduled_time_local: str | None = Field(default=None, max_length=5)
    clear_time: bool = False
    duration_minutes: int | None = Field(default=None, ge=5, le=480)
    recurrence: RecurrencePattern | None = None

    @field_validator("scheduled_time_local")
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
            raise ValueError("scheduled_time_local must be HH:MM (24-hour)")
        return f"{int(parts[0]):02d}:{int(parts[1]):02d}"


class ApproveProposedTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    routine_id: str = Field(default="routine-demo-arrival", min_length=2, max_length=64)
    verification_mode: Literal["CHILD_REPORTED", "PARENT_VERIFIED"] = "CHILD_REPORTED"


@router.get("/status")
async def get_gmail_status(
    request: Request,
    session: AuthSession = Depends(_require_admin),  # noqa: B008
) -> dict[str, Any]:
    """Return read-only Gmail OAuth connection status & non-secret setup boundaries."""
    repo = _get_gmail_repo(request)
    settings: HomeguardSettings = request.app.state.settings
    try:
        view = await asyncio.to_thread(repo.get_connection_view, session.account_id)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage unavailable: {exc.error_code}",
        ) from exc

    return {
        "oauth_configured": settings.gmail.oauth_configured,
        "required_scope": GMAIL_READONLY_SCOPE,
        "redirect_uri": settings.gmail.redirect_uri,
        "setup_requirements": [
            "HOMEGUARD_GMAIL__CLIENT_ID",
            "HOMEGUARD_GMAIL__CLIENT_SECRET (optional for public PKCE clients)",
            "HOMEGUARD_GMAIL__REDIRECT_URI",
        ],
        "status": view.status,
        "granted_scope": view.granted_scope,
        "token_expires_at_utc": view.token_expires_at_utc,
        "account_hint": view.account_hint,
        "last_sync_at_utc": view.last_sync_at_utc,
        "last_sync_status": view.last_sync_status,
        "last_error_code": view.last_error_code,
    }


@router.post("/oauth/start")
async def start_gmail_oauth(
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    """Generate a Google OAuth 2.0 PKCE authorization URL scoped strictly to gmail.readonly."""
    oauth = _get_gmail_oauth(request)
    try:
        return oauth.build_authorization_url(account_id=session.account_id)
    except GmailOAuthNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc


@router.post("/oauth/callback")
async def complete_gmail_oauth_callback(
    payload: OAuthCallbackRequest,
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    """Exchange Google authorization code and persist encrypted OAuth tokens locally."""
    oauth = _get_gmail_oauth(request)
    try:
        view = await asyncio.to_thread(
            oauth.exchange_authorization_code,
            account_id=session.account_id,
            code=payload.code,
            state=payload.state,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except GmailOAuthNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc
    except GmailAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc

    return {
        "status": view.status,
        "granted_scope": view.granted_scope,
        "token_expires_at_utc": view.token_expires_at_utc,
    }


@router.post("/disconnect")
async def disconnect_gmail(
    payload: DisconnectRequest,
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    """Revoke/wipe OAuth credentials and optionally purge local Gmail sync records."""
    oauth = _get_gmail_oauth(request)
    try:
        view, deleted_tasks = await asyncio.to_thread(
            oauth.disconnect,
            account_id=session.account_id,
            delete_local_data=payload.delete_local_data,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return {
        "status": view.status,
        "deleted_tasks": deleted_tasks,
    }


@router.post("/sync")
async def sync_gmail_messages(
    request: Request,
    session: AuthSession = Depends(_PERM_ROUTINE_MODIFY),  # noqa: B008
) -> dict[str, Any]:
    """Fetch recent Gmail messages read-only, classify locally, and store PROPOSED tasks."""
    sync_svc = _get_gmail_sync(request)
    try:
        return await asyncio.to_thread(
            sync_svc.sync_recent_messages,
            account_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except GmailOAuthNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc
    except GmailAuthError as exc:
        status_code = (
            status.HTTP_401_UNAUTHORIZED
            if exc.error_code
            in {"GMAIL_TOKEN_REVOKED", "GMAIL_TOKEN_EXPIRED", "GMAIL_NOT_CONNECTED"}
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(
            status_code=status_code,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc


@router.get("/weekly-plan")
async def get_weekly_plan(
    request: Request,
    session: AuthSession = Depends(_require_admin),  # noqa: B008
) -> dict[str, Any]:
    """Return offline-capable Weekly Routine Intelligence plan grouped by weekday."""
    repo = _get_gmail_repo(request)
    try:
        tasks = await asyncio.to_thread(repo.list_tasks, session.account_id)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage unavailable: {exc.error_code}",
        ) from exc

    plan = build_weekly_plan(tasks)
    return {
        "grouped_by_weekday": {
            day: [_serialize_task(t) for t in items]
            for day, items in plan.grouped_by_weekday.items()
        },
        "pending_approvals": [_serialize_task(t) for t in plan.pending_approvals],
        "approved_tasks": [_serialize_task(t) for t in plan.approved_tasks],
        "recurring_tasks": [_serialize_task(t) for t in plan.recurring_tasks],
        "conflicts": [
            {
                "weekday": c.weekday,
                "task_a_id": c.task_a_id,
                "task_a_title": c.task_a_title,
                "task_b_id": c.task_b_id,
                "task_b_title": c.task_b_title,
                "time_range": c.time_range,
                "reason": c.reason,
            }
            for c in plan.conflicts
        ],
        "suggestions": [
            {
                "task_id": s.task_id,
                "suggested_weekday": s.suggested_weekday,
                "suggested_time_local": s.suggested_time_local,
                "reason": s.reason,
            }
            for s in plan.suggestions
        ],
    }


@router.patch("/tasks/{task_id}")
async def edit_proposed_task(
    task_id: str,
    payload: EditProposedTaskRequest,
    request: Request,
    session: AuthSession = Depends(_PERM_ROUTINE_MODIFY),  # noqa: B008
) -> dict[str, Any]:
    """Edit title, schedule, or recurrence on a proposed/approved task."""
    repo = _get_gmail_repo(request)
    try:
        updated = await asyncio.to_thread(
            repo.edit_task,
            account_id=session.account_id,
            task_id=task_id,
            title=payload.title,
            description=payload.description,
            weekday=payload.weekday,
            due_date_local=payload.due_date_local,
            clear_due_date=payload.clear_due_date,
            scheduled_time_local=payload.scheduled_time_local,
            clear_time=payload.clear_time,
            duration_minutes=payload.duration_minutes,
            recurrence=payload.recurrence,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except PersistenceError as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if exc.error_code == "GMAIL_TASK_NOT_FOUND"
            else status.HTTP_409_CONFLICT
            if exc.error_code == "GMAIL_TASK_REJECTED"
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return _serialize_task(updated)


@router.post("/tasks/{task_id}/approve")
async def approve_proposed_task(
    task_id: str,
    payload: ApproveProposedTaskRequest,
    request: Request,
    session: AuthSession = Depends(_PERM_ROUTINE_MODIFY),  # noqa: B008
) -> dict[str, Any]:
    """Approve a PROPOSED Gmail task and add it into an active household routine."""
    repo = _get_gmail_repo(request)
    try:
        updated = await asyncio.to_thread(
            repo.approve_task_into_routine,
            account_id=session.account_id,
            task_id=task_id,
            routine_id=payload.routine_id,
            verification_mode=VerificationStatus(payload.verification_mode),
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except PersistenceError as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if exc.error_code in {"GMAIL_TASK_NOT_FOUND", "ROUTINE_NOT_FOUND"}
            else status.HTTP_409_CONFLICT
            if exc.error_code == "GMAIL_TASK_ALREADY_REVIEWED"
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return _serialize_task(updated)


@router.post("/tasks/{task_id}/reject")
async def reject_proposed_task(
    task_id: str,
    request: Request,
    session: AuthSession = Depends(_PERM_ROUTINE_MODIFY),  # noqa: B008
) -> dict[str, Any]:
    """Reject a PROPOSED Gmail task so it never enters active routines."""
    repo = _get_gmail_repo(request)
    try:
        updated = await asyncio.to_thread(
            repo.reject_task,
            account_id=session.account_id,
            task_id=task_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except PersistenceError as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if exc.error_code == "GMAIL_TASK_NOT_FOUND"
            else status.HTTP_409_CONFLICT
            if exc.error_code == "GMAIL_TASK_ALREADY_APPROVED"
            else status.HTTP_503_SERVICE_UNAVAILABLE
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return _serialize_task(updated)
