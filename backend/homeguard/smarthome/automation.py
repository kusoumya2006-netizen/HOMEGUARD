"""Intelligent Smart Home Automation Engine integrated with HOMEGUARD safety & arrival."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from homeguard.domain.enums import Role
from homeguard.persistence.intelligence_repository import IntelligenceRepository
from homeguard.smarthome.controller import SmartHomeController
from homeguard.smarthome.models import (
    SmartAutomationRuleRecord,
    SmartAutomationTrigger,
    SmartDeviceCommand,
    SmartDeviceRecord,
    SmartHomeCommandError,
)


class SmartHomeAutomationEngine:
    """Executes parent-approved arrival, night-dimming, & emergency lighting automations."""

    def __init__(
        self,
        *,
        controller: SmartHomeController,
        intelligence_repo: IntelligenceRepository | None = None,
    ) -> None:
        self._controller = controller
        self._intel_repo = intelligence_repo

    @staticmethod
    def _targets_for_rule(
        rule: SmartAutomationRuleRecord,
        devices: list[SmartDeviceRecord],
    ) -> list[SmartDeviceRecord]:
        matches: list[SmartDeviceRecord] = []
        for dev in devices:
            if dev.device_type == "LOCK":
                continue
            if rule.target_device_id and dev.id != rule.target_device_id:
                continue
            if rule.target_room and dev.room != rule.target_room:
                continue
            if dev.device_type in {"LIGHT", "SWITCH", "PLUG", "CLIMATE"}:
                matches.append(dev)
        return matches

    @staticmethod
    def _is_manual_override_active(device: SmartDeviceRecord) -> bool:
        if not device.manual_override_active:
            return False
        if not device.manual_override_until_utc:
            return True
        try:
            until = datetime.fromisoformat(device.manual_override_until_utc)
            if until.tzinfo is None:
                until = until.replace(tzinfo=UTC)
            return datetime.now(tz=UTC) < until
        except ValueError:
            return True

    async def execute_trigger(
        self,
        trigger: SmartAutomationTrigger,
        *,
        context_note: str = "",
        emergency_active: bool = False,
    ) -> list[dict[str, Any]]:
        """Evaluate and execute all enabled rules matching ``trigger`` safely."""
        repo = self._controller.repository
        rules = [r for r in repo.list_automations() if r.trigger_type == trigger and r.enabled]
        if not rules:
            return []

        devices = repo.list_devices()
        room_perms = repo.list_room_permissions()
        outcomes: list[dict[str, Any]] = []

        for rule in rules:
            targets = self._targets_for_rule(rule, devices)
            for dev in targets:
                if dev.device_type == "LOCK":
                    continue
                r_perm = room_perms.get(dev.room)
                # Emergency safety overrides normal dimming/manual overrides where allowed
                is_emergency = trigger == "EMERGENCY" or emergency_active
                if is_emergency:
                    if r_perm is not None and not r_perm.emergency_override_allowed:
                        repo.append_device_event(
                            device_id=dev.id,
                            event_type="AUTOMATION_SKIPPED",
                            source="AUTOMATION",
                            summary=f"Emergency lighting skipped in {dev.room} by room policy.",
                            details={"rule_id": rule.id},
                            outcome="SKIPPED",
                        )
                        continue
                else:
                    if not dev.automation_allowed or (r_perm and not r_perm.automation_enabled):
                        repo.append_device_event(
                            device_id=dev.id,
                            event_type="AUTOMATION_SKIPPED",
                            source="AUTOMATION",
                            summary=f"Skipped '{rule.name}' on {dev.name}: automation disabled.",
                            details={"rule_id": rule.id},
                            outcome="SKIPPED",
                        )
                        outcomes.append(
                            {"device_id": dev.id, "rule_id": rule.id, "status": "SKIPPED"}
                        )
                        continue
                    if rule.respect_manual_override and self._is_manual_override_active(dev):
                        repo.append_device_event(
                            device_id=dev.id,
                            event_type="AUTOMATION_SKIPPED",
                            source="AUTOMATION",
                            summary=(
                                f"Respected parent manual override on {dev.name} "
                                f"during '{rule.name}'."
                            ),
                            details={"rule_id": rule.id},
                            outcome="SKIPPED",
                        )
                        outcomes.append(
                            {
                                "device_id": dev.id,
                                "rule_id": rule.id,
                                "status": "SKIPPED_MANUAL_OVERRIDE",
                            }
                        )
                        continue

                if not dev.online:
                    self._record_offline_exception(dev)
                    outcomes.append({"device_id": dev.id, "rule_id": rule.id, "status": "OFFLINE"})
                    continue

                action_name = str(rule.action_payload.get("action") or "turn_on")
                if action_name in {"lock", "unlock"}:
                    continue
                target_bright = rule.action_payload.get("brightness_pct")
                target_kelvin = rule.action_payload.get("color_temp_kelvin")

                # Night routine supports gradual dimming when target brightness is lower
                if (
                    trigger == "NIGHT_ROUTINE"
                    and dev.device_type == "LIGHT"
                    and isinstance(target_bright, int)
                    and dev.brightness_pct is not None
                    and dev.brightness_pct > target_bright + 20
                ):
                    mid_bright = max(target_bright, (dev.brightness_pct + target_bright) // 2)
                    try:
                        await self._controller.execute_device_command(
                            device_id=dev.id,
                            command=SmartDeviceCommand(
                                action="set_brightness",
                                brightness_pct=mid_bright,
                            ),
                            actor_id="system-automation",
                            actor_role=Role.ADMIN_PARENT,
                            is_automation=True,
                            mark_manual_override=False,
                            bypass_override=False,
                        )
                        await asyncio.sleep(0.01)
                    except SmartHomeCommandError:
                        pass

                target_temp_raw = rule.action_payload.get("temperature")
                target_hvac_raw = rule.action_payload.get("hvac_mode")
                cmd = SmartDeviceCommand(
                    action=action_name,  # type: ignore[arg-type]
                    brightness_pct=(
                        int(target_bright)
                        if target_bright is not None and "brightness" in dev.capabilities
                        else None
                    ),
                    color_temp_kelvin=(
                        int(target_kelvin)
                        if target_kelvin is not None and "color_temp" in dev.capabilities
                        else None
                    ),
                    temperature=(
                        float(target_temp_raw)
                        if isinstance(target_temp_raw, int | float)
                        and dev.device_type == "CLIMATE"
                        else None
                    ),
                    hvac_mode=(
                        str(target_hvac_raw).strip()
                        if isinstance(target_hvac_raw, str)
                        and target_hvac_raw.strip()
                        and dev.device_type == "CLIMATE"
                        else None
                    ),
                )
                try:
                    await self._controller.execute_device_command(
                        device_id=dev.id,
                        command=cmd,
                        actor_id="system-automation",
                        actor_role=Role.ADMIN_PARENT,
                        is_automation=True,
                        mark_manual_override=False,
                        bypass_override=is_emergency,
                    )
                    outcomes.append(
                        {
                            "device_id": dev.id,
                            "rule_id": rule.id,
                            "status": "EXECUTED",
                            "note": context_note,
                        }
                    )
                except SmartHomeCommandError as exc:
                    outcomes.append(
                        {
                            "device_id": dev.id,
                            "rule_id": rule.id,
                            "status": "FAILED",
                            "error": str(exc),
                        }
                    )
        return outcomes

    def _record_offline_exception(self, dev: SmartDeviceRecord) -> None:
        if self._intel_repo is None:
            return
        self._intel_repo.upsert_open_exception(
            dedup_key=f"smarthome:offline:{dev.id}",
            category="SYSTEM",
            code="SMART_DEVICE_OFFLINE",
            severity="WARNING",
            session_id=None,
            entity_id=dev.external_entity_id,
            step_id=None,
            reason=f"Smart device '{dev.name}' ({dev.room}) is offline or unreachable.",
            evidence={
                "device_id": dev.id,
                "room": dev.room,
                "provider": dev.provider,
                "last_communicated_utc": dev.last_communicated_utc,
            },
            recommended_action="Check device power/bridge and click Sync States after restoring.",
            parent_notified=True,
        )

    async def reconcile_device_health_exceptions(self) -> None:
        if self._intel_repo is None:
            return
        devices = self._controller.repository.list_devices()
        for dev in devices:
            key = f"smarthome:offline:{dev.id}"
            if not dev.online:
                self._record_offline_exception(dev)
            else:
                # Resolve only this specific device's offline alert when it comes back online
                for ex in self._intel_repo.list_exceptions(include_resolved=False, limit=100):
                    if ex.dedup_key == key:
                        self._intel_repo.decide_exception(
                            exception_id=ex.id,
                            decision="RESOLVED",
                            actor_id="system-automation",
                            actor_role=Role.ADMIN_PARENT,
                            note="smart_device_reconnected",
                        )

    async def on_arrival_door_opened(
        self,
        *,
        session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Trigger approved arrival lighting WITHOUT verifying identity or unlocking locks."""
        return await self.execute_trigger(
            "CHILD_ARRIVAL",
            context_note=f"arrival_door_opened:{session_id or 'unknown'}",
        )

    async def on_emergency_triggered(self) -> list[dict[str, Any]]:
        """Prioritize emergency lighting safety rules regardless of night dimming."""
        return await self.execute_trigger(
            "EMERGENCY",
            context_note="emergency_active_override",
            emergency_active=True,
        )
