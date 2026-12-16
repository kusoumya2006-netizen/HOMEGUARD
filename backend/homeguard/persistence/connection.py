"""SQLCipher fail-closed connection factory, WAL checkpointing, key rotation, & health probe."""

from __future__ import annotations

import importlib
import logging
import os
import threading
import weakref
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
    def backup(
        self,
        target: Any,
        *,
        pages: int = ...,
        progress: Callable[[int, int, int], Any] | None = ...,
        name: str = ...,
        sleep: float = ...,
    ) -> None: ...
    def __enter__(self) -> Any: ...
    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> Any: ...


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


_SQLCIPHER_VFS_LOCK = threading.RLock()
_DEFAULT_VFS_LOCK_TIMEOUT_SEC = 10.0
_CACHED_SQLCIPHER_MODULE: _SqlCipherModule | None = None


@contextmanager
def _acquire_vfs_lock(
    operation: str,
    *,
    timeout_sec: float = _DEFAULT_VFS_LOCK_TIMEOUT_SEC,
) -> Iterator[None]:
    """Serialize SQLite VFS open/close/checkpoint operations to prevent os_unix mutex deadlocks."""
    acquired = _SQLCIPHER_VFS_LOCK.acquire(timeout=timeout_sec)
    if not acquired:
        raise BackupBusyError(
            f"Timed out after {timeout_sec:.2f}s waiting for SQLCipher VFS lock during {operation}."
        )
    try:
        yield
    finally:
        _SQLCIPHER_VFS_LOCK.release()


class _ManagedSqlCipherConnection:
    """Thread-owned SQLCipher connection wrapper guaranteeing bounded TX, cursor & close cleanup."""

    def __init__(self, raw_conn: Any, *, check_same_thread: bool) -> None:
        self._conn = raw_conn
        self._check_same_thread = check_same_thread
        self._owner_thread_id = threading.get_ident()
        self._closed = False
        self._cursors: weakref.WeakSet[Any] = weakref.WeakSet()

    def _unwrap(self) -> Any:
        return self._conn

    def _assert_usable(self, operation: str) -> None:
        if self._closed:
            raise PersistenceError(
                f"SQLCipher connection is already closed ({operation}).",
                error_code="DB_CONNECTION_CLOSED",
            )
        if self._check_same_thread and threading.get_ident() != self._owner_thread_id:
            raise PersistenceError(
                f"SQLCipher connection used from non-owner thread ({operation}).",
                error_code="DB_THREAD_AFFINITY_VIOLATION",
            )

    @property
    def in_transaction(self) -> bool:
        if self._closed:
            return False
        if self._check_same_thread and threading.get_ident() != self._owner_thread_id:
            return False
        return bool(self._conn.in_transaction)

    def execute(self, sql: str, parameters: Any = None, /) -> SqlCipherCursor:
        self._assert_usable("execute")
        sql_lower = sql.lower()
        needs_vfs_lock = "wal_checkpoint" in sql_lower or "journal_mode" in sql_lower
        if needs_vfs_lock:
            with _acquire_vfs_lock("pragma_vfs"):
                cur = (
                    self._conn.execute(sql)
                    if parameters is None
                    else self._conn.execute(sql, parameters)
                )
        else:
            cur = (
                self._conn.execute(sql)
                if parameters is None
                else self._conn.execute(sql, parameters)
            )
        with suppress(TypeError):
            self._cursors.add(cur)
        return cast(SqlCipherCursor, cur)

    def executemany(self, sql: str, seq_of_parameters: Any, /) -> SqlCipherCursor:
        self._assert_usable("executemany")
        cur = self._conn.executemany(sql, seq_of_parameters)
        with suppress(TypeError):
            self._cursors.add(cur)
        return cast(SqlCipherCursor, cur)

    def commit(self) -> None:
        self._assert_usable("commit")
        self._conn.commit()

    def rollback(self) -> None:
        self._assert_usable("rollback")
        self._conn.rollback()

    def set_authorizer(self, authorizer_callback: Any) -> Any:
        self._assert_usable("set_authorizer")
        return self._conn.set_authorizer(authorizer_callback)

    def backup(
        self,
        target: Any,
        *,
        pages: int = -1,
        progress: Callable[[int, int, int], Any] | None = None,
        name: str = "main",
        sleep: float = 0.25,
    ) -> None:
        self._assert_usable("backup")
        raw_target = target._unwrap() if isinstance(target, _ManagedSqlCipherConnection) else target
        with _acquire_vfs_lock("backup"):
            self._conn.backup(raw_target, pages=pages, progress=progress, name=name, sleep=sleep)

    def close(self) -> None:
        if self._closed:
            return
        if self._check_same_thread and threading.get_ident() != self._owner_thread_id:
            raise PersistenceError(
                "SQLCipher connection cannot be closed from non-owner thread.",
                error_code="DB_THREAD_AFFINITY_VIOLATION",
            )
        with _acquire_vfs_lock("close"):
            try:
                for cur in list(self._cursors):
                    close_cur = getattr(cur, "close", None)
                    if callable(close_cur):
                        with suppress(Exception):
                            close_cur()
                self._cursors.clear()
                with suppress(Exception):
                    if self._conn.in_transaction:
                        self._conn.rollback()
                self._conn.close()
            finally:
                self._closed = True

    def __enter__(self) -> _ManagedSqlCipherConnection:
        self._assert_usable("enter")
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        _exc_val: BaseException | None,
        _exc_tb: Any,
    ) -> None:
        if not self._closed:
            if exc_type is not None:
                with suppress(Exception):
                    if self._conn.in_transaction:
                        self._conn.rollback()
            self.close()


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
    global _CACHED_SQLCIPHER_MODULE
    cached = _CACHED_SQLCIPHER_MODULE
    if cached is not None:
        return cached
    last_exc: Exception | None = None
    for module_name in ("sqlcipher3", "pysqlcipher3.dbapi2"):
        try:
            mod = importlib.import_module(module_name)
        except ImportError as exc:
            last_exc = exc
            continue
        typed_mod = cast(_SqlCipherModule, mod)
        try:
            with _acquire_vfs_lock("probe"):
                if _CACHED_SQLCIPHER_MODULE is not None:
                    return _CACHED_SQLCIPHER_MODULE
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
            _CACHED_SQLCIPHER_MODULE = typed_mod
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
    check_same_thread: bool = True,
) -> SqlCipherConnection:
    """Open an encrypted SQLCipher connection using explicit transaction management."""
    mod = load_sqlcipher_module()
    assert_not_plaintext_sqlite(db_path)
    key_literal = format_raw_hex_key(key_bytes)
    logger = logging.getLogger("homeguard")

    with _acquire_vfs_lock("open"):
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
                return _ManagedSqlCipherConnection(conn, check_same_thread=check_same_thread)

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
            return _ManagedSqlCipherConnection(conn, check_same_thread=check_same_thread)
        except Exception as exc:
            with suppress(Exception):
                conn.close()
            if isinstance(exc, PersistenceError):
                raise
            msg = str(exc).lower()
            if "locked" in msg or "busy" in msg:
                raise BackupBusyError(
                    f"Encrypted SQLCipher database '{db_path}' is locked during open: {exc}"
                ) from exc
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
    try:
        with _acquire_vfs_lock("wal_checkpoint"):
            row = conn.execute(f"PRAGMA main.wal_checkpoint({mode});").fetchone()
    except PersistenceError:
        raise
    except Exception as exc:
        msg = str(exc).lower()
        if "locked" in msg or "busy" in msg:
            raise BackupBusyError(f"WAL checkpoint failed due to lock contention: {exc}") from exc
        raise PersistenceError(
            f"PRAGMA wal_checkpoint failed: {exc}",
            error_code="WAL_CHECKPOINT_FAILED",
        ) from exc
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
