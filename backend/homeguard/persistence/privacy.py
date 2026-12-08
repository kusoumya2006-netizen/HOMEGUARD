"""Parent consent policy binding, fail-closed validation, & atomic retention scrub."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from homeguard.config.logging import log_diagnostic
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    SqlCipherConnection,
    run_wal_checkpoint,
)
from homeguard.persistence.errors import PersistenceError, PrivacyConsentError

_VALID_TTLS: frozenset[int] = frozenset({0, 7, 14, 30})
PRIVACY_CLEANUP_STATE_KEY = "privacy_cleanup_state"


@dataclass(frozen=True, slots=True)
class PrivacyPolicySnapshot:
    """Canonical privacy policy persisted in SYSTEM_STATE and audited in AUDIT_LOGS."""

    zero_transcript_mode: bool
    retain_emergency_trigger_phrase_opt_in: bool
    transcript_ttl_days: int
    approved_by_parent_id: str
    approved_at_utc: str
    policy_version: int
    consent_audit_event_id: str
    policy_snapshot_sha256: str


@dataclass(frozen=True, slots=True)
class ScrubResult:
    """Summary of atomic Phase A privacy-retention scrub execution."""

    scrubbed_rows: int
    audit_event_id: str
    incremental_vacuum_ran: bool
    auto_vacuum_mode: int


@dataclass(frozen=True, slots=True)
class PrivacyCleanupState:
    """Durable crash-recovery state for privacy consent revocation cleanup."""

    status: Literal["CLEANUP_PENDING", "CLEANUP_COMPLETE"]
    target_policy_version: int
    updated_at_utc: str
    scrubbed_rows: int | None = None
    cleanup_audit_event_id: str | None = None


@dataclass(frozen=True, slots=True)
class PrivacyCleanupRecoveryResult:
    """Result from reconciling an interrupted privacy revocation cleanup."""

    had_pending_cleanup: bool
    status: Literal["IDLE", "CLEANUP_PENDING", "CLEANUP_COMPLETE"]
    scrub_result: ScrubResult | None = None


def compute_policy_snapshot_sha256(
    *,
    zero_transcript_mode: bool,
    retain_emergency_trigger_phrase_opt_in: bool,
    transcript_ttl_days: int,
    approved_by_parent_id: str,
    approved_at_utc: str,
    policy_version: int,
) -> str:
    """Compute canonical SHA-256 over parent-approved privacy policy fields."""
    payload = {
        "zero_transcript_mode": zero_transcript_mode,
        "retain_emergency_trigger_phrase_opt_in": retain_emergency_trigger_phrase_opt_in,
        "transcript_ttl_days": transcript_ttl_days,
        "approved_by_parent_id": approved_by_parent_id,
        "approved_at_utc": approved_at_utc,
        "policy_version": policy_version,
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")
    return hashlib.sha256(canonical).hexdigest()


def _validate_policy_inputs(
    *,
    zero_transcript_mode: bool,
    retain_emergency_trigger_phrase_opt_in: bool,
    transcript_ttl_days: int,
    approved_by_parent_id: str,
    policy_version: int,
) -> None:
    if transcript_ttl_days not in _VALID_TTLS:
        raise PrivacyConsentError(
            "Invalid transcript retention TTL configuration; allowed values are 0, 7, 14, or 30.",
            error_code="INVALID_TRANSCRIPT_TTL",
        )
    if not zero_transcript_mode and transcript_ttl_days == 0:
        raise PrivacyConsentError(
            "Standard transcript mode requires transcript_ttl_days in {7, 14, 30}.",
            error_code="INVALID_TRANSCRIPT_TTL",
        )
    if (
        zero_transcript_mode
        and not retain_emergency_trigger_phrase_opt_in
        and transcript_ttl_days != 0
    ):
        raise PrivacyConsentError(
            "Zero-Transcript Mode without emergency phrase opt-in requires transcript_ttl_days=0.",
            error_code="INVALID_TRANSCRIPT_TTL",
        )
    if policy_version < 1 or not approved_by_parent_id.strip():
        raise PrivacyConsentError(
            "policy_version >= 1 and non-empty approved_by_parent_id are required."
        )


def get_privacy_cleanup_state(conn: SqlCipherConnection) -> PrivacyCleanupState | None:
    """Read durable privacy_cleanup_state from SYSTEM_STATE, or None if not present."""
    row = conn.execute(
        "SELECT value_json FROM SYSTEM_STATE WHERE key = ?;",
        (PRIVACY_CLEANUP_STATE_KEY,),
    ).fetchone()
    if row is None:
        return None
    doc = json.loads(str(row[0]))
    status_raw = str(doc.get("status", ""))
    if status_raw not in ("CLEANUP_PENDING", "CLEANUP_COMPLETE"):
        raise PrivacyConsentError(
            f"Unexpected privacy_cleanup_state status: {status_raw!r}",
            error_code="INVALID_CLEANUP_STATE",
        )
    status: Literal["CLEANUP_PENDING", "CLEANUP_COMPLETE"] = (
        "CLEANUP_PENDING" if status_raw == "CLEANUP_PENDING" else "CLEANUP_COMPLETE"
    )
    scrubbed_raw = doc.get("scrubbed_rows")
    audit_raw = doc.get("cleanup_audit_event_id")
    return PrivacyCleanupState(
        status=status,
        target_policy_version=int(doc.get("target_policy_version", 0)),
        updated_at_utc=str(doc.get("updated_at_utc", "")),
        scrubbed_rows=int(scrubbed_raw) if scrubbed_raw is not None else None,
        cleanup_audit_event_id=str(audit_raw) if audit_raw is not None else None,
    )


def apply_privacy_policy_consent(
    conn: SqlCipherConnection,
    *,
    zero_transcript_mode: bool,
    retain_emergency_trigger_phrase_opt_in: bool,
    transcript_ttl_days: int,
    approved_by_parent_id: str,
    policy_version: int,
    approved_at_utc: datetime | None = None,
    source_ip: str = "127.0.0.1",
    writer_lock: PrimaryWriterCoordinator | None = None,
    _mark_cleanup_pending: bool = False,
    _stage_hook: Callable[[str], None] | None = None,
) -> PrivacyPolicySnapshot:
    """Atomically record ADMIN_PARENT consent in AUDIT_LOGS and upsert SYSTEM_STATE."""
    _validate_policy_inputs(
        zero_transcript_mode=zero_transcript_mode,
        retain_emergency_trigger_phrase_opt_in=retain_emergency_trigger_phrase_opt_in,
        transcript_ttl_days=transcript_ttl_days,
        approved_by_parent_id=approved_by_parent_id,
        policy_version=policy_version,
    )
    approved_iso = (approved_at_utc or datetime.now(tz=UTC)).astimezone(UTC).isoformat()
    audit_event_id = f"consent-{uuid.uuid4().hex}"
    snapshot_hash = compute_policy_snapshot_sha256(
        zero_transcript_mode=zero_transcript_mode,
        retain_emergency_trigger_phrase_opt_in=retain_emergency_trigger_phrase_opt_in,
        transcript_ttl_days=transcript_ttl_days,
        approved_by_parent_id=approved_by_parent_id,
        approved_at_utc=approved_iso,
        policy_version=policy_version,
    )
    snapshot = PrivacyPolicySnapshot(
        zero_transcript_mode=zero_transcript_mode,
        retain_emergency_trigger_phrase_opt_in=retain_emergency_trigger_phrase_opt_in,
        transcript_ttl_days=transcript_ttl_days,
        approved_by_parent_id=approved_by_parent_id,
        approved_at_utc=approved_iso,
        policy_version=policy_version,
        consent_audit_event_id=audit_event_id,
        policy_snapshot_sha256=snapshot_hash,
    )
    policy_doc = {
        "zero_transcript_mode": zero_transcript_mode,
        "retain_emergency_trigger_phrase_opt_in": retain_emergency_trigger_phrase_opt_in,
        "transcript_ttl_days": transcript_ttl_days,
        "approved_by_parent_id": approved_by_parent_id,
        "approved_at_utc": approved_iso,
        "policy_version": policy_version,
        "consent_audit_event_id": audit_event_id,
        "policy_snapshot_sha256": snapshot_hash,
    }
    policy_json = json.dumps(
        policy_doc,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )

    lock_cm: AbstractContextManager[None] = (
        writer_lock.acquire() if writer_lock is not None else nullcontext()
    )
    with lock_cm:
        conn.execute("BEGIN IMMEDIATE;")
        try:
            acct = conn.execute(
                "SELECT role, active FROM PARENT_ACCOUNTS WHERE id = ?;",
                (approved_by_parent_id,),
            ).fetchone()
            if acct is None or str(acct[0]) != "ADMIN_PARENT" or int(acct[1]) != 1:
                raise PrivacyConsentError(
                    "approved_by_parent_id must reference an active ADMIN_PARENT account.",
                    error_code="INVALID_CONSENT_PARENT",
                )
            cleanup_state = get_privacy_cleanup_state(conn)
            if (
                cleanup_state is not None
                and cleanup_state.status == "CLEANUP_PENDING"
                and (not zero_transcript_mode or retain_emergency_trigger_phrase_opt_in)
            ):
                raise PrivacyConsentError(
                    "Cannot re-enable or expand transcript retention "
                    "while privacy cleanup is CLEANUP_PENDING.",
                    error_code="PRIVACY_CLEANUP_PENDING",
                )
            prev_row = conn.execute(
                "SELECT value_json FROM SYSTEM_STATE WHERE key = 'privacy_policy';"
            ).fetchone()
            before_json = str(prev_row[0]) if prev_row is not None else "{}"

            conn.execute(
                """
                INSERT INTO AUDIT_LOGS (
                    event_id, transition_idempotency_key, timestamp_utc,
                    actor_id, actor_role, source_ip, action, target_id,
                    before_state_json, after_state_json, outcome
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    audit_event_id,
                    f"privacy-consent:{policy_version}:{snapshot_hash[:16]}",
                    approved_iso,
                    approved_by_parent_id,
                    "ADMIN_PARENT",
                    source_ip,
                    "PRIVACY_CONSENT_UPDATED",
                    "privacy_policy",
                    before_json,
                    policy_json,
                    "SUCCEEDED",
                ),
            )
            conn.execute(
                """
                INSERT INTO SYSTEM_STATE (key, value_json, updated_at_utc)
                VALUES ('privacy_policy', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at_utc = excluded.updated_at_utc;
                """,
                (policy_json, approved_iso),
            )
            if _mark_cleanup_pending:
                pending_json = json.dumps(
                    {
                        "status": "CLEANUP_PENDING",
                        "target_policy_version": policy_version,
                        "updated_at_utc": approved_iso,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                    ensure_ascii=True,
                )
                conn.execute(
                    """
                    INSERT INTO SYSTEM_STATE (key, value_json, updated_at_utc)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at_utc = excluded.updated_at_utc;
                    """,
                    (PRIVACY_CLEANUP_STATE_KEY, pending_json, approved_iso),
                )
            if _stage_hook is not None:
                _stage_hook("before_revocation_commit")
            conn.execute("COMMIT;")
        except Exception as exc:
            if conn.in_transaction:
                with suppress(Exception):
                    conn.execute("ROLLBACK;")
            if isinstance(exc, PersistenceError):
                raise
            raise PrivacyConsentError(
                f"Failed to commit privacy consent update: {exc}"
            ) from exc

    return snapshot


def scrub_expired_transcripts(
    conn: SqlCipherConnection,
    *,
    now_utc: datetime | None = None,
    writer_lock: PrimaryWriterCoordinator | None = None,
    incremental_vacuum: bool = True,
    _stage_hook: Callable[[str], None] | None = None,
) -> ScrubResult:
    """Atomically NULL expired transcripts and record SYSTEM PRIVACY_RETENTION_SCRUB audit log."""
    effective_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    now_iso = effective_now.isoformat()
    audit_event_id = f"scrub-{uuid.uuid4().hex}"
    logger = logging.getLogger("homeguard")

    lock_cm: AbstractContextManager[None] = (
        writer_lock.acquire() if writer_lock is not None else nullcontext()
    )
    scrubbed_rows = 0
    ran_vacuum = False
    av_mode = -1

    with lock_cm:
        av_row = conn.execute("PRAGMA auto_vacuum;").fetchone()
        av_mode = int(av_row[0]) if av_row else -1

        conn.execute("BEGIN IMMEDIATE;")
        try:
            policy_row = conn.execute(
                "SELECT value_json FROM SYSTEM_STATE WHERE key = 'privacy_policy';"
            ).fetchone()
            zero_mode = True
            opt_in = False
            if policy_row is not None:
                parsed = json.loads(str(policy_row[0]))
                zero_mode = bool(parsed.get("zero_transcript_mode", True))
                opt_in = bool(parsed.get("retain_emergency_trigger_phrase_opt_in", False))

            if zero_mode and not opt_in:
                cur = conn.execute(
                    """
                    UPDATE SESSION_EVENTS
                    SET transcript_text_nullable = NULL,
                        transcript_expires_at_utc = NULL
                    WHERE transcript_text_nullable IS NOT NULL
                       OR transcript_expires_at_utc IS NOT NULL;
                    """
                )
            elif zero_mode and opt_in:
                cur = conn.execute(
                    """
                    UPDATE SESSION_EVENTS
                    SET transcript_text_nullable = NULL,
                        transcript_expires_at_utc = NULL
                    WHERE (
                        transcript_text_nullable IS NOT NULL
                        OR transcript_expires_at_utc IS NOT NULL
                    )
                    AND (
                        event_type != 'EMERGENCY_TRIGGER'
                        OR transcript_expires_at_utc IS NULL
                        OR julianday(transcript_expires_at_utc) <= julianday(?)
                    );
                    """,
                    (now_iso,),
                )
            else:
                cur = conn.execute(
                    """
                    UPDATE SESSION_EVENTS
                    SET transcript_text_nullable = NULL,
                        transcript_expires_at_utc = NULL
                    WHERE (
                        transcript_text_nullable IS NOT NULL
                        OR transcript_expires_at_utc IS NOT NULL
                    )
                    AND (
                        transcript_expires_at_utc IS NULL
                        OR julianday(transcript_expires_at_utc) <= julianday(?)
                    );
                    """,
                    (now_iso,),
                )
            scrubbed_rows = int(cur.rowcount)
            if _stage_hook is not None:
                _stage_hook("during_scrub")
            after_json = json.dumps(
                {
                    "scrubbed_rows": scrubbed_rows,
                    "scrubbed_at_utc": now_iso,
                    "structured_rows_deleted": 0,
                },
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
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
                    audit_event_id,
                    None,
                    now_iso,
                    "system:retention_worker",
                    "SYSTEM",
                    "local:daemon",
                    "PRIVACY_RETENTION_SCRUB",
                    "SESSION_EVENTS.transcript_text_nullable",
                    "{}",
                    after_json,
                    "SUCCEEDED",
                ),
            )
            conn.execute("COMMIT;")
        except Exception as exc:
            if conn.in_transaction:
                with suppress(Exception):
                    conn.execute("ROLLBACK;")
            raise PersistenceError(
                f"Atomic privacy retention scrub failed: {exc}",
                error_code="PRIVACY_SCRUB_FAILED",
            ) from exc

        if incremental_vacuum and scrubbed_rows > 0:
            if av_mode == 2:
                conn.execute("PRAGMA incremental_vacuum;")
                run_wal_checkpoint(conn, mode="TRUNCATE")
                ran_vacuum = True
            else:
                log_diagnostic(
                    logger,
                    logging.WARNING,
                    "db_privacy_scrub",
                    fields={
                        "scrubbed_rows": scrubbed_rows,
                        "outcome": "degraded",
                        "error_code": "AUTO_VACUUM_NOT_INCREMENTAL",
                    },
                )

    log_diagnostic(
        logger,
        logging.INFO,
        "db_privacy_scrub",
        fields={
            "scrubbed_rows": scrubbed_rows,
            "outcome": "succeeded",
        },
    )
    return ScrubResult(
        scrubbed_rows=scrubbed_rows,
        audit_event_id=audit_event_id,
        incremental_vacuum_ran=ran_vacuum,
        auto_vacuum_mode=av_mode,
    )


def reconcile_pending_privacy_cleanup(
    conn: SqlCipherConnection,
    *,
    now_utc: datetime | None = None,
    writer_lock: PrimaryWriterCoordinator | None = None,
    stage_hook: Callable[[str], None] | None = None,
) -> PrivacyCleanupRecoveryResult:
    """Finish CLEANUP_PENDING scrub, incremental_vacuum, WAL truncate, & mark COMPLETE."""
    effective_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    now_iso = effective_now.isoformat()
    logger = logging.getLogger("homeguard")
    lock_cm: AbstractContextManager[None] = (
        writer_lock.acquire() if writer_lock is not None else nullcontext()
    )

    with lock_cm:
        state = get_privacy_cleanup_state(conn)
        if state is None:
            return PrivacyCleanupRecoveryResult(had_pending_cleanup=False, status="IDLE")
        if state.status == "CLEANUP_COMPLETE":
            return PrivacyCleanupRecoveryResult(
                had_pending_cleanup=False,
                status="CLEANUP_COMPLETE",
            )

        scrub = scrub_expired_transcripts(
            conn,
            now_utc=effective_now,
            writer_lock=None,
            incremental_vacuum=False,
            _stage_hook=stage_hook,
        )

        av_row = conn.execute("PRAGMA auto_vacuum;").fetchone()
        av_mode = int(av_row[0]) if av_row else -1
        ran_vacuum = False
        if stage_hook is not None:
            stage_hook("during_vacuum")
        if av_mode == 2:
            conn.execute("PRAGMA incremental_vacuum;")
            ran_vacuum = True
        else:
            log_diagnostic(
                logger,
                logging.WARNING,
                "db_privacy_cleanup",
                fields={
                    "scrubbed_rows": scrub.scrubbed_rows,
                    "outcome": "degraded",
                    "error_code": "AUTO_VACUUM_NOT_INCREMENTAL",
                },
            )

        if stage_hook is not None:
            stage_hook("during_wal_checkpoint")
        run_wal_checkpoint(conn, mode="TRUNCATE")

        if stage_hook is not None:
            stage_hook("before_cleanup_complete")

        cleanup_audit_id = f"cleanup-{uuid.uuid4().hex}"
        complete_json = json.dumps(
            {
                "status": "CLEANUP_COMPLETE",
                "target_policy_version": state.target_policy_version,
                "scrubbed_rows": scrub.scrubbed_rows,
                "cleanup_audit_event_id": cleanup_audit_id,
                "updated_at_utc": now_iso,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute(
                """
                INSERT INTO AUDIT_LOGS (
                    event_id, transition_idempotency_key, timestamp_utc,
                    actor_id, actor_role, source_ip, action, target_id,
                    before_state_json, after_state_json, outcome
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    cleanup_audit_id,
                    None,
                    now_iso,
                    "system:privacy_recovery",
                    "SYSTEM",
                    "local:daemon",
                    "PRIVACY_CLEANUP_COMPLETED",
                    PRIVACY_CLEANUP_STATE_KEY,
                    "{}",
                    complete_json,
                    "SUCCEEDED",
                ),
            )
            conn.execute(
                """
                INSERT INTO SYSTEM_STATE (key, value_json, updated_at_utc)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at_utc = excluded.updated_at_utc;
                """,
                (PRIVACY_CLEANUP_STATE_KEY, complete_json, now_iso),
            )
            conn.execute("COMMIT;")
        except Exception as exc:
            if conn.in_transaction:
                with suppress(Exception):
                    conn.execute("ROLLBACK;")
            raise PersistenceError(
                f"Failed to record CLEANUP_COMPLETE state: {exc}",
                error_code="PRIVACY_CLEANUP_COMPLETE_FAILED",
            ) from exc

        final_scrub = ScrubResult(
            scrubbed_rows=scrub.scrubbed_rows,
            audit_event_id=scrub.audit_event_id,
            incremental_vacuum_ran=ran_vacuum,
            auto_vacuum_mode=av_mode,
        )
        log_diagnostic(
            logger,
            logging.INFO,
            "db_privacy_cleanup",
            fields={
                "scrubbed_rows": final_scrub.scrubbed_rows,
                "outcome": "succeeded",
            },
        )
        return PrivacyCleanupRecoveryResult(
            had_pending_cleanup=True,
            status="CLEANUP_COMPLETE",
            scrub_result=final_scrub,
        )


def revoke_or_downgrade_privacy_consent(
    conn: SqlCipherConnection,
    *,
    approved_by_parent_id: str,
    zero_transcript_mode: bool = True,
    retain_emergency_trigger_phrase_opt_in: bool = False,
    transcript_ttl_days: int = 0,
    source_ip: str = "127.0.0.1",
    now_utc: datetime | None = None,
    writer_lock: PrimaryWriterCoordinator | None = None,
    stage_hook: Callable[[str], None] | None = None,
) -> tuple[PrivacyPolicySnapshot, ScrubResult]:
    """Revoke/downgrade consent with crash-recoverable CLEANUP_PENDING -> COMPLETE flow."""
    effective_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    row = conn.execute(
        "SELECT value_json FROM SYSTEM_STATE WHERE key = 'privacy_policy';"
    ).fetchone()
    current_version = 0
    if row is not None:
        parsed = json.loads(str(row[0]))
        current_version = int(parsed.get("policy_version", 0))
    next_version = current_version + 1

    snapshot = apply_privacy_policy_consent(
        conn,
        zero_transcript_mode=zero_transcript_mode,
        retain_emergency_trigger_phrase_opt_in=retain_emergency_trigger_phrase_opt_in,
        transcript_ttl_days=transcript_ttl_days,
        approved_by_parent_id=approved_by_parent_id,
        policy_version=next_version,
        approved_at_utc=effective_now,
        source_ip=source_ip,
        writer_lock=writer_lock,
        _mark_cleanup_pending=True,
        _stage_hook=stage_hook,
    )
    if stage_hook is not None:
        stage_hook("after_revocation_commit")

    recovery = reconcile_pending_privacy_cleanup(
        conn,
        now_utc=effective_now,
        writer_lock=writer_lock,
        stage_hook=stage_hook,
    )
    assert recovery.scrub_result is not None
    return snapshot, recovery.scrub_result
