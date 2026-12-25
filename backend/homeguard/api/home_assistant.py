"""Authenticated Home Assistant REST/WebSocket lifecycle & entity routes."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import asdict
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict

from homeguard.adapters.home_assistant import (
    HomeAssistantAuthError,
    HomeAssistantClientError,
    HomeAssistantConnectionError,
    HomeAssistantEntityNotFoundError,
    HomeAssistantIntegrationService,
    HomeAssistantWorkflowEngine,
)
from homeguard.api.intelligence import refresh_intelligence_context
from homeguard.domain.enums import Role
from homeguard.persistence import PersistenceError
from homeguard.security.dependencies import (
    require_authenticated_session,
    require_csrf,
    require_permission,
)
from homeguard.security.rbac import PermissionDomain
from homeguard.security.sessions import AuthSession
from homeguard.smarthome.models import HaAutomationActionDomain, HaAutomationTriggerType

router = APIRouter(prefix="/api/integrations/home-assistant", tags=["home-assistant-integrations"])

_PERM_ADMIN_STEP_UP = require_permission(PermissionDomain.ACCOUNT_AND_SECURITY, mutate=True)
_DEP_AUTH = Annotated[AuthSession, Depends(require_authenticated_session)]
_DEP_CSRF = Annotated[AuthSession, Depends(require_csrf)]
_DEP_ADMIN_STEP_UP = Annotated[AuthSession, Depends(_PERM_ADMIN_STEP_UP)]


def _get_ha_service(request: Request) -> HomeAssistantIntegrationService:
    svc = getattr(request.app.state, "home_assistant_integration", None)
    if not isinstance(svc, HomeAssistantIntegrationService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="HomeAssistantIntegrationService not initialized.",
        )
    return svc


def _require_admin_parent(session: _DEP_CSRF) -> AuthSession:
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Admin Parent can manage Home Assistant connectivity.",
        )
    return session


class HaSwitchAllowlistRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed: bool


class HaBatchAllowlistRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entity_ids: list[str]
    allowed: bool = True


class HaSwitchControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["turn_on", "turn_off", "toggle"]


class HaLightControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["turn_on", "turn_off", "toggle"]
    brightness_pct: int | None = None
    color_temp_kelvin: int | None = None
    rgb_color: list[int] | None = None
    hs_color: list[float] | None = None
    effect: str | None = None
    transition: float | None = None


class HaClimateControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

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
    ]
    hvac_mode: str | None = None
    temperature: float | None = None
    target_temp_low: float | None = None
    target_temp_high: float | None = None
    fan_mode: str | None = None
    swing_mode: str | None = None
    swing_horizontal_mode: str | None = None
    preset_mode: str | None = None
    humidity: int | None = None


class HaCameraControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "turn_on",
        "turn_off",
        "enable_motion_detection",
        "disable_motion_detection",
    ]


class HaLockControlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["lock", "unlock"]
    confirm_sensitive: bool = False


class HaSafetyAckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = None


class HaAutomationRuleUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rule_id: str | None = None
    name: str
    purpose: str = "ROOM_COMFORT"
    trigger_type: HaAutomationTriggerType
    target_entity_id: str
    target_room: str = "Home"
    action_domain: HaAutomationActionDomain
    action_name: str
    action_params: dict[str, Any] = {}
    conditions: dict[str, Any] = {}
    enabled: bool = False
    require_parent_auth: bool = True
    cooldown_seconds: int = 300
    notify_on_execution: bool = True
    notify_on_failure: bool = True


def _get_ha_workflows(request: Request) -> HomeAssistantWorkflowEngine:
    wf = getattr(request.app.state, "home_assistant_workflows", None)
    if not isinstance(wf, HomeAssistantWorkflowEngine):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="HomeAssistantWorkflowEngine not initialized.",
        )
    return wf


def _raise_ha_http_error(exc: HomeAssistantClientError) -> Any:
    if isinstance(exc, HomeAssistantEntityNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, HomeAssistantAuthError):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    if isinstance(exc, HomeAssistantConnectionError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    if exc.error_code in {
        "HA_DEVICE_NOT_ALLOWLISTED",
        "HA_PARENT_REQUIRED",
        "HA_AI_ACTION_PROHIBITED",
    }:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


_DEP_ADMIN_CSRF = Annotated[AuthSession, Depends(_require_admin_parent)]


@router.get("/status")
async def get_home_assistant_status(
    request: Request,
    _session: _DEP_AUTH,
) -> dict[str, Any]:
    """Return live Home Assistant connection health, entities, sensors & last event."""
    svc = _get_ha_service(request)
    return asdict(svc.get_snapshot())


@router.get("/events")
async def get_home_assistant_events(
    request: Request,
    _session: _DEP_AUTH,
) -> dict[str, Any]:
    """Return normalized Home Assistant WebSocket & switch control events."""
    svc = _get_ha_service(request)
    snap = svc.get_snapshot()
    smart_ctrl = getattr(request.app.state, "smart_home_controller", None)
    device_events: list[dict[str, Any]] = []
    if smart_ctrl is not None:
        all_ev = smart_ctrl.repository.list_recent_events(limit=40)
        device_events = [
            asdict(ev)
            for ev in all_ev
            if ev.source.startswith("HOME_ASSISTANT") or ev.event_type.startswith("HA_")
        ]
    return {
        "connection_status": snap.connection_status,
        "connected": snap.connected,
        "ws_active": snap.ws_active,
        "instance_url": snap.instance_url,
        "last_event_received": asdict(snap.last_event_received)
        if snap.last_event_received is not None
        else None,
        "events": [asdict(ev) for ev in snap.recent_events],
        "device_events": device_events,
        "relevant_sensors": [asdict(s) for s in snap.relevant_sensors],
    }


@router.get("/switches")
async def list_home_assistant_switches(
    request: Request,
    _session: _DEP_AUTH,
    sync: bool = False,
) -> dict[str, Any]:
    """Discover and return Home Assistant switch entities (including Meross MSS110)."""
    svc = _get_ha_service(request)
    if sync:
        await svc.discover_switches()
    snap = svc.get_snapshot()
    return {
        "connection_status": snap.connection_status,
        "connected": snap.connected,
        "configured": snap.configured,
        "meross_entity_id": snap.meross_entity_id,
        "allowed_switch_entity_ids": snap.allowed_switch_entity_ids,
        "switches": [asdict(s) for s in snap.switches],
        "last_error_code": snap.last_error_code,
        "last_error_detail": snap.last_error_detail,
    }


@router.get("/switches/{entity_id}")
async def get_home_assistant_switch_state(
    entity_id: str,
    request: Request,
    _session: _DEP_AUTH,
) -> dict[str, Any]:
    """Read live state of a specific Home Assistant switch entity cleanly."""
    svc = _get_ha_service(request)
    try:
        sw = await svc.read_switch_state(entity_id)
    except HomeAssistantEntityNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except HomeAssistantAuthError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except HomeAssistantConnectionError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except HomeAssistantClientError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return asdict(sw)


@router.post("/switches/{entity_id}/allowlist")
async def update_home_assistant_switch_allowlist(
    entity_id: str,
    payload: HaSwitchAllowlistRequest,
    request: Request,
    session: _DEP_ADMIN_STEP_UP,
) -> dict[str, Any]:
    """Parent-only explicit allowlist toggle for a discovered HA switch entity."""
    svc = _get_ha_service(request)
    try:
        snap = svc.set_switch_allowlisted(
            entity_id=entity_id,
            allowed=payload.allowed,
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except (HomeAssistantClientError, PersistenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return asdict(snap)


@router.post("/switches/{entity_id}/control")
async def control_home_assistant_switch(
    entity_id: str,
    payload: HaSwitchControlRequest,
    request: Request,
    session: _DEP_ADMIN_STEP_UP,
) -> dict[str, Any]:
    """Execute explicitly parent-authorized switch.turn_on / switch.turn_off via HA REST API."""
    svc = _get_ha_service(request)
    try:
        updated = await svc.execute_switch_action(
            entity_id=entity_id,
            action=payload.action,
            actor_id=session.account_id,
            actor_role=session.role,
            initiated_by_ai=False,
        )
    except HomeAssistantClientError as exc:
        _raise_ha_http_error(exc)
    return {"switch": asdict(updated), "snapshot": asdict(svc.get_snapshot())}


@router.get("/climate")
async def list_home_assistant_climate(
    request: Request,
    _session: _DEP_AUTH,
    sync: bool = False,
) -> dict[str, Any]:
    """Return discovered Home Assistant climate devices (PIANO_ROOM, OFFICE_ROOM, LIVING_ROOM)."""
    svc = _get_ha_service(request)
    if sync:
        await svc.synchronize_entities()
    snap = svc.get_snapshot()
    return {
        "connection_status": snap.connection_status,
        "connected": snap.connected,
        "climates": [asdict(c) for c in snap.climates],
        "environment": asdict(snap.environment) if snap.environment is not None else None,
        "allowed_entity_ids": snap.allowed_entity_ids,
    }


@router.get("/telemetry")
async def get_home_assistant_telemetry(
    request: Request,
    _session: _DEP_AUTH,
    sync: bool = False,
) -> dict[str, Any]:
    """Return aggregated environment, energy (kW/kWh), weather, rooms, lights & cameras."""
    svc = _get_ha_service(request)
    if sync:
        await svc.synchronize_entities()
    snap = svc.get_snapshot()
    return {
        "connection_status": snap.connection_status,
        "connected": snap.connected,
        "environment": asdict(snap.environment) if snap.environment is not None else None,
        "weather": asdict(snap.weather) if snap.weather is not None else None,
        "rooms": [asdict(r) for r in snap.rooms],
        "sensors": [asdict(s) for s in snap.sensors],
        "climates": [asdict(c) for c in snap.climates],
        "lights": [asdict(lt) for lt in snap.lights],
        "cameras": [asdict(cam) for cam in snap.cameras],
        "switches": [asdict(sw) for sw in snap.switches],
        "last_sync_at_utc": snap.last_sync_at_utc,
    }


@router.post("/entities/allowlist-batch")
async def update_home_assistant_entities_allowlist_batch(
    payload: HaBatchAllowlistRequest,
    request: Request,
    session: _DEP_ADMIN_STEP_UP,
) -> dict[str, Any]:
    """Parent-only batch allowlist for non-lock HA entities (climate/light/switch)."""
    svc = _get_ha_service(request)
    try:
        snap = svc.set_entities_allowlisted_batch(
            entity_ids=payload.entity_ids,
            allowed=payload.allowed,
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except (HomeAssistantClientError, PersistenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return asdict(snap)


@router.post("/entities/{entity_id}/allowlist")
async def update_home_assistant_entity_allowlist(
    entity_id: str,
    payload: HaSwitchAllowlistRequest,
    request: Request,
    session: _DEP_ADMIN_STEP_UP,
) -> dict[str, Any]:
    """Parent-only explicit allowlist toggle for HA switch/climate/light/lock entities."""
    svc = _get_ha_service(request)
    try:
        snap = svc.set_entity_allowlisted(
            entity_id=entity_id,
            allowed=payload.allowed,
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except (HomeAssistantClientError, PersistenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return asdict(snap)


@router.post("/climate/{entity_id}/control")
async def control_home_assistant_climate(
    entity_id: str,
    payload: HaClimateControlRequest,
    request: Request,
    session: _DEP_ADMIN_STEP_UP,
) -> dict[str, Any]:
    """Execute explicitly parent-authorized climate action across all supported features."""
    svc = _get_ha_service(request)
    try:
        updated = await svc.execute_climate_action(
            entity_id=entity_id,
            action=payload.action,
            actor_id=session.account_id,
            actor_role=session.role,
            hvac_mode=payload.hvac_mode,
            temperature=payload.temperature,
            target_temp_low=payload.target_temp_low,
            target_temp_high=payload.target_temp_high,
            fan_mode=payload.fan_mode,
            swing_mode=payload.swing_mode,
            swing_horizontal_mode=payload.swing_horizontal_mode,
            preset_mode=payload.preset_mode,
            humidity=payload.humidity,
            initiated_by_ai=False,
        )
    except HomeAssistantClientError as exc:
        _raise_ha_http_error(exc)
    return {"climate": asdict(updated), "snapshot": asdict(svc.get_snapshot())}


@router.post("/lights/{entity_id}/control")
async def control_home_assistant_light(
    entity_id: str,
    payload: HaLightControlRequest,
    request: Request,
    session: _DEP_ADMIN_STEP_UP,
) -> dict[str, Any]:
    """Execute explicitly parent-authorized HA light action across supported capabilities."""
    svc = _get_ha_service(request)
    try:
        updated = await svc.execute_light_action(
            entity_id=entity_id,
            action=payload.action,
            actor_id=session.account_id,
            actor_role=session.role,
            brightness_pct=payload.brightness_pct,
            color_temp_kelvin=payload.color_temp_kelvin,
            rgb_color=payload.rgb_color,
            hs_color=payload.hs_color,
            effect=payload.effect,
            transition=payload.transition,
            initiated_by_ai=False,
        )
    except HomeAssistantClientError as exc:
        _raise_ha_http_error(exc)
    return {"light": asdict(updated), "snapshot": asdict(svc.get_snapshot())}


@router.post("/test")
async def test_home_assistant_connection(
    request: Request,
    _session: _DEP_ADMIN_CSRF,
) -> dict[str, Any]:
    """Verify live REST /api/, /api/config, and /api/states using backend token."""
    svc = _get_ha_service(request)
    result = await svc.test_connection()
    await refresh_intelligence_context(request, trigger="ha_connection_tested")
    return {**result, "snapshot": asdict(svc.get_snapshot())}


@router.post("/locks/{entity_id}/control")
async def control_home_assistant_lock(
    entity_id: str,
    payload: HaLockControlRequest,
    request: Request,
    session: _DEP_ADMIN_STEP_UP,
) -> dict[str, Any]:
    """Execute Step-Up + CSRF + confirmed parent SwitchBot Lock Ultra operation."""
    svc = _get_ha_service(request)
    try:
        updated, verification_stage = await svc.execute_lock_action(
            entity_id=entity_id,
            action=payload.action,
            actor_id=session.account_id,
            actor_role=session.role,
            confirm_sensitive=payload.confirm_sensitive,
            initiated_by_ai=False,
        )
    except HomeAssistantClientError as exc:
        _raise_ha_http_error(exc)
    await refresh_intelligence_context(request, trigger="ha_lock_controlled")
    return {
        "lock": asdict(updated),
        "verification_stage": verification_stage,
        "snapshot": asdict(svc.get_snapshot()),
    }


@router.post("/safety-alerts/{alert_key:path}/acknowledge")
async def acknowledge_home_assistant_safety_alert(
    alert_key: str,
    payload: HaSafetyAckRequest,
    request: Request,
    session: _DEP_ADMIN_CSRF,
) -> dict[str, Any]:
    """Acknowledge an active Home Assistant safety or sensor alert cleanly."""
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Admin Parent can acknowledge Home Assistant safety alerts.",
        )
    svc = _get_ha_service(request)
    try:
        alert = svc.acknowledge_safety_alert(
            alert_key=alert_key,
            actor_id=session.account_id,
            actor_role=session.role,
            note=payload.note,
        )
    except HomeAssistantClientError as exc:
        _raise_ha_http_error(exc)
    return {"alert": asdict(alert), "snapshot": asdict(svc.get_snapshot())}


@router.get("/automations")
async def list_home_assistant_automations(
    request: Request,
    _session: _DEP_AUTH,
) -> dict[str, Any]:
    """List HA workflow rules, verification history, & real departure/bedtime summary."""
    svc = _get_ha_service(request)
    wf = _get_ha_workflows(request)
    snap = svc.get_snapshot()
    return {
        "rules": snap.automation_rules,
        "executions": snap.automation_executions,
        "workflow_summary": wf.build_workflow_summary(snap),
    }


@router.post("/automations")
async def upsert_home_assistant_automation(
    payload: HaAutomationRuleUpsertRequest,
    request: Request,
    session: _DEP_ADMIN_STEP_UP,
) -> dict[str, Any]:
    """Create or update a parent-configured HA workflow rule."""
    svc = _get_ha_service(request)
    repo = getattr(request.app.state, "smart_home_repository", None)
    if repo is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SmartHome repository unavailable.",
        )
    try:
        rule = repo.upsert_ha_automation_rule(
            rule_id=payload.rule_id,
            name=payload.name,
            purpose=payload.purpose,
            trigger_type=payload.trigger_type,
            target_entity_id=payload.target_entity_id,
            target_room=payload.target_room,
            action_domain=payload.action_domain,
            action_name=payload.action_name,
            action_params=payload.action_params,
            conditions=payload.conditions,
            enabled=payload.enabled,
            require_parent_auth=payload.require_parent_auth,
            cooldown_seconds=payload.cooldown_seconds,
            notify_on_execution=payload.notify_on_execution,
            notify_on_failure=payload.notify_on_failure,
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except (ValueError, PersistenceError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    svc.refresh_workflow_caches()
    return {"rule": asdict(rule), "snapshot": asdict(svc.get_snapshot())}


@router.delete("/automations/{rule_id}")
async def delete_home_assistant_automation(
    rule_id: str,
    request: Request,
    session: _DEP_ADMIN_STEP_UP,
) -> dict[str, Any]:
    """Delete a parent-configured HA workflow rule."""
    svc = _get_ha_service(request)
    repo = getattr(request.app.state, "smart_home_repository", None)
    if repo is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SmartHome repository unavailable.",
        )
    deleted = repo.delete_ha_automation_rule(
        rule_id=rule_id,
        actor_id=session.account_id,
        actor_role=session.role,
    )
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rule not found.")
    svc.refresh_workflow_caches()
    return {"deleted": True, "rule_id": rule_id, "snapshot": asdict(svc.get_snapshot())}


@router.post("/automations/{rule_id}/run")
async def run_home_assistant_automation_rule(
    rule_id: str,
    request: Request,
    session: _DEP_ADMIN_STEP_UP,
) -> dict[str, Any]:
    """Explicitly run a parent-configured HA rule and verify resulting state."""
    svc = _get_ha_service(request)
    wf = _get_ha_workflows(request)
    repo = getattr(request.app.state, "smart_home_repository", None)
    if repo is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SmartHome repository unavailable.",
        )
    rule = next((r for r in repo.list_ha_automation_rules() if r.id == rule_id), None)
    if rule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rule not found.")
    try:
        execution = await wf.execute_rule(
            rule,
            trigger_source="PARENT_MANUAL_RUN",
            actor_id=session.account_id,
            actor_role=session.role,
            force_manual=True,
        )
    except HomeAssistantClientError as exc:
        _raise_ha_http_error(exc)
    return {
        "execution": asdict(execution),
        "snapshot": asdict(svc.get_snapshot()),
    }


@router.post("/workflows/{trigger_type}/run")
async def trigger_home_assistant_workflow(
    trigger_type: HaAutomationTriggerType,
    request: Request,
    session: _DEP_ADMIN_STEP_UP,
) -> dict[str, Any]:
    """Trigger ARRIVAL_CONFIRMED, BEDTIME, DEPARTURE, or climate workflow with verification."""
    svc = _get_ha_service(request)
    wf = _get_ha_workflows(request)
    try:
        result = await wf.trigger_workflow(
            trigger_type=trigger_type,
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except HomeAssistantClientError as exc:
        _raise_ha_http_error(exc)
    await refresh_intelligence_context(request, trigger=f"ha_workflow_{trigger_type.lower()}")
    return {**result, "snapshot": asdict(svc.get_snapshot())}


@router.post("/connect")
async def connect_home_assistant(
    request: Request,
    _session: _DEP_ADMIN_CSRF,
) -> dict[str, Any]:
    """Connect REST sync + authenticated WebSocket state_changed subscription."""
    svc = _get_ha_service(request)
    snap = await svc.connect()
    await refresh_intelligence_context(request, trigger="ha_connected")
    return asdict(snap)


@router.post("/sync")
async def sync_home_assistant_entities(
    request: Request,
    _session: _DEP_ADMIN_CSRF,
) -> dict[str, Any]:
    """Synchronize live Home Assistant entities, sensors, & config metadata."""
    svc = _get_ha_service(request)
    snap = await svc.synchronize_entities()
    smart_ctrl = getattr(request.app.state, "smart_home_controller", None)
    if smart_ctrl is not None:
        with suppress(Exception):
            await smart_ctrl.get_overview(sync=True)
    await refresh_intelligence_context(request, trigger="ha_entities_synced")
    return asdict(snap)


@router.post("/disconnect")
async def disconnect_home_assistant(
    request: Request,
    _session: _DEP_ADMIN_CSRF,
) -> dict[str, Any]:
    """Gracefully stop active Home Assistant WebSocket stream cleanly."""
    svc = _get_ha_service(request)
    snap = await svc.disconnect()
    await refresh_intelligence_context(request, trigger="ha_disconnected")
    return asdict(snap)
