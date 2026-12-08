"""Vendor-independent port protocol for smart-door adapters."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol, runtime_checkable

from homeguard.adapters.door.models import (
    AdapterHealthReport,
    DoorEvent,
    DoorPhysicalState,
)

DoorEventHandler = Callable[[DoorEvent], Awaitable[None] | None]


@runtime_checkable
class DoorAdapterPort(Protocol):
    """Port interface decoupling the application from smart-door vendors or simulators."""

    async def start(self) -> None:
        """Start the adapter and any background monitoring loops."""
        ...

    async def stop(self) -> None:
        """Gracefully stop the adapter and release resources."""
        ...

    def subscribe_events(self, handler: DoorEventHandler) -> Callable[[], None]:
        """Register a handler for canonical DoorEvents and return an unsubscribe callback."""
        ...

    async def get_door_state(self, door_id: str) -> DoorPhysicalState:
        """Return the latest known physical state for ``door_id``."""
        ...

    async def health_check(self) -> AdapterHealthReport:
        """Return current adapter health, connectivity, and heartbeat freshness."""
        ...
