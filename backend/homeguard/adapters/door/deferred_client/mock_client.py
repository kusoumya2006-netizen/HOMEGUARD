"""Reference mock vendor client strictly for offline tests (never wired into production)."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from datetime import UTC, datetime

from homeguard.adapters.door.deferred_client.models import (
    RawVendorDoorEvent,
    TransportProtocol,
    VendorClientError,
    VendorDeviceCapability,
    VendorDiscoveredDevice,
)
from homeguard.adapters.door.deferred_client.ports import RawVendorEventHandler


class MockVendorAuthProvider:
    """In-memory mock auth provider supporting expiry/failure injection in tests."""

    def __init__(self, *, configured: bool = True, fail_auth: bool = False) -> None:
        self.configured = configured
        self.fail_auth = fail_auth
        self.refresh_calls = 0

    async def is_configured(self) -> bool:
        return self.configured

    async def prepare_auth_context(self) -> Mapping[str, str]:
        if self.fail_auth:
            raise VendorClientError("Mock auth rejected", error_code="VENDOR_AUTH_FAILED")
        return {"X-Mock-Vendor-Session": "mock-test-only"}

    async def refresh_credentials(self) -> None:
        self.refresh_calls += 1


class MockVendorTransport:
    """In-memory mock transport simulating connection, timeout, disconnect, and push events."""

    def __init__(
        self,
        *,
        protocol: TransportProtocol = TransportProtocol.PENDING_CONFIRMATION,
        fail_connect_times: int = 0,
        timeout_connect: bool = False,
        initial_state: str = "closed",
    ) -> None:
        self.protocol = protocol
        self.fail_connect_times = fail_connect_times
        self.timeout_connect = timeout_connect
        self.current_state = initial_state
        self.state_timestamp = datetime.now(tz=UTC)
        self.connected = False
        self.connect_attempts = 0
        self.disconnect_calls = 0
        self.timeout_fetch_state = False
        self._handlers: list[RawVendorEventHandler] = []

    async def discover_devices(self) -> tuple[VendorDiscoveredDevice, ...]:
        return (
            VendorDiscoveredDevice(
                device_id="mock-door-device-1",
                model_name="PENDING_CLIENT_SPEC",
                protocol=self.protocol,
                capabilities=VendorDeviceCapability(
                    supports_contact_state=True,
                    supports_push_events=True,
                    supports_polling=True,
                    confirmed_with_client=False,
                ),
            ),
        )

    async def connect(self, auth_context: Mapping[str, str]) -> None:
        _ = auth_context
        self.connect_attempts += 1
        if self.timeout_connect:
            raise TimeoutError("Mock vendor connect timeout")
        if self.fail_connect_times > 0:
            self.fail_connect_times -= 1
            raise VendorClientError("Mock transient failure", error_code="VENDOR_CONNECT_FAILED")
        self.connected = True

    async def disconnect(self) -> None:
        self.disconnect_calls += 1
        self.connected = False

    async def fetch_door_state(self, device_id: str) -> tuple[str, datetime]:
        _ = device_id
        if self.timeout_fetch_state:
            raise TimeoutError("Mock state read timeout")
        if not self.connected:
            raise VendorClientError("Not connected", error_code="VENDOR_DISCONNECTED")
        return self.current_state, self.state_timestamp

    def subscribe_raw_events(self, handler: RawVendorEventHandler) -> Callable[[], None]:
        if handler not in self._handlers:
            self._handlers.append(handler)
        return lambda: self._handlers.remove(handler) if handler in self._handlers else None

    async def emit_raw_event(self, raw_event: RawVendorDoorEvent) -> None:
        for handler in list(self._handlers):
            maybe_awaitable = handler(raw_event)
            if inspect.isawaitable(maybe_awaitable):
                await maybe_awaitable
