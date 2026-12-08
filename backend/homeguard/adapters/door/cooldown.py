"""Active-session and re-entry cooldown filter for DOOR_OPENED events."""

from __future__ import annotations

import time
from collections.abc import Callable

from homeguard.adapters.door.models import DoorEvent, DoorEventType

DEFAULT_REENTRY_COOLDOWN_SEC = 120.0


class ActiveSessionCooldownFilter:
    """Suppresses redundant DOOR_OPENED events during active sessions or cooldown windows."""

    def __init__(
        self,
        cooldown_seconds: float = DEFAULT_REENTRY_COOLDOWN_SEC,
        *,
        monotonic_ns_fn: Callable[[], int] = time.monotonic_ns,
    ) -> None:
        if cooldown_seconds < 0:
            raise ValueError("cooldown_seconds must be >= 0")
        self._cooldown_ms = float(cooldown_seconds) * 1000.0
        self._monotonic_ns_fn = monotonic_ns_fn
        self._active_sessions: dict[str, bool] = {}
        self._last_entry_ms: dict[str, float] = {}

    @property
    def cooldown_seconds(self) -> float:
        """Configured re-entry cooldown window in seconds."""
        return self._cooldown_ms / 1000.0

    def set_active_session(self, door_id: str, active: bool) -> None:
        """Mark whether an arrival/welcome session is currently active for ``door_id``."""
        self._active_sessions[door_id] = active

    def is_session_active(self, door_id: str) -> bool:
        """Return whether ``door_id`` currently has an active arrival session."""
        return self._active_sessions.get(door_id, False)

    def should_suppress(self, event: DoorEvent, *, now_ms: float | None = None) -> bool:
        """Return True when ``DOOR_OPENED`` falls within active session or cooldown window."""
        if event.event_type != DoorEventType.DOOR_OPENED:
            return False

        if self._active_sessions.get(event.door_id, False):
            return True

        current_ms = (
            float(now_ms)
            if now_ms is not None
            else self._monotonic_ns_fn() / 1_000_000.0
        )
        last_ms = self._last_entry_ms.get(event.door_id)
        if last_ms is not None and (current_ms - last_ms) < self._cooldown_ms:
            return True

        self._last_entry_ms[event.door_id] = current_ms
        return False

    def clear(self, door_id: str | None = None) -> None:
        """Clear cooldown and active-session state for ``door_id`` or all doors."""
        if door_id is None:
            self._active_sessions.clear()
            self._last_entry_ms.clear()
            return
        self._active_sessions.pop(door_id, None)
        self._last_entry_ms.pop(door_id, None)
