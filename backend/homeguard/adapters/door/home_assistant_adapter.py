"""Home Assistant DoorAdapterPort implementation for SwitchBot Lock Ultra & door contact."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from homeguard.adapters.door.cooldown import (
    DEFAULT_REENTRY_COOLDOWN_SEC,
    ActiveSessionCooldownFilter,
)
from homeguard.adapters.door.debouncer import DEFAULT_DEBOUNCE_MS, ContactDebouncer
from homeguard.adapters.door.deduplicator import DoorEventDeduplicator
from homeguard.adapters.door.health import AdapterHeartbeatWatchdog
from homeguard.adapters.door.models import (
    AdapterHealthReport,
    AdapterHealthState,
    DoorConditioningDecision,
    DoorEvent,
    DoorEventType,
    DoorNormalizationError,
    DoorPhysicalState,
)
from homeguard.adapters.door.normalizer import normalize_raw_door_payload
from homeguard.adapters.door.pipeline import (
    DoorEventConditioningPipeline,
    DoorPersistencePort,
)
from homeguard.adapters.door.ports import DoorEventHandler
from homeguard.adapters.door.reconnect import ExponentialBackoffReconnectController
from homeguard.adapters.door.switchbot_simulator import (
    SIMULATED_SWITCHBOT_SOURCE,
    SwitchBotLockState,
)
from homeguard.adapters.home_assistant.home_assistant_client import (
    DiscoveredSwitchBotEntities,
    HomeAssistantAuthError,
    HomeAssistantClientError,
    HomeAssistantConnectionError,
    HomeAssistantEntityNotFoundError,
    HomeAssistantEntityState,
    HomeAssistantLocalClient,
    HomeAssistantStateChangedEvent,
)
from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import HomeAssistantSettings
from homeguard.gateway.policy import EgressBlockedError, IntegrationGateway

logger = logging.getLogger("homeguard.adapters.door.home_assistant")

_VALID_HA_LOCK_STATES: frozenset[str] = frozenset(
    {"locked", "unlocked", "locking", "unlocking", "unavailable", "unknown"}
)
_VALID_HA_BINARY_STATES: frozenset[str] = frozenset({"on", "off", "unavailable", "unknown"})


@dataclass(frozen=True, slots=True)
class DoorDeviceTelemetry:
    """Normalized front-door lock and contact status snapshot for API and UI."""

    adapter_id: str
    adapter_type: str
    entity_id: str | None
    door_entity_id: str | None
    device_name: str
    connection_status: str
    health_state: AdapterHealthState
    lock_state: str
    door_state: DoorPhysicalState
    battery_level: int | None
    source: str
    raw_source: str
    last_event_utc: str | None
    last_heartbeat_utc: str | None
    last_error_code: str | None
    last_error_detail: str | None
    reconnect_attempts: int
    stale: bool
    monitoring_only: bool


StatusCallback = Callable[[DoorDeviceTelemetry], Awaitable[None] | None]


def classify_event_source(
    raw_source: str | None,
    attributes: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Return ``(normalized_ui_source, raw_source_tag)`` without conflating simulated/physical."""
    attrs = attributes or {}
    raw = (raw_source or str(attrs.get("source") or "")).strip()
    upper = raw.upper()
    sim_flag = (
        str(attrs.get("simulated") or "").strip().lower() == "true"
        or attrs.get("simulated") is True
    )
    if sim_flag or "SIMULATED" in upper or upper == "SIMULATOR":
        return "SIMULATED", (raw or SIMULATED_SWITCHBOT_SOURCE)
    if raw and upper != "UNKNOWN":
        return "PHYSICAL", raw
    return "UNKNOWN", "UNKNOWN"


class HomeAssistantDoorAdapter:
    """DoorAdapterPort bridging local Home Assistant REST/WebSocket to HOMEGUARD."""

    def __init__(
        self,
        *,
        settings: HomeAssistantSettings,
        gateway: IntegrationGateway,
        client: HomeAssistantLocalClient | None = None,
        repository: DoorPersistencePort | None = None,
        adapter_id: str = "home-assistant-door-1",
        door_id: str = "front_door",
        debounce_ms: int = DEFAULT_DEBOUNCE_MS,
        cooldown_seconds: float = DEFAULT_REENTRY_COOLDOWN_SEC,
        heartbeat_timeout_seconds: float | None = None,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._settings = settings
        self._gateway = gateway
        self._client = client or HomeAssistantLocalClient(
            settings=settings,
            gateway=gateway,
            utc_now_fn=utc_now_fn,
        )
        self._repository = repository
        self._adapter_id = adapter_id
        self._default_door_id = door_id
        self._utc_now_fn = utc_now_fn

        timeout_sec = (
            float(heartbeat_timeout_seconds)
            if heartbeat_timeout_seconds is not None
            else float(settings.stale_event_timeout_sec)
        )
        self._deduplicator = DoorEventDeduplicator()
        self._debouncer = ContactDebouncer(debounce_ms)
        self._cooldown = ActiveSessionCooldownFilter(cooldown_seconds)
        self._pipeline = DoorEventConditioningPipeline(
            deduplicator=self._deduplicator,
            debouncer=self._debouncer,
            cooldown=self._cooldown,
            repository=repository,
        )
        self._watchdog = AdapterHeartbeatWatchdog(
            adapter_id,
            heartbeat_timeout_seconds=timeout_sec,
            utc_now_fn=utc_now_fn,
        )
        self._reconnect = ExponentialBackoffReconnectController(
            max_attempts=1_000_000,
            initial_delay_seconds=settings.ws_reconnect_base_delay_sec,
            max_delay_seconds=settings.ws_reconnect_max_delay_sec,
        )

        self._started = False
        self._connected = False
        self._reconnecting = False
        self._stop_event = asyncio.Event()
        self._ws_task: asyncio.Task[None] | None = None
        self._status_callbacks: list[StatusCallback] = []
        self._sequence_no = 0

        self._lock_entity_id: str | None = settings.lock_entity_id
        self._door_entity_id: str | None = settings.door_entity_id
        self._battery_entity_id: str | None = settings.battery_entity_id
        self._availability_entity_id: str | None = settings.availability_entity_id

        self._device_name = "SwitchBot Lock Ultra"
        self._lock_state = SwitchBotLockState.UNAVAILABLE.value
        self._door_state = DoorPhysicalState.UNKNOWN
        self._battery_level: int | None = None
        self._source_ui = "UNKNOWN"
        self._raw_source = "UNKNOWN"
        self._last_event_dt: datetime | None = None
        self._last_entity_event_dt: dict[str, datetime] = {}
        self._last_error_code: str | None = None
        self._last_error_detail: str | None = None
        self._stale = False
        self._availability_hint: str | None = None

    @property
    def adapter_id(self) -> str:
        return self._adapter_id

    @property
    def default_door_id(self) -> str:
        return self._default_door_id

    @property
    def pipeline(self) -> DoorEventConditioningPipeline:
        return self._pipeline

    @property
    def cooldown(self) -> ActiveSessionCooldownFilter:
        return self._cooldown

    @property
    def client(self) -> HomeAssistantLocalClient:
        return self._client

    def subscribe_events(self, handler: DoorEventHandler) -> Callable[[], None]:
        self._pipeline.subscribe(handler)
        return lambda: self._pipeline.unsubscribe(handler)

    def subscribe_status(self, callback: StatusCallback) -> Callable[[], None]:
        if callback not in self._status_callbacks:
            self._status_callbacks.append(callback)
        return lambda: (
            self._status_callbacks.remove(callback)
            if callback in self._status_callbacks
            else None
        )

    async def _notify_status(self) -> None:
        snapshot = self.get_device_status()
        for cb in list(self._status_callbacks):
            with contextlib.suppress(Exception):
                res = cb(snapshot)
                if res is not None:
                    await res

    def _persist_adapter_health(self, health_state: AdapterHealthState) -> None:
        if self._repository is None:
            return
        with contextlib.suppress(Exception):
            upsert = getattr(self._repository, "upsert_adapter", None)
            if callable(upsert):
                upsert(
                    self._adapter_id,
                    "home_assistant",
                    self._default_door_id,
                    config={
                        "lock_entity_id": self._lock_entity_id,
                        "door_entity_id": self._door_entity_id,
                        "monitoring_only": self._settings.lock_monitoring_only,
                    },
                    health_status=health_state,
                    last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
                )

    async def start(self) -> None:
        """Initialize Home Assistant entities, sync initial state, and start WS loop."""
        if self._started:
            return
        self._started = True
        self._stop_event.clear()
        self._watchdog.mark_started()

        try:
            self._client.validate_configured()
        except (HomeAssistantClientError, EgressBlockedError) as exc:
            self._connected = False
            self._reconnecting = False
            self._lock_state = "UNKNOWN"
            self._last_error_code = getattr(exc, "error_code", "HA_CONFIG_INVALID")
            self._last_error_detail = str(exc)
            self._persist_adapter_health(AdapterHealthState.OFFLINE)
            log_diagnostic(
                logger,
                logging.WARNING,
                "door_adapter_offline",
                fields={"outcome": "degraded", "error_code": self._last_error_code},
            )
            await self._notify_status()
            return

        await self.synchronize_initial_state()
        self._ws_task = asyncio.create_task(
            self._ws_reconnect_loop(),
            name=f"ha-door-ws-{self._adapter_id}",
        )

    async def synchronize_initial_state(self) -> bool:
        """Discover entities and synchronize initial lock, door, and battery states via REST."""
        try:
            discovered: DiscoveredSwitchBotEntities = (
                await self._client.discover_switchbot_entities()
            )
        except HomeAssistantAuthError as exc:
            self._connected = False
            self._reconnecting = False
            self._lock_state = "UNKNOWN"
            self._last_error_code = exc.error_code
            self._last_error_detail = str(exc)
            self._persist_adapter_health(AdapterHealthState.OFFLINE)
            await self._notify_status()
            return False
        except HomeAssistantEntityNotFoundError as exc:
            self._connected = True
            self._reconnecting = False
            self._lock_state = SwitchBotLockState.UNAVAILABLE.value
            self._last_error_code = exc.error_code
            self._last_error_detail = str(exc)
            self._persist_adapter_health(AdapterHealthState.DEGRADED)
            await self._notify_status()
            return False
        except (HomeAssistantConnectionError, HomeAssistantClientError, EgressBlockedError) as exc:
            self._connected = False
            self._lock_state = "RECONNECTING" if self._reconnecting else "UNKNOWN"
            self._last_error_code = getattr(exc, "error_code", "HA_UNREACHABLE")
            self._last_error_detail = str(exc)
            self._persist_adapter_health(AdapterHealthState.OFFLINE)
            await self._notify_status()
            return False

        self._apply_discovered_entities(discovered)
        if discovered.lock_entity is None:
            self._connected = True
            self._reconnecting = False
            self._lock_state = SwitchBotLockState.UNAVAILABLE.value
            self._last_error_code = "HA_LOCK_ENTITY_MISSING"
            self._last_error_detail = "No lock entity discovered in Home Assistant."
            self._persist_adapter_health(AdapterHealthState.DEGRADED)
            await self._notify_status()
            return False

        self._connected = True
        self._reconnecting = False
        self._watchdog.record_heartbeat(self._utc_now_fn())
        self._reconnect.reset()
        self._last_error_code = None
        self._last_error_detail = None
        self._persist_adapter_health(
            AdapterHealthState.DEGRADED
            if self._lock_state == SwitchBotLockState.UNAVAILABLE.value
            else AdapterHealthState.HEALTHY
        )
        await self._notify_status()
        return True

    def _apply_discovered_entities(self, discovered: DiscoveredSwitchBotEntities) -> None:
        if discovered.availability_entity is not None:
            self._availability_entity_id = discovered.availability_entity.entity_id
            self._availability_hint = discovered.availability_entity.state.strip().lower()

        if discovered.lock_entity is not None:
            self._apply_lock_entity_state(discovered.lock_entity, from_discovery=True)
        if discovered.door_entity is not None:
            self._door_entity_id = discovered.door_entity.entity_id
            self._apply_door_entity_state(discovered.door_entity)
        if discovered.battery_entity is not None:
            self._battery_entity_id = discovered.battery_entity.entity_id
            self._apply_battery_entity_state(discovered.battery_entity)

    def _apply_lock_entity_state(
        self,
        entity: HomeAssistantEntityState,
        *,
        from_discovery: bool = False,
    ) -> None:
        self._lock_entity_id = entity.entity_id
        if entity.friendly_name:
            self._device_name = entity.friendly_name
        src_ui, raw_src = classify_event_source(entity.source_tag, entity.attributes)
        if src_ui != "UNKNOWN":
            self._source_ui = src_ui
            self._raw_source = raw_src
        if entity.battery_level is not None:
            self._battery_level = entity.battery_level

        hint = str(
            entity.attributes.get("availability_state") or self._availability_hint or ""
        ).lower()
        lowered = entity.state.strip().lower()
        if lowered == "locked":
            self._lock_state = SwitchBotLockState.LOCKED.value
        elif lowered == "unlocked":
            self._lock_state = SwitchBotLockState.UNLOCKED.value
        elif lowered in {"locking", "unlocking"}:
            self._lock_state = lowered.upper()
        elif lowered == "unavailable":
            self._lock_state = (
                SwitchBotLockState.RECONNECTING.value
                if hint == "reconnecting"
                else SwitchBotLockState.UNAVAILABLE.value
            )
        else:
            self._lock_state = "UNKNOWN"

        ts = entity.last_updated_utc or entity.last_changed_utc
        if ts is not None:
            self._last_event_dt = ts
            if from_discovery:
                self._last_entity_event_dt[entity.entity_id] = ts
                age = (self._utc_now_fn().astimezone(UTC) - ts.astimezone(UTC)).total_seconds()
                self._stale = age > self._settings.stale_event_timeout_sec

    def _apply_door_entity_state(self, entity: HomeAssistantEntityState) -> None:
        lowered = entity.state.strip().lower()
        if lowered == "on":
            self._door_state = DoorPhysicalState.OPEN
        elif lowered == "off":
            self._door_state = DoorPhysicalState.CLOSED
        else:
            self._door_state = DoorPhysicalState.UNKNOWN

    def _apply_battery_entity_state(self, entity: HomeAssistantEntityState) -> None:
        with contextlib.suppress(ValueError):
            val = int(round(float(entity.state)))
            self._battery_level = max(0, min(100, val))

    async def _ws_reconnect_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                async for event in self._client.subscribe_state_changed(
                    on_connected=self._on_ws_connected,
                    on_heartbeat=self._on_ws_heartbeat,
                ):
                    if self._stop_event.is_set():
                        return
                    await self.process_ha_event(event)
                # Stream ended cleanly; only loop if stop wasn't requested.
                if self._stop_event.is_set():
                    return
                raise HomeAssistantConnectionError("Home Assistant WebSocket stream closed.")
            except asyncio.CancelledError:
                raise
            except HomeAssistantAuthError as exc:
                self._connected = False
                self._reconnecting = False
                self._lock_state = "UNKNOWN"
                self._last_error_code = exc.error_code
                self._last_error_detail = str(exc)
                self._persist_adapter_health(AdapterHealthState.OFFLINE)
                log_diagnostic(
                    logger,
                    logging.ERROR,
                    "door_adapter_offline",
                    fields={"outcome": "failed", "error_code": exc.error_code},
                )
                await self._notify_status()
                return
            except Exception as exc:
                if self._stop_event.is_set():
                    return
                self._connected = False
                self._reconnecting = True
                if self._lock_state in (
                    SwitchBotLockState.LOCKED.value,
                    SwitchBotLockState.UNLOCKED.value,
                ):
                    self._lock_state = SwitchBotLockState.RECONNECTING.value
                self._last_error_code = getattr(exc, "error_code", "HA_WS_DISCONNECTED")
                self._last_error_detail = str(exc)
                self._persist_adapter_health(AdapterHealthState.OFFLINE)
                await self._notify_status()
                delay = self._reconnect.next_delay_seconds()
                log_diagnostic(
                    logger,
                    logging.WARNING,
                    "door_adapter_offline",
                    fields={
                        "outcome": "degraded",
                        "error_code": self._last_error_code,
                    },
                )
                await asyncio.sleep(delay)
                if await self.synchronize_initial_state():
                    log_diagnostic(
                        logger,
                        logging.INFO,
                        "door_adapter_reconnected",
                        fields={"outcome": "recovered"},
                    )

    def _on_ws_connected(self) -> None:
        self._connected = True
        self._reconnecting = False
        self._reconnect.reset()
        self._last_error_code = None
        self._last_error_detail = None

    def _on_ws_heartbeat(self, ts: datetime) -> None:
        self._watchdog.record_heartbeat(ts)
        self._stale = False
        self._persist_adapter_health(AdapterHealthState.HEALTHY)

    async def process_ha_event(
        self,
        event: HomeAssistantStateChangedEvent,
        *,
        now_ms: float | None = None,
    ) -> DoorConditioningDecision | None:
        """Validate, normalize, and route a Home Assistant ``state_changed`` event."""
        now_utc = self._utc_now_fn().astimezone(UTC)
        new_state = event.new_state
        if new_state is None:
            return None

        relevant_ids = {
            x
            for x in (
                self._lock_entity_id,
                self._door_entity_id,
                self._battery_entity_id,
                self._availability_entity_id,
            )
            if x
        }
        if relevant_ids and event.entity_id not in relevant_ids:
            return None

        event_ts = (new_state.last_updated_utc or event.time_fired_utc).astimezone(UTC)
        age_sec = (now_utc - event_ts).total_seconds()
        prev_entity_ts = self._last_entity_event_dt.get(event.entity_id)
        if age_sec > self._settings.stale_event_timeout_sec or (
            prev_entity_ts is not None and event_ts < prev_entity_ts
        ):
            self._stale = True
            self._last_error_code = "STALE_EVENT"
            self._last_error_detail = (
                f"Rejected stale Home Assistant event for {event.entity_id} "
                f"(age={round(age_sec, 1)}s)."
            )
            log_diagnostic(
                logger,
                logging.WARNING,
                "door_event_processed",
                fields={"outcome": "rejected", "error_code": "STALE_EVENT"},
            )
            await self._notify_status()
            return None

        if event.entity_id == self._availability_entity_id:
            self._last_entity_event_dt[event.entity_id] = event_ts
            self._availability_hint = new_state.state.strip().lower()
            if self._availability_hint == "reconnecting":
                self._lock_state = SwitchBotLockState.RECONNECTING.value
            elif self._availability_hint == "unavailable":
                self._lock_state = SwitchBotLockState.UNAVAILABLE.value
            await self._notify_status()
            return None

        if event.entity_id == self._battery_entity_id:
            self._last_entity_event_dt[event.entity_id] = event_ts
            self._apply_battery_entity_state(new_state)
            await self._notify_status()
            return None

        self._watchdog.record_heartbeat(now_utc)
        self._stale = False

        if event.entity_id == self._lock_entity_id:
            lowered = new_state.state.strip().lower()
            if lowered not in _VALID_HA_LOCK_STATES:
                self._last_error_code = "INVALID_HA_PAYLOAD"
                self._last_error_detail = (
                    f"Rejected invalid lock state {new_state.state!r} from {event.entity_id}."
                )
                log_diagnostic(
                    logger,
                    logging.WARNING,
                    "door_event_processed",
                    fields={"outcome": "rejected", "error_code": "INVALID_HA_PAYLOAD"},
                )
                await self._notify_status()
                return None

            self._last_entity_event_dt[event.entity_id] = event_ts
            self._apply_lock_entity_state(new_state)
            if lowered in {"unavailable", "unknown"}:
                self._last_error_code = "HA_ENTITY_UNAVAILABLE"
                self._last_error_detail = f"Lock entity {event.entity_id} is {lowered}."
                self._persist_adapter_health(AdapterHealthState.DEGRADED)
                await self._notify_status()
                return None

            self._last_error_code = None
            self._last_error_detail = None
            decision = await self._emit_canonical_event(
                event_type=DoorEventType.LOCK_CHANGED,
                door_state=self._door_state,
                external_event_id=event.event_id,
                occurred_at_utc=event_ts,
                now_ms=now_ms,
            )
            self._persist_adapter_health(AdapterHealthState.HEALTHY)
            await self._notify_status()
            return decision

        if event.entity_id == self._door_entity_id:
            lowered = new_state.state.strip().lower()
            if lowered not in _VALID_HA_BINARY_STATES:
                self._last_error_code = "INVALID_HA_PAYLOAD"
                self._last_error_detail = (
                    f"Rejected invalid door contact state {new_state.state!r} "
                    f"from {event.entity_id}."
                )
                await self._notify_status()
                return None

            self._last_entity_event_dt[event.entity_id] = event_ts
            self._apply_door_entity_state(new_state)
            if lowered in {"unavailable", "unknown"}:
                self._last_error_code = "HA_ENTITY_UNAVAILABLE"
                self._last_error_detail = f"Door sensor {event.entity_id} is {lowered}."
                await self._notify_status()
                return None

            event_type = (
                DoorEventType.DOOR_OPENED if lowered == "on" else DoorEventType.DOOR_CLOSED
            )
            self._last_error_code = None
            self._last_error_detail = None
            decision = await self._emit_canonical_event(
                event_type=event_type,
                door_state=self._door_state,
                external_event_id=event.event_id,
                occurred_at_utc=event_ts,
                now_ms=now_ms,
            )
            self._persist_adapter_health(AdapterHealthState.HEALTHY)
            await self._notify_status()
            return decision

        return None

    async def _emit_canonical_event(
        self,
        *,
        event_type: DoorEventType,
        door_state: DoorPhysicalState,
        external_event_id: str,
        occurred_at_utc: datetime,
        now_ms: float | None = None,
    ) -> DoorConditioningDecision:
        self._sequence_no += 1
        try:
            canonical: DoorEvent = normalize_raw_door_payload(
                {
                    "event_id": f"ha-{self._sequence_no}-{external_event_id[:24]}",
                    "external_event_id": external_event_id,
                    "door_id": self._default_door_id,
                    "event_type": event_type.value,
                    "door_state": door_state.value,
                    "sequence_no": self._sequence_no,
                    "occurred_at_utc": occurred_at_utc,
                    "source_adapter": self._adapter_id,
                    "health_state": AdapterHealthState.HEALTHY.value,
                },
                default_adapter_id=self._adapter_id,
                reject_credentials=True,
            )
        except DoorNormalizationError:
            self._last_error_code = "INVALID_HA_PAYLOAD"
            raise
        return await self._pipeline.process_event(canonical, now_ms=now_ms)

    async def stop(self) -> None:
        """Stop WebSocket monitor task and close Home Assistant client cleanly."""
        self._stop_event.set()
        self._started = False
        self._connected = False
        self._reconnecting = False
        await self._client.close()
        if self._ws_task is not None and not self._ws_task.done():
            self._ws_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._ws_task
            self._ws_task = None
        await self._watchdog.stop_background()
        self._persist_adapter_health(AdapterHealthState.STOPPED)
        await self._notify_status()

    async def get_door_state(self, door_id: str) -> DoorPhysicalState:
        """Return latest physical door contact state (never inferred from lock state)."""
        if door_id != self._default_door_id:
            return DoorPhysicalState.UNKNOWN
        if not self._connected:
            return DoorPhysicalState.UNKNOWN
        return self._door_state

    async def health_check(self) -> AdapterHealthReport:
        """Evaluate connection, heartbeat freshness, and entity availability."""
        if not self._started:
            return AdapterHealthReport(
                adapter_id=self._adapter_id,
                adapter_type="home_assistant",
                health_state=AdapterHealthState.STOPPED,
                connected=False,
                last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
                heartbeat_age_seconds=None,
                reconnect_attempts=self._reconnect.attempts,
                last_error_code=self._last_error_code,
                checked_at_utc=self._utc_now_fn(),
            )

        if self._watchdog.evaluate():
            self._stale = True
            self._last_error_code = self._last_error_code or "DOOR_ADAPTER_OFFLINE"
            self._persist_adapter_health(AdapterHealthState.OFFLINE)

        if self._last_event_dt is not None:
            age = (
                self._utc_now_fn().astimezone(UTC) - self._last_event_dt.astimezone(UTC)
            ).total_seconds()
            if age > self._settings.stale_event_timeout_sec:
                self._stale = True

        if not self._connected:
            health_state = AdapterHealthState.OFFLINE
        elif self._lock_state in (
            SwitchBotLockState.UNAVAILABLE.value,
            SwitchBotLockState.RECONNECTING.value,
            "UNKNOWN",
        ) or self._stale:
            health_state = AdapterHealthState.DEGRADED
        else:
            health_state = self._watchdog.health_state

        return AdapterHealthReport(
            adapter_id=self._adapter_id,
            adapter_type="home_assistant",
            health_state=health_state,
            connected=self._connected,
            last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
            heartbeat_age_seconds=self._watchdog.heartbeat_age_seconds(),
            reconnect_attempts=self._reconnect.attempts,
            last_error_code=self._last_error_code,
            checked_at_utc=self._utc_now_fn(),
        )

    def get_device_status(self) -> DoorDeviceTelemetry:
        """Return structured SwitchBot / Home Assistant door device snapshot for API/UI."""
        if self._connected:
            if self._lock_state == SwitchBotLockState.UNAVAILABLE.value:
                conn_status = "unavailable"
            elif self._lock_state == SwitchBotLockState.RECONNECTING.value:
                conn_status = "reconnecting"
            elif self._stale:
                conn_status = "stale"
            elif self._lock_state == "UNKNOWN":
                conn_status = "unknown"
            else:
                conn_status = "connected"
        elif self._reconnecting:
            conn_status = "reconnecting"
        elif self._started:
            conn_status = "disconnected"
        else:
            conn_status = "disconnected"

        if not self._connected:
            health_state = AdapterHealthState.OFFLINE
        elif conn_status in {"unavailable", "reconnecting", "stale", "unknown"}:
            health_state = AdapterHealthState.DEGRADED
        else:
            health_state = AdapterHealthState.HEALTHY

        return DoorDeviceTelemetry(
            adapter_id=self._adapter_id,
            adapter_type="home_assistant",
            entity_id=self._lock_entity_id,
            door_entity_id=self._door_entity_id,
            device_name=self._device_name,
            connection_status=conn_status,
            health_state=health_state,
            lock_state=self._lock_state,
            door_state=self._door_state,
            battery_level=self._battery_level,
            source=self._source_ui,
            raw_source=self._raw_source,
            last_event_utc=self._last_event_dt.isoformat() if self._last_event_dt else None,
            last_heartbeat_utc=(
                self._watchdog.last_heartbeat_utc.isoformat()
                if self._watchdog.last_heartbeat_utc
                else None
            ),
            last_error_code=self._last_error_code,
            last_error_detail=self._last_error_detail,
            reconnect_attempts=self._reconnect.attempts,
            stale=self._stale,
            monitoring_only=self._settings.lock_monitoring_only,
        )


async def resolve_door_device_telemetry(app_state: Any) -> dict[str, Any] | None:
    """Build unified front-door lock/sensor telemetry from the active DoorAdapterPort."""
    door_adapter = getattr(app_state, "door_adapter", None)
    if door_adapter is None:
        return None

    if isinstance(door_adapter, HomeAssistantDoorAdapter):
        tel = door_adapter.get_device_status()
        return {
            "adapter_id": tel.adapter_id,
            "adapter_type": tel.adapter_type,
            "entity_id": tel.entity_id,
            "door_entity_id": tel.door_entity_id,
            "device_name": tel.device_name,
            "connection_status": tel.connection_status,
            "health_state": tel.health_state.value,
            "lock_state": tel.lock_state,
            "door_state": tel.door_state.value,
            "battery_level": tel.battery_level,
            "source": tel.source,
            "raw_source": tel.raw_source,
            "last_event_utc": tel.last_event_utc,
            "last_heartbeat_utc": tel.last_heartbeat_utc,
            "last_error_code": tel.last_error_code,
            "last_error_detail": tel.last_error_detail,
            "reconnect_attempts": tel.reconnect_attempts,
            "stale": tel.stale,
            "monitoring_only": tel.monitoring_only,
        }

    default_door_id = str(getattr(door_adapter, "default_door_id", "front_door"))
    adapter_id = str(getattr(door_adapter, "adapter_id", "door-adapter"))
    try:
        health = await door_adapter.health_check()
        door_state = await door_adapter.get_door_state(default_door_id)
    except Exception:
        return {
            "adapter_id": adapter_id,
            "adapter_type": "unknown",
            "entity_id": None,
            "door_entity_id": None,
            "device_name": "Front Door Adapter",
            "connection_status": "disconnected",
            "health_state": AdapterHealthState.OFFLINE.value,
            "lock_state": "UNKNOWN",
            "door_state": DoorPhysicalState.UNKNOWN.value,
            "battery_level": None,
            "source": "UNKNOWN",
            "raw_source": "UNKNOWN",
            "last_event_utc": None,
            "last_heartbeat_utc": None,
            "last_error_code": "DOOR_ADAPTER_ERROR",
            "last_error_detail": "Could not inspect door adapter health.",
            "reconnect_attempts": 0,
            "stale": True,
            "monitoring_only": True,
        }

    is_sim = health.adapter_type == "simulator" or adapter_id.startswith("simulator")
    if health.connected:
        conn_status = (
            "stale"
            if health.health_state in {AdapterHealthState.OFFLINE, AdapterHealthState.DEGRADED}
            else "connected"
        )
    elif health.last_error_code == "CLIENT_API_PENDING":
        conn_status = "unavailable"
    else:
        conn_status = "disconnected"

    return {
        "adapter_id": health.adapter_id,
        "adapter_type": health.adapter_type,
        "entity_id": None,
        "door_entity_id": default_door_id,
        "device_name": "Front Door Simulator" if is_sim else "Smart Door Bridge (Pending Hardware)",
        "connection_status": conn_status,
        "health_state": health.health_state.value,
        "lock_state": "UNKNOWN" if is_sim else "UNAVAILABLE",
        "door_state": door_state.value,
        "battery_level": None,
        "source": "SIMULATED" if is_sim else "UNKNOWN",
        "raw_source": "SIMULATOR" if is_sim else "DEFERRED_CLIENT",
        "last_event_utc": (
            health.last_heartbeat_utc.isoformat() if health.last_heartbeat_utc else None
        ),
        "last_heartbeat_utc": (
            health.last_heartbeat_utc.isoformat() if health.last_heartbeat_utc else None
        ),
        "last_error_code": health.last_error_code,
        "last_error_detail": None,
        "reconnect_attempts": health.reconnect_attempts,
        "stale": health.health_state in {AdapterHealthState.OFFLINE, AdapterHealthState.DEGRADED},
        "monitoring_only": True,
    }
