"""Conditioning pipeline tying dedup, debouncing, cooldown, and persistence."""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Protocol

from homeguard.adapters.door.cooldown import ActiveSessionCooldownFilter
from homeguard.adapters.door.debouncer import ContactDebouncer
from homeguard.adapters.door.deduplicator import DoorEventDeduplicator
from homeguard.adapters.door.models import (
    DoorConditioningDecision,
    DoorEvent,
    DoorEventDisposition,
    DoorEventType,
)
from homeguard.adapters.door.ports import DoorEventHandler
from homeguard.config.logging import log_diagnostic

logger = logging.getLogger(__name__)


class DoorPersistencePort(Protocol):
    """Minimal persistence abstraction used by the door conditioning pipeline."""

    def has_external_event(self, adapter_id: str, external_event_id: str) -> bool:
        """Return True if ``(adapter_id, external_event_id)`` already exists in storage."""
        ...

    def record_door_event(
        self,
        event: DoorEvent,
        disposition: DoorEventDisposition,
    ) -> tuple[str, bool]:
        """Persist ``event`` idempotently and return ``(record_id, inserted_now)``."""
        ...


class DoorEventConditioningPipeline:
    """Applies deduplication, contact debouncing, active cooldown, and persistence."""

    def __init__(
        self,
        *,
        deduplicator: DoorEventDeduplicator | None = None,
        debouncer: ContactDebouncer | None = None,
        cooldown: ActiveSessionCooldownFilter | None = None,
        repository: DoorPersistencePort | None = None,
    ) -> None:
        self._deduplicator = deduplicator or DoorEventDeduplicator()
        self._debouncer = debouncer or ContactDebouncer()
        self._cooldown = cooldown or ActiveSessionCooldownFilter()
        self._repository = repository
        self._subscribers: list[DoorEventHandler] = []
        self._lock = asyncio.Lock()

    @property
    def deduplicator(self) -> DoorEventDeduplicator:
        return self._deduplicator

    @property
    def debouncer(self) -> ContactDebouncer:
        return self._debouncer

    @property
    def cooldown(self) -> ActiveSessionCooldownFilter:
        return self._cooldown

    def subscribe(self, handler: DoorEventHandler) -> None:
        """Add an event subscriber if not already registered."""
        if handler not in self._subscribers:
            self._subscribers.append(handler)

    def unsubscribe(self, handler: DoorEventHandler) -> None:
        """Remove a previously registered event subscriber."""
        if handler in self._subscribers:
            self._subscribers.remove(handler)

    async def process_event(
        self,
        event: DoorEvent,
        *,
        now_ms: float | None = None,
    ) -> DoorConditioningDecision:
        """Run ``event`` through deduplication, debouncing, cooldown, persistence, and dispatch."""
        async with self._lock:
            if (
                self._repository is not None
                and self._repository.has_external_event(
                    event.source_adapter,
                    event.external_event_id,
                )
            ):
                self._deduplicator.seed_external_id(
                    event.source_adapter,
                    event.external_event_id,
                )
                return DoorConditioningDecision(
                    event=event,
                    disposition=DoorEventDisposition.DUPLICATE_IGNORED,
                    persisted=False,
                    delivered=False,
                    reason="duplicate_external_event_id_persisted",
                )

            is_dup, dup_reason = self._deduplicator.check_and_record(event)
            if is_dup:
                persisted = False
                if self._repository is not None and dup_reason != "duplicate_external_event_id":
                    _, persisted = self._repository.record_door_event(
                        event,
                        DoorEventDisposition.DUPLICATE_IGNORED,
                    )
                return DoorConditioningDecision(
                    event=event,
                    disposition=DoorEventDisposition.DUPLICATE_IGNORED,
                    persisted=persisted,
                    delivered=False,
                    reason=dup_reason,
                )

            if not self._debouncer.should_accept(event, now_ms=now_ms):
                persisted = self._persist(event, DoorEventDisposition.DEBOUNCED)
                return DoorConditioningDecision(
                    event=event,
                    disposition=DoorEventDisposition.DEBOUNCED,
                    persisted=persisted,
                    delivered=False,
                    reason="contact_chatter_debounced",
                )

            if (
                event.event_type == DoorEventType.DOOR_OPENED
                and self._cooldown.should_suppress(event, now_ms=now_ms)
            ):
                persisted = self._persist(event, DoorEventDisposition.COOLDOWN_IGNORED)
                return DoorConditioningDecision(
                    event=event,
                    disposition=DoorEventDisposition.COOLDOWN_IGNORED,
                    persisted=persisted,
                    delivered=False,
                    reason="active_session_or_reentry_cooldown",
                )

            persisted = self._persist(event, DoorEventDisposition.EMITTED)
            subscribers_snapshot = list(self._subscribers)

        failed_subscribers = 0
        for subscriber in subscribers_snapshot:
            try:
                result = subscriber(event)
                if inspect.isawaitable(result):
                    await result
            except Exception as exc:
                failed_subscribers += 1
                log_diagnostic(
                    logger,
                    logging.ERROR,
                    "door_event_processed",
                    fields={
                        "outcome": "failed",
                        "error_code": type(exc).__name__,
                    },
                )

        log_diagnostic(
            logger,
            logging.INFO if failed_subscribers == 0 else logging.WARNING,
            "door_event_processed",
            fields={"outcome": "succeeded" if failed_subscribers == 0 else "partial"},
        )
        return DoorConditioningDecision(
            event=event,
            disposition=DoorEventDisposition.EMITTED,
            persisted=persisted,
            delivered=bool(subscribers_snapshot),
            reason="emitted",
        )

    def _persist(self, event: DoorEvent, disposition: DoorEventDisposition) -> bool:
        if self._repository is None:
            return False
        _, inserted = self._repository.record_door_event(event, disposition)
        return inserted
