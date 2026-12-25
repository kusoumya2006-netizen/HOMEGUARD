"""Real local Home Assistant REST + WebSocket client for entity discovery & state events."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, runtime_checkable

import httpx
import websockets
from pydantic import SecretStr

from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import HomeAssistantSettings
from homeguard.gateway.policy import IntegrationGateway

logger = logging.getLogger("homeguard.home_assistant.client")


class HomeAssistantClientError(RuntimeError):
    """Base error raised by the local Home Assistant REST/WebSocket client."""

    def __init__(self, message: str, *, error_code: str = "HA_CLIENT_ERROR") -> None:
        super().__init__(message)
        self.error_code = error_code


class HomeAssistantAuthError(HomeAssistantClientError):
    """Raised when Home Assistant rejects the configured access token."""

    def __init__(self, message: str = "Home Assistant authentication failed.") -> None:
        super().__init__(message, error_code="HA_AUTH_FAILED")


class HomeAssistantConnectionError(HomeAssistantClientError):
    """Raised when Home Assistant REST or WebSocket endpoints are unreachable."""

    def __init__(
        self,
        message: str = "Home Assistant endpoint unreachable.",
        *,
        error_code: str = "HA_UNREACHABLE",
    ) -> None:
        super().__init__(message, error_code=error_code)


class HomeAssistantEntityNotFoundError(HomeAssistantClientError):
    """Raised when a configured Home Assistant entity_id does not exist."""

    def __init__(self, entity_id: str) -> None:
        super().__init__(
            f"Home Assistant entity '{entity_id}' was not found.",
            error_code="HA_ENTITY_NOT_FOUND",
        )
        self.entity_id = entity_id


@dataclass(frozen=True, slots=True)
class HomeAssistantEntityState:
    """Validated snapshot of a Home Assistant entity state."""

    entity_id: str
    domain: str
    state: str
    friendly_name: str
    attributes: dict[str, Any]
    last_changed_utc: datetime | None
    last_updated_utc: datetime | None
    source_tag: str
    battery_level: int | None = None
    available: bool = True


@dataclass(frozen=True, slots=True)
class HomeAssistantStateChangedEvent:
    """Normalized Home Assistant ``state_changed`` event frame."""

    event_id: str
    entity_id: str
    new_state: HomeAssistantEntityState | None
    old_state: HomeAssistantEntityState | None
    time_fired_utc: datetime


def parse_ha_timestamp(raw_value: Any) -> datetime | None:
    """Parse an ISO-8601 Home Assistant timestamp safely into UTC."""
    if not isinstance(raw_value, str) or not raw_value.strip():
        return None
    candidate = raw_value.strip()
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _extract_battery_level(attrs: Mapping[str, Any]) -> int | None:
    for key in ("battery_level", "battery"):
        raw = attrs.get(key)
        if isinstance(raw, bool):
            continue
        if isinstance(raw, int | float):
            return max(0, min(100, int(round(raw))))
        if isinstance(raw, str) and raw.strip():
            try:
                return max(0, min(100, int(round(float(raw.strip())))))
            except ValueError:
                continue
    return None


def _sanitize_ha_attributes(attrs: Mapping[Any, Any]) -> dict[str, Any]:
    """Strip sensitive or identity-bearing attributes before storing/forwarding."""
    forbidden = {
        "access_token",
        "token",
        "password",
        "pin",
        "pin_code",
        "passcode",
        "user_id",
        "username",
        "user_name",
        "changed_by",
        "code",
        "credential",
    }
    clean: dict[str, Any] = {}
    for k, v in attrs.items():
        if not isinstance(k, str):
            continue
        if k.strip().lower() in forbidden:
            continue
        clean[k] = v
    return clean


def parse_ha_state_object(raw: Mapping[str, Any]) -> HomeAssistantEntityState:
    """Convert a raw Home Assistant state dictionary into ``HomeAssistantEntityState``."""
    entity_id = raw.get("entity_id")
    state_val = raw.get("state")
    if not isinstance(entity_id, str) or "." not in entity_id:
        raise ValueError("Invalid HA state payload: missing valid entity_id")
    if not isinstance(state_val, str) or not state_val.strip():
        raise ValueError(f"Invalid HA state payload for {entity_id}: missing state")

    domain = entity_id.split(".", 1)[0].strip().lower()
    raw_attrs = raw.get("attributes")
    attrs = _sanitize_ha_attributes(raw_attrs if isinstance(raw_attrs, Mapping) else {})
    friendly_name = str(attrs.get("friendly_name") or entity_id)
    normalized_state = state_val.strip()
    source_attr = str(attrs.get("source") or "").strip()
    source_tag = source_attr or (
        "HOME_ASSISTANT" if normalized_state != "unavailable" else "UNKNOWN"
    )

    return HomeAssistantEntityState(
        entity_id=entity_id.strip(),
        domain=domain,
        state=normalized_state,
        friendly_name=friendly_name,
        attributes=attrs,
        last_changed_utc=parse_ha_timestamp(raw.get("last_changed")),
        last_updated_utc=parse_ha_timestamp(raw.get("last_updated")),
        source_tag=source_tag,
        battery_level=_extract_battery_level(attrs),
        available=normalized_state.lower() != "unavailable",
    )


@runtime_checkable
class HaAsyncWebSocketSession(Protocol):
    """Minimal WebSocket frame interface for real & test Home Assistant sessions."""

    async def recv_json(self) -> dict[str, Any]: ...

    async def send_json(self, payload: dict[str, Any]) -> None: ...

    async def close(self) -> None: ...


@runtime_checkable
class HaAsyncWebSocketFactory(Protocol):
    """Factory opening an async WebSocket connection to Home Assistant."""

    async def connect(
        self,
        ws_url: str,
        *,
        timeout_sec: float,
        verify_tls: bool,
    ) -> HaAsyncWebSocketSession: ...


class _WebsocketsSessionAdapter:
    """Wraps a ``websockets`` client connection as ``HaAsyncWebSocketSession``."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    async def recv_json(self) -> dict[str, Any]:
        raw = await self._conn.recv()
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Expected JSON object frame from Home Assistant WebSocket")
        return data

    async def send_json(self, payload: dict[str, Any]) -> None:
        await self._conn.send(json.dumps(payload))

    async def close(self) -> None:
        await self._conn.close()


class WebsocketsHaFactory:
    """Production local-LAN WebSocket connector using ``websockets``."""

    async def connect(
        self,
        ws_url: str,
        *,
        timeout_sec: float,
        verify_tls: bool,
    ) -> HaAsyncWebSocketSession:
        kwargs: dict[str, Any] = {
            "open_timeout": timeout_sec,
            "close_timeout": min(3.0, timeout_sec),
            "ping_interval": None,  # Handled explicitly with HA protocol ping/pong frames
            "proxy": None,  # Never route local-LAN HA WebSocket traffic through HTTP proxies
        }
        if ws_url.startswith("wss://") and not verify_tls:
            import ssl

            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            kwargs["ssl"] = ctx
        conn = await websockets.connect(ws_url, **kwargs)
        return _WebsocketsSessionAdapter(conn)


def is_meross_switch_candidate(
    entity: HomeAssistantEntityState,
    *,
    configured_entity_id: str | None = None,
) -> bool:
    """Return True if an HA switch matches configured entity ID or outlet/Meross traits."""
    if entity.domain != "switch":
        return False
    if configured_entity_id and entity.entity_id == configured_entity_id.strip():
        return True
    dev_class = str(entity.attributes.get("device_class") or "").strip().lower()
    lowered = f"{entity.entity_id} {entity.friendly_name}".lower()
    return dev_class == "outlet" or any(
        tok in lowered for tok in ("meross", "mss110", "smart_plug")
    )


@dataclass(frozen=True, slots=True)
class DiscoveredSwitchBotEntities:
    """Discovered Home Assistant entity IDs backing the SwitchBot / front door."""

    lock_entity: HomeAssistantEntityState | None
    door_entity: HomeAssistantEntityState | None
    battery_entity: HomeAssistantEntityState | None
    availability_entity: HomeAssistantEntityState | None
    all_entities: tuple[HomeAssistantEntityState, ...] = field(default_factory=tuple)


class HomeAssistantLocalClient:
    """Authenticated local-only Home Assistant REST + WebSocket client."""

    def __init__(
        self,
        *,
        settings: HomeAssistantSettings,
        gateway: IntegrationGateway,
        http_transport: Callable[..., httpx.AsyncClient] | None = None,
        ws_factory: HaAsyncWebSocketFactory | None = None,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._settings = settings
        self._gateway = gateway
        self._http_transport = http_transport
        self._ws_factory: HaAsyncWebSocketFactory = ws_factory or WebsocketsHaFactory()
        self._utc_now_fn = utc_now_fn
        self._active_ws: HaAsyncWebSocketSession | None = None
        self._closed = False

    def validate_configured(self) -> tuple[str, SecretStr]:
        """Verify HA base URL & token exist and satisfy local-only gateway policy."""
        base = (self._settings.base_url or "").strip().rstrip("/")
        token = self._settings.token
        if not self._settings.enabled:
            raise HomeAssistantClientError(
                "Home Assistant integration is disabled.",
                error_code="HA_DISABLED",
            )
        if not base:
            raise HomeAssistantClientError(
                "Home Assistant base_url is missing.",
                error_code="HA_CONFIG_INVALID",
            )
        if token is None or not token.get_secret_value().strip():
            raise HomeAssistantAuthError("Home Assistant access token is missing.")
        self._gateway.assert_local_only(base, purpose="home_assistant")
        return base, token

    def _headers(self, token: SecretStr) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token.get_secret_value().strip()}",
            "Content-Type": "application/json",
        }

    def _create_http_client(self) -> httpx.AsyncClient:
        if self._http_transport is not None:
            return self._http_transport()
        return httpx.AsyncClient(
            timeout=self._settings.request_timeout_sec,
            verify=self._settings.verify_tls,
            follow_redirects=False,
            trust_env=False,
        )

    async def verify_api_connection(self) -> dict[str, Any]:
        """Verify REST API reachability and Bearer token via GET /api/."""
        base, token = self.validate_configured()
        async with self._create_http_client() as client:
            try:
                res = await client.get(f"{base}/api/", headers=self._headers(token))
            except (httpx.HTTPError, OSError) as exc:
                raise HomeAssistantConnectionError(
                    f"Home Assistant REST endpoint unreachable: {exc.__class__.__name__}"
                ) from exc
        if res.status_code in {401, 403}:
            raise HomeAssistantAuthError("Home Assistant rejected access token.")
        if res.status_code != 200:
            raise HomeAssistantConnectionError(
                f"Home Assistant /api/ returned HTTP {res.status_code}",
                error_code=f"HA_HTTP_{res.status_code}",
            )
        try:
            data = res.json()
        except ValueError:
            data = {}
        return data if isinstance(data, dict) else {}

    async def get_config(self) -> dict[str, Any]:
        """Retrieve Home Assistant instance metadata from GET /api/config."""
        base, token = self.validate_configured()
        async with self._create_http_client() as client:
            try:
                res = await client.get(f"{base}/api/config", headers=self._headers(token))
            except (httpx.HTTPError, OSError) as exc:
                raise HomeAssistantConnectionError(
                    f"Home Assistant /api/config unreachable: {exc.__class__.__name__}"
                ) from exc
        if res.status_code in {401, 403}:
            raise HomeAssistantAuthError("Home Assistant rejected access token.")
        if res.status_code != 200:
            raise HomeAssistantConnectionError(
                f"Home Assistant /api/config returned HTTP {res.status_code}",
                error_code=f"HA_HTTP_{res.status_code}",
            )
        try:
            data = res.json()
        except ValueError as exc:
            raise HomeAssistantConnectionError(
                "Malformed JSON response from Home Assistant /api/config",
                error_code="HA_INVALID_RESPONSE",
            ) from exc
        if not isinstance(data, dict):
            raise HomeAssistantConnectionError(
                "Expected JSON object from Home Assistant /api/config",
                error_code="HA_INVALID_RESPONSE",
            )
        return data

    async def fetch_states(self) -> list[HomeAssistantEntityState]:
        """Retrieve all validated entity states from GET /api/states."""
        base, token = self.validate_configured()
        async with self._create_http_client() as client:
            try:
                res = await client.get(f"{base}/api/states", headers=self._headers(token))
            except (httpx.HTTPError, OSError) as exc:
                raise HomeAssistantConnectionError(
                    f"Failed fetching Home Assistant states: {exc.__class__.__name__}"
                ) from exc
        if res.status_code in {401, 403}:
            raise HomeAssistantAuthError("Home Assistant rejected access token.")
        if res.status_code != 200:
            raise HomeAssistantConnectionError(
                f"Home Assistant /api/states returned HTTP {res.status_code}",
                error_code=f"HA_HTTP_{res.status_code}",
            )
        try:
            raw_list = res.json()
        except ValueError as exc:
            raise HomeAssistantConnectionError(
                "Malformed JSON response from Home Assistant /api/states",
                error_code="HA_INVALID_RESPONSE",
            ) from exc
        if not isinstance(raw_list, list):
            raise HomeAssistantConnectionError(
                "Expected list response from Home Assistant /api/states",
                error_code="HA_INVALID_RESPONSE",
            )
        states: list[HomeAssistantEntityState] = []
        for item in raw_list:
            if not isinstance(item, Mapping):
                continue
            try:
                states.append(parse_ha_state_object(item))
            except ValueError:
                continue
        return states

    async def get_entity_state(self, entity_id: str) -> HomeAssistantEntityState:
        """Retrieve a single entity state from GET /api/states/{entity_id}."""
        base, token = self.validate_configured()
        clean_id = entity_id.strip()
        async with self._create_http_client() as client:
            try:
                res = await client.get(
                    f"{base}/api/states/{clean_id}",
                    headers=self._headers(token),
                )
            except (httpx.HTTPError, OSError) as exc:
                raise HomeAssistantConnectionError(
                    f"Failed fetching entity '{clean_id}': {exc.__class__.__name__}"
                ) from exc
        if res.status_code in {401, 403}:
            raise HomeAssistantAuthError("Home Assistant rejected access token.")
        if res.status_code == 404:
            raise HomeAssistantEntityNotFoundError(clean_id)
        if res.status_code != 200:
            raise HomeAssistantConnectionError(
                f"Home Assistant entity lookup returned HTTP {res.status_code}",
                error_code=f"HA_HTTP_{res.status_code}",
            )
        try:
            raw = res.json()
            if not isinstance(raw, Mapping):
                raise ValueError("Expected JSON object")
            return parse_ha_state_object(raw)
        except ValueError as exc:
            raise HomeAssistantConnectionError(
                f"Invalid state payload for '{clean_id}'",
                error_code="HA_INVALID_PAYLOAD",
            ) from exc

    async def fetch_switch_entities(self) -> list[HomeAssistantEntityState]:
        """Retrieve all Home Assistant ``switch.*`` entities without hardcoding names."""
        states = await self.fetch_states()
        return [st for st in states if st.domain == "switch"]

    async def resolve_meross_switch_entity(self) -> HomeAssistantEntityState | None:
        """Resolve configured Meross entity ID or discover outlet switch dynamically."""
        switches = await self.fetch_switch_entities()
        if self._settings.meross_entity_id:
            wanted = self._settings.meross_entity_id.strip()
            for sw in switches:
                if sw.entity_id == wanted:
                    return sw
            return await self.get_entity_state(wanted)
        candidates = [sw for sw in switches if is_meross_switch_candidate(sw)]
        return candidates[0] if candidates else (switches[0] if switches else None)

    async def call_service(
        self,
        *,
        domain: str,
        service: str,
        entity_id: str,
        service_data: Mapping[str, Any] | None = None,
    ) -> HomeAssistantEntityState:
        """Invoke an authenticated Home Assistant ``/api/services/{domain}/{service}`` call."""
        clean_domain = domain.strip().lower()
        clean_service = service.strip().lower()
        clean_id = entity_id.strip()
        if not clean_id or "." not in clean_id or clean_id.split(".", 1)[0].lower() != clean_domain:
            raise HomeAssistantClientError(
                f"Entity '{clean_id}' does not belong to domain '{clean_domain}'.",
                error_code=(
                    "HA_SWITCH_DOMAIN_REQUIRED"
                    if clean_domain == "switch"
                    else f"HA_{clean_domain.upper()}_DOMAIN_REQUIRED"
                ),
            )
        base, token = self.validate_configured()
        body: dict[str, Any] = {"entity_id": clean_id}
        if service_data:
            for k, v in service_data.items():
                if v is not None:
                    body[str(k)] = v

        async with self._create_http_client() as client:
            try:
                res = await client.post(
                    f"{base}/api/services/{clean_domain}/{clean_service}",
                    headers=self._headers(token),
                    json=body,
                )
            except httpx.TimeoutException as exc:
                raise HomeAssistantConnectionError(
                    f"Timed out calling {clean_domain}.{clean_service} for '{clean_id}'.",
                    error_code="HA_TIMEOUT",
                ) from exc
            except (httpx.HTTPError, OSError) as exc:
                raise HomeAssistantConnectionError(
                    f"Home Assistant {clean_domain}.{clean_service} unreachable: "
                    f"{exc.__class__.__name__}"
                ) from exc

        if res.status_code in {401, 403}:
            raise HomeAssistantAuthError("Home Assistant rejected access token.")
        if res.status_code == 404:
            raise HomeAssistantEntityNotFoundError(clean_id)
        if res.status_code not in {200, 201}:
            raise HomeAssistantConnectionError(
                f"Home Assistant rejected {clean_domain}.{clean_service} "
                f"with HTTP {res.status_code}",
                error_code=f"HA_HTTP_{res.status_code}",
            )
        return await self.get_entity_state(clean_id)

    async def call_switch_service(
        self,
        *,
        entity_id: str,
        action: Literal["turn_on", "turn_off", "toggle"],
    ) -> HomeAssistantEntityState:
        """Execute explicitly authorized ``switch.*`` action in Home Assistant."""
        if action not in {"turn_on", "turn_off", "toggle"}:
            raise HomeAssistantClientError(
                f"Unsupported switch action '{action}'.",
                error_code="HA_UNSUPPORTED_ACTION",
            )
        return await self.call_service(domain="switch", service=action, entity_id=entity_id)

    async def call_lock_service(
        self,
        *,
        entity_id: str,
        action: Literal["lock", "unlock"],
    ) -> HomeAssistantEntityState:
        """Execute parent-authorized ``lock.lock`` or ``lock.unlock`` in Home Assistant."""
        if action not in {"lock", "unlock"}:
            raise HomeAssistantClientError(
                f"Unsupported lock action '{action}'.",
                error_code="HA_UNSUPPORTED_ACTION",
            )
        return await self.call_service(domain="lock", service=action, entity_id=entity_id)

    async def call_light_service(
        self,
        *,
        entity_id: str,
        action: Literal["turn_on", "turn_off", "toggle"],
        brightness_pct: int | None = None,
        color_temp_kelvin: int | None = None,
        rgb_color: tuple[int, int, int] | list[int] | None = None,
        hs_color: tuple[float, float] | list[float] | None = None,
        effect: str | None = None,
        transition: float | None = None,
    ) -> HomeAssistantEntityState:
        """Execute authorized ``light.*`` service call with full capability parameters."""
        if action not in {"turn_on", "turn_off", "toggle"}:
            raise HomeAssistantClientError(
                f"Unsupported light action '{action}'.",
                error_code="HA_UNSUPPORTED_ACTION",
            )
        data: dict[str, Any] = {}
        if transition is not None:
            data["transition"] = max(0.0, min(300.0, float(transition)))
        if action == "turn_on":
            if brightness_pct is not None:
                data["brightness_pct"] = max(1, min(100, int(brightness_pct)))
            if color_temp_kelvin is not None:
                data["color_temp_kelvin"] = int(color_temp_kelvin)
            if rgb_color is not None and len(rgb_color) == 3:
                data["rgb_color"] = [max(0, min(255, int(c))) for c in rgb_color]
            elif hs_color is not None and len(hs_color) == 2:
                data["hs_color"] = [
                    max(0.0, min(360.0, float(hs_color[0]))),
                    max(0.0, min(100.0, float(hs_color[1]))),
                ]
            if effect and effect.strip():
                data["effect"] = effect.strip()
        return await self.call_service(
            domain="light",
            service=action,
            entity_id=entity_id,
            service_data=data or None,
        )

    async def call_climate_service(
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
        hvac_mode: str | None = None,
        temperature: float | None = None,
        target_temp_low: float | None = None,
        target_temp_high: float | None = None,
        fan_mode: str | None = None,
        swing_mode: str | None = None,
        swing_horizontal_mode: str | None = None,
        preset_mode: str | None = None,
        humidity: int | None = None,
    ) -> HomeAssistantEntityState:
        """Execute validated ``climate.*`` service call across all climate capabilities."""
        data: dict[str, Any] = {}
        if action == "set_hvac_mode":
            if not hvac_mode or not hvac_mode.strip():
                raise HomeAssistantClientError(
                    "hvac_mode is required for climate.set_hvac_mode.",
                    error_code="HA_INVALID_CLIMATE_PARAMS",
                )
            data["hvac_mode"] = hvac_mode.strip()
        elif action == "set_temperature":
            if temperature is not None:
                data["temperature"] = float(temperature)
            elif target_temp_low is not None and target_temp_high is not None:
                data["target_temp_low"] = float(target_temp_low)
                data["target_temp_high"] = float(target_temp_high)
            else:
                raise HomeAssistantClientError(
                    "temperature (or range) is required for climate.set_temperature.",
                    error_code="HA_INVALID_CLIMATE_PARAMS",
                )
            if hvac_mode and hvac_mode.strip():
                data["hvac_mode"] = hvac_mode.strip()
        elif action == "set_fan_mode":
            if not fan_mode or not fan_mode.strip():
                raise HomeAssistantClientError(
                    "fan_mode is required for climate.set_fan_mode.",
                    error_code="HA_INVALID_CLIMATE_PARAMS",
                )
            data["fan_mode"] = fan_mode.strip()
        elif action == "set_swing_mode":
            if not swing_mode or not swing_mode.strip():
                raise HomeAssistantClientError(
                    "swing_mode is required for climate.set_swing_mode.",
                    error_code="HA_INVALID_CLIMATE_PARAMS",
                )
            data["swing_mode"] = swing_mode.strip()
        elif action == "set_swing_horizontal_mode":
            if not swing_horizontal_mode or not swing_horizontal_mode.strip():
                raise HomeAssistantClientError(
                    "swing_horizontal_mode is required for climate.set_swing_horizontal_mode.",
                    error_code="HA_INVALID_CLIMATE_PARAMS",
                )
            data["swing_horizontal_mode"] = swing_horizontal_mode.strip()
        elif action == "set_preset_mode":
            if not preset_mode or not preset_mode.strip():
                raise HomeAssistantClientError(
                    "preset_mode is required for climate.set_preset_mode.",
                    error_code="HA_INVALID_CLIMATE_PARAMS",
                )
            data["preset_mode"] = preset_mode.strip()
        elif action == "set_humidity":
            if humidity is None:
                raise HomeAssistantClientError(
                    "humidity is required for climate.set_humidity.",
                    error_code="HA_INVALID_CLIMATE_PARAMS",
                )
            data["humidity"] = int(humidity)
        elif action not in {"turn_on", "turn_off", "toggle"}:
            raise HomeAssistantClientError(
                f"Unsupported climate action '{action}'.",
                error_code="HA_UNSUPPORTED_ACTION",
            )
        return await self.call_service(
            domain="climate",
            service=action,
            entity_id=entity_id,
            service_data=data or None,
        )

    async def call_camera_service(
        self,
        *,
        entity_id: str,
        action: Literal[
            "turn_on",
            "turn_off",
            "enable_motion_detection",
            "disable_motion_detection",
        ],
    ) -> HomeAssistantEntityState:
        """Execute privacy-safe parent camera control in Home Assistant (no stream capture)."""
        if action not in {
            "turn_on",
            "turn_off",
            "enable_motion_detection",
            "disable_motion_detection",
        }:
            raise HomeAssistantClientError(
                f"Unsupported camera action '{action}'.",
                error_code="HA_UNSUPPORTED_ACTION",
            )
        return await self.call_service(domain="camera", service=action, entity_id=entity_id)

    async def fetch_weather_forecasts(
        self,
        *,
        entity_id: str,
        forecast_type: Literal["daily", "hourly", "twice_daily"] = "daily",
    ) -> list[dict[str, Any]]:
        """Query read-only ``weather.get_forecasts?return_response=true`` from HA."""
        clean_id = entity_id.strip()
        if not clean_id.startswith("weather."):
            return []
        base, token = self.validate_configured()
        async with self._create_http_client() as client:
            try:
                res = await client.post(
                    f"{base}/api/services/weather/get_forecasts?return_response=true",
                    headers=self._headers(token),
                    json={"entity_id": clean_id, "type": forecast_type},
                )
            except (httpx.HTTPError, OSError):
                return []
        if res.status_code != 200:
            return []
        try:
            body = res.json()
        except ValueError:
            return []
        if not isinstance(body, dict):
            return []
        svc_resp = body.get("service_response")
        if not isinstance(svc_resp, dict):
            return []
        ent_resp = svc_resp.get(clean_id)
        if not isinstance(ent_resp, dict):
            return []
        forecast = ent_resp.get("forecast")
        if not isinstance(forecast, list):
            return []
        return [dict(item) for item in forecast if isinstance(item, dict)][:24]

    async def discover_switchbot_entities(self) -> DiscoveredSwitchBotEntities:
        """Discover lock, contact, battery, and availability entities from live HA states."""
        states = await self.fetch_states()
        by_id = {st.entity_id: st for st in states}

        lock_entity: HomeAssistantEntityState | None = None
        if self._settings.lock_entity_id:
            wanted = self._settings.lock_entity_id.strip()
            lock_entity = by_id.get(wanted)
            if lock_entity is None:
                raise HomeAssistantEntityNotFoundError(wanted)
        else:
            lock_candidates = [st for st in states if st.domain == "lock"]
            preferred = [
                st
                for st in lock_candidates
                if "switchbot" in st.entity_id.lower()
                or "switchbot" in st.friendly_name.lower()
                or "front" in st.entity_id.lower()
            ]
            lock_entity = (
                preferred[0]
                if preferred
                else (lock_candidates[0] if lock_candidates else None)
            )

        door_entity: HomeAssistantEntityState | None = None
        if self._settings.door_entity_id:
            wanted_door = self._settings.door_entity_id.strip()
            door_entity = by_id.get(wanted_door)
            if door_entity is None:
                raise HomeAssistantEntityNotFoundError(wanted_door)
        else:
            door_candidates = [
                st
                for st in states
                if st.domain == "binary_sensor"
                and (
                    str(st.attributes.get("device_class") or "").lower() == "door"
                    or "front_door" in st.entity_id.lower()
                )
            ]
            door_entity = door_candidates[0] if door_candidates else None

        battery_entity: HomeAssistantEntityState | None = None
        if self._settings.battery_entity_id:
            battery_entity = by_id.get(self._settings.battery_entity_id.strip())
        else:
            battery_candidates = [
                st
                for st in states
                if st.domain == "sensor"
                and (
                    str(st.attributes.get("device_class") or "").lower() == "battery"
                    and (
                        "switchbot" in st.entity_id.lower()
                        or "lock" in st.entity_id.lower()
                        or "front_door" in st.entity_id.lower()
                    )
                )
            ]
            battery_entity = battery_candidates[0] if battery_candidates else None

        availability_entity: HomeAssistantEntityState | None = None
        if self._settings.availability_entity_id:
            availability_entity = by_id.get(self._settings.availability_entity_id.strip())
        elif "input_select.switchbot_lock_ultra_availability" in by_id:
            availability_entity = by_id["input_select.switchbot_lock_ultra_availability"]

        return DiscoveredSwitchBotEntities(
            lock_entity=lock_entity,
            door_entity=door_entity,
            battery_entity=battery_entity,
            availability_entity=availability_entity,
            all_entities=tuple(states),
        )

    async def subscribe_state_changed(
        self,
        *,
        on_connected: Callable[[], Any] | None = None,
        on_heartbeat: Callable[[datetime], Any] | None = None,
    ) -> AsyncIterator[HomeAssistantStateChangedEvent]:
        """Connect over local WebSocket, authenticate, and yield ``state_changed`` events."""
        base, token = self.validate_configured()
        ws_url = self._gateway.derive_websocket_url(base, path="/api/websocket")
        self._closed = False

        session = await asyncio.wait_for(
            self._ws_factory.connect(
                ws_url,
                timeout_sec=self._settings.connect_timeout_sec,
                verify_tls=self._settings.verify_tls,
            ),
            timeout=self._settings.connect_timeout_sec,
        )
        self._active_ws = session
        msg_id = 1
        try:
            hello = await asyncio.wait_for(
                session.recv_json(),
                timeout=self._settings.connect_timeout_sec,
            )
            if hello.get("type") != "auth_required":
                raise HomeAssistantConnectionError(
                    f"Unexpected WebSocket handshake frame: {hello.get('type')}",
                    error_code="HA_WS_PROTOCOL_ERROR",
                )

            await session.send_json(
                {
                    "type": "auth",
                    "access_token": token.get_secret_value().strip(),
                }
            )
            auth_reply = await asyncio.wait_for(
                session.recv_json(),
                timeout=self._settings.connect_timeout_sec,
            )
            reply_type = auth_reply.get("type")
            if reply_type == "auth_invalid":
                raise HomeAssistantAuthError("Home Assistant WebSocket rejected token.")
            if reply_type != "auth_ok":
                raise HomeAssistantConnectionError(
                    f"Unexpected WebSocket auth response: {reply_type}",
                    error_code="HA_WS_PROTOCOL_ERROR",
                )

            sub_id = msg_id
            msg_id += 1
            await session.send_json(
                {
                    "id": sub_id,
                    "type": "subscribe_events",
                    "event_type": "state_changed",
                }
            )
            sub_ack = await asyncio.wait_for(
                session.recv_json(),
                timeout=self._settings.request_timeout_sec,
            )
            if sub_ack.get("type") != "result" or not sub_ack.get("success", False):
                raise HomeAssistantConnectionError(
                    "Home Assistant rejected state_changed subscription.",
                    error_code="HA_WS_SUBSCRIBE_FAILED",
                )

            if on_connected is not None:
                res = on_connected()
                if asyncio.iscoroutine(res):
                    await res
            if on_heartbeat is not None:
                hb_res = on_heartbeat(self._utc_now_fn())
                if asyncio.iscoroutine(hb_res):
                    await hb_res

            while not self._closed:
                try:
                    frame = await asyncio.wait_for(
                        session.recv_json(),
                        timeout=self._settings.ws_heartbeat_interval_sec,
                    )
                except TimeoutError:
                    ping_id = msg_id
                    msg_id += 1
                    await session.send_json({"id": ping_id, "type": "ping"})
                    pong = await asyncio.wait_for(
                        session.recv_json(),
                        timeout=self._settings.connect_timeout_sec,
                    )
                    if pong.get("type") != "pong":
                        raise HomeAssistantConnectionError(
                            "Missing Home Assistant WebSocket pong heartbeat.",
                            error_code="HA_WS_HEARTBEAT_TIMEOUT",
                        ) from None
                    if on_heartbeat is not None:
                        hb_res = on_heartbeat(self._utc_now_fn())
                        if asyncio.iscoroutine(hb_res):
                            await hb_res
                    continue

                frame_type = frame.get("type")
                if frame_type == "pong":
                    if on_heartbeat is not None:
                        hb_res = on_heartbeat(self._utc_now_fn())
                        if asyncio.iscoroutine(hb_res):
                            await hb_res
                    continue
                if frame_type != "event":
                    continue

                parsed = parse_ws_state_changed_frame(frame, fallback_now=self._utc_now_fn())
                if parsed is not None:
                    yield parsed
                else:
                    log_diagnostic(
                        logger,
                        logging.WARNING,
                        "door_event_processed",
                        fields={"outcome": "rejected", "error_code": "INVALID_HA_PAYLOAD"},
                    )
        finally:
            if self._active_ws is session:
                self._active_ws = None
            with contextlib.suppress(Exception):
                await session.close()

    async def close(self) -> None:
        """Close any active WebSocket session gracefully."""
        self._closed = True
        session = self._active_ws
        self._active_ws = None
        if session is not None:
            with contextlib.suppress(Exception):
                await session.close()


def parse_ws_state_changed_frame(
    frame: Mapping[str, Any],
    *,
    fallback_now: datetime | None = None,
) -> HomeAssistantStateChangedEvent | None:
    """Validate and parse a Home Assistant WS ``event`` frame into ``state_changed``."""
    raw_event = frame.get("event")
    if not isinstance(raw_event, Mapping):
        return None
    if raw_event.get("event_type") != "state_changed":
        return None
    data = raw_event.get("data")
    if not isinstance(data, Mapping):
        return None
    entity_id = data.get("entity_id")
    if not isinstance(entity_id, str) or "." not in entity_id:
        return None

    time_fired_raw = raw_event.get("time_fired")
    parsed_fired = parse_ha_timestamp(time_fired_raw)
    if time_fired_raw is not None and parsed_fired is None:
        return None
    time_fired = parsed_fired or (fallback_now or datetime.now(tz=UTC))

    new_raw = data.get("new_state")
    old_raw = data.get("old_state")
    new_state: HomeAssistantEntityState | None = None
    old_state: HomeAssistantEntityState | None = None
    try:
        if new_raw is not None:
            if not isinstance(new_raw, Mapping):
                return None
            new_state = parse_ha_state_object(new_raw)
        if old_raw is not None:
            if not isinstance(old_raw, Mapping):
                return None
            old_state = parse_ha_state_object(old_raw)
    except ValueError:
        return None

    ctx = raw_event.get("context")
    ctx_id = ctx.get("id") if isinstance(ctx, Mapping) else None
    event_id = (
        str(ctx_id).strip()
        if isinstance(ctx_id, str) and ctx_id.strip()
        else f"ha-{entity_id}-{int(time_fired.timestamp() * 1000)}"
    )

    return HomeAssistantStateChangedEvent(
        event_id=event_id,
        entity_id=entity_id.strip(),
        new_state=new_state,
        old_state=old_state,
        time_fired_utc=time_fired,
    )
