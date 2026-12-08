"""Authoritative domain enumerations for HOMEGUARD AI (Phase 1)."""

from __future__ import annotations

from enum import StrEnum


class EnvironmentMode(StrEnum):
    """Runtime environment mode."""

    DEVELOPMENT = "development"
    TEST = "test"
    LOCAL_APPLIANCE = "local_appliance"


class ArrivalStatus(StrEnum):
    """Explicit separation of physical door detection and arrival confirmation."""

    DOOR_OPEN_DETECTED = "DOOR_OPEN_DETECTED"
    CHILD_SELF_CONFIRMED = "CHILD_SELF_CONFIRMED"
    PARENT_CONFIRMED = "PARENT_CONFIRMED"
    UNCONFIRMED_DISMISSED = "UNCONFIRMED_DISMISSED"


class VerificationStatus(StrEnum):
    """Five-category task verification provenance."""

    SENSOR_VERIFIED = "SENSOR_VERIFIED"
    PARENT_VERIFIED = "PARENT_VERIFIED"
    CHILD_REPORTED = "CHILD_REPORTED"
    DURATION_ELAPSED = "DURATION_ELAPSED"
    UNVERIFIED = "UNVERIFIED"


class FsmState(StrEnum):
    """Authoritative 15-state session FSM."""

    IDLE = "IDLE"
    ARRIVAL_CONFIRMATION = "ARRIVAL_CONFIRMATION"
    SESSION_ACTIVE = "SESSION_ACTIVE"
    TASK_PROMPTING = "TASK_PROMPTING"
    AWAITING_COMPLETION = "AWAITING_COMPLETION"
    REMINDER_COOLDOWN = "REMINDER_COOLDOWN"
    HELP_INTERRUPT = "HELP_INTERRUPT"
    STEP_RESOLVED = "STEP_RESOLVED"
    STEP_CANNOT_COMPLETE = "STEP_CANNOT_COMPLETE"
    ESCALATED_UNVERIFIED = "ESCALATED_UNVERIFIED"
    ESCALATED_HELP = "ESCALATED_HELP"
    PARENT_PAUSED = "PARENT_PAUSED"
    SESSION_COMPLETE = "SESSION_COMPLETE"
    DEGRADED_RECOVERY_MODE = "DEGRADED_RECOVERY_MODE"
    EMERGENCY_ACTIVE = "EMERGENCY_ACTIVE"


class RecoveryGateState(StrEnum):
    """Separated operational storage recovery gates."""

    STORAGE_HEALTHY = "STORAGE_HEALTHY"
    OPERATIONAL_RECOVERY_AUTHORIZED = "OPERATIONAL_RECOVERY_AUTHORIZED"
    SESSION_RECONCILIATION_COMPLETE = "SESSION_RECONCILIATION_COMPLETE"


class MicState(StrEnum):
    """Entryway microphone privacy and LED indicator states."""

    CAPTURE_INACTIVE = "CAPTURE_INACTIVE"
    HARDWARE_MUTED = "HARDWARE_MUTED"
    STANDBY_WAKEWORD = "STANDBY_WAKEWORD"
    ACTIVE_LISTENING = "ACTIVE_LISTENING"
    PROCESSING_LOCAL = "PROCESSING_LOCAL"
    AUDIO_FAULT = "AUDIO_FAULT"


class Role(StrEnum):
    """Authorization roles defined in architecture.md §7.1."""

    ADMIN_PARENT = "ADMIN_PARENT"
    CAREGIVER = "CAREGIVER"
