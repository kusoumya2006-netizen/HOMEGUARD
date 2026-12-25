"""Home Assistant REST + WebSocket integration manager, entity discovery & event ingestion."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from homeguard.adapters.home_assistant.home_assistant_client import (
    HomeAssistantAuthError,
    HomeAssistantClientError,
    HomeAssistantConnectionError,
    HomeAssistantEntityState,
    HomeAssistantLocalClient,
    HomeAssistantStateChangedEvent,
    is_meross_switch_candidate,
)
from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import HomeAssistantSettings
from homeguard.domain.enums import Role
from homeguard.gateway.policy import EgressBlockedError, IntegrationGateway

if TYPE_CHECKING:
    from homeguard.api.events import EventBus
    from homeguard.smarthome.repository import SmartDeviceRepository

logger = logging.getLogger("homeguard.home_assistant.service")

HaConnectionStatus = Literal[
    "DISCONNECTED",
    "CONNECTING",
    "CONNECTED",
    "RECONNECTING",
    "AUTH_FAILED",
    "ERROR",
]
HaEntityCategory = Literal[
    "DOOR",
    "MOTION",
    "OCCUPANCY",
    "LOCK",
    "SWITCH",
    "CLIMATE",
    "LIGHT",
    "CAMERA",
    "WEATHER",
    "AVAILABILITY",
    "SENSOR",
    "DEVICE",
]
HaNormalizedEventType = Literal[
    "HA_DOOR_OPENED",
    "HA_DOOR_CLOSED",
    "HA_MOTION_DETECTED",
    "HA_MOTION_CLEARED",
    "HA_OCCUPANCY_DETECTED",
    "HA_OCCUPANCY_CLEARED",
    "HA_LOCK_STATE_CHANGED",
    "HA_DEVICE_UNAVAILABLE",
    "HA_DEVICE_RECOVERED",
    "HA_STATE_CHANGED",
]

_RELEVANT_SENSOR_CATEGORIES: frozenset[HaEntityCategory] = frozenset(
    {"DOOR", "MOTION", "OCCUPANCY", "LOCK", "AVAILABILITY"}
)

_SAFE_ATTRIBUTE_KEYS: tuple[str, ...] = (
    "device_class",
    "unit_of_measurement",
    "state_class",
    "hvac_action",
    "hvac_modes",
    "current_temperature",
    "temperature",
    "target_temp_low",
    "target_temp_high",
    "min_temp",
    "max_temp",
    "target_temp_step",
    "temperature_unit",
    "fan_mode",
    "fan_modes",
    "swing_mode",
    "swing_modes",
    "swing_horizontal_mode",
    "swing_horizontal_modes",
    "preset_mode",
    "preset_modes",
    "humidity",
    "target_humidity",
    "min_humidity",
    "max_humidity",
    "battery_level",
    "supported_features",
    "color_mode",
    "supported_color_modes",
    "brightness",
    "color_temp_kelvin",
    "min_color_temp_kelvin",
    "max_color_temp_kelvin",
    "rgb_color",
    "hs_color",
    "effect",
    "effect_list",
    "wind_speed",
    "wind_speed_unit",
    "wind_bearing",
    "pressure",
    "pressure_unit",
    "dew_point",
    "uv_index",
    "cloud_coverage",
    "attribution",
    "motion_detection",
    "is_streaming",
)


def is_excluded_ha_entity(entity_id: str) -> bool:
    """Return True for explicitly excluded RoboVac/vacuum and camera entities."""
    clean = entity_id.strip().lower()
    if "." not in clean:
        return False
    domain = clean.split(".", 1)[0]
    return domain in {"vacuum", "camera"} or "robovac" in clean


def is_infrastructure_sensor(entity_id: str) -> bool:
    """Return True for HA system/infrastructure entities kept out of household device lists."""
    low = entity_id.strip().lower()
    if low.startswith(("backup.", "sun.", "update.", "persistent_notification.")):
        return True
    if low.startswith(("sensor.backup_", "event.backup_", "sensor.sun_", "binary_sensor.sun_")):
        return True
    return bool(low.startswith("sensor.home_assistant_"))


def _normalize_ha_room(entity_id: str, friendly_name: str) -> str:
    """Infer human-readable room grouping prioritizing HA friendly names."""
    name_low = friendly_name.lower()
    id_low = entity_id.lower()
    rules: tuple[tuple[str, str], ...] = (
        ("piano", "Piano Room"),
        ("office", "Office Room"),
        ("living_room", "Living Room"),
        ("living room", "Living Room"),
        ("lock_ultra", "Front Door"),
        ("keypad_vision", "Front Door"),
        ("bluetooth_proxy", "Front Door"),
        ("front_door", "Front Door"),
        ("hall", "Hallway"),
        ("entry", "Front Door"),
        ("kitchen", "Kitchen"),
        ("bed", "Bedroom"),
    )
    for target in (name_low, f"{name_low} {id_low}"):
        for token, label in rules:
            if token in target:
                return label
    return "Unassigned"


def classify_entity_category(entity: HomeAssistantEntityState) -> HaEntityCategory:
    """Classify an actual Home Assistant entity using its domain, device_class, & entity_id."""
    domain = entity.domain.lower()
    lowered_id = entity.entity_id.lower()
    dev_class = str(entity.attributes.get("device_class") or "").strip().lower()

    if domain == "lock":
        return "LOCK"
    if domain == "switch":
        return "SWITCH"
    if domain == "climate":
        return "CLIMATE"
    if domain == "light":
        return "LIGHT"
    if domain == "camera":
        return "CAMERA"
    if domain == "weather":
        return "WEATHER"
    if domain == "binary_sensor":
        if dev_class in {"door", "opening", "garage_door"} or "door" in lowered_id:
            return "DOOR"
        if dev_class == "motion" or "motion" in lowered_id:
            return "MOTION"
        if dev_class in {"occupancy", "presence"} or any(
            k in lowered_id for k in ("occupancy", "presence")
        ):
            return "OCCUPANCY"
        if dev_class == "connectivity" or "availability" in lowered_id:
            return "AVAILABILITY"
        return "SENSOR"
    if domain == "sensor":
        if "availability" in lowered_id:
            return "AVAILABILITY"
        return "SENSOR"
    if domain == "input_select" and "availability" in lowered_id:
        return "AVAILABILITY"
    if domain == "input_boolean" and "door" in lowered_id:
        return "DOOR"
    return "DEVICE"


@dataclass(frozen=True, slots=True)
class HomeAssistantDiscoveredEntity:
    """Sanitized representation of one discovered Home Assistant entity."""

    entity_id: str
    domain: str
    category: HaEntityCategory
    friendly_name: str
    state: str
    available: bool
    device_class: str | None
    unit_of_measurement: str | None
    last_updated_utc: str | None
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class HomeAssistantNormalizedEvent:
    """Normalized Home Assistant event persisted & published into HOMEGUARD telemetry."""

    id: str
    dedup_key: str
    event_type: HaNormalizedEventType
    entity_id: str
    domain: str
    category: HaEntityCategory
    friendly_name: str
    previous_state: str | None
    current_state: str
    available: bool
    occurred_at_utc: str
    source: Literal["HOME_ASSISTANT_WS", "HOME_ASSISTANT_REST"]
    monitoring_only: bool = True


@dataclass(frozen=True, slots=True)
class HomeAssistantSwitchDevice:
    """Discovered Home Assistant switch / smart plug (e.g. Meross MSS110)."""

    entity_id: str
    friendly_name: str
    state: str
    online: bool
    device_class: str | None
    is_meross_candidate: bool
    allowlisted: bool
    last_updated_utc: str | None
    room: str = "Living Room"
    role_kind: Literal["PLUG", "AC_POWER", "SWITCH"] = "SWITCH"
    signal_strength_pct: float | None = None
    paired_light_id: str | None = None
    power_kw: float | None = None
    energy_kwh_today: float | None = None
    supported_actions: tuple[str, ...] = ("turn_on", "turn_off", "toggle")
    last_error_code: str | None = None
    last_error_detail: str | None = None
    source: Literal["HOME_ASSISTANT"] = "HOME_ASSISTANT"


@dataclass(frozen=True, slots=True)
class HomeAssistantClimateDevice:
    """Discovered Home Assistant HVAC / climate room controller & dynamic capabilities."""

    entity_id: str
    friendly_name: str
    state: str
    hvac_action: str | None
    current_temperature: float | None
    target_temperature: float | None
    min_temp: float
    max_temp: float
    target_temp_step: float
    temperature_unit: str
    hvac_modes: list[str]
    fan_mode: str | None
    fan_modes: list[str]
    swing_mode: str | None
    swing_modes: list[str]
    humidity_pct: float | None
    outside_temperature: float | None
    power_kw: float | None
    energy_kwh_today: float | None
    paired_power_switch_id: str | None
    online: bool
    allowlisted: bool
    last_updated_utc: str | None
    room: str = "Home"
    target_temp_low: float | None = None
    target_temp_high: float | None = None
    target_humidity_pct: float | None = None
    preset_mode: str | None = None
    preset_modes: list[str] = field(default_factory=list)
    swing_horizontal_mode: str | None = None
    swing_horizontal_modes: list[str] = field(default_factory=list)
    supported_features: int = 0
    supports_target_temperature: bool = True
    supports_temperature_range: bool = False
    supports_target_humidity: bool = False
    supports_fan_mode: bool = False
    supports_preset_mode: bool = False
    supports_swing_mode: bool = False
    supports_swing_horizontal_mode: bool = False
    supports_turn_off: bool = True
    supports_turn_on: bool = True
    paired_power_switch_state: str | None = None
    paired_power_switch_allowlisted: bool = False
    last_error_code: str | None = None
    last_error_detail: str | None = None
    source: Literal["HOME_ASSISTANT"] = "HOME_ASSISTANT"


@dataclass(frozen=True, slots=True)
class HomeAssistantLightDevice:
    """Discovered Home Assistant light entity & dynamic color/brightness features."""

    entity_id: str
    friendly_name: str
    state: str
    online: bool
    brightness_pct: int | None
    color_mode: str | None
    supported_color_modes: list[str]
    allowlisted: bool
    last_updated_utc: str | None
    room: str = "Living Room"
    color_temp_kelvin: int | None = None
    min_color_temp_kelvin: int | None = None
    max_color_temp_kelvin: int | None = None
    rgb_color: list[int] | None = None
    hs_color: list[float] | None = None
    effect: str | None = None
    effect_list: list[str] = field(default_factory=list)
    supported_features: int = 0
    supports_brightness: bool = False
    supports_color_temp: bool = False
    supports_color: bool = False
    supports_effect: bool = False
    paired_switch_id: str | None = None
    last_error_code: str | None = None
    last_error_detail: str | None = None
    source: Literal["HOME_ASSISTANT"] = "HOME_ASSISTANT"


@dataclass(frozen=True, slots=True)
class HomeAssistantCameraDevice:
    """Privacy-preserving camera view supporting dynamic status & safe parent controls."""

    entity_id: str
    friendly_name: str
    state: str
    online: bool
    room: str = "Home"
    motion_detection: bool | None = None
    is_streaming: bool = False
    supported_features: int = 0
    supports_on_off: bool = True
    supports_motion_detection: bool = True
    allowlisted: bool = False
    privacy_restricted: bool = True
    last_error_code: str | None = None
    last_error_detail: str | None = None
    last_updated_utc: str | None = None
    source: Literal["HOME_ASSISTANT"] = "HOME_ASSISTANT"


@dataclass(frozen=True, slots=True)
class HomeAssistantSensorReading:
    """Structured temperature, humidity, power, energy & signal sensor reading."""

    entity_id: str
    friendly_name: str
    room: str
    sensor_kind: Literal["temperature", "humidity", "power", "energy", "signal", "other"]
    value: str
    numeric_value: float | None
    unit_of_measurement: str | None
    device_class: str | None
    state_class: str | None
    online: bool
    last_updated_utc: str | None


@dataclass(frozen=True, slots=True)
class HomeAssistantWeatherSummary:
    """Live weather conditions and available forecasts from HA ``weather.*``."""

    entity_id: str
    friendly_name: str
    state: str
    temperature: float | None
    temperature_unit: str
    humidity_pct: float | None
    pressure: float | None
    pressure_unit: str
    wind_speed: float | None
    wind_speed_unit: str
    wind_bearing: float | None
    uv_index: float | None
    cloud_coverage: float | None
    dew_point: float | None
    attribution: str | None
    supported_features: int
    supports_daily_forecast: bool
    supports_hourly_forecast: bool
    daily_forecast: list[dict[str, Any]] = field(default_factory=list)
    hourly_forecast: list[dict[str, Any]] = field(default_factory=list)
    online: bool = True
    last_updated_utc: str | None = None


@dataclass(frozen=True, slots=True)
class HomeAssistantRoomSummary:
    """Room-grouped overview combining climates, switches, lights, cameras & sensors."""

    room: str
    climate_ids: list[str] = field(default_factory=list)
    switch_ids: list[str] = field(default_factory=list)
    light_ids: list[str] = field(default_factory=list)
    camera_ids: list[str] = field(default_factory=list)
    sensor_ids: list[str] = field(default_factory=list)
    temperature_c: float | None = None
    humidity_pct: float | None = None
    power_kw: float | None = None
    energy_kwh_today: float | None = None


@dataclass(frozen=True, slots=True)
class HomeAssistantEnvironmentSummary:
    """Aggregated indoor comfort, energy consumption, weather & backup status."""

    total_power_kw: float
    total_energy_kwh_today: float
    meross_signal_strength_pct: float | None
    weather_state: str | None
    weather_temperature_c: float | None
    weather_humidity_pct: float | None
    backup_manager_state: str | None
    camera_count: int


@dataclass(frozen=True, slots=True)
class HomeAssistantLockDevice:
    """Discovered entry lock with paired door contact, battery, alarms, & Keypad Vision."""

    entity_id: str
    friendly_name: str
    state: str
    online: bool
    room: str = "Front Door"
    door_entity_id: str | None = None
    door_state: str | None = None
    door_last_changed_utc: str | None = None
    battery_pct: int | None = None
    half_locked: bool | None = None
    unclosed_alarm: bool = False
    unlocked_alarm: bool = False
    auto_lock_paused: bool | None = None
    calibrated: bool | None = None
    keypad_entity_prefix: str | None = None
    keypad_battery_pct: int | None = None
    keypad_duress_alarm: bool = False
    keypad_tamper: bool = False
    keypad_lockout_alarm: bool = False
    keypad_high_temp_alarm: bool = False
    keypad_low_temp_alarm: bool = False
    keypad_pir_level: int | None = None
    keypad_doorbell_utc: str | None = None
    bt_proxy_entities: list[str] = field(default_factory=list)
    bt_proxy_status_note: str | None = None
    allowlisted: bool = False
    monitoring_only: bool = True
    availability_status: Literal[
        "OPERATIONAL",
        "DEVICE_UNAVAILABLE",
        "ENTITY_TEMPORARILY_UNAVAILABLE",
        "INTEGRATION_DISCONNECTED",
        "EXCLUDED_BY_POLICY",
    ] = "OPERATIONAL"
    supported_actions: tuple[str, ...] = ("lock", "unlock")
    last_error_code: str | None = None
    last_error_detail: str | None = None
    last_updated_utc: str | None = None
    source: Literal["HOME_ASSISTANT"] = "HOME_ASSISTANT"


@dataclass(frozen=True, slots=True)
class HomeAssistantSafetyAlert:
    """Live safety or environmental alert derived strictly from actual HA entities."""

    alert_key: str
    entity_id: str
    friendly_name: str
    room: str
    alert_code: str
    severity: Literal["INFO", "WARNING", "HIGH", "CRITICAL"]
    state_label: str
    detail: str
    recommended_action: str
    bypass_dedup: bool
    status: Literal["ACTIVE", "ACKNOWLEDGED", "RESOLVED"]
    acknowledged_by: str | None = None
    acknowledged_at_utc: str | None = None
    last_updated_utc: str | None = None


@dataclass(frozen=True, slots=True)
class HomeAssistantIntegrationSnapshot:
    """Complete read-only status of the Home Assistant connection, entities & recent events."""

    configured: bool
    connection_status: HaConnectionStatus
    connected: bool
    ws_active: bool
    instance_url: str | None
    ha_version: str | None
    location_name: str | None
    available_device_count: int
    total_entity_count: int
    discovered_entities: list[HomeAssistantDiscoveredEntity] = field(default_factory=list)
    relevant_sensors: list[HomeAssistantDiscoveredEntity] = field(default_factory=list)
    locks: list[HomeAssistantLockDevice] = field(default_factory=list)
    switches: list[HomeAssistantSwitchDevice] = field(default_factory=list)
    climates: list[HomeAssistantClimateDevice] = field(default_factory=list)
    lights: list[HomeAssistantLightDevice] = field(default_factory=list)
    cameras: list[HomeAssistantCameraDevice] = field(default_factory=list)
    sensors: list[HomeAssistantSensorReading] = field(default_factory=list)
    safety_alerts: list[HomeAssistantSafetyAlert] = field(default_factory=list)
    weather: HomeAssistantWeatherSummary | None = None
    rooms: list[HomeAssistantRoomSummary] = field(default_factory=list)
    environment: HomeAssistantEnvironmentSummary | None = None
    automation_rules: list[dict[str, Any]] = field(default_factory=list)
    automation_executions: list[dict[str, Any]] = field(default_factory=list)
    meross_entity_id: str | None = None
    allowed_switch_entity_ids: list[str] = field(default_factory=list)
    allowed_entity_ids: list[str] = field(default_factory=list)
    recent_events: list[HomeAssistantNormalizedEvent] = field(default_factory=list)
    last_event_received: HomeAssistantNormalizedEvent | None = None
    last_successful_connection_utc: str | None = None
    last_sync_at_utc: str | None = None
    last_error_code: str | None = None
    last_error_detail: str | None = None
    reconnect_attempts: int = 0
    lock_monitoring_only: bool = True


def _sanitize_entity_attributes(entity: HomeAssistantEntityState) -> dict[str, Any]:
    """Keep only domain-safe attributes; omit GPS coordinates, tokens & user IDs."""
    if entity.domain.lower() in {"person", "zone"}:
        return {}
    return {
        k: entity.attributes[k]
        for k in _SAFE_ATTRIBUTE_KEYS
        if k in entity.attributes
    }


def _to_float_or_none(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def _to_discovered_entity(entity: HomeAssistantEntityState) -> HomeAssistantDiscoveredEntity:
    ts = entity.last_updated_utc or entity.last_changed_utc
    raw_dev_class = entity.attributes.get("device_class")
    raw_unit = entity.attributes.get("unit_of_measurement")
    is_privacy_location = entity.domain.lower() in {"person", "zone"}
    return HomeAssistantDiscoveredEntity(
        entity_id=entity.entity_id,
        domain=entity.domain,
        category=classify_entity_category(entity),
        friendly_name=(
            "Home Zone"
            if entity.domain.lower() == "zone"
            else ("Household Person (Redacted)" if is_privacy_location else entity.friendly_name)
        ),
        state=entity.state,
        available=entity.available,
        device_class=str(raw_dev_class) if raw_dev_class is not None else None,
        unit_of_measurement=str(raw_unit) if raw_unit is not None else None,
        last_updated_utc=ts.astimezone(UTC).isoformat() if ts is not None else None,
        attributes=_sanitize_entity_attributes(entity),
    )


def _derive_normalized_event_type(
    *,
    category: HaEntityCategory,
    previous_state: str | None,
    current_state: str,
) -> HaNormalizedEventType:
    cur = current_state.strip().lower()
    prev = (previous_state or "").strip().lower()

    if cur == "unavailable":
        return "HA_DEVICE_UNAVAILABLE"
    if prev == "unavailable" and cur != "unavailable":
        return "HA_DEVICE_RECOVERED"
    if category == "DOOR":
        return "HA_DOOR_OPENED" if cur == "on" else "HA_DOOR_CLOSED"
    if category == "MOTION":
        return "HA_MOTION_DETECTED" if cur == "on" else "HA_MOTION_CLEARED"
    if category == "OCCUPANCY":
        return "HA_OCCUPANCY_DETECTED" if cur in {"on", "home"} else "HA_OCCUPANCY_CLEARED"
    if category == "LOCK":
        return "HA_LOCK_STATE_CHANGED"
    return "HA_STATE_CHANGED"


class HomeAssistantIntegrationService:
    """Orchestrates HA REST discovery, authenticated WS event streaming, & dedup ingestion."""

    def __init__(
        self,
        *,
        settings: HomeAssistantSettings,
        gateway: IntegrationGateway,
        client: HomeAssistantLocalClient | None = None,
        smart_repo: SmartDeviceRepository | None = None,
        event_bus: EventBus | None = None,
        on_normalized_event: Callable[[HomeAssistantNormalizedEvent], Awaitable[None] | None]
        | None = None,
        sleep_fn: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._settings = settings
        self._gateway = gateway
        self._client = client or HomeAssistantLocalClient(
            settings=settings,
            gateway=gateway,
            utc_now_fn=utc_now_fn,
        )
        self._smart_repo = smart_repo
        self._event_bus = event_bus
        self._on_normalized_event = on_normalized_event
        self._sleep_fn = sleep_fn
        self._utc_now_fn = utc_now_fn

        self._lock = asyncio.Lock()
        self._stop_event = asyncio.Event()
        self._ws_task: asyncio.Task[None] | None = None

        self._status: HaConnectionStatus = "DISCONNECTED"
        self._ws_active = False
        self._ha_version: str | None = None
        self._location_name: str | None = None
        self._entities_by_id: dict[str, HomeAssistantDiscoveredEntity] = {}
        self._recent_events: deque[HomeAssistantNormalizedEvent] = deque(maxlen=60)
        self._last_event: HomeAssistantNormalizedEvent | None = None
        self._seen_dedup_keys: deque[str] = deque(maxlen=512)
        self._seen_dedup_set: set[str] = set()

        self._last_connected_utc: str | None = None
        self._last_sync_utc: str | None = None
        self._last_error_code: str | None = None
        self._last_error_detail: str | None = None
        self._reconnect_attempts = 0
        self._switch_errors: dict[str, tuple[str, str]] = {}
        self._lock_in_flight: set[str] = set()
        self._cached_rules: list[dict[str, Any]] = []
        self._cached_executions: list[dict[str, Any]] = []
        self._cached_safety_acks: dict[str, Any] = {}
        self._workflow_caches_loaded = False
        self._weather_forecasts: dict[
            str, tuple[list[dict[str, Any]], list[dict[str, Any]]]
        ] = {}

    def refresh_workflow_caches(self) -> None:
        """Reload persisted HA automation rules, executions, & safety acks for snapshots."""
        if self._smart_repo is None:
            return
        with contextlib.suppress(Exception):
            self._cached_rules = [asdict(r) for r in self._smart_repo.list_ha_automation_rules()]
            self._cached_executions = [
                asdict(e) for e in self._smart_repo.list_ha_automation_executions(limit=40)
            ]
            self._cached_safety_acks = {
                a.alert_key: a for a in self._smart_repo.list_ha_safety_acknowledgements()
            }
            self._workflow_caches_loaded = True

    def _record_verification_execution(
        self,
        *,
        rule_id: str | None,
        trigger_source: str,
        target_entity_id: str,
        action_domain: str,
        action_name: str,
        params: dict[str, Any] | None,
        verification_stage: str,
        verified: bool,
        detail: str,
        actor_id: str,
    ) -> None:
        if self._smart_repo is None:
            return
        with contextlib.suppress(Exception):
            self._smart_repo.record_ha_automation_execution(
                rule_id=rule_id,
                trigger_source=trigger_source,
                target_entity_id=target_entity_id,
                action_domain=action_domain,
                action_name=action_name,
                params=params,
                verification_stage=verification_stage,
                verified=verified,
                detail=detail,
                actor_id=actor_id,
            )
            self.refresh_workflow_caches()

    def get_allowed_entity_ids(self) -> list[str]:
        """Return deduplicated allowlist of parent-approved HA controllable entities."""
        allowed: list[str] = list(self._settings.allowed_switch_entity_ids)
        if (
            self._settings.meross_entity_id
            and self._settings.meross_entity_id.startswith("switch.")
        ):
            allowed.append(self._settings.meross_entity_id.strip())
        if self._smart_repo is not None:
            with contextlib.suppress(Exception):
                allowed.extend(self._smart_repo.get_ha_allowed_entity_ids())
        return list(dict.fromkeys(allowed))

    def get_allowed_switch_ids(self) -> list[str]:
        """Return deduplicated allowlist combining env config + persisted parent approvals."""
        return [eid for eid in self.get_allowed_entity_ids() if eid.startswith("switch.")]

    def is_entity_allowlisted(self, entity_id: str) -> bool:
        return entity_id.strip() in self.get_allowed_entity_ids()

    def is_switch_allowlisted(self, entity_id: str) -> bool:
        return self.is_entity_allowlisted(entity_id)

    def set_entity_allowlisted(
        self,
        *,
        entity_id: str,
        allowed: bool,
        actor_id: str,
        actor_role: Role,
    ) -> HomeAssistantIntegrationSnapshot:
        if is_excluded_ha_entity(entity_id):
            raise HomeAssistantClientError(
                f"Entity '{entity_id}' is excluded from HOMEGUARD integration.",
                error_code="HA_ENTITY_EXCLUDED",
            )
        if actor_role != Role.ADMIN_PARENT:
            raise HomeAssistantClientError(
                "Only an Admin Parent can update Home Assistant device allowlisting.",
                error_code="HA_PARENT_REQUIRED",
            )
        if self._smart_repo is None:
            raise HomeAssistantClientError(
                "SmartDeviceRepository unavailable for persistent allowlist storage.",
                error_code="HA_STORAGE_UNAVAILABLE",
            )
        self._smart_repo.set_ha_entity_allowlisted(
            entity_id=entity_id,
            allowed=allowed,
            actor_id=actor_id,
            actor_role=actor_role,
        )
        self._publish_status()
        return self.get_snapshot()

    def set_entities_allowlisted_batch(
        self,
        *,
        entity_ids: list[str],
        allowed: bool,
        actor_id: str,
        actor_role: Role,
    ) -> HomeAssistantIntegrationSnapshot:
        """Parent-only batch allowlist for non-lock household entities (climate/light/switch)."""
        if actor_role != Role.ADMIN_PARENT:
            raise HomeAssistantClientError(
                "Only an Admin Parent can update Home Assistant device allowlisting.",
                error_code="HA_PARENT_REQUIRED",
            )
        if self._smart_repo is None:
            raise HomeAssistantClientError(
                "SmartDeviceRepository unavailable for persistent allowlist storage.",
                error_code="HA_STORAGE_UNAVAILABLE",
            )
        allowed_batch_domains = {"climate", "light", "switch"}
        for raw_id in entity_ids:
            clean_id = raw_id.strip()
            if not clean_id:
                continue
            if is_excluded_ha_entity(clean_id):
                raise HomeAssistantClientError(
                    f"Entity '{clean_id}' is excluded from HOMEGUARD integration.",
                    error_code="HA_ENTITY_EXCLUDED",
                )
            domain = clean_id.split(".", 1)[0] if "." in clean_id else ""
            if domain not in allowed_batch_domains:
                raise HomeAssistantClientError(
                    f"Batch allowlisting permits only climate, light, and switch entities "
                    f"(got '{clean_id}'). Locks must be approved individually.",
                    error_code="HA_BATCH_DOMAIN_FORBIDDEN",
                )
        for raw_id in entity_ids:
            clean_id = raw_id.strip()
            if clean_id:
                self._smart_repo.set_ha_entity_allowlisted(
                    entity_id=clean_id,
                    allowed=allowed,
                    actor_id=actor_id,
                    actor_role=actor_role,
                )
        self._publish_status()
        return self.get_snapshot()

    def set_switch_allowlisted(
        self,
        *,
        entity_id: str,
        allowed: bool,
        actor_id: str,
        actor_role: Role,
    ) -> HomeAssistantIntegrationSnapshot:
        if actor_role != Role.ADMIN_PARENT:
            raise HomeAssistantClientError(
                "Only an Admin Parent can update Home Assistant device allowlisting.",
                error_code="HA_PARENT_REQUIRED",
            )
        if self._smart_repo is None:
            raise HomeAssistantClientError(
                "SmartDeviceRepository unavailable for persistent allowlist storage.",
                error_code="HA_STORAGE_UNAVAILABLE",
            )
        self._smart_repo.set_ha_switch_allowlisted(
            entity_id=entity_id,
            allowed=allowed,
            actor_id=actor_id,
            actor_role=actor_role,
        )
        self._publish_status()
        return self.get_snapshot()

    @property
    def is_configured(self) -> bool:
        return bool(
            self._settings.enabled
            and (self._settings.base_url or "").strip()
            and self._settings.token is not None
            and self._settings.token.get_secret_value().strip()
        )

    def _safe_instance_url(self) -> str | None:
        raw = (self._settings.base_url or "").strip()
        return raw.rstrip("/") if raw else None

    def _remember_dedup_key(self, key: str) -> bool:
        """Return True if key is new; False if duplicate."""
        if key in self._seen_dedup_set:
            return False
        if len(self._seen_dedup_keys) == self._seen_dedup_keys.maxlen:
            oldest = self._seen_dedup_keys.popleft()
            self._seen_dedup_set.discard(oldest)
        self._seen_dedup_keys.append(key)
        self._seen_dedup_set.add(key)
        return True

    def _publish_status(self) -> None:
        if self._event_bus is None:
            return
        snap = self.get_snapshot()
        self._event_bus.publish(
            "HomeAssistantStatusUpdated",
            {
                "configured": snap.configured,
                "connection_status": snap.connection_status,
                "connected": snap.connected,
                "ws_active": snap.ws_active,
                "instance_url": snap.instance_url,
                "available_device_count": snap.available_device_count,
                "total_entity_count": snap.total_entity_count,
                "last_successful_connection_utc": snap.last_successful_connection_utc,
                "last_sync_at_utc": snap.last_sync_at_utc,
                "last_error_code": snap.last_error_code,
                "reconnect_attempts": snap.reconnect_attempts,
            },
        )

    def _build_switch_device(
        self,
        ent: HomeAssistantDiscoveredEntity,
        by_id: dict[str, HomeAssistantDiscoveredEntity],
        allowed_set: set[str],
    ) -> HomeAssistantSwitchDevice:
        dev_class = (ent.device_class or "").lower()
        lowered = f"{ent.entity_id} {ent.friendly_name}".lower()
        is_meross = bool(
            (
                self._settings.meross_entity_id
                and ent.entity_id == self._settings.meross_entity_id
            )
            or dev_class == "outlet"
            or any(tok in lowered for tok in ("meross", "mss110", "smart_plug"))
        )
        is_ac_power = (
            ent.entity_id.endswith("_power")
            and f"climate.{ent.entity_id.split('.', 1)[1][:-6]}" in by_id
        )
        role_kind: Literal["PLUG", "AC_POWER", "SWITCH"] = (
            "PLUG"
            if (is_meross or dev_class == "outlet")
            else ("AC_POWER" if is_ac_power else "SWITCH")
        )
        sig_val: float | None = None
        paired_light: str | None = None
        power_kw: float | None = None
        energy_kwh_today: float | None = None
        slug = ent.entity_id.split(".", 1)[1] if "." in ent.entity_id else ent.entity_id
        if slug.endswith("_power"):
            base_slug = slug[:-6]
        elif slug.endswith("_0"):
            base_slug = slug[:-2]
        else:
            base_slug = slug
        for cand in by_id.values():
            if cand.domain != "sensor" and not (is_meross and cand.domain == "light"):
                continue
            cand_id_low = cand.entity_id.lower()
            if is_meross and cand.domain == "light" and "lamp" in cand_id_low:
                paired_light = cand.entity_id
                continue
            if not cand.available or not cand.entity_id.startswith("sensor."):
                continue
            if is_meross and "signal_strength" in cand_id_low:
                sig_val = _to_float_or_none(cand.state)
            elif base_slug and cand.entity_id.startswith(f"sensor.{base_slug}"):
                dc = (cand.device_class or "").lower()
                if dc == "power" or "power_consumption" in cand_id_low:
                    raw_p = _to_float_or_none(cand.state)
                    if raw_p is not None:
                        unit = (cand.unit_of_measurement or "").upper()
                        power_kw = round(raw_p / 1000.0 if unit == "W" else raw_p, 3)
                elif dc == "energy" or "energy_consumption" in cand_id_low:
                    energy_kwh_today = _to_float_or_none(cand.state)
        err_pair = self._switch_errors.get(ent.entity_id)
        return HomeAssistantSwitchDevice(
            entity_id=ent.entity_id,
            friendly_name=ent.friendly_name,
            state=ent.state,
            online=ent.available,
            device_class=ent.device_class,
            is_meross_candidate=is_meross,
            allowlisted=ent.entity_id in allowed_set,
            last_updated_utc=ent.last_updated_utc,
            room=_normalize_ha_room(ent.entity_id, ent.friendly_name),
            role_kind=role_kind,
            signal_strength_pct=sig_val,
            paired_light_id=paired_light,
            power_kw=power_kw,
            energy_kwh_today=energy_kwh_today,
            last_error_code=err_pair[0]
            if err_pair
            else (None if ent.available else "HA_ENTITY_UNAVAILABLE"),
            last_error_detail=err_pair[1]
            if err_pair
            else (None if ent.available else f"Device reported '{ent.state}'."),
        )

    def _build_climate_device(
        self,
        ent: HomeAssistantDiscoveredEntity,
        by_id: dict[str, HomeAssistantDiscoveredEntity],
        allowed_set: set[str],
    ) -> HomeAssistantClimateDevice:
        attrs = ent.attributes
        slug = ent.entity_id.split(".", 1)[1] if "." in ent.entity_id else ent.entity_id

        def _sensor_num(suffix: str) -> float | None:
            s_ent = by_id.get(f"sensor.{slug}_{suffix}")
            return _to_float_or_none(s_ent.state) if s_ent and s_ent.available else None

        paired_switch_id = f"switch.{slug}_power"
        paired_sw = by_id.get(paired_switch_id)
        err_pair = self._switch_errors.get(ent.entity_id)
        hvac_modes = [str(m) for m in (attrs.get("hvac_modes") or [])]
        fan_modes = [str(m) for m in (attrs.get("fan_modes") or [])]
        swing_modes = [str(m) for m in (attrs.get("swing_modes") or [])]
        swing_h_modes = [str(m) for m in (attrs.get("swing_horizontal_modes") or [])]
        preset_modes = [str(m) for m in (attrs.get("preset_modes") or [])]
        sf_raw = attrs.get("supported_features")
        sf = int(sf_raw) if isinstance(sf_raw, int) else 0
        return HomeAssistantClimateDevice(
            entity_id=ent.entity_id,
            friendly_name=ent.friendly_name,
            state=ent.state,
            hvac_action=(
                str(attrs["hvac_action"]) if attrs.get("hvac_action") is not None else None
            ),
            current_temperature=_to_float_or_none(attrs.get("current_temperature"))
            or _sensor_num("inside_temperature"),
            target_temperature=_to_float_or_none(attrs.get("temperature")),
            min_temp=_to_float_or_none(attrs.get("min_temp")) or 7.0,
            max_temp=_to_float_or_none(attrs.get("max_temp")) or 35.0,
            target_temp_step=_to_float_or_none(attrs.get("target_temp_step")) or 1.0,
            temperature_unit=str(attrs.get("temperature_unit") or "°C"),
            hvac_modes=hvac_modes,
            fan_mode=str(attrs["fan_mode"]) if attrs.get("fan_mode") is not None else None,
            fan_modes=fan_modes,
            swing_mode=(
                str(attrs["swing_mode"]) if attrs.get("swing_mode") is not None else None
            ),
            swing_modes=swing_modes,
            humidity_pct=_sensor_num("humidity"),
            outside_temperature=_sensor_num("outside_temperature"),
            power_kw=_sensor_num("compressor_estimated_power_consumption"),
            energy_kwh_today=_sensor_num("energy_consumption_today"),
            paired_power_switch_id=paired_switch_id if paired_sw is not None else None,
            online=ent.available,
            allowlisted=ent.entity_id in allowed_set,
            last_updated_utc=ent.last_updated_utc,
            room=_normalize_ha_room(ent.entity_id, ent.friendly_name),
            target_temp_low=_to_float_or_none(attrs.get("target_temp_low")),
            target_temp_high=_to_float_or_none(attrs.get("target_temp_high")),
            target_humidity_pct=_sensor_num("target_humidity")
            or _to_float_or_none(attrs.get("humidity")),
            preset_mode=(
                str(attrs["preset_mode"]) if attrs.get("preset_mode") is not None else None
            ),
            preset_modes=preset_modes,
            swing_horizontal_mode=(
                str(attrs["swing_horizontal_mode"])
                if attrs.get("swing_horizontal_mode") is not None
                else None
            ),
            swing_horizontal_modes=swing_h_modes,
            supported_features=sf,
            supports_target_temperature=bool(sf & 1) or attrs.get("target_temp_step") is not None,
            supports_temperature_range=bool(sf & 2),
            supports_target_humidity=bool(sf & 4) or attrs.get("min_humidity") is not None,
            supports_fan_mode=bool(sf & 8) or bool(fan_modes),
            supports_preset_mode=bool(sf & 16) or bool(preset_modes),
            supports_swing_mode=bool(sf & 32) or bool(swing_modes),
            supports_swing_horizontal_mode=bool(sf & 512) or bool(swing_h_modes),
            supports_turn_off=bool(sf & 128) or ("off" in hvac_modes),
            supports_turn_on=bool(sf & 256) or bool(hvac_modes),
            paired_power_switch_state=paired_sw.state if paired_sw is not None else None,
            paired_power_switch_allowlisted=paired_switch_id in allowed_set,
            last_error_code=err_pair[0]
            if err_pair
            else (None if ent.available else "HA_ENTITY_UNAVAILABLE"),
            last_error_detail=err_pair[1]
            if err_pair
            else (None if ent.available else f"Climate reported '{ent.state}'."),
        )

    def _build_light_device(
        self,
        ent: HomeAssistantDiscoveredEntity,
        by_id: dict[str, HomeAssistantDiscoveredEntity],
        allowed_set: set[str],
    ) -> HomeAssistantLightDevice:
        attrs = ent.attributes
        raw_b = attrs.get("brightness")
        b_pct = (
            max(0, min(100, round(float(raw_b) * 100.0 / 255.0)))
            if isinstance(raw_b, int | float)
            else None
        )
        modes = [str(m) for m in (attrs.get("supported_color_modes") or [])]
        mode_set = {m.lower() for m in modes}
        sf_raw = attrs.get("supported_features")
        sf = int(sf_raw) if isinstance(sf_raw, int) else 0
        supports_color = bool(mode_set & {"hs", "rgb", "xy", "rgbw", "rgbww"})
        supports_color_temp = "color_temp" in mode_set or attrs.get("color_temp_kelvin") is not None
        supports_brightness = supports_color or supports_color_temp or "brightness" in mode_set
        effect_list = [str(x) for x in (attrs.get("effect_list") or [])]
        supports_effect = bool(sf & 4) or bool(effect_list)
        rgb_raw = attrs.get("rgb_color")
        rgb_color = (
            [int(x) for x in rgb_raw[:3]]
            if isinstance(rgb_raw, list | tuple) and len(rgb_raw) >= 3
            else None
        )
        hs_raw = attrs.get("hs_color")
        hs_color = (
            [float(x) for x in hs_raw[:2]]
            if isinstance(hs_raw, list | tuple) and len(hs_raw) >= 2
            else None
        )
        paired_sw = (
            self._settings.meross_entity_id
            if "lamp" in ent.entity_id.lower()
            and self._settings.meross_entity_id
            and self._settings.meross_entity_id in by_id
            else None
        )
        if paired_sw is None and "lamp" in ent.entity_id.lower():
            paired_sw = next(
                (
                    cand.entity_id
                    for cand in by_id.values()
                    if cand.domain == "switch" and "lamp" in cand.entity_id.lower()
                ),
                None,
            )
        err_pair = self._switch_errors.get(ent.entity_id)
        return HomeAssistantLightDevice(
            entity_id=ent.entity_id,
            friendly_name=ent.friendly_name,
            state=ent.state,
            online=ent.available,
            brightness_pct=b_pct,
            color_mode=str(attrs["color_mode"]) if attrs.get("color_mode") is not None else None,
            supported_color_modes=modes,
            allowlisted=ent.entity_id in allowed_set,
            last_updated_utc=ent.last_updated_utc,
            room=_normalize_ha_room(ent.entity_id, ent.friendly_name),
            color_temp_kelvin=(
                int(attrs["color_temp_kelvin"])
                if isinstance(attrs.get("color_temp_kelvin"), int | float)
                else None
            ),
            min_color_temp_kelvin=(
                int(attrs["min_color_temp_kelvin"])
                if isinstance(attrs.get("min_color_temp_kelvin"), int | float)
                else (2000 if supports_color_temp else None)
            ),
            max_color_temp_kelvin=(
                int(attrs["max_color_temp_kelvin"])
                if isinstance(attrs.get("max_color_temp_kelvin"), int | float)
                else (6500 if supports_color_temp else None)
            ),
            rgb_color=rgb_color,
            hs_color=hs_color,
            effect=str(attrs["effect"]) if attrs.get("effect") is not None else None,
            effect_list=effect_list,
            supported_features=sf,
            supports_brightness=supports_brightness,
            supports_color_temp=supports_color_temp,
            supports_color=supports_color,
            supports_effect=supports_effect,
            paired_switch_id=paired_sw,
            last_error_code=err_pair[0]
            if err_pair
            else (None if ent.available else "HA_ENTITY_UNAVAILABLE"),
            last_error_detail=err_pair[1]
            if err_pair
            else (None if ent.available else f"Light reported '{ent.state}'."),
        )

    def _build_camera_device(
        self,
        ent: HomeAssistantDiscoveredEntity,
        allowed_set: set[str],
    ) -> HomeAssistantCameraDevice:
        attrs = ent.attributes
        sf_raw = attrs.get("supported_features")
        sf = int(sf_raw) if isinstance(sf_raw, int) else 0
        err_pair = self._switch_errors.get(ent.entity_id)
        md_raw = attrs.get("motion_detection")
        return HomeAssistantCameraDevice(
            entity_id=ent.entity_id,
            friendly_name=ent.friendly_name,
            state=ent.state,
            online=ent.available,
            room=_normalize_ha_room(ent.entity_id, ent.friendly_name),
            motion_detection=bool(md_raw) if isinstance(md_raw, bool) else None,
            is_streaming=bool(attrs.get("is_streaming") or ent.state.lower() == "streaming"),
            supported_features=sf,
            supports_on_off=bool(sf & 1) or True,
            supports_motion_detection=True,
            allowlisted=ent.entity_id in allowed_set,
            privacy_restricted=True,
            last_error_code=err_pair[0]
            if err_pair
            else (None if ent.available else "HA_ENTITY_UNAVAILABLE"),
            last_error_detail=err_pair[1]
            if err_pair
            else (None if ent.available else f"Camera reported '{ent.state}'."),
            last_updated_utc=ent.last_updated_utc,
        )

    def _build_sensor_readings(
        self,
        entities: list[HomeAssistantDiscoveredEntity],
    ) -> list[HomeAssistantSensorReading]:
        readings: list[HomeAssistantSensorReading] = []
        for ent in entities:
            if ent.domain != "sensor":
                continue
            if is_infrastructure_sensor(ent.entity_id):
                continue
            dc = (ent.device_class or "").lower()
            id_low = ent.entity_id.lower()
            kind: Literal["temperature", "humidity", "power", "energy", "signal", "other"]
            if dc == "temperature" or "temperature" in id_low:
                kind = "temperature"
            elif dc == "humidity" or "humidity" in id_low:
                kind = "humidity"
            elif dc == "power" or "power_consumption" in id_low:
                kind = "power"
            elif dc == "energy" or "energy_consumption" in id_low:
                kind = "energy"
            elif "signal_strength" in id_low or dc == "signal_strength":
                kind = "signal"
            else:
                kind = "other"
            readings.append(
                HomeAssistantSensorReading(
                    entity_id=ent.entity_id,
                    friendly_name=ent.friendly_name,
                    room=_normalize_ha_room(ent.entity_id, ent.friendly_name),
                    sensor_kind=kind,
                    value=ent.state,
                    numeric_value=_to_float_or_none(ent.state) if ent.available else None,
                    unit_of_measurement=ent.unit_of_measurement,
                    device_class=ent.device_class,
                    state_class=(
                        str(ent.attributes["state_class"])
                        if ent.attributes.get("state_class") is not None
                        else None
                    ),
                    online=ent.available,
                    last_updated_utc=ent.last_updated_utc,
                )
            )
        return readings

    def _build_weather_summary(
        self,
        entities: list[HomeAssistantDiscoveredEntity],
    ) -> HomeAssistantWeatherSummary | None:
        w = next((e for e in entities if e.domain == "weather"), None)
        if w is None:
            return None
        attrs = w.attributes
        sf_raw = attrs.get("supported_features")
        sf = int(sf_raw) if isinstance(sf_raw, int) else 0
        daily, hourly = self._weather_forecasts.get(w.entity_id, ([], []))
        return HomeAssistantWeatherSummary(
            entity_id=w.entity_id,
            friendly_name=w.friendly_name,
            state=w.state,
            temperature=_to_float_or_none(attrs.get("temperature")),
            temperature_unit=str(attrs.get("temperature_unit") or "°C"),
            humidity_pct=_to_float_or_none(attrs.get("humidity")),
            pressure=_to_float_or_none(attrs.get("pressure")),
            pressure_unit=str(attrs.get("pressure_unit") or "hPa"),
            wind_speed=_to_float_or_none(attrs.get("wind_speed")),
            wind_speed_unit=str(attrs.get("wind_speed_unit") or "km/h"),
            wind_bearing=_to_float_or_none(attrs.get("wind_bearing")),
            uv_index=_to_float_or_none(attrs.get("uv_index")),
            cloud_coverage=_to_float_or_none(attrs.get("cloud_coverage")),
            dew_point=_to_float_or_none(attrs.get("dew_point")),
            attribution=(
                str(attrs["attribution"]) if attrs.get("attribution") is not None else None
            ),
            supported_features=sf,
            supports_daily_forecast=bool(sf & 1) or bool(daily),
            supports_hourly_forecast=bool(sf & 2) or bool(hourly),
            daily_forecast=daily,
            hourly_forecast=hourly,
            online=w.available,
            last_updated_utc=w.last_updated_utc,
        )

    def _build_room_summaries(
        self,
        *,
        climates: list[HomeAssistantClimateDevice],
        switches: list[HomeAssistantSwitchDevice],
        lights: list[HomeAssistantLightDevice],
        cameras: list[HomeAssistantCameraDevice],
        sensors: list[HomeAssistantSensorReading],
    ) -> list[HomeAssistantRoomSummary]:
        buckets: dict[str, dict[str, Any]] = {}

        def _bucket(room: str) -> dict[str, Any]:
            return buckets.setdefault(
                room,
                {
                    "climate_ids": [],
                    "switch_ids": [],
                    "light_ids": [],
                    "camera_ids": [],
                    "sensor_ids": [],
                    "temp": None,
                    "hum": None,
                    "pwr": 0.0,
                    "has_pwr": False,
                    "eng": 0.0,
                    "has_eng": False,
                },
            )

        for cl in climates:
            b = _bucket(cl.room)
            b["climate_ids"].append(cl.entity_id)
            if cl.current_temperature is not None:
                b["temp"] = cl.current_temperature
            if cl.humidity_pct is not None:
                b["hum"] = cl.humidity_pct
            if cl.power_kw is not None:
                b["pwr"] += cl.power_kw
                b["has_pwr"] = True
            if cl.energy_kwh_today is not None:
                b["eng"] += cl.energy_kwh_today
                b["has_eng"] = True
        for sw in switches:
            _bucket(sw.room)["switch_ids"].append(sw.entity_id)
        for lt in lights:
            _bucket(lt.room)["light_ids"].append(lt.entity_id)
        for cam in cameras:
            _bucket(cam.room)["camera_ids"].append(cam.entity_id)
        for sr in sensors:
            b = _bucket(sr.room)
            b["sensor_ids"].append(sr.entity_id)
            if (
                sr.sensor_kind == "temperature"
                and "inside" in sr.entity_id.lower()
                and b["temp"] is None
            ):
                b["temp"] = sr.numeric_value
            if (
                sr.sensor_kind == "humidity"
                and "target" not in sr.entity_id.lower()
                and b["hum"] is None
            ):
                b["hum"] = sr.numeric_value

        order_pref = (
            "Front Door",
            "Living Room",
            "Office Room",
            "Piano Room",
            "Hallway",
            "Kitchen",
            "Bedroom",
            "Unassigned",
        )
        ordered_rooms = sorted(
            buckets.keys(),
            key=lambda r: (order_pref.index(r) if r in order_pref else 99, r),
        )
        return [
            HomeAssistantRoomSummary(
                room=r,
                climate_ids=buckets[r]["climate_ids"],
                switch_ids=buckets[r]["switch_ids"],
                light_ids=buckets[r]["light_ids"],
                camera_ids=buckets[r]["camera_ids"],
                sensor_ids=buckets[r]["sensor_ids"],
                temperature_c=buckets[r]["temp"],
                humidity_pct=buckets[r]["hum"],
                power_kw=round(buckets[r]["pwr"], 3) if buckets[r]["has_pwr"] else None,
                energy_kwh_today=round(buckets[r]["eng"], 3) if buckets[r]["has_eng"] else None,
            )
            for r in ordered_rooms
        ]

    def _build_environment_summary(
        self,
        entities: list[HomeAssistantDiscoveredEntity],
        climates: list[HomeAssistantClimateDevice],
        cameras: list[HomeAssistantCameraDevice],
        weather: HomeAssistantWeatherSummary | None,
    ) -> HomeAssistantEnvironmentSummary:
        power_from_climates = sum(c.power_kw or 0.0 for c in climates)
        energy_from_climates = sum(c.energy_kwh_today or 0.0 for c in climates)
        if not climates:
            power_from_climates = sum(
                (_to_float_or_none(e.state) or 0.0)
                / (1000.0 if (e.unit_of_measurement or "").upper() == "W" else 1.0)
                for e in entities
                if e.domain == "sensor" and e.device_class == "power" and e.available
            )
            energy_from_climates = sum(
                _to_float_or_none(e.state) or 0.0
                for e in entities
                if e.domain == "sensor" and e.device_class == "energy" and e.available
            )
        meross_sig = next(
            (
                _to_float_or_none(e.state)
                for e in entities
                if "lamp_signal_strength" in e.entity_id.lower() and e.available
            ),
            None,
        )
        backup_ent = next(
            (e for e in entities if e.entity_id == "sensor.backup_backup_manager_state"),
            None,
        )
        return HomeAssistantEnvironmentSummary(
            total_power_kw=round(power_from_climates, 3),
            total_energy_kwh_today=round(energy_from_climates, 3),
            meross_signal_strength_pct=meross_sig,
            weather_state=weather.state if weather else None,
            weather_temperature_c=weather.temperature if weather else None,
            weather_humidity_pct=weather.humidity_pct if weather else None,
            backup_manager_state=backup_ent.state if backup_ent else None,
            camera_count=len(cameras),
        )

    def _build_lock_devices(
        self,
        entities: list[HomeAssistantDiscoveredEntity],
        by_id: dict[str, HomeAssistantDiscoveredEntity],
        allowed_set: set[str],
    ) -> list[HomeAssistantLockDevice]:
        locks_raw = [e for e in entities if e.domain == "lock"]
        if not locks_raw:
            return []

        door_candidates = [
            e
            for e in entities
            if e.domain == "binary_sensor"
            and (
                (e.device_class or "").lower() == "door"
                or "front_door" in e.entity_id.lower()
            )
        ]
        keypad_entities = [e for e in entities if "keypad_vision" in e.entity_id.lower()]
        bt_proxy_entities = [
            e.entity_id
            for e in entities
            if "bluetooth_proxy" in e.entity_id.lower()
        ]
        bt_proxy_conn = next(
            (
                e
                for e in entities
                if "bluetooth_proxy" in e.entity_id.lower()
                and e.domain == "binary_sensor"
                and (e.device_class or "").lower() == "connectivity"
            ),
            None,
        )
        bt_note = (
            f"ESPHome Bluetooth Proxy connectivity: {bt_proxy_conn.state}"
            if bt_proxy_conn is not None
            else (
                "ESPHome proxy buttons discovered without a dedicated proxy online sensor; "
                "proxy bridge health is inferred from live Lock Ultra/Keypad updates."
                if bt_proxy_entities
                else None
            )
        )

        keypad_prefix: str | None = None
        if keypad_entities:
            sample = keypad_entities[0].entity_id.split(".", 1)[1]
            parts = sample.split("_")
            if len(parts) >= 3 and parts[0] == "keypad" and parts[1] == "vision":
                keypad_prefix = "_".join(parts[:3])

        def _kp_bool(suffix: str) -> bool:
            if not keypad_prefix:
                return False
            ent = by_id.get(f"binary_sensor.{keypad_prefix}_{suffix}")
            return ent is not None and ent.available and ent.state.lower() == "on"

        kp_battery: int | None = None
        kp_pir: int | None = None
        kp_doorbell_utc: str | None = None
        if keypad_prefix:
            kp_bat_ent = by_id.get(f"sensor.{keypad_prefix}_battery")
            if kp_bat_ent is not None and kp_bat_ent.available:
                bat_num = _to_float_or_none(kp_bat_ent.state)
                if bat_num is not None:
                    kp_battery = max(0, min(100, int(round(bat_num))))
            kp_pir_ent = by_id.get(f"sensor.{keypad_prefix}_pir_triggered_level")
            if kp_pir_ent is not None and kp_pir_ent.available:
                pir_num = _to_float_or_none(kp_pir_ent.state)
                if pir_num is not None:
                    kp_pir = int(round(pir_num))
            kp_db_ent = by_id.get(f"event.{keypad_prefix}_doorbell")
            if kp_db_ent is not None and kp_db_ent.state.lower() not in {"unknown", "unavailable"}:
                kp_doorbell_utc = kp_db_ent.last_updated_utc

        built: list[HomeAssistantLockDevice] = []
        for idx, lock_ent in enumerate(locks_raw):
            slug = lock_ent.entity_id.split(".", 1)[1]
            configured_door = (
                by_id.get(self._settings.door_entity_id.strip())
                if self._settings.door_entity_id
                else None
            )
            matched_door = (
                configured_door
                or by_id.get(f"binary_sensor.{slug}")
                or (door_candidates[0] if door_candidates else None)
            )
            door_state_val: str | None = None
            if matched_door is not None:
                raw_d = matched_door.state.lower()
                door_state_val = (
                    "open"
                    if raw_d == "on"
                    else ("closed" if raw_d == "off" else raw_d)
                )

            configured_bat = (
                by_id.get(self._settings.battery_entity_id.strip())
                if self._settings.battery_entity_id
                else None
            )
            bat_ent = configured_bat or by_id.get(f"sensor.{slug}_battery")
            bat_pct: int | None = None
            if bat_ent is not None and bat_ent.available:
                bnum = _to_float_or_none(bat_ent.state)
                if bnum is not None:
                    bat_pct = max(0, min(100, int(round(bnum))))
            elif isinstance(lock_ent.attributes.get("battery_level"), int):
                bat_pct = max(0, min(100, int(lock_ent.attributes["battery_level"])))

            def _lk_bool(suffix: str, *, _slug: str = slug) -> bool | None:
                ent = by_id.get(f"binary_sensor.{_slug}_{suffix}")
                if ent is None or not ent.available:
                    return None
                return ent.state.lower() == "on"

            avail_status: Literal[
                "OPERATIONAL",
                "DEVICE_UNAVAILABLE",
                "ENTITY_TEMPORARILY_UNAVAILABLE",
                "INTEGRATION_DISCONNECTED",
                "EXCLUDED_BY_POLICY",
            ]
            if self._status != "CONNECTED" and self.is_configured:
                avail_status = "INTEGRATION_DISCONNECTED"
            elif not lock_ent.available:
                avail_status = (
                    "DEVICE_UNAVAILABLE"
                    if matched_door is not None and not matched_door.available
                    else "ENTITY_TEMPORARILY_UNAVAILABLE"
                )
            else:
                avail_status = "OPERATIONAL"

            err_pair = self._switch_errors.get(lock_ent.entity_id)
            attach_kp = idx == 0
            built.append(
                HomeAssistantLockDevice(
                    entity_id=lock_ent.entity_id,
                    friendly_name=lock_ent.friendly_name,
                    state=lock_ent.state,
                    online=lock_ent.available,
                    room=_normalize_ha_room(lock_ent.entity_id, lock_ent.friendly_name),
                    door_entity_id=matched_door.entity_id if matched_door else None,
                    door_state=door_state_val,
                    door_last_changed_utc=matched_door.last_updated_utc if matched_door else None,
                    battery_pct=bat_pct,
                    half_locked=_lk_bool("half_locked"),
                    unclosed_alarm=bool(_lk_bool("unclosed_alarm")),
                    unlocked_alarm=bool(_lk_bool("unlocked_alarm")),
                    auto_lock_paused=_lk_bool("auto_lock_paused"),
                    calibrated=_lk_bool("calibration"),
                    keypad_entity_prefix=keypad_prefix if attach_kp else None,
                    keypad_battery_pct=kp_battery if attach_kp else None,
                    keypad_duress_alarm=_kp_bool("duress_alarm") if attach_kp else False,
                    keypad_tamper=_kp_bool("tamper") if attach_kp else False,
                    keypad_lockout_alarm=_kp_bool("lockout_alarm") if attach_kp else False,
                    keypad_high_temp_alarm=_kp_bool("high_temperature") if attach_kp else False,
                    keypad_low_temp_alarm=_kp_bool("low_temperature") if attach_kp else False,
                    keypad_pir_level=kp_pir if attach_kp else None,
                    keypad_doorbell_utc=kp_doorbell_utc if attach_kp else None,
                    bt_proxy_entities=bt_proxy_entities if attach_kp else [],
                    bt_proxy_status_note=bt_note if attach_kp else None,
                    allowlisted=lock_ent.entity_id in allowed_set,
                    monitoring_only=self._settings.lock_monitoring_only,
                    availability_status=avail_status,
                    supported_actions=("lock", "unlock"),
                    last_error_code=err_pair[0] if err_pair else None,
                    last_error_detail=err_pair[1] if err_pair else None,
                    last_updated_utc=lock_ent.last_updated_utc,
                )
            )
        return built

    def _build_safety_alerts(
        self,
        entities: list[HomeAssistantDiscoveredEntity],
        locks: list[HomeAssistantLockDevice],
        climates: list[HomeAssistantClimateDevice],
    ) -> list[HomeAssistantSafetyAlert]:
        alerts: list[HomeAssistantSafetyAlert] = []
        ack_map = self._cached_safety_acks

        def _append_alert(
            *,
            alert_key: str,
            entity_id: str,
            friendly_name: str,
            room: str,
            alert_code: str,
            severity: Literal["INFO", "WARNING", "HIGH", "CRITICAL"],
            state_label: str,
            detail: str,
            recommended_action: str,
            bypass_dedup: bool,
            last_updated_utc: str | None,
        ) -> None:
            ack_rec = ack_map.get(alert_key)
            status_val: Literal["ACTIVE", "ACKNOWLEDGED", "RESOLVED"] = "ACTIVE"
            ack_by: str | None = None
            ack_ts: str | None = None
            if ack_rec is not None and ack_rec.status == "ACKNOWLEDGED":
                # Critical safety events re-open automatically if a newer event occurred after ack
                if (
                    bypass_dedup
                    and last_updated_utc
                    and ack_rec.acknowledged_at_utc
                    and last_updated_utc > ack_rec.acknowledged_at_utc
                ):
                    status_val = "ACTIVE"
                else:
                    status_val = "ACKNOWLEDGED"
                    ack_by = ack_rec.acknowledged_by
                    ack_ts = ack_rec.acknowledged_at_utc
            alerts.append(
                HomeAssistantSafetyAlert(
                    alert_key=alert_key,
                    entity_id=entity_id,
                    friendly_name=friendly_name,
                    room=room,
                    alert_code=alert_code,
                    severity=severity,
                    state_label=state_label,
                    detail=detail,
                    recommended_action=recommended_action,
                    bypass_dedup=bypass_dedup,
                    status=status_val,
                    acknowledged_by=ack_by,
                    acknowledged_at_utc=ack_ts,
                    last_updated_utc=last_updated_utc,
                )
            )

        if self.is_configured and self._status != "CONNECTED" and self._entities_by_id:
            _append_alert(
                alert_key="ha:integration:disconnected",
                entity_id="home_assistant.integration",
                friendly_name="Home Assistant Hub Connection",
                room="Home",
                alert_code="INTEGRATION_DISCONNECTED",
                severity="HIGH",
                state_label=self._status,
                detail=self._last_error_detail or "Home Assistant hub is disconnected.",
                recommended_action="Reconnect Home Assistant and verify VM connectivity.",
                bypass_dedup=True,
                last_updated_utc=self._last_sync_utc,
            )

        # Evaluate actual safety & security binary_sensors
        for ent in entities:
            if ent.domain != "binary_sensor":
                continue
            eid_low = ent.entity_id.lower()
            dc_low = (ent.device_class or "").lower()
            room = _normalize_ha_room(ent.entity_id, ent.friendly_name)
            is_safety_sensor = (
                dc_low
                in {"safety", "tamper", "smoke", "carbon_monoxide", "moisture", "heat", "cold"}
                or any(
                    tok in eid_low
                    for tok in (
                        "duress_alarm",
                        "tamper",
                        "lockout_alarm",
                        "unclosed_alarm",
                        "unlocked_alarm",
                        "half_locked",
                        "high_temperature",
                        "low_temperature",
                    )
                )
            )
            if not ent.available and (is_safety_sensor or dc_low == "door"):
                _append_alert(
                    alert_key=f"ha:sensor_offline:{ent.entity_id}",
                    entity_id=ent.entity_id,
                    friendly_name=ent.friendly_name,
                    room=room,
                    alert_code="CRITICAL_SENSOR_UNAVAILABLE",
                    severity="HIGH",
                    state_label=ent.state,
                    detail=f"Safety sensor '{ent.friendly_name}' is {ent.state}.",
                    recommended_action="Check battery and Bluetooth Proxy / Home Assistant link.",
                    bypass_dedup=True,
                    last_updated_utc=ent.last_updated_utc,
                )
                continue
            if not ent.available or ent.state.lower() != "on":
                continue
            if "duress_alarm" in eid_low:
                _append_alert(
                    alert_key=f"ha:duress:{ent.entity_id}",
                    entity_id=ent.entity_id,
                    friendly_name=ent.friendly_name,
                    room=room,
                    alert_code="DURESS_ALARM",
                    severity="CRITICAL",
                    state_label="triggered",
                    detail="SwitchBot Keypad Vision reported a duress PIN entry.",
                    recommended_action=(
                        "Verify household safety immediately; HOMEGUARD does not replace "
                        "certified emergency services."
                    ),
                    bypass_dedup=True,
                    last_updated_utc=ent.last_updated_utc,
                )
            elif "tamper" in eid_low or dc_low == "tamper":
                _append_alert(
                    alert_key=f"ha:tamper:{ent.entity_id}",
                    entity_id=ent.entity_id,
                    friendly_name=ent.friendly_name,
                    room=room,
                    alert_code="TAMPER_ALARM",
                    severity="CRITICAL",
                    state_label="triggered",
                    detail=f"Tamper detected on {ent.friendly_name}.",
                    recommended_action="Inspect front-door keypad mounting and security footage.",
                    bypass_dedup=True,
                    last_updated_utc=ent.last_updated_utc,
                )
            elif "lockout_alarm" in eid_low:
                _append_alert(
                    alert_key=f"ha:lockout:{ent.entity_id}",
                    entity_id=ent.entity_id,
                    friendly_name=ent.friendly_name,
                    room=room,
                    alert_code="KEYPAD_LOCKOUT_ALARM",
                    severity="HIGH",
                    state_label="triggered",
                    detail="Keypad temporarily locked out after repeated invalid PIN/attempts.",
                    recommended_action="Verify who is at the front entry before intervening.",
                    bypass_dedup=True,
                    last_updated_utc=ent.last_updated_utc,
                )
            elif "unclosed_alarm" in eid_low:
                _append_alert(
                    alert_key=f"ha:unclosed:{ent.entity_id}",
                    entity_id=ent.entity_id,
                    friendly_name=ent.friendly_name,
                    room=room,
                    alert_code="DOOR_UNCLOSED_ALARM",
                    severity="HIGH",
                    state_label="open",
                    detail="Lock Ultra reported the front door left unclosed.",
                    recommended_action="Check front door closure and confirm child arrival.",
                    bypass_dedup=True,
                    last_updated_utc=ent.last_updated_utc,
                )
            elif "unlocked_alarm" in eid_low:
                _append_alert(
                    alert_key=f"ha:unlocked_alarm:{ent.entity_id}",
                    entity_id=ent.entity_id,
                    friendly_name=ent.friendly_name,
                    room=room,
                    alert_code="DOOR_UNLOCKED_ALARM",
                    severity="HIGH",
                    state_label="unlocked",
                    detail="Lock Ultra reported the door remaining unlocked beyond threshold.",
                    recommended_action=(
                        "Review entry status and lock via parent authorization if appropriate."
                    ),
                    bypass_dedup=True,
                    last_updated_utc=ent.last_updated_utc,
                )
            elif (
                "high_temperature" in eid_low
                or dc_low in {"smoke", "carbon_monoxide", "moisture"}
            ):
                _append_alert(
                    alert_key=f"ha:safety:{ent.entity_id}",
                    entity_id=ent.entity_id,
                    friendly_name=ent.friendly_name,
                    room=room,
                    alert_code=f"SENSOR_{dc_low.upper() or 'ALERT'}",
                    severity="CRITICAL" if dc_low in {"smoke", "carbon_monoxide"} else "HIGH",
                    state_label="triggered",
                    detail=f"Sensor '{ent.friendly_name}' reported active alert.",
                    recommended_action="Inspect the physical area immediately.",
                    bypass_dedup=True,
                    last_updated_utc=ent.last_updated_utc,
                )

        # Conflict: physical lock closed/locked while door contact open, or lock offline
        for lk in locks:
            if not lk.online:
                _append_alert(
                    alert_key=f"ha:lock_offline:{lk.entity_id}",
                    entity_id=lk.entity_id,
                    friendly_name=lk.friendly_name,
                    room=lk.room,
                    alert_code="CRITICAL_DEVICE_UNAVAILABLE",
                    severity="HIGH",
                    state_label=lk.state,
                    detail=f"{lk.friendly_name} is {lk.state} (door entry verification degraded).",
                    recommended_action="Verify ESP32-S3 Bluetooth Proxy & Lock Ultra battery.",
                    bypass_dedup=True,
                    last_updated_utc=lk.last_updated_utc,
                )
            elif lk.state.lower() == "locked" and lk.door_state == "open":
                _append_alert(
                    alert_key=f"ha:door_locked_open:{lk.entity_id}",
                    entity_id=lk.entity_id,
                    friendly_name=lk.friendly_name,
                    room=lk.room,
                    alert_code="DOOR_OPEN_WHILE_LOCKED",
                    severity="HIGH",
                    state_label="conflict",
                    detail="Door contact reports OPEN while Lock Ultra reports LOCKED.",
                    recommended_action="Inspect door latch alignment and recalibrate if needed.",
                    bypass_dedup=True,
                    last_updated_utc=lk.door_last_changed_utc or lk.last_updated_utc,
                )

        # Indoor climate comfort thresholds (environmental only — no medical claims)
        for cl in climates:
            if not cl.online or cl.current_temperature is None:
                continue
            if cl.current_temperature >= 30.0:
                _append_alert(
                    alert_key=f"ha:temp_high:{cl.entity_id}",
                    entity_id=cl.entity_id,
                    friendly_name=cl.friendly_name,
                    room=cl.room,
                    alert_code="EXCESSIVE_INDOOR_TEMP",
                    severity="WARNING",
                    state_label=f"{cl.current_temperature:.1f}°C",
                    detail=(
                        f"{cl.room} indoor sensor reads {cl.current_temperature:.1f}°C "
                        "(>= 30°C threshold)."
                    ),
                    recommended_action=(
                        f"Consider enabling cooling or checking ventilation in {cl.room}."
                    ),
                    bypass_dedup=False,
                    last_updated_utc=cl.last_updated_utc,
                )
            elif cl.current_temperature <= 12.0:
                _append_alert(
                    alert_key=f"ha:temp_low:{cl.entity_id}",
                    entity_id=cl.entity_id,
                    friendly_name=cl.friendly_name,
                    room=cl.room,
                    alert_code="LOW_INDOOR_TEMP",
                    severity="WARNING",
                    state_label=f"{cl.current_temperature:.1f}°C",
                    detail=(
                        f"{cl.room} indoor sensor reads {cl.current_temperature:.1f}°C "
                        "(<= 12°C threshold)."
                    ),
                    recommended_action=f"Consider warming {cl.room} if occupied.",
                    bypass_dedup=False,
                    last_updated_utc=cl.last_updated_utc,
                )

        # Non-critical unavailable lighting / smart plugs
        for ent in entities:
            if ent.domain in {"light", "switch"} and not ent.available:
                _append_alert(
                    alert_key=f"ha:device_unavail:{ent.entity_id}",
                    entity_id=ent.entity_id,
                    friendly_name=ent.friendly_name,
                    room=_normalize_ha_room(ent.entity_id, ent.friendly_name),
                    alert_code="DEVICE_UNAVAILABLE",
                    severity="INFO",
                    state_label=ent.state,
                    detail=f"Device '{ent.friendly_name}' is unavailable on the local network.",
                    recommended_action=(
                        "Check physical power or LAN Wi-Fi connection before automating."
                    ),
                    bypass_dedup=False,
                    last_updated_utc=ent.last_updated_utc,
                )

        sev_order = {"CRITICAL": 0, "HIGH": 1, "WARNING": 2, "INFO": 3}
        alerts.sort(key=lambda a: (sev_order.get(a.severity, 9), a.alert_code, a.entity_id))
        return alerts

    def get_snapshot(self) -> HomeAssistantIntegrationSnapshot:
        if not self._workflow_caches_loaded and self._smart_repo is not None:
            self.refresh_workflow_caches()
        entities = sorted(
            (e for e in self._entities_by_id.values() if not is_excluded_ha_entity(e.entity_id)),
            key=lambda e: (e.category, e.entity_id),
        )
        by_id = {e.entity_id: e for e in entities}
        relevant = [e for e in entities if e.category in _RELEVANT_SENSOR_CATEGORIES]
        allowed_all = [
            eid for eid in self.get_allowed_entity_ids() if not is_excluded_ha_entity(eid)
        ]
        allowed_switches = [eid for eid in allowed_all if eid.startswith("switch.")]
        allowed_set = set(allowed_all)

        locks = self._build_lock_devices(entities, by_id, allowed_set)
        switches = [
            self._build_switch_device(ent, by_id, allowed_set)
            for ent in entities
            if ent.domain == "switch"
        ]
        switches.sort(key=lambda s: (not s.is_meross_candidate, not s.allowlisted, s.entity_id))

        climates = [
            self._build_climate_device(ent, by_id, allowed_set)
            for ent in entities
            if ent.domain == "climate"
        ]
        lights = [
            self._build_light_device(ent, by_id, allowed_set)
            for ent in entities
            if ent.domain == "light"
        ]
        cameras = [
            self._build_camera_device(ent, allowed_set)
            for ent in entities
            if ent.domain == "camera"
        ]
        sensors = self._build_sensor_readings(entities)
        safety_alerts = self._build_safety_alerts(entities, locks, climates)
        weather = self._build_weather_summary(entities)
        rooms = self._build_room_summaries(
            climates=climates,
            switches=switches,
            lights=lights,
            cameras=cameras,
            sensors=sensors,
        )
        env_summary = self._build_environment_summary(entities, climates, cameras, weather)
        available_count = sum(1 for e in entities if e.available)
        return HomeAssistantIntegrationSnapshot(
            configured=self.is_configured,
            connection_status=self._status,
            connected=self._status == "CONNECTED",
            ws_active=self._ws_active,
            instance_url=self._safe_instance_url(),
            ha_version=self._ha_version,
            location_name=self._location_name,
            available_device_count=available_count,
            total_entity_count=len(entities),
            discovered_entities=entities,
            relevant_sensors=relevant,
            locks=locks,
            switches=switches,
            climates=climates,
            lights=lights,
            cameras=cameras,
            sensors=sensors,
            safety_alerts=safety_alerts,
            weather=weather,
            rooms=rooms,
            environment=env_summary,
            automation_rules=list(self._cached_rules),
            automation_executions=list(self._cached_executions),
            meross_entity_id=self._settings.meross_entity_id,
            allowed_switch_entity_ids=allowed_switches,
            allowed_entity_ids=allowed_all,
            recent_events=list(self._recent_events),
            last_event_received=self._last_event,
            last_successful_connection_utc=self._last_connected_utc,
            last_sync_at_utc=self._last_sync_utc,
            last_error_code=self._last_error_code,
            last_error_detail=self._last_error_detail,
            reconnect_attempts=self._reconnect_attempts,
            lock_monitoring_only=self._settings.lock_monitoring_only,
        )

    def _record_error(
        self,
        exc: Exception,
        *,
        default_status: HaConnectionStatus = "ERROR",
    ) -> None:
        if isinstance(exc, HomeAssistantAuthError):
            self._status = "AUTH_FAILED"
        else:
            self._status = default_status
        self._last_error_code = str(getattr(exc, "error_code", "HA_ERROR"))
        self._last_error_detail = str(exc)

    async def test_connection(self) -> dict[str, Any]:
        """Verify HA /api/, /api/config, and /api/states reachability & Bearer authentication."""
        try:
            self._client.validate_configured()
            api_info = await self._client.verify_api_connection()
            cfg = await self._client.get_config()
            states = await self._client.fetch_states()
        except (HomeAssistantClientError, EgressBlockedError) as exc:
            self._record_error(exc)
            self._ws_active = False
            self._publish_status()
            log_diagnostic(
                logger,
                logging.WARNING,
                "health_check",
                fields={"outcome": "failed", "error_code": self._last_error_code or "HA_ERROR"},
            )
            return {
                "ok": False,
                "connection_status": self._status,
                "instance_url": self._safe_instance_url(),
                "ha_version": self._ha_version,
                "location_name": self._location_name,
                "total_entity_count": len(self._entities_by_id),
                "available_device_count": sum(
                    1 for e in self._entities_by_id.values() if e.available
                ),
                "detail": str(exc),
                "error_code": self._last_error_code,
            }

        now_iso = self._utc_now_fn().astimezone(UTC).isoformat()
        self._ha_version = str(cfg.get("version") or "") or self._ha_version
        self._location_name = str(cfg.get("location_name") or "") or self._location_name
        self._entities_by_id = {
            st.entity_id: _to_discovered_entity(st)
            for st in states
            if not is_excluded_ha_entity(st.entity_id)
        }
        await self._refresh_weather_forecasts(self._entities_by_id)
        self._last_connected_utc = now_iso
        self._last_sync_utc = now_iso
        self._last_error_code = None
        self._last_error_detail = None
        if self._status != "CONNECTED":
            self._status = "CONNECTED"
        self._publish_status()
        log_diagnostic(logger, logging.INFO, "health_check", fields={"outcome": "ok"})
        return {
            "ok": True,
            "connection_status": self._status,
            "instance_url": self._safe_instance_url(),
            "api_message": str(api_info.get("message") or "API running."),
            "ha_version": self._ha_version,
            "location_name": self._location_name,
            "total_entity_count": len(self._entities_by_id),
            "available_device_count": sum(
                1 for e in self._entities_by_id.values() if e.available
            ),
            "detail": "Home Assistant REST authentication and entity query succeeded.",
            "error_code": None,
        }

    async def _refresh_weather_forecasts(
        self,
        entities_by_id: dict[str, HomeAssistantDiscoveredEntity],
    ) -> None:
        """Fetch read-only daily/hourly weather forecasts where supported."""
        next_forecasts: dict[str, tuple[list[dict[str, Any]], list[dict[str, Any]]]] = {}
        for ent in entities_by_id.values():
            if ent.domain != "weather":
                continue
            sf_raw = ent.attributes.get("supported_features")
            sf = int(sf_raw) if isinstance(sf_raw, int) else 0
            daily: list[dict[str, Any]] = []
            hourly: list[dict[str, Any]] = []
            if sf & 1:
                daily = await self._client.fetch_weather_forecasts(
                    entity_id=ent.entity_id,
                    forecast_type="daily",
                )
            if sf & 2:
                hourly = await self._client.fetch_weather_forecasts(
                    entity_id=ent.entity_id,
                    forecast_type="hourly",
                )
            next_forecasts[ent.entity_id] = (daily, hourly)
        self._weather_forecasts = next_forecasts

    async def synchronize_entities(self) -> HomeAssistantIntegrationSnapshot:
        """Fetch /api/config + /api/states (+ forecasts & spot check) from Home Assistant."""
        async with self._lock:
            try:
                cfg = await self._client.get_config()
                states = await self._client.fetch_states()
                spot_ids = [
                    eid
                    for eid in (
                        self._settings.door_entity_id,
                        self._settings.lock_entity_id,
                    )
                    if eid and eid.strip() and not is_excluded_ha_entity(eid)
                ]
                refreshed_by_id = {
                    st.entity_id: st for st in states if not is_excluded_ha_entity(st.entity_id)
                }
                for eid in spot_ids:
                    with contextlib.suppress(HomeAssistantClientError):
                        spot = await self._client.get_entity_state(eid)
                        if not is_excluded_ha_entity(spot.entity_id):
                            refreshed_by_id[spot.entity_id] = spot
            except (HomeAssistantClientError, EgressBlockedError) as exc:
                self._record_error(exc)
                self._publish_status()
                return self.get_snapshot()

            now_iso = self._utc_now_fn().astimezone(UTC).isoformat()
            self._ha_version = str(cfg.get("version") or "") or self._ha_version
            self._location_name = str(cfg.get("location_name") or "") or self._location_name
            self._entities_by_id = {
                eid: _to_discovered_entity(st) for eid, st in refreshed_by_id.items()
            }
            await self._refresh_weather_forecasts(self._entities_by_id)
            self.refresh_workflow_caches()
            self._last_connected_utc = now_iso
            self._last_sync_utc = now_iso
            self._last_error_code = None
            self._last_error_detail = None
            self._status = "CONNECTED"
            self._publish_status()
            return self.get_snapshot()

    async def connect(self) -> HomeAssistantIntegrationSnapshot:
        """Synchronize initial entities over REST and launch the WS event subscription loop."""
        async with self._lock:
            if not self.is_configured:
                self._status = "DISCONNECTED"
                self._last_error_code = "HA_NOT_CONFIGURED"
                self._last_error_detail = (
                    "Set HOME_ASSISTANT_URL and HOME_ASSISTANT_TOKEN to enable Home Assistant."
                )
                self._publish_status()
                return self.get_snapshot()
            self._stop_event.clear()
            self._status = "CONNECTING"
            self._publish_status()

        snap = await self.synchronize_entities()
        if snap.connection_status == "AUTH_FAILED":
            return snap

        if self._ws_task is None or self._ws_task.done():
            self._ws_task = asyncio.create_task(
                self._ws_reconnect_loop(),
                name="homeguard-ha-ws-integration",
            )
        return self.get_snapshot()

    async def disconnect(self) -> HomeAssistantIntegrationSnapshot:
        """Disconnect active WebSocket stream cleanly without removing historical records."""
        self._stop_event.set()
        task = self._ws_task
        self._ws_task = None
        await self._client.close()
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._ws_active = False
        self._status = "DISCONNECTED"
        self._reconnect_attempts = 0
        self._publish_status()
        return self.get_snapshot()

    async def _on_ws_connected(self) -> None:
        now_iso = self._utc_now_fn().astimezone(UTC).isoformat()
        self._status = "CONNECTED"
        self._ws_active = True
        self._reconnect_attempts = 0
        self._last_connected_utc = now_iso
        self._last_error_code = None
        self._last_error_detail = None
        self._publish_status()

    async def _on_ws_heartbeat(self, now_dt: datetime) -> None:
        self._last_connected_utc = now_dt.astimezone(UTC).isoformat()

    async def _ws_reconnect_loop(self) -> None:
        attempt = 0
        while not self._stop_event.is_set():
            try:
                async for event in self._client.subscribe_state_changed(
                    on_connected=self._on_ws_connected,
                    on_heartbeat=self._on_ws_heartbeat,
                ):
                    if self._stop_event.is_set():
                        return
                    attempt = 0
                    await self.process_ws_event(event)
                if self._stop_event.is_set():
                    return
                raise HomeAssistantConnectionError("Home Assistant WebSocket stream closed.")
            except asyncio.CancelledError:
                raise
            except HomeAssistantAuthError as exc:
                self._ws_active = False
                self._record_error(exc)
                self._publish_status()
                log_diagnostic(
                    logger,
                    logging.ERROR,
                    "health_check",
                    fields={"outcome": "failed", "error_code": exc.error_code},
                )
                return
            except Exception as exc:
                if self._stop_event.is_set():
                    return
                attempt += 1
                self._ws_active = False
                self._reconnect_attempts = attempt
                self._record_error(exc, default_status="RECONNECTING")
                self._publish_status()
                delay = min(
                    float(self._settings.ws_reconnect_max_delay_sec),
                    float(self._settings.ws_reconnect_base_delay_sec) * (2 ** max(0, attempt - 1)),
                )
                log_diagnostic(
                    logger,
                    logging.WARNING,
                    "health_check",
                    fields={
                        "outcome": "degraded",
                        "error_code": self._last_error_code or "HA_WS_RECONNECTING",
                    },
                )
                await self._sleep_fn(delay)

    async def process_ws_event(
        self,
        event: HomeAssistantStateChangedEvent,
    ) -> HomeAssistantNormalizedEvent | None:
        """Validate, deduplicate, normalize & ingest one HA WebSocket ``state_changed`` event."""
        new_st = event.new_state
        if new_st is None or is_excluded_ha_entity(new_st.entity_id):
            return None

        changed_dt = new_st.last_changed_utc or new_st.last_updated_utc or event.time_fired_utc
        changed_iso = changed_dt.astimezone(UTC).isoformat()
        dedup_key = f"{event.event_id}|{new_st.entity_id}|{new_st.state}|{changed_iso}"
        if not self._remember_dedup_key(dedup_key):
            return None

        discovered = _to_discovered_entity(new_st)
        self._entities_by_id[new_st.entity_id] = discovered
        self._last_sync_utc = self._utc_now_fn().astimezone(UTC).isoformat()

        prev_state_str = event.old_state.state if event.old_state is not None else None
        norm_type = _derive_normalized_event_type(
            category=discovered.category,
            previous_state=prev_state_str,
            current_state=new_st.state,
        )
        normalized = HomeAssistantNormalizedEvent(
            id=event.event_id,
            dedup_key=dedup_key,
            event_type=norm_type,
            entity_id=new_st.entity_id,
            domain=new_st.domain,
            category=discovered.category,
            friendly_name=new_st.friendly_name,
            previous_state=prev_state_str,
            current_state=new_st.state,
            available=new_st.available,
            occurred_at_utc=event.time_fired_utc.astimezone(UTC).isoformat(),
            source="HOME_ASSISTANT_WS",
            monitoring_only=True,
        )
        self._last_event = normalized
        self._recent_events.appendleft(normalized)

        if self._smart_repo is not None:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(
                    self._smart_repo.append_device_event,
                    device_id=new_st.entity_id,
                    event_type=norm_type,
                    source="HOME_ASSISTANT_WS",
                    summary=(
                        f"{new_st.friendly_name} ({new_st.entity_id}) -> {new_st.state}"
                    ),
                    details={
                        "category": discovered.category,
                        "previous_state": prev_state_str,
                        "current_state": new_st.state,
                        "available": new_st.available,
                        "monitoring_only": True,
                    },
                    outcome="OK",
                )
            with contextlib.suppress(Exception):
                updated_dev = await asyncio.to_thread(
                    self._smart_repo.sync_ha_ws_device_state,
                    external_entity_id=new_st.entity_id,
                    online=new_st.available,
                    power_state=new_st.state,
                )
                if updated_dev is not None and self._event_bus is not None:
                    self._event_bus.publish(
                        "SmartHomeUpdated",
                        {"reason": "ha_ws_state_changed", "target_id": updated_dev.id},
                    )

        if self._event_bus is not None:
            self._event_bus.publish("HomeAssistantStateChanged", asdict(normalized))
            self._publish_status()

        if self._on_normalized_event is not None:
            with contextlib.suppress(Exception):
                res = self._on_normalized_event(normalized)
                if res is not None:
                    await res

        return normalized

    async def discover_switches(self) -> list[HomeAssistantSwitchDevice]:
        """Discover live Home Assistant switch entities (including Meross MSS110)."""
        await self.synchronize_entities()
        return self.get_snapshot().switches

    async def read_switch_state(self, entity_id: str) -> HomeAssistantSwitchDevice:
        """Query single switch entity state directly from HA REST API."""
        clean_id = entity_id.strip()
        if not clean_id.startswith("switch."):
            raise HomeAssistantClientError(
                f"Entity '{clean_id}' is not a 'switch.*' entity.",
                error_code="HA_SWITCH_DOMAIN_REQUIRED",
            )
        st = await self._client.get_entity_state(clean_id)
        disc = _to_discovered_entity(st)
        self._entities_by_id[st.entity_id] = disc
        self._last_sync_utc = self._utc_now_fn().astimezone(UTC).isoformat()
        self._switch_errors.pop(clean_id, None)
        self._publish_status()
        return HomeAssistantSwitchDevice(
            entity_id=st.entity_id,
            friendly_name=st.friendly_name,
            state=st.state,
            online=st.available,
            device_class=disc.device_class,
            is_meross_candidate=is_meross_switch_candidate(
                st, configured_entity_id=self._settings.meross_entity_id
            ),
            allowlisted=self.is_switch_allowlisted(st.entity_id),
            last_updated_utc=disc.last_updated_utc,
        )

    async def _log_control_event(
        self,
        *,
        entity_id: str,
        event_type: str,
        source: str,
        summary: str,
        details: dict[str, Any],
        outcome: Literal["OK", "DENIED", "FAILED"],
        actor_id: str,
        actor_role: Role,
        audit_action: str,
    ) -> None:
        if self._smart_repo is None:
            return
        with contextlib.suppress(Exception):
            await asyncio.to_thread(
                self._smart_repo.append_device_event,
                device_id=entity_id,
                event_type=event_type,
                source=source,
                summary=summary,
                details=details,
                outcome=outcome,
                actor_id=actor_id,
                actor_role=actor_role,
                audit_action=audit_action,
            )

    async def _authorize_and_execute(
        self,
        *,
        expected_domain: str,
        entity_id: str,
        action_label: str,
        actor_id: str,
        actor_role: Role,
        initiated_by_ai: bool,
        audit_prefix: str,
        details: dict[str, Any],
        call_fn: Callable[[], Awaitable[HomeAssistantEntityState]],
    ) -> HomeAssistantEntityState:
        """Enforce AI prohibition, Admin role, domain check, allowlist & availability."""
        clean_id = entity_id.strip()
        denied_action = f"{audit_prefix}_DENIED"
        failed_action = f"{audit_prefix}_FAILED"
        ok_action = audit_prefix

        if initiated_by_ai:
            await self._log_control_event(
                entity_id=clean_id,
                event_type="HA_AI_ACTION_BLOCKED",
                source="AI_INTERPRETATION",
                summary=f"Blocked AI-initiated {expected_domain}.{action_label} on {clean_id}.",
                details={"action": action_label, **details},
                outcome="DENIED",
                actor_id=actor_id,
                actor_role=actor_role,
                audit_action=denied_action,
            )
            raise HomeAssistantClientError(
                "AI/LLM interpretations are prohibited from executing hardware actions.",
                error_code="HA_AI_ACTION_PROHIBITED",
            )
        if actor_role != Role.ADMIN_PARENT:
            await self._log_control_event(
                entity_id=clean_id,
                event_type="HA_UNAUTHORIZED_DENIED",
                source=actor_role.value,
                summary=f"Unauthorized role denied {expected_domain}.{action_label} on {clean_id}.",
                details={"action": action_label, **details},
                outcome="DENIED",
                actor_id=actor_id,
                actor_role=actor_role,
                audit_action=denied_action,
            )
            raise HomeAssistantClientError(
                f"Only an Admin Parent can execute Home Assistant {expected_domain} actions.",
                error_code="HA_PARENT_REQUIRED",
            )
        if not clean_id.startswith(f"{expected_domain}."):
            raise HomeAssistantClientError(
                f"Entity '{clean_id}' is not a controllable '{expected_domain}.*' entity.",
                error_code=(
                    "HA_SWITCH_DOMAIN_REQUIRED"
                    if expected_domain == "switch"
                    else f"HA_{expected_domain.upper()}_DOMAIN_REQUIRED"
                ),
            )
        if not self.is_entity_allowlisted(clean_id):
            await self._log_control_event(
                entity_id=clean_id,
                event_type="HA_NOT_ALLOWLISTED",
                source=actor_role.value,
                summary=f"Denied non-allowlisted {expected_domain} '{clean_id}' ({action_label}).",
                details={"action": action_label, **details},
                outcome="DENIED",
                actor_id=actor_id,
                actor_role=actor_role,
                audit_action=denied_action,
            )
            raise HomeAssistantClientError(
                f"Entity '{clean_id}' is not explicitly allowlisted for HOMEGUARD control.",
                error_code="HA_DEVICE_NOT_ALLOWLISTED",
            )

        existing_ent = self._entities_by_id.get(clean_id)
        if existing_ent is not None and not existing_ent.available:
            self._switch_errors[clean_id] = (
                "HA_ENTITY_UNAVAILABLE",
                f"Entity '{clean_id}' is currently unavailable in Home Assistant.",
            )
            raise HomeAssistantConnectionError(
                f"Entity '{clean_id}' is unavailable.",
                error_code="HA_ENTITY_UNAVAILABLE",
            )

        try:
            refreshed = await call_fn()
        except HomeAssistantClientError as exc:
            self._switch_errors[clean_id] = (exc.error_code, str(exc))
            if isinstance(exc, HomeAssistantAuthError | HomeAssistantConnectionError):
                self._record_error(exc)
            self._record_verification_execution(
                rule_id=None,
                trigger_source=f"PARENT_MANUAL_{expected_domain.upper()}",
                target_entity_id=clean_id,
                action_domain=expected_domain,
                action_name=action_label,
                params=details,
                verification_stage="EXECUTION_FAILED",
                verified=False,
                detail=f"{exc.error_code}: {exc}",
                actor_id=actor_id,
            )
            await self._log_control_event(
                entity_id=clean_id,
                event_type=failed_action,
                source="HOME_ASSISTANT_REST",
                summary=f"{expected_domain}.{action_label} failed on {clean_id}: {exc.error_code}",
                details={"action": action_label, "error_code": exc.error_code, **details},
                outcome="FAILED",
                actor_id=actor_id,
                actor_role=actor_role,
                audit_action=failed_action,
            )
            self._publish_status()
            raise

        self._switch_errors.pop(clean_id, None)
        self._entities_by_id[refreshed.entity_id] = _to_discovered_entity(refreshed)
        now_iso = self._utc_now_fn().astimezone(UTC).isoformat()
        self._last_connected_utc = now_iso
        self._last_sync_utc = now_iso
        self._status = "CONNECTED"
        self._last_error_code = None
        self._last_error_detail = None

        await self._log_control_event(
            entity_id=refreshed.entity_id,
            event_type=ok_action,
            source="HOME_ASSISTANT_REST",
            summary=(
                f"{refreshed.friendly_name} ({refreshed.entity_id}): "
                f"{expected_domain}.{action_label} -> {refreshed.state}"
            ),
            details={
                "action": action_label,
                "state": refreshed.state,
                "available": refreshed.available,
                "physical_task_proof": False,
                **details,
            },
            outcome="OK",
            actor_id=actor_id,
            actor_role=actor_role,
            audit_action=ok_action,
        )
        if self._smart_repo is not None:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(
                    self._smart_repo.sync_ha_ws_device_state,
                    external_entity_id=refreshed.entity_id,
                    online=refreshed.available,
                    power_state=refreshed.state,
                )
        self._publish_status()
        return refreshed

    async def _refresh_paired_entity(self, paired_id: str | None) -> None:
        if not paired_id or is_excluded_ha_entity(paired_id):
            return
        with contextlib.suppress(HomeAssistantClientError):
            spot = await self._client.get_entity_state(paired_id)
            if not is_excluded_ha_entity(spot.entity_id):
                self._entities_by_id[spot.entity_id] = _to_discovered_entity(spot)

    async def execute_switch_action(
        self,
        *,
        entity_id: str,
        action: Literal["turn_on", "turn_off", "toggle"],
        actor_id: str,
        actor_role: Role,
        initiated_by_ai: bool = False,
    ) -> HomeAssistantSwitchDevice:
        """Execute parent-authorized switch.turn_on/turn_off/toggle with audit & safety checks."""
        clean_id = entity_id.strip()
        refreshed = await self._authorize_and_execute(
            expected_domain="switch",
            entity_id=clean_id,
            action_label=action,
            actor_id=actor_id,
            actor_role=actor_role,
            initiated_by_ai=initiated_by_ai,
            audit_prefix="HA_SWITCH_CONTROL",
            details={},
            call_fn=lambda: self._client.call_switch_service(entity_id=clean_id, action=action),
        )
        if clean_id.endswith("_power") and "." in clean_id:
            await self._refresh_paired_entity(f"climate.{clean_id.split('.', 1)[1][:-6]}")
            self._publish_status()
        sw_expected = "on" if action == "turn_on" else ("off" if action == "turn_off" else None)
        sw_verified = sw_expected is None or refreshed.state.strip().lower() == sw_expected
        sw_stage = "STATE_VERIFIED" if sw_verified else "VERIFICATION_FAILED"
        self._record_verification_execution(
            rule_id=None,
            trigger_source="PARENT_MANUAL_SWITCH",
            target_entity_id=refreshed.entity_id,
            action_domain="switch",
            action_name=action,
            params={},
            verification_stage=sw_stage,
            verified=sw_verified,
            detail=f"{refreshed.friendly_name} readback state='{refreshed.state}'.",
            actor_id=actor_id,
        )
        return self._build_switch_device(
            self._entities_by_id[refreshed.entity_id],
            self._entities_by_id,
            set(self.get_allowed_entity_ids()),
        )

    async def execute_climate_action(
        self,
        *,
        entity_id: str,
        action: Literal[
            "set_hvac_mode",
            "set_temperature",
            "set_fan_mode",
            "set_swing_mode",
            "set_swing_horizontal_mode",
            "set_preset_mode",
            "set_humidity",
            "turn_on",
            "turn_off",
            "toggle",
        ],
        actor_id: str,
        actor_role: Role,
        hvac_mode: str | None = None,
        temperature: float | None = None,
        target_temp_low: float | None = None,
        target_temp_high: float | None = None,
        fan_mode: str | None = None,
        swing_mode: str | None = None,
        swing_horizontal_mode: str | None = None,
        preset_mode: str | None = None,
        humidity: int | None = None,
        initiated_by_ai: bool = False,
    ) -> HomeAssistantClimateDevice:
        """Execute validated & allowlisted climate control across all supported capabilities."""
        clean_id = entity_id.strip()
        existing = self._entities_by_id.get(clean_id)
        if existing is not None:
            attrs = existing.attributes
            if hvac_mode is not None:
                supported_hvac = [str(m) for m in (attrs.get("hvac_modes") or [])]
                if supported_hvac and hvac_mode.strip() not in supported_hvac:
                    raise HomeAssistantClientError(
                        f"Unsupported hvac_mode '{hvac_mode}' for '{clean_id}'.",
                        error_code="HA_INVALID_CLIMATE_PARAMS",
                    )
            min_t = _to_float_or_none(attrs.get("min_temp")) or 7.0
            max_t = _to_float_or_none(attrs.get("max_temp")) or 35.0
            for temp_val in (temperature, target_temp_low, target_temp_high):
                if temp_val is not None and (temp_val < min_t or temp_val > max_t):
                    raise HomeAssistantClientError(
                        f"Target temperature {temp_val} out of safe bounds [{min_t}, {max_t}].",
                        error_code="HA_CLIMATE_TEMP_OUT_OF_RANGE",
                    )
            if fan_mode is not None:
                supported_fans = [str(m) for m in (attrs.get("fan_modes") or [])]
                if supported_fans and fan_mode.strip() not in supported_fans:
                    raise HomeAssistantClientError(
                        f"Unsupported fan_mode '{fan_mode}' for '{clean_id}'.",
                        error_code="HA_INVALID_CLIMATE_PARAMS",
                    )
            if swing_mode is not None:
                supported_swings = [str(m) for m in (attrs.get("swing_modes") or [])]
                if supported_swings and swing_mode.strip() not in supported_swings:
                    raise HomeAssistantClientError(
                        f"Unsupported swing_mode '{swing_mode}' for '{clean_id}'.",
                        error_code="HA_INVALID_CLIMATE_PARAMS",
                    )
            if swing_horizontal_mode is not None:
                supported_h = [str(m) for m in (attrs.get("swing_horizontal_modes") or [])]
                if not supported_h or swing_horizontal_mode.strip() not in supported_h:
                    raise HomeAssistantClientError(
                        f"Unsupported swing_horizontal_mode '{swing_horizontal_mode}' "
                        f"for '{clean_id}'.",
                        error_code="HA_INVALID_CLIMATE_PARAMS",
                    )
            if preset_mode is not None:
                supported_presets = [str(m) for m in (attrs.get("preset_modes") or [])]
                if not supported_presets or preset_mode.strip() not in supported_presets:
                    raise HomeAssistantClientError(
                        f"Unsupported preset_mode '{preset_mode}' for '{clean_id}'.",
                        error_code="HA_INVALID_CLIMATE_PARAMS",
                    )
            if humidity is not None:
                min_h = int(_to_float_or_none(attrs.get("min_humidity")) or 30)
                max_h = int(_to_float_or_none(attrs.get("max_humidity")) or 99)
                if humidity < min_h or humidity > max_h:
                    raise HomeAssistantClientError(
                        f"Humidity {humidity}% out of supported bounds [{min_h}, {max_h}].",
                        error_code="HA_INVALID_CLIMATE_PARAMS",
                    )

        async def _execute_climate_sequence() -> HomeAssistantEntityState:
            # Wake up an OFF AC before set_temperature where hardware requires ON/HVAC mode first
            if (
                action == "set_temperature"
                and existing is not None
                and existing.state.strip().lower() == "off"
            ):
                req_mode = str(hvac_mode or "").strip().lower()
                if req_mode and req_mode != "off":
                    await self._client.call_climate_service(
                        entity_id=clean_id,
                        action="set_hvac_mode",
                        hvac_mode=req_mode,
                    )
                else:
                    await self._client.call_climate_service(
                        entity_id=clean_id,
                        action="turn_on",
                    )
            return await self._client.call_climate_service(
                entity_id=clean_id,
                action=action,
                hvac_mode=hvac_mode,
                temperature=temperature,
                target_temp_low=target_temp_low,
                target_temp_high=target_temp_high,
                fan_mode=fan_mode,
                swing_mode=swing_mode,
                swing_horizontal_mode=swing_horizontal_mode,
                preset_mode=preset_mode,
                humidity=humidity,
            )

        refreshed = await self._authorize_and_execute(
            expected_domain="climate",
            entity_id=clean_id,
            action_label=action,
            actor_id=actor_id,
            actor_role=actor_role,
            initiated_by_ai=initiated_by_ai,
            audit_prefix="HA_CLIMATE_CONTROL",
            details={
                "hvac_mode": hvac_mode,
                "temperature": temperature,
                "target_temp_low": target_temp_low,
                "target_temp_high": target_temp_high,
                "fan_mode": fan_mode,
                "swing_mode": swing_mode,
                "swing_horizontal_mode": swing_horizontal_mode,
                "preset_mode": preset_mode,
                "humidity": humidity,
            },
            call_fn=_execute_climate_sequence,
        )
        slug = clean_id.split(".", 1)[1] if "." in clean_id else clean_id
        paired_sw_id = f"switch.{slug}_power"
        if paired_sw_id in self._entities_by_id:
            await self._refresh_paired_entity(paired_sw_id)
            self._publish_status()
        cl_view = self._build_climate_device(
            self._entities_by_id[refreshed.entity_id],
            self._entities_by_id,
            set(self.get_allowed_entity_ids()),
        )
        cl_verified = True
        if (action == "turn_off" and cl_view.state.lower() != "off") or (
            action == "turn_on" and cl_view.state.lower() == "off"
        ):
            cl_verified = False
        elif action == "set_hvac_mode" and hvac_mode:
            cl_verified = cl_view.state.lower() == hvac_mode.strip().lower()
        elif action == "set_temperature" and temperature is not None:
            cl_verified = (
                cl_view.state.lower() != "off"
                and cl_view.target_temperature is not None
                and abs(cl_view.target_temperature - float(temperature)) <= 0.5
            )
        cl_stage = "STATE_VERIFIED" if cl_verified else "VERIFICATION_FAILED"
        self._record_verification_execution(
            rule_id=None,
            trigger_source="PARENT_MANUAL_CLIMATE",
            target_entity_id=refreshed.entity_id,
            action_domain="climate",
            action_name=action,
            params={"hvac_mode": hvac_mode, "temperature": temperature},
            verification_stage=cl_stage,
            verified=cl_verified,
            detail=(
                f"{cl_view.friendly_name} readback state='{cl_view.state}', "
                f"target={cl_view.target_temperature}°C."
            ),
            actor_id=actor_id,
        )
        return cl_view

    async def execute_light_action(
        self,
        *,
        entity_id: str,
        action: Literal["turn_on", "turn_off", "toggle"],
        actor_id: str,
        actor_role: Role,
        brightness_pct: int | None = None,
        color_temp_kelvin: int | None = None,
        rgb_color: tuple[int, int, int] | list[int] | None = None,
        hs_color: tuple[float, float] | list[float] | None = None,
        effect: str | None = None,
        transition: float | None = None,
        initiated_by_ai: bool = False,
    ) -> HomeAssistantLightDevice:
        """Execute dynamically validated & allowlisted Home Assistant light action."""
        clean_id = entity_id.strip()
        existing = self._entities_by_id.get(clean_id)
        if existing is not None and action == "turn_on":
            light_view = self._build_light_device(
                existing,
                self._entities_by_id,
                set(self.get_allowed_entity_ids()),
            )
            if brightness_pct is not None and not light_view.supports_brightness:
                raise HomeAssistantClientError(
                    f"Light '{clean_id}' does not support brightness adjustment.",
                    error_code="HA_LIGHT_FEATURE_UNSUPPORTED",
                )
            if color_temp_kelvin is not None:
                if not light_view.supports_color_temp:
                    raise HomeAssistantClientError(
                        f"Light '{clean_id}' does not support color temperature.",
                        error_code="HA_LIGHT_FEATURE_UNSUPPORTED",
                    )
                min_k = light_view.min_color_temp_kelvin or 1800
                max_k = light_view.max_color_temp_kelvin or 6500
                if color_temp_kelvin < min_k or color_temp_kelvin > max_k:
                    raise HomeAssistantClientError(
                        f"Color temp {color_temp_kelvin}K outside [{min_k}, {max_k}]K.",
                        error_code="HA_INVALID_LIGHT_PARAMS",
                    )
            if (rgb_color is not None or hs_color is not None) and not light_view.supports_color:
                raise HomeAssistantClientError(
                    f"Light '{clean_id}' does not support RGB/HS color.",
                    error_code="HA_LIGHT_FEATURE_UNSUPPORTED",
                )
            if effect is not None and (
                not light_view.supports_effect
                or (light_view.effect_list and effect not in light_view.effect_list)
            ):
                raise HomeAssistantClientError(
                    f"Light '{clean_id}' does not support effect '{effect}'.",
                    error_code="HA_LIGHT_FEATURE_UNSUPPORTED",
                )

        refreshed = await self._authorize_and_execute(
            expected_domain="light",
            entity_id=clean_id,
            action_label=action,
            actor_id=actor_id,
            actor_role=actor_role,
            initiated_by_ai=initiated_by_ai,
            audit_prefix="HA_LIGHT_CONTROL",
            details={
                "brightness_pct": brightness_pct,
                "color_temp_kelvin": color_temp_kelvin,
                "rgb_color": list(rgb_color) if rgb_color is not None else None,
                "hs_color": list(hs_color) if hs_color is not None else None,
                "effect": effect,
                "transition": transition,
            },
            call_fn=lambda: self._client.call_light_service(
                entity_id=clean_id,
                action=action,
                brightness_pct=brightness_pct,
                color_temp_kelvin=color_temp_kelvin,
                rgb_color=rgb_color,
                hs_color=hs_color,
                effect=effect,
                transition=transition,
            ),
        )
        lt_view = self._build_light_device(
            self._entities_by_id[refreshed.entity_id],
            self._entities_by_id,
            set(self.get_allowed_entity_ids()),
        )
        lt_expected = "on" if action == "turn_on" else ("off" if action == "turn_off" else None)
        lt_verified = lt_expected is None or lt_view.state.lower() == lt_expected
        if (
            lt_verified
            and action == "turn_on"
            and brightness_pct is not None
            and lt_view.brightness_pct is not None
        ):
            lt_verified = abs(lt_view.brightness_pct - brightness_pct) <= 5
        lt_stage = "STATE_VERIFIED" if lt_verified else "VERIFICATION_FAILED"
        self._record_verification_execution(
            rule_id=None,
            trigger_source="PARENT_MANUAL_LIGHT",
            target_entity_id=refreshed.entity_id,
            action_domain="light",
            action_name=action,
            params={"brightness_pct": brightness_pct},
            verification_stage=lt_stage,
            verified=lt_verified,
            detail=(
                f"{lt_view.friendly_name} readback state='{lt_view.state}', "
                f"brightness={lt_view.brightness_pct}%."
            ),
            actor_id=actor_id,
        )
        return lt_view

    async def execute_camera_action(
        self,
        *,
        entity_id: str,
        action: Literal[
            "turn_on",
            "turn_off",
            "enable_motion_detection",
            "disable_motion_detection",
        ],
        actor_id: str,
        actor_role: Role,
        initiated_by_ai: bool = False,
    ) -> HomeAssistantCameraDevice:
        """Execute privacy-safe parent camera power or motion-detection toggle."""
        clean_id = entity_id.strip()
        refreshed = await self._authorize_and_execute(
            expected_domain="camera",
            entity_id=clean_id,
            action_label=action,
            actor_id=actor_id,
            actor_role=actor_role,
            initiated_by_ai=initiated_by_ai,
            audit_prefix="HA_CAMERA_CONTROL",
            details={"privacy_restricted": True},
            call_fn=lambda: self._client.call_camera_service(entity_id=clean_id, action=action),
        )
        return self._build_camera_device(
            self._entities_by_id[refreshed.entity_id],
            set(self.get_allowed_entity_ids()),
        )

    def acknowledge_safety_alert(
        self,
        *,
        alert_key: str,
        actor_id: str,
        actor_role: Role,
        note: str | None = None,
    ) -> HomeAssistantSafetyAlert:
        """Persist parent acknowledgement for an active Home Assistant safety alert."""
        if actor_role != Role.ADMIN_PARENT:
            raise HomeAssistantClientError(
                "Only an Admin Parent can acknowledge Home Assistant safety alerts.",
                error_code="HA_PARENT_REQUIRED",
            )
        snap = self.get_snapshot()
        target = next((a for a in snap.safety_alerts if a.alert_key == alert_key), None)
        if target is None:
            raise HomeAssistantClientError(
                f"Safety alert '{alert_key}' was not found.",
                error_code="HA_SAFETY_ALERT_NOT_FOUND",
            )
        if self._smart_repo is None:
            raise HomeAssistantClientError(
                "Smart device repository unavailable for acknowledgement persistence.",
                error_code="HA_PERSISTENCE_UNAVAILABLE",
            )
        rec = self._smart_repo.upsert_ha_safety_acknowledgement(
            alert_key=target.alert_key,
            entity_id=target.entity_id,
            alert_code=target.alert_code,
            severity=target.severity,
            status="ACKNOWLEDGED",
            actor_id=actor_id,
            actor_role=actor_role,
            note=note,
        )
        self.refresh_workflow_caches()
        self._publish_status()
        return HomeAssistantSafetyAlert(
            alert_key=target.alert_key,
            entity_id=target.entity_id,
            friendly_name=target.friendly_name,
            room=target.room,
            alert_code=target.alert_code,
            severity=target.severity,
            state_label=target.state_label,
            detail=target.detail,
            recommended_action=target.recommended_action,
            bypass_dedup=target.bypass_dedup,
            status="ACKNOWLEDGED",
            acknowledged_by=rec.acknowledged_by,
            acknowledged_at_utc=rec.acknowledged_at_utc,
            last_updated_utc=target.last_updated_utc,
        )

    async def execute_lock_action(
        self,
        *,
        entity_id: str,
        action: Literal["lock", "unlock"],
        actor_id: str,
        actor_role: Role,
        confirm_sensitive: bool = False,
        initiated_by_ai: bool = False,
    ) -> tuple[HomeAssistantLockDevice, str]:
        """Execute parent-authorized SwitchBot Lock Ultra action with state verification."""
        clean_id = entity_id.strip()
        if initiated_by_ai:
            await self._log_control_event(
                entity_id=clean_id,
                event_type="HA_AI_LOCK_BLOCKED",
                source="AI_INTERPRETATION",
                summary=f"Blocked AI-initiated lock.{action} on {clean_id}.",
                details={"action": action},
                outcome="DENIED",
                actor_id=actor_id,
                actor_role=actor_role,
                audit_action="HA_LOCK_CONTROL_DENIED",
            )
            raise HomeAssistantClientError(
                "AI/LLM is strictly prohibited from locking or unlocking doors.",
                error_code="HA_AI_LOCK_PROHIBITED",
            )
        if action == "unlock" and not confirm_sensitive:
            raise HomeAssistantClientError(
                "Explicit confirmation is required before unlocking the front door.",
                error_code="HA_CONFIRMATION_REQUIRED",
            )
        if clean_id in self._lock_in_flight:
            raise HomeAssistantClientError(
                f"A lock command for '{clean_id}' is already in progress.",
                error_code="HA_LOCK_COMMAND_IN_FLIGHT",
            )

        self._lock_in_flight.add(clean_id)
        expected_state = "locked" if action == "lock" else "unlocked"
        try:
            refreshed = await self._authorize_and_execute(
                expected_domain="lock",
                entity_id=clean_id,
                action_label=action,
                actor_id=actor_id,
                actor_role=actor_role,
                initiated_by_ai=False,
                audit_prefix="HA_LOCK_CONTROL",
                details={"confirm_sensitive": confirm_sensitive},
                call_fn=lambda: self._client.call_lock_service(
                    entity_id=clean_id,
                    action=action,
                ),
            )
            verified_state = refreshed.state.strip().lower()
            if verified_state in {"locking", "unlocking"}:
                for _ in range(2):
                    await self._sleep_fn(0.6)
                    with contextlib.suppress(HomeAssistantClientError):
                        polled = await self._client.get_entity_state(clean_id)
                        self._entities_by_id[polled.entity_id] = _to_discovered_entity(polled)
                        verified_state = polled.state.strip().lower()
                        if verified_state in {"locked", "unlocked"}:
                            break
            if verified_state == expected_state:
                stage = "STATE_VERIFIED"
                verified_ok = True
                detail = f"Verified '{clean_id}' state is '{verified_state}'."
            elif verified_state in {"locking", "unlocking"}:
                stage = "STATE_CHANGED"
                verified_ok = False
                detail = (
                    f"Command '{action}' accepted; lock currently transitioning "
                    f"('{verified_state}')."
                )
            else:
                stage = "VERIFICATION_FAILED"
                verified_ok = False
                detail = (
                    f"Expected '{expected_state}' after lock.{action}, "
                    f"but Home Assistant reported '{verified_state}'."
                )

            self._record_verification_execution(
                rule_id=None,
                trigger_source="PARENT_MANUAL_LOCK_CONTROL",
                target_entity_id=clean_id,
                action_domain="lock",
                action_name=action,
                params={"confirm_sensitive": confirm_sensitive},
                verification_stage=stage,
                verified=verified_ok,
                detail=detail,
                actor_id=actor_id,
            )
            self._publish_status()
            snap = self.get_snapshot()
            lock_view = next((lk for lk in snap.locks if lk.entity_id == clean_id), None)
            if lock_view is None:
                raise HomeAssistantClientError(
                    f"Lock entity '{clean_id}' missing after command.",
                    error_code="HA_ENTITY_NOT_FOUND",
                )
            return lock_view, stage
        finally:
            self._lock_in_flight.discard(clean_id)
