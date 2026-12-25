"""Domain models for the dedicated HOMEGUARD Life Planner."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from homeguard.intelligence_hub.models import (
    ConflictInsight,
    DeadlineIntelligenceItem,
    ExtractedIntelligenceRecord,
    IntelPriority,
    ReminderPreferenceRecord,
    ReminderTriggerCandidate,
)

LifePlannerHorizonGroup = Literal[
    "OVERDUE",
    "TODAY",
    "TOMORROW",
    "THIS_WEEK",
    "NEXT_WEEK",
    "LATER",
    "UNCERTAIN",
]

LifePlannerCategory = Literal[
    "TASK",
    "DEADLINE",
    "BIRTHDAY",
    "APPOINTMENT",
    "EVENT",
    "REMINDER",
    "PAYMENT_DUE",
    "RENEWAL",
]


@dataclass(frozen=True, slots=True)
class LifePlannerEntry:
    """Single chronological item in the Unified Date-Wise To-Do Timeline."""

    id: str
    entity_kind: Literal["CHORE", "IMPORTANT_DATE", "MAINTENANCE", "EXTRACTED"]
    entity_id: str
    title: str
    description: str | None
    event_date_local: str | None
    event_time_local: str | None
    location: str | None
    category: LifePlannerCategory
    sub_category: str
    task_audience: Literal["ADULT", "KID"] | None
    assigned_member_name: str | None
    days_remaining: int | None
    horizon_group: LifePlannerHorizonGroup
    priority: IntelPriority
    source_type: str
    source_reference: str
    approval_status: str
    completion_status: Literal["PENDING", "COMPLETED"]
    verification_status: str
    date_uncertain: bool = False
    ambiguity_reason: str | None = None


@dataclass(frozen=True, slots=True)
class LifePlannerAppointmentItem:
    """Appointment item with location, source, confirmation, and overlap conflict status."""

    id: str
    title: str
    description: str | None
    date_local: str
    time_local: str | None
    location: str | None
    source_type: str
    source_reference: str
    confirmation_status: str
    days_remaining: int
    has_conflict: bool = False
    conflict_reason: str | None = None


@dataclass(frozen=True, slots=True)
class LifePlannerBirthdayItem:
    """Birthday insight including annual recurrence and reminder dispatch status."""

    id: str
    title: str
    person_label: str
    date_mm_dd: str
    next_occurrence_local: str
    days_remaining: int
    is_today: bool
    is_this_week: bool
    is_this_month: bool
    recurring_annual: bool
    confirmed: bool
    source_type: str
    source_reference: str
    reminder_status: str
    preparation_suggestion: str | None = None


@dataclass(frozen=True, slots=True)
class LifePlannerOverview:
    """Complete snapshot driving the standalone HOMEGUARD Life Planner page."""

    generated_at_utc: str
    timezone_name: str
    local_date: str
    counts: dict[str, int]
    timeline_groups: dict[str, list[LifePlannerEntry]]
    timeline: list[LifePlannerEntry]
    tasks: list[dict[str, Any]] = field(default_factory=list)
    kids_tasks: list[dict[str, Any]] = field(default_factory=list)
    completed_tasks: list[dict[str, Any]] = field(default_factory=list)
    deadlines: list[DeadlineIntelligenceItem] = field(default_factory=list)
    deadline_conflicts: list[ConflictInsight] = field(default_factory=list)
    appointments: list[LifePlannerAppointmentItem] = field(default_factory=list)
    appointment_conflicts: list[ConflictInsight] = field(default_factory=list)
    birthdays: list[LifePlannerBirthdayItem] = field(default_factory=list)
    events: list[LifePlannerEntry] = field(default_factory=list)
    parent_review: list[ExtractedIntelligenceRecord] = field(default_factory=list)
    gmail_extractions: list[ExtractedIntelligenceRecord] = field(default_factory=list)
    active_reminders: list[ReminderTriggerCandidate] = field(default_factory=list)
    reminder_preferences: ReminderPreferenceRecord | None = None
