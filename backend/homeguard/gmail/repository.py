"""Encrypted SQLCipher repository for Gmail OAuth connections & proposed weekly tasks."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import SecretBytes

from homeguard.domain.enums import Role, VerificationStatus
from homeguard.gmail.intelligence import (
    ActivityKind,
    EmailAnalysisResult,
    ExtractionConfidence,
    RecurrencePattern,
    TaskCategory,
    TaskWeekday,
    compute_task_fingerprint,
)
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    SqlCipherConnection,
    open_encrypted_connection,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.keys import KeyProvider
from homeguard.persistence.session_repository import build_transition_idempotency_key

GmailConnectionStatus = Literal[
    "DISCONNECTED",
    "CONNECTED",
    "TOKEN_EXPIRED",
    "REVOKED",
    "ERROR",
]
ProposedTaskStatus = Literal["PROPOSED", "APPROVED", "REJECTED"]

_TOKEN_SEAL_VERSION = "v1"


@dataclass(frozen=True, slots=True)
class GmailOAuthTokens:
    """In-memory decrypted Google OAuth token bundle (never logged or returned to UI)."""

    access_token: str
    refresh_token: str | None
    token_type: str
    granted_scope: str
    expires_at_utc: str | None


@dataclass(frozen=True, slots=True)
class GmailConnectionView:
    """Non-sensitive Gmail connection metadata safe for API responses & UI."""

    account_id: str
    status: GmailConnectionStatus
    granted_scope: str | None
    token_expires_at_utc: str | None
    account_hint: str | None
    last_sync_at_utc: str | None
    last_sync_status: str | None
    last_error_code: str | None
    updated_at_utc: str | None
    account_email: str | None = None
    last_history_id: str | None = None
    connected_at: str | None = None


@dataclass(frozen=True, slots=True)
class GmailProcessedMessageRecord:
    """Persisted metadata and GMAIL_INCOMING_EMAIL ingestion outcome (zero body stored)."""

    id: str
    account_id: str
    gmail_message_id: str
    rfc_message_id: str | None
    sender: str
    recipient: str
    subject: str
    received_at: str
    sender_verified: bool
    processing_status: Literal[
        "ACCEPTED",
        "IGNORED_UNTRUSTED_SENDER",
        "DUPLICATE_SKIPPED",
        "INVALID_METADATA",
    ]
    urgency_level: Literal["LOW", "NORMAL", "HIGH", "CRITICAL"]
    event_id: str
    processed_at: str


@dataclass(frozen=True, slots=True)
class GmailNotificationLogRecord:
    """Audit and delivery status record for outbound RFC 2822 parent alert emails."""

    id: str
    account_id: str
    notification_type: str
    dedup_key: str
    recipient: str
    sender_email: str
    subject: str
    rfc_message_id: str
    gmail_message_id: str | None
    delivery_status: Literal["SENT", "FAILED", "SKIPPED_DUPLICATE", "RATE_LIMITED"]
    attempt_count: int
    error_code: str | None
    error_detail: str | None
    sent_at: str


@dataclass(frozen=True, slots=True)
class GmailTrustedSenderRecord:
    """Parent-configured trusted sender / authorized notification recipient."""

    id: str
    account_id: str
    email_address: str
    label: str
    can_send_incoming: bool
    can_receive_notifications: bool
    added_by: str
    created_at_utc: str


@dataclass(frozen=True, slots=True)
class ProposedWeeklyTaskRecord:
    """Persisted proposed or reviewed weekly task extracted from Gmail."""

    id: str
    account_id: str
    fingerprint_sha256: str
    source_message_id: str | None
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
    status: ProposedTaskStatus
    approved_routine_id: str | None
    approved_step_id: str | None
    extracted_at_utc: str
    reviewed_at_utc: str | None
    reviewed_by_account_id: str | None


def _raw_dek_bytes(key_provider: KeyProvider) -> bytes:
    dek = key_provider.get_primary_dek()
    return dek.get_secret_value() if isinstance(dek, SecretBytes) else dek


def _derive_token_keys(master_dek: bytes) -> tuple[bytes, bytes]:
    enc_key = hmac.new(master_dek, b"homeguard-gmail-token-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(master_dek, b"homeguard-gmail-token-mac-v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _xor_keystream(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    blocks: list[bytes] = []
    counter = 0
    remaining = len(data)
    while remaining > 0:
        digest = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        chunk_len = min(len(digest), remaining)
        blocks.append(digest[:chunk_len])
        remaining -= chunk_len
        counter += 1
    stream = b"".join(blocks)
    return bytes(a ^ b for a, b in zip(data, stream, strict=True))


def seal_secret_string(master_dek: bytes, value: str | None) -> str:
    """Encrypt and authenticate a single credential string using keystream + HMAC."""
    if not value:
        return ""
    payload = value.encode("utf-8")
    enc_key, mac_key = _derive_token_keys(master_dek)
    nonce = secrets.token_bytes(16)
    ciphertext = _xor_keystream(enc_key, nonce, payload)
    mac = hmac.new(
        mac_key,
        _TOKEN_SEAL_VERSION.encode("ascii") + nonce + ciphertext,
        hashlib.sha256,
    ).digest()
    return ".".join(
        [
            _TOKEN_SEAL_VERSION,
            base64.urlsafe_b64encode(nonce).decode("ascii"),
            base64.urlsafe_b64encode(ciphertext).decode("ascii"),
            base64.urlsafe_b64encode(mac).decode("ascii"),
        ]
    )


def seal_token_bundle(master_dek: bytes, tokens: GmailOAuthTokens) -> str:
    """Authenticate and encrypt OAuth credentials for defense-in-depth SQLCipher storage."""
    payload = json.dumps(
        {
            "access_token": tokens.access_token,
            "refresh_token": tokens.refresh_token,
            "token_type": tokens.token_type,
            "granted_scope": tokens.granted_scope,
            "expires_at_utc": tokens.expires_at_utc,
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    enc_key, mac_key = _derive_token_keys(master_dek)
    nonce = secrets.token_bytes(16)
    ciphertext = _xor_keystream(enc_key, nonce, payload)
    mac = hmac.new(
        mac_key,
        _TOKEN_SEAL_VERSION.encode("ascii") + nonce + ciphertext,
        hashlib.sha256,
    ).digest()
    return ".".join(
        [
            _TOKEN_SEAL_VERSION,
            base64.urlsafe_b64encode(nonce).decode("ascii"),
            base64.urlsafe_b64encode(ciphertext).decode("ascii"),
            base64.urlsafe_b64encode(mac).decode("ascii"),
        ]
    )


def unseal_token_bundle(master_dek: bytes, sealed: str) -> GmailOAuthTokens:
    """Verify HMAC tag and decrypt stored Gmail OAuth credentials."""
    parts = sealed.split(".")
    if len(parts) != 4 or parts[0] != _TOKEN_SEAL_VERSION:
        raise PersistenceError(
            "Stored Gmail credential envelope has invalid format.",
            error_code="GMAIL_TOKEN_CORRUPT",
        )
    nonce = base64.urlsafe_b64decode(parts[1].encode("ascii"))
    ciphertext = base64.urlsafe_b64decode(parts[2].encode("ascii"))
    mac_received = base64.urlsafe_b64decode(parts[3].encode("ascii"))
    enc_key, mac_key = _derive_token_keys(master_dek)
    expected_mac = hmac.new(
        mac_key,
        _TOKEN_SEAL_VERSION.encode("ascii") + nonce + ciphertext,
        hashlib.sha256,
    ).digest()
    if not hmac.compare_digest(mac_received, expected_mac):
        raise PersistenceError(
            "Stored Gmail credential authentication tag failed.",
            error_code="GMAIL_TOKEN_MAC_INVALID",
        )
    plaintext = _xor_keystream(enc_key, nonce, ciphertext)
    obj = json.loads(plaintext.decode("utf-8"))
    return GmailOAuthTokens(
        access_token=str(obj["access_token"]),
        refresh_token=str(obj["refresh_token"]) if obj.get("refresh_token") else None,
        token_type=str(obj.get("token_type") or "Bearer"),
        granted_scope=str(obj.get("granted_scope") or ""),
        expires_at_utc=str(obj["expires_at_utc"]) if obj.get("expires_at_utc") else None,
    )


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(tz=UTC)).astimezone(UTC).isoformat()


class GmailRepository:
    """Encrypted repository owning Gmail OAuth credentials, source refs, and proposed tasks."""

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

    @staticmethod
    def _row_to_task(row: tuple[Any, ...]) -> ProposedWeeklyTaskRecord:
        return ProposedWeeklyTaskRecord(
            id=str(row[0]),
            account_id=str(row[1]),
            fingerprint_sha256=str(row[2]),
            source_message_id=str(row[3]) if row[3] is not None else None,
            source_reference=str(row[4]),
            title=str(row[5]),
            description=str(row[6]),
            category=row[7],
            activity_kind=row[8],
            weekday=row[9],
            due_date_local=str(row[10]) if row[10] is not None else None,
            scheduled_time_local=str(row[11]) if row[11] is not None else None,
            duration_minutes=int(row[12]),
            recurrence=row[13],
            confidence=row[14],
            ambiguity_note=str(row[15]) if row[15] is not None else None,
            status=row[16],
            approved_routine_id=str(row[17]) if row[17] is not None else None,
            approved_step_id=str(row[18]) if row[18] is not None else None,
            extracted_at_utc=str(row[19]),
            reviewed_at_utc=str(row[20]) if row[20] is not None else None,
            reviewed_by_account_id=str(row[21]) if row[21] is not None else None,
        )

    def get_connection_view(self, account_id: str) -> GmailConnectionView:
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT account_id, status, granted_scope, token_expires_at_utc,
                       account_hint, last_sync_at_utc, last_sync_status,
                       last_error_code, updated_at_utc,
                       COALESCE(account_email, account_hint), last_history_id, connected_at
                FROM GMAIL_CONNECTIONS
                WHERE account_id = ?;
                """,
                (account_id,),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return GmailConnectionView(
                account_id=account_id,
                status="DISCONNECTED",
                granted_scope=None,
                token_expires_at_utc=None,
                account_hint=None,
                last_sync_at_utc=None,
                last_sync_status=None,
                last_error_code=None,
                updated_at_utc=None,
                account_email=None,
                last_history_id=None,
                connected_at=None,
            )
        return GmailConnectionView(
            account_id=str(row[0]),
            status=row[1],
            granted_scope=str(row[2]) if row[2] else None,
            token_expires_at_utc=str(row[3]) if row[3] is not None else None,
            account_hint=str(row[4]) if row[4] is not None else None,
            last_sync_at_utc=str(row[5]) if row[5] is not None else None,
            last_sync_status=str(row[6]) if row[6] is not None else None,
            last_error_code=str(row[7]) if row[7] is not None else None,
            updated_at_utc=str(row[8]) if row[8] is not None else None,
            account_email=str(row[9]) if row[9] is not None else None,
            last_history_id=str(row[10]) if row[10] is not None else None,
            connected_at=str(row[11]) if row[11] is not None else None,
        )

    def get_oauth_tokens(
        self,
        account_id: str,
    ) -> tuple[GmailConnectionStatus, GmailOAuthTokens | None]:
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                "SELECT status, token_json_enc FROM GMAIL_CONNECTIONS WHERE account_id = ?;",
                (account_id,),
            ).fetchone()
        finally:
            conn.close()
        if row is None or not str(row[1]).strip():
            status_val: GmailConnectionStatus = row[0] if row is not None else "DISCONNECTED"
            return status_val, None
        tokens = unseal_token_bundle(_raw_dek_bytes(self._key_provider), str(row[1]))
        return row[0], tokens

    def save_connected_tokens(
        self,
        *,
        account_id: str,
        tokens: GmailOAuthTokens,
        account_hint: str | None = None,
        account_email: str | None = None,
        last_history_id: str | None = None,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
        audit_action: str = "GMAIL_CONNECTED",
    ) -> GmailConnectionView:
        now_iso = _utc_iso()
        dek = _raw_dek_bytes(self._key_provider)
        sealed = seal_token_bundle(dek, tokens)
        enc_access = seal_secret_string(dek, tokens.access_token)
        enc_refresh = seal_secret_string(dek, tokens.refresh_token)
        resolved_email = (account_email or account_hint or "").strip().lower() or None
        idem_key = build_transition_idempotency_key(
            account_id,
            account_id,
            audit_action,
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO GMAIL_CONNECTIONS (
                        id, account_id, status, connection_status, granted_scope, granted_scopes,
                        token_json_enc, encrypted_access_token, encrypted_refresh_token,
                        token_expires_at_utc, token_expiry, account_hint, account_email,
                        last_history_id, last_error_code, connected_at, updated_at_utc
                    ) VALUES (
                        ?, ?, 'CONNECTED', 'CONNECTED', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?
                    )
                    ON CONFLICT(account_id) DO UPDATE SET
                        id = COALESCE(GMAIL_CONNECTIONS.id, excluded.id),
                        status = 'CONNECTED',
                        connection_status = 'CONNECTED',
                        granted_scope = excluded.granted_scope,
                        granted_scopes = excluded.granted_scopes,
                        token_json_enc = excluded.token_json_enc,
                        encrypted_access_token = excluded.encrypted_access_token,
                        encrypted_refresh_token = CASE
                            WHEN excluded.encrypted_refresh_token != ''
                                THEN excluded.encrypted_refresh_token
                            ELSE GMAIL_CONNECTIONS.encrypted_refresh_token
                        END,
                        token_expires_at_utc = excluded.token_expires_at_utc,
                        token_expiry = excluded.token_expiry,
                        account_hint = COALESCE(
                            excluded.account_hint,
                            GMAIL_CONNECTIONS.account_hint
                        ),
                        account_email = COALESCE(
                            excluded.account_email,
                            GMAIL_CONNECTIONS.account_email
                        ),
                        last_history_id = COALESCE(
                            excluded.last_history_id,
                            GMAIL_CONNECTIONS.last_history_id
                        ),
                        connected_at = COALESCE(
                            GMAIL_CONNECTIONS.connected_at,
                            excluded.connected_at
                        ),
                        last_error_code = NULL,
                        updated_at_utc = excluded.updated_at_utc;
                    """,
                    (
                        f"gmail-conn-{account_id}",
                        account_id,
                        tokens.granted_scope,
                        tokens.granted_scope,
                        sealed,
                        enc_access,
                        enc_refresh,
                        tokens.expires_at_utc,
                        tokens.expires_at_utc,
                        account_hint or resolved_email,
                        resolved_email,
                        last_history_id,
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
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        account_id,
                        actor_role.value,
                        source_ip,
                        audit_action,
                        account_id,
                        json.dumps({"scope": tokens.granted_scope}, sort_keys=True),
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
        return self.get_connection_view(account_id)

    def mark_status_without_tokens(
        self,
        *,
        account_id: str,
        new_status: Literal["TOKEN_EXPIRED", "REVOKED", "ERROR", "DISCONNECTED"],
        error_code: str,
        wipe_tokens: bool,
        audit_action: str,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> GmailConnectionView:
        now_iso = _utc_iso()
        idem_key = build_transition_idempotency_key(
            account_id,
            account_id,
            audit_action,
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                if wipe_tokens:
                    conn.execute(
                        """
                        UPDATE GMAIL_CONNECTIONS
                        SET status = ?, connection_status = ?, token_json_enc = '',
                            encrypted_access_token = '', encrypted_refresh_token = '',
                            token_expires_at_utc = NULL, token_expiry = NULL,
                            last_error_code = ?, updated_at_utc = ?
                        WHERE account_id = ?;
                        """,
                        (new_status, new_status, error_code, now_iso, account_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE GMAIL_CONNECTIONS
                        SET status = ?, connection_status = ?,
                            last_error_code = ?, updated_at_utc = ?
                        WHERE account_id = ?;
                        """,
                        (new_status, new_status, error_code, now_iso, account_id),
                    )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        account_id,
                        actor_role.value,
                        source_ip,
                        audit_action,
                        account_id,
                        json.dumps(
                            {"status": new_status, "error_code": error_code},
                            sort_keys=True,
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
        return self.get_connection_view(account_id)

    def disconnect_and_purge(
        self,
        *,
        account_id: str,
        delete_local_data: bool = True,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> tuple[GmailConnectionView, int]:
        """Clear encrypted OAuth credentials and optionally purge local Gmail sync records."""
        now_iso = _utc_iso()
        idem_key = build_transition_idempotency_key(
            account_id,
            account_id,
            "GMAIL_DISCONNECTED",
            f"{now_iso}:{uuid4().hex}",
        )
        deleted_tasks = 0
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute("DELETE FROM GMAIL_CONNECTIONS WHERE account_id = ?;", (account_id,))
                if delete_local_data:
                    cur = conn.execute(
                        "DELETE FROM PROPOSED_WEEKLY_TASKS WHERE account_id = ?;",
                        (account_id,),
                    )
                    deleted_tasks = cur.rowcount
                    conn.execute(
                        "DELETE FROM GMAIL_SYNCED_SOURCES WHERE account_id = ?;",
                        (account_id,),
                    )
                    conn.execute(
                        "DELETE FROM GMAIL_PROCESSED_MESSAGES WHERE account_id = ?;",
                        (account_id,),
                    )
                    conn.execute(
                        "DELETE FROM GMAIL_NOTIFICATION_LOG WHERE account_id = ?;",
                        (account_id,),
                    )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'GMAIL_DISCONNECTED', ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        account_id,
                        actor_role.value,
                        source_ip,
                        account_id,
                        json.dumps(
                            {
                                "delete_local_data": delete_local_data,
                                "deleted_tasks": deleted_tasks,
                            },
                            sort_keys=True,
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
        return self.get_connection_view(account_id), deleted_tasks

    def record_sync_results(
        self,
        *,
        account_id: str,
        analyses: list[EmailAnalysisResult],
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> dict[str, int]:
        """Persist non-body source metadata and deduplicated PROPOSED tasks atomically."""
        now_iso = _utc_iso()
        idem_key = build_transition_idempotency_key(
            account_id,
            account_id,
            "GMAIL_SYNCED",
            f"{now_iso}:{uuid4().hex}",
        )
        inserted_tasks = 0
        duplicates_skipped = 0
        relevant_emails = 0
        ignored_emails = 0

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                existing_fp_rows = conn.execute(
                    "SELECT fingerprint_sha256 FROM PROPOSED_WEEKLY_TASKS WHERE account_id = ?;",
                    (account_id,),
                ).fetchall()
                known_fps = {str(r[0]) for r in existing_fp_rows}

                for analysis in analyses:
                    if analysis.classification == "RELEVANT":
                        relevant_emails += 1
                    else:
                        ignored_emails += 1
                    conn.execute(
                        """
                        INSERT INTO GMAIL_SYNCED_SOURCES (
                            message_id, account_id, thread_id, subject_summary,
                            sender_label, received_at_utc, classification,
                            source_reference, synced_at_utc
                        ) VALUES (?, ?, NULL, ?, ?, NULL, ?, ?, ?)
                        ON CONFLICT(message_id) DO UPDATE SET
                            subject_summary = excluded.subject_summary,
                            sender_label = excluded.sender_label,
                            classification = excluded.classification,
                            source_reference = excluded.source_reference,
                            synced_at_utc = excluded.synced_at_utc;
                        """,
                        (
                            analysis.message_id,
                            account_id,
                            analysis.subject_summary,
                            analysis.sender_label,
                            analysis.classification,
                            analysis.source_reference,
                            now_iso,
                        ),
                    )

                    for task in analysis.tasks:
                        if task.fingerprint_sha256 in known_fps:
                            duplicates_skipped += 1
                            continue
                        known_fps.add(task.fingerprint_sha256)
                        task_id = f"gtask-{uuid4().hex[:12]}"
                        conn.execute(
                            """
                            INSERT INTO PROPOSED_WEEKLY_TASKS (
                                id, account_id, fingerprint_sha256, source_message_id,
                                source_reference, title, description, category,
                                activity_kind, weekday, due_date_local,
                                scheduled_time_local, duration_minutes, recurrence,
                                confidence, ambiguity_note, status, extracted_at_utc
                            ) VALUES (
                                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PROPOSED', ?
                            );
                            """,
                            (
                                task_id,
                                account_id,
                                task.fingerprint_sha256,
                                task.source_message_id,
                                task.source_reference,
                                task.title,
                                task.description,
                                task.category,
                                task.activity_kind,
                                task.weekday,
                                task.due_date_local,
                                task.scheduled_time_local,
                                task.duration_minutes,
                                task.recurrence,
                                task.confidence,
                                task.ambiguity_note,
                                task.extracted_at_utc,
                            ),
                        )
                        inserted_tasks += 1

                conn.execute(
                    """
                    UPDATE GMAIL_CONNECTIONS
                    SET last_sync_at_utc = ?, last_sync_status = ?,
                        last_error_code = NULL, updated_at_utc = ?
                    WHERE account_id = ?;
                    """,
                    (
                        now_iso,
                        f"synced_{len(analyses)}_messages_{inserted_tasks}_new",
                        now_iso,
                        account_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'GMAIL_SYNCED', ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        account_id,
                        actor_role.value,
                        source_ip,
                        account_id,
                        json.dumps(
                            {
                                "messages_inspected": len(analyses),
                                "relevant": relevant_emails,
                                "ignored": ignored_emails,
                                "proposed_inserted": inserted_tasks,
                                "duplicates_skipped": duplicates_skipped,
                            },
                            sort_keys=True,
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

        return {
            "messages_inspected": len(analyses),
            "relevant_emails": relevant_emails,
            "ignored_emails": ignored_emails,
            "proposed_inserted": inserted_tasks,
            "duplicates_skipped": duplicates_skipped,
        }

    def list_tasks(self, account_id: str) -> list[ProposedWeeklyTaskRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, account_id, fingerprint_sha256, source_message_id,
                       source_reference, title, description, category,
                       activity_kind, weekday, due_date_local,
                       scheduled_time_local, duration_minutes, recurrence,
                       confidence, ambiguity_note, status, approved_routine_id,
                       approved_step_id, extracted_at_utc, reviewed_at_utc,
                       reviewed_by_account_id
                FROM PROPOSED_WEEKLY_TASKS
                WHERE account_id = ?
                ORDER BY extracted_at_utc DESC, rowid DESC;
                """,
                (account_id,),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_task(row) for row in rows]

    def edit_task(
        self,
        *,
        account_id: str,
        task_id: str,
        title: str | None = None,
        description: str | None = None,
        weekday: TaskWeekday | None = None,
        due_date_local: str | None = None,
        clear_due_date: bool = False,
        scheduled_time_local: str | None = None,
        clear_time: bool = False,
        duration_minutes: int | None = None,
        recurrence: RecurrencePattern | None = None,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> ProposedWeeklyTaskRecord:
        now_iso = _utc_iso()
        idem_key = build_transition_idempotency_key(
            account_id,
            task_id,
            "GMAIL_TASK_EDITED",
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, account_id, fingerprint_sha256, source_message_id,
                           source_reference, title, description, category,
                           activity_kind, weekday, due_date_local,
                           scheduled_time_local, duration_minutes, recurrence,
                           confidence, ambiguity_note, status, approved_routine_id,
                           approved_step_id, extracted_at_utc, reviewed_at_utc,
                           reviewed_by_account_id
                    FROM PROPOSED_WEEKLY_TASKS
                    WHERE id = ? AND account_id = ?;
                    """,
                    (task_id, account_id),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        "Proposed weekly task not found.",
                        error_code="GMAIL_TASK_NOT_FOUND",
                    )
                existing = self._row_to_task(row)
                if existing.status == "REJECTED":
                    raise PersistenceError(
                        "Rejected task cannot be edited.",
                        error_code="GMAIL_TASK_REJECTED",
                    )

                next_title = title.strip() if title and title.strip() else existing.title
                next_desc = (
                    description.strip()
                    if description and description.strip()
                    else existing.description
                )
                next_day = weekday if weekday is not None else existing.weekday
                next_due = (
                    None
                    if clear_due_date
                    else (due_date_local if due_date_local is not None else existing.due_date_local)
                )
                next_time = (
                    None
                    if clear_time
                    else (
                        scheduled_time_local
                        if scheduled_time_local is not None
                        else existing.scheduled_time_local
                    )
                )
                next_dur = (
                    duration_minutes
                    if duration_minutes is not None
                    else existing.duration_minutes
                )
                next_rec = recurrence if recurrence is not None else existing.recurrence
                next_fp = compute_task_fingerprint(
                    title=next_title,
                    category=existing.category,
                    weekday=next_day,
                    due_date_local=next_due,
                    scheduled_time_local=next_time,
                )
                next_ambiguity = (
                    None
                    if next_day != "UNSCHEDULED" and next_time is not None
                    else existing.ambiguity_note
                )

                conn.execute(
                    """
                    UPDATE PROPOSED_WEEKLY_TASKS
                    SET title = ?, description = ?, weekday = ?, due_date_local = ?,
                        scheduled_time_local = ?, duration_minutes = ?, recurrence = ?,
                        fingerprint_sha256 = ?, ambiguity_note = ?
                    WHERE id = ? AND account_id = ?;
                    """,
                    (
                        next_title,
                        next_desc,
                        next_day,
                        next_due,
                        next_time,
                        next_dur,
                        next_rec,
                        next_fp,
                        next_ambiguity,
                        task_id,
                        account_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'GMAIL_TASK_EDITED', ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        account_id,
                        actor_role.value,
                        source_ip,
                        task_id,
                        json.dumps(
                            {"weekday": existing.weekday, "recurrence": existing.recurrence},
                            sort_keys=True,
                        ),
                        json.dumps(
                            {"weekday": next_day, "recurrence": next_rec},
                            sort_keys=True,
                        ),
                    ),
                )
                updated_row = conn.execute(
                    """
                    SELECT id, account_id, fingerprint_sha256, source_message_id,
                           source_reference, title, description, category,
                           activity_kind, weekday, due_date_local,
                           scheduled_time_local, duration_minutes, recurrence,
                           confidence, ambiguity_note, status, approved_routine_id,
                           approved_step_id, extracted_at_utc, reviewed_at_utc,
                           reviewed_by_account_id
                    FROM PROPOSED_WEEKLY_TASKS
                    WHERE id = ? AND account_id = ?;
                    """,
                    (task_id, account_id),
                ).fetchone()
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        assert updated_row is not None
        return self._row_to_task(updated_row)

    def approve_task_into_routine(
        self,
        *,
        account_id: str,
        task_id: str,
        routine_id: str = "routine-demo-arrival",
        verification_mode: VerificationStatus = VerificationStatus.CHILD_REPORTED,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> ProposedWeeklyTaskRecord:
        """Promote a parent-approved PROPOSED task into an active routine's TASK_STEPS."""
        if verification_mode == VerificationStatus.SENSOR_VERIFIED:
            raise ValueError("Gmail-proposed steps cannot auto-assign SENSOR_VERIFIED.")
        now_iso = _utc_iso()
        idem_key = build_transition_idempotency_key(
            account_id,
            task_id,
            "GMAIL_TASK_APPROVED",
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    """
                    SELECT id, account_id, fingerprint_sha256, source_message_id,
                           source_reference, title, description, category,
                           activity_kind, weekday, due_date_local,
                           scheduled_time_local, duration_minutes, recurrence,
                           confidence, ambiguity_note, status, approved_routine_id,
                           approved_step_id, extracted_at_utc, reviewed_at_utc,
                           reviewed_by_account_id
                    FROM PROPOSED_WEEKLY_TASKS
                    WHERE id = ? AND account_id = ?;
                    """,
                    (task_id, account_id),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        "Proposed weekly task not found.",
                        error_code="GMAIL_TASK_NOT_FOUND",
                    )
                existing = self._row_to_task(row)
                if existing.status != "PROPOSED":
                    raise PersistenceError(
                        f"Task '{task_id}' has already been reviewed ({existing.status}).",
                        error_code="GMAIL_TASK_ALREADY_REVIEWED",
                    )
                routine_row = conn.execute(
                    "SELECT 1 FROM ROUTINES WHERE id = ?;",
                    (routine_id,),
                ).fetchone()
                if routine_row is None:
                    raise PersistenceError(
                        f"Routine not found: {routine_id}",
                        error_code="ROUTINE_NOT_FOUND",
                    )

                max_row = conn.execute(
                    "SELECT COALESCE(MAX(step_order), 0) FROM TASK_STEPS WHERE routine_id = ?;",
                    (routine_id,),
                ).fetchone()
                next_order = (int(max_row[0]) if max_row else 0) + 1
                step_id = f"step-gmail-{uuid4().hex[:10]}"
                prompt_text = f"Remember: {existing.title}."
                if existing.scheduled_time_local:
                    prompt_text = (
                        f"{prompt_text} Scheduled around {existing.scheduled_time_local}."
                    )
                conn.execute(
                    """
                    INSERT INTO TASK_STEPS (
                        id, routine_id, step_order, title, prompt_template,
                        verification_mode, sensor_id, expected_sensor_event,
                        established_physical_fact, is_blocking,
                        reminder_interval_sec, max_reminders
                    ) VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, NULL, 0, 180, 3);
                    """,
                    (
                        step_id,
                        routine_id,
                        next_order,
                        existing.title[:120],
                        prompt_text[:500],
                        verification_mode.value,
                    ),
                )
                conn.execute(
                    """
                    UPDATE PROPOSED_WEEKLY_TASKS
                    SET status = 'APPROVED',
                        approved_routine_id = ?,
                        approved_step_id = ?,
                        reviewed_at_utc = ?,
                        reviewed_by_account_id = ?
                    WHERE id = ? AND account_id = ?;
                    """,
                    (routine_id, step_id, now_iso, account_id, task_id, account_id),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'GMAIL_TASK_APPROVED', ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        account_id,
                        actor_role.value,
                        source_ip,
                        task_id,
                        json.dumps({"routine_id": routine_id, "step_id": step_id}, sort_keys=True),
                    ),
                )
                updated = conn.execute(
                    """
                    SELECT id, account_id, fingerprint_sha256, source_message_id,
                           source_reference, title, description, category,
                           activity_kind, weekday, due_date_local,
                           scheduled_time_local, duration_minutes, recurrence,
                           confidence, ambiguity_note, status, approved_routine_id,
                           approved_step_id, extracted_at_utc, reviewed_at_utc,
                           reviewed_by_account_id
                    FROM PROPOSED_WEEKLY_TASKS
                    WHERE id = ? AND account_id = ?;
                    """,
                    (task_id, account_id),
                ).fetchone()
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        assert updated is not None
        return self._row_to_task(updated)

    def reject_task(
        self,
        *,
        account_id: str,
        task_id: str,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> ProposedWeeklyTaskRecord:
        now_iso = _utc_iso()
        idem_key = build_transition_idempotency_key(
            account_id,
            task_id,
            "GMAIL_TASK_REJECTED",
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                row = conn.execute(
                    "SELECT status FROM PROPOSED_WEEKLY_TASKS WHERE id = ? AND account_id = ?;",
                    (task_id, account_id),
                ).fetchone()
                if row is None:
                    raise PersistenceError(
                        "Proposed weekly task not found.",
                        error_code="GMAIL_TASK_NOT_FOUND",
                    )
                if row[0] == "APPROVED":
                    raise PersistenceError(
                        "Approved task already entered a routine and cannot be rejected here.",
                        error_code="GMAIL_TASK_ALREADY_APPROVED",
                    )
                conn.execute(
                    """
                    UPDATE PROPOSED_WEEKLY_TASKS
                    SET status = 'REJECTED', reviewed_at_utc = ?, reviewed_by_account_id = ?
                    WHERE id = ? AND account_id = ?;
                    """,
                    (now_iso, account_id, task_id, account_id),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'GMAIL_TASK_REJECTED', ?, '{}', '{}', 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        account_id,
                        actor_role.value,
                        source_ip,
                        task_id,
                    ),
                )
                updated = conn.execute(
                    """
                    SELECT id, account_id, fingerprint_sha256, source_message_id,
                           source_reference, title, description, category,
                           activity_kind, weekday, due_date_local,
                           scheduled_time_local, duration_minutes, recurrence,
                           confidence, ambiguity_note, status, approved_routine_id,
                           approved_step_id, extracted_at_utc, reviewed_at_utc,
                           reviewed_by_account_id
                    FROM PROPOSED_WEEKLY_TASKS
                    WHERE id = ? AND account_id = ?;
                    """,
                    (task_id, account_id),
                ).fetchone()
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        assert updated is not None
        return self._row_to_task(updated)

    def get_connected_admin_accounts(self) -> list[tuple[str, str | None]]:
        """Return connected (account_id, account_email) pairs for scheduled sync & alerts."""
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT account_id, COALESCE(account_email, account_hint)
                FROM GMAIL_CONNECTIONS
                WHERE status = 'CONNECTED';
                """
            ).fetchall()
            return [(str(r[0]), str(r[1]) if r[1] is not None else None) for r in rows]
        finally:
            conn.close()

    def is_message_processed(self, account_id: str, gmail_message_id: str) -> bool:
        """Check whether a Gmail message ID has already been processed for idempotency."""
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT 1 FROM GMAIL_PROCESSED_MESSAGES
                WHERE account_id = ? AND gmail_message_id = ?;
                """,
                (account_id, gmail_message_id),
            ).fetchone()
            return row is not None
        finally:
            conn.close()

    def list_processed_messages(
        self,
        account_id: str,
        *,
        limit: int = 50,
    ) -> list[GmailProcessedMessageRecord]:
        """List recent normalized GMAIL_INCOMING_EMAIL metadata records."""
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, account_id, gmail_message_id, rfc_message_id, sender, recipient,
                       subject, received_at, sender_verified, processing_status,
                       urgency_level, event_id, processed_at
                FROM GMAIL_PROCESSED_MESSAGES
                WHERE account_id = ?
                ORDER BY processed_at DESC
                LIMIT ?;
                """,
                (account_id, max(1, min(limit, 200))),
            ).fetchall()
            return [
                GmailProcessedMessageRecord(
                    id=str(r[0]),
                    account_id=str(r[1]),
                    gmail_message_id=str(r[2]),
                    rfc_message_id=str(r[3]) if r[3] is not None else None,
                    sender=str(r[4]),
                    recipient=str(r[5]),
                    subject=str(r[6]),
                    received_at=str(r[7]),
                    sender_verified=bool(r[8]),
                    processing_status=r[9],
                    urgency_level=r[10],
                    event_id=str(r[11]),
                    processed_at=str(r[12]),
                )
                for r in rows
            ]
        finally:
            conn.close()

    def record_processed_email_events(
        self,
        *,
        account_id: str,
        events: list[dict[str, Any]],
        new_history_id: str | None = None,
        sync_status: str = "incremental_ok",
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> list[GmailProcessedMessageRecord]:
        """Persist GMAIL_INCOMING_EMAIL events, history watermark, and minimal audit metadata."""
        now_iso = _utc_iso()
        inserted: list[GmailProcessedMessageRecord] = []
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                for ev in events:
                    gmail_msg_id = str(ev["message_id"])
                    existing = conn.execute(
                        """
                        SELECT 1 FROM GMAIL_PROCESSED_MESSAGES
                        WHERE account_id = ? AND gmail_message_id = ?;
                        """,
                        (account_id, gmail_msg_id),
                    ).fetchone()
                    if existing is not None:
                        continue
                    row_id = f"gmsg-{uuid4().hex[:12]}"
                    event_id = str(ev["event_id"])
                    sender_verified = bool(ev["sender_verified"])
                    rec = GmailProcessedMessageRecord(
                        id=row_id,
                        account_id=account_id,
                        gmail_message_id=gmail_msg_id,
                        rfc_message_id=(
                            str(ev["rfc_message_id"]) if ev.get("rfc_message_id") else None
                        ),
                        sender=str(ev["sender"]),
                        recipient=str(ev["recipient"]),
                        subject=str(ev["subject"]),
                        received_at=str(ev["received_at"]),
                        sender_verified=sender_verified,
                        processing_status=ev["processing_status"],
                        urgency_level=ev["urgency_level"],
                        event_id=event_id,
                        processed_at=now_iso,
                    )
                    conn.execute(
                        """
                        INSERT INTO GMAIL_PROCESSED_MESSAGES (
                            id, account_id, gmail_message_id, rfc_message_id, sender, recipient,
                            subject, received_at, sender_verified, processing_status,
                            urgency_level, event_id, processed_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            rec.id,
                            rec.account_id,
                            rec.gmail_message_id,
                            rec.rfc_message_id,
                            rec.sender,
                            rec.recipient,
                            rec.subject,
                            rec.received_at,
                            1 if rec.sender_verified else 0,
                            rec.processing_status,
                            rec.urgency_level,
                            rec.event_id,
                            rec.processed_at,
                        ),
                    )
                    idem_key = build_transition_idempotency_key(
                        account_id,
                        gmail_msg_id,
                        "GMAIL_INCOMING_EMAIL",
                        event_id,
                    )
                    conn.execute(
                        """
                        INSERT INTO AUDIT_LOGS (
                            event_id, transition_idempotency_key, timestamp_utc,
                            actor_id, actor_role, source_ip, action, target_id,
                            before_state_json, after_state_json, outcome
                        ) VALUES (?, ?, ?, ?, ?, ?, 'GMAIL_INCOMING_EMAIL', ?, '{}', ?, ?);
                        """,
                        (
                            f"evt-{uuid4()}",
                            idem_key,
                            now_iso,
                            account_id,
                            actor_role.value,
                            source_ip,
                            gmail_msg_id,
                            json.dumps(
                                {
                                    "event_id": rec.event_id,
                                    "sender": rec.sender,
                                    "sender_verified": rec.sender_verified,
                                    "processing_status": rec.processing_status,
                                    "urgency_level": rec.urgency_level,
                                },
                                sort_keys=True,
                            ),
                            "OK" if rec.sender_verified else "DENIED",
                        ),
                    )
                    inserted.append(rec)

                conn.execute(
                    """
                    UPDATE GMAIL_CONNECTIONS
                    SET last_history_id = COALESCE(?, last_history_id),
                        last_sync_at_utc = ?,
                        last_sync_status = ?,
                        last_error_code = NULL,
                        updated_at_utc = ?
                    WHERE account_id = ?;
                    """,
                    (new_history_id, now_iso, sync_status, now_iso, account_id),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        return inserted

    def update_last_history_id(self, account_id: str, history_id: str | None) -> None:
        """Persist the latest successfully processed Gmail historyId watermark."""
        now_iso = _utc_iso()
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    UPDATE GMAIL_CONNECTIONS
                    SET last_history_id = ?, updated_at_utc = ?
                    WHERE account_id = ?;
                    """,
                    (history_id, now_iso, account_id),
                )
                conn.commit()
            finally:
                conn.close()

    def list_trusted_senders(self, account_id: str) -> list[GmailTrustedSenderRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, account_id, email_address, label, can_send_incoming,
                       can_receive_notifications, added_by, created_at_utc
                FROM GMAIL_TRUSTED_SENDERS
                WHERE account_id = ?
                ORDER BY created_at_utc ASC;
                """,
                (account_id,),
            ).fetchall()
            return [
                GmailTrustedSenderRecord(
                    id=str(r[0]),
                    account_id=str(r[1]),
                    email_address=str(r[2]),
                    label=str(r[3]),
                    can_send_incoming=bool(r[4]),
                    can_receive_notifications=bool(r[5]),
                    added_by=str(r[6]),
                    created_at_utc=str(r[7]),
                )
                for r in rows
            ]
        finally:
            conn.close()

    def upsert_trusted_sender(
        self,
        *,
        account_id: str,
        email_address: str,
        label: str = "",
        can_send_incoming: bool = True,
        can_receive_notifications: bool = True,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> GmailTrustedSenderRecord:
        normalized = email_address.strip().lower()
        if "@" not in normalized or "\r" in normalized or "\n" in normalized:
            raise PersistenceError(
                "Invalid email address for trusted sender.",
                error_code="INVALID_EMAIL_ADDRESS",
            )
        now_iso = _utc_iso()
        rec_id = f"gtrust-{uuid4().hex[:10]}"
        idem_key = build_transition_idempotency_key(
            account_id,
            normalized,
            "GMAIL_TRUSTED_SENDER_SAVED",
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO GMAIL_TRUSTED_SENDERS (
                        id, account_id, email_address, label, can_send_incoming,
                        can_receive_notifications, added_by, created_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(account_id, email_address) DO UPDATE SET
                        label = excluded.label,
                        can_send_incoming = excluded.can_send_incoming,
                        can_receive_notifications = excluded.can_receive_notifications;
                    """,
                    (
                        rec_id,
                        account_id,
                        normalized,
                        label.strip()[:80],
                        1 if can_send_incoming else 0,
                        1 if can_receive_notifications else 0,
                        account_id,
                        now_iso,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, 'GMAIL_TRUSTED_SENDER_SAVED', ?, '{}', ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        account_id,
                        actor_role.value,
                        source_ip,
                        normalized,
                        json.dumps(
                            {
                                "can_send_incoming": can_send_incoming,
                                "can_receive_notifications": can_receive_notifications,
                            },
                            sort_keys=True,
                        ),
                    ),
                )
                row = conn.execute(
                    """
                    SELECT id, account_id, email_address, label, can_send_incoming,
                           can_receive_notifications, added_by, created_at_utc
                    FROM GMAIL_TRUSTED_SENDERS
                    WHERE account_id = ? AND email_address = ?;
                    """,
                    (account_id, normalized),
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
        return GmailTrustedSenderRecord(
            id=str(row[0]),
            account_id=str(row[1]),
            email_address=str(row[2]),
            label=str(row[3]),
            can_send_incoming=bool(row[4]),
            can_receive_notifications=bool(row[5]),
            added_by=str(row[6]),
            created_at_utc=str(row[7]),
        )

    def delete_trusted_sender(
        self,
        *,
        account_id: str,
        email_address: str,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> bool:
        normalized = email_address.strip().lower()
        now_iso = _utc_iso()
        idem_key = build_transition_idempotency_key(
            account_id,
            normalized,
            "GMAIL_TRUSTED_SENDER_REMOVED",
            f"{now_iso}:{uuid4().hex}",
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    """
                    DELETE FROM GMAIL_TRUSTED_SENDERS
                    WHERE account_id = ? AND email_address = ?;
                    """,
                    (account_id, normalized),
                )
                removed = cur.rowcount > 0
                if removed:
                    conn.execute(
                        """
                        INSERT INTO AUDIT_LOGS (
                            event_id, transition_idempotency_key, timestamp_utc,
                            actor_id, actor_role, source_ip, action, target_id,
                            before_state_json, after_state_json, outcome
                        ) VALUES (
                            ?, ?, ?, ?, ?, ?, 'GMAIL_TRUSTED_SENDER_REMOVED', ?, '{}', '{}', 'OK'
                        );
                        """,
                        (
                            f"evt-{uuid4()}",
                            idem_key,
                            now_iso,
                            account_id,
                            actor_role.value,
                            source_ip,
                            normalized,
                        ),
                    )
                conn.commit()
                return removed
            finally:
                conn.close()

    def is_sender_trusted(
        self,
        account_id: str,
        email_address: str,
        *,
        config_trusted_senders: tuple[str, ...] = (),
    ) -> bool:
        normalized = email_address.strip().lower()
        if not normalized:
            return False
        if normalized in {e.strip().lower() for e in config_trusted_senders}:
            return True
        return any(
            t.can_send_incoming and t.email_address.lower() == normalized
            for t in self.list_trusted_senders(account_id)
        )

    def get_authorized_recipients(
        self,
        account_id: str,
        *,
        config_recipients: tuple[str, ...] = (),
    ) -> list[str]:
        db_recips = [
            t.email_address.lower()
            for t in self.list_trusted_senders(account_id)
            if t.can_receive_notifications
        ]
        merged = list(
            dict.fromkeys(
                [*db_recips, *(r.strip().lower() for r in config_recipients if r.strip())]
            )
        )
        return merged

    def check_notification_policy(
        self,
        *,
        account_id: str,
        dedup_key: str,
        dedup_window_sec: int,
        rate_limit_per_hour: int,
        now_utc: datetime | None = None,
    ) -> str | None:
        """Return None when notification may send, else 'SKIPPED_DUPLICATE' or 'RATE_LIMITED'."""
        resolved_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
        dedup_cutoff = (resolved_now - timedelta(seconds=dedup_window_sec)).isoformat()
        hour_cutoff = (resolved_now - timedelta(hours=1)).isoformat()
        conn = self._open_conn(readonly=True)
        try:
            dup = conn.execute(
                """
                SELECT 1 FROM GMAIL_NOTIFICATION_LOG
                WHERE account_id = ? AND dedup_key = ?
                  AND delivery_status = 'SENT' AND sent_at >= ?
                LIMIT 1;
                """,
                (account_id, dedup_key, dedup_cutoff),
            ).fetchone()
            if dup is not None:
                return "SKIPPED_DUPLICATE"
            count_row = conn.execute(
                """
                SELECT COUNT(*) FROM GMAIL_NOTIFICATION_LOG
                WHERE account_id = ? AND delivery_status = 'SENT' AND sent_at >= ?;
                """,
                (account_id, hour_cutoff),
            ).fetchone()
            if count_row is not None and int(count_row[0]) >= rate_limit_per_hour:
                return "RATE_LIMITED"
            return None
        finally:
            conn.close()

    def record_notification_log(
        self,
        *,
        account_id: str,
        notification_type: str,
        dedup_key: str,
        recipient: str,
        sender_email: str,
        subject: str,
        rfc_message_id: str,
        gmail_message_id: str | None,
        delivery_status: Literal["SENT", "FAILED", "SKIPPED_DUPLICATE", "RATE_LIMITED"],
        attempt_count: int = 1,
        error_code: str | None = None,
        error_detail: str | None = None,
        sent_at: str | None = None,
        actor_role: Role = Role.ADMIN_PARENT,
        source_ip: str = "127.0.0.1",
    ) -> GmailNotificationLogRecord:
        now_iso = sent_at or _utc_iso()
        log_id = f"gnot-{uuid4().hex[:12]}"
        idem_key = build_transition_idempotency_key(
            account_id,
            dedup_key,
            f"GMAIL_NOTIFICATION_{delivery_status}",
            f"{now_iso}:{uuid4().hex}",
        )
        rec = GmailNotificationLogRecord(
            id=log_id,
            account_id=account_id,
            notification_type=notification_type,
            dedup_key=dedup_key,
            recipient=recipient,
            sender_email=sender_email,
            subject=subject,
            rfc_message_id=rfc_message_id,
            gmail_message_id=gmail_message_id,
            delivery_status=delivery_status,
            attempt_count=attempt_count,
            error_code=error_code,
            error_detail=error_detail,
            sent_at=now_iso,
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO GMAIL_NOTIFICATION_LOG (
                        id, account_id, notification_type, dedup_key, recipient,
                        sender_email, subject, rfc_message_id, gmail_message_id,
                        delivery_status, attempt_count, error_code, error_detail, sent_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        rec.id,
                        rec.account_id,
                        rec.notification_type,
                        rec.dedup_key,
                        rec.recipient,
                        rec.sender_email,
                        rec.subject,
                        rec.rfc_message_id,
                        rec.gmail_message_id,
                        rec.delivery_status,
                        rec.attempt_count,
                        rec.error_code,
                        rec.error_detail,
                        rec.sent_at,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?);
                    """,
                    (
                        f"evt-{uuid4()}",
                        idem_key,
                        now_iso,
                        account_id,
                        actor_role.value,
                        source_ip,
                        f"GMAIL_NOTIFICATION_{delivery_status}",
                        rec.recipient,
                        json.dumps(
                            {
                                "notification_type": rec.notification_type,
                                "delivery_status": rec.delivery_status,
                                "gmail_message_id": rec.gmail_message_id,
                                "error_code": rec.error_code,
                            },
                            sort_keys=True,
                        ),
                        "OK" if rec.delivery_status == "SENT" else "FAILED",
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
        return rec

    def list_notification_logs(
        self,
        account_id: str,
        *,
        limit: int = 50,
    ) -> list[GmailNotificationLogRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, account_id, notification_type, dedup_key, recipient,
                       sender_email, subject, rfc_message_id, gmail_message_id,
                       delivery_status, attempt_count, error_code, error_detail, sent_at
                FROM GMAIL_NOTIFICATION_LOG
                WHERE account_id = ?
                ORDER BY sent_at DESC
                LIMIT ?;
                """,
                (account_id, max(1, min(limit, 200))),
            ).fetchall()
            return [
                GmailNotificationLogRecord(
                    id=str(r[0]),
                    account_id=str(r[1]),
                    notification_type=str(r[2]),
                    dedup_key=str(r[3]),
                    recipient=str(r[4]),
                    sender_email=str(r[5]),
                    subject=str(r[6]),
                    rfc_message_id=str(r[7]),
                    gmail_message_id=str(r[8]) if r[8] is not None else None,
                    delivery_status=r[9],
                    attempt_count=int(r[10]),
                    error_code=str(r[11]) if r[11] is not None else None,
                    error_detail=str(r[12]) if r[12] is not None else None,
                    sent_at=str(r[13]),
                )
                for r in rows
            ]
        finally:
            conn.close()
