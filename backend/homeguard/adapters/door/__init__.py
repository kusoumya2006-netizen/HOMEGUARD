"""Smart-door adapter ports, canonical models, conditioning, and simulator."""

from homeguard.adapters.door.cooldown import (
    DEFAULT_REENTRY_COOLDOWN_SEC,
    ActiveSessionCooldownFilter,
)
from homeguard.adapters.door.debouncer import (
    DEFAULT_DEBOUNCE_MS,
    MAX_DEBOUNCE_MS,
    MIN_DEBOUNCE_MS,
    ContactDebouncer,
)
from homeguard.adapters.door.deduplicator import DoorEventDeduplicator
from homeguard.adapters.door.deferred_client import (
    DeferredAdapterConfig,
    DeferredClientDoorAdapter,
)
from homeguard.adapters.door.health import (
    DEFAULT_HEARTBEAT_TIMEOUT_SEC,
    AdapterHeartbeatWatchdog,
)
from homeguard.adapters.door.home_assistant_adapter import (
    DoorDeviceTelemetry,
    HomeAssistantDoorAdapter,
)
from homeguard.adapters.door.models import (
    AdapterHealthReport,
    AdapterHealthState,
    DoorAdapterError,
    DoorConditioningDecision,
    DoorEvent,
    DoorEventDisposition,
    DoorEventType,
    DoorNormalizationError,
    DoorPhysicalState,
)
from homeguard.adapters.door.normalizer import normalize_raw_door_payload
from homeguard.adapters.door.pipeline import (
    DoorEventConditioningPipeline,
    DoorPersistencePort,
)
from homeguard.adapters.door.ports import DoorAdapterPort, DoorEventHandler
from homeguard.adapters.door.reconnect import (
    ExponentialBackoffReconnectController,
    ReconnectExhaustedError,
)
from homeguard.adapters.door.simulator import SimulatorAdapter
from homeguard.adapters.door.switchbot_simulator import (
    SIMULATED_SWITCHBOT_SOURCE,
    SimulatedSwitchBotLockUltra,
    SwitchBotLockState,
    SwitchBotSimEvent,
    SwitchBotSimSnapshot,
)

__all__ = [
    "ADAPTER_DEFAULTS",
    "ActiveSessionCooldownFilter",
    "AdapterHealthReport",
    "AdapterHealthState",
    "AdapterHeartbeatWatchdog",
    "ContactDebouncer",
    "DEFAULT_DEBOUNCE_MS",
    "DEFAULT_HEARTBEAT_TIMEOUT_SEC",
    "DEFAULT_REENTRY_COOLDOWN_SEC",
    "DeferredAdapterConfig",
    "DeferredClientDoorAdapter",
    "DoorAdapterError",
    "DoorAdapterPort",
    "DoorConditioningDecision",
    "DoorDeviceTelemetry",
    "DoorEvent",
    "DoorEventConditioningPipeline",
    "DoorEventDeduplicator",
    "DoorEventDisposition",
    "DoorEventHandler",
    "DoorEventType",
    "DoorNormalizationError",
    "DoorPersistencePort",
    "DoorPhysicalState",
    "ExponentialBackoffReconnectController",
    "HomeAssistantDoorAdapter",
    "MAX_DEBOUNCE_MS",
    "MIN_DEBOUNCE_MS",
    "ReconnectExhaustedError",
    "SIMULATED_SWITCHBOT_SOURCE",
    "SimulatedSwitchBotLockUltra",
    "SimulatorAdapter",
    "SwitchBotLockState",
    "SwitchBotSimEvent",
    "SwitchBotSimSnapshot",
    "normalize_raw_door_payload",
]

ADAPTER_DEFAULTS = {
    "debounce_ms": DEFAULT_DEBOUNCE_MS,
    "cooldown_seconds": DEFAULT_REENTRY_COOLDOWN_SEC,
    "heartbeat_timeout_seconds": DEFAULT_HEARTBEAT_TIMEOUT_SEC,
}
