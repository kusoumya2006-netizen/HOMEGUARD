"""Six-state DEK rotation orchestrator, HMAC-authenticated journal, & crash recovery."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import SecretBytes

from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    open_encrypted_connection,
    run_wal_checkpoint,
)
from homeguard.persistence.errors import DekRotationError, PersistenceError
from homeguard.persistence.fs_security import (
    LOCK_FILENAME,
    directory_lock,
    open_readonly_checked,
    open_validated_directory_fd,
    write_atomic_file_at,
)
from homeguard.persistence.keys import (
    KEY_BYTES,
    KeyProvider,
    build_retirement_authorization,
    compute_hmac_sha256_hex,
    derive_rotation_journal_key,
    verify_hmac_sha256_hex,
)

ROTATION_JOURNAL_FILENAME = "dek_rotation_state.json"
JOURNAL_VERSION = 1

_FORBIDDEN_JOURNAL_KEYS: frozenset[str] = frozenset(
    {"dek", "old_dek", "new_dek", "key", "secret", "passphrase", "primary_dek"}
)
_HEX64_CHARS: frozenset[str] = frozenset("0123456789abcdef")
_EXPECTED_AUTH_KEYS: frozenset[str] = frozenset(
    {
        "journal_version",
        "sequence_no",
        "rotation_id",
        "state",
        "old_key_version",
        "new_key_version",
        "backup_key_version",
        "old_key_fp_sha256",
        "new_key_fp_sha256",
        "actor_id",
        "started_at_utc",
        "updated_at_utc",
        "last_error_code",
    }
)
_EXPECTED_ALL_KEYS: frozenset[str] = _EXPECTED_AUTH_KEYS | frozenset({"journal_hmac_sha256"})


class DekRotationState(StrEnum):
    """Authoritative six-state SQLCipher DEK rotation lifecycle."""

    IDLE = "IDLE"
    PENDING_REKEY = "PENDING_REKEY"
    REKEY_APPLIED_UNVERIFIED = "REKEY_APPLIED_UNVERIFIED"
    AUDIT_AND_STATE_COMMITTED = "AUDIT_AND_STATE_COMMITTED"
    ROTATION_VERIFIED_AWAITING_RETIRE = "ROTATION_VERIFIED_AWAITING_RETIRE"
    ROTATION_FAILED_RECOVERY_REQUIRED = "ROTATION_FAILED_RECOVERY_REQUIRED"


@dataclass(frozen=True, slots=True)
class DekRotationJournal:
    """Non-secret HMAC-authenticated rotation state journal stored outside SQLCipher DB."""

    journal_version: int
    sequence_no: int
    rotation_id: str
    state: DekRotationState
    old_key_version: int
    new_key_version: int
    backup_key_version: int
    old_key_fp_sha256: str
    new_key_fp_sha256: str
    actor_id: str
    started_at_utc: str
    updated_at_utc: str
    last_error_code: str | None = None
    journal_hmac_sha256: str = ""

    def to_auth_dict(self) -> dict[str, Any]:
        """Return exact non-secret payload authenticated by journal_hmac_sha256."""
        return {
            "journal_version": self.journal_version,
            "sequence_no": self.sequence_no,
            "rotation_id": self.rotation_id,
            "state": self.state.value,
            "old_key_version": self.old_key_version,
            "new_key_version": self.new_key_version,
            "backup_key_version": self.backup_key_version,
            "old_key_fp_sha256": self.old_key_fp_sha256,
            "new_key_fp_sha256": self.new_key_fp_sha256,
            "actor_id": self.actor_id,
            "started_at_utc": self.started_at_utc,
            "updated_at_utc": self.updated_at_utc,
            "last_error_code": self.last_error_code,
        }

    def to_nonsecret_dict(self) -> dict[str, Any]:
        doc = self.to_auth_dict()
        doc["journal_hmac_sha256"] = self.journal_hmac_sha256
        return doc


@dataclass(frozen=True, slots=True)
class DekRotationResult:
    """Completed DEK rotation summary."""

    rotation_id: str
    old_key_version: int
    new_key_version: int
    observed_states: tuple[DekRotationState, ...]
    final_state: DekRotationState
    sequence_no: int


@dataclass(frozen=True, slots=True)
class DekRotationRecoveryResult:
    """Crash recovery outcome from reconciling an interrupted DEK rotation."""

    probe_classification: str
    recovered: bool
    final_state: DekRotationState
    active_key_version: int


def key_fingerprint_sha256(secret: SecretBytes | bytes) -> str:
    """Return non-invertible domain-separated SHA-256 fingerprint of a 32-byte key."""
    raw = secret.get_secret_value() if isinstance(secret, SecretBytes) else secret
    return hashlib.sha256(b"homeguard-dek-fp:" + raw).hexdigest()


def _canonical_journal_bytes(auth_obj: dict[str, Any]) -> bytes:
    return json.dumps(
        auth_obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def _sign_journal(
    journal: DekRotationJournal,
    *,
    key_provider: KeyProvider,
) -> tuple[DekRotationJournal, bytes]:
    ver, master = key_provider.get_backup_master_key(journal.backup_key_version)
    if ver != journal.backup_key_version:
        raise DekRotationError(
            "Backup key version mismatch signing rotation journal.",
            error_code="ROTATION_JOURNAL_KEY_MISMATCH",
        )
    mac_key = derive_rotation_journal_key(
        backup_master_key=master,
        backup_key_version=ver,
        rotation_id=journal.rotation_id,
    )
    mac_hex = compute_hmac_sha256_hex(mac_key, _canonical_journal_bytes(journal.to_auth_dict()))
    signed = DekRotationJournal(
        journal_version=journal.journal_version,
        sequence_no=journal.sequence_no,
        rotation_id=journal.rotation_id,
        state=journal.state,
        old_key_version=journal.old_key_version,
        new_key_version=journal.new_key_version,
        backup_key_version=journal.backup_key_version,
        old_key_fp_sha256=journal.old_key_fp_sha256,
        new_key_fp_sha256=journal.new_key_fp_sha256,
        actor_id=journal.actor_id,
        started_at_utc=journal.started_at_utc,
        updated_at_utc=journal.updated_at_utc,
        last_error_code=journal.last_error_code,
        journal_hmac_sha256=mac_hex,
    )
    serialized = (
        json.dumps(
            signed.to_nonsecret_dict(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("ascii")
    return signed, serialized


def _require_strict_int(val: Any, name: str, *, minimum: int = 1) -> int:
    if type(val) is not int or val < minimum:
        raise DekRotationError(
            f"Rotation journal field '{name}' must be an int >= {minimum}.",
            error_code="ROTATION_JOURNAL_CORRUPT",
        )
    return val


def _require_hex64(val: Any, name: str) -> str:
    if type(val) is not str or len(val) != 64 or any(c not in _HEX64_CHARS for c in val):
        raise DekRotationError(
            f"Rotation journal field '{name}' must be a 64-char hex digest.",
            error_code="ROTATION_JOURNAL_CORRUPT",
        )
    return val


def _parse_and_verify_journal(
    raw: bytes,
    *,
    key_provider: KeyProvider,
) -> DekRotationJournal:
    def _no_dups_or_secrets(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise DekRotationError(
                    "Duplicate key in rotation journal.",
                    error_code="ROTATION_JOURNAL_CORRUPT",
                )
            if k.lower() in _FORBIDDEN_JOURNAL_KEYS:
                raise DekRotationError(
                    "Forbidden secret field in rotation journal.",
                    error_code="ROTATION_JOURNAL_SECRET_FORBIDDEN",
                )
            obj[k] = v
        return obj

    def _no_nan(tok: str) -> Any:
        raise DekRotationError(
            f"Invalid JSON constant '{tok}' in rotation journal.",
            error_code="ROTATION_JOURNAL_CORRUPT",
        )

    try:
        parsed = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_no_dups_or_secrets,
            parse_constant=_no_nan,
        )
    except DekRotationError:
        raise
    except Exception as exc:
        raise DekRotationError(
            f"Malformed DEK rotation state journal: {exc}",
            error_code="ROTATION_JOURNAL_CORRUPT",
        ) from exc

    if not isinstance(parsed, dict) or frozenset(parsed.keys()) != _EXPECTED_ALL_KEYS:
        raise DekRotationError(
            "DEK rotation state journal key set mismatch.",
            error_code="ROTATION_JOURNAL_CORRUPT",
        )

    j_ver = _require_strict_int(parsed["journal_version"], "journal_version")
    if j_ver != JOURNAL_VERSION:
        raise DekRotationError(
            f"Unsupported rotation journal_version={j_ver}.",
            error_code="ROTATION_JOURNAL_VERSION_UNSUPPORTED",
        )
    seq_no = _require_strict_int(parsed["sequence_no"], "sequence_no")
    old_ver = _require_strict_int(parsed["old_key_version"], "old_key_version")
    new_ver = _require_strict_int(parsed["new_key_version"], "new_key_version")
    bak_ver = _require_strict_int(parsed["backup_key_version"], "backup_key_version")

    raw_state = parsed["state"]
    if type(raw_state) is not str:
        raise DekRotationError(
            "Invalid rotation state type.", error_code="ROTATION_JOURNAL_CORRUPT"
        )
    try:
        state = DekRotationState(raw_state)
    except ValueError as exc:
        raise DekRotationError(
            f"Invalid rotation state '{raw_state}'.",
            error_code="ROTATION_JOURNAL_CORRUPT",
        ) from exc

    rotation_id = parsed["rotation_id"]
    actor_id = parsed["actor_id"]
    started_at_utc = parsed["started_at_utc"]
    updated_at_utc = parsed["updated_at_utc"]
    last_error = parsed["last_error_code"]
    for label, val in (
        ("rotation_id", rotation_id),
        ("actor_id", actor_id),
        ("started_at_utc", started_at_utc),
        ("updated_at_utc", updated_at_utc),
    ):
        if type(val) is not str or not val.strip():
            raise DekRotationError(
                f"Invalid string field '{label}'.",
                error_code="ROTATION_JOURNAL_CORRUPT",
            )
    if last_error is not None and type(last_error) is not str:
        raise DekRotationError("Invalid last_error_code.", error_code="ROTATION_JOURNAL_CORRUPT")

    old_fp = _require_hex64(parsed["old_key_fp_sha256"], "old_key_fp_sha256")
    new_fp = _require_hex64(parsed["new_key_fp_sha256"], "new_key_fp_sha256")
    hmac_hex = _require_hex64(parsed["journal_hmac_sha256"], "journal_hmac_sha256")

    journal = DekRotationJournal(
        journal_version=j_ver,
        sequence_no=seq_no,
        rotation_id=rotation_id,
        state=state,
        old_key_version=old_ver,
        new_key_version=new_ver,
        backup_key_version=bak_ver,
        old_key_fp_sha256=old_fp,
        new_key_fp_sha256=new_fp,
        actor_id=actor_id,
        started_at_utc=started_at_utc,
        updated_at_utc=updated_at_utc,
        last_error_code=last_error,
        journal_hmac_sha256=hmac_hex,
    )

    _, master = key_provider.get_backup_master_key(bak_ver)
    mac_key = derive_rotation_journal_key(
        backup_master_key=master,
        backup_key_version=bak_ver,
        rotation_id=journal.rotation_id,
    )
    if not verify_hmac_sha256_hex(
        mac_key,
        _canonical_journal_bytes(journal.to_auth_dict()),
        journal.journal_hmac_sha256,
    ):
        raise DekRotationError(
            "Rotation journal HMAC authentication failed (tampered or forged state).",
            error_code="ROTATION_JOURNAL_HMAC_INVALID",
        )
    return journal


class DekRotationManager:
    """Manages six-state encrypted DB DEK rotation, audit consistency, and crash recovery."""

    def __init__(
        self,
        *,
        environment: EnvironmentMode,
        db_path: Path,
        state_dir: Path,
        key_provider: KeyProvider,
        writer_coordinator: PrimaryWriterCoordinator | None = None,
    ) -> None:
        self._environment = environment
        self._db_path = db_path
        self._state_dir = state_dir
        self._key_provider = key_provider
        self._writer_coordinator = writer_coordinator or PrimaryWriterCoordinator()

    def _read_journal_at(self, state_dir_fd: int) -> DekRotationJournal | None:
        if ROTATION_JOURNAL_FILENAME not in set(os.listdir(state_dir_fd)):
            return None
        fd, _ = open_readonly_checked(state_dir_fd, ROTATION_JOURNAL_FILENAME)
        try:
            raw = os.read(fd, 16384)
        finally:
            os.close(fd)
        journal = _parse_and_verify_journal(raw, key_provider=self._key_provider)
        provider_meta = self._key_provider.load_rotation_metadata()
        if provider_meta is not None:
            prov_seq = provider_meta.get("sequence_no")
            if type(prov_seq) is int and journal.sequence_no < prov_seq:
                raise DekRotationError(
                    f"Stale rotation journal sequence_no={journal.sequence_no} < {prov_seq}.",
                    error_code="ROTATION_STALE_JOURNAL_SEQUENCE",
                )
        return journal

    def _write_journal_at(
        self,
        state_dir_fd: int,
        journal: DekRotationJournal,
    ) -> DekRotationJournal:
        signed, serialized = _sign_journal(journal, key_provider=self._key_provider)
        write_atomic_file_at(state_dir_fd, ROTATION_JOURNAL_FILENAME, serialized)
        self._key_provider.persist_rotation_metadata(signed.to_nonsecret_dict())
        return signed

    def get_current_journal(self) -> DekRotationJournal | None:
        """Read and authenticate current persisted rotation journal, or None."""
        fd = open_validated_directory_fd(
            self._state_dir,
            environment=self._environment,
            create_leaf=False,
        )
        try:
            return self._read_journal_at(fd)
        finally:
            os.close(fd)

    def _probe_key_opens_db(
        self,
        candidate_key: SecretBytes,
        *,
        check_integrity_and_fk: bool = True,
    ) -> bool:
        try:
            conn = open_encrypted_connection(
                self._db_path,
                candidate_key,
                readonly=True,
                enable_wal=False,
            )
            try:
                qc = conn.execute("PRAGMA quick_check;").fetchall()
                if len(qc) != 1 or str(qc[0][0]).lower() != "ok":
                    return False
                if check_integrity_and_fk:
                    ic = conn.execute("PRAGMA integrity_check;").fetchall()
                    if len(ic) != 1 or str(ic[0][0]).lower() != "ok":
                        return False
                    fk = conn.execute("PRAGMA foreign_key_check;").fetchall()
                    if fk:
                        return False
                return True
            finally:
                conn.close()
        except PersistenceError:
            return False

    def _inspect_db_rotation_state(self, key: SecretBytes) -> dict[str, Any] | None:
        try:
            conn = open_encrypted_connection(self._db_path, key, readonly=True, enable_wal=False)
        except PersistenceError:
            return None
        try:
            tbl = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='SYSTEM_STATE';"
            ).fetchone()
            if tbl is None:
                return None
            row = conn.execute(
                "SELECT value_json FROM SYSTEM_STATE WHERE key = 'dek_rotation_state';"
            ).fetchone()
            if row is None:
                return None
            parsed = json.loads(str(row[0]))
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
        finally:
            conn.close()

    def _record_audit_and_system_state(
        self,
        *,
        key: SecretBytes,
        journal: DekRotationJournal,
        action: str,
        outcome: str,
    ) -> None:
        conn = open_encrypted_connection(
            self._db_path,
            key,
            create_incremental_vacuum=False,
        )
        try:
            has_audit = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='AUDIT_LOGS';"
            ).fetchone()
            has_sys = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='SYSTEM_STATE';"
            ).fetchone()
            now_iso = datetime.now(tz=UTC).isoformat()
            state_doc = json.dumps(
                {
                    "rotation_id": journal.rotation_id,
                    "sequence_no": journal.sequence_no,
                    "state": journal.state.value,
                    "old_key_version": journal.old_key_version,
                    "new_key_version": journal.new_key_version,
                    "updated_at_utc": now_iso,
                },
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
            )
            idem_key = f"dekrot:{journal.rotation_id}:{action}"
            conn.execute("BEGIN IMMEDIATE;")
            try:
                if has_sys is not None:
                    conn.execute(
                        """
                        INSERT INTO SYSTEM_STATE (key, value_json, updated_at_utc)
                        VALUES ('dek_rotation_state', ?, ?)
                        ON CONFLICT(key) DO UPDATE SET
                            value_json = excluded.value_json,
                            updated_at_utc = excluded.updated_at_utc;
                        """,
                        (state_doc, now_iso),
                    )
                if has_audit is not None:
                    existing_audit = conn.execute(
                        "SELECT 1 FROM AUDIT_LOGS WHERE transition_idempotency_key = ?;",
                        (idem_key,),
                    ).fetchone()
                    if existing_audit is None:
                        conn.execute(
                            """
                            INSERT INTO AUDIT_LOGS (
                                event_id, transition_idempotency_key, timestamp_utc,
                                actor_id, actor_role, source_ip, action, target_id,
                                before_state_json, after_state_json, outcome
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """,
                            (
                                f"dekrot-{uuid.uuid4().hex}",
                                idem_key,
                                now_iso,
                                journal.actor_id,
                                "ADMIN_PARENT",
                                "local:cli",
                                action,
                                str(self._db_path.name),
                                json.dumps(
                                    {"key_version": journal.old_key_version},
                                    separators=(",", ":"),
                                ),
                                state_doc,
                                outcome,
                            ),
                        )
                conn.execute("COMMIT;")
            except Exception:
                with suppress(Exception):
                    conn.execute("ROLLBACK;")
                raise
            run_wal_checkpoint(conn, mode="TRUNCATE")
        finally:
            conn.close()

    def _next_journal(
        self,
        prev: DekRotationJournal,
        *,
        state: DekRotationState,
        old_key_version: int | None = None,
        new_key_version: int | None = None,
        old_key_fp_sha256: str | None = None,
        new_key_fp_sha256: str | None = None,
        last_error_code: str | None = None,
    ) -> DekRotationJournal:
        return DekRotationJournal(
            journal_version=JOURNAL_VERSION,
            sequence_no=prev.sequence_no + 1,
            rotation_id=prev.rotation_id,
            state=state,
            old_key_version=(
                prev.old_key_version if old_key_version is None else old_key_version
            ),
            new_key_version=(
                prev.new_key_version if new_key_version is None else new_key_version
            ),
            backup_key_version=prev.backup_key_version,
            old_key_fp_sha256=(
                prev.old_key_fp_sha256 if old_key_fp_sha256 is None else old_key_fp_sha256
            ),
            new_key_fp_sha256=(
                prev.new_key_fp_sha256 if new_key_fp_sha256 is None else new_key_fp_sha256
            ),
            actor_id=prev.actor_id,
            started_at_utc=prev.started_at_utc,
            updated_at_utc=datetime.now(tz=UTC).isoformat(),
            last_error_code=last_error_code,
        )

    def _enter_failed_recovery(
        self,
        state_dir_fd: int,
        journal: DekRotationJournal,
        error_code: str,
        reason: str,
    ) -> None:
        failed = self._next_journal(
            journal,
            state=DekRotationState.ROTATION_FAILED_RECOVERY_REQUIRED,
            last_error_code=error_code,
        )
        self._write_journal_at(state_dir_fd, failed)
        log_diagnostic(
            logging.getLogger("homeguard"),
            logging.ERROR,
            "dek_rotation_failed",
            fields={"outcome": "failed", "error_code": error_code},
        )
        raise DekRotationError(reason, error_code="ROTATION_FAILED_RECOVERY_REQUIRED")

    def _advance_from_rekey_applied(
        self,
        *,
        state_dir_fd: int,
        journal: DekRotationJournal,
        old_dek: SecretBytes,
        new_dek: SecretBytes,
        observed: list[DekRotationState],
        stop_after_state: DekRotationState | None = None,
        before_audit_hook: Callable[[DekRotationState], None] | None = None,
        before_retire_hook: Callable[[DekRotationState], None] | None = None,
        after_retire_hook: Callable[[DekRotationState], None] | None = None,
    ) -> DekRotationJournal:
        current = journal

        if current.state == DekRotationState.REKEY_APPLIED_UNVERIFIED:
            new_ok = self._probe_key_opens_db(new_dek, check_integrity_and_fk=True)
            old_ok = self._probe_key_opens_db(old_dek, check_integrity_and_fk=False)
            if not new_ok and not old_ok:
                self._enter_failed_recovery(
                    state_dir_fd,
                    current,
                    "ROTATION_NEITHER_KEY_WORKS",
                    "Post-rekey probe failed: neither old nor new DEK opens database.",
                )
            if new_ok and old_ok:
                self._enter_failed_recovery(
                    state_dir_fd,
                    current,
                    "ROTATION_BOTH_KEYS_WORK",
                    "Post-rekey probe detected old DEK still decrypts database.",
                )
            if old_ok and not new_ok:
                self._enter_failed_recovery(
                    state_dir_fd,
                    current,
                    "ROTATION_REGRESSION_OLD_ONLY",
                    "Post-rekey probe detected database still uses old DEK.",
                )

            if before_audit_hook is not None:
                before_audit_hook(current.state)

            current = self._next_journal(
                current,
                state=DekRotationState.AUDIT_AND_STATE_COMMITTED,
            )
            self._record_audit_and_system_state(
                key=new_dek,
                journal=current,
                action="DEK_ROTATION_COMMITTED",
                outcome="SUCCEEDED",
            )
            current = self._write_journal_at(state_dir_fd, current)
            observed.append(DekRotationState.AUDIT_AND_STATE_COMMITTED)
            if stop_after_state == DekRotationState.AUDIT_AND_STATE_COMMITTED:
                raise DekRotationError(
                    "Simulated crash after AUDIT_AND_STATE_COMMITTED.",
                    error_code="ROTATION_INTERRUPTED",
                )

        if current.state == DekRotationState.AUDIT_AND_STATE_COMMITTED:
            if not self._probe_key_opens_db(new_dek, check_integrity_and_fk=True) or (
                self._probe_key_opens_db(old_dek, check_integrity_and_fk=False)
            ):
                self._enter_failed_recovery(
                    state_dir_fd,
                    current,
                    "ROTATION_POST_AUDIT_VERIFY_FAILED",
                    "Independent verification after audit commit failed.",
                )
            if self._key_provider.get_primary_dek_version() != current.new_key_version:
                self._key_provider.promote_staged_dek(current.new_key_version)

            current = self._next_journal(
                current,
                state=DekRotationState.ROTATION_VERIFIED_AWAITING_RETIRE,
            )
            self._record_audit_and_system_state(
                key=new_dek,
                journal=current,
                action="DEK_ROTATED",
                outcome="SUCCEEDED",
            )
            current = self._write_journal_at(state_dir_fd, current)
            observed.append(DekRotationState.ROTATION_VERIFIED_AWAITING_RETIRE)
            if before_retire_hook is not None:
                before_retire_hook(DekRotationState.ROTATION_VERIFIED_AWAITING_RETIRE)
            if stop_after_state == DekRotationState.ROTATION_VERIFIED_AWAITING_RETIRE:
                raise DekRotationError(
                    "Simulated crash after ROTATION_VERIFIED_AWAITING_RETIRE.",
                    error_code="ROTATION_INTERRUPTED",
                )

        if current.state == DekRotationState.ROTATION_VERIFIED_AWAITING_RETIRE:
            if self._key_provider.get_primary_dek_version() != current.new_key_version:
                self._key_provider.promote_staged_dek(current.new_key_version)
            auth = build_retirement_authorization(
                rotation_id=current.rotation_id,
                old_key_version=current.old_key_version,
                new_key_version=current.new_key_version,
                sequence_no=current.sequence_no,
                old_dek=old_dek,
                new_dek=new_dek,
            )
            self._key_provider.retire_old_dek(
                current.old_key_version,
                authorization=auth,
            )
            if after_retire_hook is not None:
                after_retire_hook(current.state)

            # Step 14: verify active new DEK remains usable after retiring old key.
            if not self._probe_key_opens_db(new_dek, check_integrity_and_fk=True):
                self._enter_failed_recovery(
                    state_dir_fd,
                    current,
                    "ROTATION_FINAL_VERIFY_FAILED",
                    "New DEK usability verification failed after retirement.",
                )

            current = self._next_journal(
                current,
                state=DekRotationState.IDLE,
                old_key_version=current.new_key_version,
                new_key_version=current.new_key_version,
                old_key_fp_sha256=current.new_key_fp_sha256,
                new_key_fp_sha256=current.new_key_fp_sha256,
            )
            self._record_audit_and_system_state(
                key=new_dek,
                journal=current,
                action="DEK_OLD_KEY_RETIRED",
                outcome="SUCCEEDED",
            )
            current = self._write_journal_at(state_dir_fd, current)
            observed.append(DekRotationState.IDLE)

        return current

    def rotate_primary_dek(
        self,
        new_dek: SecretBytes | bytes | None = None,
        *,
        actor_id: str,
        stop_after_state: DekRotationState | None = None,
        before_stage_hook: Callable[[], None] | None = None,
        after_stage_hook: Callable[[int], None] | None = None,
        before_rekey_hook: Callable[[], None] | None = None,
        during_rekey_hook: Callable[[], None] | None = None,
        before_audit_hook: Callable[[DekRotationState], None] | None = None,
        before_retire_hook: Callable[[DekRotationState], None] | None = None,
        after_retire_hook: Callable[[DekRotationState], None] | None = None,
    ) -> DekRotationResult:
        """Execute verified six-state DEK rotation workflow from IDLE to IDLE."""
        caps = self._key_provider.get_capabilities()
        if not caps.supports_staged_rotation:
            raise DekRotationError(
                f"KeyProvider '{caps.provider_name}' does not support staged rotation.",
                error_code="ROTATION_PROVIDER_UNSUPPORTED",
            )

        observed: list[DekRotationState] = []
        state_dir_fd = open_validated_directory_fd(
            self._state_dir,
            environment=self._environment,
            create_leaf=True,
        )
        try:
            with (
                directory_lock(state_dir_fd, label="rotation_state_dir"),
                self._writer_coordinator.acquire(),
            ):
                existing = self._read_journal_at(state_dir_fd)
                if existing is not None and existing.state != DekRotationState.IDLE:
                    raise DekRotationError(
                        f"Cannot start DEK rotation while state={existing.state.value}.",
                        error_code="ROTATION_IN_PROGRESS_OR_FAILED",
                    )
                prev_seq = existing.sequence_no if existing is not None else 0

                old_ver = self._key_provider.get_primary_dek_version()
                old_dek = self._key_provider.get_primary_dek()
                bak_ver, _ = self._key_provider.get_backup_master_key()

                # Pre-check DB integrity & quiesce WAL before generating/staging new key.
                if before_stage_hook is not None:
                    before_stage_hook()
                pre_conn = open_encrypted_connection(
                    self._db_path, old_dek, create_incremental_vacuum=False
                )
                try:
                    qc = pre_conn.execute("PRAGMA quick_check;").fetchall()
                    if len(qc) != 1 or str(qc[0][0]).lower() != "ok":
                        raise DekRotationError(
                            "Pre-rotation database quick_check failed.",
                            error_code="ROTATION_PRECHECK_FAILED",
                        )
                    run_wal_checkpoint(pre_conn, mode="TRUNCATE")
                finally:
                    pre_conn.close()

                candidate_dek = (
                    SecretBytes(os.urandom(KEY_BYTES)) if new_dek is None else new_dek
                )
                new_ver = old_ver + 1
                self._key_provider.stage_primary_dek(candidate_dek, target_version=new_ver)
                staged = self._key_provider.get_staged_primary_dek(new_ver)
                assert staged is not None
                _, staged_dek = staged
                if after_stage_hook is not None:
                    after_stage_hook(new_ver)

                now_iso = datetime.now(tz=UTC).isoformat()
                rotation_id = f"rot-{uuid.uuid4().hex[:16]}"
                observed.append(DekRotationState.IDLE)

                journal = DekRotationJournal(
                    journal_version=JOURNAL_VERSION,
                    sequence_no=prev_seq + 1,
                    rotation_id=rotation_id,
                    state=DekRotationState.PENDING_REKEY,
                    old_key_version=old_ver,
                    new_key_version=new_ver,
                    backup_key_version=bak_ver,
                    old_key_fp_sha256=key_fingerprint_sha256(old_dek),
                    new_key_fp_sha256=key_fingerprint_sha256(staged_dek),
                    actor_id=actor_id,
                    started_at_utc=now_iso,
                    updated_at_utc=now_iso,
                )
                journal = self._write_journal_at(state_dir_fd, journal)
                observed.append(DekRotationState.PENDING_REKEY)
                if stop_after_state == DekRotationState.PENDING_REKEY:
                    raise DekRotationError(
                        "Simulated crash after PENDING_REKEY.",
                        error_code="ROTATION_INTERRUPTED",
                    )

                if before_rekey_hook is not None:
                    before_rekey_hook()

                rekey_conn = open_encrypted_connection(
                    self._db_path, old_dek, create_incremental_vacuum=False
                )
                try:
                    if during_rekey_hook is not None:
                        during_rekey_hook()
                    raw_hex = staged_dek.get_secret_value().hex()
                    rekey_conn.execute(f"PRAGMA rekey = \"x'{raw_hex}'\";")
                    run_wal_checkpoint(rekey_conn, mode="TRUNCATE")
                finally:
                    rekey_conn.close()

                journal = self._next_journal(
                    journal,
                    state=DekRotationState.REKEY_APPLIED_UNVERIFIED,
                )
                journal = self._write_journal_at(state_dir_fd, journal)
                observed.append(DekRotationState.REKEY_APPLIED_UNVERIFIED)
                if stop_after_state == DekRotationState.REKEY_APPLIED_UNVERIFIED:
                    raise DekRotationError(
                        "Simulated crash after REKEY_APPLIED_UNVERIFIED.",
                        error_code="ROTATION_INTERRUPTED",
                    )

                final_journal = self._advance_from_rekey_applied(
                    state_dir_fd=state_dir_fd,
                    journal=journal,
                    old_dek=old_dek,
                    new_dek=staged_dek,
                    observed=observed,
                    stop_after_state=stop_after_state,
                    before_audit_hook=before_audit_hook,
                    before_retire_hook=before_retire_hook,
                    after_retire_hook=after_retire_hook,
                )

            log_diagnostic(
                logging.getLogger("homeguard"),
                logging.INFO,
                "db_key_rotated",
                fields={"key_version": new_ver, "outcome": "succeeded"},
            )
            return DekRotationResult(
                rotation_id=final_journal.rotation_id,
                old_key_version=old_ver,
                new_key_version=new_ver,
                observed_states=tuple(observed),
                final_state=final_journal.state,
                sequence_no=final_journal.sequence_no,
            )
        finally:
            os.close(state_dir_fd)

    def reconcile_dek_rotation(
        self,
        *,
        key_probe_override: Callable[[SecretBytes, SecretBytes], tuple[bool, bool]] | None = None,
    ) -> DekRotationRecoveryResult:
        """Idempotently recover interrupted DEK rotation across all 4 key probe outcomes."""
        state_dir_fd = open_validated_directory_fd(
            self._state_dir,
            environment=self._environment,
            create_leaf=True,
        )
        try:
            with (
                directory_lock(state_dir_fd, label="rotation_state_dir"),
                self._writer_coordinator.acquire(),
            ):
                journal = self._read_journal_at(state_dir_fd)
                if journal is None or journal.state == DekRotationState.IDLE:
                    active_ver, staged_ver = self._key_provider.recover_key_state()
                    if staged_ver is not None:
                        active_dek = self._key_provider.get_primary_dek_by_version(active_ver)
                        staged_entry = self._key_provider.get_staged_primary_dek(staged_ver)
                        active_ok = self._probe_key_opens_db(
                            active_dek, check_integrity_and_fk=False
                        )
                        staged_ok = (
                            self._probe_key_opens_db(staged_entry[1], check_integrity_and_fk=False)
                            if staged_entry is not None
                            else False
                        )
                        if staged_ok and not active_ok:
                            raise DekRotationError(
                                "Orphan staged DEK unlocks DB without rotation journal; "
                                "recovery required.",
                                error_code="ROTATION_FAILED_RECOVERY_REQUIRED",
                            )
                        self._key_provider.discard_staged_dek(staged_ver)
                        log_diagnostic(
                            logging.getLogger("homeguard"),
                            logging.INFO,
                            "dek_rotation_recovered",
                            fields={"key_version": active_ver, "outcome": "recovered"},
                        )
                        return DekRotationRecoveryResult(
                            probe_classification="staged-orphan-cleared",
                            recovered=True,
                            final_state=DekRotationState.IDLE,
                            active_key_version=active_ver,
                        )
                    return DekRotationRecoveryResult(
                        probe_classification="idle",
                        recovered=True,
                        final_state=DekRotationState.IDLE,
                        active_key_version=active_ver,
                    )
                if journal.state == DekRotationState.ROTATION_FAILED_RECOVERY_REQUIRED:
                    raise DekRotationError(
                        "Database is in ROTATION_FAILED_RECOVERY_REQUIRED; recovery needed.",
                        error_code="ROTATION_FAILED_RECOVERY_REQUIRED",
                    )

                slot_err: PersistenceError | None = None
                try:
                    old_dek = self._key_provider.get_primary_dek_by_version(journal.old_key_version)
                    new_dek = self._key_provider.get_primary_dek_by_version(journal.new_key_version)
                except PersistenceError as exc:
                    slot_err = exc
                if slot_err is not None:
                    self._enter_failed_recovery(
                        state_dir_fd,
                        journal,
                        "ROTATION_KEY_SLOT_MISSING",
                        f"Missing required DEK slot during crash recovery: {slot_err}",
                    )

                if (
                    key_fingerprint_sha256(old_dek) != journal.old_key_fp_sha256
                    or key_fingerprint_sha256(new_dek) != journal.new_key_fp_sha256
                ):
                    self._enter_failed_recovery(
                        state_dir_fd,
                        journal,
                        "ROTATION_FINGERPRINT_MISMATCH",
                        "Retained DEK fingerprints do not match interrupted rotation journal.",
                    )

                if key_probe_override is not None:
                    old_ok, new_ok = key_probe_override(old_dek, new_dek)
                else:
                    old_ok = self._probe_key_opens_db(old_dek)
                    new_ok = self._probe_key_opens_db(new_dek)

                if old_ok and new_ok:
                    # Inspect committed DB rotation stage before locking down into recovery mode.
                    _ = self._inspect_db_rotation_state(new_dek) or self._inspect_db_rotation_state(
                        old_dek
                    )
                    self._enter_failed_recovery(
                        state_dir_fd,
                        journal,
                        "ROTATION_BOTH_KEYS_WORK",
                        "Recovery probe both-work anomaly: old and new DEK both unlock DB.",
                    )
                if not old_ok and not new_ok:
                    self._enter_failed_recovery(
                        state_dir_fd,
                        journal,
                        "ROTATION_NEITHER_KEY_WORKS",
                        "Recovery probe neither-work anomaly: restore from encrypted backup.",
                    )

                if old_ok and not new_ok:
                    if journal.state == DekRotationState.PENDING_REKEY:
                        self._key_provider.discard_staged_dek(journal.new_key_version)
                        aborted = self._next_journal(
                            journal,
                            state=DekRotationState.IDLE,
                            old_key_version=journal.old_key_version,
                            new_key_version=journal.old_key_version,
                            old_key_fp_sha256=journal.old_key_fp_sha256,
                            new_key_fp_sha256=journal.old_key_fp_sha256,
                            last_error_code="ROTATION_ABORTED_PRE_REKEY",
                        )
                        self._record_audit_and_system_state(
                            key=old_dek,
                            journal=aborted,
                            action="DEK_ROTATION_ABORTED",
                            outcome="RECOVERED",
                        )
                        self._write_journal_at(state_dir_fd, aborted)
                        log_diagnostic(
                            logging.getLogger("homeguard"),
                            logging.INFO,
                            "dek_rotation_recovered",
                            fields={
                                "key_version": journal.old_key_version,
                                "outcome": "recovered",
                            },
                        )
                        return DekRotationRecoveryResult(
                            probe_classification="old-only",
                            recovered=True,
                            final_state=DekRotationState.IDLE,
                            active_key_version=journal.old_key_version,
                        )
                    self._enter_failed_recovery(
                        state_dir_fd,
                        journal,
                        "ROTATION_UNEXPECTED_OLD_ONLY",
                        (
                            "Database unlocked only by old key unexpectedly "
                            f"during state={journal.state.value}."
                        ),
                    )

                # new_ok and not old_ok (new-only): inspect DB state & resume cleanly forward.
                db_state = self._inspect_db_rotation_state(new_dek)
                if db_state is not None:
                    db_seq = db_state.get("sequence_no")
                    if type(db_seq) is int and db_seq > journal.sequence_no:
                        self._enter_failed_recovery(
                            state_dir_fd,
                            journal,
                            "ROTATION_STALE_JOURNAL_SEQUENCE",
                            "Persisted DB rotation sequence exceeds journal sequence.",
                        )

                resumed = journal
                observed: list[DekRotationState] = [resumed.state]
                if resumed.state == DekRotationState.PENDING_REKEY:
                    resumed = self._next_journal(
                        resumed,
                        state=DekRotationState.REKEY_APPLIED_UNVERIFIED,
                    )
                    resumed = self._write_journal_at(state_dir_fd, resumed)
                    observed.append(DekRotationState.REKEY_APPLIED_UNVERIFIED)

                final_j = self._advance_from_rekey_applied(
                    state_dir_fd=state_dir_fd,
                    journal=resumed,
                    old_dek=old_dek,
                    new_dek=new_dek,
                    observed=observed,
                )
                log_diagnostic(
                    logging.getLogger("homeguard"),
                    logging.INFO,
                    "dek_rotation_recovered",
                    fields={
                        "key_version": final_j.new_key_version,
                        "outcome": "recovered",
                    },
                )
                return DekRotationRecoveryResult(
                    probe_classification="new-only",
                    recovered=True,
                    final_state=final_j.state,
                    active_key_version=self._key_provider.get_primary_dek_version(),
                )
        finally:
            os.close(state_dir_fd)


__all__ = [
    "JOURNAL_VERSION",
    "LOCK_FILENAME",
    "ROTATION_JOURNAL_FILENAME",
    "DekRotationJournal",
    "DekRotationManager",
    "DekRotationRecoveryResult",
    "DekRotationResult",
    "DekRotationState",
    "key_fingerprint_sha256",
]
