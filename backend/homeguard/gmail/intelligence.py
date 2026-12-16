"""Local deterministic child-responsibility email classifier and task extractor.

Security & privacy boundaries:
- Zero cloud LLM calls or external network calls.
- Email subjects and bodies are strictly untrusted input.
- Raw bodies are processed only in memory and never returned for storage or logging.
- Extracted items are ALWAYS created as unconfirmed proposals (status=PROPOSED) and can
  never establish child identity, physical verification, or bypass HOMEGUARD safety FSM rules.
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

TaskCategory = Literal[
    "HOMEWORK",
    "EXAM",
    "SCHOOL_EVENT",
    "PROJECT",
    "EXTRACURRICULAR",
    "CLASS_TUITION",
    "PARENT_TEACHER",
    "RECURRING_RESPONSIBILITY",
]

ActivityKind = Literal["DEADLINE", "SCHEDULED_ACTIVITY"]

TaskWeekday = Literal[
    "MONDAY",
    "TUESDAY",
    "WEDNESDAY",
    "THURSDAY",
    "FRIDAY",
    "SATURDAY",
    "SUNDAY",
    "UNSCHEDULED",
]

RecurrencePattern = Literal["ONCE", "WEEKLY", "WEEKDAYS", "DAILY"]
ExtractionConfidence = Literal["HIGH", "MEDIUM", "LOW"]

GMAIL_CATEGORIES: tuple[TaskCategory, ...] = (
    "HOMEWORK",
    "EXAM",
    "SCHOOL_EVENT",
    "PROJECT",
    "EXTRACURRICULAR",
    "CLASS_TUITION",
    "PARENT_TEACHER",
    "RECURRING_RESPONSIBILITY",
)

WEEKDAYS_ORDER: tuple[TaskWeekday, ...] = (
    "MONDAY",
    "TUESDAY",
    "WEDNESDAY",
    "THURSDAY",
    "FRIDAY",
    "SATURDAY",
    "SUNDAY",
)

_WEEKDAY_LOOKUP: dict[str, TaskWeekday] = {
    "monday": "MONDAY",
    "mon": "MONDAY",
    "tuesday": "TUESDAY",
    "tue": "TUESDAY",
    "tues": "TUESDAY",
    "wednesday": "WEDNESDAY",
    "wed": "WEDNESDAY",
    "thursday": "THURSDAY",
    "thu": "THURSDAY",
    "thur": "THURSDAY",
    "thurs": "THURSDAY",
    "friday": "FRIDAY",
    "fri": "FRIDAY",
    "saturday": "SATURDAY",
    "sat": "SATURDAY",
    "sunday": "SUNDAY",
    "sun": "SUNDAY",
}

_MONTH_LOOKUP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_NEGATIVE_SPAM_FINANCE_SIGNALS: tuple[str, ...] = (
    "unsubscribe",
    "promo code",
    "flash sale",
    "discount",
    "% off",
    "credit card",
    "bank statement",
    "wire transfer",
    "account balance",
    "one-time passcode",
    "verification code",
    "security alert",
    "tracking number",
    "package delivered",
    "order shipped",
    "subscription renewal",
    "black friday",
    "limited-time offer",
    "crypto",
    "loan approved",
    "newsletter",
)

_CATEGORY_KEYWORDS: tuple[tuple[TaskCategory, tuple[str, ...]], ...] = (
    (
        "EXAM",
        (
            "exam",
            "examination",
            "quiz",
            "midterm",
            "final test",
            "spelling test",
            "math test",
            "assessment",
        ),
    ),
    (
        "PROJECT",
        (
            "project due",
            "science project",
            "book report",
            "diorama",
            "poster board",
            "presentation due",
            "group project",
        ),
    ),
    (
        "HOMEWORK",
        (
            "homework",
            "assignment",
            "worksheet",
            "reading log",
            "study packet",
            "practice sheet",
            "problem set",
        ),
    ),
    (
        "PARENT_TEACHER",
        (
            "parent-teacher",
            "parent teacher",
            "teacher conference",
            "permission slip",
            "consent form",
            "report card",
            "from ms.",
            "from mr.",
            "mrs.",
            "homeroom teacher",
        ),
    ),
    (
        "CLASS_TUITION",
        (
            "tuition",
            "tutoring",
            "kumon",
            "math class",
            "coding class",
            "language class",
            "piano lesson",
            "violin lesson",
            "music lesson",
            "swim lesson",
        ),
    ),
    (
        "EXTRACURRICULAR",
        (
            "soccer practice",
            "basketball practice",
            "swim practice",
            "karate",
            "ballet",
            "gymnastics",
            "recital",
            "rehearsal",
            "scout meeting",
            "robotics club",
            "chess club",
            "extracurricular",
        ),
    ),
    (
        "SCHOOL_EVENT",
        (
            "field trip",
            "school assembly",
            "picture day",
            "science fair",
            "school concert",
            "school play",
            "spirit day",
            "sports day",
            "book fair",
            "back to school",
        ),
    ),
    (
        "RECURRING_RESPONSIBILITY",
        (
            "every monday",
            "every tuesday",
            "every wednesday",
            "every thursday",
            "every friday",
            "every week",
            "weekly library",
            "pe kit",
            "gym uniform",
            "library book",
            "bring water bottle",
        ),
    ),
)

_CHILD_CONTEXT_MARKERS: tuple[str, ...] = (
    "school",
    "student",
    "grade",
    "class",
    "classroom",
    "teacher",
    "coach",
    "homework",
    "exam",
    "practice",
    "tuition",
    "lesson",
    "permission slip",
    "backpack",
    "library book",
    "rehearsal",
    "campus",
)

_DEADLINE_MARKERS: tuple[str, ...] = (
    "due",
    "deadline",
    "submit",
    "turn in",
    "hand in",
    "exam",
    "quiz",
    "test",
    "bring by",
    "signed by",
    "return by",
)

_SCHEDULE_MARKERS: tuple[str, ...] = (
    "practice",
    "lesson",
    "tuition",
    "class",
    "session",
    "conference",
    "rehearsal",
    "recital",
    "assembly",
    "meeting",
    "field trip",
)

_TIME_RE = re.compile(
    r"\b([01]?\d|2[0-3])(?::([0-5]\d))?\s*(a\.?m\.?|p\.?m\.?)?\b",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_MONTH_DAY_RE = re.compile(
    r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,\s*(20\d{2}))?\b",
    re.IGNORECASE,
)
_SLASH_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(20\d{2}))?\b")
_WEEKDAY_RE = re.compile(
    r"\b(?:(every)\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday"
    r"|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(s)?\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class EmailMessageInput:
    """In-memory Gmail payload passed to local extractor (body is never persisted)."""

    message_id: str
    thread_id: str | None
    subject: str
    sender: str
    received_at_utc: str | None
    body_text: str


@dataclass(frozen=True, slots=True)
class ExtractedEmailTask:
    """Normalized child responsibility proposal derived from a relevant email."""

    fingerprint_sha256: str
    source_message_id: str
    source_reference: str
    title: str
    description: str
    category: TaskCategory
    activity_kind: ActivityKind
    weekday: TaskWeekday
    due_date_local: str | None
    scheduled_time_local: str | None
    duration_minutes: int
    recurrence: RecurrencePattern
    confidence: ExtractionConfidence
    ambiguity_note: str | None
    extracted_at_utc: str


@dataclass(frozen=True, slots=True)
class EmailAnalysisResult:
    """Result of evaluating one Gmail message locally."""

    message_id: str
    classification: Literal["RELEVANT", "IGNORED"]
    reason: str
    subject_summary: str
    sender_label: str
    source_reference: str
    tasks: tuple[ExtractedEmailTask, ...]


def _sanitize_untrusted_text(raw: str, *, max_len: int) -> str:
    """Strip HTML/control characters and normalize whitespace safely."""
    no_tags = re.sub(r"<[^>]+>", " ", html.unescape(raw or ""))
    no_ctrl = re.sub(r"[\x00-\x1f\x7f]+", " ", no_tags)
    collapsed = re.sub(r"\s+", " ", no_ctrl).strip()
    if len(collapsed) > max_len:
        return collapsed[: max_len - 1].rstrip() + "…"
    return collapsed


def _strip_subject_prefixes(subject: str) -> str:
    cleaned = subject.strip()
    while True:
        updated = re.sub(
            r"^(?:re|fwd|fw|reminder|update)\s*:\s*",
            "",
            cleaned,
            flags=re.IGNORECASE,
        ).strip()
        if updated == cleaned:
            return cleaned
        cleaned = updated


def compute_task_fingerprint(
    *,
    title: str,
    category: TaskCategory,
    weekday: TaskWeekday,
    due_date_local: str | None,
    scheduled_time_local: str | None,
) -> str:
    """Compute a deterministic duplicate-detection hash across follow-up emails."""
    norm_title = re.sub(r"[^a-z0-9]+", " ", _strip_subject_prefixes(title).lower()).strip()
    canonical = "|".join(
        [
            norm_title[:96],
            category,
            weekday,
            due_date_local or "",
            scheduled_time_local or "",
        ]
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_reference_date(received_at_utc: str | None, now_utc: datetime) -> date:
    if received_at_utc:
        try:
            parsed = datetime.fromisoformat(received_at_utc.replace("Z", "+00:00"))
            return parsed.astimezone(UTC).date()
        except ValueError:
            pass
    return now_utc.astimezone(UTC).date()


def _date_to_weekday(target: date) -> TaskWeekday:
    return WEEKDAYS_ORDER[target.weekday()]


def _extract_dates(text: str, ref_date: date) -> list[date]:
    found: list[date] = []
    for match in _ISO_DATE_RE.finditer(text):
        try:
            found.append(date(int(match.group(1)), int(match.group(2)), int(match.group(3))))
        except ValueError:
            continue
    for match in _MONTH_DAY_RE.finditer(text):
        month_num = _MONTH_LOOKUP.get(match.group(1).lower())
        day_num = int(match.group(2))
        year_num = int(match.group(4)) if match.group(4) else ref_date.year
        if month_num is not None:
            try:
                candidate = date(year_num, month_num, day_num)
                if match.group(4) is None and candidate < ref_date - timedelta(days=30):
                    candidate = date(year_num + 1, month_num, day_num)
                found.append(candidate)
            except ValueError:
                continue
    for match in _SLASH_DATE_RE.finditer(text):
        m_num = int(match.group(1))
        d_num = int(match.group(2))
        y_num = int(match.group(3)) if match.group(3) else ref_date.year
        try:
            candidate = date(y_num, m_num, d_num)
            if match.group(3) is None and candidate < ref_date - timedelta(days=30):
                candidate = date(y_num + 1, m_num, d_num)
            found.append(candidate)
        except ValueError:
            continue
    # Preserve order while deduplicating exact dates
    deduped: list[date] = []
    for item in found:
        if item not in deduped:
            deduped.append(item)
    return deduped


def _extract_time_24h(text: str) -> str | None:
    for match in _TIME_RE.finditer(text):
        hour = int(match.group(1))
        minute_str = match.group(2)
        ampm = (match.group(3) or "").lower().replace(".", "")
        if not minute_str and not ampm:
            # Skip standalone numbers such as dates or room numbers.
            continue
        minute = int(minute_str) if minute_str else 0
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        if 6 <= hour <= 22 and 0 <= minute <= 59:
            return f"{hour:02d}:{minute:02d}"
    return None


def _extract_recurrence_and_weekdays(text: str) -> tuple[RecurrencePattern, list[TaskWeekday]]:
    lowered = text.lower()
    weekdays: list[TaskWeekday] = []
    recurring_hit = any(
        phrase in lowered
        for phrase in ("every week", "weekly", "each week", "every day", "daily", "each weekday")
    )
    for match in _WEEKDAY_RE.finditer(lowered):
        every_prefix = bool(match.group(1))
        plural_suffix = bool(match.group(3))
        day = _WEEKDAY_LOOKUP.get(match.group(2).lower())
        if day is not None and day not in weekdays:
            weekdays.append(day)
        if every_prefix or plural_suffix:
            recurring_hit = True

    if "every day" in lowered or "daily" in lowered:
        return "DAILY", weekdays
    if "weekdays" in lowered or "each weekday" in lowered or "mon-fri" in lowered:
        return "WEEKDAYS", weekdays
    if recurring_hit:
        return "WEEKLY", weekdays
    return "ONCE", weekdays


def _classify_category(combined_lower: str) -> tuple[TaskCategory | None, int]:
    best_cat: TaskCategory | None = None
    best_score = 0
    for cat, keywords in _CATEGORY_KEYWORDS:
        hits = sum(1 for kw in keywords if kw in combined_lower)
        if hits > best_score:
            best_score = hits
            best_cat = cat
    return best_cat, best_score


def analyze_email_message(
    msg: EmailMessageInput,
    *,
    now_utc: datetime | None = None,
) -> EmailAnalysisResult:
    """Deterministically classify and extract child responsibility proposals locally."""
    effective_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    extracted_iso = effective_now.isoformat()

    subject_clean = _sanitize_untrusted_text(msg.subject, max_len=160)
    sender_clean = _sanitize_untrusted_text(msg.sender, max_len=120)
    body_clean = _sanitize_untrusted_text(msg.body_text, max_len=2400)
    combined = f"{subject_clean}. {body_clean}".strip()
    combined_lower = combined.lower()

    source_ref = (
        f"gmail:{msg.message_id} | From: {sender_clean or 'unknown'} | "
        f"Subject: {subject_clean or '(no subject)'} | "
        f"Date: {msg.received_at_utc or 'unknown'}"
    )

    negative_hits = sum(1 for sig in _NEGATIVE_SPAM_FINANCE_SIGNALS if sig in combined_lower)
    category, cat_hits = _classify_category(combined_lower)
    child_context_hits = sum(1 for m in _CHILD_CONTEXT_MARKERS if m in combined_lower)

    if category is None or (negative_hits >= 1 and cat_hits == 1 and child_context_hits == 0):
        return EmailAnalysisResult(
            message_id=msg.message_id,
            classification="IGNORED",
            reason="No qualifying child responsibility signals detected.",
            subject_summary=subject_clean or "(no subject)",
            sender_label=sender_clean or "unknown",
            source_reference=source_ref,
            tasks=(),
        )

    if negative_hits >= 2 and cat_hits < 2:
        return EmailAnalysisResult(
            message_id=msg.message_id,
            classification="IGNORED",
            reason="Filtered promotional, financial, or newsletter message.",
            subject_summary=subject_clean or "(no subject)",
            sender_label=sender_clean or "unknown",
            source_reference=source_ref,
            tasks=(),
        )

    ref_date = _parse_reference_date(msg.received_at_utc, effective_now)
    dates = _extract_dates(combined, ref_date)
    time_24h = _extract_time_24h(combined)
    recurrence, explicit_weekdays = _extract_recurrence_and_weekdays(combined)

    ambiguity_reasons: list[str] = []
    if len(dates) > 1 or len(explicit_weekdays) > 1:
        ambiguity_reasons.append(
            "Email mentions multiple dates or weekdays; confirm exact schedule before approving."
        )
    if (
        "tbd" in combined_lower
        or "to be confirmed" in combined_lower
        or "pending" in combined_lower
    ):
        ambiguity_reasons.append("Schedule marked TBD or tentative in source email.")

    due_date_local: str | None = dates[0].isoformat() if dates else None
    weekday: TaskWeekday = "UNSCHEDULED"
    if explicit_weekdays:
        weekday = explicit_weekdays[0]
    elif dates:
        weekday = _date_to_weekday(dates[0])
    elif recurrence in ("DAILY", "WEEKDAYS"):
        weekday = "MONDAY"
    else:
        ambiguity_reasons.append("Missing specific day or due date.")

    if time_24h is None:
        ambiguity_reasons.append("Missing specific time of day.")

    is_deadline = category in ("HOMEWORK", "EXAM", "PROJECT") or (
        any(marker in combined_lower for marker in _DEADLINE_MARKERS)
        and not any(marker in combined_lower for marker in _SCHEDULE_MARKERS)
    )
    activity_kind: ActivityKind = "DEADLINE" if is_deadline else "SCHEDULED_ACTIVITY"

    # Compute conservative deterministic confidence
    if weekday != "UNSCHEDULED" and (due_date_local or recurrence != "ONCE") and time_24h:
        confidence: ExtractionConfidence = "HIGH" if not ambiguity_reasons else "MEDIUM"
    elif weekday != "UNSCHEDULED" or due_date_local is not None or cat_hits >= 2:
        confidence = "MEDIUM"
    else:
        confidence = "LOW"

    title_base = _strip_subject_prefixes(subject_clean) or f"{category.replace('_', ' ').title()}"
    title = _sanitize_untrusted_text(title_base, max_len=100)
    desc_text = _sanitize_untrusted_text(body_clean or subject_clean, max_len=180)
    ambiguity_note = " ".join(ambiguity_reasons) if ambiguity_reasons else None

    duration_minutes = 45 if category in ("CLASS_TUITION", "EXTRACURRICULAR", "EXAM") else 30

    fingerprint = compute_task_fingerprint(
        title=title,
        category=category,
        weekday=weekday,
        due_date_local=due_date_local,
        scheduled_time_local=time_24h,
    )

    task = ExtractedEmailTask(
        fingerprint_sha256=fingerprint,
        source_message_id=msg.message_id,
        source_reference=source_ref,
        title=title,
        description=desc_text,
        category=category,
        activity_kind=activity_kind,
        weekday=weekday,
        due_date_local=due_date_local,
        scheduled_time_local=time_24h,
        duration_minutes=duration_minutes,
        recurrence=recurrence,
        confidence=confidence,
        ambiguity_note=ambiguity_note,
        extracted_at_utc=extracted_iso,
    )

    return EmailAnalysisResult(
        message_id=msg.message_id,
        classification="RELEVANT",
        reason=f"Matched {category} signals ({cat_hits} keyword hit(s)).",
        subject_summary=subject_clean or "(no subject)",
        sender_label=sender_clean or "unknown",
        source_reference=source_ref,
        tasks=(task,),
    )
