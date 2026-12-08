"""Port interface for hardware or simulated physical push-button input."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol, runtime_checkable

from homeguard.adapters.button.models import ButtonEvent, ButtonHealthReport

ButtonEventHandler = Callable[[ButtonEvent], Awaitable[None] | None]


@runtime_checkable
class ButtonInputPort(Protocol):
    """Port interface decoupling HOMEGUARD from GPIO or simulated push-buttons."""

    async def start(self) -> None:
        """Start listening for physical button presses."""
        ...

    async def stop(self) -> None:
        """Stop listening for physical button presses."""
        ...

    def subscribe(self, handler: ButtonEventHandler) -> Callable[[], None]:
        """Subscribe to recognized ButtonEvents and return an unsubscribe callback."""
        ...

    async def health_check(self) -> ButtonHealthReport:
        """Return operational status of the button input adapter."""
        ...
