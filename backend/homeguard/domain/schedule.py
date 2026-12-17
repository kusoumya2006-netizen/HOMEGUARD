"""Household timezone resolution and occurrence-based task schedule evaluation."""

from __future__ import annotations

from datetime import UTC, date, datetime, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_WEEKDAY_ALIASES: dict[str, int] = {
    "MON": 0,
    "MONDAY": 0,
    "0": 0,
    "TUE": 1,
    "TUES": 1,
    "TUESDAY": 1,
    "1": 1,
    "WED": 2,
    "WEDNESDAY": 2,
    "2": 2,
    "THU": 3,
    "THUR": 3,
    "THURS": 3,
    "THURSDAY": 3,
    "3": 3,
    "FRI": 4,
    "FRIDAY": 4,
    "4": 4,
    "SAT": 5,
    "SATURDAY": 5,
    "5": 5,
    "SUN": 6,
    "SUNDAY": 6,
    "6": 6,
}


_TIMEZONE_ALIASES: dict[str, str] = {
    "JST": "Asia/Tokyo",
    "UTC": "UTC",
    "GMT": "UTC",
    "EST": "America/New_York",
    "EDT": "America/New_York",
    "CST": "America/Chicago",
    "CDT": "America/Chicago",
    "MST": "America/Denver",
    "MDT": "America/Denver",
    "PST": "America/Los_Angeles",
    "PDT": "America/Los_Angeles",
    "IST": "Asia/Kolkata",
    "SGT": "Asia/Singapore",
    "AEST": "Australia/Sydney",
    "AEDT": "Australia/Sydney",
    "BST": "Europe/London",
    "CET": "Europe/Paris",
}


def validate_household_timezone(timezone_name: str) -> str:
    """Validate and canonicalize a household timezone string ('Local', alias, or IANA ZoneInfo)."""
    cleaned = timezone_name.strip()
    if not cleaned or cleaned.lower() == "local":
        return "Local"
    if cleaned.upper() in _TIMEZONE_ALIASES:
        return cleaned.upper()
    try:
        tz = ZoneInfo(cleaned)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown household timezone: {timezone_name!r}") from exc
    return tz.key


def resolve_household_timezone(timezone_name: str | None) -> tzinfo:
    """Resolve household timezone setting into a concrete tzinfo instance."""
    cleaned = (timezone_name or "").strip()
    if not cleaned or cleaned.lower() == "local":
        return datetime.now().astimezone().tzinfo or UTC
    iana_name = _TIMEZONE_ALIASES.get(cleaned.upper(), cleaned)
    try:
        return ZoneInfo(iana_name)
    except ZoneInfoNotFoundError:
        return datetime.now().astimezone().tzinfo or UTC


def parse_utc_datetime(raw: datetime | str) -> datetime:
    """Parse an ISO-8601 string or datetime into a timezone-aware UTC datetime."""
    parsed = raw if isinstance(raw, datetime) else datetime.fromisoformat(raw.strip())
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def to_household_local_date(ts_utc: datetime | str, timezone_name: str | None) -> date:
    """Convert a UTC timestamp to the calendar date in the household's local timezone."""
    dt_utc = parse_utc_datetime(ts_utc)
    tz = resolve_household_timezone(timezone_name)
    return dt_utc.astimezone(tz).date()


def local_date_str(ts_utc: datetime | str, timezone_name: str | None) -> str:
    """Format a UTC timestamp as YYYY-MM-DD in the household's local timezone."""
    return to_household_local_date(ts_utc, timezone_name).isoformat()


def parse_weekday_spec(spec: str | None) -> set[int]:
    """Parse weekday token(s) like 'MON' or 'MON,WED,FRI' into 0=Mon..6=Sun."""
    if not spec:
        return set()
    days: set[int] = set()
    for part in spec.upper().replace(";", ",").split(","):
        token = part.strip()
        if token in _WEEKDAY_ALIASES:
            days.add(_WEEKDAY_ALIASES[token])
    return days


def routine_matches_date(weekday_mask: int, target_date: date) -> bool:
    """Return True when ROUTINES.weekday_mask includes target_date's weekday (bit 0=Mon..6=Sun)."""
    return bool(weekday_mask & (1 << target_date.weekday()))


def chore_matches_date(
    *,
    recurrence: str,
    weekday_spec: str,
    target_date: date,
    created_date: date,
    due_date_local: str | None = None,
    interval_days: int = 1,
    recurrence_days: str | None = None,
) -> bool:
    """Determine whether a chore definition schedules an occurrence on target_date."""
    mode = recurrence.strip().upper()
    if mode == "ONCE":
        if due_date_local:
            try:
                due_d = date.fromisoformat(due_date_local.strip()[:10])
                return target_date >= created_date or target_date >= due_d
            except ValueError:
                pass
        return True
    if target_date < created_date:
        return False
    if mode == "DAILY":
        return True
    if mode == "WEEKDAYS":
        return 0 <= target_date.weekday() <= 4
    if mode == "WEEKLY":
        parsed_days = parse_weekday_spec(recurrence_days) or parse_weekday_spec(weekday_spec)
        if not parsed_days:
            return target_date.weekday() == created_date.weekday()
        return target_date.weekday() in parsed_days
    if mode == "CUSTOM":
        parsed_days = parse_weekday_spec(recurrence_days) or parse_weekday_spec(weekday_spec)
        if parsed_days:
            return target_date.weekday() in parsed_days
        step = max(1, int(interval_days))
        return (target_date - created_date).days % step == 0
    return False
