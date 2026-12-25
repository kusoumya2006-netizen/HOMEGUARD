"""FastAPI dependencies enforcing authentication, CSRF, 8-domain RBAC, and step-up."""

from __future__ import annotations

import logging
from collections.abc import Callable

from fastapi import Depends, HTTPException, Request, status

from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import HomeguardSettings
from homeguard.persistence.auth_repository import AuthRepository
from homeguard.persistence.errors import PersistenceError
from homeguard.security.rbac import PermissionDomain, is_action_permitted, requires_step_up
from homeguard.security.sessions import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    AuthSession,
    AuthSessionStore,
)

logger = logging.getLogger(__name__)


def get_session_store(request: Request) -> AuthSessionStore:
    store = getattr(request.app.state, "auth_session_store", None)
    if not isinstance(store, AuthSessionStore):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication subsystem not initialized.",
        )
    return store


def require_authenticated_session_allow_pending(request: Request) -> AuthSession:
    """Require valid session cookie, permitting accounts still finishing mandatory TOTP setup."""
    store = get_session_store(request)
    cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
    session, reason = store.get_valid_session_with_reason(cookie_val)
    if session is None:
        reason_code = {
            "missing_cookie": "AUTH_MISSING_COOKIE",
            "not_found": "AUTH_SESSION_NOT_FOUND",
            "idle_expired": "AUTH_SESSION_IDLE_EXPIRED",
            "max_expired": "AUTH_SESSION_MAX_EXPIRED",
        }.get(reason, "AUTH_UNAUTHORIZED")
        log_diagnostic(
            logger,
            logging.INFO if reason == "missing_cookie" else logging.WARNING,
            "security_audit",
            fields={
                "outcome": "rejected",
                "error_code": reason_code,
                "method": request.method,
                "path": request.url.path,
                "status_code": status.HTTP_401_UNAUTHORIZED,
            },
        )
        detail = (
            "Session expired. Please sign in again."
            if reason in {"idle_expired", "max_expired"}
            else "Authentication required."
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
        )
    repo = getattr(request.app.state, "auth_repository", None)
    if isinstance(repo, AuthRepository):
        try:
            account = repo.get_account_by_id(session.account_id)
        except PersistenceError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Authentication storage unavailable: {exc.error_code}",
            ) from exc
        if account is None or not account.active:
            store.revoke_account_sessions(session.account_id)
            log_diagnostic(
                logger,
                logging.WARNING,
                "security_audit",
                fields={
                    "outcome": "rejected",
                    "error_code": "AUTH_ACCOUNT_INACTIVE",
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": status.HTTP_401_UNAUTHORIZED,
                },
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required.",
            )
    return session


def require_authenticated_session(request: Request) -> AuthSession:
    """Require a valid session that is not blocked by mandatory pending TOTP enrollment."""
    session = require_authenticated_session_allow_pending(request)
    if session.totp_enrollment_pending:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="TOTP_ENROLLMENT_REQUIRED",
        )
    return session


def require_csrf_allow_pending(
    request: Request,
    session: AuthSession = Depends(require_authenticated_session_allow_pending),  # noqa: B008
) -> AuthSession:
    """Enforce X-CSRF-Token header even while finishing mandatory TOTP enrollment."""
    store = get_session_store(request)
    token = request.headers.get(CSRF_HEADER_NAME)
    if not store.validate_csrf(session, token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or invalid CSRF token.",
        )
    return session


def require_csrf(
    request: Request,
    session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> AuthSession:
    """Enforce X-CSRF-Token header matching a fully enrolled authenticated session."""
    store = get_session_store(request)
    token = request.headers.get(CSRF_HEADER_NAME)
    if not store.validate_csrf(session, token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or invalid CSRF token.",
        )
    return session


def require_own_totp_step_up(
    request: Request,
    session: AuthSession = Depends(require_csrf_allow_pending),  # noqa: B008
) -> AuthSession:
    """Authorize any authenticated user (ADMIN_PARENT or CAREGIVER) to manage own TOTP."""
    store = get_session_store(request)
    if not store.has_valid_step_up(session):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="STEP_UP_REQUIRED",
        )
    return session


def require_permission(
    domain: PermissionDomain,
    *,
    mutate: bool = True,
) -> Callable[..., AuthSession]:
    """Dependency factory enforcing RBAC, CSRF (on mutations), and <=5 min step-up."""

    def _dependency(
        request: Request,
        session: AuthSession = Depends(  # noqa: B008
            require_csrf if mutate else require_authenticated_session
        ),
    ) -> AuthSession:
        settings: HomeguardSettings = request.app.state.settings
        if not is_action_permitted(session.role, domain, settings.caregiver_policy):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role {session.role.value} lacks permission for {domain.value}.",
            )
        if requires_step_up(domain):
            store = get_session_store(request)
            if not store.has_valid_step_up(session):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="STEP_UP_REQUIRED",
                )
        return session

    return _dependency
