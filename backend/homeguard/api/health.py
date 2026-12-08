"""Liveness (/healthz) and readiness (/readyz) API routes integrated with Phase 2."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from homeguard import __version__
from homeguard.domain.enums import EnvironmentMode

router = APIRouter(tags=["health"])


@dataclass
class RuntimeStatus:
    """In-memory runtime lifecycle state synchronized with Phase 2 persistence gates."""

    started_at_monotonic: float
    started_at_utc: datetime
    environment: EnvironmentMode
    bind_host: str
    port: int
    ready: bool = False
    shutting_down: bool = False
    database_status: Literal[
        "ok",
        "recovery_pending",
        "recovery_failed",
        "degraded",
        "unavailable",
    ] = "unavailable"
    database_ready: bool = False
    recovery_ready: bool = False
    capacity_ok: bool = False
    recovery_error_code: str | None = None
    monitor_last_outcome: str | None = None
    monitor_error_code: str | None = None


class LivenessResponse(BaseModel):
    """Process liveness response payload (strictly secret-free and path-free)."""

    status: Literal["alive"]
    service: Literal["homeguard-ai"]
    version: str
    phase: Literal["phase-8"]
    environment: EnvironmentMode
    uptime_seconds: float


class ReadinessChecks(BaseModel):
    """Explicit subsystem readiness breakdown."""

    process: Literal["ok"]
    configuration: Literal["ok"]
    database: Literal["ok", "recovery_pending", "recovery_failed", "degraded", "unavailable"]
    door_adapter: Literal["ok", "disabled", "unavailable"]
    speech_pipeline: Literal["ok", "unavailable"]
    lan_security: Literal["ok", "unavailable"]


class ReadinessResponse(BaseModel):
    """Application readiness response payload reflecting Phase 2-8 runtime checks."""

    status: Literal["ready", "not_ready"]
    service: Literal["homeguard-ai"]
    version: str
    phase: Literal["phase-8"]
    checks: ReadinessChecks
    database_ready: bool
    recovery_ready: bool
    capacity_ok: bool
    lan_exposure_allowed: bool


@router.get("/healthz", response_model=LivenessResponse)
def healthz(request: Request) -> LivenessResponse:
    """Liveness probe: confirms process is alive without leaking paths, keys, or DB internals."""
    runtime: RuntimeStatus = request.app.state.runtime
    uptime = max(0.0, round(time.monotonic() - runtime.started_at_monotonic, 3))
    return LivenessResponse(
        status="alive",
        service="homeguard-ai",
        version=__version__,
        phase="phase-8",
        environment=runtime.environment,
        uptime_seconds=uptime,
    )


@router.get("/readyz", response_model=ReadinessResponse)
def readyz(request: Request, response: Response) -> ReadinessResponse:
    """Readiness probe: refuses ready until Phase 2 recovery gates & health checks pass."""
    runtime: RuntimeStatus = request.app.state.runtime
    settings = getattr(request.app.state, "settings", None)
    door_adapter = getattr(request.app.state, "door_adapter", None)
    speech_worker = getattr(request.app.state, "speech_worker", None)
    auth_repo = getattr(request.app.state, "auth_repository", None)

    door_status: Literal["ok", "disabled", "unavailable"]
    if door_adapter is not None:
        door_status = "ok"
    elif settings is not None and not settings.is_dev_simulator_enabled:
        door_status = "disabled"
    else:
        door_status = "unavailable"

    speech_status: Literal["ok", "unavailable"] = (
        "ok" if speech_worker is not None else "unavailable"
    )
    lan_status: Literal["ok", "unavailable"] = "ok" if auth_repo is not None else "unavailable"

    is_ready = (
        runtime.ready
        and runtime.database_ready
        and runtime.recovery_ready
        and runtime.capacity_ok
        and not runtime.shutting_down
    )
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(
        status="ready" if is_ready else "not_ready",
        service="homeguard-ai",
        version=__version__,
        phase="phase-8",
        checks=ReadinessChecks(
            process="ok",
            configuration="ok",
            database=runtime.database_status,
            door_adapter=door_status,
            speech_pipeline=speech_status,
            lan_security=lan_status,
        ),
        database_ready=runtime.database_ready,
        recovery_ready=runtime.recovery_ready,
        capacity_ok=runtime.capacity_ok,
        lan_exposure_allowed=False,
    )
