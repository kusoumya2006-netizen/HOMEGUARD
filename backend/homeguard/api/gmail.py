"""Authenticated parent Gmail integration, exact OAuth/sync/notification & Weekly Plan routes."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from homeguard.config.settings import HomeguardSettings
from homeguard.domain.enums import Role, VerificationStatus
from homeguard.gmail import (
    GMAIL_READONLY_SCOPE,
    GMAIL_REQUIRED_SCOPES,
    GMAIL_SEND_SCOPE,
    GmailAuthError,
    GmailNotificationService,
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
from homeguard.security.dependencies import (
    require_authenticated_session,
    require_csrf,
    require_permission,
)
from homeguard.security.rbac import PermissionDomain
from homeguard.security.sessions import AuthSession

router = APIRouter(prefix="/api/v1/gmail", tags=["gmail"])
integrations_router = APIRouter(prefix="/api/integrations/gmail", tags=["gmail-integrations"])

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


def _get_gmail_notifier(request: Request) -> GmailNotificationService:
    notifier = getattr(request.app.state, "gmail_notification_service", None)
    if not isinstance(notifier, GmailNotificationService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GmailNotificationService not initialized.",
        )
    return notifier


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


def _wants_json_response(request: Request, format_param: str | None = None) -> bool:
    if (format_param or "").strip().lower() == "json":
        return True
    accept = request.headers.get("accept", "").lower()
    return "application/json" in accept and "text/html" not in accept


class OAuthCallbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=4, max_length=1024)
    state: str = Field(min_length=8, max_length=256)


class DisconnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delete_local_data: bool = True


class TrustedSenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email_address: str = Field(min_length=5, max_length=254)
    label: str = Field(default="", max_length=80)
    can_send_incoming: bool = True
    can_receive_notifications: bool = True


class SendNotificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recipient_email: str = Field(min_length=5, max_length=254)
    notification_type: str = Field(default="PARENT_ALERT", min_length=2, max_length=64)
    subject: str = Field(min_length=2, max_length=160)
    body_text: str = Field(min_length=2, max_length=2000)
    dedup_key: str | None = Field(default=None, max_length=180)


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


async def _build_status_payload(request: Request, session: AuthSession) -> dict[str, Any]:
    repo = _get_gmail_repo(request)
    settings: HomeguardSettings = request.app.state.settings
    try:
        view, senders = await asyncio.to_thread(
            lambda: (
                repo.get_connection_view(session.account_id),
                repo.list_trusted_senders(session.account_id),
            )
        )
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage unavailable: {exc.error_code}",
        ) from exc

    authorized_recipients = repo.get_authorized_recipients(
        session.account_id,
        config_recipients=settings.gmail.authorized_recipients,
    )
    return {
        "oauth_configured": settings.gmail.oauth_configured,
        "dedicated_account_email": settings.gmail.dedicated_account_email,
        "required_scope": GMAIL_REQUIRED_SCOPES,
        "required_scopes": [GMAIL_READONLY_SCOPE, GMAIL_SEND_SCOPE],
        "redirect_uri": settings.gmail.redirect_uri,
        "setup_requirements": [
            "HOMEGUARD_GMAIL__CLIENT_ID",
            "HOMEGUARD_GMAIL__CLIENT_SECRET (optional for public PKCE clients)",
            "HOMEGUARD_GMAIL__REDIRECT_URI",
        ],
        "status": view.status,
        "account_email": view.account_email,
        "granted_scope": view.granted_scope,
        "token_expires_at_utc": view.token_expires_at_utc,
        "account_hint": view.account_hint,
        "last_history_id": view.last_history_id,
        "connected_at": view.connected_at,
        "last_sync_at_utc": view.last_sync_at_utc,
        "last_sync_status": view.last_sync_status,
        "last_error_code": view.last_error_code,
        "authorize_trusted_content_retrieval": settings.gmail.authorize_trusted_content_retrieval,
        "content_retrieval_note": (
            "Trusted-sender in-memory body extraction authorized "
            "(uses existing gmail.readonly scope)"
            if settings.gmail.authorize_trusted_content_retrieval
            else (
                "Metadata-only by default; parent may authorize trusted-sender in-memory "
                "content extraction without OAuth scope changes."
            )
        ),
        "trusted_senders": [asdict(s) for s in senders],
        "authorized_recipients": authorized_recipients,
    }


async def _handle_oauth_start(request: Request, session: AuthSession) -> dict[str, Any]:
    oauth = _get_gmail_oauth(request)
    try:
        return oauth.build_authorization_url(account_id=session.account_id)
    except GmailOAuthNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc


async def _handle_oauth_callback_exchange(
    *,
    code: str,
    state: str,
    request: Request,
    session: AuthSession,
) -> dict[str, Any]:
    oauth = _get_gmail_oauth(request)
    try:
        view = await asyncio.to_thread(
            oauth.exchange_authorization_code,
            account_id=session.account_id,
            code=code,
            state=state,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except GmailOAuthNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc
    except GmailAuthError as exc:
        code_status = (
            status.HTTP_403_FORBIDDEN
            if exc.error_code == "GMAIL_ACCOUNT_MISMATCH"
            else status.HTTP_400_BAD_REQUEST
        )
        raise HTTPException(
            status_code=code_status,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc

    return {
        "status": view.status,
        "account_email": view.account_email,
        "granted_scope": view.granted_scope,
        "token_expires_at_utc": view.token_expires_at_utc,
        "last_history_id": view.last_history_id,
    }


async def _handle_sync_now(
    request: Request,
    session: AuthSession,
    *,
    retrieve_trusted_content: bool | None = None,
) -> dict[str, Any]:
    sync_svc = _get_gmail_sync(request)
    try:
        return await asyncio.to_thread(
            sync_svc.sync_recent_messages,
            account_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
            retrieve_trusted_content=retrieve_trusted_content,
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
            else status.HTTP_403_FORBIDDEN
            if exc.error_code == "GMAIL_ACCOUNT_MISMATCH"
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


async def _handle_events_overview(request: Request, session: AuthSession) -> dict[str, Any]:
    repo = _get_gmail_repo(request)
    settings: HomeguardSettings = request.app.state.settings
    try:
        conn_view, msgs, notifs, senders = await asyncio.to_thread(
            lambda: (
                repo.get_connection_view(session.account_id),
                repo.list_processed_messages(session.account_id, limit=50),
                repo.list_notification_logs(session.account_id, limit=50),
                repo.list_trusted_senders(session.account_id),
            )
        )
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage unavailable: {exc.error_code}",
        ) from exc

    return {
        "connection": asdict(conn_view),
        "processed_messages": [asdict(m) for m in msgs],
        "notification_logs": [asdict(n) for n in notifs],
        "trusted_senders": [asdict(s) for s in senders],
        "authorized_recipients": repo.get_authorized_recipients(
            session.account_id,
            config_recipients=settings.gmail.authorized_recipients,
        ),
    }


# ---------------------------------------------------------------------------
# Exact Integration Routes (/api/integrations/gmail/*)
# ---------------------------------------------------------------------------


@integrations_router.get("/auth")
async def get_gmail_auth_url(
    request: Request,
    session: AuthSession = Depends(_require_admin),  # noqa: B008
    redirect: bool = Query(default=False),
) -> Response:
    """Generate Google OAuth 2.0 PKCE URL for guardhome76@gmail.com (JSON or 302 redirect)."""
    res = await _handle_oauth_start(request, session)
    if redirect:
        return RedirectResponse(
            url=str(res["authorization_url"]),
            status_code=status.HTTP_302_FOUND,
        )
    return JSONResponse(content=res, status_code=status.HTTP_200_OK)


@integrations_router.get("/callback")
async def handle_gmail_oauth_callback_get(
    request: Request,
    session: AuthSession = Depends(_require_admin),  # noqa: B008
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    format: str | None = Query(default=None),
) -> Response:
    """Handle Google OAuth GET redirect callback, verify account & store encrypted tokens."""
    wants_json = _wants_json_response(request, format)
    if error:
        if wants_json:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"error_code": "OAUTH_ACCESS_DENIED", "message": error},
            )
        return RedirectResponse(
            url="/#/settings?gmail=error&error_code=OAUTH_ACCESS_DENIED",
            status_code=status.HTTP_302_FOUND,
        )
    if not code or not state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error_code": "GMAIL_CALLBACK_PARAMS_MISSING",
                "message": "Missing code/state.",
            },
        )
    try:
        result = await _handle_oauth_callback_exchange(
            code=code,
            state=state,
            request=request,
            session=session,
        )
    except HTTPException as exc:
        if wants_json:
            raise
        err_code = "GMAIL_CALLBACK_FAILED"
        exc_detail: Any = exc.detail
        if isinstance(exc_detail, dict) and exc_detail.get("error_code"):
            err_code = str(exc_detail["error_code"])
        return RedirectResponse(
            url=f"/#/settings?gmail=error&error_code={err_code}",
            status_code=status.HTTP_302_FOUND,
        )

    if wants_json:
        return JSONResponse(content=result, status_code=status.HTTP_200_OK)
    return RedirectResponse(
        url="/#/settings?gmail=connected",
        status_code=status.HTTP_302_FOUND,
    )


@integrations_router.post("/callback")
async def handle_gmail_oauth_callback_post(
    payload: OAuthCallbackRequest,
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    return await _handle_oauth_callback_exchange(
        code=payload.code,
        state=payload.state,
        request=request,
        session=session,
    )


@integrations_router.get("/status")
async def get_integration_gmail_status(
    request: Request,
    session: AuthSession = Depends(_require_admin),  # noqa: B008
) -> dict[str, Any]:
    return await _build_status_payload(request, session)


@integrations_router.post("/disconnect")
async def disconnect_integration_gmail(
    payload: DisconnectRequest,
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    oauth = _get_gmail_oauth(request)
    view, deleted_tasks = await asyncio.to_thread(
        oauth.disconnect,
        account_id=session.account_id,
        delete_local_data=payload.delete_local_data,
        actor_role=session.role,
        source_ip=_client_ip(request),
    )
    return {"status": view.status, "deleted_tasks": deleted_tasks}


@integrations_router.post("/sync")
async def sync_integration_gmail(
    request: Request,
    retrieve_trusted_content: bool | None = Query(default=None),
    session: AuthSession = Depends(_PERM_ROUTINE_MODIFY),  # noqa: B008
) -> dict[str, Any]:
    return await _handle_sync_now(
        request,
        session,
        retrieve_trusted_content=retrieve_trusted_content,
    )


@integrations_router.get("/events")
async def get_integration_gmail_events(
    request: Request,
    session: AuthSession = Depends(_require_admin),  # noqa: B008
) -> dict[str, Any]:
    return await _handle_events_overview(request, session)


@integrations_router.post("/trusted-senders")
async def add_integration_trusted_sender(
    payload: TrustedSenderRequest,
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_gmail_repo(request)
    try:
        rec = await asyncio.to_thread(
            repo.upsert_trusted_sender,
            account_id=session.account_id,
            email_address=payload.email_address,
            label=payload.label,
            can_send_incoming=payload.can_send_incoming,
            can_receive_notifications=payload.can_receive_notifications,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return {
        "trusted_sender": asdict(rec),
        "events": await _handle_events_overview(request, session),
    }


@integrations_router.delete("/trusted-senders/{email_address}")
async def remove_integration_trusted_sender(
    email_address: str,
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_gmail_repo(request)
    removed = await asyncio.to_thread(
        repo.delete_trusted_sender,
        account_id=session.account_id,
        email_address=email_address,
        actor_role=session.role,
        source_ip=_client_ip(request),
    )
    return {"removed": removed, "events": await _handle_events_overview(request, session)}


@integrations_router.post("/notifications/send")
async def send_integration_notification(
    payload: SendNotificationRequest,
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    notifier = _get_gmail_notifier(request)
    try:
        rec = await asyncio.to_thread(
            notifier.send_parent_notification,
            account_id=session.account_id,
            recipient_email=payload.recipient_email,
            notification_type=payload.notification_type,
            subject=payload.subject,
            body_text=payload.body_text,
            dedup_key=payload.dedup_key,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except GmailOAuthNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_428_PRECONDITION_REQUIRED,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc
    except GmailAuthError as exc:
        code = (
            status.HTTP_403_FORBIDDEN
            if exc.error_code == "GMAIL_RECIPIENT_UNAUTHORIZED"
            else status.HTTP_401_UNAUTHORIZED
            if exc.error_code
            in {"GMAIL_TOKEN_REVOKED", "GMAIL_TOKEN_EXPIRED", "GMAIL_NOT_CONNECTED"}
            else status.HTTP_502_BAD_GATEWAY
        )
        raise HTTPException(
            status_code=code,
            detail={"error_code": exc.error_code, "message": str(exc)},
        ) from exc
    return {"notification": asdict(rec), "events": await _handle_events_overview(request, session)}


# ---------------------------------------------------------------------------
# Existing /api/v1/gmail/* Dashboard Routes (Unified with Exact Flows)
# ---------------------------------------------------------------------------


@router.get("/status")
async def get_gmail_status(
    request: Request,
    session: AuthSession = Depends(_require_admin),  # noqa: B008
) -> dict[str, Any]:
    """Return Gmail OAuth connection status, verified email, scopes & trusted senders."""
    return await _build_status_payload(request, session)


@router.post("/oauth/start")
async def start_gmail_oauth(
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    """Generate a Google OAuth 2.0 PKCE authorization URL for guardhome76@gmail.com."""
    return await _handle_oauth_start(request, session)


@router.post("/oauth/callback")
async def complete_gmail_oauth_callback(
    payload: OAuthCallbackRequest,
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    """Exchange Google authorization code, verify profile email, & store encrypted tokens."""
    return await _handle_oauth_callback_exchange(
        code=payload.code,
        state=payload.state,
        request=request,
        session=session,
    )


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
    retrieve_trusted_content: bool | None = Query(default=None),
    session: AuthSession = Depends(_PERM_ROUTINE_MODIFY),  # noqa: B008
) -> dict[str, Any]:
    """Run incremental Gmail history sync, validate senders, & ingest GMAIL_INCOMING_EMAIL."""
    return await _handle_sync_now(
        request,
        session,
        retrieve_trusted_content=retrieve_trusted_content,
    )


@router.get("/events")
async def list_gmail_events(
    request: Request,
    session: AuthSession = Depends(_require_admin),  # noqa: B008
) -> dict[str, Any]:
    return await _handle_events_overview(request, session)


@router.post("/trusted-senders")
async def upsert_gmail_trusted_sender_v1(
    payload: TrustedSenderRequest,
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    return await add_integration_trusted_sender(payload, request, session)


@router.delete("/trusted-senders/{email_address}")
async def delete_gmail_trusted_sender_v1(
    email_address: str,
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    return await remove_integration_trusted_sender(email_address, request, session)


@router.post("/notifications/send")
async def send_gmail_notification_v1(
    payload: SendNotificationRequest,
    request: Request,
    session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
    _csrf: AuthSession = Depends(require_csrf),  # noqa: B008
) -> dict[str, Any]:
    return await send_integration_notification(payload, request, session)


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
