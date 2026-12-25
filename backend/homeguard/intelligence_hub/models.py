"""Typed domain models for the HOMEGUARD Unified Intelligence Hub."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

IntelRecordType = Literal[
    "BIRTHDAY",
    "DEADLINE",
    "APPOINTMENT",
    "EVENT",
    "PAYMENT_DUE",
    "RENEWAL",
    "TASK",
    "REMINDER",
]

IntelSourceType = Literal[
    "GMAIL",
    "MANUAL",
    "TASK",
    "HOUSEHOLD",
    "HOME_ASSISTANT",
]

IntelPriority = Literal["LOW", "NORMAL", "HIGH", "CRITICAL"]

IntelVerificationStatus = Literal[
    "PENDING_CONFIRMATION",
    "CONFIRMED",
    "REJECTED",
    "CONVERTED",
]

DeadlineBucket = Literal[
    "OVERDUE",
    "DUE_TODAY",
    "DUE_TOMORROW",
    "DUE_THIS_WEEK",
    "UPCOMING",
]


@dataclass(frozen=True, slots=True)
class ExtractedIntelligenceRecord:
    """Structured intelligence item stored without raw email body content."""

    id: str
    dedup_fingerprint: str
    source_type: IntelSourceType
    source_reference: str
    gmail_message_id: str | None
    sender: str | None
    sender_verified: bool
    title: str
    description: str
    record_type: IntelRecordType
    event_category: str
    event_date_local: str | None
    event_time_local: str | None
    deadline_local: str | None
    date_uncertain: bool
    ambiguity_reason: str | None
    priority: IntelPriority
    confidence: float
    verification_status: IntelVerificationStatus
    converted_target_type: str | None
    converted_target_id: str | None
    created_at_utc: str
    updated_at_utc: str
    reviewed_at_utc: str | None = None
    original_subject: str | None = None
    location: str | None = None


@dataclass(frozen=True, slots=True)
class BirthdayIntelligenceItem:
    """Birthday insight derived from confirmed household birthdays or pending email suggestions."""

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
    source_type: IntelSourceType
    source_reference: str
    preparation_suggestion: str | None = None


@dataclass(frozen=True, slots=True)
class DeadlineIntelligenceItem:
    """Unified deadline record aggregated from confirmed emails, chores, maintenance & hub items."""

    id: str
    source_type: IntelSourceType
    source_reference: str
    record_type: IntelRecordType
    title: str
    description: str
    deadline_local: str
    event_time_local: str | None
    days_remaining: int
    bucket: DeadlineBucket
    priority: IntelPriority
    verification_status: str
    confirmed: bool


@dataclass(frozen=True, slots=True)
class TimelineIntelligenceItem:
    """Chronological entry rendered in Coming Up and Calendar views."""

    id: str
    source_type: IntelSourceType
    source_reference: str
    record_type: IntelRecordType
    title: str
    description: str
    event_date_local: str
    event_time_local: str | None
    days_remaining: int
    priority: IntelPriority
    verification_status: str
    confirmed: bool


@dataclass(frozen=True, slots=True)
class ConflictInsight:
    """Detected same-day deadline overload or exact time-slot conflict."""

    date_local: str
    severity: Literal["WARN", "HIGH"]
    item_ids: tuple[str, ...]
    item_titles: tuple[str, ...]
    reason: str
    recommendation: str


@dataclass(frozen=True, slots=True)
class ReminderPreferenceRecord:
    """Parent-configurable Unified Intelligence Hub reminder preferences."""

    account_id: str
    deadline_lead_hours: int = 24
    birthday_lead_days: int = 7
    appointment_lead_hours: int = 12
    overdue_alerts_enabled: bool = True
    birthday_prep_suggestions_enabled: bool = True
    email_notifications_enabled: bool = False
    quiet_hours_start_hhmm: str = "21:30"
    quiet_hours_end_hhmm: str = "07:00"
    updated_at_utc: str = ""


@dataclass(frozen=True, slots=True)
class ReminderTriggerCandidate:
    """Deduplicated proactive reminder ready for dashboard alert or parent-approved email."""

    dedup_key: str
    category: Literal["DEADLINE", "BIRTHDAY", "APPOINTMENT", "OVERDUE"]
    reference_id: str
    title: str
    message: str
    priority: IntelPriority
    due_date_local: str | None
    already_notified: bool


@dataclass(frozen=True, slots=True)
class DailyIntelligenceBriefing:
    """Deterministic morning/afternoon/evening summary computed purely from stored records."""

    greeting: str
    generated_at_utc: str
    local_date: str
    timezone_name: str
    upcoming_deadlines_count: int
    appointments_tomorrow_count: int
    birthdays_soon_count: int
    pending_confirmations_count: int
    overdue_tasks_count: int
    highlights: tuple[str, ...]
    priority_insight: str
    recommendations: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class UnifiedIntelligenceHubOverview:
    """Complete snapshot powering all Intelligence Hub dashboard panels."""

    generated_at_utc: str
    timezone_name: str
    local_date: str
    counts: dict[str, int]
    briefing: DailyIntelligenceBriefing
    coming_up: list[TimelineIntelligenceItem] = field(default_factory=list)
    deadlines: list[DeadlineIntelligenceItem] = field(default_factory=list)
    conflicts: list[ConflictInsight] = field(default_factory=list)
    birthdays: list[BirthdayIntelligenceItem] = field(default_factory=list)
    pending_confirmations: list[ExtractedIntelligenceRecord] = field(default_factory=list)
    gmail_extractions: list[ExtractedIntelligenceRecord] = field(default_factory=list)
    confirmed_items: list[ExtractedIntelligenceRecord] = field(default_factory=list)
    household_calendar: list[dict[str, Any]] = field(default_factory=list)
    household_context: dict[str, Any] = field(default_factory=dict)
    reminder_preferences: ReminderPreferenceRecord | None = None
    active_reminders: list[ReminderTriggerCandidate] = field(default_factory=list)
