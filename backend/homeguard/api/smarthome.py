"""Authenticated Smart Home Control Centre & Automation API routes (/api/v1/smart-home/*)."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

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
from homeguard.smarthome import (
    SmartAutomationTrigger,
    SmartCommandName,
    SmartDeviceCommand,
    SmartDeviceProvider,
    SmartDeviceType,
    SmartHomeAutomationEngine,
    SmartHomeCommandError,
    SmartHomeController,
)

router = APIRouter(prefix="/api/v1/smart-home", tags=["smart-home"])

_PERM_ADMIN_STEP_UP = require_permission(PermissionDomain.ACCOUNT_AND_SECURITY, mutate=True)
_DEP_AUTH = Annotated[AuthSession, Depends(require_authenticated_session)]
_DEP_CSRF = Annotated[AuthSession, Depends(require_csrf)]
_DEP_ADMIN_WRITE = Annotated[AuthSession, Depends(_PERM_ADMIN_STEP_UP)]


def _get_controller(request: Request) -> SmartHomeController:
    ctrl = getattr(request.app.state, "smart_home_controller", None)
    if not isinstance(ctrl, SmartHomeController):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SmartHomeController not initialized.",
        )
    return ctrl


def _get_automation(request: Request) -> SmartHomeAutomationEngine:
    auto = getattr(request.app.state, "smart_home_automation", None)
    if not isinstance(auto, SmartHomeAutomationEngine):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SmartHomeAutomationEngine not initialized.",
        )
    return auto


class RegisterDeviceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_entity_id: str = Field(min_length=3, max_length=128)
    name: str = Field(min_length=1, max_length=120)
    room: str = Field(default="General", min_length=1, max_length=64)
    device_type: SmartDeviceType
    provider: SmartDeviceProvider
    capabilities: list[str] = Field(default_factory=list)


class DeviceCommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: SmartCommandName
    brightness_pct: int | None = Field(default=None, ge=0, le=100)
    color_temp_kelvin: int | None = Field(default=None, ge=1800, le=6500)
    mark_manual_override: bool = True


class RoomLightingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: SmartCommandName
    brightness_pct: int | None = Field(default=None, ge=0, le=100)
    color_temp_kelvin: int | None = Field(default=None, ge=1800, le=6500)


class DevicePermissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caregiver_controllable: bool | None = None
    automation_allowed: bool | None = None


class RoomPermissionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    automation_enabled: bool | None = None
    caregiver_control_allowed: bool | None = None
    max_brightness_pct: int | None = Field(default=None, ge=1, le=100)
    emergency_override_allowed: bool | None = None


class UpdateAutomationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    target_room: str | None = Field(default=None, max_length=64)
    target_device_id: str | None = Field(default=None, max_length=128)
    action_payload: dict[str, Any] | None = None
    respect_manual_override: bool | None = None


@router.get("/overview")
async def get_smart_home_overview(
    request: Request,
    _session: _DEP_AUTH,
    sync: bool = Query(default=False),
) -> dict[str, Any]:
    """Return room-grouped devices, capabilities, connectivity, permissions, & history."""
    ctrl = _get_controller(request)
    try:
        overview = await ctrl.get_overview(sync=sync)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return asdict(overview)


@router.post("/sync")
async def sync_smart_home_devices(
    request: Request,
    _session: _DEP_CSRF,
) -> dict[str, Any]:
    """Synchronize live device states across Home Assistant, Matter, & simulator adapters."""
    ctrl = _get_controller(request)
    auto = _get_automation(request)
    try:
        overview = await ctrl.get_overview(sync=True)
        await auto.reconcile_device_health_exceptions()
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    await refresh_intelligence_context(request, trigger="smart_home_synced")
    return asdict(overview)


@router.post("/devices/register", status_code=status.HTTP_201_CREATED)
async def register_smart_device(
    payload: RegisterDeviceRequest,
    request: Request,
    session: _DEP_ADMIN_WRITE,
) -> dict[str, Any]:
    """Explicitly register a smart-home device under parent authorization."""
    ctrl = _get_controller(request)
    try:
        dev = await asyncio.to_thread(
            ctrl.repository.register_manual_device,
            external_entity_id=payload.external_entity_id,
            name=payload.name,
            room=payload.room,
            device_type=payload.device_type,
            provider=payload.provider,
            capabilities=payload.capabilities,
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    return asdict(dev)


@router.post("/devices/{device_id}/command")
async def command_smart_device(
    device_id: str,
    payload: DeviceCommandRequest,
    request: Request,
    session: _DEP_CSRF,
) -> dict[str, Any]:
    """Execute a capability-verified & permission-enforced device command."""
    ctrl = _get_controller(request)
    auto = _get_automation(request)
    try:
        updated = await ctrl.execute_device_command(
            device_id=device_id,
            command=SmartDeviceCommand(
                action=payload.action,
                brightness_pct=payload.brightness_pct,
                color_temp_kelvin=payload.color_temp_kelvin,
            ),
            actor_id=session.account_id,
            actor_role=session.role,
            is_automation=False,
            mark_manual_override=payload.mark_manual_override,
        )
    except SmartHomeCommandError as exc:
        await auto.reconcile_device_health_exceptions()
        await refresh_intelligence_context(request, trigger="smart_home_command_failed")
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage error: {exc.error_code}",
        ) from exc
    await auto.reconcile_device_health_exceptions()
    return {"device": asdict(updated), "overview": asdict(await ctrl.get_overview(sync=False))}


@router.post("/rooms/{room}/lighting")
async def control_room_lighting(
    room: str,
    payload: RoomLightingRequest,
    request: Request,
    session: _DEP_CSRF,
) -> dict[str, Any]:
    """Control all online lights in a room as a synchronized lighting group."""
    ctrl = _get_controller(request)
    try:
        res = await ctrl.control_room_lighting(
            room=room,
            command=SmartDeviceCommand(
                action=payload.action,
                brightness_pct=payload.brightness_pct,
                color_temp_kelvin=payload.color_temp_kelvin,
            ),
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except SmartHomeCommandError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {
        "room": res["room"],
        "updated": [asdict(d) for d in res["updated"]],
        "errors": res["errors"],
        "overview": asdict(await ctrl.get_overview(sync=False)),
    }


@router.post("/devices/{device_id}/override/clear")
async def clear_device_manual_override(
    device_id: str,
    request: Request,
    session: _DEP_CSRF,
) -> dict[str, Any]:
    """Clear an active parent manual lighting override flag so schedules resume."""
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Admin Parent can clear manual overrides.",
        )
    ctrl = _get_controller(request)
    try:
        updated = await ctrl.clear_manual_override(
            device_id=device_id,
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except SmartHomeCommandError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {"device": asdict(updated), "overview": asdict(await ctrl.get_overview(sync=False))}


@router.put("/devices/{device_id}/permissions")
async def update_device_permissions(
    device_id: str,
    payload: DevicePermissionRequest,
    request: Request,
    session: _DEP_ADMIN_WRITE,
) -> dict[str, Any]:
    """Update per-device caregiver & automation permissions under parent step-up."""
    ctrl = _get_controller(request)
    try:
        updated = await asyncio.to_thread(
            ctrl.repository.update_device_permissions,
            device_id=device_id,
            caregiver_controllable=payload.caregiver_controllable,
            automation_allowed=payload.automation_allowed,
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"device": asdict(updated), "overview": asdict(await ctrl.get_overview(sync=False))}


@router.put("/rooms/{room}/permissions")
async def update_room_permissions(
    room: str,
    payload: RoomPermissionRequest,
    request: Request,
    session: _DEP_ADMIN_WRITE,
) -> dict[str, Any]:
    """Update room-level permissions, brightness caps, & emergency overrides."""
    ctrl = _get_controller(request)
    updated = await asyncio.to_thread(
        ctrl.repository.upsert_room_permission,
        room=room,
        automation_enabled=payload.automation_enabled,
        caregiver_control_allowed=payload.caregiver_control_allowed,
        max_brightness_pct=payload.max_brightness_pct,
        emergency_override_allowed=payload.emergency_override_allowed,
        actor_id=session.account_id,
        actor_role=session.role,
    )
    return {"permission": asdict(updated), "overview": asdict(await ctrl.get_overview(sync=False))}


@router.put("/automations/{rule_id}")
async def update_automation_rule(
    rule_id: str,
    payload: UpdateAutomationRequest,
    request: Request,
    session: _DEP_ADMIN_WRITE,
) -> dict[str, Any]:
    """Enable, disable, or update a parent-approved smart-home automation rule."""
    ctrl = _get_controller(request)
    try:
        updated = await asyncio.to_thread(
            ctrl.repository.update_automation_rule,
            rule_id=rule_id,
            enabled=payload.enabled,
            target_room=payload.target_room,
            target_device_id=payload.target_device_id,
            action_payload=payload.action_payload,
            respect_manual_override=payload.respect_manual_override,
            actor_id=session.account_id,
            actor_role=session.role,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return {"rule": asdict(updated), "overview": asdict(await ctrl.get_overview(sync=False))}


@router.post("/automations/{trigger_type}/trigger")
async def trigger_smart_automation(
    trigger_type: SmartAutomationTrigger,
    request: Request,
    session: _DEP_CSRF,
) -> dict[str, Any]:
    """Trigger enabled smart-home rules for a household scenario (ADMIN_PARENT only)."""
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Admin Parent can trigger smart-home automations manually.",
        )
    ctrl = _get_controller(request)
    auto = _get_automation(request)
    outcomes = await auto.execute_trigger(
        trigger_type,
        context_note=f"parent_triggered:{session.account_id}",
    )
    await auto.reconcile_device_health_exceptions()
    await refresh_intelligence_context(request, trigger=f"smart_auto_{trigger_type.lower()}")
    return {
        "trigger_type": trigger_type,
        "outcomes": outcomes,
        "overview": asdict(await ctrl.get_overview(sync=False)),
    }
