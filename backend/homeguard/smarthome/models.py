"""Domain models and contracts for HOMEGUARD Smart Home device management & automation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

SmartDeviceType = Literal["LIGHT", "SWITCH", "PLUG", "SENSOR", "LOCK", "CLIMATE", "SCENE"]
SmartDeviceProvider = Literal["HOME_ASSISTANT", "MATTER", "SIMULATOR"]
SmartCommandName = Literal[
    "turn_on",
    "turn_off",
    "toggle",
    "set_brightness",
    "set_color_temp",
    "set_temperature",
]
SmartAutomationTrigger = Literal[
    "CHILD_ARRIVAL",
    "NIGHT_ROUTINE",
    "EMERGENCY",
    "DEVICE_DISCONNECTED",
]
SmartEventOutcome = Literal["OK", "DENIED", "FAILED", "SKIPPED"]

HaAutomationTriggerType = Literal[
    "ARRIVAL_CONFIRMED",
    "BEDTIME",
    "DEPARTURE",
    "ROOM_TEMP_HIGH",
    "ROOM_TEMP_LOW",
    "SCHEDULED",
    "MANUAL",
]
HaAutomationActionDomain = Literal["climate", "light", "switch", "lock", "notification"]
HaVerificationStage = Literal[
    "COMMAND_ACCEPTED",
    "EXECUTION_STARTED",
    "EXECUTION_COMPLETED",
    "STATE_CHANGED",
    "STATE_VERIFIED",
    "VERIFICATION_FAILED",
    "VERIFICATION_UNAVAILABLE",
    "EXECUTION_FAILED",
    "SKIPPED",
    "FAILED",
]
HaSafetyAlertStatus = Literal["ACTIVE", "ACKNOWLEDGED", "RESOLVED"]
HaSafetySeverity = Literal["INFO", "WARNING", "HIGH", "CRITICAL"]


@dataclass(frozen=True, slots=True)
class HaAutomationRuleRecord:
    """Parent-configured Home Assistant workflow automation rule with safety & schedule bounds."""

    id: str
    name: str
    purpose: str
    trigger_type: HaAutomationTriggerType
    target_entity_id: str
    target_room: str
    action_domain: HaAutomationActionDomain
    action_name: str
    action_params: dict[str, Any]
    conditions: dict[str, Any]
    enabled: bool
    require_parent_auth: bool
    cooldown_seconds: int
    notify_on_execution: bool
    notify_on_failure: bool
    verification_method: str
    last_executed_at_utc: str | None
    last_outcome: str | None
    last_error_detail: str | None
    updated_at_utc: str
    updated_by: str


@dataclass(frozen=True, slots=True)
class HaAutomationExecutionRecord:
    """Immutable verification-staged execution history entry for a Home Assistant automation."""

    id: str
    rule_id: str | None
    trigger_source: str
    target_entity_id: str
    action_domain: str
    action_name: str
    params: dict[str, Any]
    verification_stage: HaVerificationStage
    verified: bool
    detail: str
    actor_id: str
    executed_at_utc: str


@dataclass(frozen=True, slots=True)
class HaSafetyAcknowledgementRecord:
    """Parent acknowledgement state for a live Home Assistant safety or environmental alert."""

    alert_key: str
    entity_id: str
    alert_code: str
    severity: HaSafetySeverity
    status: HaSafetyAlertStatus
    acknowledged_by: str | None
    acknowledged_at_utc: str | None
    note: str | None
    updated_at_utc: str


@dataclass(frozen=True, slots=True)
class SmartDeviceRecord:
    """Normalized persisted representation of a managed smart-home device."""

    id: str
    external_entity_id: str
    name: str
    room: str
    device_type: SmartDeviceType
    provider: SmartDeviceProvider
    capabilities: tuple[str, ...]
    online: bool
    power_state: str
    brightness_pct: int | None
    color_temp_kelvin: int | None
    attributes: dict[str, Any]
    parent_controllable: bool
    caregiver_controllable: bool
    automation_allowed: bool
    manual_override_active: bool
    manual_override_until_utc: str | None
    consecutive_failures: int
    last_error_code: str | None
    last_error_detail: str | None
    last_communicated_utc: str
    updated_at_utc: str


@dataclass(frozen=True, slots=True)
class SmartRoomPermissionRecord:
    """Parent-controlled room-level permissions & safety caps."""

    room: str
    automation_enabled: bool
    caregiver_control_allowed: bool
    max_brightness_pct: int
    emergency_override_allowed: bool
    updated_at_utc: str
    updated_by: str


@dataclass(frozen=True, slots=True)
class SmartAutomationRuleRecord:
    """Parent-approved automation rule triggered by arrival, night routine, or emergency."""

    id: str
    name: str
    trigger_type: SmartAutomationTrigger
    target_room: str | None
    target_device_id: str | None
    action_payload: dict[str, Any]
    enabled: bool
    respect_manual_override: bool
    updated_at_utc: str
    updated_by: str


@dataclass(frozen=True, slots=True)
class SmartDeviceEventRecord:
    """Auditable smart-home device command, sync, override, or disconnect event."""

    id: str
    device_id: str
    event_type: str
    source: str
    summary: str
    details: dict[str, Any]
    outcome: SmartEventOutcome
    created_at_utc: str


@dataclass(frozen=True, slots=True)
class DiscoveredSmartDevice:
    """Raw normalized state returned by a SmartHomeAdapter discovery/sync poll."""

    device_id: str
    external_entity_id: str
    name: str
    room: str
    device_type: SmartDeviceType
    provider: SmartDeviceProvider
    capabilities: tuple[str, ...]
    online: bool
    power_state: str
    brightness_pct: int | None
    color_temp_kelvin: int | None
    attributes: dict[str, Any]
    last_communicated_utc: str


@dataclass(frozen=True, slots=True)
class AdapterConnectionStatus:
    """Live connectivity report for a smart-home integration provider."""

    provider: SmartDeviceProvider
    configured: bool
    connected: bool
    mode: str
    detail: str


@dataclass(frozen=True, slots=True)
class AdapterDiscoveryResult:
    """Discovery response returned by SmartHomeAdapter.discover_devices()."""

    status: AdapterConnectionStatus
    devices: tuple[DiscoveredSmartDevice, ...] = ()


@dataclass(frozen=True, slots=True)
class SmartDeviceCommand:
    """Manufacturer-independent control command executed via SmartHomeAdapter."""

    action: SmartCommandName
    brightness_pct: int | None = None
    color_temp_kelvin: int | None = None
    temperature: float | None = None
    hvac_mode: str | None = None


@dataclass(frozen=True, slots=True)
class SmartRoomGroup:
    """Room-wise device grouping with summary lighting controls."""

    room: str
    devices: tuple[SmartDeviceRecord, ...]
    lights_total: int
    lights_on: int
    online_count: int
    permission: SmartRoomPermissionRecord


@dataclass(frozen=True, slots=True)
class SmartHomeOverview:
    """Complete Smart Home Control Centre state returned by /api/v1/smart-home/overview."""

    providers: tuple[AdapterConnectionStatus, ...]
    rooms: tuple[SmartRoomGroup, ...]
    devices: tuple[SmartDeviceRecord, ...]
    automations: tuple[SmartAutomationRuleRecord, ...]
    recent_events: tuple[SmartDeviceEventRecord, ...]
    offline_devices: tuple[SmartDeviceRecord, ...] = field(default_factory=tuple)


class SmartHomeCommandError(RuntimeError):
    """Domain error for invalid capabilities, permissions, offline backoff, or adapter failures."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "SMART_HOME_COMMAND_FAILED",
        status_code: int = 409,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.status_code = status_code
