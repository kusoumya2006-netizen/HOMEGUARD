"""Task-domain models for deterministic Phase 4 MVP routine execution."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from homeguard.domain.enums import VerificationStatus
from homeguard.persistence.session_repository import (
    DemoTaskSpec,
    SessionStepStateRecord,
    TaskStepRecord,
)

DEFAULT_DEMO_TASK_TITLES: tuple[str, ...] = (
    "Put your backpack in its place",
    "Wash your hands",
    "Drink some water",
)


def build_demo_task_specs(titles: Sequence[str] | None = None) -> tuple[DemoTaskSpec, ...]:
    """Build deterministic TASK_STEPS definitions from configured task titles."""
    resolved = tuple(titles) if titles is not None else DEFAULT_DEMO_TASK_TITLES
    if not resolved:
        raise ValueError("Demo routine must define at least one task step")

    specs: list[DemoTaskSpec] = []
    for index, raw_title in enumerate(resolved, start=1):
        title = raw_title.strip().rstrip(".")
        if not title:
            raise ValueError(f"Demo task title at position {index} must be non-empty")
        lower_phrase = title[0].lower() + title[1:]
        prompt = f"Step {index}: Please {lower_phrase}."
        specs.append(
            DemoTaskSpec(
                step_id=f"step-demo-{index}",
                step_order=index,
                title=title,
                prompt_template=prompt,
                verification_mode=VerificationStatus.CHILD_REPORTED,
            )
        )
    return tuple(specs)


@dataclass(frozen=True, slots=True)
class RoutineStatusSnapshot:
    """Authoritative persisted status for a session's routine execution."""

    session_id: str
    routine_id: str
    current_step: TaskStepRecord | None
    current_prompt: str | None
    completed_steps: tuple[SessionStepStateRecord, ...]
    total_steps: int
    all_completed: bool
