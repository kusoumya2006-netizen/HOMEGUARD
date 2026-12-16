"""Deterministic proactive household evaluator, conflict analyzer, & briefing builder."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from homeguard.adapters.home_assistant.client import HomeAssistantSnapshot
from homeguard.gmail.repository import ProposedWeeklyTaskRecord
from homeguard.gmail.weekly_planner import build_weekly_plan
from homeguard.persistence.household_repository import (
    HouseholdChoreRecord,
    HouseholdMemoryRecord,
    HouseholdResourceRecord,
    ImportantDateRecord,
    MaintenanceReminderRecord,
)

BriefingHorizon = Literal["morning", "afternoon", "evening", "weekly"]
HorizonSelector = Literal["auto", "morning", "afternoon", "evening", "weekly"]
RecommendationCategory = Literal[
    "DEADLINE",
    "CONFLICT",
    "CHORE",
    "GROCERY",
    "EXPIRY",
    "MAINTENANCE",
    "IMPORTANT_DATE",
    "PREPARATION",
    "DEVICE_HEALTH",
]
RecommendationUrgency = Literal["high", "medium", "low"]
RecommendationActionKind = Literal[
    "CREATE_CHORE",
    "ADD_GROCERY",
    "CREATE_MAINTENANCE",
    "REVIEW_WEEKLY_PLAN",
    "CHECK_OPERATIONS",
]


@dataclass(frozen=True, slots=True)
class ProactiveRecommendation:
    """Single explainable, confirmation-gated household recommendation."""

    id: str
    category: RecommendationCategory
    urgency: RecommendationUrgency
    title: str
    why: str
    suggested_action_label: str
    requires_confirmation: bool
    confirmed_fact: bool
    action_kind: RecommendationActionKind | None
    action_payload: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class HouseholdBriefing:
    """Proactive daily or weekly household summary separating facts & suggestions."""

    horizon: BriefingHorizon
    headline: str
    summary: str
    confirmed_facts: tuple[str, ...]
    recommendations: tuple[ProactiveRecommendation, ...]
    schedule_conflicts: tuple[dict[str, str], ...]
    generated_at_utc: str


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    text = raw.strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None
    return None


def _parse_mm_dd(raw: str | None, *, ref_year: int) -> date | None:
    if not raw:
        return None
    text = raw.strip()
    if len(text) == 5 and text[2] in {"-", "/"}:
        try:
            month = int(text[:2])
            day = int(text[3:])
            return date(ref_year, month, day)
        except ValueError:
            return None
    return _parse_iso_date(text)


def resolve_horizon(
    selector: HorizonSelector, now_local: datetime | None = None
) -> BriefingHorizon:
    """Resolve 'auto' horizon into morning/afternoon/evening from local clock."""
    if selector != "auto":
        return selector
    current = now_local or datetime.now()
    if current.hour < 12:
        return "morning"
    if current.hour < 17:
        return "afternoon"
    return "evening"


def analyze_household_state(
    *,
    chores: list[HouseholdChoreRecord],
    resources: list[HouseholdResourceRecord],
    important_dates: list[ImportantDateRecord],
    maintenance: list[MaintenanceReminderRecord],
    memories: list[HouseholdMemoryRecord],
    gmail_tasks: list[ProposedWeeklyTaskRecord],
    ha_snapshot: HomeAssistantSnapshot | None,
    horizon_selector: HorizonSelector = "auto",
    today_local: date | None = None,
    now_local: datetime | None = None,
) -> HouseholdBriefing:
    """Evaluate all authorized local household domains to produce proactive recommendations."""
    ref_local = now_local or datetime.now()
    today = today_local or ref_local.date()
    horizon = resolve_horizon(horizon_selector, ref_local)
    lookahead_days = 7 if horizon == "weekly" else 3
    cutoff_date = today + timedelta(days=lookahead_days)

    recs: list[ProactiveRecommendation] = []
    seen_ids: set[str] = set()
    confirmed_facts: list[str] = []

    def _add(rec: ProactiveRecommendation) -> None:
        if rec.id not in seen_ids:
            seen_ids.add(rec.id)
            recs.append(rec)

    pending_chores = [c for c in chores if c.status == "PENDING"]
    chore_titles_lower = " ".join(c.title.lower() for c in pending_chores)

    # 1. Gmail-derived deadlines, exams, & school tasks (parent-only when caller authorized)
    active_gmail_tasks = [t for t in gmail_tasks if t.status in {"PROPOSED", "APPROVED"}]
    for task in active_gmail_tasks:
        due_d = _parse_iso_date(task.due_date_local)
        if due_d is not None and due_d <= cutoff_date:
            delta = (due_d - today).days
            when_label = (
                "overdue"
                if delta < 0
                else "today"
                if delta == 0
                else "tomorrow"
                if delta == 1
                else f"in {delta} days ({due_d.isoformat()})"
            )
            urgency: RecommendationUrgency = "high" if delta <= 1 else "medium"
            _add(
                ProactiveRecommendation(
                    id=f"deadline-{task.id}",
                    category="DEADLINE",
                    urgency=urgency,
                    title=f"Upcoming deadline: {task.title}",
                    why=(
                        f"Confirmed from authorized schedule entry: due {when_label} "
                        f"({task.status.lower()})."
                    ),
                    suggested_action_label="Review in Weekly Plan",
                    requires_confirmation=True,
                    confirmed_fact=True,
                    action_kind="REVIEW_WEEKLY_PLAN",
                    action_payload={"task_id": task.id},
                )
            )
            # Check missing prep chore for deadlines due within 2 days
            prep_keywords = [w for w in task.title.lower().split() if len(w) >= 4]
            has_prep = any(w in chore_titles_lower for w in prep_keywords[:2])
            if not has_prep and delta >= 0:
                _add(
                    ProactiveRecommendation(
                        id=f"prep-{task.id}",
                        category="PREPARATION",
                        urgency="high" if delta <= 1 else "medium",
                        title=f"Schedule preparation for '{task.title}'",
                        why=(
                            f"No matching preparation task exists yet for '{task.title}' "
                            f"(due {when_label})."
                        ),
                        suggested_action_label="Add preparation task",
                        requires_confirmation=True,
                        confirmed_fact=False,
                        action_kind="CREATE_CHORE",
                        action_payload={
                            "title": f"Prepare: {task.title}",
                            "assigned_member_name": "Child",
                            "recurrence": "ONCE",
                            "due_date_local": today.isoformat(),
                        },
                    )
                )

    # 2. Schedule overlaps in weekly plan
    conflicts = [
        {
            "weekday": c.weekday,
            "time": c.time_range,
            "task_a_title": c.task_a_title,
            "task_b_title": c.task_b_title,
            "reason": c.reason,
        }
        for c in build_weekly_plan(active_gmail_tasks).conflicts
    ]
    for idx, conflict in enumerate(conflicts[:3]):
        _add(
            ProactiveRecommendation(
                id=f"conflict-{idx}-{conflict.get('weekday', 'day')}",
                category="CONFLICT",
                urgency="high",
                title=(
                    f"Schedule overlap on {conflict.get('weekday', '')} "
                    f"at {conflict.get('time', '')}"
                ),
                why=(
                    f"Two events share the same slot: {conflict.get('task_a_title', 'Task A')} "
                    f"and {conflict.get('task_b_title', 'Task B')}."
                ),
                suggested_action_label="Resolve conflict in Weekly Plan",
                requires_confirmation=True,
                confirmed_fact=True,
                action_kind="REVIEW_WEEKLY_PLAN",
                action_payload={"weekday": conflict.get("weekday", "")},
            )
        )

    # 3. Important household dates & birthdays + guest/event prep check
    upcoming_dates: list[tuple[ImportantDateRecord, int]] = []
    for item in important_dates:
        ev_date = _parse_iso_date(item.full_date_local) or _parse_mm_dd(
            item.date_mm_dd, ref_year=today.year
        )
        if ev_date is None:
            continue
        delta = (ev_date - today).days
        if 0 <= delta <= lookahead_days:
            upcoming_dates.append((item, delta))
            when_str = "today" if delta == 0 else "tomorrow" if delta == 1 else f"in {delta} days"
            _add(
                ProactiveRecommendation(
                    id=f"date-{item.id}",
                    category="IMPORTANT_DATE",
                    urgency="high" if delta <= 1 else "medium",
                    title=f"Upcoming {item.category.replace('_', ' ').lower()}: {item.title}",
                    why=f"Saved family calendar entry occurs {when_str} ({ev_date.isoformat()}).",
                    suggested_action_label="Add preparation reminder",
                    requires_confirmation=True,
                    confirmed_fact=True,
                    action_kind="CREATE_CHORE",
                    action_payload={
                        "title": f"Prep for {item.title}",
                        "assigned_member_name": "Household",
                        "recurrence": "ONCE",
                        "due_date_local": today.isoformat(),
                    },
                )
            )

    # 4. Pending & repeatedly postponed chores
    for chore in pending_chores:
        due_d = _parse_iso_date(chore.due_date_local)
        created_d = _parse_iso_date(chore.created_at_utc)
        postponed = chore.reminder_count >= 1 or (
            created_d is not None and (today - created_d).days >= 1
        )
        overdue = due_d is not None and due_d <= today
        if postponed or overdue:
            reason_parts: list[str] = []
            if overdue and due_d is not None:
                reason_parts.append(f"due {due_d.isoformat()}")
            if chore.reminder_count >= 1:
                reason_parts.append(f"reminded {chore.reminder_count} time(s)")
            elif created_d is not None and (today - created_d).days >= 1:
                reason_parts.append("open since yesterday or earlier")
            _add(
                ProactiveRecommendation(
                    id=f"chore-{chore.id}",
                    category="CHORE",
                    urgency="high" if overdue else "medium",
                    title=f"Follow up on '{chore.title}' ({chore.assigned_member_name})",
                    why=f"Chore remains pending ({', '.join(reason_parts)}).",
                    suggested_action_label="Open Routines & Chores",
                    requires_confirmation=False,
                    confirmed_fact=True,
                    action_kind=None,
                    action_payload=None,
                )
            )

    # 5. Low grocery/essential inventory & expiring pantry items
    low_stock = [r for r in resources if r.low_stock or r.in_shopping_list]
    for res in low_stock[:5]:
        _add(
            ProactiveRecommendation(
                id=f"low-{res.id}",
                category="GROCERY",
                urgency="high" if res.quantity == 0 else "medium",
                title=f"Restock {res.name} ({res.quantity} {res.unit} left)",
                why=(
                    f"Stock ({res.quantity}) is at/below threshold ({res.low_stock_threshold})"
                    + (" and item is recurring." if res.is_recurring else ".")
                ),
                suggested_action_label="Add restock note / plan",
                requires_confirmation=True,
                confirmed_fact=True,
                action_kind="ADD_GROCERY",
                action_payload={"name": res.name, "category": res.category, "quantity": 0},
            )
        )

    expiring_items: list[HouseholdResourceRecord] = []
    for res in resources:
        exp_d = _parse_iso_date(res.expires_on_local)
        if exp_d is not None and (exp_d - today).days <= 3:
            expiring_items.append(res)
            delta = (exp_d - today).days
            exp_label = (
                "expired"
                if delta < 0
                else "expires today"
                if delta == 0
                else f"expires in {delta} day(s)"
            )
            _add(
                ProactiveRecommendation(
                    id=f"expiry-{res.id}",
                    category="EXPIRY",
                    urgency="high" if delta <= 1 else "medium",
                    title=f"Use or replace {res.name} ({exp_label})",
                    why=f"Inventory expiry date is recorded as {exp_d.isoformat()}.",
                    suggested_action_label="Review item in Resources",
                    requires_confirmation=True,
                    confirmed_fact=True,
                    action_kind="ADD_GROCERY",
                    action_payload={"name": res.name, "category": res.category, "quantity": 1},
                )
            )

    # 6. Home maintenance due soon & Home Assistant connectivity warnings
    maint_due: list[MaintenanceReminderRecord] = []
    for maint in maintenance:
        if maint.status == "COMPLETED":
            continue
        due_d = _parse_iso_date(maint.next_due_local)
        if due_d is not None and due_d <= cutoff_date:
            maint_due.append(maint)
            _add(
                ProactiveRecommendation(
                    id=f"maint-{maint.id}",
                    category="MAINTENANCE",
                    urgency="medium",
                    title=f"Maintenance due: {maint.title} ({maint.area})",
                    why=(
                        f"Scheduled due date is {due_d.isoformat()} "
                        f"(every {maint.interval_days}d)."
                    ),
                    suggested_action_label="Add to Chores / Operations",
                    requires_confirmation=True,
                    confirmed_fact=True,
                    action_kind="CREATE_CHORE",
                    action_payload={
                        "title": f"Maintenance: {maint.title}",
                        "assigned_member_name": "Adult",
                        "recurrence": "ONCE",
                        "due_date_local": due_d.isoformat(),
                    },
                )
            )

    if ha_snapshot is not None and ha_snapshot.configured and not ha_snapshot.connected:
        _add(
            ProactiveRecommendation(
                id="ha-disconnected",
                category="DEVICE_HEALTH",
                urgency="high",
                title="Home Assistant bridge disconnected",
                why=ha_snapshot.detail,
                suggested_action_label="Inspect Home Operations",
                requires_confirmation=False,
                confirmed_fact=True,
                action_kind="CHECK_OPERATIONS",
                action_payload=None,
            )
        )

    # Confirmed factual summary lines (never fabricated)
    confirmed_facts.append(f"{len(pending_chores)} pending chore(s)")
    confirmed_facts.append(f"{len(low_stock)} low-stock / shopping item(s)")
    if expiring_items:
        confirmed_facts.append(f"{len(expiring_items)} item(s) expiring within 3 days")
    if upcoming_dates:
        confirmed_facts.append(f"{len(upcoming_dates)} upcoming family date(s)")
    if maint_due:
        confirmed_facts.append(f"{len(maint_due)} maintenance item(s) due")
    if active_gmail_tasks:
        confirmed_facts.append(f"{len(active_gmail_tasks)} synced weekly email task(s)")
    if conflicts:
        confirmed_facts.append(f"{len(conflicts)} schedule overlap(s) detected")

    urgency_rank = {"high": 0, "medium": 1, "low": 2}
    recs.sort(key=lambda r: urgency_rank[r.urgency])
    top_recs = recs[:8]

    headline_map: dict[BriefingHorizon, str] = {
        "morning": "Morning Household Briefing",
        "afternoon": "Afternoon Check-In Briefing",
        "evening": "Evening Wrap-Up & Tomorrow Prep",
        "weekly": "Weekly Household Outlook",
    }
    if not top_recs:
        summary = (
            f"All clear across household checks: {', '.join(confirmed_facts[:2])}. "
            "No urgent deadlines, conflicts, or expiring essentials detected."
        )
    else:
        lead_titles = "; ".join(r.title for r in top_recs[:3])
        summary = (
            f"{headline_map[horizon]}: {len(top_recs)} proactive item(s) to review — {lead_titles}."
        )

    # Touch unused memories count cleanly so caller privacy context stays grounded
    _ = len(memories)

    return HouseholdBriefing(
        horizon=horizon,
        headline=headline_map[horizon],
        summary=summary,
        confirmed_facts=tuple(confirmed_facts),
        recommendations=tuple(top_recs),
        schedule_conflicts=tuple(dict(c) for c in conflicts),
        generated_at_utc=datetime.now(tz=UTC).isoformat(),
    )
