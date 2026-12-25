"""Local-first Gmail OAuth 2.0 (readonly + send), incremental sync, notifications & intelligence."""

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
from homeguard.gmail.notifier import (
    GmailNotificationService,
    build_rfc2822_email_raw,
)
from homeguard.gmail.oauth_client import (
    GMAIL_READONLY_SCOPE,
    GMAIL_REQUIRED_SCOPES,
    GMAIL_SEND_SCOPE,
    GmailAuthError,
    GmailOAuthClient,
    GmailOAuthNotConfiguredError,
    GmailSyncService,
    HttpTransport,
    HttpxTransport,
)
from homeguard.gmail.repository import (
    GmailConnectionView,
    GmailNotificationLogRecord,
    GmailProcessedMessageRecord,
    GmailRepository,
    GmailTrustedSenderRecord,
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
    "GMAIL_REQUIRED_SCOPES",
    "GMAIL_SEND_SCOPE",
    "ActivityKind",
    "EmailAnalysisResult",
    "EmailMessageInput",
    "ExtractedEmailTask",
    "ExtractionConfidence",
    "GmailAuthError",
    "GmailConnectionView",
    "GmailNotificationLogRecord",
    "GmailNotificationService",
    "GmailOAuthClient",
    "GmailOAuthNotConfiguredError",
    "GmailProcessedMessageRecord",
    "GmailRepository",
    "GmailSyncService",
    "GmailTrustedSenderRecord",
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
    "build_rfc2822_email_raw",
    "build_weekly_plan",
    "compute_task_fingerprint",
]
