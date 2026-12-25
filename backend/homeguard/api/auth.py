"""Phase 7 parent authentication, CSRF, TOTP MFA, step-up, and account routes."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import HomeguardSettings
from homeguard.domain.enums import Role
from homeguard.experience.public_demo import DEMO_SESSION_COOKIE_NAME, PublicDemoManager
from homeguard.persistence.auth_repository import AuthRepository, ParentAccountRecord
from homeguard.persistence.errors import PersistenceError
from homeguard.security.dependencies import (
    get_session_store,
    require_authenticated_session,
    require_authenticated_session_allow_pending,
    require_csrf_allow_pending,
    require_own_totp_step_up,
    require_permission,
)
from homeguard.security.passwords import hash_password, verify_password
from homeguard.security.rbac import PermissionDomain
from homeguard.security.sessions import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    AuthSession,
    AuthSessionStore,
    LoginRateLimiter,
)
from homeguard.security.totp import (
    PendingTotpError,
    PendingTotpStore,
    verify_totp,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


_PERM_ACCOUNT_READ = require_permission(PermissionDomain.ACCOUNT_AND_SECURITY, mutate=False)
_PERM_ACCOUNT_WRITE = require_permission(PermissionDomain.ACCOUNT_AND_SECURITY, mutate=True)


_DEP_ACCOUNT_READ = Annotated[AuthSession, Depends(_PERM_ACCOUNT_READ)]
_DEP_ACCOUNT_WRITE = Annotated[AuthSession, Depends(_PERM_ACCOUNT_WRITE)]
_DEP_OWN_TOTP_STEP_UP = Annotated[AuthSession, Depends(require_own_totp_step_up)]
_DEP_AUTH_SESSION = Annotated[AuthSession, Depends(require_authenticated_session)]

TotpStatusValue = Literal[
    "NOT_ENROLLED",
    "ENROLLMENT_REQUIRED",
    "ENROLLMENT_PENDING",
    "TOTP_ENABLED",
]


def _get_auth_repository(request: Request) -> AuthRepository:
    repo = getattr(request.app.state, "auth_repository", None)
    if not isinstance(repo, AuthRepository):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AuthRepository not initialized.",
        )
    return repo


def _get_rate_limiter(request: Request) -> LoginRateLimiter:
    limiter = getattr(request.app.state, "login_rate_limiter", None)
    if not isinstance(limiter, LoginRateLimiter):
        limiter = LoginRateLimiter()
        request.app.state.login_rate_limiter = limiter
    return limiter


def _get_pending_totp_store(request: Request) -> PendingTotpStore:
    pending_store = getattr(request.app.state, "pending_totp_store", None)
    if not isinstance(pending_store, PendingTotpStore):
        pending_store = PendingTotpStore()
        request.app.state.pending_totp_store = pending_store
    return pending_store


def _client_ip(request: Request) -> str:
    return request.client.host if request.client is not None else "127.0.0.1"


def _resolve_session_cookie_attrs(
    request: Request,
    settings: HomeguardSettings,
) -> tuple[Literal["lax", "strict", "none"], bool]:
    """Select cookie SameSite/Secure matching loopback HTTP vs cross-origin HTTPS."""
    req_origin = (request.headers.get("origin") or "").strip().lower()
    forwarded_https = request.headers.get("x-forwarded-proto", "").lower() == "https"
    request_is_https = (
        settings.security.tls_enabled
        or request.url.scheme == "https"
        or forwarded_https
        or req_origin.startswith("https://")
    )
    use_cross_site_https = (
        settings.security.has_cross_site_https_origins and request_is_https
    )
    samesite: Literal["lax", "strict", "none"] = (
        settings.security.session_cookie_samesite
        if settings.security.session_cookie_samesite is not None
        else ("none" if use_cross_site_https else "lax")
    )
    if settings.security.session_cookie_secure is not None:
        secure = settings.security.session_cookie_secure
    elif samesite == "none":
        secure = True
    else:
        secure = bool(request_is_https and not req_origin.startswith("http://"))
    return samesite, secure


def _audit_auth_event(
    repo: AuthRepository,
    *,
    actor_id: str,
    actor_role: Role | Literal["ADMIN_PARENT", "CAREGIVER", "SYSTEM"],
    source_ip: str,
    action: str,
    target_id: str,
    outcome: Literal["OK", "DENIED", "ERROR"],
    detail_flag: str,
) -> None:
    with suppress(PersistenceError):
        repo.append_audit_log(
            actor_id=actor_id,
            actor_role=actor_role,
            source_ip=source_ip,
            action=action,
            target_id=target_id,
            before_state={},
            after_state={"detail": detail_flag},
            outcome=outcome,
        )


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = Field(default=None, max_length=12)


class StepUpRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = Field(default=None, max_length=12)


class CreateAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=2, max_length=64)
    password: str = Field(min_length=8, max_length=256)
    role: Role
    enable_totp: bool = False

    @field_validator("username")
    @classmethod
    def _validate_clean_username(cls, value: str) -> str:
        clean = value.strip()
        if len(clean) < 2:
            raise ValueError("Username must be at least 2 non-whitespace characters.")
        return clean


class AuthSessionResponse(BaseModel):
    account_id: str
    username: str
    role: Role
    csrf_token: str
    step_up_valid: bool
    totp_enabled: bool
    totp_required: bool = False
    totp_enrollment_pending: bool = False
    totp_status: TotpStatusValue = "NOT_ENROLLED"
    caregiver_accounts_enabled: bool
    is_demo: bool = False


class AccountSummaryResponse(BaseModel):
    account_id: str
    username: str
    role: Role
    active: bool
    totp_enabled: bool
    totp_required: bool = False
    totp_status: TotpStatusValue = "NOT_ENROLLED"
    created_at_utc: str


class RemoveAccountResponse(BaseModel):
    account_id: str
    username: str
    role: Role
    active: bool
    revoked_sessions: int
    already_removed: bool = False


class TotpSetupPendingResponse(BaseModel):
    pending_id: str
    totp_provisioning_uri: str
    manual_secret: str
    totp_enabled: bool
    replacing_active: bool
    expires_in_seconds: int


class TotpConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pending_id: str = Field(min_length=8, max_length=128)
    totp_code: str = Field(min_length=6, max_length=12)
    confirm_replace: bool = False


class TotpDisableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=256)
    totp_code: str = Field(min_length=6, max_length=12)


class TotpCancelResponse(BaseModel):
    cancelled: bool
    totp_enabled: bool
    totp_status: TotpStatusValue = "NOT_ENROLLED"


def _compute_totp_status(
    account: ParentAccountRecord | None,
    pending_store: PendingTotpStore,
) -> TotpStatusValue:
    if account is None:
        return "NOT_ENROLLED"
    if account.totp_secret_enc is not None:
        return "TOTP_ENABLED"
    if pending_store.get_active_pending(account.id) is not None:
        return "ENROLLMENT_PENDING"
    if account.totp_required:
        return "ENROLLMENT_REQUIRED"
    return "NOT_ENROLLED"


@router.post("/login", response_model=AuthSessionResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
) -> AuthSessionResponse:
    """Authenticate an ADMIN_PARENT or CAREGIVER using Argon2id (+ optional TOTP MFA)."""
    repo = _get_auth_repository(request)
    store = get_session_store(request)
    limiter = _get_rate_limiter(request)
    settings: HomeguardSettings = request.app.state.settings
    client_ip = _client_ip(request)
    rate_key = f"{client_ip}:{payload.username.strip()}"

    if limiter.is_blocked(rate_key):
        log_diagnostic(
            logger,
            logging.WARNING,
            "security_audit",
            fields={"outcome": "blocked", "error_code": "AUTH_RATE_LIMITED"},
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Retry shortly.",
        )

    try:
        account = await asyncio.to_thread(
            repo.get_account_by_username,
            payload.username.strip(),
        )
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Authentication storage unavailable: {exc.error_code}",
        ) from exc

    password_valid = await asyncio.to_thread(
        lambda: (
            account is not None
            and account.active
            and verify_password(payload.password, account.argon2_hash)
        )
    )
    if account is None or not account.active or not password_valid:
        limiter.record_failure(rate_key)
        await asyncio.to_thread(
            _audit_auth_event,
            repo,
            actor_id=payload.username.strip()[:64] or "unknown",
            actor_role="SYSTEM",
            source_ip=client_ip,
            action="AUTH_LOGIN",
            target_id="session",
            outcome="DENIED",
            detail_flag="invalid_credentials",
        )
        log_diagnostic(
            logger,
            logging.WARNING,
            "security_audit",
            fields={"outcome": "rejected", "error_code": "AUTH_INVALID_CREDENTIALS"},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    if account.totp_secret_enc is not None and (
        not payload.totp_code or not verify_totp(account.totp_secret_enc, payload.totp_code)
    ):
        limiter.record_failure(rate_key)
        await asyncio.to_thread(
            _audit_auth_event,
            repo,
            actor_id=account.id,
            actor_role=account.role,
            source_ip=client_ip,
            action="AUTH_LOGIN",
            target_id=account.id,
            outcome="DENIED",
            detail_flag="invalid_totp",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Valid TOTP code is required.",
        )

    limiter.clear(rate_key)
    pending_store = _get_pending_totp_store(request)
    enrollment_pending = account.totp_required and account.totp_secret_enc is None
    session = store.create_session(
        account_id=account.id,
        username=account.username,
        role=account.role,
        grant_step_up=True,
        totp_enrollment_pending=enrollment_pending,
    )
    cookie_samesite, cookie_secure = _resolve_session_cookie_attrs(request, settings)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session.session_id,
        max_age=int(settings.security.session_max_lifetime_sec),
        httponly=True,
        samesite=cookie_samesite,
        secure=cookie_secure,
        path="/",
    )
    if request.cookies.get(DEMO_SESSION_COOKIE_NAME):
        response.delete_cookie(
            key=DEMO_SESSION_COOKIE_NAME,
            path="/",
            samesite=cookie_samesite,
            secure=cookie_secure,
        )
    await asyncio.to_thread(
        _audit_auth_event,
        repo,
        actor_id=account.id,
        actor_role=account.role,
        source_ip=client_ip,
        action="AUTH_LOGIN",
        target_id=account.id,
        outcome="OK",
        detail_flag="login_succeeded",
    )
    log_diagnostic(
        logger,
        logging.INFO,
        "security_audit",
        fields={
            "outcome": "succeeded",
            "method": request.method,
            "path": request.url.path,
            "status_code": status.HTTP_200_OK,
        },
    )
    return AuthSessionResponse(
        account_id=account.id,
        username=account.username,
        role=account.role,
        csrf_token=session.csrf_token,
        step_up_valid=store.has_valid_step_up(session),
        totp_enabled=account.totp_secret_enc is not None,
        totp_required=account.totp_required,
        totp_enrollment_pending=enrollment_pending,
        totp_status=_compute_totp_status(account, pending_store),
        caregiver_accounts_enabled=settings.caregiver_policy.caregiver_accounts_enabled,
        is_demo=session.is_demo,
    )


@router.post("/demo", response_model=AuthSessionResponse)
async def start_public_demo(
    request: Request,
    response: Response,
) -> AuthSessionResponse:
    """Launch an isolated ephemeral demo session with sample data and no real credentials."""
    manager = getattr(request.app.state, "public_demo_manager", None)
    if not isinstance(manager, PublicDemoManager):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Interactive demo mode is currently unavailable.",
        )
    settings: HomeguardSettings = request.app.state.settings
    existing_demo_id = request.cookies.get(DEMO_SESSION_COOKIE_NAME)
    sandbox, demo_session = await manager.start_or_reset_demo(
        existing_demo_id=existing_demo_id,
    )
    cookie_samesite, cookie_secure = _resolve_session_cookie_attrs(request, settings)
    response.set_cookie(
        key=DEMO_SESSION_COOKIE_NAME,
        value=sandbox.demo_id,
        httponly=True,
        samesite=cookie_samesite,
        secure=cookie_secure,
        path="/",
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=demo_session.session_id,
        httponly=True,
        samesite=cookie_samesite,
        secure=cookie_secure,
        path="/",
    )
    return AuthSessionResponse(
        account_id=demo_session.account_id,
        username=demo_session.username,
        role=demo_session.role,
        csrf_token=demo_session.csrf_token,
        step_up_valid=True,
        totp_enabled=False,
        totp_required=False,
        totp_enrollment_pending=False,
        totp_status="NOT_ENROLLED",
        caregiver_accounts_enabled=settings.caregiver_policy.caregiver_accounts_enabled,
        is_demo=True,
    )


@router.post("/demo/reset", response_model=AuthSessionResponse)
async def reset_public_demo(
    request: Request,
    response: Response,
) -> AuthSessionResponse:
    """Reset the active isolated demo session back to initial seeded state."""
    manager = getattr(request.app.state, "public_demo_manager", None)
    if not isinstance(manager, PublicDemoManager):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Interactive demo mode is currently unavailable.",
        )
    demo_id = request.cookies.get(DEMO_SESSION_COOKIE_NAME)
    existing = manager.get_demo(demo_id)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Active demo session required.",
        )
    inner_store: AuthSessionStore | None = getattr(
        existing.demo_app.state,
        "auth_session_store",
        None,
    )
    inner_cookie = request.cookies.get(SESSION_COOKIE_NAME)
    inner_session = inner_store.get_valid_session(inner_cookie) if inner_store else None
    csrf_header = request.headers.get(CSRF_HEADER_NAME)
    if (
        inner_store is None
        or inner_session is None
        or not inner_session.is_demo
        or not inner_store.validate_csrf(inner_session, csrf_header)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or invalid CSRF token.",
        )

    settings: HomeguardSettings = request.app.state.settings
    sandbox, demo_session = await manager.start_or_reset_demo(existing_demo_id=demo_id)
    cookie_samesite, cookie_secure = _resolve_session_cookie_attrs(request, settings)
    response.set_cookie(
        key=DEMO_SESSION_COOKIE_NAME,
        value=sandbox.demo_id,
        httponly=True,
        samesite=cookie_samesite,
        secure=cookie_secure,
        path="/",
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=demo_session.session_id,
        httponly=True,
        samesite=cookie_samesite,
        secure=cookie_secure,
        path="/",
    )
    return AuthSessionResponse(
        account_id=demo_session.account_id,
        username=demo_session.username,
        role=demo_session.role,
        csrf_token=demo_session.csrf_token,
        step_up_valid=True,
        totp_enabled=False,
        totp_required=False,
        totp_enrollment_pending=False,
        totp_status="NOT_ENROLLED",
        caregiver_accounts_enabled=settings.caregiver_policy.caregiver_accounts_enabled,
        is_demo=True,
    )


@router.post("/step-up", response_model=AuthSessionResponse)
async def step_up(
    payload: StepUpRequest,
    request: Request,
    session: AuthSession = Depends(require_csrf_allow_pending),  # noqa: B008
) -> AuthSessionResponse:
    """Re-verify credentials to grant a fresh 5-minute privileged step-up window."""
    repo = _get_auth_repository(request)
    store = get_session_store(request)
    pending_store = _get_pending_totp_store(request)
    settings: HomeguardSettings = request.app.state.settings
    client_ip = _client_ip(request)

    try:
        account = await asyncio.to_thread(repo.get_account_by_id, session.account_id)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Authentication storage unavailable: {exc.error_code}",
        ) from exc
    password_ok = await asyncio.to_thread(
        lambda: (
            account is not None
            and account.active
            and verify_password(payload.password, account.argon2_hash)
        )
    )
    if account is None or not account.active or not password_ok:
        await asyncio.to_thread(
            _audit_auth_event,
            repo,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=client_ip,
            action="AUTH_STEP_UP",
            target_id=session.account_id,
            outcome="DENIED",
            detail_flag="step_up_invalid_password",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Step-up password verification failed.",
        )

    if account.totp_secret_enc is not None and (
        not payload.totp_code or not verify_totp(account.totp_secret_enc, payload.totp_code)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Step-up TOTP verification failed.",
        )

    store.grant_step_up(session.session_id)
    await asyncio.to_thread(
        _audit_auth_event,
        repo,
        actor_id=session.account_id,
        actor_role=session.role,
        source_ip=client_ip,
        action="AUTH_STEP_UP",
        target_id=session.account_id,
        outcome="OK",
        detail_flag="step_up_granted",
    )
    return AuthSessionResponse(
        account_id=account.id,
        username=account.username,
        role=account.role,
        csrf_token=session.csrf_token,
        step_up_valid=store.has_valid_step_up(session),
        totp_enabled=account.totp_secret_enc is not None,
        totp_required=account.totp_required,
        totp_enrollment_pending=session.totp_enrollment_pending,
        totp_status=_compute_totp_status(account, pending_store),
        caregiver_accounts_enabled=settings.caregiver_policy.caregiver_accounts_enabled,
        is_demo=session.is_demo,
    )


@router.post("/logout", status_code=status.HTTP_200_OK)
async def logout(
    request: Request,
    response: Response,
    session: AuthSession = Depends(require_csrf_allow_pending),  # noqa: B008
) -> dict[str, str]:
    """Revoke the current session cookie."""
    store: AuthSessionStore = get_session_store(request)
    repo = _get_auth_repository(request)
    pending_store = _get_pending_totp_store(request)
    pending_store.discard(session.account_id)
    store.revoke_session(session.session_id)
    settings: HomeguardSettings = request.app.state.settings
    cookie_samesite, cookie_secure = _resolve_session_cookie_attrs(request, settings)
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        samesite=cookie_samesite,
        secure=cookie_secure,
    )
    await asyncio.to_thread(
        _audit_auth_event,
        repo,
        actor_id=session.account_id,
        actor_role=session.role,
        source_ip=_client_ip(request),
        action="AUTH_LOGOUT",
        target_id=session.account_id,
        outcome="OK",
        detail_flag="logout",
    )
    log_diagnostic(
        logger,
        logging.INFO,
        "security_audit",
        fields={
            "outcome": "succeeded",
            "error_code": "AUTH_LOGOUT",
            "method": request.method,
            "path": request.url.path,
            "status_code": status.HTTP_200_OK,
        },
    )
    return {"status": "logged_out"}


@router.get("/me", response_model=AuthSessionResponse)
async def get_me(
    request: Request,
    session: AuthSession = Depends(require_authenticated_session_allow_pending),  # noqa: B008
) -> AuthSessionResponse:
    """Return the authenticated session summary and CSRF token."""
    repo = _get_auth_repository(request)
    store = get_session_store(request)
    pending_store = _get_pending_totp_store(request)
    settings: HomeguardSettings = request.app.state.settings
    try:
        account = await asyncio.to_thread(repo.get_account_by_id, session.account_id)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Authentication storage unavailable: {exc.error_code}",
        ) from exc
    return AuthSessionResponse(
        account_id=session.account_id,
        username=session.username,
        role=session.role,
        csrf_token=session.csrf_token,
        step_up_valid=store.has_valid_step_up(session),
        totp_enabled=bool(account and account.totp_secret_enc is not None),
        totp_required=bool(account and account.totp_required),
        totp_enrollment_pending=session.totp_enrollment_pending,
        totp_status=_compute_totp_status(account, pending_store),
        caregiver_accounts_enabled=settings.caregiver_policy.caregiver_accounts_enabled,
        is_demo=session.is_demo,
    )


@router.get("/accounts", response_model=list[AccountSummaryResponse])
async def list_accounts(
    request: Request,
    _session: _DEP_ACCOUNT_READ,
    include_inactive: bool = False,
) -> list[AccountSummaryResponse]:
    """List parent and caregiver accounts (ADMIN_PARENT + <=5m step-up)."""
    repo = _get_auth_repository(request)
    pending_store = _get_pending_totp_store(request)
    try:
        items = await asyncio.to_thread(repo.list_accounts, include_inactive=include_inactive)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Authentication storage unavailable: {exc.error_code}",
        ) from exc
    return [
        AccountSummaryResponse(
            account_id=item.id,
            username=item.username,
            role=item.role,
            active=item.active,
            totp_enabled=item.totp_secret_enc is not None,
            totp_required=item.totp_required,
            totp_status=_compute_totp_status(item, pending_store),
            created_at_utc=item.created_at_utc,
        )
        for item in items
    ]


@router.delete("/accounts/{account_id}", response_model=RemoveAccountResponse)
async def remove_account(
    account_id: str,
    request: Request,
    session: _DEP_ACCOUNT_WRITE,
) -> RemoveAccountResponse:
    """Soft-deactivate a household member, revoke active sessions, and purge pending TOTP."""
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an active administrator parent can remove household members.",
        )

    repo = _get_auth_repository(request)
    store = get_session_store(request)
    pending_store = _get_pending_totp_store(request)
    client_ip = _client_ip(request)

    if account_id.strip() == session.account_id:
        _audit_auth_event(
            repo,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=client_ip,
            action="HOUSEHOLD_MEMBER_REMOVED",
            target_id=session.account_id,
            outcome="DENIED",
            detail_flag="self_removal_forbidden",
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot remove your own administrator account.",
        )

    try:
        removed_account, already_removed = await asyncio.to_thread(
            repo.deactivate_account,
            target_account_id=account_id,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=client_ip,
        )
    except PersistenceError as exc:
        if exc.error_code == "ACCOUNT_NOT_FOUND":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Household account not found.",
            ) from exc
        if exc.error_code in {"SELF_REMOVAL_FORBIDDEN", "LAST_ADMIN_PROTECTED"}:
            _audit_auth_event(
                repo,
                actor_id=session.account_id,
                actor_role=session.role,
                source_ip=client_ip,
                action="HOUSEHOLD_MEMBER_REMOVED",
                target_id=account_id.strip() or "unknown",
                outcome="DENIED",
                detail_flag=exc.error_code.lower(),
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        if exc.error_code == "ACTOR_UNAUTHORIZED":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        correlation_id = f"corr-{uuid4().hex[:12]}"
        log_diagnostic(
            logger,
            logging.ERROR,
            "security_audit",
            fields={
                "correlation_id": correlation_id,
                "error_code": exc.error_code,
                "outcome": "failed",
            },
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not remove household account ({correlation_id}): {exc.error_code}",
        ) from exc

    revoked_sessions = store.revoke_account_sessions(removed_account.id)
    pending_store.discard(removed_account.id)
    log_diagnostic(
        logger,
        logging.INFO,
        "security_audit",
        fields={
            "outcome": "succeeded",
            "method": request.method,
            "path": request.url.path,
            "status_code": status.HTTP_200_OK,
        },
    )
    return RemoveAccountResponse(
        account_id=removed_account.id,
        username=removed_account.username,
        role=removed_account.role,
        active=removed_account.active,
        revoked_sessions=revoked_sessions,
        already_removed=already_removed,
    )


@router.post(
    "/accounts",
    response_model=AccountSummaryResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_account(
    payload: CreateAccountRequest,
    request: Request,
    session: _DEP_ACCOUNT_WRITE,
) -> AccountSummaryResponse:
    """Create a parent or caregiver account without auto-activating or exposing TOTP secrets."""
    repo = _get_auth_repository(request)
    try:
        pw_hash = await asyncio.to_thread(hash_password, payload.password)
        created = await asyncio.to_thread(
            repo.create_account,
            username=payload.username.strip(),
            argon2_hash=pw_hash,
            role=payload.role,
            totp_secret_enc=None,
            totp_required=payload.enable_totp,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except PersistenceError as exc:
        correlation_id = f"corr-{uuid4().hex[:12]}"
        if exc.error_code in {
            "ACCOUNT_USERNAME_EXISTS",
            "ACCOUNT_USERNAME_RETIRED",
            "DB_CONSTRAINT_VIOLATION",
        }:
            _audit_auth_event(
                repo,
                actor_id=session.account_id,
                actor_role=session.role,
                source_ip=_client_ip(request),
                action="AUTH_ACCOUNT_CREATE",
                target_id="account",
                outcome="DENIED",
                detail_flag=exc.error_code.lower(),
            )
            log_diagnostic(
                logger,
                logging.WARNING,
                "security_audit",
                fields={
                    "correlation_id": correlation_id,
                    "error_code": exc.error_code,
                    "outcome": "rejected",
                },
            )
            detail_msg = (
                str(exc)
                if exc.error_code in {"ACCOUNT_USERNAME_EXISTS", "ACCOUNT_USERNAME_RETIRED"}
                else "Could not create account: username or account constraint conflict."
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=detail_msg,
            ) from exc

        log_diagnostic(
            logger,
            logging.ERROR,
            "security_audit",
            fields={
                "correlation_id": correlation_id,
                "error_code": exc.error_code,
                "outcome": "failed",
            },
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not create account ({correlation_id}): {exc.error_code}",
        ) from exc

    return AccountSummaryResponse(
        account_id=created.id,
        username=created.username,
        role=created.role,
        active=created.active,
        totp_enabled=False,
        totp_required=created.totp_required,
        totp_status="ENROLLMENT_REQUIRED" if created.totp_required else "NOT_ENROLLED",
        created_at_utc=created.created_at_utc,
    )


@router.post("/totp/setup", response_model=TotpSetupPendingResponse)
async def setup_own_totp(
    request: Request,
    session: _DEP_OWN_TOTP_STEP_UP,
) -> TotpSetupPendingResponse:
    """Start 2-phase TOTP enrollment; generates pending secret without activating it yet."""
    repo = _get_auth_repository(request)
    pending_store = _get_pending_totp_store(request)
    try:
        account = await asyncio.to_thread(repo.get_account_by_id, session.account_id)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Authentication storage unavailable: {exc.error_code}",
        ) from exc
    if account is None or not account.active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")
    replacing_active = account.totp_secret_enc is not None
    pending = pending_store.create_pending(
        account_id=account.id,
        username=account.username,
        replacing_active=replacing_active,
    )
    await asyncio.to_thread(
        _audit_auth_event,
        repo,
        actor_id=session.account_id,
        actor_role=session.role,
        source_ip=_client_ip(request),
        action="AUTH_TOTP_ENROLLMENT_STARTED",
        target_id=session.account_id,
        outcome="OK",
        detail_flag="pending_rotation" if replacing_active else "pending_new",
    )
    return TotpSetupPendingResponse(
        pending_id=pending.pending_id,
        totp_provisioning_uri=pending.provisioning_uri,
        manual_secret=pending.secret,
        totp_enabled=replacing_active,
        replacing_active=replacing_active,
        expires_in_seconds=int(pending_store.ttl_seconds),
    )


@router.post("/totp/confirm", response_model=AccountSummaryResponse)
async def confirm_own_totp(
    payload: TotpConfirmRequest,
    request: Request,
    session: _DEP_OWN_TOTP_STEP_UP,
) -> AccountSummaryResponse:
    """Verify 6-digit code against pending secret and activate TOTP in SQLCipher."""
    repo = _get_auth_repository(request)
    store = get_session_store(request)
    pending_store = _get_pending_totp_store(request)
    try:
        account = await asyncio.to_thread(repo.get_account_by_id, session.account_id)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Authentication storage unavailable: {exc.error_code}",
        ) from exc
    if account is None or not account.active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")

    try:
        pending = pending_store.confirm_and_consume(
            account_id=account.id,
            pending_id=payload.pending_id,
            totp_code=payload.totp_code,
            confirm_replace=payload.confirm_replace,
            has_active_secret=account.totp_secret_enc is not None,
        )
    except PendingTotpError as exc:
        await asyncio.to_thread(
            _audit_auth_event,
            repo,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
            action="AUTH_TOTP_CONFIRM",
            target_id=session.account_id,
            outcome="DENIED",
            detail_flag=exc.error_code.lower(),
        )
        if exc.error_code == "TOTP_PENDING_EXPIRED":
            raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc
        if exc.error_code == "TOTP_REPLACE_CONFIRMATION_REQUIRED":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        if exc.error_code == "TOTP_CONFIRM_ATTEMPTS_EXCEEDED":
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=str(exc),
            ) from exc
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    try:
        def _activate_and_reload() -> ParentAccountRecord | None:
            repo.set_totp_secret(
                account_id=session.account_id,
                totp_secret_enc=pending.secret,
                actor_id=session.account_id,
                actor_role=session.role,
                source_ip=_client_ip(request),
            )
            return repo.get_account_by_id(session.account_id)

        updated = await asyncio.to_thread(_activate_and_reload)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Authentication storage unavailable: {exc.error_code}",
        ) from exc
    store.clear_totp_enrollment_pending(session.session_id)
    assert updated is not None
    return AccountSummaryResponse(
        account_id=updated.id,
        username=updated.username,
        role=updated.role,
        active=updated.active,
        totp_enabled=updated.totp_secret_enc is not None,
        totp_required=updated.totp_required,
        totp_status="TOTP_ENABLED",
        created_at_utc=updated.created_at_utc,
    )


@router.post("/totp/disable", response_model=AccountSummaryResponse)
async def disable_own_totp(
    payload: TotpDisableRequest,
    request: Request,
    session: _DEP_OWN_TOTP_STEP_UP,
) -> AccountSummaryResponse:
    """Disable own active TOTP after step-up, password, and valid 6-digit code verification."""
    repo = _get_auth_repository(request)
    pending_store = _get_pending_totp_store(request)
    try:
        account = await asyncio.to_thread(repo.get_account_by_id, session.account_id)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Authentication storage unavailable: {exc.error_code}",
        ) from exc
    if account is None or not account.active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")
    if account.totp_secret_enc is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Two-factor authentication is not currently enabled.",
        )
    if account.totp_required:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Two-factor authentication is required by policy for this account.",
        )
    pw_ok = await asyncio.to_thread(verify_password, payload.password, account.argon2_hash)
    if not pw_ok or not verify_totp(account.totp_secret_enc, payload.totp_code):
        await asyncio.to_thread(
            _audit_auth_event,
            repo,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
            action="AUTH_TOTP_DISABLE",
            target_id=session.account_id,
            outcome="DENIED",
            detail_flag="invalid_credentials_or_totp",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password and valid 6-digit authenticator code are required.",
        )

    pending_store.discard(session.account_id)
    try:
        def _disable_and_reload() -> ParentAccountRecord | None:
            repo.set_totp_secret(
                account_id=session.account_id,
                totp_secret_enc=None,
                actor_id=session.account_id,
                actor_role=session.role,
                source_ip=_client_ip(request),
            )
            return repo.get_account_by_id(session.account_id)

        updated = await asyncio.to_thread(_disable_and_reload)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Authentication storage unavailable: {exc.error_code}",
        ) from exc
    assert updated is not None
    return AccountSummaryResponse(
        account_id=updated.id,
        username=updated.username,
        role=updated.role,
        active=updated.active,
        totp_enabled=False,
        totp_required=updated.totp_required,
        totp_status="NOT_ENROLLED",
        created_at_utc=updated.created_at_utc,
    )


@router.post("/totp/cancel", response_model=TotpCancelResponse)
async def cancel_own_totp(
    request: Request,
    session: _DEP_OWN_TOTP_STEP_UP,
) -> TotpCancelResponse:
    """Discard any pending TOTP enrollment without altering the account's active secret."""
    repo = _get_auth_repository(request)
    pending_store = _get_pending_totp_store(request)
    cancelled = pending_store.discard(session.account_id)
    try:
        account = await asyncio.to_thread(repo.get_account_by_id, session.account_id)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Authentication storage unavailable: {exc.error_code}",
        ) from exc
    return TotpCancelResponse(
        cancelled=cancelled,
        totp_enabled=bool(account and account.totp_secret_enc is not None),
        totp_status=_compute_totp_status(account, pending_store),
    )
