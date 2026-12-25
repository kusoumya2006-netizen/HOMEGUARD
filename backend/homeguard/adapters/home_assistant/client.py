"""Local Home Assistant REST adapter with capability checks & honest simulator fallback."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx

from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import HomeAssistantSettings
from homeguard.gateway.policy import EgressBlockedError, IntegrationGateway

logger = logging.getLogger("homeguard.home_assistant")

SUPPORTED_CONTROL_DOMAINS: frozenset[str] = frozenset(
    {"light", "climate", "lock", "switch", "automation", "scene", "cover", "fan"}
)
_SUPPORTED_ENTITY_DOMAINS: frozenset[str] = (
    SUPPORTED_CONTROL_DOMAINS | frozenset({"sensor", "binary_sensor"})
)


class HaTransport(Protocol):
    """Protocol abstracting Home Assistant REST calls for clean unit testing."""

    def request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any] | None = None,
        timeout_sec: float = 5.0,
        verify_tls: bool = True,
    ) -> tuple[int, Any]: ...


class HttpxHaTransport:
    """Real local-LAN HTTP transport for Home Assistant REST API."""

    def request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any] | None = None,
        timeout_sec: float = 5.0,
        verify_tls: bool = True,
    ) -> tuple[int, Any]:
        with httpx.Client(
            timeout=timeout_sec,
            verify=verify_tls,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            res = client.request(method, url, headers=headers, json=json_body)
        try:
            data = res.json()
        except ValueError:
            data = {}
        return res.status_code, data


@dataclass(frozen=True, slots=True)
class HomeOperationDevice:
    """Normalized household device state with explicit live vs simulated provenance."""

    entity_id: str
    name: str
    domain: str
    state: str
    source: str
    controllable: bool
    available: bool
    attributes: dict[str, Any]
    last_updated_utc: str


@dataclass(frozen=True, slots=True)
class HomeAssistantSnapshot:
    """Overall Home Assistant connection status & normalized device snapshot."""

    configured: bool
    connected: bool
    mode: str
    detail: str
    devices: tuple[HomeOperationDevice, ...]


class HomeAssistantControlError(RuntimeError):
    """Raised when device control is unsupported, unauthorized, or HA is unreachable."""

    def __init__(self, message: str, *, error_code: str = "HA_CONTROL_FAILED") -> None:
        super().__init__(message)
        self.error_code = error_code


class HomeAssistantAdapter:
    """Coordinates local Home Assistant REST control with honest simulator fallback."""

    def __init__(
        self,
        *,
        settings: HomeAssistantSettings,
        gateway: IntegrationGateway,
        transport: HaTransport | None = None,
    ) -> None:
        self._settings = settings
        self._gateway = gateway
        self._transport: HaTransport = transport or HttpxHaTransport()
        self._sim_devices: dict[str, HomeOperationDevice] = {
            "light.hallway_entry": HomeOperationDevice(
                entity_id="light.hallway_entry",
                name="Entryway Light (Simulated)",
                domain="light",
                state="off",
                source="simulator",
                controllable=True,
                available=True,
                attributes={"brightness_pct": 0},
                last_updated_utc=datetime.now(tz=UTC).isoformat(),
            ),
            "climate.living_room": HomeOperationDevice(
                entity_id="climate.living_room",
                name="Living Room Thermostat (Simulated)",
                domain="climate",
                state="heat",
                source="simulator",
                controllable=True,
                available=True,
                attributes={"temperature": 21, "unit": "°C"},
                last_updated_utc=datetime.now(tz=UTC).isoformat(),
            ),
            "lock.front_door_ha": HomeOperationDevice(
                entity_id="lock.front_door_ha",
                name="SwitchBot Lock Ultra 74 (Hub 3 Deferred)",
                domain="lock",
                state="unavailable",
                source="switchbot_deferred",
                controllable=False,
                available=False,
                attributes={
                    "integration_target": "SwitchBot Hub 3 + Lock Ultra 74",
                    "control_scope": "MATTER_OR_HA_LOCAL_PENDING_PAIRING",
                    "local_features": ["lock_state", "lock_unlock_via_matter_or_ha"],
                    "cloud_dependent_features": [
                        "remote_pin_codes",
                        "ota_firmware",
                        "switchbot_cloud_log",
                    ],
                    "reason": "Awaiting physical SwitchBot Hub 3 & Lock Ultra 74 pairing",
                },
                last_updated_utc=datetime.now(tz=UTC).isoformat(),
            ),
            "scene.evening_arrival_prep": HomeOperationDevice(
                entity_id="scene.evening_arrival_prep",
                name="Evening Arrival Scene (Simulated)",
                domain="scene",
                state="scening",
                source="simulator",
                controllable=True,
                available=True,
                attributes={"control_scope": "LOCAL_SIMULATED"},
                last_updated_utc=datetime.now(tz=UTC).isoformat(),
            ),
        }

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

    def _request_with_retry(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any] | None = None,
        timeout_sec: float = 5.0,
        verify_tls: bool = True,
        max_attempts: int = 2,
    ) -> tuple[int, Any]:
        last_exc: Exception | None = None
        for attempt in range(max_attempts):
            try:
                return self._transport.request_json(
                    method,
                    url,
                    headers=headers,
                    json_body=json_body,
                    timeout_sec=timeout_sec,
                    verify_tls=verify_tls,
                )
            except (httpx.HTTPError, OSError) as exc:
                last_exc = exc
                if attempt + 1 < max_attempts:
                    time.sleep(0.05)
        assert last_exc is not None
        raise last_exc

    def get_snapshot(self) -> HomeAssistantSnapshot:
        """Fetch live Home Assistant entity states, or fail honestly to simulator/degraded."""
        if not self.is_configured or not self._settings.base_url:
            return HomeAssistantSnapshot(
                configured=False,
                connected=False,
                mode="SIMULATOR_FALLBACK",
                detail=(
                    "Home Assistant OS (UTM VM) URL/token not configured; showing clearly marked "
                    "simulated devices. SwitchBot Hub 3 + Lock Ultra 74 awaits physical pairing."
                ),
                devices=tuple(self._sim_devices.values()),
            )

        base = self._settings.base_url.strip().rstrip("/")
        try:
            self._gateway.assert_local_only(base, purpose="home_assistant")
            code, payload = self._request_with_retry(
                "GET",
                f"{base}/api/states",
                headers=self._headers(),
                timeout_sec=self._settings.request_timeout_sec,
                verify_tls=self._settings.verify_tls,
            )
        except (httpx.HTTPError, EgressBlockedError, OSError) as exc:
            log_diagnostic(
                logger,
                logging.WARNING,
                "health_check",
                fields={"outcome": "degraded", "error_code": "HOME_ASSISTANT_UNREACHABLE"},
            )
            degraded_sim = [
                HomeOperationDevice(
                    entity_id=d.entity_id,
                    name=d.name,
                    domain=d.domain,
                    state=d.state,
                    source=d.source,
                    controllable=False,
                    available=False,
                    attributes=d.attributes,
                    last_updated_utc=d.last_updated_utc,
                )
                for d in self._sim_devices.values()
            ]
            return HomeAssistantSnapshot(
                configured=True,
                connected=False,
                mode="DEGRADED_DISCONNECTED",
                detail=(
                    f"Home Assistant unreachable ({exc.__class__.__name__}); "
                    "local safety remains active."
                ),
                devices=tuple(degraded_sim),
            )

        if code != 200 or not isinstance(payload, list):
            return HomeAssistantSnapshot(
                configured=True,
                connected=False,
                mode="DEGRADED_AUTH_OR_API_ERROR",
                detail=f"Home Assistant returned HTTP {code}; verify token and local URL.",
                devices=tuple(self._sim_devices.values()),
            )

        devices: list[HomeOperationDevice] = []
        now_iso = datetime.now(tz=UTC).isoformat()
        for raw in payload:
            if not isinstance(raw, dict):
                continue
            entity_id = str(raw.get("entity_id") or "")
            if "." not in entity_id:
                continue
            domain = entity_id.split(".", 1)[0].lower()
            if domain not in _SUPPORTED_ENTITY_DOMAINS:
                continue
            raw_attrs = raw.get("attributes")
            attrs: dict[str, Any] = raw_attrs if isinstance(raw_attrs, dict) else {}
            state_str = str(raw.get("state") or "unknown")
            supported_features = int(attrs.get("supported_features") or 0)
            is_monitoring_only_lock = domain == "lock" and self._settings.lock_monitoring_only
            controllable = (
                domain in SUPPORTED_CONTROL_DOMAINS
                and not is_monitoring_only_lock
                and state_str not in {"unavailable", "unknown"}
                and (
                    domain in {"light", "switch", "lock", "automation", "scene", "cover", "fan"}
                    or supported_features > 0
                )
            )
            allowed_keys = {
                "friendly_name",
                "temperature",
                "unit_of_measurement",
                "brightness",
                "battery_level",
                "battery",
                "source",
                "simulated",
                "device_model",
                "device_id",
                "availability_state",
            }
            norm_attrs = {k: v for k, v in attrs.items() if k in allowed_keys}
            if is_monitoring_only_lock:
                norm_attrs["monitoring_only"] = True
            norm_attrs["control_scope"] = (
                "MONITORING_ONLY_LOCK"
                if is_monitoring_only_lock
                else (
                    "LOCAL_HOME_ASSISTANT_OR_MATTER"
                    if domain == "lock"
                    else "LOCAL_HOME_ASSISTANT"
                )
            )
            devices.append(
                HomeOperationDevice(
                    entity_id=entity_id,
                    name=str(attrs.get("friendly_name") or entity_id),
                    domain=domain,
                    state=state_str,
                    source="home_assistant",
                    controllable=controllable,
                    available=state_str != "unavailable",
                    attributes=norm_attrs,
                    last_updated_utc=str(raw.get("last_updated") or now_iso),
                )
            )
        return HomeAssistantSnapshot(
            configured=True,
            connected=True,
            mode="HOME_ASSISTANT_LIVE",
            detail="Connected to local Home Assistant over private LAN.",
            devices=tuple(devices),
        )

    def control_device(
        self,
        *,
        entity_id: str,
        action: str,
        value: int | float | str | None = None,
    ) -> HomeOperationDevice:
        """Verify device capability first, then execute on Home Assistant or local simulator."""
        snapshot = self.get_snapshot()
        target = next((d for d in snapshot.devices if d.entity_id == entity_id), None)
        if target is None:
            raise HomeAssistantControlError(
                f"Device '{entity_id}' was not found.",
                error_code="HA_DEVICE_NOT_FOUND",
            )
        if not target.available or not target.controllable:
            raise HomeAssistantControlError(
                f"Device '{entity_id}' does not support verified local control ({target.state}).",
                error_code="HA_CAPABILITY_UNSUPPORTED",
            )

        if (
            target.domain == "lock"
            and action in {"lock", "unlock"}
            and self._settings.lock_monitoring_only
        ):
            raise HomeAssistantControlError(
                f"Lock '{entity_id}' is in monitoring-only mode; "
                "automatic or remote lock/unlock is disabled.",
                error_code="HA_LOCK_MONITORING_ONLY",
            )

        if target.source == "simulator":
            now_iso = datetime.now(tz=UTC).isoformat()
            new_state = target.state
            attrs = dict(target.attributes)
            if target.domain in {"light", "switch"} and action in {"turn_on", "turn_off", "toggle"}:
                if action == "toggle":
                    new_state = "off" if target.state == "on" else "on"
                else:
                    new_state = "on" if action == "turn_on" else "off"
                if target.domain == "light":
                    attrs["brightness_pct"] = 80 if new_state == "on" else 0
            elif target.domain == "climate" and action == "set_temperature" and value is not None:
                temp = max(15, min(28, int(float(value))))
                attrs["temperature"] = temp
                new_state = "heat"
            elif target.domain == "scene" and action == "turn_on":
                new_state = "activated"
            elif target.domain == "automation" and action == "trigger":
                new_state = "triggered"
            else:
                raise HomeAssistantControlError(
                    f"Action '{action}' is not supported for domain '{target.domain}'.",
                    error_code="HA_ACTION_INVALID",
                )
            updated = HomeOperationDevice(
                entity_id=target.entity_id,
                name=target.name,
                domain=target.domain,
                state=new_state,
                source="simulator",
                controllable=True,
                available=True,
                attributes=attrs,
                last_updated_utc=now_iso,
            )
            self._sim_devices[entity_id] = updated
            return updated

        if not self._settings.base_url:
            raise HomeAssistantControlError(
                "Home Assistant URL missing.", error_code="HA_UNCONFIGURED"
            )

        base = self._settings.base_url.strip().rstrip("/")
        self._gateway.assert_local_only(base, purpose="home_assistant_control")

        service_domain = target.domain
        service_data: dict[str, Any] = {"entity_id": entity_id}
        if (
            (service_domain in {"light", "switch", "fan"} and action in {"turn_on", "turn_off"})
            or (service_domain == "lock" and action in {"lock", "unlock"})
            or (service_domain == "cover" and action in {"open_cover", "close_cover"})
            or (service_domain == "scene" and action == "turn_on")
            or (service_domain == "automation" and action == "trigger")
        ):
            service_name = action
        elif service_domain == "climate" and action == "set_temperature" and value is not None:
            service_name = "set_temperature"
            service_data["temperature"] = max(15.0, min(28.0, float(value)))
        else:
            raise HomeAssistantControlError(
                f"Unsupported control action '{action}' for '{entity_id}'.",
                error_code="HA_ACTION_INVALID",
            )

        try:
            code, _ = self._request_with_retry(
                "POST",
                f"{base}/api/services/{service_domain}/{service_name}",
                headers=self._headers(),
                json_body=service_data,
                timeout_sec=self._settings.request_timeout_sec,
                verify_tls=self._settings.verify_tls,
            )
        except (httpx.HTTPError, OSError) as exc:
            raise HomeAssistantControlError(
                f"Failed communicating with Home Assistant: {exc.__class__.__name__}",
                error_code="HA_UNREACHABLE",
            ) from exc

        if code not in {200, 201}:
            raise HomeAssistantControlError(
                f"Home Assistant rejected service call (HTTP {code}).",
                error_code="HA_SERVICE_REJECTED",
            )

        refreshed = self.get_snapshot()
        return next(
            (d for d in refreshed.devices if d.entity_id == entity_id),
            target,
        )
