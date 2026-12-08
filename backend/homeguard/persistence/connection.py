"""SQLCipher fail-closed connection factory, WAL checkpointing, key rotation, & health probe."""

from __future__ import annotations

import importlib
import logging
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from pydantic import SecretBytes

from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.errors import (
    BackupBusyError,
    KeyProviderError,
    PersistenceError,
    SqlCipherUnavailableError,
    StorageHealthError,
)
from homeguard.persistence.fs_security import (
    measure_filesystem_usage_ratio,
    open_validated_directory_fd,
)
from homeguard.persistence.keys import KEY_BYTES

SQLITE_PLAINTEXT_HEADER = b"SQLite format 3\x00"


class SqlCipherCursor(Protocol):
    """Minimal typed DB-API cursor subset."""

    @property
    def rowcount(self) -> int: ...
    def fetchone(self) -> tuple[Any, ...] | None: ...
    def fetchall(self) -> list[tuple[Any, ...]]: ...


class SqlCipherConnection(Protocol):
    """Minimal typed DB-API connection subset."""

    @property
    def in_transaction(self) -> bool: ...
    def execute(self, sql: str, parameters: Any = ..., /) -> SqlCipherCursor: ...
    def executemany(self, sql: str, seq_of_parameters: Any, /) -> SqlCipherCursor: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...


class _SqlCipherModule(Protocol):
    DatabaseError: type[Exception]
    Error: type[Exception]

    def connect(
        self,
        database: str,
        *,
        isolation_level: str | None = ...,
        uri: bool = ...,
        check_same_thread: bool = ...,
    ) -> SqlCipherConnection: ...


@dataclass(frozen=True, slots=True)
class WalCheckpointResult:
    """Structured result from PRAGMA wal_checkpoint."""

    busy: int
    log: int
    checkpointed: int


@dataclass(frozen=True, slots=True)
class StorageHealthProbe:
    """Result of decoupled STORAGE_HEALTHY check (never authorizes recovery on its own)."""

    healthy: bool
    quick_check_ok: bool
    write_probe_ok: bool
    cipher_version: str | None
    checked_at_utc: datetime
    detail_code: str
    capacity_ok: bool = True
    usage_ratio: float | None = None
    recovery_ready: bool = False


class PrimaryWriterCoordinator:
    """In-process lock coordinating primary DB writes, WAL checkpoints, and exports."""

    def __init__(self) -> None:
        self._lock = threading.RLock()

    @contextmanager
    def acquire(self, *, timeout_sec: float = 5.0) -> Iterator[None]:
        acquired = self._lock.acquire(timeout=timeout_sec)
        if not acquired:
            raise BackupBusyError(
                f"Timed out after {timeout_sec:.2f}s waiting for primary DB writer lock."
            )
        try:
            yield
        finally:
            self._lock.release()


def load_sqlcipher_module() -> _SqlCipherModule:
    """Load the SQLCipher DB-API binding and verify encryption support; never fall back."""
    last_exc: Exception | None = None
    for module_name in ("sqlcipher3", "pysqlcipher3.dbapi2"):
        try:
            mod = importlib.import_module(module_name)
        except ImportError as exc:
            last_exc = exc
            continue
        typed_mod = cast(_SqlCipherModule, mod)
        try:
            probe_conn = typed_mod.connect(":memory:", isolation_level=None)
            try:
                row = probe_conn.execute("PRAGMA cipher_version;").fetchone()
                cipher_ver = str(row[0]).strip() if row and row[0] else ""
            finally:
                probe_conn.close()
        except Exception as exc:
            last_exc = exc
            continue
        if cipher_ver:
            return typed_mod
    raise SqlCipherUnavailableError(
        "SQLCipher Python binding with active cipher_version is unavailable; "
        f"refusing unencrypted sqlite3 fallback ({last_exc})."
    )


def format_raw_hex_key(key_bytes: SecretBytes | bytes) -> str:
    """Validate 32-byte key and format SQLCipher raw hex pragma literal."""
    raw = key_bytes.get_secret_value() if isinstance(key_bytes, SecretBytes) else key_bytes
    if len(raw) != KEY_BYTES:
        raise KeyProviderError(
            f"SQLCipher key must be exactly {KEY_BYTES} bytes (got {len(raw)}).",
            error_code="INVALID_KEY_LENGTH",
        )
    return f"x'{raw.hex()}'"


def assert_not_plaintext_sqlite(db_path: Path) -> None:
    """Verify existing non-empty database file does not begin with plaintext SQLite header."""
    if not db_path.exists():
        return
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(db_path, flags)
    except OSError as exc:
        raise PersistenceError(
            f"Unable to inspect database header for '{db_path}': {exc}",
            error_code="DB_HEADER_INSPECT_FAILED",
        ) from exc
    try:
        header = os.read(fd, 16)
    finally:
        os.close(fd)
    if len(header) == 16 and header == SQLITE_PLAINTEXT_HEADER:
        raise SqlCipherUnavailableError(
            f"Database '{db_path}' has an unencrypted SQLite header; "
            "plaintext substitution rejected."
        )


def _get_cipher_version(conn: SqlCipherConnection) -> str:
    row = conn.execute("PRAGMA cipher_version;").fetchone()
    cipher_ver = str(row[0]).strip() if row and row[0] else ""
    if not cipher_ver:
        raise SqlCipherUnavailableError(
            "SQLCipher PRAGMA cipher_version returned empty; refusing unencrypted connection."
        )
    return cipher_ver


def open_encrypted_connection(
    db_path: Path,
    key_bytes: SecretBytes | bytes,
    *,
    readonly: bool = False,
    create_incremental_vacuum: bool = True,
    enable_wal: bool = True,
    busy_timeout_ms: int = 5000,
    check_same_thread: bool = False,
) -> SqlCipherConnection:
    """Open an encrypted SQLCipher connection using explicit transaction management."""
    mod = load_sqlcipher_module()
    assert_not_plaintext_sqlite(db_path)
    key_literal = format_raw_hex_key(key_bytes)
    logger = logging.getLogger("homeguard")

    if readonly:
        uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = mod.connect(
            uri,
            isolation_level=None,
            uri=True,
            check_same_thread=check_same_thread,
        )
    else:
        conn = mod.connect(
            str(db_path),
            isolation_level=None,
            check_same_thread=check_same_thread,
        )

    try:
        conn.execute(f"PRAGMA key = \"{key_literal}\";")
        _get_cipher_version(conn)
        conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
        conn.execute("PRAGMA foreign_keys = ON;")

        if readonly:
            conn.execute("PRAGMA query_only = ON;")
            conn.execute("SELECT count(*) FROM sqlite_master;").fetchone()
            return conn

        if create_incremental_vacuum:
            conn.execute("PRAGMA auto_vacuum = INCREMENTAL;")

        page_count_row = conn.execute("PRAGMA page_count;").fetchone()
        page_count = int(page_count_row[0]) if page_count_row else 0
        av_row = conn.execute("PRAGMA auto_vacuum;").fetchone()
        auto_vacuum_mode = int(av_row[0]) if av_row else -1
        if page_count > 0 and auto_vacuum_mode != 2:
            log_diagnostic(
                logger,
                logging.WARNING,
                "db_initialized",
                fields={
                    "outcome": "degraded",
                    "error_code": "AUTO_VACUUM_NOT_INCREMENTAL",
                },
            )

        conn.execute("PRAGMA temp_store = MEMORY;")
        conn.execute("PRAGMA synchronous = FULL;")
        if enable_wal:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA wal_autocheckpoint = 1000;")
        else:
            conn.execute("PRAGMA journal_mode = DELETE;")

        # Force immediate encrypted key verification against sqlite_master.
        conn.execute("SELECT count(*) FROM sqlite_master;").fetchone()
        return conn
    except Exception as exc:
        with suppress(Exception):
            conn.close()
        if isinstance(exc, PersistenceError):
            raise
        raise PersistenceError(
            f"Failed to open encrypted SQLCipher database '{db_path}': {exc}",
            error_code="DB_OPEN_FAILED",
        ) from exc


def run_wal_checkpoint(
    conn: SqlCipherConnection,
    *,
    mode: Literal["PASSIVE", "FULL", "RESTART", "TRUNCATE"] = "TRUNCATE",
) -> WalCheckpointResult:
    """Execute SQLite WAL checkpoint and return structured frame counts."""
    row = conn.execute(f"PRAGMA main.wal_checkpoint({mode});").fetchone()
    if row is None or len(row) < 3:
        raise PersistenceError(
            "PRAGMA wal_checkpoint returned invalid tuple.",
            error_code="WAL_CHECKPOINT_FAILED",
        )
    return WalCheckpointResult(
        busy=int(row[0]),
        log=int(row[1]),
        checkpointed=int(row[2]),
    )


def check_storage_healthy(
    db_path: Path,
    dek: SecretBytes | bytes,
    *,
    writer_lock: PrimaryWriterCoordinator | None = None,
    environment: EnvironmentMode | None = None,
    usage_ratio_provider: Callable[[int], float] | None = None,
    max_usage_ratio: float = 0.98,
) -> StorageHealthProbe:
    """Check integrity, writable transaction, FS capacity, and recovery readiness."""
    checked_at = datetime.now(tz=UTC)
    cipher_ver: str | None = None
    quick_ok = False
    write_ok = False
    capacity_ok = False
    usage_ratio: float | None = None
    restore_marker_pending = False
    privacy_cleanup_pending = False

    try:
        if environment is not None:
            parent_fd = open_validated_directory_fd(
                db_path.parent,
                environment=environment,
                create_leaf=False,
            )
        else:
            dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
            parent_fd = os.open(db_path.parent, dir_flags)
        try:
            usage_ratio = (usage_ratio_provider or measure_filesystem_usage_ratio)(parent_fd)
            capacity_ok = usage_ratio <= max_usage_ratio
            restore_marker_pending = (
                f".{db_path.name}.restore-activating.json" in set(os.listdir(parent_fd))
            )
        finally:
            os.close(parent_fd)
    except PersistenceError as exc:
        return StorageHealthProbe(
            healthy=False,
            quick_check_ok=False,
            write_probe_ok=False,
            cipher_version=None,
            checked_at_utc=checked_at,
            detail_code=exc.error_code,
            capacity_ok=False,
            usage_ratio=None,
            recovery_ready=False,
        )
    except OSError:
        return StorageHealthProbe(
            healthy=False,
            quick_check_ok=False,
            write_probe_ok=False,
            cipher_version=None,
            checked_at_utc=checked_at,
            detail_code="STORAGE_STATVFS_FAILED",
            capacity_ok=False,
            usage_ratio=None,
            recovery_ready=False,
        )

    lock_ctx = writer_lock.acquire() if writer_lock is not None else _null_context()
    try:
        with lock_ctx:
            conn = open_encrypted_connection(
                db_path,
                dek,
                create_incremental_vacuum=False,
                busy_timeout_ms=1500,
            )
            try:
                cipher_ver = _get_cipher_version(conn)
                qc_rows = conn.execute("PRAGMA quick_check;").fetchall()
                quick_ok = len(qc_rows) == 1 and str(qc_rows[0][0]).lower() == "ok"
                if not quick_ok:
                    return StorageHealthProbe(
                        healthy=False,
                        quick_check_ok=False,
                        write_probe_ok=False,
                        cipher_version=cipher_ver,
                        checked_at_utc=checked_at,
                        detail_code="QUICK_CHECK_FAILED",
                        capacity_ok=capacity_ok,
                        usage_ratio=usage_ratio,
                        recovery_ready=False,
                    )

                sys_tbl = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='SYSTEM_STATE';"
                ).fetchone()
                if sys_tbl is None:
                    raise StorageHealthError(
                        "SYSTEM_STATE table missing; schema uninitialized.",
                        error_code="SCHEMA_UNINITIALIZED",
                    )

                cleanup_row = conn.execute(
                    "SELECT json_extract(value_json, '$.status') "
                    "FROM SYSTEM_STATE WHERE key = 'privacy_cleanup_state';"
                ).fetchone()
                if cleanup_row is not None and cleanup_row[0] == "CLEANUP_PENDING":
                    privacy_cleanup_pending = True

                now_iso = checked_at.isoformat()
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO SYSTEM_STATE (key, value_json, updated_at_utc)
                    VALUES ('__storage_health_probe__', json_object('checked_at_utc', ?), ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at_utc = excluded.updated_at_utc
                    """,
                    (now_iso, now_iso),
                )
                conn.execute("COMMIT;")
                write_ok = True
            except Exception as exc:
                if conn.in_transaction:
                    with suppress(Exception):
                        conn.execute("ROLLBACK;")
                detail = (
                    exc.error_code
                    if isinstance(exc, PersistenceError)
                    else "WRITE_PROBE_FAILED"
                )
                return StorageHealthProbe(
                    healthy=False,
                    quick_check_ok=quick_ok,
                    write_probe_ok=False,
                    cipher_version=cipher_ver,
                    checked_at_utc=checked_at,
                    detail_code=detail,
                    capacity_ok=capacity_ok,
                    usage_ratio=usage_ratio,
                    recovery_ready=False,
                )
            finally:
                conn.close()
    except PersistenceError as exc:
        return StorageHealthProbe(
            healthy=False,
            quick_check_ok=quick_ok,
            write_probe_ok=write_ok,
            cipher_version=cipher_ver,
            checked_at_utc=checked_at,
            detail_code=exc.error_code,
            capacity_ok=capacity_ok,
            usage_ratio=usage_ratio,
            recovery_ready=False,
        )

    recovery_ready = (
        quick_ok
        and write_ok
        and capacity_ok
        and not restore_marker_pending
        and not privacy_cleanup_pending
    )
    overall_healthy = quick_ok and write_ok and capacity_ok
    detail_code = "OK"
    if not capacity_ok:
        detail_code = "STORAGE_CAPACITY_EXCEEDED"
    elif restore_marker_pending:
        detail_code = "RESTORE_RECOVERY_PENDING"
    elif privacy_cleanup_pending:
        detail_code = "PRIVACY_CLEANUP_PENDING"

    probe = StorageHealthProbe(
        healthy=overall_healthy,
        quick_check_ok=quick_ok,
        write_probe_ok=write_ok,
        cipher_version=cipher_ver,
        checked_at_utc=checked_at,
        detail_code=detail_code,
        capacity_ok=capacity_ok,
        usage_ratio=usage_ratio,
        recovery_ready=recovery_ready,
    )
    log_diagnostic(
        logging.getLogger("homeguard"),
        logging.INFO,
        "db_storage_probe",
        fields={"outcome": "ok" if probe.healthy else "failed"},
    )
    return probe


@contextmanager
def _null_context() -> Iterator[None]:
    yield
