"""Models and configuration schemas for the deferred client smart-door integration."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from homeguard.adapters.door.models import DoorAdapterError


class TransportProtocol(StrEnum):
    """Protocol-agnostic transport tag pending client specification."""

    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
    REST = "REST"
    WEBSOCKET = "WEBSOCKET"
    BLE = "BLE"
    MQTT = "MQTT"
    MATTER = "MATTER"
    LOCAL_WEBHOOK = "LOCAL_WEBHOOK"


class VendorClientError(DoorAdapterError):
    """Typed error raised by vendor auth/transport/normalization boundaries."""

    def __init__(self, message: str, *, error_code: str) -> None:
        super().__init__(message)
        self.error_code = error_code


@dataclass(frozen=True, slots=True)
class VendorDeviceCapability:
    """Declared hardware capabilities (must remain unverified until client testing)."""

    supports_contact_state: bool = False
    supports_lock_state: bool = False
    supports_push_events: bool = False
    supports_polling: bool = False
    confirmed_with_client: bool = False


@dataclass(frozen=True, slots=True)
class VendorDiscoveredDevice:
    """Metadata returned by vendor discovery before binding a target front door."""

    device_id: str
    model_name: str
    protocol: TransportProtocol
    firmware_version: str | None = None
    capabilities: VendorDeviceCapability = field(default_factory=VendorDeviceCapability)


@dataclass(frozen=True, slots=True)
class RawVendorDoorEvent:
    """Raw vendor event envelope normalized cleanly into a canonical DoorEvent."""

    vendor_event_id: str
    device_id: str
    raw_event_name: str
    raw_state_value: str | None
    observed_at_utc: datetime
    sequence_no: int = 0


@dataclass(frozen=True, slots=True)
class DeferredAdapterConfig:
    """Validated bounds for future vendor adapter wiring (zero hardcoded secrets)."""

    adapter_id: str = "deferred-client-door-1"
    door_id: str = "front_door"
    target_device_id: str | None = None
    protocol: TransportProtocol = TransportProtocol.PENDING_CONFIRMATION
    endpoint_or_address: str | None = None
    connect_timeout_sec: float = 5.0
    request_timeout_sec: float = 5.0
    max_retries: int = 3
    retry_base_delay_sec: float = 0.5
    heartbeat_timeout_seconds: float = 300.0
    debounce_ms: int = 750
    cooldown_seconds: float = 120.0

    def __post_init__(self) -> None:
        if not self.adapter_id.strip():
            raise ValueError("adapter_id must be non-empty")
        if not self.door_id.strip():
            raise ValueError("door_id must be non-empty")
        if self.connect_timeout_sec <= 0 or self.request_timeout_sec <= 0:
            raise ValueError("timeouts must be positive")
        if self.max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        if self.retry_base_delay_sec < 0:
            raise ValueError("retry_base_delay_sec must be non-negative")
