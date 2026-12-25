"""Deterministic, LLM-independent routine execution for Phase 4 MVP."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from uuid import uuid4

from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import ArrivalStatus, FsmState, VerificationStatus
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.session_repository import (
    ChildRecord,
    DemoTaskSpec,
    InvalidSessionTransitionError,
    RoutineRecord,
    SessionRepository,
    StepOutcomePersistResult,
    TaskStepRecord,
)
from homeguard.tasks.models import RoutineStatusSnapshot, build_demo_task_specs

logger = logging.getLogger(__name__)


class DeterministicRoutineRunner:
    """Executes pending tasks deterministically without relying on any LLM or fuzzy match."""

    def __init__(
        self,
        repository: SessionRepository,
        *,
        demo_tasks: Sequence[DemoTaskSpec] | None = None,
        on_db_failure: Callable[[PersistenceError], None] | None = None,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._repository = repository
        self._demo_tasks = tuple(demo_tasks) if demo_tasks is not None else build_demo_task_specs()
        self._on_db_failure = on_db_failure
        self._utc_now_fn = utc_now_fn
        self._step_block_checker: Callable[[str, str], tuple[bool, str | None]] | None = None

    def attach_step_block_checker(
        self,
        checker: Callable[[str, str], tuple[bool, str | None]] | None,
    ) -> None:
        """Attach a dependency/policy blocker evaluated before persisting step outcomes."""
        self._step_block_checker = checker

    def _run_db_op(self, fn: Callable[[], object]) -> object:
        try:
            return fn()
        except InvalidSessionTransitionError:
            raise
        except PersistenceError as exc:
            if self._on_db_failure is not None:
                self._on_db_failure(exc)
            raise

    def seed_default_routine(
        self,
    ) -> tuple[ChildRecord, RoutineRecord, list[TaskStepRecord]]:
        """Ensure the configured demo child, routine, and TASK_STEPS exist durably."""
        try:
            return self._repository.ensure_demo_routine(self._demo_tasks)
        except PersistenceError as exc:
            if self._on_db_failure is not None:
                self._on_db_failure(exc)
            raise

    def get_current_task(self, session_id: str) -> TaskStepRecord | None:
        """Load the next pending task step deterministically from SQLCipher."""
        try:
            return self._repository.get_next_pending_step(session_id)
        except PersistenceError as exc:
            if self._on_db_failure is not None:
                self._on_db_failure(exc)
            raise

    def complete_current_task_by_child(
        self,
        session_id: str,
        *,
        mark_unverified: bool = False,
        reason: str | None = None,
        origin_key: str | None = None,
    ) -> StepOutcomePersistResult:
        """Persist a child-reported (CHILD_REPORTED) or UNVERIFIED step completion.

        Never calls an LLM, never matches fuzzy transcripts, and never writes
        SENSOR_VERIFIED or PARENT_VERIFIED.
        """
        verification_status = (
            VerificationStatus.UNVERIFIED
            if mark_unverified
            else VerificationStatus.CHILD_REPORTED
        )
        resolved_reason = reason or (
            "unverified_outcome" if mark_unverified else "child_reported_via_simulator"
        )
        resolved_origin = origin_key or str(uuid4())

        try:
            pending_step = self._repository.get_next_pending_step(session_id)
            session = self._repository.get_session(session_id)
            if session is None:
                raise InvalidSessionTransitionError(f"Session not found: {session_id}")
            if pending_step is None or session.current_step_id is None:
                raise InvalidSessionTransitionError(
                    "No active pending task step available for session"
                )
            if (
                not mark_unverified
                and resolved_reason == "child_reported_via_voice"
                and pending_step.verification_mode != VerificationStatus.CHILD_REPORTED
            ):
                raise InvalidSessionTransitionError(
                    f"Voice report cannot complete a {pending_step.verification_mode.value} step"
                )
            step_id = session.current_step_id
            if not mark_unverified and self._step_block_checker is not None:
                allowed, block_reason = self._step_block_checker(session_id, step_id)
                if not allowed:
                    raise InvalidSessionTransitionError(
                        block_reason or "Routine step is currently blocked."
                    )
            result = self._repository.record_step_outcome(
                session_id=session_id,
                step_id=step_id,
                verification_status=verification_status,
                reason=resolved_reason,
                origin_key=resolved_origin,
                recorded_at_utc=self._utc_now_fn(),
            )
        except InvalidSessionTransitionError:
            raise
        except PersistenceError as exc:
            if self._on_db_failure is not None:
                self._on_db_failure(exc)
            raise

        log_diagnostic(
            logger,
            logging.INFO,
            "step_evaluated",
            fields={
                "session_id": session_id,
                "step_id": result.step_state.step_id,
                "verification_status": result.step_state.verification_status.value,
                "outcome": "succeeded",
            },
        )
        return result

    def get_routine_status(self, session_id: str) -> RoutineStatusSnapshot:
        """Return authoritative persisted routine progress for ``session_id``."""
        try:
            session = self._repository.get_session(session_id)
            if session is None:
                raise InvalidSessionTransitionError(f"Session not found: {session_id}")
            steps = self._repository.get_routine_steps(session.routine_id)
            completed = self._repository.get_session_step_states(session_id)
            routine_started = (
                session.ended_at_utc is None
                and session.fsm_state == FsmState.SESSION_ACTIVE
                and session.arrival_status
                in (ArrivalStatus.CHILD_SELF_CONFIRMED, ArrivalStatus.PARENT_CONFIRMED)
            )
            current_step = (
                self._repository.get_next_pending_step(session_id)
                if routine_started
                else None
            )
        except InvalidSessionTransitionError:
            raise
        except PersistenceError as exc:
            if self._on_db_failure is not None:
                self._on_db_failure(exc)
            raise

        return RoutineStatusSnapshot(
            session_id=session.id,
            routine_id=session.routine_id,
            current_step=current_step,
            current_prompt=current_step.prompt_template if current_step is not None else None,
            completed_steps=tuple(completed),
            total_steps=len(steps),
            all_completed=len(completed) >= len(steps) and len(steps) > 0,
        )
