"""Encrypted SQLCipher repository for PARENT_ACCOUNTS and append-only AUDIT_LOGS."""

from __future__ import annotations

import json
import logging
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import Role
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    SqlCipherConnection,
    open_encrypted_connection,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.keys import KeyProvider
from homeguard.persistence.session_repository import build_transition_idempotency_key

logger = logging.getLogger(__name__)


def _classify_sqlcipher_write_error(
    exc: Exception,
    *,
    operation: str,
    correlation_id: str,
) -> PersistenceError:
    """Map raw SQLCipher exceptions to deterministic PersistenceError codes without PII."""
    exc_name = type(exc).__name__
    msg_lower = str(exc).lower()
    if (
        exc_name == "IntegrityError"
        or "constraint failed" in msg_lower
        or "unique constraint" in msg_lower
    ):
        error_code = "DB_CONSTRAINT_VIOLATION"
        log_diagnostic(
            logger,
            logging.WARNING,
            "security_audit",
            fields={
                "correlation_id": correlation_id,
                "error_code": error_code,
                "outcome": "rejected",
            },
        )
        return PersistenceError(
            f"{operation} violated a database constraint ({correlation_id}).",
            error_code=error_code,
        )
    if "locked" in msg_lower or "busy" in msg_lower:
        error_code = "DB_LOCKED"
        log_diagnostic(
            logger,
            logging.WARNING,
            "security_audit",
            fields={
                "correlation_id": correlation_id,
                "error_code": error_code,
                "outcome": "failed",
            },
        )
        return PersistenceError(
            f"{operation} blocked: encrypted storage temporarily busy ({correlation_id}).",
            error_code=error_code,
        )
    error_code = "DB_WRITE_FAILED"
    log_diagnostic(
        logger,
        logging.ERROR,
        "security_audit",
        fields={
            "correlation_id": correlation_id,
            "error_code": error_code,
            "outcome": "failed",
        },
    )
    return PersistenceError(
        f"{operation} failed during encrypted write ({correlation_id}).",
        error_code=error_code,
    )


@dataclass(frozen=True, slots=True)
class ParentAccountRecord:
    """Persisted row from PARENT_ACCOUNTS."""

    id: str
    username: str
    argon2_hash: str
    totp_secret_enc: str | None
    role: Role
    active: bool
    created_at_utc: str
    totp_required: bool = False


@dataclass(frozen=True, slots=True)
class AuditLogRecord:
    """Persisted immutable row from AUDIT_LOGS."""

    event_id: str
    transition_idempotency_key: str | None
    timestamp_utc: str
    actor_id: str
    actor_role: str
    source_ip: str
    action: str
    target_id: str
    before_state_json: str
    after_state_json: str
    outcome: str


class AuthRepository:
    """SQLCipher-backed repository for parent/caregiver accounts and audit logs."""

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
        dek = self._key_provider.get_primary_dek()
        return open_encrypted_connection(self._db_path, dek, readonly=readonly)

    def create_account(
        self,
        *,
        username: str,
        argon2_hash: str,
        role: Role,
        totp_secret_enc: str | None = None,
        totp_required: bool = False,
        actor_id: str = "system",
        actor_role: Role | Literal["ADMIN_PARENT", "CAREGIVER", "SYSTEM"] = "SYSTEM",
        source_ip: str = "127.0.0.1",
        account_id: str | None = None,
    ) -> ParentAccountRecord:
        """Create a PARENT_ACCOUNTS row and append an immutable AUDIT_LOGS entry."""
        clean_user = username.strip()
        if not clean_user:
            raise ValueError("username must be non-empty")
        actor_role_str = actor_role.value if isinstance(actor_role, Role) else actor_role
        now_iso = datetime.now(tz=UTC).isoformat()
        resolved_id = account_id or f"usr-{uuid4()}"
        idem_key = build_transition_idempotency_key(
            resolved_id,
            None,
            "ACCOUNT_CREATED",
            clean_user,
        )

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            correlation_id = f"corr-{uuid4().hex[:12]}"
            try:
                conn.execute("BEGIN IMMEDIATE;")
                existing = conn.execute(
                    "SELECT id, active FROM PARENT_ACCOUNTS WHERE lower(username) = lower(?);",
                    (clean_user,),
                ).fetchone()
                if existing is not None:
                    is_active = bool(int(existing[1]))
                    if is_active:
                        raise PersistenceError(
                            "An active household account with this username already exists.",
                            error_code="ACCOUNT_USERNAME_EXISTS",
                        )
                    raise PersistenceError(
                        "This username belongs to a previously removed household account "
                        "and cannot be reused to preserve audit history. "
                        "Please choose a different username.",
                        error_code="ACCOUNT_USERNAME_RETIRED",
                    )
                conn.execute(
                    """
                    INSERT INTO PARENT_ACCOUNTS (
                        id, username, argon2_hash, totp_secret_enc, totp_required,
                        role, active, created_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, 1, ?);
                    """,
                    (
                        resolved_id,
                        clean_user,
                        argon2_hash,
                        totp_secret_enc,
                        1 if totp_required else 0,
                        role.value,
                        now_iso,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'ACCOUNT_CREATED', ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        actor_id,
                        actor_role_str,
                        source_ip,
                        resolved_id,
                        json.dumps(
                            {
                                "role": role.value,
                                "totp_enabled": totp_secret_enc is not None,
                                "totp_required": totp_required,
                            }
                        ),
                    ),
                )
                conn.commit()
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise _classify_sqlcipher_write_error(
                    exc,
                    operation="Account creation",
                    correlation_id=correlation_id,
                ) from exc
            finally:
                conn.close()

        return ParentAccountRecord(
            id=resolved_id,
            username=clean_user,
            argon2_hash=argon2_hash,
            totp_secret_enc=totp_secret_enc,
            role=role,
            active=True,
            created_at_utc=now_iso,
            totp_required=totp_required,
        )

    def ensure_dev_bootstrap_admin(
        self,
        *,
        username: str,
        argon2_hash: str,
    ) -> ParentAccountRecord | None:
        """Seed initial dev/test admin account ONLY if PARENT_ACCOUNTS is empty."""
        existing = self.list_accounts()
        if existing:
            return None
        return self.create_account(
            username=username,
            argon2_hash=argon2_hash,
            role=Role.ADMIN_PARENT,
            actor_id="dev-bootstrap",
            actor_role="SYSTEM",
        )

    def get_account_by_username(self, username: str) -> ParentAccountRecord | None:
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT id, username, argon2_hash, totp_secret_enc, role, active,
                       created_at_utc, totp_required
                FROM PARENT_ACCOUNTS
                WHERE username = ?;
                """,
                (username.strip(),),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return ParentAccountRecord(
            id=str(row[0]),
            username=str(row[1]),
            argon2_hash=str(row[2]),
            totp_secret_enc=str(row[3]) if row[3] is not None else None,
            role=Role(str(row[4])),
            active=bool(int(row[5])),
            created_at_utc=str(row[6]),
            totp_required=bool(int(row[7])),
        )

    def get_account_by_id(self, account_id: str) -> ParentAccountRecord | None:
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT id, username, argon2_hash, totp_secret_enc, role, active,
                       created_at_utc, totp_required
                FROM PARENT_ACCOUNTS
                WHERE id = ?;
                """,
                (account_id,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return ParentAccountRecord(
            id=str(row[0]),
            username=str(row[1]),
            argon2_hash=str(row[2]),
            totp_secret_enc=str(row[3]) if row[3] is not None else None,
            role=Role(str(row[4])),
            active=bool(int(row[5])),
            created_at_utc=str(row[6]),
            totp_required=bool(int(row[7])),
        )

    def list_accounts(self, *, include_inactive: bool = True) -> list[ParentAccountRecord]:
        conn = self._open_conn(readonly=True)
        try:
            where_clause = "" if include_inactive else "WHERE active = 1"
            rows = conn.execute(
                f"""
                SELECT id, username, argon2_hash, totp_secret_enc, role, active,
                       created_at_utc, totp_required
                FROM PARENT_ACCOUNTS
                {where_clause}
                ORDER BY created_at_utc ASC, rowid ASC;
                """
            ).fetchall()
        finally:
            conn.close()
        return [
            ParentAccountRecord(
                id=str(row[0]),
                username=str(row[1]),
                argon2_hash=str(row[2]),
                totp_secret_enc=str(row[3]) if row[3] is not None else None,
                role=Role(str(row[4])),
                active=bool(int(row[5])),
                created_at_utc=str(row[6]),
                totp_required=bool(int(row[7])),
            )
            for row in rows
        ]

    def deactivate_account(
        self,
        *,
        target_account_id: str,
        actor_id: str,
        actor_role: Role | Literal["ADMIN_PARENT", "CAREGIVER", "SYSTEM"],
        source_ip: str = "127.0.0.1",
    ) -> tuple[ParentAccountRecord, bool]:
        """Soft-deactivate a household member, clear TOTP state, and record audit trail."""
        clean_target_id = target_account_id.strip()
        if not clean_target_id:
            raise PersistenceError(
                "Household account not found.",
                error_code="ACCOUNT_NOT_FOUND",
            )
        actor_role_str = actor_role.value if isinstance(actor_role, Role) else actor_role
        now_iso = datetime.now(tz=UTC).isoformat()

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                actor_row = conn.execute(
                    "SELECT id, role, active FROM PARENT_ACCOUNTS WHERE id = ?;",
                    (actor_id,),
                ).fetchone()
                if (
                    actor_row is None
                    or int(actor_row[2]) != 1
                    or str(actor_row[1]) != Role.ADMIN_PARENT.value
                ):
                    raise PersistenceError(
                        "Only an active administrator parent can remove household members.",
                        error_code="ACTOR_UNAUTHORIZED",
                    )

                row = conn.execute(
                    """
                    SELECT id, username, argon2_hash, totp_secret_enc, role, active,
                           created_at_utc, totp_required
                    FROM PARENT_ACCOUNTS
                    WHERE id = ?;
                    """,
                    (clean_target_id,),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        "Household account not found.",
                        error_code="ACCOUNT_NOT_FOUND",
                    )

                resolved_id = str(row[0])
                target_role = Role(str(row[4]))
                was_active = bool(int(row[5]))
                had_totp = row[3] is not None
                had_totp_required = bool(int(row[7]))

                if resolved_id == actor_id:
                    raise PersistenceError(
                        "Cannot remove your own administrator account.",
                        error_code="SELF_REMOVAL_FORBIDDEN",
                    )

                if target_role == Role.ADMIN_PARENT and was_active:
                    admin_count_row = conn.execute(
                        "SELECT COUNT(*) FROM PARENT_ACCOUNTS "
                        "WHERE role = 'ADMIN_PARENT' AND active = 1;"
                    ).fetchone()
                    active_admins = int(admin_count_row[0]) if admin_count_row is not None else 0
                    if active_admins <= 1:
                        raise PersistenceError(
                            "Cannot remove the last active administrator account.",
                            error_code="LAST_ADMIN_PROTECTED",
                        )

                if was_active:
                    conn.execute(
                        """
                        UPDATE PARENT_ACCOUNTS
                        SET active = 0, totp_secret_enc = NULL, totp_required = 0
                        WHERE id = ?;
                        """,
                        (resolved_id,),
                    )

                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, NULL, ?, ?, ?, ?, 'HOUSEHOLD_MEMBER_REMOVED', ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        actor_id,
                        actor_role_str,
                        source_ip,
                        resolved_id,
                        json.dumps(
                            {
                                "role": target_role.value,
                                "active": was_active,
                                "totp_enabled": had_totp,
                                "totp_required": had_totp_required,
                            },
                            sort_keys=True,
                        ),
                        json.dumps(
                            {
                                "role": target_role.value,
                                "active": False,
                                "totp_enabled": False,
                                "totp_required": False,
                                "already_removed": not was_active,
                            },
                            sort_keys=True,
                        ),
                    ),
                )
                conn.commit()
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise _classify_sqlcipher_write_error(
                    exc,
                    operation="Account removal",
                    correlation_id=f"corr-{uuid4().hex[:12]}",
                ) from exc
            finally:
                conn.close()

        return (
            ParentAccountRecord(
                id=resolved_id,
                username=str(row[1]),
                argon2_hash=str(row[2]),
                totp_secret_enc=None,
                role=target_role,
                active=False,
                created_at_utc=str(row[6]),
                totp_required=False,
            ),
            not was_active,
        )

    def set_totp_secret(
        self,
        *,
        account_id: str,
        totp_secret_enc: str | None,
        actor_id: str,
        actor_role: Role | Literal["ADMIN_PARENT", "CAREGIVER", "SYSTEM"] = "ADMIN_PARENT",
        source_ip: str = "127.0.0.1",
    ) -> None:
        now_iso = datetime.now(tz=UTC).isoformat()
        actor_role_str = actor_role.value if isinstance(actor_role, Role) else actor_role
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    "UPDATE PARENT_ACCOUNTS SET totp_secret_enc = ? WHERE id = ?;",
                    (totp_secret_enc, account_id),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, NULL, ?, ?, ?, ?, 'TOTP_UPDATED', ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        actor_id,
                        actor_role_str,
                        source_ip,
                        account_id,
                        json.dumps({"totp_enabled": totp_secret_enc is not None}),
                    ),
                )
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to update TOTP configuration: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

    def reset_dev_password(
        self,
        *,
        username: str,
        new_argon2_hash: str,
        actor_id: str = "cli-dev-password-reset",
        actor_role: Role | Literal["ADMIN_PARENT", "CAREGIVER", "SYSTEM"] = "SYSTEM",
        source_ip: str = "127.0.0.1",
    ) -> ParentAccountRecord:
        """Update only argon2_hash for an existing account and append an immutable audit row."""
        clean_user = username.strip()
        if not clean_user:
            raise ValueError("username must be non-empty")
        if not new_argon2_hash.strip():
            raise ValueError("new_argon2_hash must be non-empty")
        actor_role_str = actor_role.value if isinstance(actor_role, Role) else actor_role
        now_iso = datetime.now(tz=UTC).isoformat()

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, username, argon2_hash, totp_secret_enc, role, active,
                           created_at_utc, totp_required
                    FROM PARENT_ACCOUNTS
                    WHERE username = ?;
                    """,
                    (clean_user,),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        f"Account not found: {clean_user!r}",
                        error_code="ACCOUNT_NOT_FOUND",
                    )

                account_id = str(row[0])
                conn.execute(
                    "UPDATE PARENT_ACCOUNTS SET argon2_hash = ? WHERE id = ?;",
                    (new_argon2_hash, account_id),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, NULL, ?, ?, ?, ?, 'DEV_PASSWORD_RESET', ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        actor_id,
                        actor_role_str,
                        source_ip,
                        account_id,
                        json.dumps(
                            {"password_updated": True, "username": clean_user},
                            sort_keys=True,
                        ),
                    ),
                )
                conn.commit()
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to reset account password: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

        return ParentAccountRecord(
            id=str(row[0]),
            username=str(row[1]),
            argon2_hash=new_argon2_hash,
            totp_secret_enc=str(row[3]) if row[3] is not None else None,
            role=Role(str(row[4])),
            active=bool(int(row[5])),
            created_at_utc=str(row[6]),
            totp_required=bool(int(row[7])),
        )

    def disable_dev_totp(
        self,
        *,
        username: str,
        actor_id: str = "cli-dev-totp-disable",
        actor_role: Role | Literal["ADMIN_PARENT", "CAREGIVER", "SYSTEM"] = "SYSTEM",
        source_ip: str = "127.0.0.1",
    ) -> ParentAccountRecord:
        """Clear totp_secret_enc for an existing account and append DEV_TOTP_DISABLED audit row."""
        clean_user = username.strip()
        if not clean_user:
            raise ValueError("username must be non-empty")
        actor_role_str = actor_role.value if isinstance(actor_role, Role) else actor_role
        now_iso = datetime.now(tz=UTC).isoformat()

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, username, argon2_hash, totp_secret_enc, role, active,
                           created_at_utc, totp_required
                    FROM PARENT_ACCOUNTS
                    WHERE username = ?;
                    """,
                    (clean_user,),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        f"Account not found: {clean_user!r}",
                        error_code="ACCOUNT_NOT_FOUND",
                    )

                account_id = str(row[0])
                had_totp = row[3] is not None
                conn.execute(
                    "UPDATE PARENT_ACCOUNTS SET totp_secret_enc = NULL WHERE id = ?;",
                    (account_id,),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, NULL, ?, ?, ?, ?, 'DEV_TOTP_DISABLED', ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        actor_id,
                        actor_role_str,
                        source_ip,
                        account_id,
                        json.dumps({"totp_enabled": had_totp}, sort_keys=True),
                        json.dumps({"totp_enabled": False, "username": clean_user}, sort_keys=True),
                    ),
                )
                conn.commit()
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to disable TOTP on account: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

        return ParentAccountRecord(
            id=str(row[0]),
            username=str(row[1]),
            argon2_hash=str(row[2]),
            totp_secret_enc=None,
            role=Role(str(row[4])),
            active=bool(int(row[5])),
            created_at_utc=str(row[6]),
            totp_required=bool(int(row[7])),
        )

    def append_audit_log(
        self,
        *,
        actor_id: str,
        actor_role: Role | Literal["ADMIN_PARENT", "CAREGIVER", "SYSTEM"],
        source_ip: str,
        action: str,
        target_id: str,
        before_state: dict[str, object],
        after_state: dict[str, object],
        outcome: str = "OK",
        transition_idempotency_key: str | None = None,
    ) -> str:
        event_id = f"evt-{uuid4()}"
        now_iso = datetime.now(tz=UTC).isoformat()
        actor_role_str = actor_role.value if isinstance(actor_role, Role) else actor_role
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        event_id,
                        transition_idempotency_key,
                        now_iso,
                        actor_id,
                        actor_role_str,
                        source_ip,
                        action,
                        target_id,
                        json.dumps(before_state, sort_keys=True),
                        json.dumps(after_state, sort_keys=True),
                        outcome,
                    ),
                )
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed to append AUDIT_LOGS row: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        return event_id

    def list_audit_logs(self, *, limit: int = 100) -> list[AuditLogRecord]:
        if limit < 1:
            raise ValueError("limit must be >= 1")
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT event_id, transition_idempotency_key, timestamp_utc,
                       actor_id, actor_role, source_ip, action, target_id,
                       before_state_json, after_state_json, outcome
                FROM AUDIT_LOGS
                ORDER BY timestamp_utc DESC, rowid DESC
                LIMIT ?;
                """,
                (limit,),
            ).fetchall()
        finally:
            conn.close()
        return [
            AuditLogRecord(
                event_id=str(row[0]),
                transition_idempotency_key=str(row[1]) if row[1] is not None else None,
                timestamp_utc=str(row[2]),
                actor_id=str(row[3]),
                actor_role=str(row[4]),
                source_ip=str(row[5]),
                action=str(row[6]),
                target_id=str(row[7]),
                before_state_json=str(row[8]),
                after_state_json=str(row[9]),
                outcome=str(row[10]),
            )
            for row in rows
        ]

    # --- Persistent hashed auth sessions (raw session IDs are never stored) ---

    def upsert_auth_session(
        self,
        *,
        session_id_hash: str,
        account_id: str,
        username: str,
        role: Role,
        csrf_token: str,
        created_at_epoch_sec: float,
        last_seen_at_epoch_sec: float,
        step_up_at_epoch_sec: float | None,
        totp_enrollment_pending: bool,
    ) -> None:
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO AUTH_SESSIONS (
                        session_id_hash, account_id, username, role, csrf_token,
                        created_at_epoch_sec, last_seen_at_epoch_sec,
                        step_up_at_epoch_sec, totp_enrollment_pending
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id_hash) DO UPDATE SET
                        last_seen_at_epoch_sec = excluded.last_seen_at_epoch_sec,
                        step_up_at_epoch_sec = excluded.step_up_at_epoch_sec,
                        totp_enrollment_pending = excluded.totp_enrollment_pending;
                    """,
                    (
                        session_id_hash,
                        account_id,
                        username,
                        role.value,
                        csrf_token,
                        float(created_at_epoch_sec),
                        float(last_seen_at_epoch_sec),
                        float(step_up_at_epoch_sec) if step_up_at_epoch_sec is not None else None,
                        1 if totp_enrollment_pending else 0,
                    ),
                )
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise _classify_sqlcipher_write_error(
                    exc, operation="upsert_auth_session", correlation_id=uuid4().hex[:12]
                ) from exc
            finally:
                conn.close()

    def get_auth_session_by_hash(
        self,
        session_id_hash: str,
    ) -> tuple[str, str, Role, str, float, float, float | None, bool] | None:
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT account_id, username, role, csrf_token,
                       created_at_epoch_sec, last_seen_at_epoch_sec,
                       step_up_at_epoch_sec, totp_enrollment_pending
                FROM AUTH_SESSIONS
                WHERE session_id_hash = ?;
                """,
                (session_id_hash,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return (
            str(row[0]),
            str(row[1]),
            Role(str(row[2])),
            str(row[3]),
            float(row[4]),
            float(row[5]),
            float(row[6]) if row[6] is not None else None,
            bool(int(row[7])),
        )

    def touch_auth_session(self, session_id_hash: str, last_seen_at_epoch_sec: float) -> None:
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    "UPDATE AUTH_SESSIONS SET last_seen_at_epoch_sec = ? "
                    "WHERE session_id_hash = ?;",
                    (float(last_seen_at_epoch_sec), session_id_hash),
                )
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise _classify_sqlcipher_write_error(
                    exc, operation="touch_auth_session", correlation_id=uuid4().hex[:12]
                ) from exc
            finally:
                conn.close()

    def update_auth_session_step_up(
        self,
        session_id_hash: str,
        step_up_at_epoch_sec: float,
    ) -> None:
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    "UPDATE AUTH_SESSIONS SET step_up_at_epoch_sec = ? "
                    "WHERE session_id_hash = ?;",
                    (float(step_up_at_epoch_sec), session_id_hash),
                )
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise _classify_sqlcipher_write_error(
                    exc, operation="update_auth_session_step_up", correlation_id=uuid4().hex[:12]
                ) from exc
            finally:
                conn.close()

    def clear_auth_session_totp_pending(self, session_id_hash: str) -> None:
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    "UPDATE AUTH_SESSIONS SET totp_enrollment_pending = 0 "
                    "WHERE session_id_hash = ?;",
                    (session_id_hash,),
                )
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise _classify_sqlcipher_write_error(
                    exc,
                    operation="clear_auth_session_totp_pending",
                    correlation_id=uuid4().hex[:12],
                ) from exc
            finally:
                conn.close()

    def delete_auth_session(self, session_id_hash: str) -> None:
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    "DELETE FROM AUTH_SESSIONS WHERE session_id_hash = ?;",
                    (session_id_hash,),
                )
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise _classify_sqlcipher_write_error(
                    exc, operation="delete_auth_session", correlation_id=uuid4().hex[:12]
                ) from exc
            finally:
                conn.close()

    def delete_account_auth_sessions(self, account_id: str) -> int:
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    "DELETE FROM AUTH_SESSIONS WHERE account_id = ?;",
                    (account_id,),
                )
                deleted = int(cur.rowcount or 0)
                conn.commit()
                return deleted
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise _classify_sqlcipher_write_error(
                    exc, operation="delete_account_auth_sessions", correlation_id=uuid4().hex[:12]
                ) from exc
            finally:
                conn.close()

    def prune_expired_auth_sessions(
        self,
        *,
        now_epoch_sec: float,
        idle_timeout_sec: float,
        max_lifetime_sec: float,
    ) -> int:
        idle_cutoff = float(now_epoch_sec) - float(idle_timeout_sec)
        max_cutoff = float(now_epoch_sec) - float(max_lifetime_sec)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    "DELETE FROM AUTH_SESSIONS "
                    "WHERE last_seen_at_epoch_sec < ? OR created_at_epoch_sec < ?;",
                    (idle_cutoff, max_cutoff),
                )
                deleted = int(cur.rowcount or 0)
                conn.commit()
                return deleted
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise _classify_sqlcipher_write_error(
                    exc, operation="prune_expired_auth_sessions", correlation_id=uuid4().hex[:12]
                ) from exc
            finally:
                conn.close()
