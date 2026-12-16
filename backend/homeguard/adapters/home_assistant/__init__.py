"""Local Home Assistant REST adapter package."""

from homeguard.adapters.home_assistant.client import (
    HomeAssistantAdapter,
    HomeAssistantControlError,
    HomeAssistantSnapshot,
    HomeOperationDevice,
)

__all__ = [
    "HomeAssistantAdapter",
    "HomeAssistantControlError",
    "HomeAssistantSnapshot",
    "HomeOperationDevice",
]
