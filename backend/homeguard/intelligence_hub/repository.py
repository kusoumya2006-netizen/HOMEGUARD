"""SQLCipher repository for Unified Intelligence Hub records, confirmations & reminders."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from homeguard.domain.enums import Role
from homeguard.domain.schedule import chore_matches_date, to_household_local_date
from homeguard.intelligence_hub.extractor import ExtractedCandidateDraft
from homeguard.intelligence_hub.models import (
    ExtractedIntelligenceRecord,
    IntelPriority,
    IntelVerificationStatus,
    ReminderPreferenceRecord,
)
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    SqlCipherConnection,
    open_encrypted_connection,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.household_repository import DEFAULT_HOUSEHOLD_ID
from homeguard.persistence.keys import KeyProvider
from homeguard.persistence.session_repository import build_transition_idempotency_key


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(tz=UTC)).astimezone(UTC).isoformat()


class IntelligenceHubRepository:
    """Manages extracted intelligence items, parent confirmations, and reminder dedup."""

    def __init__(
        self,
        *,
        db_path: Path,
        key_provider: KeyProvider,
        writer_coordinator: PrimaryWriterCoordinator,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._db_path = db_path
        self._key_provider = key_provider
        self._writer_coordinator = writer_coordinator
        self._utc_now_fn = utc_now_fn

    def _open_conn(self, *, readonly: bool = False) -> SqlCipherConnection:
        return open_encrypted_connection(
            self._db_path,
            self._key_provider.get_primary_dek(),
            readonly=readonly,
        )

    @staticmethod
    def _row_to_item(row: tuple[Any, ...]) -> ExtractedIntelligenceRecord:
        return ExtractedIntelligenceRecord(
            id=str(row[0]),
            dedup_fingerprint=str(row[1]),
            source_type=row[2],
            source_reference=str(row[3]),
            gmail_message_id=str(row[4]) if row[4] is not None else None,
            sender=str(row[5]) if row[5] is not None else None,
            sender_verified=bool(row[6]),
            title=str(row[7]),
            description=str(row[8]),
            record_type=row[9],
            event_category=str(row[10]),
            event_date_local=str(row[11]) if row[11] is not None else None,
            event_time_local=str(row[12]) if row[12] is not None else None,
            deadline_local=str(row[13]) if row[13] is not None else None,
            date_uncertain=bool(row[14]),
            ambiguity_reason=str(row[15]) if row[15] is not None else None,
            priority=row[16],
            confidence=float(row[17]),
            verification_status=row[18],
            converted_target_type=str(row[19]) if row[19] is not None else None,
            converted_target_id=str(row[20]) if row[20] is not None else None,
            created_at_utc=str(row[21]),
            updated_at_utc=str(row[22]),
            reviewed_at_utc=str(row[23]) if row[23] is not None else None,
            original_subject=str(row[24]) if len(row) > 24 and row[24] is not None else None,
            location=str(row[25]) if len(row) > 25 and row[25] is not None else None,
        )

    def _write_audit(
        self,
        conn: SqlCipherConnection,
        *,
        actor_id: str,
        actor_role: Role,
        source_ip: str,
        action: str,
        target_id: str,
        before_obj: dict[str, Any],
        after_obj: dict[str, Any],
        outcome: str = "OK",
    ) -> None:
        now_iso = _utc_iso(self._utc_now_fn())
        idem = build_transition_idempotency_key(
            actor_id,
            target_id,
            action,
            f"{now_iso}:{uuid4().hex}",
        )
        conn.execute(
            """
            INSERT INTO AUDIT_LOGS (
                event_id, transition_idempotency_key, timestamp_utc,
                actor_id, actor_role, source_ip, action, target_id,
                before_state_json, after_state_json, outcome
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                f"evt-{uuid4()}",
                idem,
                now_iso,
                actor_id,
                actor_role.value,
                source_ip,
                action,
                target_id,
                json.dumps(before_obj, sort_keys=True),
                json.dumps(after_obj, sort_keys=True),
                outcome,
            ),
        )

    def upsert_extracted_drafts(
        self,
        drafts: list[ExtractedCandidateDraft],
    ) -> tuple[list[ExtractedIntelligenceRecord], int]:
        """Insert newly extracted intelligence candidates, skipping duplicate fingerprints."""
        if not drafts:
            return [], 0
        now_iso = _utc_iso(self._utc_now_fn())
        inserted: list[ExtractedIntelligenceRecord] = []
        skipped = 0

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                for draft in drafts:
                    existing = conn.execute(
                        "SELECT id FROM INTEL_EXTRACTED_ITEMS WHERE dedup_fingerprint = ?;",
                        (draft.dedup_fingerprint,),
                    ).fetchone()
                    if existing is not None:
                        skipped += 1
                        continue
                    item_id = f"intel-{uuid4().hex[:12]}"
                    conn.execute(
                        """
                        INSERT INTO INTEL_EXTRACTED_ITEMS (
                            id, dedup_fingerprint, source_type, source_reference,
                            gmail_message_id, sender, sender_verified, title, description,
                            record_type, event_category, event_date_local, event_time_local,
                            deadline_local, date_uncertain, ambiguity_reason, priority,
                            confidence, verification_status, converted_target_type,
                            converted_target_id, created_at_utc, updated_at_utc, reviewed_at_utc,
                            original_subject, location
                        ) VALUES (
                            ?, ?, 'GMAIL', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                            'PENDING_CONFIRMATION', NULL, NULL, ?, ?, NULL, ?, ?
                        );
                        """,
                        (
                            item_id,
                            draft.dedup_fingerprint,
                            draft.source_reference,
                            draft.gmail_message_id,
                            draft.sender,
                            1 if draft.sender_verified else 0,
                            draft.title,
                            draft.description,
                            draft.record_type,
                            draft.event_category,
                            draft.event_date_local,
                            draft.event_time_local,
                            draft.deadline_local,
                            1 if draft.date_uncertain else 0,
                            draft.ambiguity_reason,
                            draft.priority,
                            draft.confidence,
                            now_iso,
                            now_iso,
                            draft.original_subject,
                            draft.location,
                        ),
                    )
                    inserted.append(
                        ExtractedIntelligenceRecord(
                            id=item_id,
                            dedup_fingerprint=draft.dedup_fingerprint,
                            source_type="GMAIL",
                            source_reference=draft.source_reference,
                            gmail_message_id=draft.gmail_message_id,
                            sender=draft.sender,
                            sender_verified=draft.sender_verified,
                            title=draft.title,
                            description=draft.description,
                            record_type=draft.record_type,
                            event_category=draft.event_category,
                            event_date_local=draft.event_date_local,
                            event_time_local=draft.event_time_local,
                            deadline_local=draft.deadline_local,
                            date_uncertain=draft.date_uncertain,
                            ambiguity_reason=draft.ambiguity_reason,
                            priority=draft.priority,
                            confidence=draft.confidence,
                            verification_status="PENDING_CONFIRMATION",
                            converted_target_type=None,
                            converted_target_id=None,
                            created_at_utc=now_iso,
                            updated_at_utc=now_iso,
                            reviewed_at_utc=None,
                            original_subject=draft.original_subject,
                            location=draft.location,
                        )
                    )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        return inserted, skipped

    def list_items(
        self,
        *,
        status: IntelVerificationStatus | None = None,
        source_type: str | None = None,
        limit: int = 200,
    ) -> list[ExtractedIntelligenceRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            clauses.append("verification_status = ?")
            params.append(status)
        if source_type is not None:
            clauses.append("source_type = ?")
            params.append(source_type)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                f"""
                SELECT id, dedup_fingerprint, source_type, source_reference,
                       gmail_message_id, sender, sender_verified, title, description,
                       record_type, event_category, event_date_local, event_time_local,
                       deadline_local, date_uncertain, ambiguity_reason, priority,
                       confidence, verification_status, converted_target_type,
                       converted_target_id, created_at_utc, updated_at_utc, reviewed_at_utc,
                       original_subject, location
                FROM INTEL_EXTRACTED_ITEMS
                {where_sql}
                ORDER BY COALESCE(deadline_local, event_date_local, '9999-99-99') ASC,
                         created_at_utc DESC
                LIMIT ?;
                """,
                tuple(params),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_item(r) for r in rows]

    def get_item(self, item_id: str) -> ExtractedIntelligenceRecord | None:
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT id, dedup_fingerprint, source_type, source_reference,
                       gmail_message_id, sender, sender_verified, title, description,
                       record_type, event_category, event_date_local, event_time_local,
                       deadline_local, date_uncertain, ambiguity_reason, priority,
                       confidence, verification_status, converted_target_type,
                       converted_target_id, created_at_utc, updated_at_utc, reviewed_at_utc,
                       original_subject, location
                FROM INTEL_EXTRACTED_ITEMS WHERE id = ?;
                """,
                (item_id,),
            ).fetchone()
        finally:
            conn.close()
        return self._row_to_item(row) if row is not None else None

    def edit_item(
        self,
        *,
        item_id: str,
        actor_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
        title: str | None = None,
        description: str | None = None,
        event_date_local: str | None = None,
        event_time_local: str | None = None,
        deadline_local: str | None = None,
        priority: IntelPriority | None = None,
        clear_uncertainty: bool = True,
    ) -> ExtractedIntelligenceRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, dedup_fingerprint, source_type, source_reference,
                           gmail_message_id, sender, sender_verified, title, description,
                           record_type, event_category, event_date_local, event_time_local,
                           deadline_local, date_uncertain, ambiguity_reason, priority,
                           confidence, verification_status, converted_target_type,
                           converted_target_id, created_at_utc, updated_at_utc, reviewed_at_utc,
                           original_subject, location
                    FROM INTEL_EXTRACTED_ITEMS WHERE id = ?;
                    """,
                    (item_id,),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        f"Intelligence item '{item_id}' not found.",
                        error_code="INTEL_ITEM_NOT_FOUND",
                    )
                cur = self._row_to_item(row)
                new_title = title.strip() if title and title.strip() else cur.title
                new_desc = (
                    description.strip() if description and description.strip() else cur.description
                )
                new_event_date = (
                    event_date_local.strip()
                    if event_date_local is not None
                    else cur.event_date_local
                )
                new_time = (
                    event_time_local.strip()
                    if event_time_local is not None
                    else cur.event_time_local
                )
                new_deadline = (
                    deadline_local.strip() if deadline_local is not None else cur.deadline_local
                )
                new_prio = priority or cur.priority
                new_uncertain = False if clear_uncertainty else cur.date_uncertain
                new_ambiguity = None if clear_uncertainty else cur.ambiguity_reason

                conn.execute(
                    """
                    UPDATE INTEL_EXTRACTED_ITEMS
                    SET title = ?, description = ?, event_date_local = ?,
                        event_time_local = ?, deadline_local = ?, priority = ?,
                        date_uncertain = ?, ambiguity_reason = ?, updated_at_utc = ?
                    WHERE id = ?;
                    """,
                    (
                        new_title,
                        new_desc,
                        new_event_date,
                        new_time,
                        new_deadline,
                        new_prio,
                        1 if new_uncertain else 0,
                        new_ambiguity,
                        now_iso,
                        item_id,
                    ),
                )
                self._write_audit(
                    conn,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    source_ip=source_ip,
                    action="INTEL_ITEM_EDITED",
                    target_id=item_id,
                    before_obj={
                        "title": cur.title,
                        "event_date_local": cur.event_date_local,
                        "deadline_local": cur.deadline_local,
                    },
                    after_obj={
                        "title": new_title,
                        "event_date_local": new_event_date,
                        "deadline_local": new_deadline,
                        "priority": new_prio,
                    },
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        updated = self.get_item(item_id)
        assert updated is not None
        return updated

    def set_decision(
        self,
        *,
        item_id: str,
        status: IntelVerificationStatus,
        actor_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
        converted_target_type: str | None = None,
        converted_target_id: str | None = None,
    ) -> ExtractedIntelligenceRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, dedup_fingerprint, source_type, source_reference,
                           gmail_message_id, sender, sender_verified, title, description,
                           record_type, event_category, event_date_local, event_time_local,
                           deadline_local, date_uncertain, ambiguity_reason, priority,
                           confidence, verification_status, converted_target_type,
                           converted_target_id, created_at_utc, updated_at_utc, reviewed_at_utc,
                           original_subject, location
                    FROM INTEL_EXTRACTED_ITEMS WHERE id = ?;
                    """,
                    (item_id,),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        f"Intelligence item '{item_id}' not found.",
                        error_code="INTEL_ITEM_NOT_FOUND",
                    )
                cur = self._row_to_item(row)
                conn.execute(
                    """
                    UPDATE INTEL_EXTRACTED_ITEMS
                    SET verification_status = ?, converted_target_type = ?,
                        converted_target_id = ?, date_uncertain = 0,
                        ambiguity_reason = NULL, updated_at_utc = ?, reviewed_at_utc = ?
                    WHERE id = ?;
                    """,
                    (
                        status,
                        converted_target_type,
                        converted_target_id,
                        now_iso,
                        now_iso,
                        item_id,
                    ),
                )
                action_name = (
                    "INTEL_ITEM_REJECTED"
                    if status == "REJECTED"
                    else (
                        "INTEL_ITEM_CONVERTED" if status == "CONVERTED" else "INTEL_ITEM_CONFIRMED"
                    )
                )
                self._write_audit(
                    conn,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    source_ip=source_ip,
                    action=action_name,
                    target_id=item_id,
                    before_obj={"verification_status": cur.verification_status},
                    after_obj={
                        "verification_status": status,
                        "converted_target_type": converted_target_type,
                        "converted_target_id": converted_target_id,
                    },
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        updated = self.get_item(item_id)
        assert updated is not None
        return updated

    def approve_and_convert_atomic(
        self,
        *,
        item_id: str,
        actor_id: str,
        actor_role: Role,
        convert_to: str | None = None,
        source_ip: str = "127.0.0.1",
    ) -> tuple[ExtractedIntelligenceRecord, bool]:
        """Atomically approve and convert an intelligence candidate in one SQLCipher transaction.

        Returns ``(record, changed)`` where ``changed`` is ``False`` on idempotent replay.
        """
        now_utc = self._utc_now_fn()
        now_iso = _utc_iso(now_utc)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, dedup_fingerprint, source_type, source_reference,
                           gmail_message_id, sender, sender_verified, title, description,
                           record_type, event_category, event_date_local, event_time_local,
                           deadline_local, date_uncertain, ambiguity_reason, priority,
                           confidence, verification_status, converted_target_type,
                           converted_target_id, created_at_utc, updated_at_utc, reviewed_at_utc,
                           original_subject, location
                    FROM INTEL_EXTRACTED_ITEMS WHERE id = ?;
                    """,
                    (item_id,),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        f"Intelligence item '{item_id}' not found.",
                        error_code="INTEL_ITEM_NOT_FOUND",
                    )
                cur = self._row_to_item(row)
                if cur.verification_status == "REJECTED":
                    raise PersistenceError(
                        "Rejected intelligence candidate cannot be approved; edit it first.",
                        error_code="INTEL_ITEM_REJECTED",
                    )
                if cur.verification_status in {"CONVERTED", "CONFIRMED"}:
                    conn.commit()
                    return cur, False

                mode = (convert_to or "").strip().upper()
                if not mode or mode == "PLANNER":
                    if cur.record_type in {"BIRTHDAY", "APPOINTMENT", "EVENT"} or (
                        mode == "PLANNER"
                        and cur.record_type in {"DEADLINE", "PAYMENT_DUE", "RENEWAL"}
                        and (cur.event_date_local or cur.deadline_local)
                    ):
                        mode = "CALENDAR"
                    else:
                        mode = "TASK"
                if mode not in {"CALENDAR", "TASK", "CONFIRM_ONLY"}:
                    raise ValueError(f"Unsupported conversion mode '{mode}'.")

                target_type: str | None = None
                target_id: str | None = None
                final_status: IntelVerificationStatus = "CONFIRMED"

                if mode in {"CALENDAR", "TASK"}:
                    hh_row = conn.execute(
                        "SELECT timezone_name FROM HOUSEHOLDS WHERE id = ? LIMIT 1;",
                        (DEFAULT_HOUSEHOLD_ID,),
                    ).fetchone()
                    if hh_row is None:
                        conn.execute(
                            """
                            INSERT INTO HOUSEHOLDS (
                                id, name, locale, timezone_name, created_at_utc, updated_at_utc
                            ) VALUES (?, 'Primary Household', 'en-US', 'Local', ?, ?);
                            """,
                            (DEFAULT_HOUSEHOLD_ID, now_iso, now_iso),
                        )
                        tz_name = "Local"
                    else:
                        tz_name = str(hh_row[0]) if hh_row[0] else "Local"

                if mode == "CALENDAR":
                    raw_date = (cur.event_date_local or cur.deadline_local or "").strip()
                    try:
                        parsed_date = date.fromisoformat(raw_date[:10])
                    except ValueError as exc:
                        raise ValueError(
                            "Cannot approve item to calendar without a valid YYYY-MM-DD date."
                        ) from exc
                    date_iso = parsed_date.isoformat()
                    mm_dd = date_iso[5:10]
                    cat = (
                        "BIRTHDAY"
                        if cur.record_type == "BIRTHDAY"
                        else ("APPOINTMENT" if cur.record_type == "APPOINTMENT" else "FAMILY_EVENT")
                    )
                    vis = (
                        "PARENT_PRIVATE"
                        if cur.record_type in {"PAYMENT_DUE", "RENEWAL"}
                        else "HOUSEHOLD_SHARED"
                    )
                    existing_date = conn.execute(
                        """
                        SELECT id FROM IMPORTANT_DATES
                        WHERE household_id = ?
                          AND LOWER(TRIM(title)) = LOWER(TRIM(?))
                          AND full_date_local = ?
                          AND category = ?
                        LIMIT 1;
                        """,
                        (DEFAULT_HOUSEHOLD_ID, cur.title, date_iso, cat),
                    ).fetchone()
                    if existing_date is not None:
                        target_id = str(existing_date[0])
                    else:
                        target_id = f"date-{uuid4().hex[:10]}"
                        conn.execute(
                            """
                            INSERT INTO IMPORTANT_DATES (
                                id, household_id, title, date_mm_dd, full_date_local,
                                category, member_id, visibility_scope, created_at_utc,
                                event_time_local, location, description, source_type,
                                source_reference
                            ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?);
                            """,
                            (
                                target_id,
                                DEFAULT_HOUSEHOLD_ID,
                                cur.title.strip(),
                                mm_dd,
                                date_iso,
                                cat,
                                vis,
                                now_iso,
                                cur.event_time_local,
                                cur.location,
                                cur.description,
                                cur.source_type,
                                cur.source_reference,
                            ),
                        )
                    target_type = "IMPORTANT_DATE"
                    final_status = "CONVERTED"
                elif mode == "TASK":
                    due_iso = (cur.deadline_local or cur.event_date_local or "")[:10] or None
                    today_date = to_household_local_date(now_utc, tz_name)
                    chore_id = f"chore-{uuid4().hex[:10]}"
                    conn.execute(
                        """
                        INSERT INTO HOUSEHOLD_CHORES (
                            id, household_id, title, assigned_member_id, assigned_member_name,
                            recurrence, weekday, age_appropriate_note, due_date_local,
                            status, reminder_count, max_reminders, created_at_utc,
                            recurrence_days, interval_days,
                            description, priority, category, task_audience, source_type,
                            source_reference
                        ) VALUES (?, ?, ?, NULL, 'Parent', 'ONCE', 'UNSCHEDULED', ?, ?,
                                  'PENDING', 0, 3, ?, NULL, 1, ?, ?, ?, 'ADULT', ?, ?);
                        """,
                        (
                            chore_id,
                            DEFAULT_HOUSEHOLD_ID,
                            cur.title.strip(),
                            f"From {cur.source_reference}",
                            due_iso,
                            now_iso,
                            cur.description,
                            cur.priority,
                            cur.record_type,
                            cur.source_type,
                            cur.source_reference,
                        ),
                    )
                    scheduled_today = chore_matches_date(
                        recurrence="ONCE",
                        weekday_spec="UNSCHEDULED",
                        target_date=today_date,
                        created_date=today_date,
                        due_date_local=due_iso,
                        interval_days=1,
                        recurrence_days=None,
                    )
                    if scheduled_today or due_iso is not None:
                        occ_date_str = due_iso or today_date.isoformat()
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO CHORE_OCCURRENCES (
                                id, chore_id, household_id, occurrence_date_local, status,
                                verification_status, reminder_count, created_at_utc
                            ) VALUES (?, ?, ?, ?, 'PENDING', 'UNVERIFIED', 0, ?);
                            """,
                            (
                                f"occ-{chore_id}-{occ_date_str}",
                                chore_id,
                                DEFAULT_HOUSEHOLD_ID,
                                occ_date_str,
                                now_iso,
                            ),
                        )
                    target_type = "HOUSEHOLD_CHORE"
                    target_id = chore_id
                    final_status = "CONVERTED"

                conn.execute(
                    """
                    UPDATE INTEL_EXTRACTED_ITEMS
                    SET verification_status = ?, converted_target_type = ?,
                        converted_target_id = ?, date_uncertain = 0,
                        ambiguity_reason = NULL, updated_at_utc = ?, reviewed_at_utc = ?
                    WHERE id = ?;
                    """,
                    (
                        final_status,
                        target_type,
                        target_id,
                        now_iso,
                        now_iso,
                        item_id,
                    ),
                )
                action_name = (
                    "INTEL_ITEM_CONVERTED"
                    if final_status == "CONVERTED"
                    else "INTEL_ITEM_CONFIRMED"
                )
                self._write_audit(
                    conn,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    source_ip=source_ip,
                    action=action_name,
                    target_id=item_id,
                    before_obj={"verification_status": cur.verification_status},
                    after_obj={
                        "verification_status": final_status,
                        "converted_target_type": target_type,
                        "converted_target_id": target_id,
                    },
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        updated = self.get_item(item_id)
        assert updated is not None
        return updated, True

    def get_reminder_preferences(self, account_id: str) -> ReminderPreferenceRecord:
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT account_id, deadline_lead_hours, birthday_lead_days,
                       appointment_lead_hours, overdue_alerts_enabled,
                       birthday_prep_suggestions_enabled, email_notifications_enabled,
                       quiet_hours_start_hhmm, quiet_hours_end_hhmm, updated_at_utc
                FROM INTEL_REMINDER_PREFERENCES WHERE account_id = ?;
                """,
                (account_id,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return ReminderPreferenceRecord(
                account_id=account_id, updated_at_utc=_utc_iso(self._utc_now_fn())
            )
        return ReminderPreferenceRecord(
            account_id=str(row[0]),
            deadline_lead_hours=int(row[1]),
            birthday_lead_days=int(row[2]),
            appointment_lead_hours=int(row[3]),
            overdue_alerts_enabled=bool(row[4]),
            birthday_prep_suggestions_enabled=bool(row[5]),
            email_notifications_enabled=bool(row[6]),
            quiet_hours_start_hhmm=str(row[7]),
            quiet_hours_end_hhmm=str(row[8]),
            updated_at_utc=str(row[9]),
        )

    def upsert_reminder_preferences(
        self,
        *,
        account_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
        deadline_lead_hours: int = 24,
        birthday_lead_days: int = 7,
        appointment_lead_hours: int = 12,
        overdue_alerts_enabled: bool = True,
        birthday_prep_suggestions_enabled: bool = True,
        email_notifications_enabled: bool = False,
        quiet_hours_start_hhmm: str = "21:30",
        quiet_hours_end_hhmm: str = "07:00",
    ) -> ReminderPreferenceRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO INTEL_REMINDER_PREFERENCES (
                        account_id, deadline_lead_hours, birthday_lead_days,
                        appointment_lead_hours, overdue_alerts_enabled,
                        birthday_prep_suggestions_enabled, email_notifications_enabled,
                        quiet_hours_start_hhmm, quiet_hours_end_hhmm, updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(account_id) DO UPDATE SET
                        deadline_lead_hours = excluded.deadline_lead_hours,
                        birthday_lead_days = excluded.birthday_lead_days,
                        appointment_lead_hours = excluded.appointment_lead_hours,
                        overdue_alerts_enabled = excluded.overdue_alerts_enabled,
                        birthday_prep_suggestions_enabled =
                            excluded.birthday_prep_suggestions_enabled,
                        email_notifications_enabled = excluded.email_notifications_enabled,
                        quiet_hours_start_hhmm = excluded.quiet_hours_start_hhmm,
                        quiet_hours_end_hhmm = excluded.quiet_hours_end_hhmm,
                        updated_at_utc = excluded.updated_at_utc;
                    """,
                    (
                        account_id,
                        deadline_lead_hours,
                        birthday_lead_days,
                        appointment_lead_hours,
                        1 if overdue_alerts_enabled else 0,
                        1 if birthday_prep_suggestions_enabled else 0,
                        1 if email_notifications_enabled else 0,
                        quiet_hours_start_hhmm,
                        quiet_hours_end_hhmm,
                        now_iso,
                    ),
                )
                self._write_audit(
                    conn,
                    actor_id=account_id,
                    actor_role=actor_role,
                    source_ip=source_ip,
                    action="INTEL_REMINDER_PREFS_UPDATED",
                    target_id=account_id,
                    before_obj={},
                    after_obj={
                        "deadline_lead_hours": deadline_lead_hours,
                        "birthday_lead_days": birthday_lead_days,
                        "overdue_alerts_enabled": overdue_alerts_enabled,
                    },
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        return self.get_reminder_preferences(account_id)

    def get_notified_dedup_keys(self) -> set[str]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute("SELECT dedup_key FROM INTEL_NOTIFICATION_DEDUP;").fetchall()
        finally:
            conn.close()
        return {str(r[0]) for r in rows}

    def record_reminder_dispatched(
        self,
        *,
        dedup_key: str,
        category: str,
        reference_id: str,
        channel: str,
    ) -> bool:
        """Atomically record reminder dedup key; returns False if already sent."""
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO INTEL_NOTIFICATION_DEDUP (
                        dedup_key, category, reference_id, channel, dispatched_at_utc
                    ) VALUES (?, ?, ?, ?, ?);
                    """,
                    (dedup_key, category, reference_id, channel, now_iso),
                )
                conn.commit()
                return cur.rowcount > 0
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
