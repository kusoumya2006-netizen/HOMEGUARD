"""Encrypted SQLCipher backup export, 10-step consistency verification, restore, & pruning."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import stat
import time
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.backup_metadata import (
    BackupMetadata,
    build_signed_metadata,
    parse_metadata_strict,
    verify_metadata_hmac,
)
from homeguard.persistence.connection import (
    SQLITE_PLAINTEXT_HEADER,
    PrimaryWriterCoordinator,
    SqlCipherConnection,
    assert_not_plaintext_sqlite,
    format_raw_hex_key,
    open_encrypted_connection,
    run_wal_checkpoint,
)
from homeguard.persistence.errors import (
    BackupBusyError,
    BackupError,
    BackupMetadataError,
    BackupVerificationError,
    PersistenceError,
)
from homeguard.persistence.fs_security import (
    LOCK_FILENAME,
    FileIdentity,
    directory_lock,
    file_identity_from_stat,
    fsync_dir_fd,
    fsync_fd_strict,
    link_no_replace,
    measure_filesystem_usage_ratio,
    open_readonly_checked,
    open_validated_directory_fd,
    rename_at,
    sync_and_open_readonly,
    unlink_if_exists_at,
    write_atomic_file_at,
)
from homeguard.persistence.keys import (
    KDF_SALT_BYTES,
    KeyProvider,
    compute_hmac_sha256_hex,
    derive_backup_keys,
    derive_restore_marker_key,
    verify_hmac_sha256_hex,
)
from homeguard.persistence.migrations import (
    EXPECTED_CORE_TABLES,
    LATEST_SCHEMA_VERSION,
    get_schema_version,
)
from homeguard.persistence.privacy import ScrubResult, scrub_expired_transcripts

_CHUNK_SIZE = 65536
_MAX_METADATA_BYTES = 65536
_PRUNE_THRESHOLD_RATIO = 0.85
_CRITICAL_SPACE_RATIO = 0.98
_FUTURE_CLOCK_SKEW = timedelta(seconds=300)
_DEFAULT_MAX_PRUNE_SECONDS = 10.0
_QUARANTINE_DIRNAME = ".quarantine"
_SIDE_SUFFIXES: tuple[str, ...] = ("", "-wal", "-shm", "-journal")
RESTORE_MARKER_VERSION = 1
_HEX64_CHARS: frozenset[str] = frozenset("0123456789abcdef")
_EXPECTED_MARKER_AUTH_KEYS: frozenset[str] = frozenset(
    {
        "marker_version",
        "sequence_no",
        "op_id",
        "state",
        "target_name",
        "backup_id",
        "backup_key_version",
        "target_tmp_name",
        "backup_prefix",
        "expected_sha256",
        "updated_at_utc",
    }
)
_EXPECTED_MARKER_ALL_KEYS: frozenset[str] = _EXPECTED_MARKER_AUTH_KEYS | frozenset(
    {"marker_hmac_sha256"}
)


def _canonical_marker_bytes(auth_obj: dict[str, Any]) -> bytes:
    return json.dumps(
        auth_obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def _build_signed_restore_marker(
    *,
    op_id: str,
    state: str,
    sequence_no: int,
    target_name: str,
    backup_id: str,
    backup_key_version: int,
    target_tmp_name: str,
    backup_prefix: str,
    expected_sha256: str,
    key_provider: KeyProvider,
) -> bytes:
    auth_obj: dict[str, Any] = {
        "marker_version": RESTORE_MARKER_VERSION,
        "sequence_no": sequence_no,
        "op_id": op_id,
        "state": state,
        "target_name": target_name,
        "backup_id": backup_id,
        "backup_key_version": backup_key_version,
        "target_tmp_name": target_tmp_name,
        "backup_prefix": backup_prefix,
        "expected_sha256": expected_sha256,
        "updated_at_utc": datetime.now(tz=UTC).isoformat(),
    }
    ver, master_key = key_provider.get_backup_master_key(backup_key_version)
    if ver != backup_key_version:
        raise BackupVerificationError(
            "Restore marker backup key version mismatch.",
            error_code="RESTORE_MARKER_KEY_MISMATCH",
        )
    mac_key = derive_restore_marker_key(
        backup_master_key=master_key,
        backup_key_version=ver,
        db_name=target_name,
    )
    full_doc = dict(auth_obj)
    full_doc["marker_hmac_sha256"] = compute_hmac_sha256_hex(
        mac_key, _canonical_marker_bytes(auth_obj)
    )
    return (
        json.dumps(
            full_doc,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("ascii")


def _parse_and_verify_restore_marker(
    raw: bytes,
    *,
    expected_target_name: str,
    key_provider: KeyProvider,
) -> dict[str, Any]:
    def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj: dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise BackupVerificationError(
                    "Duplicate key in restore activation marker.",
                    error_code="RESTORE_MARKER_INVALID",
                )
            obj[k] = v
        return obj

    def _no_nan(tok: str) -> Any:
        raise BackupVerificationError(
            f"Invalid JSON constant '{tok}' in restore activation marker.",
            error_code="RESTORE_MARKER_INVALID",
        )

    try:
        parsed = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_no_dups,
            parse_constant=_no_nan,
        )
    except BackupVerificationError:
        raise
    except Exception as exc:
        raise BackupVerificationError(
            f"Malformed restore activation marker JSON: {exc}",
            error_code="RESTORE_MARKER_INVALID",
        ) from exc

    if not isinstance(parsed, dict) or frozenset(parsed.keys()) != _EXPECTED_MARKER_ALL_KEYS:
        raise BackupVerificationError(
            "Restore activation marker key set mismatch.",
            error_code="RESTORE_MARKER_INVALID",
        )

    if (
        type(parsed["marker_version"]) is not int
        or parsed["marker_version"] != RESTORE_MARKER_VERSION
    ):
        raise BackupVerificationError(
            "Unsupported restore activation marker_version.",
            error_code="RESTORE_MARKER_INVALID",
        )

    state = parsed["state"]
    seq_no = parsed["sequence_no"]
    if state not in ("ACTIVATING", "ACTIVATED") or type(seq_no) is not int:
        raise BackupVerificationError(
            "Invalid state or sequence_no in restore activation marker.",
            error_code="RESTORE_MARKER_INVALID",
        )
    if (state == "ACTIVATING" and seq_no != 1) or (state == "ACTIVATED" and seq_no != 2):
        raise BackupVerificationError(
            f"Restore marker sequence mismatch for state={state} (sequence_no={seq_no}).",
            error_code="RESTORE_MARKER_STALE_SEQUENCE",
        )

    target_name = parsed["target_name"]
    backup_id = parsed["backup_id"]
    backup_key_version = parsed["backup_key_version"]
    op_id = parsed["op_id"]
    target_tmp_name = parsed["target_tmp_name"]
    backup_prefix = parsed["backup_prefix"]
    expected_sha256 = parsed["expected_sha256"]
    updated_at_utc = parsed["updated_at_utc"]
    marker_hmac = parsed["marker_hmac_sha256"]

    if (
        type(backup_key_version) is not int
        or backup_key_version < 1
        or type(target_name) is not str
        or target_name != expected_target_name
        or type(backup_id) is not str
        or not backup_id.strip()
        or any(ch in backup_id for ch in ("/", "\\", "\x00"))
        or type(op_id) is not str
        or not op_id.strip()
        or type(target_tmp_name) is not str
        or target_tmp_name != f".{expected_target_name}.restore-{op_id}.tmp"
        or type(backup_prefix) is not str
        or backup_prefix != f".{expected_target_name}.pre_restore.{op_id}"
        or type(expected_sha256) is not str
        or len(expected_sha256) != 64
        or any(ch not in _HEX64_CHARS for ch in expected_sha256)
        or type(marker_hmac) is not str
        or len(marker_hmac) != 64
        or any(ch not in _HEX64_CHARS for ch in marker_hmac)
        or type(updated_at_utc) is not str
    ):
        raise BackupVerificationError(
            "Restore activation marker failed field or identity validation.",
            error_code="RESTORE_MARKER_INVALID",
        )
    try:
        parsed_dt = datetime.fromisoformat(updated_at_utc.replace("Z", "+00:00"))
    except ValueError as exc:
        raise BackupVerificationError(
            "Restore activation marker has invalid updated_at_utc timestamp.",
            error_code="RESTORE_MARKER_INVALID",
        ) from exc
    if parsed_dt.tzinfo is None:
        raise BackupVerificationError(
            "Restore activation marker updated_at_utc must be timezone-aware.",
            error_code="RESTORE_MARKER_INVALID",
        )

    _, master_key = key_provider.get_backup_master_key(backup_key_version)
    mac_key = derive_restore_marker_key(
        backup_master_key=master_key,
        backup_key_version=backup_key_version,
        db_name=expected_target_name,
    )
    auth_obj = {k: parsed[k] for k in _EXPECTED_MARKER_AUTH_KEYS}
    if not verify_hmac_sha256_hex(mac_key, _canonical_marker_bytes(auth_obj), marker_hmac):
        raise BackupVerificationError(
            "Restore activation marker HMAC authentication failed.",
            error_code="RESTORE_MARKER_HMAC_INVALID",
        )
    return parsed


@dataclass(frozen=True, slots=True)
class BackupArtifact:
    """Published immutable encrypted backup artifact and authenticated metadata."""

    backup_id: str
    payload_path: Path
    metadata_path: Path
    metadata: BackupMetadata
    scrub_result: ScrubResult


@dataclass(frozen=True, slots=True)
class BackupVerificationReport:
    """Result of full pre-decrypt metadata HMAC + SHA-256 + SQLCipher verification."""

    backup_id: str
    verified: bool
    metadata: BackupMetadata
    sqlcipher_version: str
    schema_version: int


@dataclass(frozen=True, slots=True)
class RestoreResult:
    """Result of verified encrypted backup restoration."""

    backup_id: str
    restored_db_path: Path
    schema_version: int


@dataclass(frozen=True, slots=True)
class PruneReport:
    """Summary of backup orphan cleanup, quarantine, 7-day expiry, and >85% pruning."""

    removed_orphans: tuple[str, ...]
    quarantined_corrupt: tuple[str, ...]
    pruned_backups: tuple[str, ...]
    retained_backups: tuple[str, ...]
    disk_usage_ratio_before: float
    disk_usage_ratio_after: float
    no_verified_backup_remaining: bool = False
    failed_prune_deletions: tuple[str, ...] = ()
    future_timestamp_anomalies: tuple[str, ...] = ()
    budget_exhausted: bool = False


@dataclass(frozen=True, slots=True)
class RestoreRecoveryReport:
    """Result from startup reconciliation of an interrupted restore activation."""

    recovered: bool
    action_taken: str


def _hash_fd(fd: int) -> tuple[str, int]:
    os.lseek(fd, 0, os.SEEK_SET)
    hasher = hashlib.sha256()
    total = 0
    while True:
        chunk = os.read(fd, _CHUNK_SIZE)
        if not chunk:
            break
        hasher.update(chunk)
        total += len(chunk)
    return hasher.hexdigest(), total


def _exclusive_rw_flags() -> int:
    return (
        os.O_RDWR
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )


def _write_all_fd(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        n = os.write(fd, view[written:])
        if n <= 0:
            raise BackupError("Short write to backup descriptor.", error_code="BACKUP_WRITE_FAILED")
        written += n


def _stream_copy_hash_and_sync(src_fd: int, dst_fd: int, *, label: str) -> str:
    os.lseek(src_fd, 0, os.SEEK_SET)
    hasher = hashlib.sha256()
    while True:
        chunk = os.read(src_fd, _CHUNK_SIZE)
        if not chunk:
            break
        _write_all_fd(dst_fd, chunk)
        hasher.update(chunk)
    fsync_fd_strict(dst_fd, label=label)
    return hasher.hexdigest()


def _verify_sqlite_schema_and_integrity(
    conn: SqlCipherConnection,
    *,
    expected_schema_version: int | None = None,
) -> tuple[str, int]:
    row = conn.execute("PRAGMA cipher_version;").fetchone()
    cipher_version = str(row[0]).strip() if row and row[0] else ""
    if not cipher_version:
        raise BackupVerificationError("Backup SQLCipher cipher_version empty.")

    ic_rows = conn.execute("PRAGMA integrity_check;").fetchall()
    if len(ic_rows) != 1 or str(ic_rows[0][0]).lower() != "ok":
        raise BackupVerificationError(
            f"Backup PRAGMA integrity_check failed: {ic_rows}",
            error_code="BACKUP_INTEGRITY_FAILED",
        )

    fk_rows = conn.execute("PRAGMA foreign_key_check;").fetchall()
    if fk_rows:
        raise BackupVerificationError(
            f"Backup PRAGMA foreign_key_check detected violations ({len(fk_rows)}).",
            error_code="BACKUP_FK_CHECK_FAILED",
        )

    schema_version = get_schema_version(conn)
    if expected_schema_version is not None and schema_version != expected_schema_version:
        raise BackupVerificationError(
            f"Backup schema_version={schema_version} != expected {expected_schema_version}.",
            error_code="BACKUP_SCHEMA_MISMATCH",
        )

    present_tables = {
        str(r[0])
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table';"
        ).fetchall()
    }
    missing_tables = [t for t in EXPECTED_CORE_TABLES if t not in present_tables]
    if missing_tables:
        raise BackupVerificationError(
            f"Backup missing core tables: {missing_tables}",
            error_code="BACKUP_MISSING_TABLES",
        )
    return cipher_version, schema_version


def _assert_no_staging_sidecars(staging_dir_fd: int, staged_name: str, phase: str) -> None:
    entries = set(os.listdir(staging_dir_fd))
    unexpected = sorted(entries - {LOCK_FILENAME, staged_name})
    if unexpected:
        raise BackupVerificationError(
            f"Unexpected staging files/sidecars during {phase}: {unexpected}",
            error_code="STAGING_SIDECAR_DETECTED",
        )


def _export_snapshot_candidate_1(
    export_conn: SqlCipherConnection,
    *,
    staging_path: Path,
    backup_db_key_literal: str,
    writer_coordinator: PrimaryWriterCoordinator,
    before_export_hook: Any | None = None,
) -> None:
    """Gate G3 Candidate 1: checkpoint -> ATTACH outside txn -> DEFERRED snapshot export."""
    with writer_coordinator.acquire():
        cp = run_wal_checkpoint(export_conn, mode="TRUNCATE")
        if cp.busy != 0:
            raise BackupBusyError(
                f"Primary DB WAL checkpoint busy (busy={cp.busy}, log={cp.log}); aborting backup."
            )
        if export_conn.in_transaction:
            raise BackupError(
                "Primary export connection entered unexpected transaction before ATTACH.",
                error_code="BACKUP_UNEXPECTED_TXN",
            )
        export_conn.execute(
            "ATTACH DATABASE ? AS backup_staging KEY ?;",
            (str(staging_path), backup_db_key_literal),
        )
        try:
            export_conn.execute("PRAGMA backup_staging.journal_mode = DELETE;")
            export_conn.execute("PRAGMA backup_staging.auto_vacuum = INCREMENTAL;")
        except Exception:
            with suppress(Exception):
                export_conn.execute("DETACH DATABASE backup_staging;")
            raise

    txn_started = False
    try:
        export_conn.execute("BEGIN DEFERRED;")
        txn_started = True
        export_conn.execute("SELECT 1 FROM main.schema_migrations LIMIT 1;").fetchone()
        if before_export_hook is not None:
            before_export_hook()
        export_conn.execute("SELECT sqlcipher_export('backup_staging');").fetchone()
        export_conn.execute("COMMIT;")
        txn_started = False
    except Exception:
        if txn_started:
            with suppress(Exception):
                export_conn.execute("ROLLBACK;")
        raise
    finally:
        with suppress(Exception):
            export_conn.execute("DETACH DATABASE backup_staging;")


class BackupService:
    """Orchestrates fail-closed encrypted backups, verification, restore, and pruning."""

    def __init__(
        self,
        *,
        environment: EnvironmentMode,
        db_path: Path,
        local_staging_dir: Path,
        backup_dir: Path,
        key_provider: KeyProvider,
        writer_coordinator: PrimaryWriterCoordinator | None = None,
    ) -> None:
        if local_staging_dir.resolve() == backup_dir.resolve():
            raise BackupError(
                "local_staging_dir and backup_dir MUST be distinct directories.",
                error_code="BACKUP_STAGING_DIR_CONFLICT",
            )
        self._environment = environment
        self._db_path = db_path
        self._local_staging_dir = local_staging_dir
        self._backup_dir = backup_dir
        self._key_provider = key_provider
        self._writer_coordinator = writer_coordinator or PrimaryWriterCoordinator()

    @property
    def backup_dir(self) -> Path:
        return self._backup_dir

    @property
    def local_staging_dir(self) -> Path:
        return self._local_staging_dir

    def create_backup(
        self,
        *,
        now_utc: datetime | None = None,
        before_export_hook: Any | None = None,
        before_publish_hook: Any | None = None,
        usage_ratio_provider: Callable[[int], float] | None = None,
        staging_usage_ratio_provider: Callable[[int], float] | None = None,
        critical_space_ratio: float = _CRITICAL_SPACE_RATIO,
    ) -> BackupArtifact:
        """Execute Phase A scrub + Phase B snapshot export + 10-step verified publication."""
        logger = logging.getLogger("homeguard")
        effective_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
        created_iso = effective_now.isoformat()
        backup_id = f"hg-{effective_now.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:12]}"
        staged_name = f"{backup_id}.staging.db"
        final_db_name = f"{backup_id}.db.enc"
        final_meta_name = f"{backup_id}.db.enc.meta.json"
        final_db_tmp = f".{backup_id}.db.enc.tmp"
        final_meta_tmp = f".{backup_id}.meta.tmp"

        staging_dir_fd = open_validated_directory_fd(
            self._local_staging_dir,
            environment=self._environment,
            create_leaf=True,
        )
        backup_dir_fd = -1
        ro_fd = -1
        export_conn: SqlCipherConnection | None = None
        verify_conn: SqlCipherConnection | None = None

        try:
            backup_dir_fd = open_validated_directory_fd(
                self._backup_dir,
                environment=self._environment,
                create_leaf=True,
            )
            with (
                directory_lock(staging_dir_fd, label="local_staging_dir"),
                directory_lock(backup_dir_fd, label="backup_dir"),
            ):
                # Clean stale staging leftovers and enforce >85% storage pressure relief if needed.
                for leftover in list(os.listdir(staging_dir_fd)):
                    if leftover != LOCK_FILENAME:
                        unlink_if_exists_at(staging_dir_fd, leftover)

                measure_fn = usage_ratio_provider or measure_filesystem_usage_ratio
                staging_measure_fn = staging_usage_ratio_provider or measure_fn
                if measure_fn(backup_dir_fd) > _PRUNE_THRESHOLD_RATIO:
                    self._cleanup_and_prune_locked(
                        staging_dir_fd=staging_dir_fd,
                        backup_dir_fd=backup_dir_fd,
                        now_utc=effective_now,
                        usage_ratio_provider=measure_fn,
                        warn_if_zero_verified=False,
                    )

                # Pre-export capacity checks across BOTH local_staging_dir and backup_dir.
                staging_ratio = staging_measure_fn(staging_dir_fd)
                backup_ratio = measure_fn(backup_dir_fd)
                if staging_ratio >= critical_space_ratio or backup_ratio >= critical_space_ratio:
                    raise BackupError(
                        "Insufficient filesystem headroom for backup export/publication "
                        f"(staging={staging_ratio:.3f}, backup={backup_ratio:.3f}).",
                        error_code="BACKUP_INSUFFICIENT_SPACE",
                    )
                db_bytes = self._db_path.stat().st_size if self._db_path.exists() else 0
                min_free_bytes = max(65536, db_bytes)
                for label_fs, fs_fd in (
                    ("local_staging_dir", staging_dir_fd),
                    ("backup_dir", backup_dir_fd),
                ):
                    try:
                        vfs = os.fstatvfs(fs_fd)
                    except OSError as exc:
                        raise BackupError(
                            f"fstatvfs failed on {label_fs} before export: {exc}",
                            error_code="BACKUP_STATVFS_FAILED",
                        ) from exc
                    avail_bytes = vfs.f_bavail * vfs.f_frsize
                    if avail_bytes < min_free_bytes:
                        raise BackupError(
                            f"Insufficient free bytes on {label_fs} "
                            f"({avail_bytes} < {min_free_bytes}).",
                            error_code="BACKUP_INSUFFICIENT_SPACE",
                        )

                primary_dek = self._key_provider.get_primary_dek()
                key_version, master_key = self._key_provider.get_backup_master_key()
                kdf_salt = os.urandom(KDF_SALT_BYTES)
                derived_keys = derive_backup_keys(
                    backup_master_key=master_key,
                    kdf_salt=kdf_salt,
                    key_version=key_version,
                    backup_id=backup_id,
                )

                # Phase A: Atomic pre-backup privacy-retention scrub + SYSTEM audit entry.
                export_conn = open_encrypted_connection(
                    self._db_path,
                    primary_dek,
                    create_incremental_vacuum=False,
                )
                scrub_result = scrub_expired_transcripts(
                    export_conn,
                    now_utc=effective_now,
                    writer_lock=self._writer_coordinator,
                    incremental_vacuum=True,
                )

                # Reserve exclusive 0600 staging placeholder via dir_fd before export.
                placeholder_fd = os.open(
                    staged_name, _exclusive_rw_flags(), 0o600, dir_fd=staging_dir_fd
                )
                os.close(placeholder_fd)

                staging_path = self._local_staging_dir / staged_name
                _export_snapshot_candidate_1(
                    export_conn,
                    staging_path=staging_path,
                    backup_db_key_literal=format_raw_hex_key(derived_keys.backup_db_key),
                    writer_coordinator=self._writer_coordinator,
                    before_export_hook=before_export_hook,
                )

                # Step 4: Explicitly close all export connections before sync/sidecar check.
                export_conn.close()
                export_conn = None

                # Step 5: Verify zero WAL/SHM/journal sidecars exist pre-sync.
                _assert_no_staging_sidecars(staging_dir_fd, staged_name, phase="pre-sync")

                # Step 6: Writable O_RDWR sync + F_FULLFSYNC, then separate O_RDONLY descriptor pin.
                ro_fd, st_init = sync_and_open_readonly(staging_dir_fd, staged_name)

                # Assert non-plaintext header directly from synchronized ro_fd.
                if os.pread(ro_fd, 16, 0) == SQLITE_PLAINTEXT_HEADER:
                    raise BackupVerificationError(
                        "Staged backup begins with plaintext SQLite header.",
                        error_code="BACKUP_PLAINTEXT_DETECTED",
                    )

                # Steps 7-8: Fresh independent ?mode=ro reopen using backup_db_key.
                verify_conn = open_encrypted_connection(
                    staging_path,
                    derived_keys.backup_db_key,
                    readonly=True,
                    enable_wal=False,
                )
                jm_row = verify_conn.execute("PRAGMA journal_mode;").fetchone()
                if jm_row is None or str(jm_row[0]).lower() != "delete":
                    raise BackupVerificationError(
                        f"Staged backup expected journal_mode=delete (got {jm_row}).",
                        error_code="BACKUP_JOURNAL_MODE_INVALID",
                    )
                av_row = verify_conn.execute("PRAGMA auto_vacuum;").fetchone()
                if av_row is None or int(av_row[0]) != 2:
                    raise BackupVerificationError(
                        f"Staged backup expected auto_vacuum=2 (got {av_row}).",
                        error_code="BACKUP_AUTO_VACUUM_INVALID",
                    )
                cipher_ver, schema_ver = _verify_sqlite_schema_and_integrity(
                    verify_conn,
                    expected_schema_version=LATEST_SCHEMA_VERSION,
                )
                verify_conn.close()
                verify_conn = None

                # Re-verify zero sidecars created by ?mode=ro reopen & pin identity.
                _assert_no_staging_sidecars(staging_dir_fd, staged_name, phase="post-verify")
                st_pinned: FileIdentity = file_identity_from_stat(os.fstat(ro_fd))
                if (st_pinned.st_dev, st_pinned.st_ino) != (st_init.st_dev, st_init.st_ino):
                    raise BackupVerificationError("Staged inode changed after verification reopen.")

                # Step 9: Compute final payload SHA-256 and canonical authenticated metadata.
                payload_sha256, payload_size = _hash_fd(ro_fd)
                if payload_size != st_pinned.st_size:
                    raise BackupVerificationError("Staged file size changed during hashing.")

                metadata, meta_bytes = build_signed_metadata(
                    derived_keys=derived_keys,
                    created_at_utc=created_iso,
                    sqlcipher_version=cipher_ver,
                    schema_version=schema_ver,
                    payload_filename=final_db_name,
                    payload_sha256=payload_sha256,
                    payload_size_bytes=payload_size,
                )

                # Step 10: Stream payload -> verify transferred hash + identity -> atomic os.link.
                tmp_flags = _exclusive_rw_flags()
                tmp_db_fd = os.open(final_db_tmp, tmp_flags, 0o600, dir_fd=backup_dir_fd)
                try:
                    transferred_sha256 = _stream_copy_hash_and_sync(
                        ro_fd, tmp_db_fd, label=final_db_tmp
                    )
                finally:
                    os.close(tmp_db_fd)

                if before_publish_hook is not None:
                    before_publish_hook(staging_path)

                st_after = file_identity_from_stat(os.fstat(ro_fd))
                os.close(ro_fd)
                ro_fd = -1
                if st_after != st_pinned:
                    raise BackupVerificationError(
                        "Staged backup modified mid-transfer (identity mismatch).",
                        error_code="BACKUP_TOCTOU_IDENTITY",
                    )
                if transferred_sha256 != payload_sha256:
                    raise BackupVerificationError(
                        "Transferred backup SHA-256 mismatch.",
                        error_code="BACKUP_TRANSFER_HASH_MISMATCH",
                    )

                link_no_replace(backup_dir_fd, final_db_tmp, final_db_name)
                fsync_dir_fd(backup_dir_fd, label="backup_dir payload link")
                unlink_if_exists_at(backup_dir_fd, final_db_tmp)
                fsync_dir_fd(backup_dir_fd, label="backup_dir payload tmp unlink")

                tmp_meta_fd = os.open(final_meta_tmp, tmp_flags, 0o600, dir_fd=backup_dir_fd)
                try:
                    _write_all_fd(tmp_meta_fd, meta_bytes)
                    fsync_fd_strict(tmp_meta_fd, label=final_meta_tmp)
                finally:
                    os.close(tmp_meta_fd)

                link_no_replace(backup_dir_fd, final_meta_tmp, final_meta_name)
                fsync_dir_fd(backup_dir_fd, label="backup_dir meta commit-point")
                unlink_if_exists_at(backup_dir_fd, final_meta_tmp)
                fsync_dir_fd(backup_dir_fd, label="backup_dir meta tmp unlink")

                unlink_if_exists_at(staging_dir_fd, staged_name)

                # Post-publication capacity check across both directories.
                post_backup_ratio = measure_fn(backup_dir_fd)
                post_staging_ratio = staging_measure_fn(staging_dir_fd)
                if (
                    post_backup_ratio > _PRUNE_THRESHOLD_RATIO
                    or post_staging_ratio > _PRUNE_THRESHOLD_RATIO
                ):
                    log_diagnostic(
                        logger,
                        logging.WARNING,
                        "db_storage_monitor",
                        fields={
                            "outcome": "degraded",
                            "error_code": "STORAGE_PRESSURE_POST_BACKUP",
                        },
                    )

            log_diagnostic(
                logger,
                logging.INFO,
                "db_backup_exported",
                fields={
                    "backup_id": backup_id,
                    "metadata_version": metadata.metadata_version,
                    "key_version": metadata.key_version,
                    "schema_version": metadata.schema_version,
                    "scrubbed_rows": scrub_result.scrubbed_rows,
                    "outcome": "succeeded",
                },
            )
            return BackupArtifact(
                backup_id=backup_id,
                payload_path=self._backup_dir / final_db_name,
                metadata_path=self._backup_dir / final_meta_name,
                metadata=metadata,
                scrub_result=scrub_result,
            )
        except Exception as exc:
            if verify_conn is not None:
                with suppress(Exception):
                    verify_conn.close()
            if export_conn is not None:
                with suppress(Exception):
                    export_conn.close()
            if ro_fd >= 0:
                with suppress(OSError):
                    os.close(ro_fd)
            if staging_dir_fd >= 0:
                unlink_if_exists_at(staging_dir_fd, staged_name)
            if backup_dir_fd >= 0:
                unlink_if_exists_at(backup_dir_fd, final_db_tmp)
                unlink_if_exists_at(backup_dir_fd, final_meta_tmp)
                # Remove unpublished orphan .db.enc only if commit point .meta.json wasn't written.
                if not (self._backup_dir / final_meta_name).exists():
                    unlink_if_exists_at(backup_dir_fd, final_db_name)
            err_code = exc.error_code if isinstance(exc, PersistenceError) else "BACKUP_FAILED"
            log_diagnostic(
                logger,
                logging.ERROR,
                "db_backup_exported",
                fields={
                    "backup_id": backup_id,
                    "outcome": "failed",
                    "error_code": err_code,
                },
            )
            if isinstance(exc, PersistenceError):
                raise
            raise BackupError(f"Backup export failed: {exc}", error_code=err_code) from exc
        finally:
            if staging_dir_fd >= 0:
                os.close(staging_dir_fd)
            if backup_dir_fd >= 0:
                os.close(backup_dir_fd)

    def _read_and_authenticate_backup(
        self,
        backup_dir_fd: int,
        backup_id: str,
    ) -> tuple[BackupMetadata, bytes]:
        """Parse metadata, authenticate HMAC, and verify payload SHA-256 BEFORE SQLCipher open."""
        meta_name = f"{backup_id}.db.enc.meta.json"
        meta_fd, st_meta = open_readonly_checked(backup_dir_fd, meta_name)
        try:
            if st_meta.st_size > _MAX_METADATA_BYTES:
                raise BackupMetadataError("Backup metadata exceeds maximum size limit.")
            raw_meta = os.read(meta_fd, _MAX_METADATA_BYTES + 1)
        finally:
            os.close(meta_fd)

        metadata = parse_metadata_strict(raw_meta)
        if metadata.backup_id != backup_id:
            raise BackupMetadataError(
                f"Metadata backup_id '{metadata.backup_id}' != requested '{backup_id}'."
            )
        derived_keys = verify_metadata_hmac(metadata, key_provider=self._key_provider)

        payload_fd, st_payload = open_readonly_checked(backup_dir_fd, metadata.payload_filename)
        try:
            if st_payload.st_size != metadata.payload_size_bytes:
                raise BackupVerificationError(
                    f"Backup size {st_payload.st_size} != expected {metadata.payload_size_bytes}.",
                    error_code="BACKUP_SIZE_MISMATCH",
                )
            actual_sha256, _ = _hash_fd(payload_fd)
        finally:
            os.close(payload_fd)

        if actual_sha256 != metadata.payload_sha256:
            raise BackupVerificationError(
                "Backup payload SHA-256 mismatch.",
                error_code="BACKUP_HASH_MISMATCH",
            )
        return metadata, derived_keys.backup_db_key.get_secret_value()

    def verify_backup(self, backup_id: str) -> BackupVerificationReport:
        """Authenticate metadata, hash payload, and verify encrypted SQLCipher integrity."""
        logger = logging.getLogger("homeguard")
        backup_dir_fd = open_validated_directory_fd(
            self._backup_dir,
            environment=self._environment,
            create_leaf=False,
        )
        try:
            with directory_lock(backup_dir_fd, label="backup_dir"):
                metadata, backup_db_key = self._read_and_authenticate_backup(
                    backup_dir_fd, backup_id
                )
                payload_path = self._backup_dir / metadata.payload_filename
                assert_not_plaintext_sqlite(payload_path)
                conn = open_encrypted_connection(
                    payload_path,
                    backup_db_key,
                    readonly=True,
                    enable_wal=False,
                )
                try:
                    cipher_ver, schema_ver = _verify_sqlite_schema_and_integrity(
                        conn,
                        expected_schema_version=metadata.schema_version,
                    )
                finally:
                    conn.close()

            log_diagnostic(
                logger,
                logging.INFO,
                "db_backup_verified",
                fields={
                    "backup_id": backup_id,
                    "metadata_version": metadata.metadata_version,
                    "key_version": metadata.key_version,
                    "schema_version": schema_ver,
                    "outcome": "succeeded",
                },
            )
            return BackupVerificationReport(
                backup_id=backup_id,
                verified=True,
                metadata=metadata,
                sqlcipher_version=cipher_ver,
                schema_version=schema_ver,
            )
        finally:
            os.close(backup_dir_fd)

    def reconcile_restore_activation(self, *, target_db_path: Path) -> RestoreRecoveryReport:
        """Recover cleanly from a crash during restore activation using destination marker."""
        logger = logging.getLogger("homeguard")
        target_parent_fd = open_validated_directory_fd(
            target_db_path.parent,
            environment=self._environment,
            create_leaf=False,
        )
        marker_name = f".{target_db_path.name}.restore-activating.json"
        stage_prefix = f".{target_db_path.name}.restore-"
        try:
            with (
                directory_lock(target_parent_fd, label="restore_target_dir"),
                self._writer_coordinator.acquire(),
            ):
                entries = set(os.listdir(target_parent_fd))
                if marker_name not in entries:
                    orphans = [
                        name
                        for name in sorted(entries)
                        if name.startswith(stage_prefix) and name.endswith(".tmp")
                    ]
                    if not orphans:
                        return RestoreRecoveryReport(recovered=False, action_taken="none")
                    for orphan_name in orphans:
                        unlink_if_exists_at(target_parent_fd, orphan_name)
                    fsync_dir_fd(target_parent_fd, label="restore orphan stage cleanup")
                    log_diagnostic(
                        logger,
                        logging.INFO,
                        "db_restore_recovered",
                        fields={"outcome": "succeeded", "phase": "cleaned_orphaned_stage"},
                    )
                    return RestoreRecoveryReport(
                        recovered=True, action_taken="cleaned_orphaned_stage"
                    )

                mfd, _ = open_readonly_checked(target_parent_fd, marker_name)
                try:
                    raw_marker = os.read(mfd, 32768)
                finally:
                    os.close(mfd)

                marker = _parse_and_verify_restore_marker(
                    raw_marker,
                    expected_target_name=target_db_path.name,
                    key_provider=self._key_provider,
                )
                state = str(marker["state"])
                target_name = str(marker["target_name"])
                target_tmp_name = str(marker["target_tmp_name"])
                backup_prefix = str(marker["backup_prefix"])
                expected_sha256 = str(marker["expected_sha256"])

                def _cleanup_pre_restore() -> None:
                    for suffix in _SIDE_SUFFIXES:
                        unlink_if_exists_at(target_parent_fd, f"{backup_prefix}{suffix}")

                if state == "ACTIVATED":
                    _cleanup_pre_restore()
                    unlink_if_exists_at(target_parent_fd, target_tmp_name)
                    unlink_if_exists_at(target_parent_fd, marker_name)
                    fsync_dir_fd(target_parent_fd, label="restore recovery activated")
                    log_diagnostic(
                        logger,
                        logging.INFO,
                        "db_restore_recovered",
                        fields={"outcome": "succeeded", "phase": "cleaned_stale_sidecars"},
                    )
                    return RestoreRecoveryReport(
                        recovered=True,
                        action_taken="cleaned_stale_sidecars",
                    )

                # ACTIVATING state: roll forward ONLY if target_tmp_name was consumed and
                # target_name exists matching expected_sha256.
                roll_forward = False
                if target_tmp_name not in entries and target_name in entries:
                    tfd, _ = open_readonly_checked(target_parent_fd, target_name)
                    try:
                        actual_sha, _ = _hash_fd(tfd)
                    finally:
                        os.close(tfd)
                    if actual_sha == expected_sha256:
                        roll_forward = True

                if roll_forward:
                    _cleanup_pre_restore()
                    unlink_if_exists_at(target_parent_fd, marker_name)
                    fsync_dir_fd(target_parent_fd, label="restore recovery forward")
                    log_diagnostic(
                        logger,
                        logging.INFO,
                        "db_restore_recovered",
                        fields={"outcome": "succeeded", "phase": "rolled_forward_verified"},
                    )
                    return RestoreRecoveryReport(
                        recovered=True,
                        action_taken="rolled_forward_verified",
                    )

                # Roll back preserved original DB and sidecars cleanly.
                current_entries = set(os.listdir(target_parent_fd))
                has_preserved = any(
                    f"{backup_prefix}{suffix}" in current_entries for suffix in _SIDE_SUFFIXES
                )
                if not has_preserved and target_tmp_name not in current_entries:
                    raise BackupVerificationError(
                        "Stale/replayed ACTIVATING restore marker has no stage or backup files.",
                        error_code="RESTORE_MARKER_STALE",
                    )
                for suffix in _SIDE_SUFFIXES:
                    bak_name = f"{backup_prefix}{suffix}"
                    if bak_name in current_entries:
                        rename_at(
                            target_parent_fd,
                            bak_name,
                            target_parent_fd,
                            f"{target_name}{suffix}",
                        )
                unlink_if_exists_at(target_parent_fd, target_tmp_name)
                unlink_if_exists_at(target_parent_fd, marker_name)
                fsync_dir_fd(target_parent_fd, label="restore recovery rollback")
                log_diagnostic(
                    logger,
                    logging.INFO,
                    "db_restore_recovered",
                    fields={"outcome": "succeeded", "phase": "rolled_back_to_previous"},
                )
                return RestoreRecoveryReport(
                    recovered=True,
                    action_taken="rolled_back_to_previous",
                )
        finally:
            os.close(target_parent_fd)

    def restore_backup(
        self,
        backup_id: str,
        *,
        target_db_path: Path,
        before_activate_hook: Any | None = None,
        after_activate_hook: Any | None = None,
        stage_hook: Callable[[str], None] | None = None,
    ) -> RestoreResult:
        """Verify, rekey, stage on destination FS, preserve prior DB, & activate atomically."""
        logger = logging.getLogger("homeguard")
        backup_dir_fd = open_validated_directory_fd(
            self._backup_dir,
            environment=self._environment,
            create_leaf=False,
        )
        staging_dir_fd = open_validated_directory_fd(
            self._local_staging_dir,
            environment=self._environment,
            create_leaf=True,
        )
        op_id = uuid.uuid4().hex[:10]
        restore_tmp_name = f".restore-{backup_id}-{op_id}.db"
        restore_tmp_path = self._local_staging_dir / restore_tmp_name
        target_tmp_name = f".{target_db_path.name}.restore-{op_id}.tmp"
        marker_name = f".{target_db_path.name}.restore-activating.json"
        backup_prefix = f".{target_db_path.name}.pre_restore.{op_id}"

        try:
            with (
                directory_lock(staging_dir_fd, label="local_staging_dir"),
                directory_lock(backup_dir_fd, label="backup_dir"),
                self._writer_coordinator.acquire(),
            ):
                metadata, backup_db_key = self._read_and_authenticate_backup(
                    backup_dir_fd, backup_id
                )
                payload_path = self._backup_dir / metadata.payload_filename
                assert_not_plaintext_sqlite(payload_path)
                primary_dek = self._key_provider.get_primary_dek()

                # Verify immutable backup read-only first, then copy to private staging & rekey.
                src_ro_conn = open_encrypted_connection(
                    payload_path,
                    backup_db_key,
                    readonly=True,
                    enable_wal=False,
                )
                try:
                    _verify_sqlite_schema_and_integrity(
                        src_ro_conn,
                        expected_schema_version=metadata.schema_version,
                    )
                finally:
                    src_ro_conn.close()

                src_fd, _ = open_readonly_checked(backup_dir_fd, metadata.payload_filename)
                try:
                    dst_fd = os.open(
                        restore_tmp_name, _exclusive_rw_flags(), 0o600, dir_fd=staging_dir_fd
                    )
                    try:
                        copied_sha256 = _stream_copy_hash_and_sync(
                            src_fd, dst_fd, label=restore_tmp_name
                        )
                        if copied_sha256 != metadata.payload_sha256:
                            raise BackupVerificationError(
                                "Backup payload mutated during restore staging copy.",
                                error_code="BACKUP_HASH_MISMATCH",
                            )
                    finally:
                        os.close(dst_fd)
                finally:
                    os.close(src_fd)

                rekey_conn = open_encrypted_connection(
                    restore_tmp_path,
                    backup_db_key,
                    create_incremental_vacuum=False,
                    enable_wal=False,
                )
                try:
                    rekey_conn.execute(
                        f"PRAGMA rekey = \"{format_raw_hex_key(primary_dek)}\";"
                    )
                finally:
                    rekey_conn.close()

                # Re-verify rekeyed DB in WAL mode cleanly before truncation & destination staging.
                dst_conn = open_encrypted_connection(
                    restore_tmp_path,
                    primary_dek,
                    create_incremental_vacuum=False,
                    enable_wal=True,
                )
                try:
                    _, restored_schema = _verify_sqlite_schema_and_integrity(
                        dst_conn,
                        expected_schema_version=metadata.schema_version,
                    )
                    run_wal_checkpoint(dst_conn, mode="TRUNCATE")
                finally:
                    dst_conn.close()

                # Switch to DELETE mode so single restored main file contains all committed state.
                del_conn = open_encrypted_connection(
                    restore_tmp_path,
                    primary_dek,
                    create_incremental_vacuum=False,
                    enable_wal=False,
                )
                try:
                    _verify_sqlite_schema_and_integrity(
                        del_conn,
                        expected_schema_version=metadata.schema_version,
                    )
                finally:
                    del_conn.close()
                for suffix in ("-wal", "-shm", "-journal"):
                    unlink_if_exists_at(staging_dir_fd, f"{restore_tmp_name}{suffix}")

                staged_fd, _ = open_readonly_checked(staging_dir_fd, restore_tmp_name)
                try:
                    staged_sha256, _ = _hash_fd(staged_fd)
                    # Stage verified replacement on the destination filesystem to prevent EXDEV.
                    target_parent_fd = open_validated_directory_fd(
                        target_db_path.parent,
                        environment=self._environment,
                        create_leaf=True,
                    )
                    try:
                        with directory_lock(target_parent_fd, label="restore_target_dir"):
                            if stage_hook is not None:
                                stage_hook("before_dest_stage")
                            moved_originals: list[tuple[str, str]] = []
                            activated_ok = False
                            try:
                                target_tmp_fd = os.open(
                                    target_tmp_name,
                                    _exclusive_rw_flags(),
                                    0o600,
                                    dir_fd=target_parent_fd,
                                )
                                try:
                                    parent_st = os.fstat(target_parent_fd)
                                    tmp_st = os.fstat(target_tmp_fd)
                                    if tmp_st.st_dev != parent_st.st_dev:
                                        raise BackupError(
                                            "Restore stage crosses filesystem boundary.",
                                            error_code="RESTORE_CROSS_DEVICE_DETECTED",
                                        )
                                    if stat.S_IMODE(tmp_st.st_mode) != 0o600:
                                        raise BackupError(
                                            "Restore destination stage file permissions mismatch.",
                                            error_code="PATH_SECURITY_ERROR",
                                        )
                                    dest_sha256 = _stream_copy_hash_and_sync(
                                        staged_fd, target_tmp_fd, label=target_tmp_name
                                    )
                                    if stage_hook is not None:
                                        stage_hook("during_dest_copy")
                                finally:
                                    os.close(target_tmp_fd)

                                if dest_sha256 != staged_sha256:
                                    unlink_if_exists_at(target_parent_fd, target_tmp_name)
                                    raise BackupVerificationError(
                                        "Destination restore staging copy SHA-256 mismatch.",
                                        error_code="RESTORE_STAGE_HASH_MISMATCH",
                                    )

                                # Verify replacement on destination FS before touching target.
                                verify_dest_path = target_db_path.parent / target_tmp_name
                                vdest_conn = open_encrypted_connection(
                                    verify_dest_path,
                                    primary_dek,
                                    readonly=True,
                                    enable_wal=False,
                                )
                                try:
                                    _verify_sqlite_schema_and_integrity(
                                        vdest_conn,
                                        expected_schema_version=metadata.schema_version,
                                    )
                                finally:
                                    vdest_conn.close()
                                if stage_hook is not None:
                                    stage_hook("after_dest_verify")

                                marker_payload = _build_signed_restore_marker(
                                    op_id=op_id,
                                    state="ACTIVATING",
                                    sequence_no=1,
                                    target_name=target_db_path.name,
                                    backup_id=backup_id,
                                    backup_key_version=metadata.key_version,
                                    target_tmp_name=target_tmp_name,
                                    backup_prefix=backup_prefix,
                                    expected_sha256=staged_sha256,
                                    key_provider=self._key_provider,
                                )
                                write_atomic_file_at(target_parent_fd, marker_name, marker_payload)
                                if stage_hook is not None:
                                    stage_hook("after_activating_marker")

                                existing = set(os.listdir(target_parent_fd))
                                for suffix in _SIDE_SUFFIXES:
                                    orig_name = f"{target_db_path.name}{suffix}"
                                    if orig_name in existing:
                                        bak_name = f"{backup_prefix}{suffix}"
                                        rename_at(
                                            target_parent_fd,
                                            orig_name,
                                            target_parent_fd,
                                            bak_name,
                                        )
                                        moved_originals.append((orig_name, bak_name))
                                fsync_dir_fd(target_parent_fd, label="restore preserve existing")

                                if stage_hook is not None:
                                    stage_hook("after_preserve_originals")
                                if before_activate_hook is not None:
                                    before_activate_hook()

                                rename_at(
                                    target_parent_fd,
                                    target_tmp_name,
                                    target_parent_fd,
                                    target_db_path.name,
                                )
                                fsync_dir_fd(target_parent_fd, label="restore atomic activation")
                                activated_ok = True
                                if stage_hook is not None:
                                    stage_hook("after_atomic_activate")

                                # Activation succeeded: persist ACTIVATED marker before cleanup.
                                activated_payload = _build_signed_restore_marker(
                                    op_id=op_id,
                                    state="ACTIVATED",
                                    sequence_no=2,
                                    target_name=target_db_path.name,
                                    backup_id=backup_id,
                                    backup_key_version=metadata.key_version,
                                    target_tmp_name=target_tmp_name,
                                    backup_prefix=backup_prefix,
                                    expected_sha256=staged_sha256,
                                    key_provider=self._key_provider,
                                )
                                write_atomic_file_at(
                                    target_parent_fd, marker_name, activated_payload
                                )
                                if stage_hook is not None:
                                    stage_hook("after_activated_marker")
                                if after_activate_hook is not None:
                                    after_activate_hook()

                                for _, bak_name in moved_originals:
                                    unlink_if_exists_at(target_parent_fd, bak_name)
                                fsync_dir_fd(target_parent_fd, label="restore cleanup pre_restore")

                                # Final WAL reopen check of live restored database.
                                final_conn = open_encrypted_connection(
                                    target_db_path,
                                    primary_dek,
                                    create_incremental_vacuum=False,
                                    enable_wal=True,
                                )
                                try:
                                    _verify_sqlite_schema_and_integrity(
                                        final_conn,
                                        expected_schema_version=metadata.schema_version,
                                    )
                                finally:
                                    final_conn.close()

                                if stage_hook is not None:
                                    stage_hook("before_marker_unlink")
                                unlink_if_exists_at(target_parent_fd, marker_name)
                                fsync_dir_fd(target_parent_fd, label="restore marker unlink")
                            except Exception:
                                if not activated_ok:
                                    for orig_name, bak_name in reversed(moved_originals):
                                        with suppress(Exception):
                                            rename_at(
                                                target_parent_fd,
                                                bak_name,
                                                target_parent_fd,
                                                orig_name,
                                            )
                                    unlink_if_exists_at(target_parent_fd, target_tmp_name)
                                    unlink_if_exists_at(target_parent_fd, marker_name)
                                    with suppress(Exception):
                                        fsync_dir_fd(target_parent_fd, label="restore rollback")
                                raise
                    finally:
                        os.close(target_parent_fd)
                finally:
                    os.close(staged_fd)

            log_diagnostic(
                logger,
                logging.INFO,
                "db_restore_executed",
                fields={
                    "backup_id": backup_id,
                    "metadata_version": metadata.metadata_version,
                    "schema_version": restored_schema,
                    "outcome": "succeeded",
                },
            )
            return RestoreResult(
                backup_id=backup_id,
                restored_db_path=target_db_path,
                schema_version=restored_schema,
            )
        finally:
            unlink_if_exists_at(staging_dir_fd, restore_tmp_name)
            os.close(staging_dir_fd)
            os.close(backup_dir_fd)

    def _quarantine_corrupt_pair(
        self,
        *,
        backup_dir_fd: int,
        backup_id: str,
        error_code: str,
    ) -> None:
        entries = set(os.listdir(backup_dir_fd))
        if _QUARANTINE_DIRNAME not in entries:
            os.mkdir(_QUARANTINE_DIRNAME, 0o700, dir_fd=backup_dir_fd)
        q_flags = (
            os.O_RDONLY
            | os.O_DIRECTORY
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_CLOEXEC", 0)
        )
        q_fd = os.open(_QUARANTINE_DIRNAME, q_flags, dir_fd=backup_dir_fd)
        try:
            rename_at(backup_dir_fd, f"{backup_id}.db.enc", q_fd, f"{backup_id}.db.enc.corrupt")
            rename_at(
                backup_dir_fd,
                f"{backup_id}.db.enc.meta.json",
                q_fd,
                f"{backup_id}.db.enc.meta.json.corrupt",
            )
            fsync_dir_fd(q_fd, label="quarantine dir")
        finally:
            os.close(q_fd)
        fsync_dir_fd(backup_dir_fd, label="backup_dir quarantine")
        log_diagnostic(
            logging.getLogger("homeguard"),
            logging.WARNING,
            "db_backup_quarantined",
            fields={
                "backup_id": backup_id,
                "outcome": "rejected",
                "error_code": error_code,
            },
        )

    def _cleanup_and_prune_locked(
        self,
        *,
        staging_dir_fd: int,
        backup_dir_fd: int,
        now_utc: datetime | None = None,
        max_backup_age_days: int = 7,
        min_verified_backups: int = 1,
        high_water_ratio: float = _PRUNE_THRESHOLD_RATIO,
        usage_ratio_provider: Callable[[int], float] | None = None,
        disk_usage_ratio: float | None = None,
        warn_if_zero_verified: bool = True,
        max_prune_count: int | None = None,
        max_prune_seconds: float | None = _DEFAULT_MAX_PRUNE_SECONDS,
        clean_staging_orphans: bool = True,
    ) -> PruneReport:
        logger = logging.getLogger("homeguard")
        effective_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
        removed_orphans: list[str] = []
        quarantined_corrupt: list[str] = []
        pruned_backups: list[str] = []

        if clean_staging_orphans and staging_dir_fd >= 0:
            for item in list(os.listdir(staging_dir_fd)):
                if item != LOCK_FILENAME:
                    unlink_if_exists_at(staging_dir_fd, item)
                    removed_orphans.append(f"staging:{item}")

        entries = set(os.listdir(backup_dir_fd))
        complete_ids: list[str] = []
        for name in sorted(entries):
            if name in (LOCK_FILENAME, _QUARANTINE_DIRNAME):
                continue
            if name.startswith(".") and name.endswith(".tmp"):
                unlink_if_exists_at(backup_dir_fd, name)
                removed_orphans.append(name)
            elif name.endswith(".db.enc"):
                bid = name[: -len(".db.enc")]
                meta_name = f"{bid}.db.enc.meta.json"
                if meta_name not in entries:
                    unlink_if_exists_at(backup_dir_fd, name)
                    removed_orphans.append(name)
                else:
                    complete_ids.append(bid)
            elif name.endswith(".db.enc.meta.json"):
                bid = name[: -len(".db.enc.meta.json")]
                if f"{bid}.db.enc" not in entries:
                    unlink_if_exists_at(backup_dir_fd, name)
                    removed_orphans.append(name)

        verified_items: list[tuple[datetime, str]] = []
        for bid in complete_ids:
            meta_name = f"{bid}.db.enc.meta.json"
            try:
                fd, _ = open_readonly_checked(backup_dir_fd, meta_name)
                try:
                    meta = parse_metadata_strict(os.read(fd, _MAX_METADATA_BYTES + 1))
                finally:
                    os.close(fd)
                verify_metadata_hmac(meta, key_provider=self._key_provider)
                payload_fd, st_p = open_readonly_checked(backup_dir_fd, meta.payload_filename)
                try:
                    actual_sha, actual_sz = _hash_fd(payload_fd)
                finally:
                    os.close(payload_fd)
                if (
                    actual_sz != st_p.st_size
                    or actual_sz != meta.payload_size_bytes
                    or actual_sha != meta.payload_sha256
                ):
                    raise BackupVerificationError(
                        f"Backup '{bid}' failed pre-prune SHA-256 verification.",
                        error_code="BACKUP_HASH_MISMATCH",
                    )
                created_dt = datetime.fromisoformat(
                    meta.created_at_utc.replace("Z", "+00:00")
                ).astimezone(UTC)
                verified_items.append((created_dt, bid))
            except PersistenceError as exc:
                self._quarantine_corrupt_pair(
                    backup_dir_fd=backup_dir_fd,
                    backup_id=bid,
                    error_code=exc.error_code,
                )
                quarantined_corrupt.append(bid)

        start_mono = time.monotonic()
        failed_deletions: list[str] = []
        budget_exhausted = False

        future_items = [
            (dt, bid) for dt, bid in verified_items if dt > effective_now + _FUTURE_CLOCK_SKEW
        ]
        normal_items = [
            (dt, bid) for dt, bid in verified_items if dt <= effective_now + _FUTURE_CLOCK_SKEW
        ]
        normal_items.sort(key=lambda item: (item[0], item[1]), reverse=True)
        future_items.sort(key=lambda item: (item[0], item[1]))
        future_ids = tuple(bid for _, bid in future_items)
        if future_items:
            log_diagnostic(
                logger,
                logging.WARNING,
                "db_backup_prune",
                fields={
                    "pruned_count": 0,
                    "quarantined_count": len(quarantined_corrupt),
                    "retained_count": len(verified_items),
                    "outcome": "degraded",
                    "error_code": "BACKUP_CLOCK_ANOMALY",
                },
            )

        def _measure_ratio() -> float:
            if usage_ratio_provider is not None:
                return usage_ratio_provider(backup_dir_fd)
            if disk_usage_ratio is not None:
                return disk_usage_ratio
            return measure_filesystem_usage_ratio(backup_dir_fd)

        ratio_before = _measure_ratio()
        current_ratio = ratio_before
        no_verified = len(verified_items) == 0

        if no_verified:
            if warn_if_zero_verified:
                log_diagnostic(
                    logger,
                    logging.ERROR,
                    "db_backup_prune",
                    fields={
                        "pruned_count": 0,
                        "quarantined_count": len(quarantined_corrupt),
                        "retained_count": 0,
                        "outcome": "failed",
                        "error_code": "NO_VERIFIED_BACKUP_AVAILABLE",
                    },
                )
            fsync_dir_fd(backup_dir_fd, label="backup_dir prune")
            return PruneReport(
                removed_orphans=tuple(removed_orphans),
                quarantined_corrupt=tuple(quarantined_corrupt),
                pruned_backups=(),
                retained_backups=(),
                disk_usage_ratio_before=ratio_before,
                disk_usage_ratio_after=current_ratio,
                no_verified_backup_remaining=True,
                failed_prune_deletions=(),
                future_timestamp_anomalies=future_ids,
                budget_exhausted=False,
            )

        keep_floor = max(1, min_verified_backups)

        def _unlink_backup_pair(bid: str) -> bool:
            try:
                unlink_if_exists_at(backup_dir_fd, f"{bid}.db.enc.meta.json")
                unlink_if_exists_at(backup_dir_fd, f"{bid}.db.enc")
                fsync_dir_fd(backup_dir_fd, label="backup_dir prune delete")
                return True
            except (OSError, PersistenceError) as exc:
                failed_deletions.append(bid)
                log_diagnostic(
                    logger,
                    logging.ERROR,
                    "db_backup_prune",
                    fields={
                        "backup_id": bid,
                        "outcome": "failed",
                        "error_code": (
                            exc.error_code
                            if isinstance(exc, PersistenceError)
                            else "BACKUP_PRUNE_DELETE_FAILED"
                        ),
                    },
                )
                return False

        # Pin newest non-future verified backup so far-future anomalies cannot eclipse valid ones.
        if normal_items:
            newest_pair = normal_items[0]
            candidates = list(reversed(normal_items[1:])) + future_items
        else:
            newest_pair = future_items[0]
            candidates = future_items[1:]

        cutoff = effective_now - timedelta(days=max_backup_age_days)
        surviving_older: list[tuple[datetime, str]] = []

        # Pass 1: Time-based 7-day rolling expiry (oldest-first).
        for created_dt, bid in candidates:
            if len(surviving_older) + 1 >= keep_floor and created_dt < cutoff:
                if _unlink_backup_pair(bid):
                    pruned_backups.append(bid)
                    current_ratio = _measure_ratio()
                else:
                    surviving_older.append((created_dt, bid))
            else:
                surviving_older.append((created_dt, bid))

        # Pass 2: Incremental >85% storage pressure pruning (bounded by work & time budgets).
        remaining_oldest_first = surviving_older
        unpruned_failed: list[tuple[datetime, str]] = []
        prune_ops = 0
        while (
            current_ratio > high_water_ratio
            and (len(remaining_oldest_first) + len(unpruned_failed) + 1) > keep_floor
            and remaining_oldest_first
        ):
            if max_prune_count is not None and prune_ops >= max_prune_count:
                budget_exhausted = True
                break
            if (
                max_prune_seconds is not None
                and (time.monotonic() - start_mono) >= max_prune_seconds
            ):
                budget_exhausted = True
                break
            cand_dt, bid = remaining_oldest_first.pop(0)
            prune_ops += 1
            if _unlink_backup_pair(bid):
                pruned_backups.append(bid)
                current_ratio = _measure_ratio()
            else:
                unpruned_failed.append((cand_dt, bid))
                break

        retained_pool = remaining_oldest_first + unpruned_failed
        retained = [newest_pair[1]] + [
            bid for _, bid in sorted(retained_pool, key=lambda item: item[0], reverse=True)
        ]

        outcome = (
            "degraded"
            if (current_ratio > high_water_ratio or failed_deletions)
            else "succeeded"
        )
        fields: dict[str, Any] = {
            "pruned_count": len(pruned_backups),
            "quarantined_count": len(quarantined_corrupt),
            "retained_count": len(retained),
            "outcome": outcome,
        }
        if failed_deletions:
            fields["error_code"] = "BACKUP_PRUNE_DELETE_FAILED"
        elif current_ratio > high_water_ratio:
            fields["error_code"] = "STORAGE_PRESSURE_UNRESOLVED"
        log_diagnostic(logger, logging.INFO, "db_backup_prune", fields=fields)

        return PruneReport(
            removed_orphans=tuple(removed_orphans),
            quarantined_corrupt=tuple(quarantined_corrupt),
            pruned_backups=tuple(pruned_backups),
            retained_backups=tuple(retained),
            disk_usage_ratio_before=ratio_before,
            disk_usage_ratio_after=current_ratio,
            no_verified_backup_remaining=False,
            failed_prune_deletions=tuple(failed_deletions),
            future_timestamp_anomalies=future_ids,
            budget_exhausted=budget_exhausted,
        )

    def cleanup_orphans_and_prune(
        self,
        *,
        now_utc: datetime | None = None,
        max_backup_age_days: int = 7,
        min_verified_backups: int = 1,
        high_water_ratio: float = _PRUNE_THRESHOLD_RATIO,
        usage_ratio_provider: Callable[[int], float] | None = None,
        disk_usage_ratio: float | None = None,
        warn_if_zero_verified: bool = True,
        max_prune_count: int | None = None,
        max_prune_seconds: float | None = _DEFAULT_MAX_PRUNE_SECONDS,
        clean_staging_orphans: bool = True,
    ) -> PruneReport:
        """Clean orphans, quarantine corrupt pairs, expire >7d backups, & prune >85% safely."""
        if not clean_staging_orphans:
            backup_dir_fd = open_validated_directory_fd(
                self._backup_dir,
                environment=self._environment,
                create_leaf=True,
            )
            try:
                with directory_lock(backup_dir_fd, label="backup_dir"):
                    return self._cleanup_and_prune_locked(
                        staging_dir_fd=-1,
                        backup_dir_fd=backup_dir_fd,
                        now_utc=now_utc,
                        max_backup_age_days=max_backup_age_days,
                        min_verified_backups=min_verified_backups,
                        high_water_ratio=high_water_ratio,
                        usage_ratio_provider=usage_ratio_provider,
                        disk_usage_ratio=disk_usage_ratio,
                        warn_if_zero_verified=warn_if_zero_verified,
                        max_prune_count=max_prune_count,
                        max_prune_seconds=max_prune_seconds,
                        clean_staging_orphans=False,
                    )
            finally:
                os.close(backup_dir_fd)

        staging_dir_fd = open_validated_directory_fd(
            self._local_staging_dir,
            environment=self._environment,
            create_leaf=True,
        )
        backup_dir_fd = open_validated_directory_fd(
            self._backup_dir,
            environment=self._environment,
            create_leaf=True,
        )
        try:
            with (
                directory_lock(staging_dir_fd, label="local_staging_dir"),
                directory_lock(backup_dir_fd, label="backup_dir"),
            ):
                return self._cleanup_and_prune_locked(
                    staging_dir_fd=staging_dir_fd,
                    backup_dir_fd=backup_dir_fd,
                    now_utc=now_utc,
                    max_backup_age_days=max_backup_age_days,
                    min_verified_backups=min_verified_backups,
                    high_water_ratio=high_water_ratio,
                    usage_ratio_provider=usage_ratio_provider,
                    disk_usage_ratio=disk_usage_ratio,
                    warn_if_zero_verified=warn_if_zero_verified,
                    max_prune_count=max_prune_count,
                    max_prune_seconds=max_prune_seconds,
                    clean_staging_orphans=True,
                )
        finally:
            os.close(staging_dir_fd)
            os.close(backup_dir_fd)
