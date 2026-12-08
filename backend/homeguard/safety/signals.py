"""Multi-signal pre-LLM emergency detection, 8s calm verification, & latency metrics."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum

_EMERGENCY_PHRASE_TRIGGERS: tuple[str, ...] = (
    "help me now",
    "call mom",
    "call dad",
    "emergency",
    "someone broke in",
    "someone is in the house",
    "i am hurt",
    "i fell",
    "fire",
)

_BENIGN_STORY_CONTEXT_PHRASES: tuple[str, ...] = (
    "reading a story",
    "in my book",
    "for homework",
    "in a movie",
    "in a game",
    "pretend emergency",
)

_DENIAL_PHRASES: tuple[str, ...] = (
    "i am okay",
    "im okay",
    "false alarm",
    "just kidding",
    "never mind",
    "no emergency",
)


class CalmCheckResolution(StrEnum):
    """Outcomes of the bounded 8-second calm verification check."""

    CONFIRMED_EMERGENCY = "CONFIRMED_EMERGENCY"
    SILENCE_TIMEOUT_ESCALATE = "SILENCE_TIMEOUT_ESCALATE"
    CONTINUOUS_CRYING_ESCALATE = "CONTINUOUS_CRYING_ESCALATE"
    EXPLICIT_BENIGN_DENIAL = "EXPLICIT_BENIGN_DENIAL"


@dataclass(frozen=True, slots=True)
class EmergencySignalInput:
    """Inputs across Signals A-D evaluated deterministically prior to/around LLM NLU."""

    physical_long_press_ms: float | None = None
    keyword_phrase_redacted_flag: bool = False
    matched_trigger_category: str | None = None
    benign_context_flag: bool = False
    acoustic_distress_score: float = 0.0
    llm_corroborated_distress: bool = False


@dataclass(frozen=True, slots=True)
class EmergencySignalDecision:
    """Deterministic decision from Signals A-D."""

    action: str  # "IMMEDIATE_EMERGENCY" | "START_8S_CALM_CHECK" | "NO_EMERGENCY"
    trigger_source: str | None
    triggered_by_signal: str | None


@dataclass(frozen=True, slots=True)
class EmergencyLatencyMeasurement:
    """Measured latency metrics from hardware/keyword trigger to chime & state persistence."""

    trigger_source: str
    trigger_to_alarm_ms: float
    trigger_to_persistence_ms: float
    within_budget: bool


class MultiSignalEmergencyEvaluator:
    """Deterministic multi-signal evaluator separating Signal A fast-path from Signals B/C/D."""

    def __init__(
        self,
        *,
        long_press_threshold_ms: float = 3000.0,
        acoustic_distress_threshold: float = 0.75,
        calm_check_window_seconds: float = 8.0,
    ) -> None:
        self._long_press_threshold_ms = long_press_threshold_ms
        self._acoustic_threshold = acoustic_distress_threshold
        self._calm_window_sec = calm_check_window_seconds

    @staticmethod
    def analyze_utterance_locally(raw_text: str) -> tuple[bool, bool, str | None]:
        """Run purely in-RAM pre-LLM keyword + benign framing classification (no raw logging)."""
        lowered = " ".join(raw_text.lower().split())
        benign = any(marker in lowered for marker in _BENIGN_STORY_CONTEXT_PHRASES)
        for trigger in _EMERGENCY_PHRASE_TRIGGERS:
            if trigger in lowered:
                return (True, benign, "emergency_keyword_match")
        return (False, benign, None)

    @staticmethod
    def is_explicit_benign_denial(raw_text: str) -> bool:
        """Return True ONLY on explicit calm denial during the 8-second verification window."""
        lowered = " ".join(raw_text.lower().split())
        return any(phrase in lowered for phrase in _DENIAL_PHRASES)

    def evaluate_signals(self, signal_input: EmergencySignalInput) -> EmergencySignalDecision:
        """Evaluate Signal A (immediate physical bypass), Signal B, Signal C, and Signal D."""
        # Signal A: Hardware >=3s long-press ALWAYS enters EMERGENCY_ACTIVE immediately.
        if (
            signal_input.physical_long_press_ms is not None
            and signal_input.physical_long_press_ms >= self._long_press_threshold_ms
        ):
            return EmergencySignalDecision(
                action="IMMEDIATE_EMERGENCY",
                trigger_source="LONG_PRESS_EMERGENCY",
                triggered_by_signal="SIGNAL_A_BUTTON",
            )

        signal_b = (
            signal_input.keyword_phrase_redacted_flag
            and not signal_input.benign_context_flag
        )
        signal_c = signal_input.acoustic_distress_score >= self._acoustic_threshold
        signal_d = signal_input.llm_corroborated_distress

        # Strong voice + acoustic or corroborated distress -> trigger immediately.
        if signal_b and (signal_c or signal_d):
            return EmergencySignalDecision(
                action="IMMEDIATE_EMERGENCY",
                trigger_source="VOICE_AND_ACOUSTIC_DISTRESS",
                triggered_by_signal="SIGNAL_BC_COMBINED",
            )

        if signal_b or signal_c:
            return EmergencySignalDecision(
                action="START_8S_CALM_CHECK",
                trigger_source="CALM_CHECK_PENDING",
                triggered_by_signal="SIGNAL_B_KEYWORD" if signal_b else "SIGNAL_C_ACOUSTIC",
            )

        return EmergencySignalDecision(
            action="NO_EMERGENCY",
            trigger_source=None,
            triggered_by_signal=None,
        )

    def resolve_calm_check(
        self,
        *,
        elapsed_seconds: float,
        continuous_crying: bool = False,
        confirmed_emergency: bool = False,
        explicit_benign_denial: bool = False,
    ) -> CalmCheckResolution | None:
        """Fail-safe evaluation of the 8-second verification window: ambiguity escalates."""
        if confirmed_emergency:
            return CalmCheckResolution.CONFIRMED_EMERGENCY
        if continuous_crying:
            return CalmCheckResolution.CONTINUOUS_CRYING_ESCALATE
        if explicit_benign_denial and not continuous_crying:
            return CalmCheckResolution.EXPLICIT_BENIGN_DENIAL
        if elapsed_seconds >= self._calm_window_sec:
            return CalmCheckResolution.SILENCE_TIMEOUT_ESCALATE
        return None


def measure_latency(
    *,
    trigger_source: str,
    start_monotonic: float,
    alarm_monotonic: float,
    persist_monotonic: float,
    budget_ms: float = 500.0,
) -> EmergencyLatencyMeasurement:
    """Compute trigger-to-alarm and trigger-to-persistence latency in milliseconds."""
    alarm_ms = round((alarm_monotonic - start_monotonic) * 1000.0, 2)
    persist_ms = round((persist_monotonic - start_monotonic) * 1000.0, 2)
    return EmergencyLatencyMeasurement(
        trigger_source=trigger_source,
        trigger_to_alarm_ms=alarm_ms,
        trigger_to_persistence_ms=persist_ms,
        within_budget=(alarm_ms <= budget_ms),
    )


def monotonic_now() -> float:
    return time.monotonic()
