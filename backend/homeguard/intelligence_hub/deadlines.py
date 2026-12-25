"""Deadline & conflict intelligence across confirmed extractions, chores, & maintenance."""

from __future__ import annotations

from collections import defaultdict
from datetime import date

from homeguard.intelligence_hub.models import (
    ConflictInsight,
    DeadlineBucket,
    DeadlineIntelligenceItem,
    ExtractedIntelligenceRecord,
)
from homeguard.persistence.household_repository import (
    HouseholdChoreRecord,
    MaintenanceReminderRecord,
)


def _bucket_for_days(days_rem: int) -> DeadlineBucket:
    if days_rem < 0:
        return "OVERDUE"
    if days_rem == 0:
        return "DUE_TODAY"
    if days_rem == 1:
        return "DUE_TOMORROW"
    if days_rem <= 7:
        return "DUE_THIS_WEEK"
    return "UPCOMING"


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw or len(raw.strip()) < 10:
        return None
    try:
        return date.fromisoformat(raw.strip()[:10])
    except ValueError:
        return None


def analyze_deadlines_and_conflicts(
    *,
    extracted_items: list[ExtractedIntelligenceRecord],
    chores: list[HouseholdChoreRecord],
    maintenance: list[MaintenanceReminderRecord],
    today_local: date,
) -> tuple[list[DeadlineIntelligenceItem], list[ConflictInsight]]:
    """Aggregate deadline-bearing items, bucket urgency, and identify scheduling conflicts."""
    deadlines: list[DeadlineIntelligenceItem] = []

    for ext in extracted_items:
        if ext.verification_status == "REJECTED":
            continue
        if (
            ext.verification_status == "CONVERTED"
            and ext.converted_target_type != "IMPORTANT_DATE"
        ):
            continue
        target_date_str = ext.deadline_local or ext.event_date_local
        if ext.record_type not in {"DEADLINE", "PAYMENT_DUE", "RENEWAL", "TASK", "APPOINTMENT"}:
            continue
        parsed = _parse_iso_date(target_date_str)
        if parsed is None:
            continue
        days_rem = (parsed - today_local).days
        is_confirmed = ext.verification_status == "CONFIRMED" or (
            ext.verification_status == "CONVERTED"
            and ext.converted_target_type == "IMPORTANT_DATE"
        )
        deadlines.append(
            DeadlineIntelligenceItem(
                id=ext.id,
                source_type=ext.source_type,
                source_reference=ext.source_reference,
                record_type=ext.record_type,
                title=ext.title,
                description=ext.description,
                deadline_local=parsed.isoformat(),
                event_time_local=ext.event_time_local,
                days_remaining=days_rem,
                bucket=_bucket_for_days(days_rem),
                priority="CRITICAL" if days_rem <= 0 else ext.priority,
                verification_status="CONFIRMED" if is_confirmed else ext.verification_status,
                confirmed=is_confirmed,
            )
        )

    for chore in chores:
        if chore.status == "COMPLETED":
            continue
        due_str = chore.due_date_local or chore.occurrence_date_local
        parsed = _parse_iso_date(due_str)
        if parsed is None:
            continue
        days_rem = (parsed - today_local).days
        deadlines.append(
            DeadlineIntelligenceItem(
                id=f"chore:{chore.id}",
                source_type="TASK",
                source_reference=f"chore:{chore.id}",
                record_type="TASK",
                title=chore.title,
                description=f"Assigned to {chore.assigned_member_name} ({chore.recurrence})",
                deadline_local=parsed.isoformat(),
                event_time_local=None,
                days_remaining=days_rem,
                bucket=_bucket_for_days(days_rem),
                priority="CRITICAL" if days_rem < 0 else ("HIGH" if days_rem <= 1 else "NORMAL"),
                verification_status=chore.verification_status.value
                if chore.verification_status is not None
                else "PARENT_CONFIRMED",
                confirmed=True,
            )
        )

    for m in maintenance:
        if m.status == "COMPLETED":
            continue
        parsed = _parse_iso_date(m.next_due_local)
        if parsed is None:
            continue
        days_rem = (parsed - today_local).days
        deadlines.append(
            DeadlineIntelligenceItem(
                id=f"maint:{m.id}",
                source_type="HOUSEHOLD",
                source_reference=f"maintenance:{m.id}",
                record_type="REMINDER",
                title=m.title,
                description=f"Home maintenance in {m.area} (every {m.interval_days} days)",
                deadline_local=parsed.isoformat(),
                event_time_local=None,
                days_remaining=days_rem,
                bucket=_bucket_for_days(days_rem),
                priority="HIGH" if days_rem <= 1 else "NORMAL",
                verification_status="CONFIRMED",
                confirmed=True,
            )
        )

    deadlines.sort(key=lambda d: (d.days_remaining, d.event_time_local or "99:99", d.title.lower()))

    # Conflict detection: multiple non-overdue deadlines stacked on the same day or exact time.
    by_day: dict[str, list[DeadlineIntelligenceItem]] = defaultdict(list)
    for item in deadlines:
        if item.days_remaining >= 0:
            by_day[item.deadline_local].append(item)

    conflicts: list[ConflictInsight] = []
    for day_iso, group in sorted(by_day.items()):
        if len(group) < 2:
            continue
        timed_slots: dict[str, list[DeadlineIntelligenceItem]] = defaultdict(list)
        for it in group:
            if it.event_time_local:
                timed_slots[it.event_time_local].append(it)
        exact_overlap = any(len(slots) >= 2 for slots in timed_slots.values())
        conflicts.append(
            ConflictInsight(
                date_local=day_iso,
                severity="HIGH" if exact_overlap else "WARN",
                item_ids=tuple(it.id for it in group),
                item_titles=tuple(it.title for it in group),
                reason=(
                    f"{len(group)} deadlines share {day_iso}"
                    + (" including overlapping times." if exact_overlap else ".")
                ),
                recommendation=(
                    f"You have {len(group)} deadlines scheduled for {day_iso}. "
                    f"Consider completing '{group[0].title}' earlier."
                ),
            )
        )

    return deadlines, conflicts
