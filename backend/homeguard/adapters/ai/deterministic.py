"""Deterministic template/keyword fallback when local LLM is disabled or timed out."""

from __future__ import annotations

import re
from collections.abc import Sequence

from homeguard.adapters.ai.models import (
    IntentClassification,
    IntentType,
    LLMHealthReport,
)

_AMBIGUOUS_TOKENS: tuple[str, ...] = (
    "maybe",
    "later",
    "in a minute",
    "almost",
    "not sure",
    "hmm",
    "um",
    "uh",
    "kind of",
    "sort of",
)
_EMERGENCY_TOKENS: tuple[str, ...] = (
    "emergency",
    "there is a fire",
    "i'm hurt",
    "im hurt",
    "bleeding",
    "call 911",
    "danger",
)
_HELP_TOKENS: tuple[str, ...] = ("help", "stuck", "where is", "how do i", "question")
_CANNOT_TOKENS: tuple[str, ...] = (
    "cannot",
    "can't",
    "cant",
    "at school",
    "none left",
    "missing",
    "broken",
)
_NEGATIVE_TASK_TOKENS: tuple[str, ...] = (
    "not yet",
    "not done",
    "not finished",
    "haven't",
    "havent",
    "have not",
    "didn't",
    "didnt",
    "did not",
    "nope",
    "nah",
)
_COMPLETE_TOKENS: tuple[str, ...] = (
    "all done",
    "i'm done",
    "im done",
    "finished",
    "did it",
    "completed",
    "done",
)
_TASK_AFFIRM_TOKENS: tuple[str, ...] = (
    "yes, i have",
    "yes i have",
    "yes, i did",
    "yes i did",
    "i have",
    "i did",
    "yes",
    "yeah",
    "yep",
    "yup",
    "sure",
    "uh huh",
    "already did",
)
_AFFIRM_TOKENS: tuple[str, ...] = ("yes", "yeah", "it's me", "its me", "i'm home", "im home")
_DENY_TOKENS: tuple[str, ...] = (
    "it's mom",
    "its mom",
    "it's dad",
    "its dad",
    "parent",
    "adult",
    "not alex",
)


def _contains_phrase(normalized: str, phrase: str) -> bool:
    return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", normalized) is not None


class DeterministicIntentClassifier:
    """Offline, zero-LLM classifier producing bounded intents without physical proof."""

    def classify_intent(
        self,
        step_title: str | None,
        text: str,
    ) -> IntentClassification:
        normalized = " ".join(text.lower().strip().split())
        if not normalized:
            return IntentClassification(
                intent=IntentType.AMBIGUOUS,
                confidence=0.0,
                claimed_step_completed=False,
                safety_flag=False,
                reason="empty_input",
                source="deterministic",
            )

        if any(_contains_phrase(normalized, tok) for tok in _EMERGENCY_TOKENS):
            return IntentClassification(
                intent=IntentType.EMERGENCY_PHRASE,
                confidence=0.95,
                claimed_step_completed=False,
                safety_flag=True,
                reason="emergency_phrase",
                source="deterministic",
            )

        if any(_contains_phrase(normalized, tok) for tok in _AMBIGUOUS_TOKENS):
            return IntentClassification(
                intent=IntentType.AMBIGUOUS,
                confidence=0.45,
                claimed_step_completed=False,
                safety_flag=False,
                reason="ambiguous_deferral",
                source="deterministic",
            )

        if any(tok in normalized for tok in _DENY_TOKENS):
            return IntentClassification(
                intent=IntentType.DENY_ARRIVAL,
                confidence=0.90,
                claimed_step_completed=False,
                safety_flag=False,
                reason="adult_or_denial_phrase",
                source="deterministic",
            )

        if any(_contains_phrase(normalized, tok) for tok in _HELP_TOKENS):
            return IntentClassification(
                intent=IntentType.HELP_REQUEST,
                confidence=0.88,
                claimed_step_completed=False,
                safety_flag=False,
                reason="help_keyword",
                source="deterministic",
            )

        if any(_contains_phrase(normalized, tok) for tok in _CANNOT_TOKENS):
            return IntentClassification(
                intent=IntentType.CANNOT_COMPLETE,
                confidence=0.85,
                claimed_step_completed=False,
                safety_flag=False,
                reason="obstacle_reported",
                source="deterministic",
            )

        if step_title is not None and (
            _contains_phrase(normalized, "no")
            or any(_contains_phrase(normalized, tok) for tok in _NEGATIVE_TASK_TOKENS)
        ):
            return IntentClassification(
                intent=IntentType.TASK_NOT_DONE,
                confidence=0.88,
                claimed_step_completed=False,
                safety_flag=False,
                reason="child_reported_not_done",
                source="deterministic",
            )

        if any(_contains_phrase(normalized, tok) for tok in _COMPLETE_TOKENS) or (
            step_title is not None
            and any(_contains_phrase(normalized, tok) for tok in _TASK_AFFIRM_TOKENS)
        ):
            return IntentClassification(
                intent=IntentType.COMPLETE_STEP,
                confidence=0.85,
                claimed_step_completed=True,
                safety_flag=False,
                reason="child_reported_completion_claim",
                source="deterministic",
            )

        if any(tok in normalized for tok in _AFFIRM_TOKENS):
            return IntentClassification(
                intent=IntentType.AFFIRM_ARRIVAL,
                confidence=0.85,
                claimed_step_completed=False,
                safety_flag=False,
                reason="arrival_affirmation",
                source="deterministic",
            )

        return IntentClassification(
            intent=IntentType.AMBIGUOUS,
            confidence=0.35,
            claimed_step_completed=False,
            safety_flag=False,
            reason="unmatched_input",
            source="deterministic",
        )

    def answer_faq(self, faq_entries: Sequence[tuple[str, str]], query: str) -> str | None:
        """Select a grounded parent-authored FAQ answer by keyword overlap."""
        q_words = set(query.lower().split())
        best_score = 0
        best_answer: str | None = None
        for examples, approved_answer in faq_entries:
            score = len(q_words & set(examples.lower().replace(",", " ").split()))
            if score > best_score:
                best_score = score
                best_answer = approved_answer
        return best_answer

    def health_check(self) -> LLMHealthReport:
        return LLMHealthReport(
            available=True,
            endpoint_host="in-process",
            degraded=False,
            detail="deterministic_fallback_ready",
        )
