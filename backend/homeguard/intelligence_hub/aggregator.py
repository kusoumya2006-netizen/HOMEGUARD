"""Unified Intelligence Hub aggregator across Gmail, Birthdays, Deadlines, Tasks & HA."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from homeguard.adapters.home_assistant import HomeAssistantIntegrationService
from homeguard.api.events import EventBus
from homeguard.domain.enums import Role
from homeguard.gmail.repository import GmailRepository
from homeguard.intelligence_hub.birthdays import (
    build_birthday_intelligence,
    compute_next_birthday_date,
)
from homeguard.intelligence_hub.deadlines import analyze_deadlines_and_conflicts
from homeguard.intelligence_hub.extractor import (
    ExtractedCandidateDraft,
    resolve_household_tz,
)
from homeguard.intelligence_hub.models import (
    DailyIntelligenceBriefing,
    ExtractedIntelligenceRecord,
    ReminderPreferenceRecord,
    ReminderTriggerCandidate,
    TimelineIntelligenceItem,
    UnifiedIntelligenceHubOverview,
)
from homeguard.intelligence_hub.repository import IntelligenceHubRepository
from homeguard.persistence.household_repository import HouseholdRepository

if TYPE_CHECKING:
    from homeguard.gmail.notifier import GmailNotificationService


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw or len(raw.strip()) < 10:
        return None
    try:
        return date.fromisoformat(raw.strip()[:10])
    except ValueError:
        return None


class UnifiedIntelligenceHubService:
    """Aggregates all 7 intelligence modules strictly from verified local records."""

    def __init__(
        self,
        *,
        hub_repo: IntelligenceHubRepository,
        household_repo: HouseholdRepository,
        gmail_repo: GmailRepository | None = None,
        gmail_notifier: GmailNotificationService | None = None,
        ha_integration: HomeAssistantIntegrationService | None = None,
        event_bus: EventBus | None = None,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._hub_repo = hub_repo
        self._household_repo = household_repo
        self._gmail_repo = gmail_repo
        self._gmail_notifier = gmail_notifier
        self._ha_integration = ha_integration
        self._event_bus = event_bus
        self._utc_now_fn = utc_now_fn

    def ingest_email_drafts(
        self,
        drafts: list[ExtractedCandidateDraft],
    ) -> tuple[list[ExtractedIntelligenceRecord], int]:
        inserted, skipped = self._hub_repo.upsert_extracted_drafts(drafts)
        if inserted and self._event_bus is not None:
            self._event_bus.publish(
                "IntelligenceHubUpdated",
                {"trigger": "gmail_extraction", "inserted": len(inserted)},
            )
        return inserted, skipped

    def _build_coming_up_timeline(
        self,
        *,
        extracted_items: list[ExtractedIntelligenceRecord],
        important_dates: list[Any],
        deadlines: list[Any],
        today_local: date,
    ) -> list[TimelineIntelligenceItem]:
        timeline: list[TimelineIntelligenceItem] = []
        seen_ids: set[str] = set()

        for dl in deadlines:
            seen_ids.add(dl.id)
            timeline.append(
                TimelineIntelligenceItem(
                    id=dl.id,
                    source_type=dl.source_type,
                    source_reference=dl.source_reference,
                    record_type=dl.record_type,
                    title=dl.title,
                    description=dl.description,
                    event_date_local=dl.deadline_local,
                    event_time_local=dl.event_time_local,
                    days_remaining=dl.days_remaining,
                    priority=dl.priority,
                    verification_status=dl.verification_status,
                    confirmed=dl.confirmed,
                )
            )

        represented_date_ids = {
            ext.converted_target_id
            for ext in extracted_items
            if ext.id in seen_ids
            and ext.verification_status == "CONVERTED"
            and ext.converted_target_type == "IMPORTANT_DATE"
            and ext.converted_target_id
        }

        for ext in extracted_items:
            if ext.id in seen_ids or ext.verification_status in {"REJECTED", "CONVERTED"}:
                continue
            target_dt = _parse_iso_date(ext.event_date_local or ext.deadline_local)
            if target_dt is None:
                continue
            days_rem = (target_dt - today_local).days
            timeline.append(
                TimelineIntelligenceItem(
                    id=ext.id,
                    source_type=ext.source_type,
                    source_reference=ext.source_reference,
                    record_type=ext.record_type,
                    title=ext.title,
                    description=ext.description,
                    event_date_local=target_dt.isoformat(),
                    event_time_local=ext.event_time_local,
                    days_remaining=days_rem,
                    priority=ext.priority,
                    verification_status=ext.verification_status,
                    confirmed=ext.verification_status == "CONFIRMED",
                )
            )

        for dt_rec in important_dates:
            if dt_rec.id in represented_date_ids:
                continue
            if dt_rec.category == "BIRTHDAY":
                next_dt = compute_next_birthday_date(dt_rec.date_mm_dd, today_local=today_local)
                rec_type = "BIRTHDAY"
            else:
                next_dt = _parse_iso_date(dt_rec.full_date_local) or compute_next_birthday_date(
                    dt_rec.date_mm_dd, today_local=today_local
                )
                rec_type = "APPOINTMENT" if dt_rec.category == "APPOINTMENT" else "EVENT"
            if next_dt is None:
                continue
            days_rem = (next_dt - today_local).days
            timeline.append(
                TimelineIntelligenceItem(
                    id=f"date:{dt_rec.id}",
                    source_type="HOUSEHOLD",
                    source_reference=f"household:{dt_rec.id}",
                    record_type=rec_type,  # type: ignore[arg-type]
                    title=dt_rec.title,
                    description=f"Confirmed {dt_rec.category.lower().replace('_', ' ')}",
                    event_date_local=next_dt.isoformat(),
                    event_time_local=None,
                    days_remaining=days_rem,
                    priority="HIGH" if days_rem <= 2 else "NORMAL",
                    verification_status="CONFIRMED",
                    confirmed=True,
                )
            )

        timeline.sort(
            key=lambda t: (t.days_remaining, t.event_time_local or "99:99", t.title.lower())
        )
        return timeline

    def _build_reminder_candidates(
        self,
        *,
        prefs: ReminderPreferenceRecord,
        deadlines: list[Any],
        birthdays: list[Any],
        timeline: list[TimelineIntelligenceItem],
        today_local: date,
        notified_keys: set[str],
    ) -> list[ReminderTriggerCandidate]:
        out: list[ReminderTriggerCandidate] = []
        deadline_days = max(1, (prefs.deadline_lead_hours + 23) // 24)

        for dl in deadlines:
            if dl.days_remaining < 0 and prefs.overdue_alerts_enabled:
                dkey = f"intel-rem:overdue:{dl.id}:{today_local.isoformat()}"
                out.append(
                    ReminderTriggerCandidate(
                        dedup_key=dkey,
                        category="OVERDUE",
                        reference_id=dl.id,
                        title=f"Overdue: {dl.title}",
                        message=f"{dl.title} was due {dl.deadline_local}.",
                        priority="CRITICAL",
                        due_date_local=dl.deadline_local,
                        already_notified=dkey in notified_keys,
                    )
                )
            elif 0 <= dl.days_remaining <= deadline_days and dl.confirmed:
                dkey = f"intel-rem:deadline:{dl.id}:{dl.deadline_local}"
                out.append(
                    ReminderTriggerCandidate(
                        dedup_key=dkey,
                        category="DEADLINE",
                        reference_id=dl.id,
                        title=f"Upcoming Deadline: {dl.title}",
                        message=(
                            f"{dl.title} is due today."
                            if dl.days_remaining == 0
                            else (
                                f"{dl.title} is due in {dl.days_remaining} day(s) "
                                f"({dl.deadline_local})."
                            )
                        ),
                        priority="HIGH" if dl.days_remaining <= 1 else "NORMAL",
                        due_date_local=dl.deadline_local,
                        already_notified=dkey in notified_keys,
                    )
                )

        for b in birthdays:
            if b.confirmed and 0 <= b.days_remaining <= prefs.birthday_lead_days:
                dkey = f"intel-rem:birthday:{b.id}:{b.next_occurrence_local}"
                out.append(
                    ReminderTriggerCandidate(
                        dedup_key=dkey,
                        category="BIRTHDAY",
                        reference_id=b.id,
                        title=f"Birthday Reminder: {b.person_label}",
                        message=b.preparation_suggestion
                        or f"{b.person_label}'s birthday is in {b.days_remaining} days.",
                        priority="HIGH" if b.days_remaining <= 3 else "NORMAL",
                        due_date_local=b.next_occurrence_local,
                        already_notified=dkey in notified_keys,
                    )
                )

        appt_days = max(1, (prefs.appointment_lead_hours + 23) // 24)
        for ev in timeline:
            if (
                ev.confirmed
                and ev.record_type == "APPOINTMENT"
                and 0 <= ev.days_remaining <= appt_days
            ):
                dkey = f"intel-rem:appt:{ev.id}:{ev.event_date_local}"
                out.append(
                    ReminderTriggerCandidate(
                        dedup_key=dkey,
                        category="APPOINTMENT",
                        reference_id=ev.id,
                        title=f"Appointment: {ev.title}",
                        message=f"{ev.title} on {ev.event_date_local}"
                        + (f" at {ev.event_time_local}" if ev.event_time_local else ""),
                        priority="HIGH" if ev.days_remaining <= 1 else "NORMAL",
                        due_date_local=ev.event_date_local,
                        already_notified=dkey in notified_keys,
                    )
                )

        return out

    def build_overview(
        self,
        *,
        account_id: str,
        caller_role: Role,
    ) -> UnifiedIntelligenceHubOverview:
        """Assemble the complete real-data Unified Intelligence Hub overview."""
        now_dt = self._utc_now_fn().astimezone(UTC)
        household = self._household_repo.ensure_default_household()
        tz = resolve_household_tz(household.timezone_name)
        local_dt = now_dt.astimezone(tz)
        today_local = local_dt.date()

        important_dates = self._household_repo.list_important_dates(caller_role=caller_role)
        chores = self._household_repo.list_chores(target_date_local=today_local)
        maintenance = self._household_repo.list_maintenance_reminders()
        prefs = self._hub_repo.get_reminder_preferences(account_id)
        notified_keys = self._hub_repo.get_notified_dedup_keys()

        all_items = self._hub_repo.list_items(limit=300)
        pending = [i for i in all_items if i.verification_status == "PENDING_CONFIRMATION"]
        confirmed = [i for i in all_items if i.verification_status == "CONFIRMED"]
        gmail_items = [i for i in all_items if i.source_type == "GMAIL"]

        birthdays = build_birthday_intelligence(
            important_dates=important_dates,
            extracted_items=all_items,
            today_local=today_local,
            lead_days=prefs.birthday_lead_days,
            include_prep_suggestions=prefs.birthday_prep_suggestions_enabled,
        )
        deadlines, conflicts = analyze_deadlines_and_conflicts(
            extracted_items=all_items,
            chores=chores,
            maintenance=maintenance,
            today_local=today_local,
        )
        coming_up = self._build_coming_up_timeline(
            extracted_items=all_items,
            important_dates=important_dates,
            deadlines=deadlines,
            today_local=today_local,
        )
        active_reminders = self._build_reminder_candidates(
            prefs=prefs,
            deadlines=deadlines,
            birthdays=birthdays,
            timeline=coming_up,
            today_local=today_local,
            notified_keys=notified_keys,
        )

        # Household & Home Assistant context summary
        ha_ctx: dict[str, Any] = {
            "connected": False,
            "connection_status": "DISCONNECTED",
            "available_device_count": 0,
            "relevant_sensors": [],
            "last_event": None,
        }
        if self._ha_integration is not None:
            ha_snap = self._ha_integration.get_snapshot()
            ha_ctx = {
                "connected": ha_snap.connected,
                "connection_status": ha_snap.connection_status,
                "available_device_count": ha_snap.available_device_count,
                "relevant_sensors": [
                    {
                        "entity_id": s.entity_id,
                        "friendly_name": s.friendly_name,
                        "category": s.category,
                        "state": s.state,
                        "available": s.available,
                    }
                    for s in ha_snap.relevant_sensors[:10]
                ],
                "last_event": {
                    "event_type": ha_snap.last_event_received.event_type,
                    "entity_id": ha_snap.last_event_received.entity_id,
                    "current_state": ha_snap.last_event_received.current_state,
                    "occurred_at_utc": ha_snap.last_event_received.occurred_at_utc,
                }
                if ha_snap.last_event_received is not None
                else None,
            }

        upcoming_dl_count = sum(1 for d in deadlines if d.days_remaining >= 0)
        overdue_count = sum(1 for d in deadlines if d.bucket == "OVERDUE")
        appts_tomorrow = sum(
            1 for t in coming_up if t.record_type == "APPOINTMENT" and t.days_remaining == 1
        )
        appts_upcoming = sum(
            1 for t in coming_up if t.record_type == "APPOINTMENT" and 0 <= t.days_remaining <= 14
        )
        birthdays_soon = sum(1 for b in birthdays if b.confirmed and 0 <= b.days_remaining <= 14)

        hr = local_dt.hour
        greeting = (
            "GOOD MORNING!" if hr < 12 else ("GOOD AFTERNOON!" if hr < 17 else "GOOD EVENING!")
        )

        highlights: list[str] = []
        if upcoming_dl_count > 0:
            highlights.append(f"{upcoming_dl_count} upcoming deadline(s).")
        if appts_tomorrow > 0:
            highlights.append(f"{appts_tomorrow} appointment(s) tomorrow.")
        elif appts_upcoming > 0:
            highlights.append(f"{appts_upcoming} upcoming appointment(s).")
        if birthdays_soon > 0:
            nearest_b = next(b for b in birthdays if b.confirmed and 0 <= b.days_remaining <= 14)
            highlights.append(
                f"{birthdays_soon} birthday(s) soon "
                f"({nearest_b.person_label} in {nearest_b.days_remaining} day(s))."
            )
        if len(pending) > 0:
            highlights.append(f"{len(pending)} pending parent confirmation(s).")
        if overdue_count > 0:
            highlights.append(f"{overdue_count} overdue item(s).")
        if not highlights:
            highlights.append(
                "No urgent deadlines, overdue tasks, or pending confirmations right now."
            )

        recommendations: list[str] = []
        if conflicts:
            priority_insight = conflicts[0].recommendation
            recommendations.extend(c.recommendation for c in conflicts[:3])
        elif overdue_count > 0:
            first_od = next(d for d in deadlines if d.bucket == "OVERDUE")
            priority_insight = (
                f"Priority focus: '{first_od.title}' is overdue (due {first_od.deadline_local})."
            )
            recommendations.append(priority_insight)
        elif pending:
            priority_insight = (
                f"Review {len(pending)} extracted Gmail intelligence candidate(s) "
                "in the Parent Review Centre."
            )
            recommendations.append(priority_insight)
        elif birthdays_soon > 0:
            nb = next(b for b in birthdays if b.confirmed and 0 <= b.days_remaining <= 14)
            priority_insight = nb.preparation_suggestion or (
                f"{nb.person_label}'s birthday is in {nb.days_remaining} day(s)."
            )
            recommendations.append(priority_insight)
        else:
            priority_insight = (
                "Household schedules and deadlines look balanced with zero detected conflicts."
            )

        briefing = DailyIntelligenceBriefing(
            greeting=greeting,
            generated_at_utc=now_dt.isoformat(),
            local_date=today_local.isoformat(),
            timezone_name=household.timezone_name,
            upcoming_deadlines_count=upcoming_dl_count,
            appointments_tomorrow_count=appts_tomorrow,
            birthdays_soon_count=birthdays_soon,
            pending_confirmations_count=len(pending),
            overdue_tasks_count=overdue_count,
            highlights=tuple(highlights),
            priority_insight=priority_insight,
            recommendations=tuple(dict.fromkeys(recommendations)),
        )

        counts = {
            "upcoming_birthdays": birthdays_soon,
            "upcoming_deadlines": upcoming_dl_count,
            "upcoming_appointments": appts_upcoming,
            "overdue_tasks": overdue_count,
            "pending_confirmations": len(pending),
            "conflicts": len(conflicts),
            "gmail_extractions": len(gmail_items),
        }

        return UnifiedIntelligenceHubOverview(
            generated_at_utc=now_dt.isoformat(),
            timezone_name=household.timezone_name,
            local_date=today_local.isoformat(),
            counts=counts,
            briefing=briefing,
            coming_up=coming_up,
            deadlines=deadlines,
            conflicts=conflicts,
            birthdays=birthdays,
            pending_confirmations=pending,
            gmail_extractions=gmail_items,
            confirmed_items=confirmed,
            household_calendar=[asdict(d) for d in important_dates],
            household_context=ha_ctx,
            reminder_preferences=prefs,
            active_reminders=active_reminders,
        )

    def approve_candidate(
        self,
        *,
        item_id: str,
        account_id: str,
        actor_role: Role,
        convert_to: str | None = None,
        source_ip: str = "127.0.0.1",
    ) -> ExtractedIntelligenceRecord:
        updated, changed = self._hub_repo.approve_and_convert_atomic(
            item_id=item_id,
            actor_id=account_id,
            actor_role=actor_role,
            convert_to=convert_to,
            source_ip=source_ip,
        )
        if changed and self._event_bus is not None:
            self._event_bus.publish(
                "IntelligenceHubUpdated",
                {"trigger": "candidate_approved", "item_id": item_id},
            )
        return updated

    def evaluate_and_dispatch_reminders(
        self,
        *,
        account_id: str,
        caller_role: Role,
        dispatch_email: bool = False,
        recipient_email: str | None = None,
    ) -> list[dict[str, Any]]:
        """Evaluate due reminders, deduplicating via INTEL_NOTIFICATION_DEDUP."""
        overview = self.build_overview(account_id=account_id, caller_role=caller_role)
        prefs = overview.reminder_preferences or self._hub_repo.get_reminder_preferences(account_id)
        dispatched: list[dict[str, Any]] = []

        for rem in overview.active_reminders:
            if rem.already_notified:
                continue
            recorded = self._hub_repo.record_reminder_dispatched(
                dedup_key=rem.dedup_key,
                category=rem.category,
                reference_id=rem.reference_id,
                channel="EMAIL" if dispatch_email else "DASHBOARD",
            )
            if not recorded:
                continue

            email_status: str | None = None
            if (
                dispatch_email
                and prefs.email_notifications_enabled
                and self._gmail_notifier is not None
                and recipient_email
            ):
                with suppress(Exception):
                    log_rec = self._gmail_notifier.send_parent_notification(
                        account_id=account_id,
                        recipient_email=recipient_email,
                        notification_type=f"INTEL_{rem.category}",
                        subject=rem.title,
                        body_text=rem.message,
                        dedup_key=rem.dedup_key,
                        actor_role=caller_role,
                    )
                    email_status = log_rec.delivery_status

            dispatched.append(
                {
                    "dedup_key": rem.dedup_key,
                    "category": rem.category,
                    "title": rem.title,
                    "message": rem.message,
                    "email_delivery_status": email_status,
                }
            )
        return dispatched
