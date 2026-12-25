"""Contact-chatter debouncing within the documented 500-1500 ms window."""

from __future__ import annotations

import time
from collections.abc import Callable

from homeguard.adapters.door.models import DoorEvent, DoorEventType

MIN_DEBOUNCE_MS = 500
MAX_DEBOUNCE_MS = 1500
DEFAULT_DEBOUNCE_MS = 750

_DEBOUNCED_EVENT_TYPES: frozenset[DoorEventType] = frozenset(
    {
        DoorEventType.DOOR_OPENED,
        DoorEventType.DOOR_CLOSED,
        DoorEventType.LOCK_CHANGED,
    }
)


class ContactDebouncer:
    """Suppresses rapid physical contact chatter below the configured debounce window."""

    def __init__(
        self,
        debounce_ms: int = DEFAULT_DEBOUNCE_MS,
        *,
        monotonic_ns_fn: Callable[[], int] = time.monotonic_ns,
    ) -> None:
        if isinstance(debounce_ms, bool) or not (MIN_DEBOUNCE_MS <= debounce_ms <= MAX_DEBOUNCE_MS):
            raise ValueError(
                f"debounce_ms must be between {MIN_DEBOUNCE_MS} and {MAX_DEBOUNCE_MS} ms"
            )
        self._debounce_ms = debounce_ms
        self._monotonic_ns_fn = monotonic_ns_fn
        self._last_contact_ms: dict[tuple[str, str, str], float] = {}

    @property
    def debounce_ms(self) -> int:
        """Configured contact debounce window in milliseconds."""
        return self._debounce_ms

    def should_accept(self, event: DoorEvent, *, now_ms: float | None = None) -> bool:
        """Return True if ``event`` passes debouncing, False if suppressed as chatter."""
        if event.event_type not in _DEBOUNCED_EVENT_TYPES:
            return True

        current_ms = (
            float(now_ms)
            if now_ms is not None
            else self._monotonic_ns_fn() / 1_000_000.0
        )
        channel = "lock" if event.event_type == DoorEventType.LOCK_CHANGED else "contact"
        key = (event.source_adapter, event.door_id, channel)
        previous_ms = self._last_contact_ms.get(key)
        if previous_ms is not None and (current_ms - previous_ms) < float(self._debounce_ms):
            return False

        self._last_contact_ms[key] = current_ms
        return True

    def reset(self, door_id: str | None = None) -> None:
        """Clear recorded debounce timestamps for ``door_id`` or all doors."""
        if door_id is None:
            self._last_contact_ms.clear()
            return
        keys_to_remove = [key for key in self._last_contact_ms if key[1] == door_id]
        for key in keys_to_remove:
            del self._last_contact_ms[key]
