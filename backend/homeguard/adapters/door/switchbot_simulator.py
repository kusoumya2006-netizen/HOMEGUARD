"""Simulated SwitchBot Lock Ultra controller for local Home Assistant & adapter testing."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any
from uuid import uuid4

import httpx
from pydantic import SecretStr

SIMULATED_SWITCHBOT_SOURCE = "SIMULATED_SWITCHBOT"


class SwitchBotLockState(StrEnum):
    """Supported SwitchBot Lock Ultra simulated operational states."""

    LOCKED = "LOCKED"
    UNLOCKED = "UNLOCKED"
    UNAVAILABLE = "UNAVAILABLE"
    RECONNECTING = "RECONNECTING"


@dataclass(frozen=True, slots=True)
class SwitchBotSimSnapshot:
    """Point-in-time state snapshot for the simulated SwitchBot Lock Ultra."""

    device_id: str
    device_name: str
    entity_id: str
    door_entity_id: str
    battery_entity_id: str
    lock_state: SwitchBotLockState
    door_open: bool
    battery_level: int
    available: bool
    reconnecting: bool
    source: str
    last_event_utc: datetime
    sequence_no: int


@dataclass(frozen=True, slots=True)
class SwitchBotSimEvent:
    """Structured simulation event emitted by SimulatedSwitchBotLockUltra."""

    event_id: str
    device_id: str
    device_name: str
    entity_id: str
    door_entity_id: str
    event_kind: str
    lock_state: SwitchBotLockState
    door_open: bool
    battery_level: int
    available: bool
    source: str
    occurred_at_utc: datetime
    sequence_no: int
    valid: bool = True
    raw_override: dict[str, Any] | None = field(default=None)

    def to_ha_state_changed_event(self, *, entity_kind: str = "lock") -> dict[str, Any]:
        """Serialize into an authentic Home Assistant ``state_changed`` WS event envelope."""
        if self.raw_override is not None:
            return dict(self.raw_override)

        ts_iso = self.occurred_at_utc.astimezone(UTC).isoformat()
        if entity_kind == "door":
            entity_id = self.door_entity_id
            ha_state = (
                "unavailable"
                if self.lock_state == SwitchBotLockState.UNAVAILABLE
                else ("on" if self.door_open else "off")
            )
            attrs: dict[str, Any] = {
                "friendly_name": f"{self.device_name} Contact",
                "device_class": "door",
                "device_id": f"{self.device_id}-contact",
                "source": self.source,
                "simulated": True,
                "battery_level": self.battery_level,
                "sequence_no": self.sequence_no,
            }
        else:
            entity_id = self.entity_id
            if self.lock_state in (
                SwitchBotLockState.UNAVAILABLE,
                SwitchBotLockState.RECONNECTING,
            ):
                ha_state = "unavailable"
            elif self.lock_state == SwitchBotLockState.UNLOCKED:
                ha_state = "unlocked"
            else:
                ha_state = "locked"
            attrs = {
                "friendly_name": self.device_name,
                "device_model": "SwitchBot Lock Ultra",
                "device_id": self.device_id,
                "source": self.source,
                "simulated": True,
                "battery_level": self.battery_level,
                "availability_state": (
                    "reconnecting"
                    if self.lock_state == SwitchBotLockState.RECONNECTING
                    else ("online" if self.available else "unavailable")
                ),
                "sequence_no": self.sequence_no,
            }

        return {
            "event_type": "state_changed",
            "time_fired": ts_iso,
            "data": {
                "entity_id": entity_id,
                "new_state": {
                    "entity_id": entity_id,
                    "state": ha_state,
                    "attributes": attrs,
                    "last_changed": ts_iso,
                    "last_updated": ts_iso,
                    "context": {"id": self.event_id},
                },
            },
        }


class SimulatedSwitchBotLockUltra:
    """Deterministic SwitchBot Lock Ultra simulator usable standalone or via live Home Assistant."""

    def __init__(
        self,
        *,
        device_id: str = "sim-switchbot-lock-ultra-1",
        device_name: str = "Front Door SwitchBot Lock Ultra (Simulated)",
        entity_id: str = "lock.front_door_switchbot_lock_ultra_simulated",
        door_entity_id: str = "binary_sensor.front_door_contact_simulated",
        battery_entity_id: str = "sensor.front_door_switchbot_lock_ultra_battery_simulated",
        initial_state: SwitchBotLockState = SwitchBotLockState.LOCKED,
        battery_level: int = 92,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._device_id = device_id
        self._device_name = device_name
        self._entity_id = entity_id
        self._door_entity_id = door_entity_id
        self._battery_entity_id = battery_entity_id
        self._lock_state = initial_state
        self._last_known_lock_state = (
            SwitchBotLockState.LOCKED
            if initial_state in (SwitchBotLockState.UNAVAILABLE, SwitchBotLockState.RECONNECTING)
            else initial_state
        )
        self._door_open = False
        self._battery_level = max(0, min(100, int(battery_level)))
        self._utc_now_fn = utc_now_fn
        self._last_event_utc = utc_now_fn()
        self._sequence_no = 0
        self._history: list[SwitchBotSimEvent] = []

    @property
    def source(self) -> str:
        return SIMULATED_SWITCHBOT_SOURCE

    def snapshot(self) -> SwitchBotSimSnapshot:
        """Return current simulated SwitchBot Lock Ultra state."""
        return SwitchBotSimSnapshot(
            device_id=self._device_id,
            device_name=self._device_name,
            entity_id=self._entity_id,
            door_entity_id=self._door_entity_id,
            battery_entity_id=self._battery_entity_id,
            lock_state=self._lock_state,
            door_open=self._door_open,
            battery_level=self._battery_level,
            available=self._lock_state
            not in (SwitchBotLockState.UNAVAILABLE, SwitchBotLockState.RECONNECTING),
            reconnecting=self._lock_state == SwitchBotLockState.RECONNECTING,
            source=SIMULATED_SWITCHBOT_SOURCE,
            last_event_utc=self._last_event_utc,
            sequence_no=self._sequence_no,
        )

    def history(self) -> tuple[SwitchBotSimEvent, ...]:
        return tuple(self._history)

    def _next_event(
        self,
        *,
        event_kind: str,
        occurred_at_utc: datetime | None = None,
        valid: bool = True,
        raw_override: dict[str, Any] | None = None,
    ) -> SwitchBotSimEvent:
        self._sequence_no += 1
        ts = (occurred_at_utc or self._utc_now_fn()).astimezone(UTC)
        self._last_event_utc = ts
        ev = SwitchBotSimEvent(
            event_id=f"sim-sb-{self._sequence_no}-{uuid4().hex[:8]}",
            device_id=self._device_id,
            device_name=self._device_name,
            entity_id=self._entity_id,
            door_entity_id=self._door_entity_id,
            event_kind=event_kind,
            lock_state=self._lock_state,
            door_open=self._door_open,
            battery_level=self._battery_level,
            available=self._lock_state
            not in (SwitchBotLockState.UNAVAILABLE, SwitchBotLockState.RECONNECTING),
            source=SIMULATED_SWITCHBOT_SOURCE,
            occurred_at_utc=ts,
            sequence_no=self._sequence_no,
            valid=valid,
            raw_override=raw_override,
        )
        self._history.append(ev)
        return ev

    def lock(self, *, occurred_at_utc: datetime | None = None) -> SwitchBotSimEvent:
        """Transition lock to LOCKED."""
        self._lock_state = SwitchBotLockState.LOCKED
        self._last_known_lock_state = SwitchBotLockState.LOCKED
        return self._next_event(event_kind="lock_locked", occurred_at_utc=occurred_at_utc)

    def unlock(self, *, occurred_at_utc: datetime | None = None) -> SwitchBotSimEvent:
        """Transition lock to UNLOCKED (never implies door contact open)."""
        self._lock_state = SwitchBotLockState.UNLOCKED
        self._last_known_lock_state = SwitchBotLockState.UNLOCKED
        return self._next_event(event_kind="lock_unlocked", occurred_at_utc=occurred_at_utc)

    def set_unavailable(self, *, occurred_at_utc: datetime | None = None) -> SwitchBotSimEvent:
        """Simulate Bluetooth/power loss causing SwitchBot UNAVAILABLE state."""
        self._lock_state = SwitchBotLockState.UNAVAILABLE
        return self._next_event(event_kind="device_unavailable", occurred_at_utc=occurred_at_utc)

    def set_reconnecting(self, *, occurred_at_utc: datetime | None = None) -> SwitchBotSimEvent:
        """Simulate SwitchBot Lock Ultra reconnecting."""
        self._lock_state = SwitchBotLockState.RECONNECTING
        return self._next_event(event_kind="device_reconnecting", occurred_at_utc=occurred_at_utc)

    def restore_available(
        self,
        *,
        lock_state: SwitchBotLockState | None = None,
        occurred_at_utc: datetime | None = None,
    ) -> SwitchBotSimEvent:
        """Restore device availability to the specified or last-known lock state."""
        if lock_state in (SwitchBotLockState.LOCKED, SwitchBotLockState.UNLOCKED):
            self._lock_state = lock_state
            self._last_known_lock_state = lock_state
        else:
            self._lock_state = self._last_known_lock_state
        return self._next_event(event_kind="device_restored", occurred_at_utc=occurred_at_utc)

    def set_battery_level(
        self,
        percent: int,
        *,
        occurred_at_utc: datetime | None = None,
    ) -> SwitchBotSimEvent:
        """Update simulated SwitchBot battery percentage (0-100)."""
        self._battery_level = max(0, min(100, int(percent)))
        return self._next_event(event_kind="battery_updated", occurred_at_utc=occurred_at_utc)

    def open_door(self, *, occurred_at_utc: datetime | None = None) -> SwitchBotSimEvent:
        """Simulate physical door contact opening (distinct from unlock)."""
        self._door_open = True
        return self._next_event(event_kind="door_opened", occurred_at_utc=occurred_at_utc)

    def close_door(self, *, occurred_at_utc: datetime | None = None) -> SwitchBotSimEvent:
        """Simulate physical door contact closing."""
        self._door_open = False
        return self._next_event(event_kind="door_closed", occurred_at_utc=occurred_at_utc)

    def emit_delayed_event(
        self,
        *,
        age_seconds: float,
        lock_state: SwitchBotLockState = SwitchBotLockState.UNLOCKED,
    ) -> SwitchBotSimEvent:
        """Emit an event timestamped in the past to test stale-event rejection."""
        past_ts = self._utc_now_fn().astimezone(UTC) - timedelta(seconds=max(0.0, age_seconds))
        self._lock_state = lock_state
        if lock_state in (SwitchBotLockState.LOCKED, SwitchBotLockState.UNLOCKED):
            self._last_known_lock_state = lock_state
        return self._next_event(event_kind="delayed_event", occurred_at_utc=past_ts)

    def emit_invalid_event(self, *, reason: str = "corrupt_payload") -> SwitchBotSimEvent:
        """Emit an invalid malformed/credential-tainted HA event payload for negative testing."""
        self._sequence_no += 1
        ts = self._utc_now_fn().astimezone(UTC)
        raw: dict[str, Any] = {
            "event_type": "state_changed",
            "time_fired": "not-a-valid-timestamp" if reason == "bad_timestamp" else ts.isoformat(),
            "data": {
                "entity_id": self._entity_id,
                "new_state": {
                    "entity_id": self._entity_id,
                    "state": "jammed_invalid_state",
                    "attributes": {
                        "source": SIMULATED_SWITCHBOT_SOURCE,
                        "reason": reason,
                    },
                },
            },
        }
        ev = SwitchBotSimEvent(
            event_id=f"sim-sb-invalid-{self._sequence_no}",
            device_id=self._device_id,
            device_name=self._device_name,
            entity_id=self._entity_id,
            door_entity_id=self._door_entity_id,
            event_kind="invalid_event",
            lock_state=self._lock_state,
            door_open=self._door_open,
            battery_level=self._battery_level,
            available=False,
            source=SIMULATED_SWITCHBOT_SOURCE,
            occurred_at_utc=ts,
            sequence_no=self._sequence_no,
            valid=False,
            raw_override=raw,
        )
        self._history.append(ev)
        return ev

    async def sync_to_live_home_assistant(
        self,
        *,
        base_url: str,
        token: SecretStr,
        verify_tls: bool = True,
        timeout_sec: float = 5.0,
    ) -> None:
        """Drive the local Home Assistant template/input helpers via authenticated REST calls."""
        base = base_url.strip().rstrip("/")
        headers = {
            "Authorization": f"Bearer {token.get_secret_value().strip()}",
            "Content-Type": "application/json",
        }
        availability_option = (
            "reconnecting"
            if self._lock_state == SwitchBotLockState.RECONNECTING
            else ("unavailable" if self._lock_state == SwitchBotLockState.UNAVAILABLE else "online")
        )
        lock_option = (
            "unlocked"
            if self._last_known_lock_state == SwitchBotLockState.UNLOCKED
            else "locked"
        )

        async with httpx.AsyncClient(
            timeout=timeout_sec,
            verify=verify_tls,
            trust_env=False,
        ) as client:
            await asyncio.gather(
                client.post(
                    f"{base}/api/services/input_select/select_option",
                    headers=headers,
                    json={
                        "entity_id": "input_select.switchbot_lock_ultra_availability",
                        "option": availability_option,
                    },
                ),
                client.post(
                    f"{base}/api/services/input_select/select_option",
                    headers=headers,
                    json={
                        "entity_id": "input_select.switchbot_lock_ultra_state",
                        "option": lock_option,
                    },
                ),
                client.post(
                    f"{base}/api/services/input_number/set_value",
                    headers=headers,
                    json={
                        "entity_id": "input_number.switchbot_lock_ultra_battery",
                        "value": self._battery_level,
                    },
                ),
                client.post(
                    (
                        f"{base}/api/services/input_boolean/"
                        f"{'turn_on' if self._door_open else 'turn_off'}"
                    ),
                    headers=headers,
                    json={"entity_id": "input_boolean.front_door_contact_open"},
                ),
            )
