"""Device discovery, multi-adapter state synchronization, and room-wise device registry."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Iterable

from homeguard.smarthome.adapter import SmartHomeAdapter
from homeguard.smarthome.models import (
    AdapterConnectionStatus,
    DiscoveredSmartDevice,
    SmartDeviceProvider,
    SmartDeviceRecord,
    SmartRoomGroup,
    SmartRoomPermissionRecord,
)
from homeguard.smarthome.repository import SmartDeviceRepository


class SmartDeviceRegistry:
    """Synchronizes real and simulated adapters into persistent SQLCipher device state."""

    def __init__(
        self,
        *,
        repository: SmartDeviceRepository,
        adapters: Iterable[SmartHomeAdapter],
    ) -> None:
        self._repo = repository
        self._adapters: dict[SmartDeviceProvider, SmartHomeAdapter] = {
            a.provider_name: a for a in adapters
        }
        self._last_statuses: dict[SmartDeviceProvider, AdapterConnectionStatus] = {}
        self._lock = asyncio.Lock()

    def get_adapter(self, provider: SmartDeviceProvider) -> SmartHomeAdapter | None:
        return self._adapters.get(provider)

    def get_provider_statuses(self) -> tuple[AdapterConnectionStatus, ...]:
        if self._last_statuses:
            return tuple(self._last_statuses.values())
        return tuple(
            AdapterConnectionStatus(
                provider=prov,
                configured=bool(getattr(adp, "is_configured", getattr(adp, "is_enabled", False))),
                connected=False,
                mode="NOT_YET_SYNCED",
                detail="Waiting for first state synchronization.",
            )
            for prov, adp in self._adapters.items()
        )

    async def sync_all(self) -> tuple[list[SmartDeviceRecord], tuple[AdapterConnectionStatus, ...]]:
        """Discover devices and synchronize latest states across all configured adapters."""
        async with self._lock:
            results = await asyncio.gather(
                *(adp.discover_devices() for adp in self._adapters.values())
            )
            all_discovered: list[DiscoveredSmartDevice] = []
            prune_providers: list[SmartDeviceProvider] = []
            for res in results:
                self._last_statuses[res.status.provider] = res.status
                if res.status.connected:
                    all_discovered.extend(res.devices)
                elif res.status.configured or res.status.provider == "SIMULATOR":
                    prune_providers.append(res.status.provider)

            devices = self._repo.upsert_discovered_devices(
                all_discovered,
                prune_providers=prune_providers,
            )
            return devices, tuple(self._last_statuses.values())

    def get_room_groups(
        self,
        devices: list[SmartDeviceRecord] | None = None,
    ) -> tuple[SmartRoomGroup, ...]:
        """Group devices by room alongside per-room parent permissions."""
        all_devices = devices if devices is not None else self._repo.list_devices()
        room_perms = self._repo.list_room_permissions()
        by_room: dict[str, list[SmartDeviceRecord]] = defaultdict(list)
        for dev in all_devices:
            by_room[dev.room].append(dev)
        groups: list[SmartRoomGroup] = []
        for room in sorted(by_room.keys()):
            r_devs = tuple(by_room[room])
            lights = [d for d in r_devs if d.device_type == "LIGHT"]
            perm = room_perms.get(
                room,
                SmartRoomPermissionRecord(
                    room=room,
                    automation_enabled=True,
                    caregiver_control_allowed=False,
                    max_brightness_pct=100,
                    emergency_override_allowed=True,
                    updated_at_utc="",
                    updated_by="SYSTEM",
                ),
            )
            groups.append(
                SmartRoomGroup(
                    room=room,
                    devices=r_devs,
                    lights_total=len(lights),
                    lights_on=sum(1 for lgt in lights if lgt.power_state == "on"),
                    online_count=sum(1 for d in r_devs if d.online),
                    permission=perm,
                )
            )
        return tuple(groups)
