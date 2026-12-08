"""Exponential-backoff reconnect controller for LAN-bridged door adapters."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable

from homeguard.adapters.door.models import DoorAdapterError
from homeguard.config.logging import log_diagnostic

logger = logging.getLogger(__name__)


class ReconnectExhaustedError(DoorAdapterError):
    """Raised when reconnection exceeds configured maximum attempts."""


class ExponentialBackoffReconnectController:
    """Computes bounded exponential backoff delays and drives reconnect loops."""

    def __init__(
        self,
        *,
        initial_delay_seconds: float = 1.0,
        max_delay_seconds: float = 60.0,
        backoff_multiplier: float = 2.0,
        jitter_ratio: float = 0.0,
        max_attempts: int | None = None,
    ) -> None:
        if initial_delay_seconds <= 0:
            raise ValueError("initial_delay_seconds must be > 0")
        if max_delay_seconds < initial_delay_seconds:
            raise ValueError("max_delay_seconds must be >= initial_delay_seconds")
        if backoff_multiplier < 1.0:
            raise ValueError("backoff_multiplier must be >= 1.0")
        if not (0.0 <= jitter_ratio <= 0.5):
            raise ValueError("jitter_ratio must be in [0.0, 0.5]")
        if max_attempts is not None and max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")

        self._initial_delay = float(initial_delay_seconds)
        self._max_delay = float(max_delay_seconds)
        self._multiplier = float(backoff_multiplier)
        self._jitter_ratio = float(jitter_ratio)
        self._max_attempts = max_attempts
        self._attempt = 0

    @property
    def attempts(self) -> int:
        """Number of failed reconnect delays issued since last reset."""
        return self._attempt

    def peek_delay_seconds(self, attempt_index: int | None = None) -> float:
        """Return deterministic delay (without jitter or state increment) for an attempt."""
        idx = self._attempt if attempt_index is None else attempt_index
        raw = self._initial_delay * (self._multiplier**idx)
        return min(self._max_delay, raw)

    def next_delay_seconds(self) -> float:
        """Advance attempt counter and return the delay to sleep before retrying."""
        if self._max_attempts is not None and self._attempt >= self._max_attempts:
            raise ReconnectExhaustedError(
                f"exceeded max reconnect attempts ({self._max_attempts})"
            )
        base_delay = self.peek_delay_seconds(self._attempt)
        self._attempt += 1
        if self._jitter_ratio == 0.0:
            return base_delay
        jitter_span = base_delay * self._jitter_ratio
        return max(0.01, base_delay + random.uniform(-jitter_span, jitter_span))

    def reset(self) -> None:
        """Reset attempt counter after a healthy connection is restored."""
        self._attempt = 0

    async def reconnect(
        self,
        connect_fn: Callable[[], Awaitable[None]],
        *,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        stop_event: asyncio.Event | None = None,
    ) -> int:
        """Retry ``connect_fn`` using exponential backoff until it succeeds or stops."""
        prior_attempts = 0
        while True:
            if stop_event is not None and stop_event.is_set():
                raise asyncio.CancelledError("reconnect stopped")
            try:
                await connect_fn()
            except asyncio.CancelledError:
                raise
            except (OSError, ConnectionError, TimeoutError, DoorAdapterError):
                delay = self.next_delay_seconds()
                prior_attempts = self._attempt
                if stop_event is None:
                    await sleep_fn(delay)
                else:
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=delay)
                        raise asyncio.CancelledError("reconnect stopped during backoff")
                    except TimeoutError:
                        pass
            else:
                if prior_attempts > 0:
                    log_diagnostic(
                        logger,
                        logging.INFO,
                        "door_adapter_reconnected",
                        fields={"outcome": "recovered"},
                    )
                self.reset()
                return prior_attempts
