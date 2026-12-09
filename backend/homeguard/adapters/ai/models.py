"""Local LLM and deterministic intent-classification domain models."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class LLMProviderError(Exception):
    """Raised when local LLM configuration violates loopback isolation or fails."""


class IntentType(StrEnum):
    """Bounded local intent labels (never establish SENSOR_VERIFIED or PARENT_CONFIRMED)."""

    AFFIRM_ARRIVAL = "AFFIRM_ARRIVAL"
    DENY_ARRIVAL = "DENY_ARRIVAL"
    COMPLETE_STEP = "COMPLETE_STEP"
    TASK_NOT_DONE = "TASK_NOT_DONE"
    CANNOT_COMPLETE = "CANNOT_COMPLETE"
    HELP_REQUEST = "HELP_REQUEST"
    FAQ_QUESTION = "FAQ_QUESTION"
    EMERGENCY_PHRASE = "EMERGENCY_PHRASE"
    AMBIGUOUS = "AMBIGUOUS"


@dataclass(frozen=True, slots=True)
class IntentClassification:
    """Result returned by LLMProvider or DeterministicIntentClassifier."""

    intent: IntentType
    confidence: float
    claimed_step_completed: bool
    safety_flag: bool
    reason: str
    source: str = "deterministic"


@dataclass(frozen=True, slots=True)
class LLMHealthReport:
    """Health status of the optional local LLM provider."""

    available: bool
    endpoint_host: str
    degraded: bool
    detail: str
