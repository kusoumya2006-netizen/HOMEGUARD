# HOMEGUARD AI — SQLCipher & FastAPI Database Concurrency Architecture

## 1. Concurrency Model & Lock Hierarchy

HOMEGUARD uses SQLCipher (`rotki-pysqlcipher3`, WAL mode, `synchronous = FULL`, `auto_vacuum = INCREMENTAL`) on loopback-only FastAPI.

To prevent lock inversions and event-loop stalls, concurrency follows a strict non-cyclic hierarchy:

1. **Application Event Loop (`asyncio`):**
   - `async def` routes and coordinators (`api/parent.py`, `api/auth.py`, `api/dev_simulator.py`, `orchestrator/recovery.py`) **never** execute blocking SQLCipher or Argon2 calls directly on the event loop thread. Blocking work runs inside AnyIO worker threads (`asyncio.to_thread(...)`) or synchronous `def` dependencies (`security/dependencies.py`).
2. **Storage Monitor Guard (`StorageMonitor._run_lock`):**
   - Non-blocking lock ensuring maintenance checks do not overlap.
3. **Primary Writer Coordinator (`PrimaryWriterCoordinator`):**
   - Reentrant thread lock (`timeout_sec = 5.0` by default) serializing logical write transactions (`BEGIN IMMEDIATE ... COMMIT`), backups, DEK rotations, and storage health write probes across repositories (`SessionRepository`, `AuthRepository`, `DoorEventRepository`, `SafetyRepository`, `ReminderRepository`, `BackupService`, `OperationalRecoveryCoordinator`). Raises `BackupBusyError` (`HTTP 503`) cleanly on contention timeout.
4. **SQLCipher VFS Lifecycle Lock (`_SQLCIPHER_VFS_LOCK`):**
   - Inner leaf `RLock` (`timeout_sec = 10.0`) inside `backend/homeguard/persistence/connection.py` serializing C-level SQLite VFS entry points where `os_unix.c` accesses `unixBigLock` and `pInode->pLockMutex`:
     - `openDatabase` & connection PRAGMA initialization (`open_encrypted_connection`)
     - `PRAGMA wal_checkpoint(...)` (`run_wal_checkpoint`) and `PRAGMA journal_mode`
     - `conn.backup(...)`
     - Cursor finalization, uncommitted transaction rollback, and `conn.close()`
   - This eliminates the SQLite `3.51.1` `os_unix.c` AB-BA deadlock (`_unixClose` vs `_sqlite3WalClose -> _unixLock`) when multiple threads open and close encrypted connections concurrently.

> **Invariant:** `_SQLCIPHER_VFS_LOCK` is strictly a leaf lock. It never acquires `PrimaryWriterCoordinator`, `StorageMonitor._run_lock`, or external synchronization barriers.

---

## 2. Connection Ownership & Lifetime Rules

- **Thread Ownership (`check_same_thread=True`):** `open_encrypted_connection` defaults `check_same_thread=True`. `_ManagedSqlCipherConnection` records the creator thread ID and rejects cross-thread usage with `PersistenceError(error_code="DB_THREAD_AFFINITY_VIOLATION")`.
- **Bounded Transactions:** Every write path opens `BEGIN IMMEDIATE;`, performs domain writes + `AUDIT_LOGS` insert in one atomic transaction, commits or explicitly rolls back on exception, and closes in `finally:`.
- **Managed Cleanup (`_ManagedSqlCipherConnection.close()`):**
  - Idempotent across repeated `close()` calls.
  - Finalizes any tracked open cursors (`WeakSet`) before closing the database handle so no unfinalized statements keep zombie locks.
  - Rolls back any remaining uncommitted transaction (`in_transaction`) before closing.
- **SQLite Busy Timeout:** Every connection configures `PRAGMA busy_timeout = 5000;` (configurable per call, `1500ms` for storage probes) and translates lock contention cleanly into `BackupBusyError` / `PersistenceError(error_code="DB_LOCKED")` -> `HTTP 503`.

---

## 3. Journal & Audit Consistency

- **WAL Mode:** Primary databases run with `PRAGMA journal_mode = WAL;`, `PRAGMA wal_autocheckpoint = 1000;`, `PRAGMA foreign_keys = ON;`, and `PRAGMA synchronous = FULL;`.
- **Append-Only Audits:** Routine CRUD writes (`TASK_STEPS` + `AUDIT_LOGS`) and state transitions execute within single `BEGIN IMMEDIATE ... COMMIT` transactions using unique `transition_idempotency_key` values.
- **Health Endpoint Isolation:** `/healthz` and `/readyz` read in-memory `RuntimeStatus` directly (`def` routes) and remain sub-10ms responsive even under database lock contention.
