"""Authentication, Argon2id, offline TOTP, CSRF, step-up, and 8-domain RBAC."""

from homeguard.security.dependencies import (
    get_session_store,
    require_authenticated_session,
    require_authenticated_session_allow_pending,
    require_csrf,
    require_csrf_allow_pending,
    require_own_totp_step_up,
    require_permission,
)
from homeguard.security.passwords import hash_password, verify_password
from homeguard.security.rbac import (
    PermissionDomain,
    is_action_permitted,
    requires_step_up,
)
from homeguard.security.sessions import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    AuthSession,
    AuthSessionStore,
    LoginRateLimiter,
)
from homeguard.security.totp import (
    PendingTotpEnrollment,
    PendingTotpError,
    PendingTotpStore,
    build_provisioning_uri,
    compute_totp,
    generate_totp_secret,
    verify_totp,
)

__all__ = [
    "AuthSession",
    "AuthSessionStore",
    "CSRF_HEADER_NAME",
    "LoginRateLimiter",
    "PendingTotpEnrollment",
    "PendingTotpError",
    "PendingTotpStore",
    "PermissionDomain",
    "SESSION_COOKIE_NAME",
    "build_provisioning_uri",
    "compute_totp",
    "generate_totp_secret",
    "get_session_store",
    "hash_password",
    "is_action_permitted",
    "require_authenticated_session",
    "require_authenticated_session_allow_pending",
    "require_csrf",
    "require_csrf_allow_pending",
    "require_own_totp_step_up",
    "require_permission",
    "requires_step_up",
    "verify_password",
    "verify_totp",
]
