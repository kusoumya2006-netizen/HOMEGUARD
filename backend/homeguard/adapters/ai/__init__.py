"""Local loopback AI provider ports and deterministic fallback classifier."""

from homeguard.adapters.ai.deterministic import DeterministicIntentClassifier
from homeguard.adapters.ai.local_llm import (
    LocalLoopbackLLMProvider,
    validate_loopback_endpoint,
)
from homeguard.adapters.ai.models import (
    IntentClassification,
    IntentType,
    LLMHealthReport,
    LLMProviderError,
)
from homeguard.adapters.ai.ports import LLMProvider

__all__ = [
    "DeterministicIntentClassifier",
    "IntentClassification",
    "IntentType",
    "LLMHealthReport",
    "LLMProvider",
    "LLMProviderError",
    "LocalLoopbackLLMProvider",
    "validate_loopback_endpoint",
]
