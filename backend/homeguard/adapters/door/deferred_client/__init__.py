"""Deferred client hardware integration package (protocol-agnostic DoorAdapterPort bridge)."""

from homeguard.adapters.door.deferred_client.adapter import (
    CanonicalVendorPayloadMapper,
    DeferredClientDoorAdapter,
)
from homeguard.adapters.door.deferred_client.mock_client import (
    MockVendorAuthProvider,
    MockVendorTransport,
)
from homeguard.adapters.door.deferred_client.models import (
    DeferredAdapterConfig,
    RawVendorDoorEvent,
    TransportProtocol,
    VendorClientError,
    VendorDeviceCapability,
    VendorDiscoveredDevice,
)
from homeguard.adapters.door.deferred_client.ports import (
    RawVendorEventHandler,
    VendorAuthProviderPort,
    VendorPayloadMapperPort,
    VendorTransportPort,
)

__all__ = [
    "CanonicalVendorPayloadMapper",
    "DeferredAdapterConfig",
    "DeferredClientDoorAdapter",
    "MockVendorAuthProvider",
    "MockVendorTransport",
    "RawVendorDoorEvent",
    "RawVendorEventHandler",
    "TransportProtocol",
    "VendorAuthProviderPort",
    "VendorClientError",
    "VendorDeviceCapability",
    "VendorDiscoveredDevice",
    "VendorPayloadMapperPort",
    "VendorTransportPort",
]
