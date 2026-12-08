"""Fail-closed 8-domain RBAC matrix matching architecture.md §7.1."""

from __future__ import annotations

from enum import StrEnum

from homeguard.config.settings import CaregiverPolicySettings
from homeguard.domain.enums import Role


class PermissionDomain(StrEnum):
    """Eight parent/caregiver authorization domains defined in architecture.md §7.1."""

    CONFIRM_ARRIVAL = "CONFIRM_ARRIVAL"
    ROUTINE_MODIFY = "ROUTINE_MODIFY"
    SKIP_OR_VERIFY_STEP = "SKIP_OR_VERIFY_STEP"
    PAUSE_RESUME = "PAUSE_RESUME"
    ACK_EMERGENCY = "ACK_EMERGENCY"
    CLEAR_EMERGENCY = "CLEAR_EMERGENCY"
    ACCOUNT_AND_SECURITY = "ACCOUNT_AND_SECURITY"
    BACKUP_AND_RECOVERY = "BACKUP_AND_RECOVERY"


_STEP_UP_DOMAINS: frozenset[PermissionDomain] = frozenset(
    {
        PermissionDomain.CLEAR_EMERGENCY,
        PermissionDomain.ACCOUNT_AND_SECURITY,
        PermissionDomain.BACKUP_AND_RECOVERY,
    }
)


def requires_step_up(domain: PermissionDomain) -> bool:
    """Return True when ``domain`` mandates <= 5 min step-up re-authentication."""
    return domain in _STEP_UP_DOMAINS


def is_action_permitted(
    role: Role,
    domain: PermissionDomain,
    policy: CaregiverPolicySettings,
) -> bool:
    """Enforce fail-closed ADMIN_PARENT vs CAREGIVER permission matrix."""
    if role == Role.ADMIN_PARENT:
        return True

    if role != Role.CAREGIVER or not policy.caregiver_accounts_enabled:
        return False

    if domain == PermissionDomain.CONFIRM_ARRIVAL:
        return policy.allow_arrival_confirmation
    if domain == PermissionDomain.SKIP_OR_VERIFY_STEP:
        return policy.allow_task_skip_or_verify
    if domain == PermissionDomain.PAUSE_RESUME:
        return policy.allow_pause_resume
    if domain == PermissionDomain.ACK_EMERGENCY:
        return policy.allow_emergency_ack

    # ROUTINE_MODIFY, CLEAR_EMERGENCY, ACCOUNT_AND_SECURITY, BACKUP_AND_RECOVERY:
    # always denied for CAREGIVER even if caregiver_accounts_enabled is True.
    return False
