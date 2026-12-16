"""Local-first read-only Gmail integration & Weekly Routine Intelligence."""

from homeguard.gmail.intelligence import (
    GMAIL_CATEGORIES,
    ActivityKind,
    EmailAnalysisResult,
    EmailMessageInput,
    ExtractedEmailTask,
    ExtractionConfidence,
    RecurrencePattern,
    TaskCategory,
    TaskWeekday,
    analyze_email_message,
    compute_task_fingerprint,
)
from homeguard.gmail.oauth_client import (
    GMAIL_READONLY_SCOPE,
    GmailAuthError,
    GmailOAuthClient,
    GmailOAuthNotConfiguredError,
    GmailSyncService,
    HttpTransport,
    HttpxTransport,
)
from homeguard.gmail.repository import (
    GmailConnectionView,
    GmailRepository,
    ProposedWeeklyTaskRecord,
)
from homeguard.gmail.weekly_planner import (
    PlacementSuggestion,
    ScheduleConflict,
    WeeklyPlanSummary,
    build_weekly_plan,
)

__all__ = [
    "GMAIL_CATEGORIES",
    "GMAIL_READONLY_SCOPE",
    "ActivityKind",
    "EmailAnalysisResult",
    "EmailMessageInput",
    "ExtractedEmailTask",
    "ExtractionConfidence",
    "GmailAuthError",
    "GmailConnectionView",
    "GmailOAuthClient",
    "GmailOAuthNotConfiguredError",
    "GmailRepository",
    "GmailSyncService",
    "HttpTransport",
    "HttpxTransport",
    "PlacementSuggestion",
    "ProposedWeeklyTaskRecord",
    "RecurrencePattern",
    "ScheduleConflict",
    "TaskCategory",
    "TaskWeekday",
    "WeeklyPlanSummary",
    "analyze_email_message",
    "build_weekly_plan",
    "compute_task_fingerprint",
]
