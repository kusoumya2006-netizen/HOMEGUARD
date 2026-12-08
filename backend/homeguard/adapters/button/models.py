"""Physical push-button models distinguishing normal taps and emergency long-press."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum


class ButtonAction(StrEnum):
    """Canonical physical push-button actions."""

    TAP_CONFIRM = "TAP_CONFIRM"
    TAP_HELP = "TAP_HELP"
    LONG_PRESS_EMERGENCY = "LONG_PRESS_EMERGENCY"


class ButtonTapIntent(StrEnum):
    """Semantic intent for short presses (< 3000 ms)."""

    CONFIRM = "CONFIRM"
    HELP = "HELP"


@dataclass(frozen=True, slots=True)
class ButtonEvent:
    """Canonical physical push-button event recognized by a ButtonInputPort."""

    event_id: str
    action: ButtonAction
    physical_hold_duration_ms: float
    recognized_at_utc: datetime
    recognized_monotonic_ns: int
    source_adapter: str
    button_id: str

    def __post_init__(self) -> None:
        if not self.event_id.strip():
            raise ValueError("event_id must be non-empty")
        if not self.source_adapter.strip():
            raise ValueError("source_adapter must be non-empty")
        if not self.button_id.strip():
            raise ValueError("button_id must be non-empty")
        if isinstance(self.physical_hold_duration_ms, bool) or self.physical_hold_duration_ms < 0:
            raise ValueError("physical_hold_duration_ms must be >= 0")
        if self.recognized_at_utc.tzinfo is None:
            raise ValueError("recognized_at_utc must be timezone-aware")
        if self.recognized_at_utc.utcoffset() != UTC.utcoffset(self.recognized_at_utc):
            object.__setattr__(
                self,
                "recognized_at_utc",
                self.recognized_at_utc.astimezone(UTC),
            )


@dataclass(frozen=True, slots=True)
class ButtonHealthReport:
    """Operational status snapshot for a button adapter."""

    adapter_id: str
    adapter_type: str
    running: bool
    long_press_threshold_ms: float
    checked_at_utc: datetime
