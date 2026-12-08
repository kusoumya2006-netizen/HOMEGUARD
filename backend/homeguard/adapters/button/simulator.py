"""Simulated physical push-button distinguishing tap vs >= 3 s emergency long-press."""

from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import uuid4

from homeguard.adapters.button.models import (
    ButtonAction,
    ButtonEvent,
    ButtonHealthReport,
    ButtonTapIntent,
)
from homeguard.adapters.button.ports import ButtonEventHandler
from homeguard.config.logging import log_diagnostic

DEFAULT_LONG_PRESS_THRESHOLD_MS = 3000.0

logger = logging.getLogger(__name__)


class ButtonSimulator:
    """Development and test simulator implementing ButtonInputPort."""

    def __init__(
        self,
        *,
        adapter_id: str = "simulator-button-1",
        button_id: str = "entry_button",
        long_press_threshold_ms: float = DEFAULT_LONG_PRESS_THRESHOLD_MS,
        monotonic_ns_fn: Callable[[], int] = time.monotonic_ns,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        if not adapter_id.strip():
            raise ValueError("adapter_id must be non-empty")
        if not button_id.strip():
            raise ValueError("button_id must be non-empty")
        if long_press_threshold_ms <= 0:
            raise ValueError("long_press_threshold_ms must be > 0")

        self._adapter_id = adapter_id
        self._button_id = button_id
        self._long_press_threshold_ms = float(long_press_threshold_ms)
        self._monotonic_ns_fn = monotonic_ns_fn
        self._utc_now_fn = utc_now_fn
        self._subscribers: list[ButtonEventHandler] = []
        self._running = False
        self._pressed_at_ns: int | None = None

    @property
    def adapter_id(self) -> str:
        return self._adapter_id

    @property
    def long_press_threshold_ms(self) -> float:
        return self._long_press_threshold_ms

    async def start(self) -> None:
        """Start accepting simulated button events."""
        self._running = True

    async def stop(self) -> None:
        """Stop the button simulator and clear any uncommitted press."""
        self._running = False
        self._pressed_at_ns = None

    def subscribe(self, handler: ButtonEventHandler) -> Callable[[], None]:
        """Register a ButtonEvent listener and return an unsubscribe callback."""
        if handler not in self._subscribers:
            self._subscribers.append(handler)
        return lambda: (
            self._subscribers.remove(handler) if handler in self._subscribers else None
        )

    async def health_check(self) -> ButtonHealthReport:
        """Return operational status of the button simulator."""
        return ButtonHealthReport(
            adapter_id=self._adapter_id,
            adapter_type="simulator",
            running=self._running,
            long_press_threshold_ms=self._long_press_threshold_ms,
            checked_at_utc=self._utc_now_fn(),
        )

    def classify_press(
        self,
        hold_duration_ms: float,
        *,
        tap_intent: ButtonTapIntent = ButtonTapIntent.CONFIRM,
    ) -> ButtonAction:
        """Classify a press duration into TAP_CONFIRM, TAP_HELP, or LONG_PRESS_EMERGENCY."""
        if isinstance(hold_duration_ms, bool) or hold_duration_ms < 0:
            raise ValueError("hold_duration_ms must be >= 0")
        if hold_duration_ms >= self._long_press_threshold_ms:
            return ButtonAction.LONG_PRESS_EMERGENCY
        if tap_intent == ButtonTapIntent.HELP:
            return ButtonAction.TAP_HELP
        return ButtonAction.TAP_CONFIRM

    def press_down(self) -> None:
        """Record physical button press start using monotonic clock."""
        self._pressed_at_ns = self._monotonic_ns_fn()

    async def release(
        self,
        *,
        tap_intent: ButtonTapIntent = ButtonTapIntent.CONFIRM,
    ) -> ButtonEvent:
        """Complete a previously started press_down() and emit classified ButtonEvent."""
        if self._pressed_at_ns is None:
            raise RuntimeError("release() called without active press_down()")
        released_ns = self._monotonic_ns_fn()
        duration_ms = max(0.0, (released_ns - self._pressed_at_ns) / 1_000_000.0)
        self._pressed_at_ns = None
        return await self.simulate_press(
            hold_duration_ms=duration_ms,
            tap_intent=tap_intent,
            recognized_monotonic_ns=released_ns,
        )

    async def simulate_press(
        self,
        hold_duration_ms: float,
        *,
        tap_intent: ButtonTapIntent = ButtonTapIntent.CONFIRM,
        recognized_monotonic_ns: int | None = None,
    ) -> ButtonEvent:
        """Simulate a button press with an explicit hold duration in milliseconds."""
        action = self.classify_press(hold_duration_ms, tap_intent=tap_intent)
        mono_ns = (
            recognized_monotonic_ns
            if recognized_monotonic_ns is not None
            else self._monotonic_ns_fn()
        )
        event = ButtonEvent(
            event_id=str(uuid4()),
            action=action,
            physical_hold_duration_ms=float(hold_duration_ms),
            recognized_at_utc=self._utc_now_fn(),
            recognized_monotonic_ns=mono_ns,
            source_adapter=self._adapter_id,
            button_id=self._button_id,
        )

        for handler in list(self._subscribers):
            result = handler(event)
            if inspect.isawaitable(result):
                await result

        log_diagnostic(
            logger,
            logging.INFO,
            "button_event_received",
            fields={
                "outcome": (
                    "escalated"
                    if action == ButtonAction.LONG_PRESS_EMERGENCY
                    else "succeeded"
                ),
            },
        )
        return event

    async def press_tap_confirm(self, hold_duration_ms: float = 150.0) -> ButtonEvent:
        """Convenience helper for a short confirm tap (< 3000 ms)."""
        if hold_duration_ms >= self._long_press_threshold_ms:
            raise ValueError("confirm tap duration must be below emergency long-press threshold")
        return await self.simulate_press(
            hold_duration_ms=hold_duration_ms,
            tap_intent=ButtonTapIntent.CONFIRM,
        )

    async def press_tap_help(self, hold_duration_ms: float = 150.0) -> ButtonEvent:
        """Convenience helper for a short help tap (< 3000 ms)."""
        if hold_duration_ms >= self._long_press_threshold_ms:
            raise ValueError("help tap duration must be below emergency long-press threshold")
        return await self.simulate_press(
            hold_duration_ms=hold_duration_ms,
            tap_intent=ButtonTapIntent.HELP,
        )

    async def press_emergency_long_press(
        self,
        hold_duration_ms: float | None = None,
    ) -> ButtonEvent:
        """Convenience helper for an emergency long-press (>= 3000 ms)."""
        duration = (
            self._long_press_threshold_ms
            if hold_duration_ms is None
            else float(hold_duration_ms)
        )
        if duration < self._long_press_threshold_ms:
            raise ValueError(
                f"emergency long-press duration must be >= {self._long_press_threshold_ms} ms"
            )
        return await self.simulate_press(hold_duration_ms=duration)
