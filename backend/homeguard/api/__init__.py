"""LAN/loopback HTTP API routers (Phase 1 health endpoints only)."""

from homeguard.api.health import LivenessResponse, ReadinessResponse, RuntimeStatus, router

__all__ = [
    "LivenessResponse",
    "ReadinessResponse",
    "RuntimeStatus",
    "router",
]
