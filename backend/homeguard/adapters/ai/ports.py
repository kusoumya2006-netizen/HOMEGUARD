"""Port interface for optional loopback-only local LLM providers."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from homeguard.adapters.ai.models import IntentClassification, LLMHealthReport


@runtime_checkable
class LLMProvider(Protocol):
    """Optional local LLM port; routine & safety execution never depend on it."""

    def classify_intent(
        self,
        step_title: str | None,
        text: str,
    ) -> IntentClassification:
        """Classify child intent into a bounded schema without controlling FSM safety."""
        ...

    def answer_faq(self, faq_entries: Sequence[tuple[str, str]], query: str) -> str | None:
        """Select or phrase an answer grounded strictly in parent-authored HOUSEHOLD_FAQ."""
        ...

    def health_check(self) -> LLMHealthReport:
        """Report local LLM endpoint health."""
        ...
