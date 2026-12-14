"""Protocol-agnostic vendor transport, authentication, and payload mapping ports."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from typing import Protocol, runtime_checkable

from homeguard.adapters.door.deferred_client.models import (
    RawVendorDoorEvent,
    VendorDiscoveredDevice,
)
from homeguard.adapters.door.models import (
    AdapterHealthState,
    DoorEvent,
    DoorPhysicalState,
)

RawVendorEventHandler = Callable[[RawVendorDoorEvent], Awaitable[None] | None]


@runtime_checkable
class VendorAuthProviderPort(Protocol):
    """Supplies scoped auth material from OS key storage once client auth spec is finalized."""

    async def prepare_auth_context(self) -> Mapping[str, str]:
        """Return auth metadata (headers/tokens/session context) without logging secrets."""
        ...

    async def refresh_credentials(self) -> None:
        """Refresh expiring tokens or challenge credentials cleanly."""
        ...

    async def is_configured(self) -> bool:
        """Return True only when required client credentials/provisioning exist."""
        ...


@runtime_checkable
class VendorTransportPort(Protocol):
    """Transport boundary supporting REST, WebSocket, BLE, MQTT, or Matter when wired."""

    async def discover_devices(self) -> tuple[VendorDiscoveredDevice, ...]:
        """Enumerate candidate hardware devices without fabricating telemetry."""
        ...

    async def connect(self, auth_context: Mapping[str, str]) -> None:
        """Open transport session or verify device reachability."""
        ...

    async def disconnect(self) -> None:
        """Close transport session and release local sockets/handles cleanly."""
        ...

    async def fetch_door_state(self, device_id: str) -> tuple[str, datetime]:
        """Read current raw vendor state string and timestamp."""
        ...

    def subscribe_raw_events(self, handler: RawVendorEventHandler) -> Callable[[], None]:
        """Register handler for vendor push/polled raw events and return unsubscribe fn."""
        ...


@runtime_checkable
class VendorPayloadMapperPort(Protocol):
    """Translates raw vendor states/events into canonical HOMEGUARD DoorEvents."""

    def map_physical_state(self, raw_state: str) -> DoorPhysicalState:
        """Map raw vendor contact/lock state into DoorPhysicalState."""
        ...

    def to_door_event(
        self,
        raw_event: RawVendorDoorEvent,
        *,
        adapter_id: str,
        door_id: str,
        health_state: AdapterHealthState,
    ) -> DoorEvent:
        """Convert raw vendor event into canonical DoorEvent (never asserts child identity)."""
        ...
