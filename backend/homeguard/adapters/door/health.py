"""Adapter heartbeat watchdog (>5 min timeout) and propped-open monitoring."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from homeguard.adapters.door.models import AdapterHealthState
from homeguard.config.logging import log_diagnostic

DEFAULT_HEARTBEAT_TIMEOUT_SEC = 300.0

logger = logging.getLogger(__name__)


class AdapterHeartbeatWatchdog:
    """Monitors adapter heartbeat freshness and emits DOOR_ADAPTER_OFFLINE on >5 min silence."""

    def __init__(
        self,
        adapter_id: str,
        *,
        heartbeat_timeout_seconds: float = DEFAULT_HEARTBEAT_TIMEOUT_SEC,
        monotonic_ns_fn: Callable[[], int] = time.monotonic_ns,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        if not adapter_id.strip():
            raise ValueError("adapter_id must be non-empty")
        if heartbeat_timeout_seconds <= 0:
            raise ValueError("heartbeat_timeout_seconds must be > 0")
        self._adapter_id = adapter_id
        self._timeout_seconds = float(heartbeat_timeout_seconds)
        self._monotonic_ns_fn = monotonic_ns_fn
        self._utc_now_fn = utc_now_fn

        self._started_mono_sec: float | None = None
        self._last_heartbeat_mono_sec: float | None = None
        self._last_heartbeat_utc: datetime | None = None
        self._health_state = AdapterHealthState.HEALTHY
        self._offline_notified = False
        self._task: asyncio.Task[None] | None = None
        self._stop_event: asyncio.Event | None = None

    @property
    def health_state(self) -> AdapterHealthState:
        """Current adapter health state tracked by the watchdog."""
        return self._health_state

    @property
    def last_heartbeat_utc(self) -> datetime | None:
        """UTC timestamp of the most recent heartbeat, if any."""
        return self._last_heartbeat_utc

    @property
    def timeout_seconds(self) -> float:
        """Configured heartbeat expiration timeout in seconds."""
        return self._timeout_seconds

    def mark_started(self, *, now_sec: float | None = None) -> None:
        """Record the initial reference time when an adapter starts."""
        current_sec = (
            float(now_sec)
            if now_sec is not None
            else self._monotonic_ns_fn() / 1_000_000_000.0
        )
        self._started_mono_sec = current_sec
        if self._last_heartbeat_mono_sec is None:
            self._last_heartbeat_mono_sec = current_sec
            self._last_heartbeat_utc = self._utc_now_fn()
        self._health_state = AdapterHealthState.HEALTHY
        self._offline_notified = False

    def record_heartbeat(
        self,
        occurred_at_utc: datetime | None = None,
        *,
        now_sec: float | None = None,
    ) -> AdapterHealthState:
        """Record a fresh adapter heartbeat and restore HEALTHY status."""
        current_sec = (
            float(now_sec)
            if now_sec is not None
            else self._monotonic_ns_fn() / 1_000_000_000.0
        )
        self._last_heartbeat_mono_sec = current_sec
        self._last_heartbeat_utc = occurred_at_utc or self._utc_now_fn()
        self._health_state = AdapterHealthState.HEALTHY
        self._offline_notified = False
        return self._health_state

    def heartbeat_age_seconds(self, *, now_sec: float | None = None) -> float | None:
        """Return elapsed seconds since the last heartbeat (or start)."""
        reference = self._last_heartbeat_mono_sec or self._started_mono_sec
        if reference is None:
            return None
        current_sec = (
            float(now_sec)
            if now_sec is not None
            else self._monotonic_ns_fn() / 1_000_000_000.0
        )
        return max(0.0, current_sec - reference)

    def evaluate(self, *, now_sec: float | None = None) -> bool:
        """Check whether heartbeat age exceeds ``timeout_seconds``.

        Returns True strictly on the transition into ``OFFLINE`` so callers emit
        ``DOOR_ADAPTER_OFFLINE`` once per outage.
        """
        age = self.heartbeat_age_seconds(now_sec=now_sec)
        if age is None or age <= self._timeout_seconds:
            return False

        self._health_state = AdapterHealthState.OFFLINE
        if self._offline_notified:
            return False

        self._offline_notified = True
        log_diagnostic(
            logger,
            logging.WARNING,
            "door_adapter_offline",
            fields={
                "outcome": "degraded",
                "error_code": "DOOR_ADAPTER_OFFLINE",
                "latency_ms": round(age * 1000.0, 2),
            },
        )
        return True

    def start_background(
        self,
        *,
        poll_interval_seconds: float,
        on_offline: Callable[[], Awaitable[None] | None],
    ) -> None:
        """Launch an async polling task until ``stop_background()`` is awaited."""
        if poll_interval_seconds <= 0:
            raise ValueError("poll_interval_seconds must be > 0")
        if self._task is not None and not self._task.done():
            return
        self.mark_started()
        stop_event = asyncio.Event()
        self._stop_event = stop_event

        async def _loop() -> None:
            while not stop_event.is_set():
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=poll_interval_seconds)
                    break
                except TimeoutError:
                    if self.evaluate():
                        result = on_offline()
                        if result is not None:
                            await result

        self._task = asyncio.create_task(_loop(), name=f"door-watchdog-{self._adapter_id}")

    async def stop_background(self) -> None:
        """Stop the background watchdog loop cleanly."""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._stop_event = None
