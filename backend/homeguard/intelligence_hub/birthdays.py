"""Birthday intelligence computation over confirmed household dates & pending email suggestions."""

from __future__ import annotations

import calendar
from datetime import date

from homeguard.intelligence_hub.models import (
    BirthdayIntelligenceItem,
    ExtractedIntelligenceRecord,
)
from homeguard.persistence.household_repository import ImportantDateRecord


def compute_next_birthday_date(date_mm_dd: str, *, today_local: date) -> date | None:
    """Resolve MM-DD into the next occurrence on or after today_local (leap-day safe)."""
    parts = date_mm_dd.strip().split("-")
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        return None
    month = int(parts[0])
    day = int(parts[1])
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None

    for year in (today_local.year, today_local.year + 1):
        max_day = calendar.monthrange(year, month)[1]
        safe_day = min(day, max_day)
        cand = date(year, month, safe_day)
        if cand >= today_local:
            return cand
    return None


def _clean_person_label(title: str) -> str:
    lowered = title.strip()
    for suffix in ("'s Birthday", " Birthday", "'s bday", " bday"):
        if lowered.lower().endswith(suffix.lower()):
            return lowered[: -len(suffix)].strip() or title.strip()
    return lowered


def build_birthday_intelligence(
    *,
    important_dates: list[ImportantDateRecord],
    extracted_items: list[ExtractedIntelligenceRecord],
    today_local: date,
    lead_days: int = 7,
    include_prep_suggestions: bool = True,
) -> list[BirthdayIntelligenceItem]:
    """Compute upcoming annual birthdays from confirmed IMPORTANT_DATES + pending suggestions."""
    items: list[BirthdayIntelligenceItem] = []
    seen_mm_dd_titles: set[str] = set()

    for rec in important_dates:
        if rec.category != "BIRTHDAY":
            continue
        next_dt = compute_next_birthday_date(rec.date_mm_dd, today_local=today_local)
        if next_dt is None:
            continue
        days_rem = (next_dt - today_local).days
        person = _clean_person_label(rec.title)
        seen_mm_dd_titles.add(f"{rec.date_mm_dd}|{person.lower()}")

        prep_msg: str | None = None
        if include_prep_suggestions and 0 <= days_rem <= lead_days:
            if days_rem == 0:
                prep_msg = f"{person}'s birthday is today!"
            elif days_rem == 1:
                prep_msg = f"{person}'s birthday is tomorrow. Create a preparation reminder?"
            else:
                prep_msg = (
                    f"{person}'s birthday is in {days_rem} days. "
                    "Would you like to create a preparation reminder?"
                )

        items.append(
            BirthdayIntelligenceItem(
                id=rec.id,
                title=rec.title,
                person_label=person,
                date_mm_dd=rec.date_mm_dd,
                next_occurrence_local=next_dt.isoformat(),
                days_remaining=days_rem,
                is_today=days_rem == 0,
                is_this_week=0 <= days_rem <= 7,
                is_this_month=(next_dt.month == today_local.month and days_rem <= 31)
                or (0 <= days_rem <= 30),
                recurring_annual=True,
                confirmed=True,
                source_type="HOUSEHOLD",
                source_reference=f"household:{rec.id}",
                preparation_suggestion=prep_msg,
            )
        )

    # Unconfirmed email-extracted BIRTHDAY suggestions stay strictly separate & unconfirmed.
    for ext in extracted_items:
        if ext.record_type != "BIRTHDAY" or ext.verification_status != "PENDING_CONFIRMATION":
            continue
        date_str = ext.event_date_local
        if not date_str or len(date_str) < 10:
            continue
        mm_dd = date_str[5:10]
        person = _clean_person_label(ext.title)
        key = f"{mm_dd}|{person.lower()}"
        if key in seen_mm_dd_titles:
            continue
        next_dt = compute_next_birthday_date(mm_dd, today_local=today_local)
        if next_dt is None:
            continue
        days_rem = (next_dt - today_local).days
        items.append(
            BirthdayIntelligenceItem(
                id=ext.id,
                title=ext.title,
                person_label=person,
                date_mm_dd=mm_dd,
                next_occurrence_local=next_dt.isoformat(),
                days_remaining=days_rem,
                is_today=days_rem == 0,
                is_this_week=0 <= days_rem <= 7,
                is_this_month=0 <= days_rem <= 30,
                recurring_annual=True,
                confirmed=False,
                source_type=ext.source_type,
                source_reference=ext.source_reference,
                preparation_suggestion=(
                    "Pending parent confirmation before saving to household birthdays."
                ),
            )
        )

    items.sort(key=lambda b: (not b.confirmed, b.days_remaining, b.title.lower()))
    return items
