"""Life Planner aggregation service built over existing HOMEGUARD repositories."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Any

from homeguard.domain.enums import Role
from homeguard.intelligence_hub.aggregator import UnifiedIntelligenceHubService
from homeguard.intelligence_hub.birthdays import (
    build_birthday_intelligence,
    compute_next_birthday_date,
)
from homeguard.intelligence_hub.deadlines import analyze_deadlines_and_conflicts
from homeguard.intelligence_hub.extractor import resolve_household_tz
from homeguard.intelligence_hub.models import ConflictInsight, IntelPriority
from homeguard.intelligence_hub.repository import IntelligenceHubRepository
from homeguard.life_planner.models import (
    LifePlannerAppointmentItem,
    LifePlannerBirthdayItem,
    LifePlannerCategory,
    LifePlannerEntry,
    LifePlannerHorizonGroup,
    LifePlannerOverview,
)
from homeguard.persistence.household_repository import HouseholdRepository


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw or len(raw.strip()) < 10:
        return None
    try:
        return date.fromisoformat(raw.strip()[:10])
    except ValueError:
        return None


def _horizon_for_days(days_rem: int | None) -> LifePlannerHorizonGroup:
    if days_rem is None:
        return "UNCERTAIN"
    if days_rem < 0:
        return "OVERDUE"
    if days_rem == 0:
        return "TODAY"
    if days_rem == 1:
        return "TOMORROW"
    if days_rem <= 7:
        return "THIS_WEEK"
    if days_rem <= 14:
        return "NEXT_WEEK"
    return "LATER"


def _serialize_chore(rec: Any) -> dict[str, Any]:
    raw = asdict(rec)
    if rec.verification_status is not None:
        raw["verification_status"] = rec.verification_status.value
    return raw


class LifePlannerService:
    """Assembles the unified Life Planner view from authoritative local SQLCipher stores."""

    def __init__(
        self,
        *,
        household_repo: HouseholdRepository,
        hub_repo: IntelligenceHubRepository,
        hub_service: UnifiedIntelligenceHubService,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._household_repo = household_repo
        self._hub_repo = hub_repo
        self._hub_service = hub_service
        self._utc_now_fn = utc_now_fn

    def build_overview(
        self,
        *,
        account_id: str,
        caller_role: Role,
    ) -> LifePlannerOverview:
        now_dt = self._utc_now_fn().astimezone(UTC)
        household = self._household_repo.ensure_default_household()
        tz = resolve_household_tz(household.timezone_name)
        today_local = now_dt.astimezone(tz).date()

        important_dates = self._household_repo.list_important_dates(caller_role=caller_role)
        chores = self._household_repo.list_chores(target_date_local=today_local)
        maintenance = self._household_repo.list_maintenance_reminders()
        prefs = self._hub_repo.get_reminder_preferences(account_id)
        notified_keys = self._hub_repo.get_notified_dedup_keys()

        all_items = self._hub_repo.list_items(limit=300)
        is_admin = caller_role == Role.ADMIN_PARENT
        parent_review = (
            [i for i in all_items if i.verification_status == "PENDING_CONFIRMATION"]
            if is_admin
            else []
        )
        gmail_extractions = (
            [i for i in all_items if i.source_type == "GMAIL"] if is_admin else []
        )

        # Map converted IMPORTANT_DATES back to original extracted record types (e.g. DEADLINE)
        converted_by_target_id = {
            ext.converted_target_id: ext
            for ext in all_items
            if ext.verification_status == "CONVERTED"
            and ext.converted_target_type == "IMPORTANT_DATE"
            and ext.converted_target_id
        }

        birthdays_raw = build_birthday_intelligence(
            important_dates=important_dates,
            extracted_items=all_items if is_admin else [],
            today_local=today_local,
            lead_days=prefs.birthday_lead_days,
            include_prep_suggestions=prefs.birthday_prep_suggestions_enabled,
        )
        deadlines, deadline_conflicts = analyze_deadlines_and_conflicts(
            extracted_items=all_items if is_admin else [],
            chores=chores,
            maintenance=maintenance,
            today_local=today_local,
        )

        hub_overview = self._hub_service.build_overview(
            account_id=account_id,
            caller_role=caller_role,
        )
        active_reminders = list(hub_overview.active_reminders)
        dispatched_refs = {r.reference_id for r in active_reminders if r.already_notified}
        queued_refs = {r.reference_id for r in active_reminders}

        birthdays: list[LifePlannerBirthdayItem] = []
        for b in birthdays_raw:
            if not b.confirmed:
                rem_status = "Pending Parent Confirmation"
            elif b.id in dispatched_refs or f"bday:{b.id}" in dispatched_refs:
                rem_status = "Dispatched (Deduplicated)"
            elif b.id in queued_refs or b.is_this_week:
                rem_status = "Scheduled Reminder"
            else:
                rem_status = "Active Annual Reminder"
            birthdays.append(
                LifePlannerBirthdayItem(
                    id=b.id,
                    title=b.title,
                    person_label=b.person_label,
                    date_mm_dd=b.date_mm_dd,
                    next_occurrence_local=b.next_occurrence_local,
                    days_remaining=b.days_remaining,
                    is_today=b.is_today,
                    is_this_week=b.is_this_week,
                    is_this_month=b.is_this_month,
                    recurring_annual=b.recurring_annual,
                    confirmed=b.confirmed,
                    source_type=b.source_type,
                    source_reference=b.source_reference,
                    reminder_status=rem_status,
                    preparation_suggestion=b.preparation_suggestion,
                )
            )

        timeline: list[LifePlannerEntry] = []
        events: list[LifePlannerEntry] = []
        appointments_raw: list[LifePlannerAppointmentItem] = []

        # 1. Incomplete household/adult/kid tasks (never auto-approve unconfirmed Gmail drafts)
        for chore in chores:
            if chore.status == "COMPLETED":
                continue
            due_str = chore.due_date_local or chore.occurrence_date_local
            parsed = _parse_iso_date(due_str)
            days_rem = (parsed - today_local).days if parsed is not None else None
            verif_str = (
                chore.verification_status.value
                if chore.verification_status is not None
                else "UNVERIFIED"
            )
            prio: IntelPriority = (
                chore.priority  # type: ignore[assignment]
                if chore.priority in {"LOW", "NORMAL", "HIGH", "CRITICAL"}
                else "NORMAL"
            )
            timeline.append(
                LifePlannerEntry(
                    id=f"task:{chore.id}",
                    entity_kind="CHORE",
                    entity_id=chore.id,
                    title=chore.title,
                    description=chore.description or chore.age_appropriate_note,
                    event_date_local=parsed.isoformat() if parsed else None,
                    event_time_local=None,
                    location=None,
                    category="TASK",
                    sub_category=chore.category or "HOUSEHOLD",
                    task_audience=chore.task_audience,
                    assigned_member_name=chore.assigned_member_name,
                    days_remaining=days_rem,
                    horizon_group=_horizon_for_days(days_rem),
                    priority=prio,
                    source_type=chore.source_type or "MANUAL",
                    source_reference=chore.source_reference or f"chore:{chore.id}",
                    approval_status="CONFIRMED",
                    completion_status="PENDING",
                    verification_status=verif_str,
                )
            )

        # 2. Confirmed IMPORTANT_DATES (Birthdays, Appointments, Events, Converted Deadlines)
        for dt_rec in important_dates:
            conv_ext = converted_by_target_id.get(dt_rec.id)
            if dt_rec.category == "BIRTHDAY":
                next_dt = compute_next_birthday_date(dt_rec.date_mm_dd, today_local=today_local)
                cat: LifePlannerCategory = "BIRTHDAY"
            else:
                next_dt = _parse_iso_date(dt_rec.full_date_local) or compute_next_birthday_date(
                    dt_rec.date_mm_dd, today_local=today_local
                )
                if dt_rec.category == "APPOINTMENT":
                    cat = "APPOINTMENT"
                elif conv_ext is not None and conv_ext.record_type in {
                    "DEADLINE",
                    "PAYMENT_DUE",
                    "RENEWAL",
                }:
                    cat = conv_ext.record_type
                else:
                    cat = "EVENT"
            if next_dt is None:
                continue
            days_rem = (next_dt - today_local).days
            entry = LifePlannerEntry(
                id=f"date:{dt_rec.id}",
                entity_kind="IMPORTANT_DATE",
                entity_id=dt_rec.id,
                title=dt_rec.title,
                description=dt_rec.description
                or f"Confirmed {dt_rec.category.lower().replace('_', ' ')}",
                event_date_local=next_dt.isoformat(),
                event_time_local=dt_rec.event_time_local,
                location=dt_rec.location,
                category=cat,
                sub_category=dt_rec.category,
                task_audience=None,
                assigned_member_name=None,
                days_remaining=days_rem,
                horizon_group=_horizon_for_days(days_rem),
                priority=conv_ext.priority
                if conv_ext is not None
                else ("HIGH" if days_rem <= 2 else "NORMAL"),
                source_type=dt_rec.source_type or "HOUSEHOLD",
                source_reference=dt_rec.source_reference or f"household:{dt_rec.id}",
                approval_status="CONFIRMED",
                completion_status="PENDING",
                verification_status="CONFIRMED",
            )
            timeline.append(entry)

            if cat == "APPOINTMENT":
                appointments_raw.append(
                    LifePlannerAppointmentItem(
                        id=dt_rec.id,
                        title=dt_rec.title,
                        description=dt_rec.description,
                        date_local=next_dt.isoformat(),
                        time_local=dt_rec.event_time_local,
                        location=dt_rec.location,
                        source_type=dt_rec.source_type or "HOUSEHOLD",
                        source_reference=dt_rec.source_reference or f"household:{dt_rec.id}",
                        confirmation_status="CONFIRMED",
                        days_remaining=days_rem,
                    )
                )
            elif cat == "EVENT":
                events.append(entry)

        # 3. Parent confirm-only INTEL_EXTRACTED_ITEMS (CONFIRMED without target conversion)
        if is_admin:
            for ext in all_items:
                if ext.verification_status != "CONFIRMED":
                    continue
                target_dt = _parse_iso_date(ext.event_date_local or ext.deadline_local)
                days_rem = (target_dt - today_local).days if target_dt is not None else None
                ext_cat: LifePlannerCategory = (
                    ext.record_type
                    if ext.record_type
                    in {
                        "TASK",
                        "DEADLINE",
                        "BIRTHDAY",
                        "APPOINTMENT",
                        "EVENT",
                        "REMINDER",
                        "PAYMENT_DUE",
                        "RENEWAL",
                    }
                    else "EVENT"
                )
                entry = LifePlannerEntry(
                    id=f"intel:{ext.id}",
                    entity_kind="EXTRACTED",
                    entity_id=ext.id,
                    title=ext.title,
                    description=ext.description,
                    event_date_local=target_dt.isoformat() if target_dt else None,
                    event_time_local=ext.event_time_local,
                    location=ext.location,
                    category=ext_cat,
                    sub_category=ext.event_category,
                    task_audience=None,
                    assigned_member_name=None,
                    days_remaining=days_rem,
                    horizon_group=_horizon_for_days(days_rem),
                    priority=ext.priority,
                    source_type=ext.source_type,
                    source_reference=ext.source_reference,
                    approval_status="CONFIRMED",
                    completion_status="PENDING",
                    verification_status="CONFIRMED",
                    date_uncertain=ext.date_uncertain,
                    ambiguity_reason=ext.ambiguity_reason,
                )
                timeline.append(entry)
                if ext_cat == "APPOINTMENT" and target_dt is not None:
                    appointments_raw.append(
                        LifePlannerAppointmentItem(
                            id=ext.id,
                            title=ext.title,
                            description=ext.description,
                            date_local=target_dt.isoformat(),
                            time_local=ext.event_time_local,
                            location=ext.location,
                            source_type=ext.source_type,
                            source_reference=ext.source_reference,
                            confirmation_status="CONFIRMED",
                            days_remaining=days_rem or 0,
                        )
                    )
                elif ext_cat == "EVENT":
                    events.append(entry)

        # 4. Pending household maintenance reminders
        for m in maintenance:
            if m.status == "COMPLETED":
                continue
            parsed = _parse_iso_date(m.next_due_local)
            days_rem = (parsed - today_local).days if parsed is not None else None
            timeline.append(
                LifePlannerEntry(
                    id=f"maint:{m.id}",
                    entity_kind="MAINTENANCE",
                    entity_id=m.id,
                    title=m.title,
                    description=f"Home maintenance in {m.area} (every {m.interval_days} days)",
                    event_date_local=parsed.isoformat() if parsed else None,
                    event_time_local=None,
                    location=m.area,
                    category="REMINDER",
                    sub_category="MAINTENANCE",
                    task_audience="ADULT",
                    assigned_member_name="Parent",
                    days_remaining=days_rem,
                    horizon_group=_horizon_for_days(days_rem),
                    priority="HIGH" if (days_rem is not None and days_rem <= 1) else "NORMAL",
                    source_type="HOUSEHOLD",
                    source_reference=f"maintenance:{m.id}",
                    approval_status="CONFIRMED",
                    completion_status="PENDING",
                    verification_status="CONFIRMED",
                )
            )

        # Detect same-day / overlapping appointments
        appts_by_day: dict[str, list[LifePlannerAppointmentItem]] = defaultdict(list)
        for appt in appointments_raw:
            if appt.days_remaining >= 0:
                appts_by_day[appt.date_local].append(appt)

        appointment_conflicts: list[ConflictInsight] = []
        conflict_reasons_by_id: dict[str, str] = {}
        for day_iso, group in sorted(appts_by_day.items()):
            if len(group) < 2:
                continue
            by_time: dict[str, list[LifePlannerAppointmentItem]] = defaultdict(list)
            for g in group:
                if g.time_local:
                    by_time[g.time_local].append(g)
            overlapping_times = [t for t, slots in by_time.items() if len(slots) >= 2]
            if overlapping_times:
                reason = (
                    f"Exact time overlap on {day_iso} at {', '.join(overlapping_times)}."
                )
                sev = "HIGH"
            else:
                reason = f"{len(group)} appointments scheduled on {day_iso}."
                sev = "WARN"
            appointment_conflicts.append(
                ConflictInsight(
                    date_local=day_iso,
                    severity=sev,  # type: ignore[arg-type]
                    item_ids=tuple(a.id for a in group),
                    item_titles=tuple(a.title for a in group),
                    reason=reason,
                    recommendation=f"Review appointment timing on {day_iso} ({reason})",
                )
            )
            for g in group:
                conflict_reasons_by_id[g.id] = reason

        appointments: list[LifePlannerAppointmentItem] = [
            LifePlannerAppointmentItem(
                id=a.id,
                title=a.title,
                description=a.description,
                date_local=a.date_local,
                time_local=a.time_local,
                location=a.location,
                source_type=a.source_type,
                source_reference=a.source_reference,
                confirmation_status=a.confirmation_status,
                days_remaining=a.days_remaining,
                has_conflict=a.id in conflict_reasons_by_id,
                conflict_reason=conflict_reasons_by_id.get(a.id),
            )
            for a in sorted(
                appointments_raw,
                key=lambda x: (x.days_remaining, x.time_local or "99:99", x.title.lower()),
            )
        ]

        # Include unapproved Gmail appointment/deadline conflict awareness already checked above
        timeline.sort(
            key=lambda it: (
                it.days_remaining if it.days_remaining is not None else 999999,
                it.event_time_local or "99:99",
                it.title.lower(),
            )
        )
        events.sort(
            key=lambda it: (
                it.days_remaining if it.days_remaining is not None else 999999,
                it.event_time_local or "99:99",
                it.title.lower(),
            )
        )

        timeline_groups: dict[str, list[LifePlannerEntry]] = {
            "OVERDUE": [],
            "TODAY": [],
            "TOMORROW": [],
            "THIS_WEEK": [],
            "NEXT_WEEK": [],
            "LATER": [],
            "UNCERTAIN": [],
        }
        for entry in timeline:
            timeline_groups[entry.horizon_group].append(entry)

        serialized_chores = [_serialize_chore(c) for c in chores]
        pending_tasks = [c for c in serialized_chores if c["status"] != "COMPLETED"]
        completed_tasks = [c for c in serialized_chores if c["status"] == "COMPLETED"]
        kids_tasks = [c for c in serialized_chores if c.get("task_audience") == "KID"]
        kids_pending = [c for c in kids_tasks if c["status"] != "COMPLETED"]
        kids_completed = [c for c in kids_tasks if c["status"] == "COMPLETED"]

        overdue_count = len(timeline_groups["OVERDUE"])
        upcoming_deadlines_count = sum(1 for d in deadlines if d.days_remaining >= 0)
        confirmed_birthdays_count = sum(1 for b in birthdays if b.confirmed)
        upcoming_appts_count = sum(1 for a in appointments if a.days_remaining >= 0)
        upcoming_events_count = sum(1 for e in events if (e.days_remaining or 0) >= 0)

        counts = {
            "pending_tasks": len(pending_tasks),
            "upcoming_deadlines": upcoming_deadlines_count,
            "birthdays": confirmed_birthdays_count,
            "appointments": upcoming_appts_count,
            "overdue_items": overdue_count,
            "upcoming_events": upcoming_events_count,
            "kids_pending_tasks": len(kids_pending),
            "kids_completed_tasks": len(kids_completed),
            "parent_pending_review": len(parent_review),
            "completed_items": len(completed_tasks),
        }

        _ = notified_keys  # Referenced cleanly via active_reminders
        return LifePlannerOverview(
            generated_at_utc=now_dt.isoformat(),
            timezone_name=household.timezone_name,
            local_date=today_local.isoformat(),
            counts=counts,
            timeline_groups=timeline_groups,
            timeline=timeline,
            tasks=serialized_chores,
            kids_tasks=kids_tasks,
            completed_tasks=completed_tasks,
            deadlines=deadlines,
            deadline_conflicts=deadline_conflicts,
            appointments=appointments,
            appointment_conflicts=appointment_conflicts,
            birthdays=birthdays,
            events=events,
            parent_review=parent_review,
            gmail_extractions=gmail_extractions,
            active_reminders=active_reminders,
            reminder_preferences=prefs,
        )
