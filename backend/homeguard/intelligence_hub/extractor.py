"""Privacy-first deterministic email & schedule intelligence extraction engine.

Security invariants:
- Processes sanitized email text strictly in memory; never logs raw email bodies.
- All extracted records start as PENDING_CONFIRMATION (never auto-confirmed).
- Untrusted instructions inside emails are ignored and never trigger device or safety actions.
- Resolves relative dates ('tomorrow', 'next Friday', 'in 4 days') in household timezone
  and flags uncertainty whenever ambiguity remains.
"""

from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from homeguard.intelligence_hub.models import IntelPriority, IntelRecordType

_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style)\b.*?>.*?</\1>")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CTRL_WS_RE = re.compile(r"[\x00-\x1f\x7f\r\n\t]+")
_MULTI_SPACE_RE = re.compile(r"\s{2,}")
_SENSITIVE_SCRUB_RE: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(password|passwd|passcode|pin|otp|token|secret|cvv)\s*[:=]\s*\S+"),
    re.compile(r"\b\d{4}[-\s]?\d{4}[-\s]?\d{4}[-\s]?\d{4}\b"),
    re.compile(r"\$argon2id\$\S+"),
)

_ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b")
_SLASH_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(20\d{2}))?\b")
_MONTH_MAP: dict[str, int] = {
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
_MONTH_PATTERN = "|".join(sorted(_MONTH_MAP.keys(), key=len, reverse=True))
_NAMED_MONTH_RE = re.compile(
    rf"\b({_MONTH_PATTERN})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(20\d{{2}}))?\b",
    re.IGNORECASE,
)
_DAY_MONTH_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({_MONTH_PATTERN})(?:,?\s+(20\d{{2}}))?\b",
    re.IGNORECASE,
)
_TIME_12H_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", re.IGNORECASE)
_TIME_24H_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")

_WEEKDAY_MAP: dict[str, int] = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thur": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}
_WEEKDAY_WORDS = "|".join(sorted(_WEEKDAY_MAP.keys(), key=len, reverse=True))
_REL_WEEKDAY_RE = re.compile(
    rf"\b(?:(next|this)\s+)?({_WEEKDAY_WORDS})\b",
    re.IGNORECASE,
)
_IN_DAYS_RE = re.compile(r"\bin\s+(\d{1,2})\s+days?\b", re.IGNORECASE)

_NON_INTELLIGENCE_NOISE: tuple[str, ...] = (
    "flash sale",
    "promo code",
    "% off",
    "black friday",
    "limited-time offer",
    "marketing email",
    "newsletter",
    "unsubscribe",
)

_DEADLINE_SIGNALS: tuple[str, ...] = (
    "deadline",
    "due by",
    "due on",
    "submit",
    "submission",
    "closing date",
    "application due",
    "turn in",
    "project due",
    "assignment due",
    "registration closes",
    "register by",
)
_PAYMENT_SIGNALS: tuple[str, ...] = (
    "payment due",
    "invoice",
    "tuition due",
    "bill due",
    "pay by",
    "fee due",
    "balance due",
    "utility bill",
)
_RENEWAL_SIGNALS: tuple[str, ...] = (
    "renewal",
    "renew by",
    "expires on",
    "expiration",
    "membership expires",
    "pass renewal",
    "license renewal",
)
_BIRTHDAY_SIGNALS: tuple[str, ...] = (
    "birthday",
    "bday",
    "turns ",
    "turning ",
    "birthday party",
)
_APPOINTMENT_SIGNALS: tuple[str, ...] = (
    "appointment",
    "checkup",
    "dentist",
    "pediatrician",
    "doctor",
    "clinic",
    "parent-teacher conference",
    "conference at",
    "meeting at",
)
_EVENT_SIGNALS: tuple[str, ...] = (
    "field trip",
    "recital",
    "assembly",
    "concert",
    "sports day",
    "picture day",
    "school event",
    "practice",
    "tournament",
    "workshop",
)
_TASK_SIGNALS: tuple[str, ...] = (
    "homework",
    "worksheet",
    "bring ",
    "pack ",
    "prepare ",
    "consent form",
    "permission slip",
    "library book",
    "reading log",
)


@dataclass(frozen=True, slots=True)
class ExtractedCandidateDraft:
    """In-memory structured extraction output ready for persistent deduplicated storage."""

    dedup_fingerprint: str
    gmail_message_id: str
    source_reference: str
    sender: str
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
    original_subject: str | None = None
    location: str | None = None


_GENERIC_SUBJECT_TOKENS: frozenset[str] = frozenset(
    {
        "",
        "reminder",
        "notice",
        "update",
        "important",
        "action required",
        "follow up",
        "follow-up",
        "info",
        "information",
        "schedule",
        "email",
        "announcement",
        "quick note",
        "fyi",
        "hello",
        "deadline",
        "task",
    }
)
_ACTION_PHRASE_RE = re.compile(
    r"(?i)\b(?:please\s+|kindly\s+|don't\s+forget\s+to\s+|remember\s+to\s+)?"
    r"(submit|complete|prepare|bring|pay|renew|sign|upload|turn\s+in|send|attend|book|"
    r"schedule|pick\s+up|finish|review|confirm|fill\s+out|register\s+for)\s+"
    r"([^.!?\n;]{3,90})"
)
_TRAILING_DATE_CLAUSE_RE = re.compile(
    r"(?i)\s+(?:before|by|on|due(?:\s+on|\s+by)?|at)\s+"
    r"(?:20\d{2}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}(?:/20\d{2})?|tomorrow|today|next\s+\w+|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{1,2}\b).*$"
)
_LOCATION_FIELD_RE = re.compile(
    r"(?i)(?:location|venue|address|room)\s*:\s*([^.;\n]{2,80})"
)
_AT_LOCATION_RE = re.compile(
    r"\bat\s+([A-Z][A-Za-z0-9&'\-\.]+(?:\s+[A-Z0-9][A-Za-z0-9&'\-\.]+){0,4})"
)


def _extract_location(text: str) -> str | None:
    m_field = _LOCATION_FIELD_RE.search(text)
    if m_field:
        return m_field.group(1).strip()[:96]
    m_at = _AT_LOCATION_RE.search(text)
    if m_at:
        cand = m_at.group(1).strip()
        if not re.match(r"^\d", cand):
            return cand[:96]
    return None


def _extract_actionable_title(
    clean_subject: str,
    clean_body: str,
    rec_type: IntelRecordType,
) -> tuple[str, str]:
    """Return ``(actionable_title, original_subject)`` without keeping raw body."""
    orig_subj = re.sub(r"^(?:re|fwd|fw)\s*:\s*", "", clean_subject, flags=re.IGNORECASE).strip()
    orig_lower = orig_subj.lower().strip(" .!:-")

    m_action = _ACTION_PHRASE_RE.search(clean_body)
    if m_action:
        verb = m_action.group(1).strip()
        rest = _TRAILING_DATE_CLAUSE_RE.sub("", m_action.group(2)).strip(" .,:;-")
        if rest:
            phrase = f"{verb[:1].upper()}{verb[1:].lower()} {rest}"
            subj_is_generic = (
                orig_lower in _GENERIC_SUBJECT_TOKENS
                or orig_lower.startswith(
                    ("please ", "kindly ", "reminder:", "action:", "update:", "notice:")
                )
                or (
                    any(
                        tok in orig_lower
                        for tok in (
                            "update",
                            "regarding",
                            "details",
                            "action required",
                            "follow up",
                            "follow-up",
                        )
                    )
                    and "renewal" not in orig_lower
                )
            )
            if subj_is_generic:
                return phrase[:110], orig_subj[:140]

    fallback = orig_subj[:110] or f"{rec_type.replace('_', ' ').title()}"
    return fallback, orig_subj[:140]


def sanitize_untrusted_email_text(raw: str, *, max_len: int = 2000) -> str:
    """Strip HTML/scripts/control chars and scrub sensitive tokens before extraction."""
    no_scripts = _SCRIPT_STYLE_RE.sub(" ", raw or "")
    text = html.unescape(_HTML_TAG_RE.sub(" ", no_scripts))
    text = _CTRL_WS_RE.sub(" ", text)
    for pat in _SENSITIVE_SCRUB_RE:
        text = pat.sub("[REDACTED]", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    return text[:max_len]


def resolve_household_tz(timezone_name: str | None) -> ZoneInfo:
    candidate = (timezone_name or "").strip() or "UTC"
    try:
        return ZoneInfo(candidate)
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def _extract_time_hhmm(text: str) -> str | None:
    m12 = _TIME_12H_RE.search(text)
    if m12:
        hr = int(m12.group(1))
        mn = int(m12.group(2) or 0)
        ampm = m12.group(3).lower()
        if 1 <= hr <= 12 and 0 <= mn <= 59:
            if ampm == "pm" and hr != 12:
                hr += 12
            elif ampm == "am" and hr == 12:
                hr = 0
            return f"{hr:02d}:{mn:02d}"
    m24 = _TIME_24H_RE.search(text)
    if m24:
        return f"{int(m24.group(1)):02d}:{int(m24.group(2)):02d}"
    return None


def resolve_dates_with_uncertainty(
    text: str,
    *,
    anchor_local_date: date,
) -> tuple[list[date], bool, str | None]:
    """Resolve explicit & relative dates ('tomorrow', 'next Friday') deterministically."""
    found: list[date] = []
    uncertain = False
    reasons: list[str] = []

    def _add(d: date) -> None:
        if d not in found:
            found.append(d)

    for m in _ISO_DATE_RE.finditer(text):
        try:
            _add(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
        except ValueError:
            continue

    for m in _NAMED_MONTH_RE.finditer(text):
        month = _MONTH_MAP[m.group(1).lower()]
        day = int(m.group(2))
        year = int(m.group(3)) if m.group(3) else anchor_local_date.year
        try:
            cand = date(year, month, day)
            if not m.group(3) and cand < anchor_local_date - timedelta(days=7):
                cand = date(year + 1, month, day)
            _add(cand)
        except ValueError:
            continue

    for m in _DAY_MONTH_RE.finditer(text):
        day = int(m.group(1))
        month = _MONTH_MAP[m.group(2).lower()]
        year = int(m.group(3)) if m.group(3) else anchor_local_date.year
        try:
            cand = date(year, month, day)
            if not m.group(3) and cand < anchor_local_date - timedelta(days=7):
                cand = date(year + 1, month, day)
            _add(cand)
        except ValueError:
            continue

    for m in _SLASH_DATE_RE.finditer(text):
        p1, p2 = int(m.group(1)), int(m.group(2))
        year = int(m.group(3)) if m.group(3) else anchor_local_date.year
        if 1 <= p1 <= 12 and 1 <= p2 <= 31:
            try:
                cand = date(year, p1, p2)
                if not m.group(3) and cand < anchor_local_date - timedelta(days=7):
                    cand = date(year + 1, p1, p2)
                _add(cand)
            except ValueError:
                continue

    lowered = text.lower()
    if "today" in lowered:
        _add(anchor_local_date)
    if "tomorrow" in lowered:
        _add(anchor_local_date + timedelta(days=1))
    for m_in in _IN_DAYS_RE.finditer(lowered):
        days = int(m_in.group(1))
        _add(anchor_local_date + timedelta(days=days))

    if not found:
        for m_wd in _REL_WEEKDAY_RE.finditer(lowered):
            modifier = (m_wd.group(1) or "").lower()
            target_wd = _WEEKDAY_MAP[m_wd.group(2).lower()]
            delta = (target_wd - anchor_local_date.weekday()) % 7
            if modifier == "next":
                # "next Friday" -> next week's occurrence (at least 7 days if same week/today)
                if delta == 0:
                    delta = 7
                elif anchor_local_date.weekday() <= target_wd:
                    delta += 7
                reasons.append(
                    f"Relative weekday 'next {m_wd.group(2).title()}' resolved using "
                    "message timestamp."
                )
                uncertain = True
            elif delta == 0 and modifier != "this":
                delta = 7
            _add(anchor_local_date + timedelta(days=delta))

    if any(tok in lowered for tok in ("tbd", "to be confirmed", "tentative", "sometime next week")):
        uncertain = True
        reasons.append("Source email indicates tentative or unconfirmed timing.")

    if not found:
        uncertain = True
        reasons.append("No concrete date could be resolved; parent confirmation required.")
    elif len(found) > 1:
        uncertain = True
        reasons.append("Multiple candidate dates found in email; confirm exact date.")

    reason_text = " ".join(dict.fromkeys(reasons)) if reasons else None
    return found, uncertain, reason_text


def _classify_record_type(combined_lower: str) -> tuple[IntelRecordType | None, str, int]:
    checks: tuple[tuple[IntelRecordType, str, tuple[str, ...]], ...] = (
        ("BIRTHDAY", "BIRTHDAY", _BIRTHDAY_SIGNALS),
        ("PAYMENT_DUE", "PAYMENT_DUE", _PAYMENT_SIGNALS),
        ("RENEWAL", "RENEWAL", _RENEWAL_SIGNALS),
        ("DEADLINE", "DEADLINE", _DEADLINE_SIGNALS),
        ("APPOINTMENT", "APPOINTMENT", _APPOINTMENT_SIGNALS),
        ("EVENT", "HOUSEHOLD_EVENT", _EVENT_SIGNALS),
        ("TASK", "ACTION_ITEM", _TASK_SIGNALS),
    )
    best_type: IntelRecordType | None = None
    best_cat = "GENERAL"
    best_hits = 0
    for rec_type, cat, kws in checks:
        hits = sum(1 for kw in kws if kw in combined_lower)
        if hits > best_hits:
            best_hits = hits
            best_type = rec_type
            best_cat = cat
    if best_type is None and ("reminder" in combined_lower or "don't forget" in combined_lower):
        return "REMINDER", "REMINDER", 1
    return best_type, best_cat, best_hits


def _score_priority(
    combined_lower: str, rec_type: IntelRecordType, dates: list[date], anchor: date
) -> IntelPriority:
    if any(
        w in combined_lower for w in ("urgent", "immediate", "emergency", "overdue", "final notice")
    ):
        return "CRITICAL"
    if rec_type in {"DEADLINE", "PAYMENT_DUE", "APPOINTMENT"} or any(
        w in combined_lower for w in ("important", "mandatory", "required")
    ):
        if dates and (dates[0] - anchor).days <= 2:
            return "CRITICAL"
        return "HIGH"
    if dates and (dates[0] - anchor).days <= 3:
        return "HIGH"
    return "NORMAL"


def build_dedup_fingerprint(
    *,
    record_type: IntelRecordType,
    title: str,
    event_date_local: str | None,
) -> str:
    """Stable content fingerprint preventing duplicate intelligence across multiple emails."""
    clean_title = re.sub(r"^(?:re|fwd|fw|reminder|notice|urgent)\s*:\s*", "", title.lower()).strip()
    clean_title = re.sub(r"[^a-z0-9]+", " ", clean_title).strip()
    raw = f"{record_type}|{clean_title[:72]}|{event_date_local or 'undated'}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def extract_intelligence_from_email(
    *,
    gmail_message_id: str,
    rfc_message_id: str | None,
    sender: str,
    sender_verified: bool,
    subject: str,
    body_text: str = "",
    received_at_utc: str | None = None,
    timezone_name: str = "UTC",
    now_utc: datetime | None = None,
) -> ExtractedCandidateDraft | None:
    """Extract at most one canonical intelligence candidate from an email (strictly in memory)."""
    if not sender_verified:
        return None

    clean_subject = sanitize_untrusted_email_text(subject, max_len=160)
    clean_body = sanitize_untrusted_email_text(body_text, max_len=2400)
    combined = f"{clean_subject}. {clean_body}".strip()
    combined_lower = combined.lower()

    if any(noise in combined_lower for noise in _NON_INTELLIGENCE_NOISE) and not any(
        sig in combined_lower for sig in _DEADLINE_SIGNALS + _APPOINTMENT_SIGNALS + _PAYMENT_SIGNALS
    ):
        return None

    rec_type, event_cat, signal_hits = _classify_record_type(combined_lower)
    if rec_type is None or signal_hits == 0:
        return None

    tz = resolve_household_tz(timezone_name)
    anchor_dt = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    if received_at_utc:
        try:
            cand = received_at_utc.replace("Z", "+00:00")
            parsed_dt = datetime.fromisoformat(cand)
            if parsed_dt.tzinfo is None:
                parsed_dt = parsed_dt.replace(tzinfo=UTC)
            anchor_dt = parsed_dt
        except ValueError:
            pass
    anchor_local = anchor_dt.astimezone(tz).date()

    dates, date_uncertain, ambiguity_reason = resolve_dates_with_uncertainty(
        combined,
        anchor_local_date=anchor_local,
    )
    event_time = _extract_time_hhmm(combined)
    primary_date_iso = dates[0].isoformat() if dates else None
    deadline_iso = (
        primary_date_iso if rec_type in {"DEADLINE", "PAYMENT_DUE", "RENEWAL", "TASK"} else None
    )
    priority = _score_priority(combined_lower, rec_type, dates, anchor_local)

    confidence = 0.55
    if signal_hits >= 2:
        confidence += 0.15
    if primary_date_iso is not None:
        confidence += 0.2 if not date_uncertain else 0.1
    if event_time is not None:
        confidence += 0.1
    confidence = min(0.98, round(confidence, 2))

    title, original_subject = _extract_actionable_title(clean_subject, clean_body, rec_type)
    location = _extract_location(combined)
    # Strictly structured metadata summary — never persist raw email body text.
    schedule_hint = primary_date_iso or "date pending parent confirmation"
    time_hint = f" at {event_time}" if event_time else ""
    loc_hint = f" · {location}" if location else ""
    description = (
        f"{rec_type.replace('_', ' ').title()} from {sender}: "
        f"{title} ({schedule_hint}{time_hint}{loc_hint})"
    )[:220]

    source_ref = f"gmail:{gmail_message_id}"
    if rfc_message_id:
        source_ref = f"{source_ref} ({rfc_message_id[:64]})"

    dedup_fp = build_dedup_fingerprint(
        record_type=rec_type,
        title=title,
        event_date_local=primary_date_iso,
    )

    return ExtractedCandidateDraft(
        dedup_fingerprint=dedup_fp,
        gmail_message_id=gmail_message_id,
        source_reference=source_ref,
        sender=sender,
        sender_verified=True,
        title=title,
        description=description,
        record_type=rec_type,
        event_category=event_cat,
        event_date_local=primary_date_iso,
        event_time_local=event_time,
        deadline_local=deadline_iso,
        date_uncertain=date_uncertain,
        ambiguity_reason=ambiguity_reason,
        priority=priority,
        confidence=confidence,
        original_subject=original_subject or None,
        location=location,
    )
