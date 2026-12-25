"""Authenticated Family, Chores, Resources, Home Operations, Gateway, & Companion routes."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from homeguard.adapters.door.home_assistant_adapter import resolve_door_device_telemetry
from homeguard.adapters.home_assistant import (
    HomeAssistantAdapter,
    HomeAssistantClientError,
    HomeAssistantControlError,
    HomeAssistantIntegrationService,
)
from homeguard.companion import CompanionService, HorizonSelector
from homeguard.domain.enums import Role, VerificationStatus
from homeguard.gateway import EgressBlockedError, IntegrationGateway
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.household_repository import (
    AnnouncementAudience,
    ChoreRecurrence,
    HouseholdRepository,
    ImportantDateCategory,
    MemberRole,
    MemoryCategory,
    ResourceCategory,
    VisibilityScope,
)
from homeguard.persistence.nas_storage import QnapNasError, QnapNasStorageService, VaultCategory
from homeguard.security.dependencies import (
    get_session_store,
    require_authenticated_session,
    require_csrf,
    require_permission,
)
from homeguard.security.rbac import PermissionDomain
from homeguard.security.sessions import AuthSession

router = APIRouter(prefix="/api/v1", tags=["household"])

_PERM_ROUTINE_MODIFY = require_permission(PermissionDomain.ROUTINE_MODIFY, mutate=True)
_PERM_ACCOUNT_WRITE = require_permission(PermissionDomain.ACCOUNT_AND_SECURITY, mutate=True)
_PERM_BACKUP_RECOVERY = require_permission(PermissionDomain.BACKUP_AND_RECOVERY, mutate=True)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client is not None else "127.0.0.1"


def _require_admin_basic(
    session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
    _: None = Depends(require_csrf),
) -> AuthSession:
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Admin Parent can perform this household management action.",
        )
    return session


def _get_household_repo(request: Request) -> HouseholdRepository:
    repo = getattr(request.app.state, "household_repository", None)
    if not isinstance(repo, HouseholdRepository):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="HouseholdRepository not initialized.",
        )
    return repo


def _get_ha_adapter(request: Request) -> HomeAssistantAdapter:
    adapter = getattr(request.app.state, "home_assistant_adapter", None)
    if not isinstance(adapter, HomeAssistantAdapter):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="HomeAssistantAdapter not initialized.",
        )
    return adapter


def _get_companion(request: Request) -> CompanionService:
    svc = getattr(request.app.state, "companion_service", None)
    if not isinstance(svc, CompanionService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="CompanionService not initialized.",
        )
    return svc


def _get_gateway(request: Request) -> IntegrationGateway:
    gw = getattr(request.app.state, "integration_gateway", None)
    if not isinstance(gw, IntegrationGateway):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="IntegrationGateway not initialized.",
        )
    return gw


def _get_nas_service(request: Request) -> QnapNasStorageService:
    svc = getattr(request.app.state, "nas_storage_service", None)
    if not isinstance(svc, QnapNasStorageService):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="QnapNasStorageService not initialized.",
        )
    return svc


class HouseholdProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=100)
    locale: str = Field(default="en-US", min_length=2, max_length=32)
    timezone_name: str = Field(default="Local", min_length=2, max_length=64)


class AddFamilyMemberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: str = Field(min_length=1, max_length=80)
    member_role: MemberRole
    birthday_mm_dd: str | None = Field(default=None, max_length=16)
    preferences: dict[str, Any] = Field(default_factory=dict)
    private_notes: str | None = Field(default=None, max_length=300)
    visibility_scope: VisibilityScope = "HOUSEHOLD_SHARED"


class CreateAnnouncementRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=2, max_length=120)
    body: str = Field(min_length=2, max_length=500)
    audience: AnnouncementAudience = "ALL_MEMBERS"
    pinned: bool = False


class CreateImportantDateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=2, max_length=120)
    date_mm_dd: str = Field(min_length=4, max_length=16)
    full_date_local: str | None = Field(default=None, max_length=16)
    category: ImportantDateCategory = "FAMILY_EVENT"
    member_id: str | None = Field(default=None, max_length=64)
    visibility_scope: VisibilityScope = "HOUSEHOLD_SHARED"


class CreateChoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=2, max_length=120)
    assigned_member_name: str = Field(min_length=1, max_length=80)
    assigned_member_id: str | None = Field(default=None, max_length=64)
    recurrence: ChoreRecurrence = "ONCE"
    weekday: str = Field(default="UNSCHEDULED", max_length=64)
    age_appropriate_note: str | None = Field(default=None, max_length=160)
    due_date_local: str | None = Field(default=None, max_length=16)
    max_reminders: int = Field(default=3, ge=1, le=3)
    recurrence_days: str | None = Field(default=None, max_length=64)
    interval_days: int = Field(default=1, ge=1, le=365)


class CompleteChoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    verification_status: VerificationStatus = VerificationStatus.PARENT_VERIFIED


class UpsertResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    resource_id: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    category: ResourceCategory = "GROCERY"
    quantity: int = Field(default=1, ge=0, le=9999)
    unit: str = Field(default="item", min_length=1, max_length=32)
    low_stock_threshold: int = Field(default=1, ge=0, le=999)
    expires_on_local: str | None = Field(default=None, max_length=16)
    is_recurring: bool = False
    in_shopping_list: bool = False


class AdjustResourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    delta: int = Field(ge=-100, le=100)


class UpsertMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    memory_id: str | None = Field(default=None, max_length=64)
    category: MemoryCategory = "HOUSEHOLD_INSTRUCTION"
    title: str = Field(min_length=2, max_length=120)
    content: str = Field(min_length=2, max_length=600)
    visibility_scope: VisibilityScope = "HOUSEHOLD_SHARED"


class CompanionChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=600)
    member_audience: Literal["parent", "child"] = "parent"


class ControlDeviceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(min_length=2, max_length=64)
    value: int | float | str | None = None


class CreateMaintenanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=2, max_length=120)
    area: str = Field(min_length=2, max_length=80)
    interval_days: int = Field(default=90, ge=1, le=3650)
    next_due_local: str = Field(min_length=8, max_length=16)


class GatewayOfflineRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offline_mode: bool


class ApplyRecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_kind: str = Field(min_length=2, max_length=64)
    action_payload: dict[str, Any] = Field(default_factory=dict)


@router.get("/household/overview")
async def get_household_overview(
    request: Request,
    session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> dict[str, Any]:
    """Return role-filtered Family, Chores, Resources, Memory, & Maintenance state."""
    repo = _get_household_repo(request)
    try:
        def _load() -> dict[str, Any]:
            hh = repo.ensure_default_household()
            return {
                "household": asdict(hh),
                "members": [asdict(m) for m in repo.list_members(caller_role=session.role)],
                "announcements": [
                    asdict(a) for a in repo.list_announcements(caller_role=session.role)
                ],
                "important_dates": [
                    asdict(d) for d in repo.list_important_dates(caller_role=session.role)
                ],
                "chores": [asdict(c) for c in repo.list_chores()],
                "chore_history": [asdict(h) for h in repo.list_chore_history(limit=100)],
                "resources": [asdict(r) for r in repo.list_resources()],
                "memories": [asdict(m) for m in repo.list_memories(caller_role=session.role)],
                "maintenance": [asdict(m) for m in repo.list_maintenance_reminders()],
            }

        return await asyncio.to_thread(_load)
    except PersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Storage unavailable: {exc.error_code}",
        ) from exc


@router.put("/household/profile")
async def update_household_profile(
    payload: HouseholdProfileUpdateRequest,
    request: Request,
    session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    try:
        rec = await asyncio.to_thread(
            repo.upsert_household,
            name=payload.name,
            locale=payload.locale,
            timezone_name=payload.timezone_name,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    return asdict(rec)


@router.post("/household/members", status_code=status.HTTP_201_CREATED)
async def add_family_member(
    payload: AddFamilyMemberRequest,
    request: Request,
    session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    rec = await asyncio.to_thread(
        repo.add_member,
        display_name=payload.display_name,
        member_role=payload.member_role,
        birthday_mm_dd=payload.birthday_mm_dd,
        preferences=payload.preferences,
        private_notes=payload.private_notes,
        visibility_scope=payload.visibility_scope,
        actor_id=session.account_id,
        actor_role=session.role,
        source_ip=_client_ip(request),
    )
    return asdict(rec)


@router.delete("/household/members/{member_id}")
async def remove_family_member(
    member_id: str,
    request: Request,
    session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    try:
        await asyncio.to_thread(
            repo.remove_member,
            member_id=member_id,
            actor_id=session.account_id,
            actor_role=session.role,
            source_ip=_client_ip(request),
        )
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"removed_member_id": member_id}


@router.post("/household/announcements", status_code=status.HTTP_201_CREATED)
async def create_announcement(
    payload: CreateAnnouncementRequest,
    request: Request,
    session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    rec = await asyncio.to_thread(
        repo.create_announcement,
        title=payload.title,
        body=payload.body,
        audience=payload.audience,
        pinned=payload.pinned,
        actor_id=session.account_id,
    )
    return asdict(rec)


@router.post("/household/dates", status_code=status.HTTP_201_CREATED)
async def add_important_date(
    payload: CreateImportantDateRequest,
    request: Request,
    session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    rec = await asyncio.to_thread(
        repo.add_important_date,
        title=payload.title,
        date_mm_dd=payload.date_mm_dd,
        full_date_local=payload.full_date_local,
        category=payload.category,
        member_id=payload.member_id,
        visibility_scope=payload.visibility_scope,
    )
    return asdict(rec)


@router.post("/household/chores", status_code=status.HTTP_201_CREATED)
async def create_chore(
    payload: CreateChoreRequest,
    request: Request,
    _session: AuthSession = Depends(_PERM_ROUTINE_MODIFY),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    rec = await asyncio.to_thread(
        repo.create_chore,
        title=payload.title,
        assigned_member_name=payload.assigned_member_name,
        assigned_member_id=payload.assigned_member_id,
        recurrence=payload.recurrence,
        weekday=payload.weekday,
        age_appropriate_note=payload.age_appropriate_note,
        due_date_local=payload.due_date_local,
        max_reminders=payload.max_reminders,
        recurrence_days=payload.recurrence_days,
        interval_days=payload.interval_days,
    )
    return asdict(rec)


@router.get("/household/chores/history")
async def list_chore_history(
    request: Request,
    _session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    repo = _get_household_repo(request)
    items = await asyncio.to_thread(repo.list_chore_history, limit=limit)
    return [asdict(item) for item in items]


@router.post("/household/chores/{chore_id}/complete")
async def complete_chore(
    chore_id: str,
    request: Request,
    payload: CompleteChoreRequest | None = Body(default=None),  # noqa: B008
    session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
    _: None = Depends(require_csrf),
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    verif = (
        payload.verification_status
        if payload is not None
        else VerificationStatus.PARENT_VERIFIED
    )
    try:
        rec = await asyncio.to_thread(
            repo.complete_chore,
            chore_id=chore_id,
            completed_by=session.username,
            verification_status=verif,
        )
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return asdict(rec)


@router.post("/household/resources", status_code=status.HTTP_201_CREATED)
async def upsert_resource(
    payload: UpsertResourceRequest,
    request: Request,
    _session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
    _: None = Depends(require_csrf),
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    rec = await asyncio.to_thread(
        repo.upsert_resource,
        resource_id=payload.resource_id,
        name=payload.name,
        category=payload.category,
        quantity=payload.quantity,
        unit=payload.unit,
        low_stock_threshold=payload.low_stock_threshold,
        expires_on_local=payload.expires_on_local,
        is_recurring=payload.is_recurring,
        in_shopping_list=payload.in_shopping_list,
    )
    return asdict(rec)


@router.post("/household/resources/{resource_id}/adjust")
async def adjust_resource(
    resource_id: str,
    payload: AdjustResourceRequest,
    request: Request,
    _session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
    _: None = Depends(require_csrf),
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    try:
        rec = await asyncio.to_thread(
            repo.adjust_resource_quantity,
            resource_id=resource_id,
            delta=payload.delta,
        )
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return asdict(rec)


@router.delete("/household/resources/{resource_id}")
async def delete_resource(
    resource_id: str,
    request: Request,
    _session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    try:
        await asyncio.to_thread(repo.delete_resource, resource_id=resource_id)
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"deleted_resource_id": resource_id}


@router.post("/household/memories", status_code=status.HTTP_201_CREATED)
async def upsert_memory(
    payload: UpsertMemoryRequest,
    request: Request,
    session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    rec = await asyncio.to_thread(
        repo.upsert_memory,
        memory_id=payload.memory_id,
        owner_account_id=session.account_id,
        category=payload.category,
        title=payload.title,
        content=payload.content,
        visibility_scope=payload.visibility_scope,
    )
    return asdict(rec)


@router.delete("/household/memories/{memory_id}")
async def delete_memory(
    memory_id: str,
    request: Request,
    _session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    try:
        await asyncio.to_thread(repo.delete_memory, memory_id=memory_id)
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return {"deleted_memory_id": memory_id}


@router.get("/operations/devices")
async def list_operations_devices(
    request: Request,
    _session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> dict[str, Any]:
    """Return Home Assistant connection status & verified devices or simulator fallback."""
    adapter = _get_ha_adapter(request)
    repo = _get_household_repo(request)
    snap, maint, door_tel = await asyncio.gather(
        asyncio.to_thread(adapter.get_snapshot),
        asyncio.to_thread(repo.list_maintenance_reminders),
        resolve_door_device_telemetry(request.app.state),
    )
    return {
        "configured": snap.configured,
        "connected": snap.connected,
        "mode": snap.mode,
        "detail": snap.detail,
        "devices": [asdict(d) for d in snap.devices],
        "maintenance": [asdict(m) for m in maint],
        "door_device": door_tel,
    }


@router.post("/operations/devices/{entity_id}/control")
async def control_operation_device(
    entity_id: str,
    payload: ControlDeviceRequest,
    request: Request,
    session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    if (
        payload.action.lower() in {"lock", "unlock"}
        and not get_session_store(request).has_valid_step_up(session)
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="STEP_UP_REQUIRED",
        )
    adapter = _get_ha_adapter(request)
    try:
        updated = await asyncio.to_thread(
            adapter.control_device,
            entity_id=entity_id,
            action=payload.action,
            value=payload.value,
        )
    except (HomeAssistantControlError, EgressBlockedError) as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if getattr(exc, "error_code", "") == "HA_DEVICE_NOT_FOUND"
            else status.HTTP_409_CONFLICT
        )
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    return asdict(updated)


@router.post("/operations/maintenance", status_code=status.HTTP_201_CREATED)
async def create_maintenance(
    payload: CreateMaintenanceRequest,
    request: Request,
    _session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    rec = await asyncio.to_thread(
        repo.create_maintenance_reminder,
        title=payload.title,
        area=payload.area,
        interval_days=payload.interval_days,
        next_due_local=payload.next_due_local,
    )
    return asdict(rec)


@router.post("/operations/maintenance/{maintenance_id}/complete")
async def complete_maintenance(
    maintenance_id: str,
    request: Request,
    _session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    repo = _get_household_repo(request)
    try:
        rec = await asyncio.to_thread(
            repo.complete_maintenance_reminder, maintenance_id=maintenance_id
        )
    except PersistenceError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return asdict(rec)


@router.post("/companion/chat")
async def companion_chat(
    payload: CompanionChatRequest,
    request: Request,
    session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
    _: None = Depends(require_csrf),
) -> dict[str, Any]:
    companion = _get_companion(request)
    res = await asyncio.to_thread(
        companion.chat,
        account_id=session.account_id,
        caller_role=session.role,
        message=payload.message,
        member_audience=payload.member_audience,
    )
    return asdict(res)


@router.get("/companion/briefing")
async def get_companion_briefing(
    request: Request,
    member_audience: Literal["parent", "child"] = "parent",
    horizon: HorizonSelector = "auto",
    session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> dict[str, Any]:
    """Return proactive daily/weekly household briefing separating facts & suggestions."""
    companion = _get_companion(request)
    return await asyncio.to_thread(
        companion.get_briefing,
        account_id=session.account_id,
        caller_role=session.role,
        member_audience=member_audience,
        horizon=horizon,
    )


@router.post("/companion/recommendations/apply")
async def apply_companion_recommendation(
    payload: ApplyRecommendationRequest,
    request: Request,
    session: AuthSession = Depends(_require_admin_basic),  # noqa: B008
) -> dict[str, Any]:
    """Execute a parent-confirmed proactive recommendation safely & deterministically."""
    if payload.action_kind == "HA_DEVICE_CONTROL":
        store = get_session_store(request)
        if not store.has_valid_step_up(session):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="STEP_UP_REQUIRED",
            )
        ha_svc = getattr(request.app.state, "home_assistant_integration", None)
        if not isinstance(ha_svc, HomeAssistantIntegrationService):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="HomeAssistantIntegrationService not initialized.",
            )
        ap = payload.action_payload
        domain = str(ap.get("domain") or "").strip().lower()
        entity_id = str(ap.get("entity_id") or "").strip()
        action = str(ap.get("action") or "").strip().lower()
        raw_params = ap.get("params")
        params: dict[str, Any] = dict(raw_params) if isinstance(raw_params, dict) else {}
        try:
            if domain == "switch" and action in {"turn_on", "turn_off", "toggle"}:
                sw = await ha_svc.execute_switch_action(
                    entity_id=entity_id,
                    action=action,  # type: ignore[arg-type]
                    actor_id=session.account_id,
                    actor_role=session.role,
                    initiated_by_ai=False,
                )
                return {"applied": True, "kind": "HA_DEVICE_CONTROL", "entity": asdict(sw)}
            if domain == "climate":
                cl = await ha_svc.execute_climate_action(
                    entity_id=entity_id,
                    action=action,  # type: ignore[arg-type]
                    actor_id=session.account_id,
                    actor_role=session.role,
                    hvac_mode=(
                        str(params["hvac_mode"]) if params.get("hvac_mode") is not None else None
                    ),
                    temperature=(
                        float(params["temperature"])
                        if params.get("temperature") is not None
                        else None
                    ),
                    target_temp_low=(
                        float(params["target_temp_low"])
                        if params.get("target_temp_low") is not None
                        else None
                    ),
                    target_temp_high=(
                        float(params["target_temp_high"])
                        if params.get("target_temp_high") is not None
                        else None
                    ),
                    fan_mode=(
                        str(params["fan_mode"]) if params.get("fan_mode") is not None else None
                    ),
                    swing_mode=(
                        str(params["swing_mode"]) if params.get("swing_mode") is not None else None
                    ),
                    swing_horizontal_mode=(
                        str(params["swing_horizontal_mode"])
                        if params.get("swing_horizontal_mode") is not None
                        else None
                    ),
                    preset_mode=(
                        str(params["preset_mode"])
                        if params.get("preset_mode") is not None
                        else None
                    ),
                    humidity=(
                        int(params["humidity"]) if params.get("humidity") is not None else None
                    ),
                    initiated_by_ai=False,
                )
                return {"applied": True, "kind": "HA_DEVICE_CONTROL", "entity": asdict(cl)}
            if domain == "light":
                rgb_raw = params.get("rgb_color")
                hs_raw = params.get("hs_color")
                lt = await ha_svc.execute_light_action(
                    entity_id=entity_id,
                    action=action,  # type: ignore[arg-type]
                    actor_id=session.account_id,
                    actor_role=session.role,
                    brightness_pct=(
                        int(params["brightness_pct"])
                        if params.get("brightness_pct") is not None
                        else None
                    ),
                    color_temp_kelvin=(
                        int(params["color_temp_kelvin"])
                        if params.get("color_temp_kelvin") is not None
                        else None
                    ),
                    rgb_color=[int(x) for x in rgb_raw] if isinstance(rgb_raw, list) else None,
                    hs_color=[float(x) for x in hs_raw] if isinstance(hs_raw, list) else None,
                    effect=str(params["effect"]) if params.get("effect") is not None else None,
                    initiated_by_ai=False,
                )
                return {"applied": True, "kind": "HA_DEVICE_CONTROL", "entity": asdict(lt)}
        except HomeAssistantClientError as exc:
            code_num = (
                status.HTTP_403_FORBIDDEN
                if exc.error_code
                in {"HA_DEVICE_NOT_ALLOWLISTED", "HA_PARENT_REQUIRED", "HA_AI_ACTION_PROHIBITED"}
                else status.HTTP_422_UNPROCESSABLE_CONTENT
            )
            raise HTTPException(status_code=code_num, detail=str(exc)) from exc
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unsupported Home Assistant domain/action '{domain}.{action}'.",
        )

    companion = _get_companion(request)
    try:
        return await asyncio.to_thread(
            companion.apply_recommendation,
            caller_role=session.role,
            action_kind=payload.action_kind,
            action_payload=payload.action_payload,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.get("/gateway/status")
async def get_gateway_status(
    request: Request,
    session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> dict[str, Any]:
    """Return Integration Gateway policy, egress allowlist, Local AI, HA, & Gmail health."""
    gw = _get_gateway(request)
    ha = _get_ha_adapter(request)
    companion = _get_companion(request)
    ai_health, ha_snap = await asyncio.gather(
        asyncio.to_thread(companion.health),
        asyncio.to_thread(ha.get_snapshot),
    )
    gmail_repo = getattr(request.app.state, "gmail_repository", None)
    gmail_status = "DISCONNECTED"
    if session.role == Role.ADMIN_PARENT and gmail_repo is not None:
        gmail_status = gmail_repo.get_connection_view(session.account_id).status
    nas_svc = getattr(request.app.state, "nas_storage_service", None)
    nas_status_str = "NOT_CONFIGURED"
    if isinstance(nas_svc, QnapNasStorageService):
        nas_status_str = (await asyncio.to_thread(nas_svc.get_status)).status

    return {
        "offline_mode": gw.offline_mode,
        "allow_outbound_integrations": gw.settings.allow_outbound_integrations,
        "allowed_external_hosts": list(gw.settings.allowed_external_hosts),
        "local_ai": asdict(ai_health),
        "home_assistant": {
            "configured": ha_snap.configured,
            "connected": ha_snap.connected,
            "mode": ha_snap.mode,
            "detail": ha_snap.detail,
        },
        "gmail_status": gmail_status,
        "nas_status": nas_status_str,
        "architecture_status": "LOCKED_v1.0_LOCAL_FIRST",
    }


@router.get("/nas/status")
async def get_nas_status(
    request: Request,
    session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> dict[str, Any]:
    """Return QNAP NAS TS-231P connectivity, free capacity, & vault directory counts."""
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Admin Parent can inspect NAS vault status.",
        )
    svc = _get_nas_service(request)
    status_info = await asyncio.to_thread(svc.get_status)
    return asdict(status_info)


@router.post("/nas/sync-backups")
async def sync_backups_to_nas(
    request: Request,
    _session: AuthSession = Depends(_PERM_BACKUP_RECOVERY),  # noqa: B008
) -> dict[str, Any]:
    """Replicate local encrypted backups to mounted QNAP NAS TS-231P (step-up gated)."""
    svc = _get_nas_service(request)
    db_path = getattr(request.app.state, "db_path", None)
    if not isinstance(db_path, Path):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Backup directory unavailable.",
        )
    backup_dir = db_path.parent / "backups"
    try:
        result = await asyncio.to_thread(svc.sync_backups, source_backup_dir=backup_dir)
    except QnapNasError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"{exc.error_code}: {exc}",
        ) from exc
    return asdict(result)


@router.get("/nas/items")
async def list_nas_items(
    request: Request,
    category: VaultCategory | None = None,
    session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
) -> dict[str, Any]:
    """List non-executable metadata from mounted QNAP NAS household vault categories."""
    if session.role != Role.ADMIN_PARENT:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Admin Parent can browse NAS vault metadata.",
        )
    svc = _get_nas_service(request)
    items = await asyncio.to_thread(svc.list_vault_items, category=category)
    return {"items": [asdict(item) for item in items]}


@router.post("/gateway/offline-mode")
async def toggle_gateway_offline_mode(
    payload: GatewayOfflineRequest,
    request: Request,
    _session: AuthSession = Depends(_PERM_ACCOUNT_WRITE),  # noqa: B008
) -> dict[str, Any]:
    gw = _get_gateway(request)
    enabled = gw.set_offline_mode(payload.offline_mode)
    return {"offline_mode": enabled}
