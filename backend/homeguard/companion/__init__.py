"""Local Ollama + Qwen3 Companion intelligence & proactive household coordinator."""

from homeguard.companion.proactive import (
    HorizonSelector,
    HouseholdBriefing,
    ProactiveRecommendation,
)
from homeguard.companion.service import (
    CompanionChatResponse,
    CompanionService,
    OllamaClient,
    OllamaHealth,
    OllamaTransport,
)

__all__ = [
    "CompanionChatResponse",
    "CompanionService",
    "HorizonSelector",
    "HouseholdBriefing",
    "OllamaClient",
    "OllamaHealth",
    "OllamaTransport",
    "ProactiveRecommendation",
]
