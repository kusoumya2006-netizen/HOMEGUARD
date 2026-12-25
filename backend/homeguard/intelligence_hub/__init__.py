"""Unified Intelligence Hub aggregating Gmail, Birthdays, Deadlines, Tasks & Home Context."""

from homeguard.intelligence_hub.aggregator import UnifiedIntelligenceHubService
from homeguard.intelligence_hub.birthdays import (
    build_birthday_intelligence,
    compute_next_birthday_date,
)
from homeguard.intelligence_hub.deadlines import analyze_deadlines_and_conflicts
from homeguard.intelligence_hub.extractor import (
    ExtractedCandidateDraft,
    build_dedup_fingerprint,
    extract_intelligence_from_email,
    resolve_dates_with_uncertainty,
    sanitize_untrusted_email_text,
)
from homeguard.intelligence_hub.models import (
    BirthdayIntelligenceItem,
    ConflictInsight,
    DailyIntelligenceBriefing,
    DeadlineBucket,
    DeadlineIntelligenceItem,
    ExtractedIntelligenceRecord,
    IntelPriority,
    IntelRecordType,
    IntelSourceType,
    IntelVerificationStatus,
    ReminderPreferenceRecord,
    ReminderTriggerCandidate,
    TimelineIntelligenceItem,
    UnifiedIntelligenceHubOverview,
)
from homeguard.intelligence_hub.repository import IntelligenceHubRepository

__all__ = [
    "BirthdayIntelligenceItem",
    "ConflictInsight",
    "DailyIntelligenceBriefing",
    "DeadlineBucket",
    "DeadlineIntelligenceItem",
    "ExtractedCandidateDraft",
    "ExtractedIntelligenceRecord",
    "IntelPriority",
    "IntelRecordType",
    "IntelSourceType",
    "IntelVerificationStatus",
    "IntelligenceHubRepository",
    "ReminderPreferenceRecord",
    "ReminderTriggerCandidate",
    "TimelineIntelligenceItem",
    "UnifiedIntelligenceHubOverview",
    "UnifiedIntelligenceHubService",
    "analyze_deadlines_and_conflicts",
    "build_birthday_intelligence",
    "build_dedup_fingerprint",
    "compute_next_birthday_date",
    "extract_intelligence_from_email",
    "resolve_dates_with_uncertainty",
    "sanitize_untrusted_email_text",
]
