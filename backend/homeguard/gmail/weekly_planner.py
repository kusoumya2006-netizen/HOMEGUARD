"""Weekly Routine Intelligence: grouping, recurrence, conflict detection, and placement."""

from __future__ import annotations

from dataclasses import dataclass

from homeguard.gmail.intelligence import WEEKDAYS_ORDER, TaskWeekday
from homeguard.gmail.repository import ProposedWeeklyTaskRecord


@dataclass(frozen=True, slots=True)
class ScheduleConflict:
    """Detected time-window overlap between two active tasks on the same weekday."""

    weekday: TaskWeekday
    task_a_id: str
    task_a_title: str
    task_b_id: str
    task_b_title: str
    time_range: str
    reason: str


@dataclass(frozen=True, slots=True)
class PlacementSuggestion:
    """Non-authoritative suggested weekday/time slot for unscheduled/unplaced tasks."""

    task_id: str
    suggested_weekday: TaskWeekday
    suggested_time_local: str
    reason: str


@dataclass(frozen=True, slots=True)
class WeeklyPlanSummary:
    """Structured weekly intelligence view derived purely from encrypted local storage."""

    grouped_by_weekday: dict[str, tuple[ProposedWeeklyTaskRecord, ...]]
    pending_approvals: tuple[ProposedWeeklyTaskRecord, ...]
    approved_tasks: tuple[ProposedWeeklyTaskRecord, ...]
    recurring_tasks: tuple[ProposedWeeklyTaskRecord, ...]
    conflicts: tuple[ScheduleConflict, ...]
    suggestions: tuple[PlacementSuggestion, ...]


def _parse_hhmm_minutes(hhmm: str | None) -> int | None:
    if not hhmm:
        return None
    parts = hhmm.split(":")
    if len(parts) != 2 or not parts[0].isdigit() or not parts[1].isdigit():
        return None
    return int(parts[0]) * 60 + int(parts[1])


def _format_minutes(total_min: int) -> str:
    return f"{total_min // 60:02d}:{total_min % 60:02d}"


def _active_days_for_task(task: ProposedWeeklyTaskRecord) -> tuple[TaskWeekday, ...]:
    if task.recurrence == "DAILY":
        return WEEKDAYS_ORDER
    if task.recurrence == "WEEKDAYS":
        return WEEKDAYS_ORDER[:5]
    if task.weekday == "UNSCHEDULED":
        return ()
    return (task.weekday,)


def build_weekly_plan(
    tasks: list[ProposedWeeklyTaskRecord] | tuple[ProposedWeeklyTaskRecord, ...],
) -> WeeklyPlanSummary:
    """Build weekday grouping, conflict detection, recurrence list, and slot suggestions."""
    active_tasks = [t for t in tasks if t.status != "REJECTED"]

    grouped: dict[str, list[ProposedWeeklyTaskRecord]] = {day: [] for day in WEEKDAYS_ORDER}
    grouped["UNSCHEDULED"] = []

    for task in active_tasks:
        days = _active_days_for_task(task)
        if not days:
            grouped["UNSCHEDULED"].append(task)
            continue
        for day in days:
            grouped[day].append(task)

    for wday in grouped:
        grouped[wday].sort(
            key=lambda item: (
                item.scheduled_time_local or "99:99",
                0 if item.activity_kind == "SCHEDULED_ACTIVITY" else 1,
                item.title.lower(),
            )
        )

    pending = [t for t in active_tasks if t.status == "PROPOSED"]
    approved = [t for t in active_tasks if t.status == "APPROVED"]
    recurring = [t for t in active_tasks if t.recurrence != "ONCE"]

    # Detect overlapping time intervals per weekday
    conflicts: list[ScheduleConflict] = []
    seen_conflict_pairs: set[tuple[str, str, str]] = set()
    for day in WEEKDAYS_ORDER:
        timed: list[tuple[int, int, ProposedWeeklyTaskRecord]] = []
        for task in grouped[day]:
            start = _parse_hhmm_minutes(task.scheduled_time_local)
            if start is not None:
                timed.append((start, start + task.duration_minutes, task))
        for i in range(len(timed)):
            start_a, end_a, task_a = timed[i]
            for j in range(i + 1, len(timed)):
                start_b, end_b, task_b = timed[j]
                if task_a.id == task_b.id:
                    continue
                if start_a < end_b and start_b < end_a:
                    pair_key = (day, min(task_a.id, task_b.id), max(task_a.id, task_b.id))
                    if pair_key in seen_conflict_pairs:
                        continue
                    seen_conflict_pairs.add(pair_key)
                    overlap_start = max(start_a, start_b)
                    overlap_end = min(end_a, end_b)
                    conflicts.append(
                        ScheduleConflict(
                            weekday=day,
                            task_a_id=task_a.id,
                            task_a_title=task_a.title,
                            task_b_id=task_b.id,
                            task_b_title=task_b.title,
                            time_range=(
                                f"{_format_minutes(overlap_start)}–{_format_minutes(overlap_end)}"
                            ),
                            reason=(
                                f"'{task_a.title}' and '{task_b.title}' overlap on {day.title()}."
                            ),
                        )
                    )

    # Suggest non-conflicting after-school windows for UNSCHEDULED or missing-time items
    candidate_slots = ["16:00", "16:45", "17:30", "18:15"]
    suggestions: list[PlacementSuggestion] = []
    for task in active_tasks:
        if task.weekday != "UNSCHEDULED" and task.scheduled_time_local is not None:
            continue
        preferred_days: tuple[TaskWeekday, ...] = (
            (task.weekday,) if task.weekday != "UNSCHEDULED" else WEEKDAYS_ORDER[:5]
        )
        chosen: tuple[TaskWeekday, str] | None = None
        for day in preferred_days:
            day_busy = [
                (s, s + item.duration_minutes)
                for item in grouped[day]
                if (s := _parse_hhmm_minutes(item.scheduled_time_local)) is not None
            ]
            for slot in candidate_slots:
                slot_start = _parse_hhmm_minutes(slot)
                assert slot_start is not None
                slot_end = slot_start + task.duration_minutes
                if all(
                    not (slot_start < b_end and b_start < slot_end)
                    for b_start, b_end in day_busy
                ):
                    chosen = (day, slot)
                    break
            if chosen is not None:
                break
        if chosen is not None:
            sugg_day, sugg_time = chosen
            reason = (
                "Suggested after-school window for unscheduled deadline/task (suggestion only — "
                "confirm before approving)."
                if task.weekday == "UNSCHEDULED"
                else f"No overlap found at {sugg_time} on {sugg_day.title()} (suggestion only)."
            )
            suggestions.append(
                PlacementSuggestion(
                    task_id=task.id,
                    suggested_weekday=sugg_day,
                    suggested_time_local=sugg_time,
                    reason=reason,
                )
            )

    return WeeklyPlanSummary(
        grouped_by_weekday={day: tuple(items) for day, items in grouped.items()},
        pending_approvals=tuple(pending),
        approved_tasks=tuple(approved),
        recurring_tasks=tuple(recurring),
        conflicts=tuple(conflicts),
        suggestions=tuple(suggestions),
    )
