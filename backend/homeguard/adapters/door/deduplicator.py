"""Sequence deduplication and external_event_id replay protection."""

from __future__ import annotations

from collections import OrderedDict

from homeguard.adapters.door.models import DoorEvent


class DoorEventDeduplicator:
    """Rejects replayed ``external_event_id`` values and non-monotonic ``sequence_no`` events."""

    def __init__(self, *, max_seen_per_adapter: int = 4096) -> None:
        if max_seen_per_adapter < 1:
            raise ValueError("max_seen_per_adapter must be >= 1")
        self._max_seen_per_adapter = max_seen_per_adapter
        self._seen_external_ids: dict[str, OrderedDict[str, None]] = {}
        self._last_sequence_by_door: dict[tuple[str, str], int] = {}

    def seed_sequence(self, source_adapter: str, door_id: str, sequence_no: int) -> None:
        """Seed the highest known sequence number (for example from persistence on startup)."""
        if sequence_no < 0:
            raise ValueError("sequence_no must be >= 0")
        key = (source_adapter, door_id)
        existing = self._last_sequence_by_door.get(key)
        if existing is None or sequence_no > existing:
            self._last_sequence_by_door[key] = sequence_no

    def seed_external_id(self, source_adapter: str, external_event_id: str) -> None:
        """Record an already-processed ``external_event_id`` without modifying sequence state."""
        seen = self._seen_external_ids.setdefault(source_adapter, OrderedDict())
        if external_event_id in seen:
            seen.move_to_end(external_event_id)
            return
        seen[external_event_id] = None
        while len(seen) > self._max_seen_per_adapter:
            seen.popitem(last=False)

    def check_and_record(self, event: DoorEvent) -> tuple[bool, str]:
        """Return ``(is_duplicate, reason)`` and record non-duplicate state."""
        seen = self._seen_external_ids.setdefault(event.source_adapter, OrderedDict())
        if event.external_event_id in seen:
            return True, "duplicate_external_event_id"

        door_key = (event.source_adapter, event.door_id)
        last_seq = self._last_sequence_by_door.get(door_key)
        if last_seq is not None and event.sequence_no <= last_seq:
            return True, "non_monotonic_sequence"

        self.seed_external_id(event.source_adapter, event.external_event_id)
        self._last_sequence_by_door[door_key] = event.sequence_no
        return False, "unique"

    def last_sequence_no(self, source_adapter: str, door_id: str) -> int | None:
        """Return the latest accepted sequence number for ``(source_adapter, door_id)``."""
        return self._last_sequence_by_door.get((source_adapter, door_id))
