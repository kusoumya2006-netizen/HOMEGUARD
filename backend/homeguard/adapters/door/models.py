"""Canonical credential-agnostic door adapter domain models."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum


class DoorAdapterError(Exception):
    """Base error raised by door adapter components."""


class DoorNormalizationError(DoorAdapterError):
    """Raised when a raw door payload cannot be safely normalized."""


class DoorEventType(StrEnum):
    """Supported canonical door adapter event types."""

    DOOR_OPENED = "DOOR_OPENED"
    DOOR_CLOSED = "DOOR_CLOSED"
    LOCK_CHANGED = "LOCK_CHANGED"
    DOOR_PROPPED_OPEN = "DOOR_PROPPED_OPEN"
    FORCED_ENTRY = "FORCED_ENTRY"
    HEARTBEAT = "HEARTBEAT"


class DoorPhysicalState(StrEnum):
    """Canonical physical door contact state."""

    OPEN = "OPEN"
    CLOSED = "CLOSED"
    UNKNOWN = "UNKNOWN"


class AdapterHealthState(StrEnum):
    """Health state of a door or button adapter."""

    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"
    STOPPED = "STOPPED"


class DoorEventDisposition(StrEnum):
    """Conditioning disposition recorded in DOOR_EVENTS."""

    EMITTED = "EMITTED"
    DEBOUNCED = "DEBOUNCED"
    DUPLICATE_IGNORED = "DUPLICATE_IGNORED"
    COOLDOWN_IGNORED = "COOLDOWN_IGNORED"
    ADAPTER_OFFLINE = "ADAPTER_OFFLINE"


@dataclass(frozen=True, slots=True)
class DoorEvent:
    """Canonical credential-agnostic smart-door event."""

    event_id: str
    occurred_at_utc: datetime
    door_id: str
    event_type: DoorEventType
    door_state: DoorPhysicalState
    sequence_no: int
    source_adapter: str
    health_state: AdapterHealthState
    external_event_id: str

    def __post_init__(self) -> None:
        if not self.event_id.strip():
            raise ValueError("event_id must be non-empty")
        if not self.door_id.strip():
            raise ValueError("door_id must be non-empty")
        if not self.source_adapter.strip():
            raise ValueError("source_adapter must be non-empty")
        if not self.external_event_id.strip():
            raise ValueError("external_event_id must be non-empty")
        if isinstance(self.sequence_no, bool) or self.sequence_no < 0:
            raise ValueError("sequence_no must be a non-negative integer")
        if self.occurred_at_utc.tzinfo is None:
            raise ValueError("occurred_at_utc must be timezone-aware")
        if self.occurred_at_utc.utcoffset() != UTC.utcoffset(self.occurred_at_utc):
            object.__setattr__(
                self,
                "occurred_at_utc",
                self.occurred_at_utc.astimezone(UTC),
            )


@dataclass(frozen=True, slots=True)
class AdapterHealthReport:
    """Snapshot of a door adapter's operational health."""

    adapter_id: str
    adapter_type: str
    health_state: AdapterHealthState
    connected: bool
    last_heartbeat_utc: datetime | None
    heartbeat_age_seconds: float | None
    reconnect_attempts: int = 0
    last_error_code: str | None = None
    checked_at_utc: datetime | None = None


@dataclass(frozen=True, slots=True)
class DoorConditioningDecision:
    """Outcome of running a DoorEvent through the conditioning pipeline."""

    event: DoorEvent
    disposition: DoorEventDisposition
    persisted: bool
    delivered: bool
    reason: str
