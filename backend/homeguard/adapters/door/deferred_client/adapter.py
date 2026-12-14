"""Vendor-agnostic DeferredClientDoorAdapter implementing DoorAdapterPort safely."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from datetime import UTC, datetime

from homeguard.adapters.door.cooldown import ActiveSessionCooldownFilter
from homeguard.adapters.door.debouncer import ContactDebouncer
from homeguard.adapters.door.deduplicator import DoorEventDeduplicator
from homeguard.adapters.door.deferred_client.models import (
    DeferredAdapterConfig,
    RawVendorDoorEvent,
    VendorClientError,
    VendorDiscoveredDevice,
)
from homeguard.adapters.door.deferred_client.ports import (
    VendorAuthProviderPort,
    VendorPayloadMapperPort,
    VendorTransportPort,
)
from homeguard.adapters.door.health import AdapterHeartbeatWatchdog
from homeguard.adapters.door.models import (
    AdapterHealthReport,
    AdapterHealthState,
    DoorEvent,
    DoorEventType,
    DoorPhysicalState,
)
from homeguard.adapters.door.normalizer import normalize_raw_door_payload
from homeguard.adapters.door.pipeline import (
    DoorEventConditioningPipeline,
    DoorPersistencePort,
)
from homeguard.adapters.door.ports import DoorEventHandler
from homeguard.adapters.door.reconnect import ExponentialBackoffReconnectController
from homeguard.config.logging import log_diagnostic

logger = logging.getLogger(__name__)


class CanonicalVendorPayloadMapper:
    """Default mapper delegating vendor strings through normalize_raw_door_payload."""

    _STATE_MAP: dict[str, DoorPhysicalState] = {
        "open": DoorPhysicalState.OPEN,
        "opened": DoorPhysicalState.OPEN,
        "closed": DoorPhysicalState.CLOSED,
        "close": DoorPhysicalState.CLOSED,
    }

    def map_physical_state(self, raw_state: str) -> DoorPhysicalState:
        return self._STATE_MAP.get(raw_state.strip().lower(), DoorPhysicalState.UNKNOWN)

    def to_door_event(
        self,
        raw_event: RawVendorDoorEvent,
        *,
        adapter_id: str,
        door_id: str,
        health_state: AdapterHealthState,
    ) -> DoorEvent:
        payload: dict[str, object] = {
            "event_id": raw_event.vendor_event_id,
            "external_event_id": raw_event.vendor_event_id,
            "door_id": door_id,
            "event_type": raw_event.raw_event_name,
            "door_state": raw_event.raw_state_value or DoorPhysicalState.UNKNOWN.value,
            "sequence_no": raw_event.sequence_no,
            "occurred_at_utc": raw_event.observed_at_utc,
            "source_adapter": adapter_id,
            "health_state": health_state.value,
        }
        return normalize_raw_door_payload(
            payload,
            default_adapter_id=adapter_id,
            reject_credentials=True,
        )


class DeferredClientDoorAdapter:
    """API-ready DoorAdapterPort wrapper waiting on finalized client vendor specification.

    Behavior when unconfigured (`transport is None` or `auth_provider is None`):
    - Performs zero network/hardware calls and never fabricates telemetry.
    - Reports `AdapterHealthState.OFFLINE` (`CLIENT_API_PENDING`).
    - Returns `DoorPhysicalState.UNKNOWN` from `get_door_state()`.
    """

    def __init__(
        self,
        *,
        config: DeferredAdapterConfig | None = None,
        transport: VendorTransportPort | None = None,
        auth_provider: VendorAuthProviderPort | None = None,
        mapper: VendorPayloadMapperPort | None = None,
        repository: DoorPersistencePort | None = None,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._config = config or DeferredAdapterConfig()
        self._transport = transport
        self._auth = auth_provider
        self._mapper: VendorPayloadMapperPort = mapper or CanonicalVendorPayloadMapper()
        self._repository = repository
        self._utc_now_fn = utc_now_fn

        self._deduplicator = DoorEventDeduplicator()
        self._debouncer = ContactDebouncer(self._config.debounce_ms)
        self._cooldown = ActiveSessionCooldownFilter(self._config.cooldown_seconds)
        self._pipeline = DoorEventConditioningPipeline(
            deduplicator=self._deduplicator,
            debouncer=self._debouncer,
            cooldown=self._cooldown,
            repository=repository,
        )
        self._watchdog = AdapterHeartbeatWatchdog(
            self._config.adapter_id,
            heartbeat_timeout_seconds=self._config.heartbeat_timeout_seconds,
            utc_now_fn=utc_now_fn,
        )
        self._reconnect = ExponentialBackoffReconnectController(
            max_attempts=max(1, self._config.max_retries),
            initial_delay_seconds=max(0.01, self._config.retry_base_delay_sec),
        )

        self._started = False
        self._connected = False
        self._last_error_code: str | None = (
            None if (transport is not None and auth_provider is not None) else "CLIENT_API_PENDING"
        )
        self._unsubscribe_transport: Callable[[], None] | None = None
        self._discovered: tuple[VendorDiscoveredDevice, ...] = ()

    @property
    def adapter_id(self) -> str:
        return self._config.adapter_id

    @property
    def default_door_id(self) -> str:
        return self._config.door_id

    @property
    def cooldown(self) -> ActiveSessionCooldownFilter:
        return self._cooldown

    @property
    def pipeline(self) -> DoorEventConditioningPipeline:
        return self._pipeline

    @property
    def is_api_configured(self) -> bool:
        return self._transport is not None and self._auth is not None

    @property
    def discovered_devices(self) -> tuple[VendorDiscoveredDevice, ...]:
        return self._discovered

    def subscribe_events(self, handler: DoorEventHandler) -> Callable[[], None]:
        self._pipeline.subscribe(handler)
        return lambda: self._pipeline.unsubscribe(handler)

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._watchdog.mark_started()

        if self._transport is None or self._auth is None:
            self._connected = False
            self._last_error_code = "CLIENT_API_PENDING"
            log_diagnostic(
                logger,
                logging.INFO,
                "door_adapter_offline",
                fields={"outcome": "deferred", "error_code": "CLIENT_API_PENDING"},
            )
            return

        configured = await self._auth.is_configured()
        if not configured:
            self._connected = False
            self._last_error_code = "VENDOR_AUTH_UNCONFIGURED"
            return

        await self._connect_with_retry()

    async def _connect_with_retry(self) -> None:
        if self._transport is None or self._auth is None:
            self._connected = False
            self._last_error_code = "CLIENT_API_PENDING"
            return

        attempts = self._config.max_retries + 1
        for attempt_idx in range(attempts):
            try:
                auth_ctx: Mapping[str, str] = await asyncio.wait_for(
                    self._auth.prepare_auth_context(),
                    timeout=self._config.connect_timeout_sec,
                )
                await asyncio.wait_for(
                    self._transport.connect(auth_ctx),
                    timeout=self._config.connect_timeout_sec,
                )
                self._discovered = await asyncio.wait_for(
                    self._transport.discover_devices(),
                    timeout=self._config.request_timeout_sec,
                )
                self._unsubscribe_transport = self._transport.subscribe_raw_events(
                    self._handle_raw_vendor_event
                )
                self._connected = True
                self._last_error_code = None
                self._reconnect.reset()
                self._watchdog.record_heartbeat(self._utc_now_fn())
                log_diagnostic(
                    logger,
                    logging.INFO,
                    "door_adapter_reconnected",
                    fields={"outcome": "succeeded"},
                )
                return
            except TimeoutError:
                self._last_error_code = "VENDOR_CONNECT_TIMEOUT"
            except VendorClientError as exc:
                self._last_error_code = exc.error_code
            except Exception:
                self._last_error_code = "VENDOR_CONNECT_FAILED"

            self._connected = False
            if attempt_idx < self._config.max_retries and self._config.retry_base_delay_sec > 0:
                await asyncio.sleep(self._config.retry_base_delay_sec * (2**attempt_idx))

        log_diagnostic(
            logger,
            logging.WARNING,
            "door_adapter_offline",
            fields={"outcome": "failed", "error_code": self._last_error_code or "VENDOR_OFFLINE"},
        )

    async def stop(self) -> None:
        self._started = False
        self._connected = False
        if self._unsubscribe_transport is not None:
            self._unsubscribe_transport()
            self._unsubscribe_transport = None
        if self._transport is not None:
            with suppress(Exception):
                await asyncio.wait_for(
                    self._transport.disconnect(),
                    timeout=self._config.request_timeout_sec,
                )

    async def get_door_state(self, door_id: str) -> DoorPhysicalState:
        _ = door_id
        if not self._connected or self._transport is None:
            return DoorPhysicalState.UNKNOWN
        device_id = self._config.target_device_id or self._config.door_id
        try:
            raw_state, observed_at = await asyncio.wait_for(
                self._transport.fetch_door_state(device_id),
                timeout=self._config.request_timeout_sec,
            )
            self._watchdog.record_heartbeat(observed_at)
            return self._mapper.map_physical_state(raw_state)
        except TimeoutError:
            self._connected = False
            self._last_error_code = "VENDOR_STATE_TIMEOUT"
            return DoorPhysicalState.UNKNOWN
        except VendorClientError as exc:
            self._connected = False
            self._last_error_code = exc.error_code
            return DoorPhysicalState.UNKNOWN
        except Exception:
            self._connected = False
            self._last_error_code = "VENDOR_STATE_FAILED"
            return DoorPhysicalState.UNKNOWN

    async def health_check(self) -> AdapterHealthReport:
        checked_at = self._utc_now_fn()
        adapter_type = f"deferred_client:{self._config.protocol.value.lower()}"
        if self._transport is None or self._auth is None:
            return AdapterHealthReport(
                adapter_id=self._config.adapter_id,
                adapter_type=adapter_type,
                health_state=AdapterHealthState.OFFLINE,
                connected=False,
                last_heartbeat_utc=None,
                heartbeat_age_seconds=None,
                reconnect_attempts=self._reconnect.attempts,
                last_error_code="CLIENT_API_PENDING",
                checked_at_utc=checked_at,
            )
        if not self._started:
            return AdapterHealthReport(
                adapter_id=self._config.adapter_id,
                adapter_type=adapter_type,
                health_state=AdapterHealthState.STOPPED,
                connected=False,
                last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
                heartbeat_age_seconds=self._watchdog.heartbeat_age_seconds(),
                reconnect_attempts=self._reconnect.attempts,
                last_error_code=self._last_error_code,
                checked_at_utc=checked_at,
            )
        if not self._connected:
            return AdapterHealthReport(
                adapter_id=self._config.adapter_id,
                adapter_type=adapter_type,
                health_state=AdapterHealthState.OFFLINE,
                connected=False,
                last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
                heartbeat_age_seconds=self._watchdog.heartbeat_age_seconds(),
                reconnect_attempts=self._reconnect.attempts,
                last_error_code=self._last_error_code or "VENDOR_DISCONNECTED",
                checked_at_utc=checked_at,
            )
        became_offline = self._watchdog.evaluate()
        if became_offline or self._watchdog.health_state == AdapterHealthState.OFFLINE:
            self._connected = False
            self._last_error_code = "HEARTBEAT_STALE"
        return AdapterHealthReport(
            adapter_id=self._config.adapter_id,
            adapter_type=adapter_type,
            health_state=self._watchdog.health_state,
            connected=self._connected,
            last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
            heartbeat_age_seconds=self._watchdog.heartbeat_age_seconds(),
            reconnect_attempts=self._reconnect.attempts,
            last_error_code=self._last_error_code,
            checked_at_utc=checked_at,
        )

    def _handle_raw_vendor_event(self, raw_event: RawVendorDoorEvent) -> Awaitable[None]:
        return self._process_raw_vendor_event(raw_event)

    async def _process_raw_vendor_event(self, raw_event: RawVendorDoorEvent) -> None:
        try:
            event = self._mapper.to_door_event(
                raw_event,
                adapter_id=self._config.adapter_id,
                door_id=self._config.door_id,
                health_state=AdapterHealthState.HEALTHY,
            )
        except Exception:
            self._last_error_code = "VENDOR_NORMALIZATION_FAILED"
            return

        self._watchdog.record_heartbeat(event.occurred_at_utc)
        if event.event_type == DoorEventType.HEARTBEAT:
            return
        await self._pipeline.process_event(event)
