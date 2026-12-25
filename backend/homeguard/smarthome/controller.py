"""Parent-controlled SmartHomeController enforcing capability, RBAC, & offline guards."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeguard.domain.enums import Role
from homeguard.smarthome.models import (
    SmartDeviceCommand,
    SmartDeviceRecord,
    SmartHomeCommandError,
    SmartHomeOverview,
)
from homeguard.smarthome.registry import SmartDeviceRegistry
from homeguard.smarthome.repository import SmartDeviceRepository

if TYPE_CHECKING:
    from homeguard.api.events import EventBus

MAX_CONSECUTIVE_FAILURES = 3


class SmartHomeController:
    """Executes validated device & room-lighting commands with circuit-breaker safety."""

    def __init__(
        self,
        *,
        repository: SmartDeviceRepository,
        registry: SmartDeviceRegistry,
        event_bus: EventBus | None = None,
        offline_backoff_threshold: int = MAX_CONSECUTIVE_FAILURES,
    ) -> None:
        self._repo = repository
        self._registry = registry
        self._event_bus = event_bus
        self._offline_backoff_threshold = max(1, offline_backoff_threshold)
        self._lock = asyncio.Lock()

    @property
    def repository(self) -> SmartDeviceRepository:
        return self._repo

    @property
    def registry(self) -> SmartDeviceRegistry:
        return self._registry

    def _publish_update(self, reason: str, target_id: str | None = None) -> None:
        if self._event_bus is not None:
            self._event_bus.publish(
                "SmartHomeUpdated",
                {"reason": reason, "target_id": target_id},
            )

    def _assert_caller_allowed(
        self,
        *,
        device: SmartDeviceRecord,
        actor_role: Role,
        is_automation: bool,
        bypass_override: bool = False,
    ) -> tuple[bool, int]:
        room_perms = self._repo.list_room_permissions()
        r_perm = room_perms.get(device.room)
        max_brightness = r_perm.max_brightness_pct if r_perm is not None else 100

        if device.device_type == "LOCK":
            raise SmartHomeCommandError(
                "Smart locks are strictly monitoring-only; automated or remote control is blocked.",
                error_code="LOCK_MONITORING_ONLY",
                status_code=403,
            )

        if is_automation:
            if not device.automation_allowed:
                return False, max_brightness
            if r_perm is not None and not r_perm.automation_enabled and not bypass_override:
                return False, max_brightness
            return True, max_brightness

        if actor_role == Role.ADMIN_PARENT:
            if not device.parent_controllable:
                raise SmartHomeCommandError(
                    f"Device '{device.name}' does not permit manual control.",
                    error_code="DEVICE_READ_ONLY",
                    status_code=403,
                )
            return True, max_brightness

        # Caregiver role must have BOTH room permission AND device caregiver permission
        room_ok = bool(r_perm is not None and r_perm.caregiver_control_allowed)
        if not (room_ok and device.caregiver_controllable):
            raise SmartHomeCommandError(
                f"Caregiver lacks parent-granted permission to control '{device.name}'.",
                error_code="CAREGIVER_PERMISSION_DENIED",
                status_code=403,
            )
        return True, max_brightness

    async def get_overview(self, *, sync: bool = False) -> SmartHomeOverview:
        if sync:
            devices, statuses = await self._registry.sync_all()
        else:
            devices = self._repo.list_devices()
            statuses = self._registry.get_provider_statuses()
        rooms = self._registry.get_room_groups(devices)
        automations = tuple(self._repo.list_automations())
        events = tuple(self._repo.list_recent_events(limit=60))
        offline = tuple(d for d in devices if not d.online)
        return SmartHomeOverview(
            providers=statuses,
            rooms=rooms,
            devices=tuple(devices),
            automations=automations,
            recent_events=events,
            offline_devices=offline,
        )

    async def execute_device_command(
        self,
        *,
        device_id: str,
        command: SmartDeviceCommand,
        actor_id: str,
        actor_role: Role,
        is_automation: bool = False,
        mark_manual_override: bool = True,
        bypass_override: bool = False,
    ) -> SmartDeviceRecord:
        async with self._lock:
            device = self._repo.get_device(device_id)
            if device is None:
                raise SmartHomeCommandError(
                    f"Smart device '{device_id}' not found.",
                    error_code="SMART_DEVICE_NOT_FOUND",
                    status_code=404,
                )

            allowed, max_brightness = self._assert_caller_allowed(
                device=device,
                actor_role=actor_role,
                is_automation=is_automation,
                bypass_override=bypass_override,
            )
            if not allowed:
                self._repo.append_device_event(
                    device_id=device.id,
                    event_type="AUTOMATION_SKIPPED",
                    source="AUTOMATION",
                    summary=f"Skipped automation for {device.name}: disabled by parent permission.",
                    details={"action": command.action},
                    outcome="SKIPPED",
                )
                return device

            # Circuit-breaker: avoid repeatedly hammering offline/failing devices
            if not device.online or device.consecutive_failures >= self._offline_backoff_threshold:
                self._repo.append_device_event(
                    device_id=device.id,
                    event_type="COMMAND_SKIPPED_OFFLINE",
                    source="AUTOMATION" if is_automation else actor_role.value,
                    summary=f"Blocked command '{command.action}' for offline device {device.name}.",
                    details={"consecutive_failures": device.consecutive_failures},
                    outcome="FAILED",
                )
                raise SmartHomeCommandError(
                    f"Device '{device.name}' is offline "
                    f"({device.last_error_code or 'UNREACHABLE'}). "
                    "Restore connectivity and synchronize before retrying.",
                    error_code="DEVICE_OFFLINE",
                    status_code=503,
                )

            # Capability validation
            if command.action == "set_brightness" and "brightness" not in device.capabilities:
                raise SmartHomeCommandError(
                    f"Device '{device.name}' does not support brightness adjustment.",
                    error_code="CAPABILITY_UNSUPPORTED",
                    status_code=422,
                )
            if command.action == "set_color_temp" and "color_temp" not in device.capabilities:
                raise SmartHomeCommandError(
                    f"Device '{device.name}' does not support color temperature adjustment.",
                    error_code="CAPABILITY_UNSUPPORTED",
                    status_code=422,
                )
            if command.action in {"turn_on", "turn_off", "toggle"} and (
                "on_off" not in device.capabilities
            ):
                raise SmartHomeCommandError(
                    f"Device '{device.name}' is read-only ({device.device_type}).",
                    error_code="CAPABILITY_UNSUPPORTED",
                    status_code=422,
                )

            # Enforce room max brightness cap safely
            effective_cmd = command
            if (
                command.brightness_pct is not None
                and "brightness" in device.capabilities
                and command.brightness_pct > max_brightness
            ):
                effective_cmd = SmartDeviceCommand(
                    action=command.action,
                    brightness_pct=max_brightness,
                    color_temp_kelvin=command.color_temp_kelvin,
                )

            adapter = self._registry.get_adapter(device.provider)
            if adapter is None:
                raise SmartHomeCommandError(
                    f"No adapter registered for provider '{device.provider}'.",
                    error_code="ADAPTER_MISSING",
                    status_code=503,
                )

            try:
                result = await adapter.execute_command(device, effective_cmd)
            except SmartHomeCommandError as exc:
                self._repo.update_device_state(
                    device_id=device.id,
                    online=False if exc.error_code in {
                        "DEVICE_OFFLINE",
                        "HA_UNREACHABLE",
                        "MATTER_UNREACHABLE",
                    } else device.online,
                    power_state="unavailable"
                    if exc.error_code in {"DEVICE_OFFLINE", "HA_UNREACHABLE", "MATTER_UNREACHABLE"}
                    else device.power_state,
                    brightness_pct=device.brightness_pct,
                    color_temp_kelvin=device.color_temp_kelvin,
                    last_error_code=exc.error_code,
                    last_error_detail=str(exc),
                    increment_failure=True,
                )
                self._repo.append_device_event(
                    device_id=device.id,
                    event_type="DEVICE_OFFLINE"
                    if exc.error_code in {"DEVICE_OFFLINE", "HA_UNREACHABLE", "MATTER_UNREACHABLE"}
                    else "COMMAND_FAILED",
                    source="AUTOMATION" if is_automation else actor_role.value,
                    summary=f"Command '{command.action}' failed on {device.name}: {exc.error_code}",
                    details={"error_code": exc.error_code},
                    outcome="FAILED",
                    actor_id=actor_id,
                    actor_role=actor_role,
                    audit_action="SMART_DEVICE_COMMAND_FAILED",
                )
                self._publish_update("device_failed", device.id)
                raise

            override_flag: bool | None = None
            override_until: str | None = None
            if not is_automation and mark_manual_override and device.device_type == "LIGHT":
                override_flag = True
                override_until = (datetime.now(tz=UTC) + timedelta(minutes=60)).isoformat()

            updated = self._repo.update_device_state(
                device_id=device.id,
                online=result.online,
                power_state=result.power_state,
                brightness_pct=result.brightness_pct,
                color_temp_kelvin=result.color_temp_kelvin,
                attributes=result.attributes,
                manual_override_active=override_flag,
                manual_override_until_utc=override_until,
                last_error_code=None,
                last_error_detail=None,
                increment_failure=False,
            )
            self._repo.append_device_event(
                device_id=updated.id,
                event_type="AUTOMATION_APPLIED" if is_automation else "COMMAND_EXECUTED",
                source="AUTOMATION" if is_automation else actor_role.value,
                summary=(
                    f"{updated.name}: {effective_cmd.action} -> {updated.power_state}"
                    + (
                        f" ({updated.brightness_pct}%)"
                        if updated.brightness_pct is not None
                        else ""
                    )
                ),
                details={
                    "action": effective_cmd.action,
                    "brightness_pct": updated.brightness_pct,
                    "color_temp_kelvin": updated.color_temp_kelvin,
                },
                outcome="OK",
                actor_id=actor_id,
                actor_role=actor_role,
                audit_action="SMART_DEVICE_COMMAND",
            )
            self._publish_update("device_command", updated.id)
            return updated

    async def control_room_lighting(
        self,
        *,
        room: str,
        command: SmartDeviceCommand,
        actor_id: str,
        actor_role: Role,
    ) -> dict[str, Any]:
        """Apply a lighting command across all controllable lights in a room."""
        lights = [
            d
            for d in self._repo.list_devices()
            if d.room == room and d.device_type == "LIGHT" and d.online
        ]
        if not lights:
            raise SmartHomeCommandError(
                f"No online smart lights available in room '{room}'.",
                error_code="ROOM_NO_ONLINE_LIGHTS",
                status_code=404,
            )
        updated: list[SmartDeviceRecord] = []
        errors: list[dict[str, str]] = []
        for light in lights:
            try:
                rec = await self.execute_device_command(
                    device_id=light.id,
                    command=command,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    is_automation=False,
                    mark_manual_override=True,
                )
                updated.append(rec)
            except SmartHomeCommandError as exc:
                errors.append({"device_id": light.id, "error": str(exc)})
        if not updated and errors:
            raise SmartHomeCommandError(
                errors[0]["error"],
                error_code="ROOM_CONTROL_FAILED",
                status_code=403 if "permission" in errors[0]["error"].lower() else 409,
            )
        return {"room": room, "updated": updated, "errors": errors}

    async def clear_manual_override(
        self,
        *,
        device_id: str,
        actor_id: str,
        actor_role: Role,
    ) -> SmartDeviceRecord:
        dev = self._repo.get_device(device_id)
        if dev is None:
            raise SmartHomeCommandError(
                f"Smart device '{device_id}' not found.",
                error_code="SMART_DEVICE_NOT_FOUND",
                status_code=404,
            )
        updated = self._repo.update_device_state(
            device_id=dev.id,
            online=dev.online,
            power_state=dev.power_state,
            brightness_pct=dev.brightness_pct,
            color_temp_kelvin=dev.color_temp_kelvin,
            manual_override_active=False,
            manual_override_until_utc=None,
            last_error_code=dev.last_error_code,
            last_error_detail=dev.last_error_detail,
        )
        self._repo.append_device_event(
            device_id=updated.id,
            event_type="MANUAL_OVERRIDE_CLEARED",
            source=actor_role.value,
            summary=f"Cleared manual override lock on {updated.name}.",
            details={},
            outcome="OK",
            actor_id=actor_id,
            actor_role=actor_role,
            audit_action="SMART_OVERRIDE_CLEARED",
        )
        self._publish_update("override_cleared", updated.id)
        return updated
