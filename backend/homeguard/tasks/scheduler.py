"""Persistent reminder scheduler with Help pause/resume (>=30s) & SIGKILL recovery."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from homeguard.config.logging import log_diagnostic
from homeguard.persistence.reminder_repository import (
    ReminderFireResult,
    ReminderJobRecord,
    ReminderRepository,
)
from homeguard.persistence.session_repository import SessionRepository, TaskStepRecord

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SchedulerTickReport:
    """Result of one deterministic scheduler tick."""

    fired: tuple[ReminderJobRecord, ...]
    coalesced_cancelled_count: int
    escalated_step_ids: tuple[str, ...]
    expired_session_ids: tuple[str, ...]


class ReminderScheduler:
    """SQLCipher-backed reminder scheduler using monotonic + persisted UTC timing."""

    def __init__(
        self,
        *,
        reminder_repository: ReminderRepository,
        session_repository: SessionRepository,
        min_resume_grace_seconds: int = 30,
        monotonic_fn: Callable[[], float] = time.monotonic,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._reminders = reminder_repository
        self._sessions = session_repository
        self._min_grace = min_resume_grace_seconds
        self._monotonic_fn = monotonic_fn
        self._utc_now_fn = utc_now_fn
        self._active_monotonic_deadlines: dict[tuple[str, str], float] = {}

    def schedule_step_reminder(
        self,
        *,
        session_id: str,
        step: TaskStepRecord,
        attempt_no: int = 1,
        delay_seconds: int | None = None,
        now_utc: datetime | None = None,
    ) -> ReminderJobRecord:
        """Schedule the next durable reminder for ``step``."""
        now = (now_utc or self._utc_now_fn()).astimezone(UTC)
        effective_delay = max(1, delay_seconds or step.reminder_interval_sec)
        due_utc = now + timedelta(seconds=effective_delay)
        self._active_monotonic_deadlines[(session_id, step.id)] = (
            self._monotonic_fn() + effective_delay
        )
        return self._reminders.schedule_reminder(
            session_id=session_id,
            step_id=step.id,
            attempt_no=attempt_no,
            due_at_utc=due_utc,
        )

    def pause_for_help(
        self,
        *,
        session_id: str,
        paused_at_utc: datetime | None = None,
    ) -> int:
        """Persistently pause active reminders during HELP_INTERRUPT."""
        ts = (paused_at_utc or self._utc_now_fn()).astimezone(UTC)
        return self._reminders.pause_for_help(session_id=session_id, paused_at_utc=ts)

    def resume_after_help(
        self,
        *,
        session_id: str,
        resumed_at_utc: datetime | None = None,
    ) -> list[ReminderJobRecord]:
        """Resume paused reminders with >= 30s grace floor (max(remaining, 30s))."""
        ts = (resumed_at_utc or self._utc_now_fn()).astimezone(UTC)
        resumed = self._reminders.resume_after_help(
            session_id=session_id,
            resumed_at_utc=ts,
            min_grace_seconds=self._min_grace,
        )
        mono_now = self._monotonic_fn()
        for job in resumed:
            rem_delta = (datetime.fromisoformat(job.due_at_utc) - ts).total_seconds()
            self._active_monotonic_deadlines[(session_id, job.step_id)] = mono_now + max(
                float(self._min_grace), rem_delta
            )
        return resumed

    def cancel_step_or_session(self, *, session_id: str, step_id: str | None = None) -> int:
        """Cancel pending/paused reminders when step resolves or session closes."""
        if step_id is not None:
            self._active_monotonic_deadlines.pop((session_id, step_id), None)
        else:
            self._active_monotonic_deadlines = {
                k: v for k, v in self._active_monotonic_deadlines.items() if k[0] != session_id
            }
        return self._reminders.cancel_session_reminders(session_id=session_id, step_id=step_id)

    def reconcile_startup(
        self,
        *,
        now_utc: datetime | None = None,
        cutoff_utc_by_session: dict[str, datetime] | None = None,
    ) -> SchedulerTickReport:
        """Reconcile missed reminders after SIGKILL (coalescing <=1 firing) and cutoffs."""
        now = (now_utc or self._utc_now_fn()).astimezone(UTC)
        expired: list[str] = []
        active = self._sessions.get_active_session()
        if (
            active is not None
            and cutoff_utc_by_session
            and active.id in cutoff_utc_by_session
            and now >= cutoff_utc_by_session[active.id].astimezone(UTC)
            and self._reminders.expire_session_at_cutoff(
                session_id=active.id,
                now_utc=now,
                reason="EXPIRED_OFFLINE_RECOVERY",
            )
        ):
            expired.append(active.id)

        report = self.tick(now_utc=now)
        return SchedulerTickReport(
            fired=report.fired,
            coalesced_cancelled_count=report.coalesced_cancelled_count,
            escalated_step_ids=report.escalated_step_ids,
            expired_session_ids=tuple(expired),
        )

    def tick(self, *, now_utc: datetime | None = None) -> SchedulerTickReport:
        """Execute one deterministic reminder evaluation and fire <=1 overdue job/step."""
        now = (now_utc or self._utc_now_fn()).astimezone(UTC)
        fire_result: ReminderFireResult = self._reminders.claim_and_fire_due_reminders(now_utc=now)
        escalated: list[str] = []
        for job in fire_result.fired_jobs:
            log_diagnostic(
                logger,
                logging.INFO,
                "step_evaluated",
                fields={
                    "session_id": job.session_id,
                    "step_id": job.step_id,
                    "outcome": "succeeded",
                },
            )
            active = self._sessions.get_session(job.session_id)
            if active is None or active.ended_at_utc is not None:
                continue
            steps = {st.id: st for st in self._sessions.get_routine_steps(active.routine_id)}
            step = steps.get(job.step_id)
            if step is not None and job.attempt_no >= max(1, step.max_reminders):
                escalated.append(job.step_id)

        return SchedulerTickReport(
            fired=fire_result.fired_jobs,
            coalesced_cancelled_count=fire_result.coalesced_cancelled_count,
            escalated_step_ids=tuple(escalated),
            expired_session_ids=(),
        )
