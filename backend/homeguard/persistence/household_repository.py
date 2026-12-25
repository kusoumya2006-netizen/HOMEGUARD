"""Encrypted SQLCipher repository for Family, Chores, Resources, Memory, & Maintenance."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from homeguard.domain.enums import Role, VerificationStatus
from homeguard.domain.schedule import (
    chore_matches_date,
    to_household_local_date,
    validate_household_timezone,
)
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    SqlCipherConnection,
    open_encrypted_connection,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.keys import KeyProvider
from homeguard.persistence.session_repository import build_transition_idempotency_key

MemberRole = Literal["ADMIN_PARENT", "ADULT", "CAREGIVER", "CHILD", "GRANDPARENT", "GUEST"]
VisibilityScope = Literal["HOUSEHOLD_SHARED", "PARENT_PRIVATE"]
AnnouncementAudience = Literal["ALL_MEMBERS", "ADULTS_ONLY", "CHILDREN"]
ImportantDateCategory = Literal["BIRTHDAY", "SCHOOL_HOLIDAY", "APPOINTMENT", "FAMILY_EVENT"]
ChoreRecurrence = Literal["ONCE", "DAILY", "WEEKDAYS", "WEEKLY", "CUSTOM"]
ChoreStatus = Literal["PENDING", "COMPLETED"]
ResourceCategory = Literal["GROCERY", "PANTRY", "ESSENTIAL"]
MemoryCategory = Literal[
    "PREFERENCE",
    "HOUSEHOLD_INSTRUCTION",
    "APPLIANCE_INFO",
    "IMPORTANT_DATE",
    "MAINTENANCE_NOTE",
    "ROUTINE_NOTE",
]

DEFAULT_HOUSEHOLD_ID = "household-primary"


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(tz=UTC)).astimezone(UTC).isoformat()


def _is_adult_privilege(role: Role) -> bool:
    return role == Role.ADMIN_PARENT


@dataclass(frozen=True, slots=True)
class HouseholdRecord:
    id: str
    name: str
    locale: str
    timezone_name: str
    created_at_utc: str
    updated_at_utc: str


@dataclass(frozen=True, slots=True)
class FamilyMemberRecord:
    id: str
    household_id: str
    display_name: str
    member_role: MemberRole
    linked_account_id: str | None
    birthday_mm_dd: str | None
    preferences: dict[str, Any]
    private_notes: str | None
    visibility_scope: VisibilityScope
    active: bool
    created_at_utc: str


@dataclass(frozen=True, slots=True)
class AnnouncementRecord:
    id: str
    household_id: str
    author_account_id: str
    title: str
    body: str
    audience: AnnouncementAudience
    pinned: bool
    created_at_utc: str


@dataclass(frozen=True, slots=True)
class ImportantDateRecord:
    id: str
    household_id: str
    title: str
    date_mm_dd: str
    full_date_local: str | None
    category: ImportantDateCategory
    member_id: str | None
    visibility_scope: VisibilityScope
    created_at_utc: str
    event_time_local: str | None = None
    location: str | None = None
    description: str | None = None
    source_type: str = "MANUAL"
    source_reference: str | None = None


@dataclass(frozen=True, slots=True)
class HouseholdChoreRecord:
    id: str
    household_id: str
    title: str
    assigned_member_id: str | None
    assigned_member_name: str
    recurrence: ChoreRecurrence
    weekday: str
    age_appropriate_note: str | None
    due_date_local: str | None
    status: ChoreStatus
    reminder_count: int
    max_reminders: int
    completed_at_utc: str | None
    completed_by: str | None
    created_at_utc: str
    occurrence_id: str | None = None
    occurrence_date_local: str | None = None
    verification_status: VerificationStatus | None = None
    scheduled_today: bool = True
    recurrence_days: str | None = None
    interval_days: int = 1
    description: str | None = None
    priority: str = "NORMAL"
    category: str = "HOUSEHOLD"
    task_audience: Literal["ADULT", "KID"] = "ADULT"
    source_type: str = "MANUAL"
    source_reference: str | None = None


@dataclass(frozen=True, slots=True)
class ChoreOccurrenceRecord:
    id: str
    chore_id: str
    household_id: str
    title: str
    assigned_member_name: str
    recurrence: ChoreRecurrence
    occurrence_date_local: str
    status: ChoreStatus
    verification_status: VerificationStatus | None
    completed_at_utc: str | None
    completed_by: str | None
    created_at_utc: str


@dataclass(frozen=True, slots=True)
class HouseholdResourceRecord:
    id: str
    household_id: str
    name: str
    category: ResourceCategory
    quantity: int
    unit: str
    low_stock_threshold: int
    expires_on_local: str | None
    is_recurring: bool
    in_shopping_list: bool
    low_stock: bool
    updated_at_utc: str


@dataclass(frozen=True, slots=True)
class HouseholdMemoryRecord:
    id: str
    household_id: str
    owner_account_id: str
    category: MemoryCategory
    title: str
    content: str
    visibility_scope: VisibilityScope
    active: bool
    created_at_utc: str
    updated_at_utc: str


@dataclass(frozen=True, slots=True)
class MaintenanceReminderRecord:
    id: str
    household_id: str
    title: str
    area: str
    interval_days: int
    next_due_local: str
    status: Literal["PENDING", "COMPLETED"]
    last_completed_utc: str | None


class HouseholdRepository:
    """SQLCipher repository owning Family Intelligence, Chores, Resources, & Memory."""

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

    def ensure_default_household(self) -> HouseholdRecord:
        now_iso = _utc_iso()
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    "SELECT id, name, locale, timezone_name, created_at_utc, updated_at_utc "
                    "FROM HOUSEHOLDS WHERE id = ?;",
                    (DEFAULT_HOUSEHOLD_ID,),
                ).fetchone()
                if row is None:
                    conn.execute(
                        """
                        INSERT INTO HOUSEHOLDS (
                            id, name, locale, timezone_name, created_at_utc, updated_at_utc
                        ) VALUES (?, 'Primary Household', 'en-US', 'Local', ?, ?);
                        """,
                        (DEFAULT_HOUSEHOLD_ID, now_iso, now_iso),
                    )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO FAMILY_MEMBERS (
                            id, household_id, display_name, member_role,
                            birthday_mm_dd, preferences_json, visibility_scope,
                            active, created_at_utc
                        ) VALUES (
                            'member-child-1', ?, 'Child (Ages 6-10)', 'CHILD',
                            NULL, '{"reminder_style": "gentle"}', 'HOUSEHOLD_SHARED', 1, ?
                        );
                        """,
                        (DEFAULT_HOUSEHOLD_ID, now_iso),
                    )
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO HOUSEHOLD_MEMORY (
                            id, household_id, owner_account_id, category, title,
                            content, visibility_scope, active, created_at_utc, updated_at_utc
                        ) VALUES (
                            'mem-default-backpack', ?, 'system', 'HOUSEHOLD_INSTRUCTION',
                            'After-school entryway spot',
                            'Keep backpacks on the hallway bench after school '
                            || 'before washing hands.',
                            'HOUSEHOLD_SHARED', 1, ?, ?
                        );
                        """,
                        (DEFAULT_HOUSEHOLD_ID, now_iso, now_iso),
                    )
                conn.commit()
                final_row = conn.execute(
                    "SELECT id, name, locale, timezone_name, created_at_utc, updated_at_utc "
                    "FROM HOUSEHOLDS WHERE id = ?;",
                    (DEFAULT_HOUSEHOLD_ID,),
                ).fetchone()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        assert final_row is not None
        return HouseholdRecord(
            id=str(final_row[0]),
            name=str(final_row[1]),
            locale=str(final_row[2]),
            timezone_name=str(final_row[3]),
            created_at_utc=str(final_row[4]),
            updated_at_utc=str(final_row[5]),
        )

    def upsert_household(
        self,
        *,
        name: str,
        locale: str = "en-US",
        timezone_name: str = "Local",
        actor_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
    ) -> HouseholdRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        canonical_tz = validate_household_timezone(timezone_name)
        idem_key = build_transition_idempotency_key(
            DEFAULT_HOUSEHOLD_ID,
            DEFAULT_HOUSEHOLD_ID,
            "HOUSEHOLD_UPDATED",
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO HOUSEHOLDS (
                        id, name, locale, timezone_name, created_at_utc, updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        locale = excluded.locale,
                        timezone_name = excluded.timezone_name,
                        updated_at_utc = excluded.updated_at_utc;
                    """,
                    (
                        DEFAULT_HOUSEHOLD_ID,
                        name.strip(),
                        locale.strip(),
                        canonical_tz,
                        now_iso,
                        now_iso,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'HOUSEHOLD_UPDATED', ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        DEFAULT_HOUSEHOLD_ID,
                        json.dumps({"name": name.strip()}, sort_keys=True),
                    ),
                )
                row = conn.execute(
                    "SELECT id, name, locale, timezone_name, created_at_utc, updated_at_utc "
                    "FROM HOUSEHOLDS WHERE id = ?;",
                    (DEFAULT_HOUSEHOLD_ID,),
                ).fetchone()
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        assert row is not None
        return HouseholdRecord(
            id=str(row[0]),
            name=str(row[1]),
            locale=str(row[2]),
            timezone_name=str(row[3]),
            created_at_utc=str(row[4]),
            updated_at_utc=str(row[5]),
        )

    def list_members(self, *, caller_role: Role) -> list[FamilyMemberRecord]:
        include_private = _is_adult_privilege(caller_role)
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, household_id, display_name, member_role, linked_account_id,
                       birthday_mm_dd, preferences_json, private_notes_enc,
                       visibility_scope, active, created_at_utc
                FROM FAMILY_MEMBERS
                WHERE household_id = ? AND active = 1
                ORDER BY created_at_utc ASC;
                """,
                (DEFAULT_HOUSEHOLD_ID,),
            ).fetchall()
        finally:
            conn.close()
        result: list[FamilyMemberRecord] = []
        for row in rows:
            scope: VisibilityScope = row[8]
            if scope == "PARENT_PRIVATE" and not include_private:
                continue
            prefs_raw = str(row[6] or "{}")
            try:
                prefs = json.loads(prefs_raw) if prefs_raw else {}
            except json.JSONDecodeError:
                prefs = {}
            result.append(
                FamilyMemberRecord(
                    id=str(row[0]),
                    household_id=str(row[1]),
                    display_name=str(row[2]),
                    member_role=row[3],
                    linked_account_id=str(row[4]) if row[4] is not None else None,
                    birthday_mm_dd=str(row[5]) if row[5] is not None else None,
                    preferences=prefs if isinstance(prefs, dict) else {},
                    private_notes=(
                        str(row[7]) if include_private and row[7] is not None else None
                    ),
                    visibility_scope=scope,
                    active=bool(int(row[9])),
                    created_at_utc=str(row[10]),
                )
            )
        return result

    def add_member(
        self,
        *,
        display_name: str,
        member_role: MemberRole,
        birthday_mm_dd: str | None = None,
        preferences: dict[str, Any] | None = None,
        private_notes: str | None = None,
        visibility_scope: VisibilityScope = "HOUSEHOLD_SHARED",
        actor_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
    ) -> FamilyMemberRecord:
        member_id = f"member-{uuid4().hex[:10]}"
        now_iso = _utc_iso(self._utc_now_fn())
        idem_key = build_transition_idempotency_key(
            DEFAULT_HOUSEHOLD_ID, member_id, "FAMILY_MEMBER_ADDED", f"{now_iso}:{uuid4().hex}"
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO FAMILY_MEMBERS (
                        id, household_id, display_name, member_role, linked_account_id,
                        birthday_mm_dd, preferences_json, private_notes_enc,
                        visibility_scope, active, created_at_utc
                    ) VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, 1, ?);
                    """,
                    (
                        member_id,
                        DEFAULT_HOUSEHOLD_ID,
                        display_name.strip(),
                        member_role,
                        birthday_mm_dd.strip() if birthday_mm_dd else None,
                        json.dumps(preferences or {}, sort_keys=True),
                        private_notes.strip() if private_notes else None,
                        visibility_scope,
                        now_iso,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'FAMILY_MEMBER_ADDED', ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        member_id,
                        json.dumps(
                            {"role": member_role, "scope": visibility_scope}, sort_keys=True
                        ),
                    ),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        return FamilyMemberRecord(
            id=member_id,
            household_id=DEFAULT_HOUSEHOLD_ID,
            display_name=display_name.strip(),
            member_role=member_role,
            linked_account_id=None,
            birthday_mm_dd=birthday_mm_dd.strip() if birthday_mm_dd else None,
            preferences=preferences or {},
            private_notes=private_notes.strip() if private_notes else None,
            visibility_scope=visibility_scope,
            active=True,
            created_at_utc=now_iso,
        )

    def remove_member(
        self,
        *,
        member_id: str,
        actor_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
    ) -> None:
        now_iso = _utc_iso(self._utc_now_fn())
        idem_key = build_transition_idempotency_key(
            DEFAULT_HOUSEHOLD_ID, member_id, "FAMILY_MEMBER_DEACTIVATED", f"{now_iso}:{uuid4().hex}"
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    "UPDATE FAMILY_MEMBERS SET active = 0 WHERE id = ? AND household_id = ?;",
                    (member_id, DEFAULT_HOUSEHOLD_ID),
                )
                if cur.rowcount == 0:
                    raise PersistenceError(
                        "Family member not found.", error_code="MEMBER_NOT_FOUND"
                    )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'FAMILY_MEMBER_DEACTIVATED', ?, '{}', '{}', 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        member_id,
                    ),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()

    def list_announcements(self, *, caller_role: Role) -> list[AnnouncementRecord]:
        include_adult_only = _is_adult_privilege(caller_role)
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, household_id, author_account_id, title, body,
                       audience, pinned, created_at_utc
                FROM HOUSEHOLD_ANNOUNCEMENTS
                WHERE household_id = ?
                ORDER BY pinned DESC, created_at_utc DESC;
                """,
                (DEFAULT_HOUSEHOLD_ID,),
            ).fetchall()
        finally:
            conn.close()
        out: list[AnnouncementRecord] = []
        for r in rows:
            audience: AnnouncementAudience = r[5]
            if audience == "ADULTS_ONLY" and not include_adult_only:
                continue
            out.append(
                AnnouncementRecord(
                    id=str(r[0]),
                    household_id=str(r[1]),
                    author_account_id=str(r[2]),
                    title=str(r[3]),
                    body=str(r[4]),
                    audience=audience,
                    pinned=bool(int(r[6])),
                    created_at_utc=str(r[7]),
                )
            )
        return out

    def create_announcement(
        self,
        *,
        title: str,
        body: str,
        audience: AnnouncementAudience = "ALL_MEMBERS",
        pinned: bool = False,
        actor_id: str,
    ) -> AnnouncementRecord:
        ann_id = f"ann-{uuid4().hex[:10]}"
        now_iso = _utc_iso()
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO HOUSEHOLD_ANNOUNCEMENTS (
                        id, household_id, author_account_id, title, body,
                        audience, pinned, created_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        ann_id,
                        DEFAULT_HOUSEHOLD_ID,
                        actor_id,
                        title.strip(),
                        body.strip(),
                        audience,
                        1 if pinned else 0,
                        now_iso,
                    ),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        return AnnouncementRecord(
            id=ann_id,
            household_id=DEFAULT_HOUSEHOLD_ID,
            author_account_id=actor_id,
            title=title.strip(),
            body=body.strip(),
            audience=audience,
            pinned=pinned,
            created_at_utc=now_iso,
        )

    def list_important_dates(self, *, caller_role: Role) -> list[ImportantDateRecord]:
        include_private = _is_adult_privilege(caller_role)
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, household_id, title, date_mm_dd, full_date_local,
                       category, member_id, visibility_scope, created_at_utc,
                       event_time_local, location, description, source_type, source_reference
                FROM IMPORTANT_DATES
                WHERE household_id = ?
                ORDER BY COALESCE(full_date_local, date_mm_dd) ASC,
                         COALESCE(event_time_local, '99:99') ASC;
                """,
                (DEFAULT_HOUSEHOLD_ID,),
            ).fetchall()
        finally:
            conn.close()
        out: list[ImportantDateRecord] = []
        for r in rows:
            scope: VisibilityScope = r[7]
            if scope == "PARENT_PRIVATE" and not include_private:
                continue
            out.append(
                ImportantDateRecord(
                    id=str(r[0]),
                    household_id=str(r[1]),
                    title=str(r[2]),
                    date_mm_dd=str(r[3]),
                    full_date_local=str(r[4]) if r[4] is not None else None,
                    category=r[5],
                    member_id=str(r[6]) if r[6] is not None else None,
                    visibility_scope=scope,
                    created_at_utc=str(r[8]),
                    event_time_local=str(r[9]) if r[9] is not None else None,
                    location=str(r[10]) if r[10] is not None else None,
                    description=str(r[11]) if r[11] is not None else None,
                    source_type=str(r[12]) if r[12] is not None else "MANUAL",
                    source_reference=str(r[13]) if r[13] is not None else None,
                )
            )
        return out

    def add_important_date(
        self,
        *,
        title: str,
        date_mm_dd: str,
        full_date_local: str | None = None,
        category: ImportantDateCategory = "FAMILY_EVENT",
        member_id: str | None = None,
        visibility_scope: VisibilityScope = "HOUSEHOLD_SHARED",
        event_time_local: str | None = None,
        location: str | None = None,
        description: str | None = None,
        source_type: str = "MANUAL",
        source_reference: str | None = None,
    ) -> ImportantDateRecord:
        item_id = f"date-{uuid4().hex[:10]}"
        now_iso = _utc_iso()
        clean_time = event_time_local.strip() if event_time_local else None
        clean_loc = location.strip() if location else None
        clean_desc = description.strip() if description else None
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO IMPORTANT_DATES (
                        id, household_id, title, date_mm_dd, full_date_local,
                        category, member_id, visibility_scope, created_at_utc,
                        event_time_local, location, description, source_type, source_reference
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        item_id,
                        DEFAULT_HOUSEHOLD_ID,
                        title.strip(),
                        date_mm_dd.strip(),
                        full_date_local.strip() if full_date_local else None,
                        category,
                        member_id,
                        visibility_scope,
                        now_iso,
                        clean_time,
                        clean_loc,
                        clean_desc,
                        source_type,
                        source_reference,
                    ),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        return ImportantDateRecord(
            id=item_id,
            household_id=DEFAULT_HOUSEHOLD_ID,
            title=title.strip(),
            date_mm_dd=date_mm_dd.strip(),
            full_date_local=full_date_local.strip() if full_date_local else None,
            category=category,
            member_id=member_id,
            visibility_scope=visibility_scope,
            created_at_utc=now_iso,
            event_time_local=clean_time,
            location=clean_loc,
            description=clean_desc,
            source_type=source_type,
            source_reference=source_reference,
        )

    def update_important_date(
        self,
        *,
        date_id: str,
        title: str | None = None,
        date_mm_dd: str | None = None,
        full_date_local: str | None = None,
        category: ImportantDateCategory | None = None,
        visibility_scope: VisibilityScope | None = None,
        event_time_local: str | None = None,
        location: str | None = None,
        description: str | None = None,
        actor_id: str = "system",
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> ImportantDateRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, household_id, title, date_mm_dd, full_date_local,
                           category, member_id, visibility_scope, created_at_utc,
                           event_time_local, location, description, source_type, source_reference
                    FROM IMPORTANT_DATES WHERE id = ? AND household_id = ?;
                    """,
                    (date_id, DEFAULT_HOUSEHOLD_ID),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        "Important date not found.", error_code="IMPORTANT_DATE_NOT_FOUND"
                    )
                next_title = title.strip() if title and title.strip() else str(row[2])
                next_mm_dd = (
                    date_mm_dd.strip() if date_mm_dd and date_mm_dd.strip() else str(row[3])
                )
                next_full = (
                    (full_date_local.strip() or None)
                    if full_date_local is not None
                    else (str(row[4]) if row[4] is not None else None)
                )
                if full_date_local and len(full_date_local.strip()) >= 10 and date_mm_dd is None:
                    next_mm_dd = full_date_local.strip()[5:10]
                next_cat: ImportantDateCategory = category or row[5]
                next_scope: VisibilityScope = visibility_scope or row[7]
                next_time = (
                    (event_time_local.strip() or None)
                    if event_time_local is not None
                    else (str(row[9]) if row[9] is not None else None)
                )
                next_loc = (
                    (location.strip() or None)
                    if location is not None
                    else (str(row[10]) if row[10] is not None else None)
                )
                next_desc = (
                    (description.strip() or None)
                    if description is not None
                    else (str(row[11]) if row[11] is not None else None)
                )
                conn.execute(
                    """
                    UPDATE IMPORTANT_DATES
                    SET title = ?, date_mm_dd = ?, full_date_local = ?,
                        category = ?, visibility_scope = ?, event_time_local = ?,
                        location = ?, description = ?
                    WHERE id = ? AND household_id = ?;
                    """,
                    (
                        next_title,
                        next_mm_dd,
                        next_full,
                        next_cat,
                        next_scope,
                        next_time,
                        next_loc,
                        next_desc,
                        date_id,
                        DEFAULT_HOUSEHOLD_ID,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'PLANNER_DATE_UPDATED', ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        build_transition_idempotency_key(
                            actor_id, date_id, "PLANNER_DATE_UPDATED", f"{now_iso}:{uuid4().hex}"
                        ),
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        date_id,
                        json.dumps({"title": str(row[2]), "date_mm_dd": str(row[3])}),
                        json.dumps({"title": next_title, "date_mm_dd": next_mm_dd}),
                    ),
                )
                conn.commit()
                return ImportantDateRecord(
                    id=str(row[0]),
                    household_id=str(row[1]),
                    title=next_title,
                    date_mm_dd=next_mm_dd,
                    full_date_local=next_full,
                    category=next_cat,
                    member_id=str(row[6]) if row[6] is not None else None,
                    visibility_scope=next_scope,
                    created_at_utc=str(row[8]),
                    event_time_local=next_time,
                    location=next_loc,
                    description=next_desc,
                    source_type=str(row[12]) if row[12] is not None else "MANUAL",
                    source_reference=str(row[13]) if row[13] is not None else None,
                )
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()

    def delete_important_date(
        self,
        *,
        date_id: str,
        actor_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
    ) -> None:
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    "SELECT title, category FROM IMPORTANT_DATES "
                    "WHERE id = ? AND household_id = ?;",
                    (date_id, DEFAULT_HOUSEHOLD_ID),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        "Important date not found.", error_code="IMPORTANT_DATE_NOT_FOUND"
                    )
                conn.execute(
                    "DELETE FROM IMPORTANT_DATES WHERE id = ? AND household_id = ?;",
                    (date_id, DEFAULT_HOUSEHOLD_ID),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'PLANNER_DATE_DELETED', ?, ?, '{}', 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        build_transition_idempotency_key(
                            actor_id, date_id, "PLANNER_DATE_DELETED", f"{now_iso}:{uuid4().hex}"
                        ),
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        date_id,
                        json.dumps({"title": str(row[0]), "category": str(row[1])}),
                    ),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()

    def _get_household_timezone_conn(self, conn: SqlCipherConnection) -> str:
        row = conn.execute(
            "SELECT timezone_name FROM HOUSEHOLDS WHERE id = ? LIMIT 1;",
            (DEFAULT_HOUSEHOLD_ID,),
        ).fetchone()
        return str(row[0]) if row is not None and row[0] else "Local"

    def _ensure_chore_occurrences_conn(
        self,
        conn: SqlCipherConnection,
        *,
        target_date: date,
        tz_name: str,
        now_iso: str,
    ) -> None:
        target_str = target_date.isoformat()
        chore_rows = conn.execute(
            """
            SELECT id, recurrence, weekday, due_date_local, status,
                   completed_at_utc, completed_by, created_at_utc,
                   recurrence_days, interval_days
            FROM HOUSEHOLD_CHORES
            WHERE household_id = ?;
            """,
            (DEFAULT_HOUSEHOLD_ID,),
        ).fetchall()
        for row in chore_rows:
            c_id = str(row[0])
            rec = str(row[1])
            wk = str(row[2])
            due_local = str(row[3]) if row[3] is not None else None
            created_iso = str(row[7])
            rec_days = str(row[8]) if row[8] is not None else None
            interval_days = int(row[9]) if row[9] is not None else 1
            created_d = to_household_local_date(created_iso, tz_name)

            if rec == "ONCE":
                existing_once = conn.execute(
                    "SELECT 1 FROM CHORE_OCCURRENCES WHERE chore_id = ? LIMIT 1;",
                    (c_id,),
                ).fetchone()
                if existing_once is None:
                    occ_date = due_local or created_d.isoformat()
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO CHORE_OCCURRENCES (
                            id, chore_id, household_id, occurrence_date_local, status,
                            verification_status, reminder_count, created_at_utc
                        ) VALUES (?, ?, ?, ?, 'PENDING', 'UNVERIFIED', 0, ?);
                        """,
                        (f"occ-{c_id}-{occ_date}", c_id, DEFAULT_HOUSEHOLD_ID, occ_date, now_iso),
                    )
                continue

            if chore_matches_date(
                recurrence=rec,
                weekday_spec=wk,
                target_date=target_date,
                created_date=created_d,
                due_date_local=due_local,
                interval_days=interval_days,
                recurrence_days=rec_days,
            ):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO CHORE_OCCURRENCES (
                        id, chore_id, household_id, occurrence_date_local, status,
                        verification_status, reminder_count, created_at_utc
                    ) VALUES (?, ?, ?, ?, 'PENDING', 'UNVERIFIED', 0, ?);
                    """,
                    (
                        f"occ-{c_id}-{target_str}",
                        c_id,
                        DEFAULT_HOUSEHOLD_ID,
                        target_str,
                        now_iso,
                    ),
                )

    def ensure_chore_occurrences_for_date(
        self,
        *,
        target_date_local: date | None = None,
    ) -> date:
        """Ensure today's scheduled occurrences exist idempotently in CHORE_OCCURRENCES."""
        now_utc = self._utc_now_fn()
        now_iso = _utc_iso(now_utc)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                tz_name = self._get_household_timezone_conn(conn)
                target_date = target_date_local or to_household_local_date(now_utc, tz_name)
                self._ensure_chore_occurrences_conn(
                    conn,
                    target_date=target_date,
                    tz_name=tz_name,
                    now_iso=now_iso,
                )
                conn.commit()
                return target_date
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()

    def list_chores(
        self,
        *,
        target_date_local: date | None = None,
    ) -> list[HouseholdChoreRecord]:
        now_utc = self._utc_now_fn()
        # First inspect in read-only mode whether today's occurrences already exist.
        conn = self._open_conn(readonly=True)
        needs_generation = False
        try:
            tz_name = self._get_household_timezone_conn(conn)
            target_date = target_date_local or to_household_local_date(now_utc, tz_name)
            target_str = target_date.isoformat()
            chore_rows = conn.execute(
                """
                SELECT id, recurrence, weekday, due_date_local, created_at_utc,
                       recurrence_days, interval_days
                FROM HOUSEHOLD_CHORES
                WHERE household_id = ?;
                """,
                (DEFAULT_HOUSEHOLD_ID,),
            ).fetchall()
            if chore_rows:
                occ_rows = conn.execute(
                    """
                    SELECT chore_id, occurrence_date_local
                    FROM CHORE_OCCURRENCES
                    WHERE household_id = ?;
                    """,
                    (DEFAULT_HOUSEHOLD_ID,),
                ).fetchall()
                existing_pairs = {(str(r[0]), str(r[1])) for r in occ_rows}
                existing_once_ids = {str(r[0]) for r in occ_rows}
                for row in chore_rows:
                    c_id = str(row[0])
                    rec = str(row[1])
                    if rec == "ONCE":
                        if c_id not in existing_once_ids:
                            needs_generation = True
                            break
                        continue
                    created_d = to_household_local_date(str(row[4]), tz_name)
                    if chore_matches_date(
                        recurrence=rec,
                        weekday_spec=str(row[2]),
                        target_date=target_date,
                        created_date=created_d,
                        due_date_local=str(row[3]) if row[3] is not None else None,
                        interval_days=int(row[6]) if row[6] is not None else 1,
                        recurrence_days=str(row[5]) if row[5] is not None else None,
                    ) and (c_id, target_str) not in existing_pairs:
                        needs_generation = True
                        break
        finally:
            conn.close()

        if needs_generation:
            target_date = self.ensure_chore_occurrences_for_date(target_date_local=target_date)
            target_str = target_date.isoformat()

        conn = self._open_conn(readonly=True)
        try:
            tz_name = self._get_household_timezone_conn(conn)
            target_date = target_date_local or to_household_local_date(now_utc, tz_name)
            target_str = target_date.isoformat()
            rows = conn.execute(
                """
                SELECT id, household_id, title, assigned_member_id, assigned_member_name,
                       recurrence, weekday, age_appropriate_note, due_date_local,
                       max_reminders, created_at_utc, recurrence_days, interval_days,
                       description, priority, category, task_audience, source_type, source_reference
                FROM HOUSEHOLD_CHORES
                WHERE household_id = ?
                ORDER BY created_at_utc DESC;
                """,
                (DEFAULT_HOUSEHOLD_ID,),
            ).fetchall()
            occ_by_key: dict[tuple[str, str], tuple[Any, ...]] = {}
            once_occ_by_chore: dict[str, tuple[Any, ...]] = {}
            for occ in conn.execute(
                """
                SELECT id, chore_id, occurrence_date_local, status, verification_status,
                       reminder_count, completed_at_utc, completed_by
                FROM CHORE_OCCURRENCES
                WHERE household_id = ?
                ORDER BY occurrence_date_local DESC, created_at_utc DESC;
                """,
                (DEFAULT_HOUSEHOLD_ID,),
            ).fetchall():
                c_id = str(occ[1])
                d_str = str(occ[2])
                occ_by_key[(c_id, d_str)] = occ
                once_occ_by_chore.setdefault(c_id, occ)
        finally:
            conn.close()

        results: list[HouseholdChoreRecord] = []
        for r in rows:
            c_id = str(r[0])
            rec = str(r[5])
            wk = str(r[6])
            due_local = str(r[8]) if r[8] is not None else None
            created_iso = str(r[10])
            rec_days = str(r[11]) if r[11] is not None else None
            interval_days = int(r[12]) if r[12] is not None else 1
            created_d = to_household_local_date(created_iso, tz_name)
            scheduled_today = chore_matches_date(
                recurrence=rec,
                weekday_spec=wk,
                target_date=target_date,
                created_date=created_d,
                due_date_local=due_local,
                interval_days=interval_days,
                recurrence_days=rec_days,
            )
            occ_row = (
                once_occ_by_chore.get(c_id)
                if rec == "ONCE"
                else occ_by_key.get((c_id, target_str))
            )
            occ_date: str | None
            if occ_row is not None:
                occ_id = str(occ_row[0])
                occ_date = str(occ_row[2])
                occ_status: ChoreStatus = occ_row[3]
                occ_verif = VerificationStatus(str(occ_row[4])) if occ_row[4] is not None else None
                occ_rem = int(occ_row[5])
                occ_done_at = str(occ_row[6]) if occ_row[6] is not None else None
                occ_done_by = str(occ_row[7]) if occ_row[7] is not None else None
            else:
                occ_id = None
                occ_date = target_str if scheduled_today else None
                occ_status = "PENDING"
                occ_verif = None
                occ_rem = 0
                occ_done_at = None
                occ_done_by = None

            results.append(
                HouseholdChoreRecord(
                    id=c_id,
                    household_id=str(r[1]),
                    title=str(r[2]),
                    assigned_member_id=str(r[3]) if r[3] is not None else None,
                    assigned_member_name=str(r[4]),
                    recurrence=rec,  # type: ignore[arg-type]
                    weekday=wk,
                    age_appropriate_note=str(r[7]) if r[7] is not None else None,
                    due_date_local=due_local,
                    status=occ_status,
                    reminder_count=occ_rem,
                    max_reminders=int(r[9]),
                    completed_at_utc=occ_done_at,
                    completed_by=occ_done_by,
                    created_at_utc=created_iso,
                    occurrence_id=occ_id,
                    occurrence_date_local=occ_date,
                    verification_status=occ_verif,
                    scheduled_today=scheduled_today,
                    recurrence_days=rec_days,
                    interval_days=interval_days,
                    description=str(r[13]) if r[13] is not None else None,
                    priority=str(r[14]) if r[14] is not None else "NORMAL",
                    category=str(r[15]) if r[15] is not None else "HOUSEHOLD",
                    task_audience="KID" if r[16] == "KID" else "ADULT",
                    source_type=str(r[17]) if r[17] is not None else "MANUAL",
                    source_reference=str(r[18]) if r[18] is not None else None,
                )
            )
        results.sort(
            key=lambda item: (
                0 if item.status == "PENDING" else 1,
                0 if item.scheduled_today else 1,
            )
        )
        return results

    def list_chore_history(self, *, limit: int = 100) -> list[ChoreOccurrenceRecord]:
        """Return historical per-day chore occurrences preserving past verification records."""
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT o.id, o.chore_id, o.household_id, c.title, c.assigned_member_name,
                       c.recurrence, o.occurrence_date_local, o.status, o.verification_status,
                       o.completed_at_utc, o.completed_by, o.created_at_utc
                FROM CHORE_OCCURRENCES AS o
                JOIN HOUSEHOLD_CHORES AS c ON c.id = o.chore_id
                WHERE o.household_id = ?
                ORDER BY o.occurrence_date_local DESC,
                         COALESCE(o.completed_at_utc, o.created_at_utc) DESC
                LIMIT ?;
                """,
                (DEFAULT_HOUSEHOLD_ID, max(1, min(limit, 500))),
            ).fetchall()
        finally:
            conn.close()
        return [
            ChoreOccurrenceRecord(
                id=str(r[0]),
                chore_id=str(r[1]),
                household_id=str(r[2]),
                title=str(r[3]),
                assigned_member_name=str(r[4]),
                recurrence=r[5],
                occurrence_date_local=str(r[6]),
                status=r[7],
                verification_status=VerificationStatus(str(r[8])) if r[8] is not None else None,
                completed_at_utc=str(r[9]) if r[9] is not None else None,
                completed_by=str(r[10]) if r[10] is not None else None,
                created_at_utc=str(r[11]),
            )
            for r in rows
        ]

    def create_chore(
        self,
        *,
        title: str,
        assigned_member_name: str,
        assigned_member_id: str | None = None,
        recurrence: ChoreRecurrence = "ONCE",
        weekday: str = "UNSCHEDULED",
        age_appropriate_note: str | None = None,
        due_date_local: str | None = None,
        max_reminders: int = 3,
        recurrence_days: str | None = None,
        interval_days: int = 1,
        description: str | None = None,
        priority: str = "NORMAL",
        category: str = "HOUSEHOLD",
        task_audience: Literal["ADULT", "KID"] | None = None,
        source_type: str = "MANUAL",
        source_reference: str | None = None,
    ) -> HouseholdChoreRecord:
        chore_id = f"chore-{uuid4().hex[:10]}"
        now_utc = self._utc_now_fn()
        now_iso = _utc_iso(now_utc)
        bounded_reminders = max(1, min(int(max_reminders), 3))
        bounded_interval = max(1, int(interval_days))
        cleaned_days = recurrence_days.strip().upper() if recurrence_days else None
        cleaned_due = due_date_local.strip() if due_date_local else None
        clean_desc = description.strip() if description else None
        clean_cat = category.strip().upper() or "HOUSEHOLD"
        raw_prio = priority.strip().upper()
        clean_prio = (
            raw_prio if raw_prio in {"LOW", "NORMAL", "HIGH", "CRITICAL"} else "NORMAL"
        )
        resolved_audience: Literal["ADULT", "KID"]
        if task_audience is not None:
            resolved_audience = task_audience
        elif (
            clean_cat
            in {
                "HOMEWORK",
                "READING",
                "CLEANING_ROOM",
                "BRUSHING_TEETH",
                "EXERCISE",
                "BEDTIME_ROUTINE",
            }
            or "child" in assigned_member_name.lower()
        ):
            resolved_audience = "KID"
        else:
            resolved_audience = "ADULT"
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                tz_name = self._get_household_timezone_conn(conn)
                today_date = to_household_local_date(now_utc, tz_name)
                conn.execute(
                    """
                    INSERT INTO HOUSEHOLD_CHORES (
                        id, household_id, title, assigned_member_id, assigned_member_name,
                        recurrence, weekday, age_appropriate_note, due_date_local,
                        status, reminder_count, max_reminders, created_at_utc,
                        recurrence_days, interval_days,
                        description, priority, category, task_audience, source_type,
                        source_reference
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    );
                    """,
                    (
                        chore_id,
                        DEFAULT_HOUSEHOLD_ID,
                        title.strip(),
                        assigned_member_id,
                        assigned_member_name.strip(),
                        recurrence,
                        weekday.upper(),
                        age_appropriate_note.strip() if age_appropriate_note else None,
                        cleaned_due,
                        bounded_reminders,
                        now_iso,
                        cleaned_days,
                        bounded_interval,
                        clean_desc,
                        clean_prio,
                        clean_cat,
                        resolved_audience,
                        source_type,
                        source_reference,
                    ),
                )
                scheduled_today = chore_matches_date(
                    recurrence=recurrence,
                    weekday_spec=weekday.upper(),
                    target_date=today_date,
                    created_date=today_date,
                    due_date_local=cleaned_due,
                    interval_days=bounded_interval,
                    recurrence_days=cleaned_days,
                )
                occ_id: str | None = None
                occ_date_str: str | None = None
                if scheduled_today or recurrence == "ONCE":
                    occ_date_str = (
                        cleaned_due
                        if recurrence == "ONCE" and cleaned_due
                        else today_date.isoformat()
                    )
                    occ_id = f"occ-{chore_id}-{occ_date_str}"
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO CHORE_OCCURRENCES (
                            id, chore_id, household_id, occurrence_date_local, status,
                            verification_status, reminder_count, created_at_utc
                        ) VALUES (?, ?, ?, ?, 'PENDING', 'UNVERIFIED', 0, ?);
                        """,
                        (occ_id, chore_id, DEFAULT_HOUSEHOLD_ID, occ_date_str, now_iso),
                    )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        return HouseholdChoreRecord(
            id=chore_id,
            household_id=DEFAULT_HOUSEHOLD_ID,
            title=title.strip(),
            assigned_member_id=assigned_member_id,
            assigned_member_name=assigned_member_name.strip(),
            recurrence=recurrence,
            weekday=weekday.upper(),
            age_appropriate_note=age_appropriate_note.strip() if age_appropriate_note else None,
            due_date_local=cleaned_due,
            status="PENDING",
            reminder_count=0,
            max_reminders=bounded_reminders,
            completed_at_utc=None,
            completed_by=None,
            created_at_utc=now_iso,
            occurrence_id=occ_id,
            occurrence_date_local=occ_date_str,
            verification_status=VerificationStatus.UNVERIFIED if occ_id is not None else None,
            scheduled_today=scheduled_today,
            recurrence_days=cleaned_days,
            interval_days=bounded_interval,
            description=clean_desc,
            priority=clean_prio,
            category=clean_cat,
            task_audience=resolved_audience,
            source_type=source_type,
            source_reference=source_reference,
        )

    def update_chore(
        self,
        *,
        chore_id: str,
        title: str | None = None,
        description: str | None = None,
        due_date_local: str | None = None,
        priority: str | None = None,
        category: str | None = None,
        task_audience: Literal["ADULT", "KID"] | None = None,
        assigned_member_name: str | None = None,
        age_appropriate_note: str | None = None,
    ) -> HouseholdChoreRecord:
        now_utc = self._utc_now_fn()
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT title, description, due_date_local, priority, category,
                           task_audience, assigned_member_name, age_appropriate_note, recurrence
                    FROM HOUSEHOLD_CHORES WHERE id = ? AND household_id = ?;
                    """,
                    (chore_id, DEFAULT_HOUSEHOLD_ID),
                ).fetchone()
                if row is None:
                    raise PersistenceError("Chore not found.", error_code="CHORE_NOT_FOUND")
                next_title = title.strip() if title and title.strip() else str(row[0])
                next_desc = (
                    (description.strip() or None)
                    if description is not None
                    else (str(row[1]) if row[1] is not None else None)
                )
                next_due = (
                    (due_date_local.strip() or None)
                    if due_date_local is not None
                    else (str(row[2]) if row[2] is not None else None)
                )
                raw_prio = (priority or str(row[3] or "NORMAL")).strip().upper()
                next_prio = (
                    raw_prio if raw_prio in {"LOW", "NORMAL", "HIGH", "CRITICAL"} else "NORMAL"
                )
                next_cat = (
                    category.strip().upper()
                    if category and category.strip()
                    else str(row[4] or "HOUSEHOLD")
                )
                next_aud: Literal["ADULT", "KID"] = task_audience or (
                    "KID" if row[5] == "KID" else "ADULT"
                )
                next_assignee = (
                    assigned_member_name.strip()
                    if assigned_member_name and assigned_member_name.strip()
                    else str(row[6])
                )
                next_note = (
                    (age_appropriate_note.strip() or None)
                    if age_appropriate_note is not None
                    else (str(row[7]) if row[7] is not None else None)
                )
                conn.execute(
                    """
                    UPDATE HOUSEHOLD_CHORES
                    SET title = ?, description = ?, due_date_local = ?,
                        priority = ?, category = ?, task_audience = ?,
                        assigned_member_name = ?, age_appropriate_note = ?
                    WHERE id = ? AND household_id = ?;
                    """,
                    (
                        next_title,
                        next_desc,
                        next_due,
                        next_prio,
                        next_cat,
                        next_aud,
                        next_assignee,
                        next_note,
                        chore_id,
                        DEFAULT_HOUSEHOLD_ID,
                    ),
                )
                if str(row[8]) == "ONCE" and next_due is not None:
                    conn.execute(
                        """
                        UPDATE CHORE_OCCURRENCES
                        SET occurrence_date_local = ?
                        WHERE chore_id = ? AND household_id = ?;
                        """,
                        (next_due, chore_id, DEFAULT_HOUSEHOLD_ID),
                    )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        tz_name = self.ensure_default_household().timezone_name
        today_date = to_household_local_date(now_utc, tz_name)
        found = next(
            (c for c in self.list_chores(target_date_local=today_date) if c.id == chore_id),
            None,
        )
        assert found is not None
        return found

    def reopen_chore(
        self,
        *,
        chore_id: str,
        reopened_by: str,
        target_date_local: date | None = None,
    ) -> HouseholdChoreRecord:
        now_utc = self._utc_now_fn()
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                tz_name = self._get_household_timezone_conn(conn)
                target_date = target_date_local or to_household_local_date(now_utc, tz_name)
                row = conn.execute(
                    "SELECT recurrence FROM HOUSEHOLD_CHORES WHERE id = ? AND household_id = ?;",
                    (chore_id, DEFAULT_HOUSEHOLD_ID),
                ).fetchone()
                if row is None:
                    raise PersistenceError("Chore not found.", error_code="CHORE_NOT_FOUND")
                rec = str(row[0])
                if rec == "ONCE":
                    conn.execute(
                        """
                        UPDATE CHORE_OCCURRENCES
                        SET status = 'PENDING', verification_status = 'UNVERIFIED',
                            completed_at_utc = NULL, completed_by = NULL
                        WHERE chore_id = ? AND household_id = ?;
                        """,
                        (chore_id, DEFAULT_HOUSEHOLD_ID),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE CHORE_OCCURRENCES
                        SET status = 'PENDING', verification_status = 'UNVERIFIED',
                            completed_at_utc = NULL, completed_by = NULL
                        WHERE chore_id = ? AND occurrence_date_local = ?;
                        """,
                        (chore_id, target_date.isoformat()),
                    )
                conn.execute(
                    """
                    UPDATE HOUSEHOLD_CHORES
                    SET status = 'PENDING', completed_at_utc = NULL, completed_by = NULL
                    WHERE id = ? AND household_id = ?;
                    """,
                    (chore_id, DEFAULT_HOUSEHOLD_ID),
                )
                now_iso = _utc_iso(now_utc)
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, 'ADMIN_PARENT', '127.0.0.1', 'PLANNER_TASK_REOPENED',
                              ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        build_transition_idempotency_key(
                            reopened_by,
                            chore_id,
                            "PLANNER_TASK_REOPENED",
                            f"{now_iso}:{uuid4().hex}",
                        ),
                        now_iso,
                        reopened_by,
                        chore_id,
                        json.dumps({"status": "PENDING"}),
                    ),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        found = next(
            (c for c in self.list_chores(target_date_local=target_date) if c.id == chore_id),
            None,
        )
        assert found is not None
        return found

    def delete_chore(
        self,
        *,
        chore_id: str,
        actor_id: str,
        actor_role: Role,
        source_ip: str = "127.0.0.1",
    ) -> None:
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    "SELECT title, category FROM HOUSEHOLD_CHORES "
                    "WHERE id = ? AND household_id = ?;",
                    (chore_id, DEFAULT_HOUSEHOLD_ID),
                ).fetchone()
                if row is None:
                    raise PersistenceError("Chore not found.", error_code="CHORE_NOT_FOUND")
                conn.execute(
                    "DELETE FROM HOUSEHOLD_CHORES WHERE id = ? AND household_id = ?;",
                    (chore_id, DEFAULT_HOUSEHOLD_ID),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'PLANNER_TASK_DELETED', ?, ?, '{}', 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        build_transition_idempotency_key(
                            actor_id,
                            chore_id,
                            "PLANNER_TASK_DELETED",
                            f"{now_iso}:{uuid4().hex}",
                        ),
                        now_iso,
                        actor_id,
                        actor_role.value,
                        source_ip,
                        chore_id,
                        json.dumps({"title": str(row[0]), "category": str(row[1])}),
                    ),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()

    def complete_chore(
        self,
        *,
        chore_id: str,
        completed_by: str,
        verification_status: VerificationStatus = VerificationStatus.PARENT_VERIFIED,
        target_date_local: date | None = None,
    ) -> HouseholdChoreRecord:
        now_utc = self._utc_now_fn()
        now_iso = _utc_iso(now_utc)
        # Timer expiration (DURATION_ELAPSED) or UNVERIFIED must never mark a task completed.
        marks_completed = verification_status in (
            VerificationStatus.PARENT_VERIFIED,
            VerificationStatus.SENSOR_VERIFIED,
            VerificationStatus.CHILD_REPORTED,
        )
        next_status: ChoreStatus = "COMPLETED" if marks_completed else "PENDING"
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                tz_name = self._get_household_timezone_conn(conn)
                target_date = target_date_local or to_household_local_date(now_utc, tz_name)
                target_str = target_date.isoformat()
                chore_row = conn.execute(
                    """
                    SELECT recurrence, due_date_local, created_at_utc
                    FROM HOUSEHOLD_CHORES
                    WHERE id = ? AND household_id = ?;
                    """,
                    (chore_id, DEFAULT_HOUSEHOLD_ID),
                ).fetchone()
                if chore_row is None:
                    raise PersistenceError("Chore not found.", error_code="CHORE_NOT_FOUND")
                rec = str(chore_row[0])
                due_local = str(chore_row[1]) if chore_row[1] is not None else None
                created_d = to_household_local_date(str(chore_row[2]), tz_name)

                if rec == "ONCE":
                    existing_once = conn.execute(
                        "SELECT occurrence_date_local FROM CHORE_OCCURRENCES "
                        "WHERE chore_id = ? LIMIT 1;",
                        (chore_id,),
                    ).fetchone()
                    occ_date = (
                        str(existing_once[0])
                        if existing_once is not None
                        else (due_local or created_d.isoformat())
                    )
                else:
                    occ_date = target_str

                conn.execute(
                    """
                    INSERT OR IGNORE INTO CHORE_OCCURRENCES (
                        id, chore_id, household_id, occurrence_date_local, status,
                        verification_status, reminder_count, created_at_utc
                    ) VALUES (?, ?, ?, ?, 'PENDING', 'UNVERIFIED', 0, ?);
                    """,
                    (
                        f"occ-{chore_id}-{occ_date}",
                        chore_id,
                        DEFAULT_HOUSEHOLD_ID,
                        occ_date,
                        now_iso,
                    ),
                )
                conn.execute(
                    """
                    UPDATE CHORE_OCCURRENCES
                    SET status = ?,
                        verification_status = ?,
                        completed_at_utc = ?,
                        completed_by = ?
                    WHERE chore_id = ? AND occurrence_date_local = ?;
                    """,
                    (
                        next_status,
                        verification_status.value,
                        now_iso if marks_completed else None,
                        completed_by if marks_completed else None,
                        chore_id,
                        occ_date,
                    ),
                )
                if rec == "ONCE":
                    conn.execute(
                        """
                        UPDATE HOUSEHOLD_CHORES
                        SET status = ?, completed_at_utc = ?, completed_by = ?
                        WHERE id = ? AND household_id = ?;
                        """,
                        (
                            next_status,
                            now_iso if marks_completed else None,
                            completed_by if marks_completed else None,
                            chore_id,
                            DEFAULT_HOUSEHOLD_ID,
                        ),
                    )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        found = next(
            (c for c in self.list_chores(target_date_local=target_date) if c.id == chore_id),
            None,
        )
        assert found is not None
        return found

    def list_resources(self) -> list[HouseholdResourceRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, household_id, name, category, quantity, unit,
                       low_stock_threshold, expires_on_local, is_recurring,
                       in_shopping_list, updated_at_utc
                FROM HOUSEHOLD_RESOURCES
                WHERE household_id = ?
                ORDER BY in_shopping_list DESC, (quantity <= low_stock_threshold) DESC, name ASC;
                """,
                (DEFAULT_HOUSEHOLD_ID,),
            ).fetchall()
        finally:
            conn.close()
        return [
            HouseholdResourceRecord(
                id=str(r[0]),
                household_id=str(r[1]),
                name=str(r[2]),
                category=r[3],
                quantity=int(r[4]),
                unit=str(r[5]),
                low_stock_threshold=int(r[6]),
                expires_on_local=str(r[7]) if r[7] is not None else None,
                is_recurring=bool(int(r[8])),
                in_shopping_list=bool(int(r[9])),
                low_stock=int(r[4]) <= int(r[6]),
                updated_at_utc=str(r[10]),
            )
            for r in rows
        ]

    def upsert_resource(
        self,
        *,
        resource_id: str | None = None,
        name: str,
        category: ResourceCategory = "GROCERY",
        quantity: int = 1,
        unit: str = "item",
        low_stock_threshold: int = 1,
        expires_on_local: str | None = None,
        is_recurring: bool = False,
        in_shopping_list: bool = False,
    ) -> HouseholdResourceRecord:
        rid = resource_id or f"res-{uuid4().hex[:10]}"
        now_iso = _utc_iso()
        qty = max(0, int(quantity))
        threshold = max(0, int(low_stock_threshold))
        auto_shop = in_shopping_list or (qty <= threshold)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO HOUSEHOLD_RESOURCES (
                        id, household_id, name, category, quantity, unit,
                        low_stock_threshold, expires_on_local, is_recurring,
                        in_shopping_list, updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        category = excluded.category,
                        quantity = excluded.quantity,
                        unit = excluded.unit,
                        low_stock_threshold = excluded.low_stock_threshold,
                        expires_on_local = excluded.expires_on_local,
                        is_recurring = excluded.is_recurring,
                        in_shopping_list = excluded.in_shopping_list,
                        updated_at_utc = excluded.updated_at_utc;
                    """,
                    (
                        rid,
                        DEFAULT_HOUSEHOLD_ID,
                        name.strip(),
                        category,
                        qty,
                        unit.strip() or "item",
                        threshold,
                        expires_on_local.strip() if expires_on_local else None,
                        1 if is_recurring else 0,
                        1 if auto_shop else 0,
                        now_iso,
                    ),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        return HouseholdResourceRecord(
            id=rid,
            household_id=DEFAULT_HOUSEHOLD_ID,
            name=name.strip(),
            category=category,
            quantity=qty,
            unit=unit.strip() or "item",
            low_stock_threshold=threshold,
            expires_on_local=expires_on_local.strip() if expires_on_local else None,
            is_recurring=is_recurring,
            in_shopping_list=auto_shop,
            low_stock=qty <= threshold,
            updated_at_utc=now_iso,
        )

    def adjust_resource_quantity(self, *, resource_id: str, delta: int) -> HouseholdResourceRecord:
        now_iso = _utc_iso()
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT quantity, low_stock_threshold, is_recurring
                    FROM HOUSEHOLD_RESOURCES WHERE id = ? AND household_id = ?;
                    """,
                    (resource_id, DEFAULT_HOUSEHOLD_ID),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        "Resource item not found.", error_code="RESOURCE_NOT_FOUND"
                    )
                next_qty = max(0, int(row[0]) + int(delta))
                threshold = int(row[1])
                in_shop = 1 if next_qty <= threshold else 0
                conn.execute(
                    """
                    UPDATE HOUSEHOLD_RESOURCES
                    SET quantity = ?, in_shopping_list = ?, updated_at_utc = ?
                    WHERE id = ? AND household_id = ?;
                    """,
                    (next_qty, in_shop, now_iso, resource_id, DEFAULT_HOUSEHOLD_ID),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        found = next((r for r in self.list_resources() if r.id == resource_id), None)
        assert found is not None
        return found

    def delete_resource(self, *, resource_id: str) -> None:
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    "DELETE FROM HOUSEHOLD_RESOURCES WHERE id = ? AND household_id = ?;",
                    (resource_id, DEFAULT_HOUSEHOLD_ID),
                )
                if cur.rowcount == 0:
                    raise PersistenceError(
                        "Resource item not found.", error_code="RESOURCE_NOT_FOUND"
                    )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()

    def list_memories(
        self, *, caller_role: Role, query: str | None = None
    ) -> list[HouseholdMemoryRecord]:
        include_private = _is_adult_privilege(caller_role)
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, household_id, owner_account_id, category, title,
                       content, visibility_scope, active, created_at_utc, updated_at_utc
                FROM HOUSEHOLD_MEMORY
                WHERE household_id = ? AND active = 1
                ORDER BY updated_at_utc DESC;
                """,
                (DEFAULT_HOUSEHOLD_ID,),
            ).fetchall()
        finally:
            conn.close()
        q_lower = (query or "").strip().lower()
        out: list[HouseholdMemoryRecord] = []
        for r in rows:
            scope: VisibilityScope = r[6]
            if scope == "PARENT_PRIVATE" and not include_private:
                continue
            title = str(r[4])
            content = str(r[5])
            if q_lower and q_lower not in title.lower() and q_lower not in content.lower():
                continue
            out.append(
                HouseholdMemoryRecord(
                    id=str(r[0]),
                    household_id=str(r[1]),
                    owner_account_id=str(r[2]),
                    category=r[3],
                    title=title,
                    content=content,
                    visibility_scope=scope,
                    active=bool(int(r[7])),
                    created_at_utc=str(r[8]),
                    updated_at_utc=str(r[9]),
                )
            )
        return out

    def upsert_memory(
        self,
        *,
        memory_id: str | None = None,
        owner_account_id: str,
        category: MemoryCategory,
        title: str,
        content: str,
        visibility_scope: VisibilityScope = "HOUSEHOLD_SHARED",
    ) -> HouseholdMemoryRecord:
        mid = memory_id or f"mem-{uuid4().hex[:10]}"
        now_iso = _utc_iso()
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO HOUSEHOLD_MEMORY (
                        id, household_id, owner_account_id, category, title,
                        content, visibility_scope, active, created_at_utc, updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        category = excluded.category,
                        title = excluded.title,
                        content = excluded.content,
                        visibility_scope = excluded.visibility_scope,
                        updated_at_utc = excluded.updated_at_utc;
                    """,
                    (
                        mid,
                        DEFAULT_HOUSEHOLD_ID,
                        owner_account_id,
                        category,
                        title.strip(),
                        content.strip(),
                        visibility_scope,
                        now_iso,
                        now_iso,
                    ),
                )
                row = conn.execute(
                    """
                    SELECT id, household_id, owner_account_id, category, title,
                           content, visibility_scope, active, created_at_utc, updated_at_utc
                    FROM HOUSEHOLD_MEMORY WHERE id = ?;
                    """,
                    (mid,),
                ).fetchone()
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        assert row is not None
        return HouseholdMemoryRecord(
            id=str(row[0]),
            household_id=str(row[1]),
            owner_account_id=str(row[2]),
            category=row[3],
            title=str(row[4]),
            content=str(row[5]),
            visibility_scope=row[6],
            active=bool(int(row[7])),
            created_at_utc=str(row[8]),
            updated_at_utc=str(row[9]),
        )

    def delete_memory(self, *, memory_id: str) -> None:
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    "UPDATE HOUSEHOLD_MEMORY SET active = 0 WHERE id = ? AND household_id = ?;",
                    (memory_id, DEFAULT_HOUSEHOLD_ID),
                )
                if cur.rowcount == 0:
                    raise PersistenceError("Memory entry not found.", error_code="MEMORY_NOT_FOUND")
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()

    def list_maintenance_reminders(self) -> list[MaintenanceReminderRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, household_id, title, area, interval_days,
                       next_due_local, status, last_completed_utc
                FROM MAINTENANCE_REMINDERS
                WHERE household_id = ?
                ORDER BY status ASC, next_due_local ASC;
                """,
                (DEFAULT_HOUSEHOLD_ID,),
            ).fetchall()
        finally:
            conn.close()
        return [
            MaintenanceReminderRecord(
                id=str(r[0]),
                household_id=str(r[1]),
                title=str(r[2]),
                area=str(r[3]),
                interval_days=int(r[4]),
                next_due_local=str(r[5]),
                status=r[6],
                last_completed_utc=str(r[7]) if r[7] is not None else None,
            )
            for r in rows
        ]

    def create_maintenance_reminder(
        self,
        *,
        title: str,
        area: str,
        interval_days: int = 90,
        next_due_local: str,
    ) -> MaintenanceReminderRecord:
        mid = f"maint-{uuid4().hex[:10]}"
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO MAINTENANCE_REMINDERS (
                        id, household_id, title, area, interval_days, next_due_local, status
                    ) VALUES (?, ?, ?, ?, ?, ?, 'PENDING');
                    """,
                    (
                        mid,
                        DEFAULT_HOUSEHOLD_ID,
                        title.strip(),
                        area.strip(),
                        max(1, int(interval_days)),
                        next_due_local.strip(),
                    ),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        return MaintenanceReminderRecord(
            id=mid,
            household_id=DEFAULT_HOUSEHOLD_ID,
            title=title.strip(),
            area=area.strip(),
            interval_days=max(1, int(interval_days)),
            next_due_local=next_due_local.strip(),
            status="PENDING",
            last_completed_utc=None,
        )

    def complete_maintenance_reminder(self, *, maintenance_id: str) -> MaintenanceReminderRecord:
        now_iso = _utc_iso()
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    """
                    UPDATE MAINTENANCE_REMINDERS
                    SET status = 'COMPLETED', last_completed_utc = ?
                    WHERE id = ? AND household_id = ?;
                    """,
                    (now_iso, maintenance_id, DEFAULT_HOUSEHOLD_ID),
                )
                if cur.rowcount == 0:
                    raise PersistenceError(
                        "Maintenance reminder not found.", error_code="MAINTENANCE_NOT_FOUND"
                    )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        found = next((m for m in self.list_maintenance_reminders() if m.id == maintenance_id), None)
        assert found is not None
        return found
