"""Manufacturer-independent smart-home adapters: Home Assistant, Matter WS, & Simulator."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import uuid4

import httpx
import websockets

from homeguard.config.settings import HomeAssistantSettings, MatterSettings
from homeguard.gateway.policy import EgressBlockedError, IntegrationGateway
from homeguard.smarthome.models import (
    AdapterConnectionStatus,
    AdapterDiscoveryResult,
    DiscoveredSmartDevice,
    SmartDeviceCommand,
    SmartDeviceProvider,
    SmartDeviceRecord,
    SmartDeviceType,
    SmartHomeCommandError,
)

logger = logging.getLogger("homeguard.smarthome.adapter")

_HA_DOMAIN_TO_TYPE: dict[str, SmartDeviceType] = {
    "light": "LIGHT",
    "switch": "SWITCH",
    "sensor": "SENSOR",
    "binary_sensor": "SENSOR",
    "lock": "LOCK",
    "climate": "CLIMATE",
    "scene": "SCENE",
}


def _utc_iso() -> str:
    return datetime.now(tz=UTC).isoformat()


def _infer_room(entity_id: str, friendly_name: str, attrs: Mapping[str, Any]) -> str:
    explicit = attrs.get("room") or attrs.get("area_name")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip()
    room_rules = (
        ("piano", "Piano Room"),
        ("office", "Office Room"),
        ("hall", "Hallway"),
        ("entry", "Hallway"),
        ("foyer", "Hallway"),
        ("front_door", "Hallway"),
        ("porch", "Entry Porch"),
        ("living", "Living Room"),
        ("bed", "Bedroom"),
        ("kitchen", "Kitchen"),
        ("bath", "Bathroom"),
        ("study", "Study"),
    )
    lowered_name = friendly_name.lower()
    lowered_both = f"{friendly_name} {entity_id}".lower()
    for candidate in (lowered_name, lowered_both):
        for room_kw, label in room_rules:
            if room_kw in candidate:
                return label
    return "General"


def _ha_capabilities(domain: str, attrs: Mapping[str, Any]) -> tuple[str, ...]:
    if domain == "light":
        caps = ["on_off"]
        modes = attrs.get("supported_color_modes")
        mode_set = {str(m).lower() for m in modes} if isinstance(modes, list) else set()
        if (
            attrs.get("brightness") is not None
            or "brightness" in mode_set
            or "color_temp" in mode_set
            or "hs" in mode_set
            or "rgb" in mode_set
            or "xy" in mode_set
        ):
            caps.append("brightness")
        if (
            attrs.get("color_temp_kelvin") is not None
            or attrs.get("color_temp") is not None
            or "color_temp" in mode_set
        ):
            caps.append("color_temp")
        return tuple(caps)
    if domain in {"switch"}:
        return ("on_off",)
    if domain == "climate":
        return ("set_temperature",)
    return ()


class SmartHomeAdapter(Protocol):
    """Protocol implemented by every manufacturer-independent smart-home provider."""

    @property
    def provider_name(self) -> SmartDeviceProvider: ...

    async def discover_devices(self) -> AdapterDiscoveryResult: ...

    async def read_device_state(
        self,
        device: SmartDeviceRecord,
    ) -> DiscoveredSmartDevice | None: ...

    async def execute_command(
        self,
        device: SmartDeviceRecord,
        command: SmartDeviceCommand,
    ) -> DiscoveredSmartDevice: ...


class HomeAssistantSmartHomeAdapter:
    """Async Home Assistant REST adapter supporting lights, switches, plugs, & sensors."""

    def __init__(
        self,
        *,
        settings: HomeAssistantSettings,
        gateway: IntegrationGateway,
        client_factory: type[httpx.AsyncClient] = httpx.AsyncClient,
        max_retries: int = 2,
    ) -> None:
        self._settings = settings
        self._gateway = gateway
        self._client_factory = client_factory
        self._max_retries = max(0, max_retries)

    @property
    def provider_name(self) -> SmartDeviceProvider:
        return "HOME_ASSISTANT"

    @property
    def is_configured(self) -> bool:
        return bool(
            self._settings.enabled
            and self._settings.base_url
            and self._settings.base_url.strip()
            and self._settings.token is not None
            and self._settings.token.get_secret_value().strip()
        )

    def _headers(self) -> dict[str, str]:
        token = self._settings.token.get_secret_value().strip() if self._settings.token else ""
        return {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        if not self.is_configured or not self._settings.base_url:
            raise SmartHomeCommandError(
                "Home Assistant smart-home integration is not configured.",
                error_code="HA_UNCONFIGURED",
                status_code=503,
            )
        base = self._settings.base_url.strip().rstrip("/")
        try:
            self._gateway.assert_local_only(base, purpose="smart_home_home_assistant")
        except EgressBlockedError as exc:
            raise SmartHomeCommandError(
                f"Home Assistant blocked by gateway policy: {exc}",
                error_code="GATEWAY_BLOCKED",
                status_code=403,
            ) from exc

        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                async with self._client_factory(
                    timeout=self._settings.request_timeout_sec,
                    verify=self._settings.verify_tls,
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    res = await client.request(
                        method,
                        f"{base}{path}",
                        headers=self._headers(),
                        json=json_body,
                    )
                try:
                    data = res.json()
                except ValueError:
                    data = {}
                return res.status_code, data
            except (httpx.HTTPError, OSError, TimeoutError) as exc:
                last_exc = exc
                if attempt < self._max_retries:
                    await asyncio.sleep(0.05)
        raise SmartHomeCommandError(
            f"Home Assistant unreachable ({last_exc.__class__.__name__ if last_exc else 'error'}).",
            error_code="HA_UNREACHABLE",
            status_code=503,
        )

    @staticmethod
    def _parse_ha_state(raw: Mapping[str, Any]) -> DiscoveredSmartDevice | None:
        entity_id = str(raw.get("entity_id") or "")
        if "." not in entity_id:
            return None
        domain, slug = entity_id.split(".", 1)
        domain = domain.lower()
        if domain == "vacuum" or "robovac" in slug.lower():
            return None
        dev_type = _HA_DOMAIN_TO_TYPE.get(domain)
        if dev_type is None:
            return None
        attrs_raw = raw.get("attributes")
        attrs: dict[str, Any] = attrs_raw if isinstance(attrs_raw, dict) else {}
        dev_class = str(attrs.get("device_class") or "").strip().lower()
        name = str(attrs.get("friendly_name") or entity_id)
        lowered_id_name = f"{entity_id} {name}".lower()
        if domain == "switch" and (
            dev_class == "outlet"
            or any(tok in lowered_id_name for tok in ("plug", "meross", "mss110"))
        ):
            dev_type = "PLUG"
        state_str = str(raw.get("state") or "unknown")
        online = state_str.lower() not in {"unavailable"}
        brightness_raw = attrs.get("brightness")
        brightness_pct: int | None = None
        if isinstance(brightness_raw, int | float):
            brightness_pct = max(0, min(100, round(float(brightness_raw) * 100.0 / 255.0)))
        elif state_str == "off" and dev_type == "LIGHT":
            brightness_pct = 0
        kelvin_raw = attrs.get("color_temp_kelvin")
        kelvin: int | None = (
            max(1800, min(6500, int(kelvin_raw)))
            if isinstance(kelvin_raw, int | float)
            else None
        )
        safe_attrs = {
            k: attrs[k]
            for k in (
                "device_class",
                "unit_of_measurement",
                "battery_level",
                "min_color_temp_kelvin",
                "max_color_temp_kelvin",
                "supported_color_modes",
                "current_temperature",
                "temperature",
                "min_temp",
                "max_temp",
                "hvac_action",
                "hvac_modes",
                "fan_mode",
                "fan_modes",
                "swing_mode",
                "swing_modes",
                "simulated",
                "source",
            )
            if k in attrs
        }
        return DiscoveredSmartDevice(
            device_id=entity_id,
            external_entity_id=entity_id,
            name=name,
            room=_infer_room(entity_id, name, attrs),
            device_type=dev_type,
            provider="HOME_ASSISTANT",
            capabilities=_ha_capabilities(domain, attrs),
            online=online,
            power_state=state_str,
            brightness_pct=brightness_pct,
            color_temp_kelvin=kelvin,
            attributes=safe_attrs,
            last_communicated_utc=str(raw.get("last_updated") or _utc_iso()),
        )

    async def discover_devices(self) -> AdapterDiscoveryResult:
        if not self.is_configured:
            return AdapterDiscoveryResult(
                status=AdapterConnectionStatus(
                    provider="HOME_ASSISTANT",
                    configured=False,
                    connected=False,
                    mode="UNCONFIGURED",
                    detail="Home Assistant local URL or token is not configured.",
                ),
            )
        try:
            code, payload = await self._request_json("GET", "/api/states")
        except SmartHomeCommandError as exc:
            return AdapterDiscoveryResult(
                status=AdapterConnectionStatus(
                    provider="HOME_ASSISTANT",
                    configured=True,
                    connected=False,
                    mode=exc.error_code,
                    detail=str(exc),
                ),
            )
        if code != 200 or not isinstance(payload, list):
            return AdapterDiscoveryResult(
                status=AdapterConnectionStatus(
                    provider="HOME_ASSISTANT",
                    configured=True,
                    connected=False,
                    mode="HA_API_ERROR",
                    detail=f"Home Assistant returned HTTP {code}.",
                ),
            )
        devices: list[DiscoveredSmartDevice] = []
        for raw in payload:
            if isinstance(raw, Mapping):
                parsed = self._parse_ha_state(raw)
                if parsed is not None:
                    devices.append(parsed)
        return AdapterDiscoveryResult(
            status=AdapterConnectionStatus(
                provider="HOME_ASSISTANT",
                configured=True,
                connected=True,
                mode="HOME_ASSISTANT_LIVE",
                detail=f"Connected locally; discovered {len(devices)} entities.",
            ),
            devices=tuple(devices),
        )

    async def read_device_state(self, device: SmartDeviceRecord) -> DiscoveredSmartDevice | None:
        code, payload = await self._request_json(
            "GET",
            f"/api/states/{device.external_entity_id}",
        )
        if code != 200 or not isinstance(payload, Mapping):
            return None
        return self._parse_ha_state(payload)

    async def execute_command(
        self,
        device: SmartDeviceRecord,
        command: SmartDeviceCommand,
    ) -> DiscoveredSmartDevice:
        if device.device_type == "LOCK":
            raise SmartHomeCommandError(
                "Smart locks are strictly monitoring-only; automated or remote unlock is disabled.",
                error_code="LOCK_MONITORING_ONLY",
                status_code=403,
            )
        domain = device.external_entity_id.split(".", 1)[0].lower()
        body: dict[str, Any] = {"entity_id": device.external_entity_id}
        if command.action == "turn_off":
            service = "turn_off"
        elif command.action == "set_temperature" and domain == "climate":
            if command.temperature is None:
                raise SmartHomeCommandError(
                    "Temperature is required for climate set_temperature.",
                    error_code="INVALID_CLIMATE_COMMAND",
                    status_code=400,
                )
            service = "set_temperature"
            body["temperature"] = float(command.temperature)
            if command.hvac_mode:
                body["hvac_mode"] = command.hvac_mode
        elif command.action in {"turn_on", "toggle", "set_brightness", "set_color_temp"}:
            service = "toggle" if command.action == "toggle" else "turn_on"
            if domain == "light" and command.brightness_pct is not None:
                pct = max(0, min(100, int(command.brightness_pct)))
                if pct == 0:
                    service = "turn_off"
                else:
                    body["brightness_pct"] = pct
            if domain == "light" and command.color_temp_kelvin is not None and service == "turn_on":
                body["color_temp_kelvin"] = max(1800, min(6500, int(command.color_temp_kelvin)))
        else:
            raise SmartHomeCommandError(
                f"Unsupported command '{command.action}'.",
                error_code="UNSUPPORTED_ACTION",
                status_code=400,
            )

        code, _ = await self._request_json(
            "POST",
            f"/api/services/{domain}/{service}",
            json_body=body,
        )
        if code not in {200, 201}:
            raise SmartHomeCommandError(
                f"Home Assistant rejected command with HTTP {code}.",
                error_code="HA_COMMAND_REJECTED",
                status_code=502,
            )
        refreshed = await self.read_device_state(device)
        if refreshed is not None:
            return refreshed
        next_power = (
            "off"
            if service == "turn_off"
            else ("on" if service == "turn_on" else ("off" if device.power_state == "on" else "on"))
        )
        return DiscoveredSmartDevice(
            device_id=device.id,
            external_entity_id=device.external_entity_id,
            name=device.name,
            room=device.room,
            device_type=device.device_type,
            provider="HOME_ASSISTANT",
            capabilities=device.capabilities,
            online=True,
            power_state=next_power,
            brightness_pct=(
                command.brightness_pct
                if command.brightness_pct is not None
                else (0 if next_power == "off" else device.brightness_pct)
            ),
            color_temp_kelvin=command.color_temp_kelvin or device.color_temp_kelvin,
            attributes=device.attributes,
            last_communicated_utc=_utc_iso(),
        )


class MatterSmartHomeAdapter:
    """Async Python Matter Server WebSocket JSON-RPC client (local/LAN only)."""

    def __init__(
        self,
        *,
        settings: MatterSettings,
        gateway: IntegrationGateway,
        ws_connect: Callable[..., Any] = websockets.connect,
        max_retries: int = 1,
    ) -> None:
        self._settings = settings
        self._gateway = gateway
        self._ws_connect = ws_connect
        self._max_retries = max(0, max_retries)

    @property
    def provider_name(self) -> SmartDeviceProvider:
        return "MATTER"

    @property
    def is_configured(self) -> bool:
        return bool(
            self._settings.enabled
            and self._settings.server_url
            and self._settings.server_url.strip()
        )

    async def _rpc(self, command: str, args: dict[str, Any] | None = None) -> Any:
        if not self.is_configured or not self._settings.server_url:
            raise SmartHomeCommandError(
                "Local Matter WebSocket server is not configured.",
                error_code="MATTER_UNCONFIGURED",
                status_code=503,
            )
        url = self._settings.server_url.strip()
        try:
            self._gateway.assert_local_only(url, purpose="smart_home_matter")
        except EgressBlockedError as exc:
            raise SmartHomeCommandError(
                f"Matter blocked by gateway policy: {exc}",
                error_code="GATEWAY_BLOCKED",
                status_code=403,
            ) from exc

        msg_id = str(uuid4())
        payload = {"message_id": msg_id, "command": command, "args": args or {}}
        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                async with self._ws_connect(
                    url,
                    open_timeout=self._settings.request_timeout_sec,
                    close_timeout=2.0,
                    proxy=None,
                ) as ws:
                    await ws.recv()  # Matter server_info banner
                    await ws.send(json.dumps(payload))
                    raw = await asyncio.wait_for(
                        ws.recv(),
                        timeout=self._settings.request_timeout_sec,
                    )
                    decoded = json.loads(raw)
                    if isinstance(decoded, dict) and decoded.get("error_code"):
                        raise SmartHomeCommandError(
                            str(decoded.get("details") or "Matter server command failed."),
                            error_code="MATTER_COMMAND_ERROR",
                            status_code=502,
                        )
                    return decoded.get("result") if isinstance(decoded, dict) else decoded
            except SmartHomeCommandError:
                raise
            except (OSError, TimeoutError, json.JSONDecodeError, Exception) as exc:
                last_exc = exc
                if attempt < self._max_retries:
                    await asyncio.sleep(0.05)
        raise SmartHomeCommandError(
            f"Matter server unreachable ({last_exc.__class__.__name__ if last_exc else 'error'}).",
            error_code="MATTER_UNREACHABLE",
            status_code=503,
        )

    @staticmethod
    def _parse_matter_node(node: Mapping[str, Any]) -> DiscoveredSmartDevice | None:
        node_id = node.get("node_id")
        if node_id is None:
            return None
        available = bool(node.get("available", False))
        attrs = node.get("attributes")
        attr_map = attrs if isinstance(attrs, Mapping) else {}
        name = str(node.get("name") or attr_map.get("0/40/5") or f"Matter Node {node_id}")
        room = str(node.get("area_name") or "General")
        on_off = attr_map.get("1/6/0")
        level = attr_map.get("1/8/0")
        mireds = attr_map.get("1/768/7")
        caps: list[str] = []
        dev_type: SmartDeviceType = "SENSOR"
        if on_off is not None:
            caps.append("on_off")
            dev_type = "PLUG" if "plug" in name.lower() else "SWITCH"
        if level is not None:
            caps.append("brightness")
            dev_type = "LIGHT"
        if mireds is not None:
            if "color_temp" not in caps:
                caps.append("color_temp")
            dev_type = "LIGHT"
        brightness_pct = (
            max(0, min(100, round(float(level) * 100.0 / 254.0)))
            if isinstance(level, int | float)
            else (0 if on_off is False and dev_type == "LIGHT" else None)
        )
        kelvin = (
            max(1800, min(6500, round(1_000_000.0 / float(mireds))))
            if isinstance(mireds, int | float) and mireds > 0
            else None
        )
        ext_id = f"matter.node_{node_id}"
        return DiscoveredSmartDevice(
            device_id=ext_id,
            external_entity_id=ext_id,
            name=name,
            room=room,
            device_type=dev_type,
            provider="MATTER",
            capabilities=tuple(caps),
            online=available,
            power_state="on" if on_off is True else ("off" if on_off is False else "unknown"),
            brightness_pct=brightness_pct,
            color_temp_kelvin=kelvin,
            attributes={"matter_node_id": int(node_id)},
            last_communicated_utc=_utc_iso(),
        )

    async def discover_devices(self) -> AdapterDiscoveryResult:
        if not self.is_configured:
            return AdapterDiscoveryResult(
                status=AdapterConnectionStatus(
                    provider="MATTER",
                    configured=False,
                    connected=False,
                    mode="UNCONFIGURED",
                    detail="Local Matter WebSocket server URL not configured.",
                ),
            )
        try:
            nodes = await self._rpc("get_nodes")
        except SmartHomeCommandError as exc:
            return AdapterDiscoveryResult(
                status=AdapterConnectionStatus(
                    provider="MATTER",
                    configured=True,
                    connected=False,
                    mode=exc.error_code,
                    detail=str(exc),
                ),
            )
        devices: list[DiscoveredSmartDevice] = []
        if isinstance(nodes, list):
            for node in nodes:
                if isinstance(node, Mapping):
                    parsed = self._parse_matter_node(node)
                    if parsed is not None:
                        devices.append(parsed)
        return AdapterDiscoveryResult(
            status=AdapterConnectionStatus(
                provider="MATTER",
                configured=True,
                connected=True,
                mode="MATTER_LIVE",
                detail=f"Connected to local Matter server ({len(devices)} nodes).",
            ),
            devices=tuple(devices),
        )

    async def read_device_state(
        self,
        device: SmartDeviceRecord,
    ) -> DiscoveredSmartDevice | None:
        res = await self.discover_devices()
        return next(
            (d for d in res.devices if d.external_entity_id == device.external_entity_id),
            None,
        )

    async def execute_command(
        self,
        device: SmartDeviceRecord,
        command: SmartDeviceCommand,
    ) -> DiscoveredSmartDevice:
        if device.device_type == "LOCK":
            raise SmartHomeCommandError(
                "Smart locks are strictly monitoring-only; automated or remote unlock is disabled.",
                error_code="LOCK_MONITORING_ONLY",
                status_code=403,
            )
        raw_node = (
            device.attributes.get("matter_node_id")
            or device.external_entity_id.split("_")[-1]
        )
        node_id = int(raw_node)
        if command.action == "turn_off":
            await self._rpc(
                "device_command",
                {"node_id": node_id, "endpoint_id": 1, "cluster_id": 6, "command_name": "Off"},
            )
            next_power = "off"
        elif command.action in {"turn_on", "toggle"}:
            cmd_name = (
                "Toggle"
                if command.action == "toggle"
                else "On"
            )
            await self._rpc(
                "device_command",
                {"node_id": node_id, "endpoint_id": 1, "cluster_id": 6, "command_name": cmd_name},
            )
            next_power = (
                "off" if (command.action == "toggle" and device.power_state == "on") else "on"
            )
        elif command.action == "set_brightness" and command.brightness_pct is not None:
            level = max(0, min(254, round(float(command.brightness_pct) * 254.0 / 100.0)))
            await self._rpc(
                "device_command",
                {
                    "node_id": node_id,
                    "endpoint_id": 1,
                    "cluster_id": 8,
                    "command_name": "MoveToLevelWithOnOff",
                    "payload": {"level": level, "transitionTime": 5},
                },
            )
            next_power = "on" if level > 0 else "off"
        elif command.action == "set_color_temp" and command.color_temp_kelvin is not None:
            mireds = max(153, min(500, round(1_000_000.0 / float(command.color_temp_kelvin))))
            await self._rpc(
                "device_command",
                {
                    "node_id": node_id,
                    "endpoint_id": 1,
                    "cluster_id": 768,
                    "command_name": "MoveToColorTemperature",
                    "payload": {"colorTemperatureMireds": mireds, "transitionTime": 5},
                },
            )
            next_power = "on"
        else:
            raise SmartHomeCommandError(
                f"Unsupported Matter command '{command.action}'.",
                error_code="UNSUPPORTED_ACTION",
                status_code=400,
            )

        return DiscoveredSmartDevice(
            device_id=device.id,
            external_entity_id=device.external_entity_id,
            name=device.name,
            room=device.room,
            device_type=device.device_type,
            provider="MATTER",
            capabilities=device.capabilities,
            online=True,
            power_state=next_power,
            brightness_pct=(
                command.brightness_pct
                if command.brightness_pct is not None
                else (0 if next_power == "off" else device.brightness_pct)
            ),
            color_temp_kelvin=command.color_temp_kelvin or device.color_temp_kelvin,
            attributes=device.attributes,
            last_communicated_utc=_utc_iso(),
        )


class SimulatedSmartHomeAdapter:
    """Deterministic in-memory simulator adapter for demo & hardware-free development."""

    def __init__(self, *, enabled: bool = True) -> None:
        self._enabled = enabled
        now_iso = _utc_iso()
        self._devices: dict[str, DiscoveredSmartDevice] = {
            "light.hallway_ceiling": DiscoveredSmartDevice(
                device_id="light.hallway_ceiling",
                external_entity_id="light.hallway_ceiling",
                name="Hallway Ceiling Light",
                room="Hallway",
                device_type="LIGHT",
                provider="SIMULATOR",
                capabilities=("on_off", "brightness", "color_temp"),
                online=True,
                power_state="off",
                brightness_pct=0,
                color_temp_kelvin=3500,
                attributes={"simulated": True, "dimming_curves": True},
                last_communicated_utc=now_iso,
            ),
            "light.living_room_main": DiscoveredSmartDevice(
                device_id="light.living_room_main",
                external_entity_id="light.living_room_main",
                name="Living Room Smart Light",
                room="Living Room",
                device_type="LIGHT",
                provider="SIMULATOR",
                capabilities=("on_off", "brightness", "color_temp"),
                online=True,
                power_state="on",
                brightness_pct=70,
                color_temp_kelvin=3200,
                attributes={"simulated": True},
                last_communicated_utc=now_iso,
            ),
            "light.bedroom_lamp": DiscoveredSmartDevice(
                device_id="light.bedroom_lamp",
                external_entity_id="light.bedroom_lamp",
                name="Bedroom Smart Light",
                room="Bedroom",
                device_type="LIGHT",
                provider="SIMULATOR",
                capabilities=("on_off", "brightness", "color_temp"),
                online=True,
                power_state="on",
                brightness_pct=80,
                color_temp_kelvin=4000,
                attributes={"simulated": True},
                last_communicated_utc=now_iso,
            ),
            "plug.hallway_smart_plug": DiscoveredSmartDevice(
                device_id="plug.hallway_smart_plug",
                external_entity_id="plug.hallway_smart_plug",
                name="Smart Plug",
                room="Hallway",
                device_type="PLUG",
                provider="SIMULATOR",
                capabilities=("on_off",),
                online=True,
                power_state="on",
                brightness_pct=None,
                color_temp_kelvin=None,
                attributes={"simulated": True, "wattage_w": 12},
                last_communicated_utc=now_iso,
            ),
            "switch.kitchen_counter": DiscoveredSmartDevice(
                device_id="switch.kitchen_counter",
                external_entity_id="switch.kitchen_counter",
                name="Kitchen Accent Switch",
                room="Kitchen",
                device_type="SWITCH",
                provider="SIMULATOR",
                capabilities=("on_off",),
                online=True,
                power_state="off",
                brightness_pct=None,
                color_temp_kelvin=None,
                attributes={"simulated": True},
                last_communicated_utc=now_iso,
            ),
            "sensor.hallway_presence": DiscoveredSmartDevice(
                device_id="sensor.hallway_presence",
                external_entity_id="sensor.hallway_presence",
                name="Hallway Occupancy Sensor",
                room="Hallway",
                device_type="SENSOR",
                provider="SIMULATOR",
                capabilities=(),
                online=True,
                power_state="clear",
                brightness_pct=None,
                color_temp_kelvin=None,
                attributes={"simulated": True, "device_class": "occupancy"},
                last_communicated_utc=now_iso,
            ),
        }

    @property
    def provider_name(self) -> SmartDeviceProvider:
        return "SIMULATOR"

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    def set_device_online(self, device_id: str, online: bool) -> DiscoveredSmartDevice | None:
        current = self._devices.get(device_id)
        if current is None:
            return None
        updated = DiscoveredSmartDevice(
            device_id=current.device_id,
            external_entity_id=current.external_entity_id,
            name=current.name,
            room=current.room,
            device_type=current.device_type,
            provider="SIMULATOR",
            capabilities=current.capabilities,
            online=online,
            power_state=current.power_state if online else "unavailable",
            brightness_pct=current.brightness_pct,
            color_temp_kelvin=current.color_temp_kelvin,
            attributes=current.attributes,
            last_communicated_utc=_utc_iso(),
        )
        self._devices[device_id] = updated
        return updated

    async def discover_devices(self) -> AdapterDiscoveryResult:
        if not self._enabled:
            return AdapterDiscoveryResult(
                status=AdapterConnectionStatus(
                    provider="SIMULATOR",
                    configured=False,
                    connected=False,
                    mode="DISABLED",
                    detail="Simulated smart-home devices are disabled in this environment.",
                ),
            )
        return AdapterDiscoveryResult(
            status=AdapterConnectionStatus(
                provider="SIMULATOR",
                configured=True,
                connected=True,
                mode="SIMULATOR_ACTIVE",
                detail="Simulated smart-home lights, switch, plug, and sensor active.",
            ),
            devices=tuple(self._devices.values()),
        )

    async def read_device_state(self, device: SmartDeviceRecord) -> DiscoveredSmartDevice | None:
        return self._devices.get(device.external_entity_id)

    async def execute_command(
        self,
        device: SmartDeviceRecord,
        command: SmartDeviceCommand,
    ) -> DiscoveredSmartDevice:
        current = self._devices.get(device.external_entity_id)
        if current is None:
            raise SmartHomeCommandError(
                f"Simulated device '{device.id}' not found.",
                error_code="SMART_DEVICE_NOT_FOUND",
                status_code=404,
            )
        if not current.online:
            raise SmartHomeCommandError(
                f"Simulated device '{current.name}' is offline.",
                error_code="DEVICE_OFFLINE",
                status_code=503,
            )
        next_power = current.power_state
        next_bright = current.brightness_pct
        next_kelvin = current.color_temp_kelvin
        if command.action == "turn_off":
            next_power = "off"
            if current.device_type == "LIGHT":
                next_bright = 0
        elif command.action == "turn_on":
            next_power = "on"
            if current.device_type == "LIGHT":
                next_bright = (
                    command.brightness_pct
                    if command.brightness_pct is not None
                    else (next_bright if next_bright and next_bright > 0 else 80)
                )
        elif command.action == "toggle":
            next_power = "off" if current.power_state == "on" else "on"
            if current.device_type == "LIGHT":
                next_bright = 0 if next_power == "off" else (next_bright or 80)
        elif command.action == "set_brightness":
            pct = max(0, min(100, int(command.brightness_pct or 0)))
            next_bright = pct
            next_power = "on" if pct > 0 else "off"
        elif command.action == "set_color_temp":
            next_kelvin = max(1800, min(6500, int(command.color_temp_kelvin or 3500)))
            next_power = "on"
            if not next_bright:
                next_bright = 80
        else:
            raise SmartHomeCommandError(
                f"Unsupported command '{command.action}'.",
                error_code="UNSUPPORTED_ACTION",
                status_code=400,
            )
        if command.color_temp_kelvin is not None and "color_temp" in current.capabilities:
            next_kelvin = max(1800, min(6500, int(command.color_temp_kelvin)))

        updated = DiscoveredSmartDevice(
            device_id=current.device_id,
            external_entity_id=current.external_entity_id,
            name=current.name,
            room=current.room,
            device_type=current.device_type,
            provider="SIMULATOR",
            capabilities=current.capabilities,
            online=True,
            power_state=next_power,
            brightness_pct=next_bright,
            color_temp_kelvin=next_kelvin,
            attributes=current.attributes,
            last_communicated_utc=_utc_iso(),
        )
        self._devices[device.external_entity_id] = updated
        return updated
