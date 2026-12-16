"""Encrypted SQLCipher repository for Family, Chores, Resources, Memory, & Maintenance."""

from __future__ import annotations

import json
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from homeguard.domain.enums import Role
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
ChoreRecurrence = Literal["ONCE", "DAILY", "WEEKDAYS", "WEEKLY"]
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
    ) -> None:
        self._db_path = db_path
        self._key_provider = key_provider
        self._writer_coordinator = writer_coordinator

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
        now_iso = _utc_iso()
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
                        timezone_name.strip(),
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
        now_iso = _utc_iso()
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
        now_iso = _utc_iso()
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
                       category, member_id, visibility_scope, created_at_utc
                FROM IMPORTANT_DATES
                WHERE household_id = ?
                ORDER BY date_mm_dd ASC;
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
    ) -> ImportantDateRecord:
        item_id = f"date-{uuid4().hex[:10]}"
        now_iso = _utc_iso()
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO IMPORTANT_DATES (
                        id, household_id, title, date_mm_dd, full_date_local,
                        category, member_id, visibility_scope, created_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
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
        )

    def list_chores(self) -> list[HouseholdChoreRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, household_id, title, assigned_member_id, assigned_member_name,
                       recurrence, weekday, age_appropriate_note, due_date_local,
                       status, reminder_count, max_reminders, completed_at_utc,
                       completed_by, created_at_utc
                FROM HOUSEHOLD_CHORES
                WHERE household_id = ?
                ORDER BY CASE WHEN status = 'PENDING' THEN 0 ELSE 1 END, created_at_utc DESC;
                """,
                (DEFAULT_HOUSEHOLD_ID,),
            ).fetchall()
        finally:
            conn.close()
        return [
            HouseholdChoreRecord(
                id=str(r[0]),
                household_id=str(r[1]),
                title=str(r[2]),
                assigned_member_id=str(r[3]) if r[3] is not None else None,
                assigned_member_name=str(r[4]),
                recurrence=r[5],
                weekday=str(r[6]),
                age_appropriate_note=str(r[7]) if r[7] is not None else None,
                due_date_local=str(r[8]) if r[8] is not None else None,
                status=r[9],
                reminder_count=int(r[10]),
                max_reminders=int(r[11]),
                completed_at_utc=str(r[12]) if r[12] is not None else None,
                completed_by=str(r[13]) if r[13] is not None else None,
                created_at_utc=str(r[14]),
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
    ) -> HouseholdChoreRecord:
        chore_id = f"chore-{uuid4().hex[:10]}"
        now_iso = _utc_iso()
        bounded_reminders = max(1, min(int(max_reminders), 3))
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO HOUSEHOLD_CHORES (
                        id, household_id, title, assigned_member_id, assigned_member_name,
                        recurrence, weekday, age_appropriate_note, due_date_local,
                        status, reminder_count, max_reminders, created_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, ?);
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
                        due_date_local.strip() if due_date_local else None,
                        bounded_reminders,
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
        return HouseholdChoreRecord(
            id=chore_id,
            household_id=DEFAULT_HOUSEHOLD_ID,
            title=title.strip(),
            assigned_member_id=assigned_member_id,
            assigned_member_name=assigned_member_name.strip(),
            recurrence=recurrence,
            weekday=weekday.upper(),
            age_appropriate_note=age_appropriate_note.strip() if age_appropriate_note else None,
            due_date_local=due_date_local.strip() if due_date_local else None,
            status="PENDING",
            reminder_count=0,
            max_reminders=bounded_reminders,
            completed_at_utc=None,
            completed_by=None,
            created_at_utc=now_iso,
        )

    def complete_chore(self, *, chore_id: str, completed_by: str) -> HouseholdChoreRecord:
        now_iso = _utc_iso()
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    """
                    UPDATE HOUSEHOLD_CHORES
                    SET status = 'COMPLETED', completed_at_utc = ?, completed_by = ?
                    WHERE id = ? AND household_id = ?;
                    """,
                    (now_iso, completed_by, chore_id, DEFAULT_HOUSEHOLD_ID),
                )
                if cur.rowcount == 0:
                    raise PersistenceError("Chore not found.", error_code="CHORE_NOT_FOUND")
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        found = next((c for c in self.list_chores() if c.id == chore_id), None)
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
