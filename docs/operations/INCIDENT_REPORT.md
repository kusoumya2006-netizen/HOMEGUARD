# HOMEGUARD AI — Backend Hang & SQLCipher Deadlock Incident Report

**Date:** 2026-12-14  
**Affected Service:** HOMEGUARD AI FastAPI Backend (`127.0.0.1:8443`, Python `3.14.6`, `rotki-pysqlcipher3` / SQLite `3.51.1`, AnyIO/Uvicorn)  
**Resolution Status:** Root cause confirmed via process sampling + machine-instruction disassembly + deterministic reproduction; fixed, regression-tested, and safely recovered against the preserved encrypted database.

---

## 1. Incident Summary

During local testing after parent arrival confirmation and completion of 3 routine steps, adding a 4th routine step (`step-custom-1`) triggered an immediate dashboard refresh burst (`GET /api/v1/sessions/active`, `GET /api/v1/routines`, `GET /api/v1/audit-logs`, `GET /api/v1/auth/accounts`, `GET /api/v1/auth/me`, and `/readyz`). The backend process (`PID 9554`) stopped responding on port `8443`:

- `curl --max-time 5 http://127.0.0.1:8443/readyz` timed out.
- `curl http://127.0.0.1:8443/health` connected TCP `127.0.0.1:8443` without receiving an HTTP response.
- Process CPU dropped to `0%`.
- `kill -TERM 9554` could not terminate the process while the main thread remained blocked inside C `pthread_mutex_lock`.

---

## 2. Confirmed Root Cause

Process sampling (`sample 9554`) and disassembly of `.venv/lib/python3.14/site-packages/sqlcipher3/_sqlite3.cpython-314-darwin.so` (SQLite `3.51.1` + SQLCipher `4.12.0 community`) established an **AB-BA C mutex deadlock** compounded by **event-loop blocking**:

1. **AB-BA `pthread_mutex` Deadlock in `os_unix.c` (`connection.py`):**
   - Repositories (`SessionRepository`, `AuthRepository`, `DoorEventRepository`, `SafetyRepository`, `ReminderRepository`) opened a fresh `sqlcipher3` connection (`check_same_thread=False`) per query and closed it immediately in `finally:`.
   - Read queries (`readonly=True`, e.g., `AuthRepository.get_account_by_id` inside `require_authenticated_session_allow_pending`) did not acquire `PrimaryWriterCoordinator`, opening and closing connections concurrently across AnyIO worker threads and the main thread.
   - Disassembly of `_sqlite3.cpython-314-darwin.so` confirmed the exact lock inversion on concurrent `close()` calls against the same database inode (`local_dev_data/homeguard.db`):
     - **AnyIO Thread `312124` (`_unixClose + 84`):** Acquired `unixBigLock` (`0x553498`) at `0x3aef8`, then blocked at `0x3af08` waiting for `pInode->pLockMutex` (`[pInode+0x10]`).
     - **AnyIO Thread `312126` (`_sqlite3WalClose -> _unixLock + 596`):** Acquired `pInode->pLockMutex` at `0x3b588`, then blocked at `0x3b794` waiting for `unixBigLock` (`0x553498`).
   - All subsequent opens (`_findReusableFd + 52`, `0x40284`) on `Thread 303685` (main thread) and `Thread 315237` blocked forever waiting on `unixBigLock`, while `Thread 315238` waited on Python lock acquisition (`__psynch_cvwait`).

2. **Why Adding a Routine Step Triggered It & Why `SIGTERM` Was Ignored:**
   - Saving the 4th routine step succeeded and persisted to `TASK_STEPS` (`step-custom-1`), after which the frontend (`App.tsx`) immediately issued parallel refresh calls (`refreshParent` + `refreshSystemAndDev` + SSE). That concurrent read/write burst caused two connections on `homeguard.db` to close concurrently inside `os_unix.c`.
   - Because `async def` route handlers (`backend/homeguard/api/parent.py`, `backend/homeguard/api/auth.py`, `backend/homeguard/api/dev_simulator.py`) invoked synchronous `open_encrypted_connection()` directly on the asyncio event loop thread instead of offloading via `asyncio.to_thread`, the main event loop thread (`Thread 303685`) itself blocked inside `sqlite3BtreeOpen -> findReusableFd`, freezing Uvicorn socket handling and preventing Python's bytecode/selector `SIGTERM` check from ever running.

---

## 3. Code Fixes Implemented

1. **`backend/homeguard/persistence/connection.py`:**
   - Added bounded `_SQLCIPHER_VFS_LOCK` (`_acquire_vfs_lock`, 10s timeout raising `BackupBusyError`) around C VFS lifecycle calls (`openDatabase` + initial pragmas, `PRAGMA wal_checkpoint`, `PRAGMA journal_mode`, `backup`, `close`).
   - Added `_ManagedSqlCipherConnection` enforcing owner-thread affinity (`check_same_thread: bool = True` by default), weakref cursor finalization, rollback of dangling transactions prior to close, idempotent `close()`, and context manager cleanup.
   - Classified SQLite lock/busy failures on open/checkpoint cleanly as `BackupBusyError` (`PersistenceError`).
2. **`backend/homeguard/persistence/session_repository.py`:**
   - Added `uuid4().hex` entropy to `upsert_routine_step` audit idempotency keys and mapped SQLite lock errors cleanly to `DB_LOCKED`.
3. **`backend/homeguard/api/parent.py`, `backend/homeguard/api/auth.py`, `backend/homeguard/api/dev_simulator.py`, `backend/homeguard/orchestrator/recovery.py`, `backend/homeguard/security/dependencies.py`:**
   - Offloaded synchronous SQLCipher and Argon2 operations out of `async def` handlers via `asyncio.to_thread(...)`.
   - Added `PersistenceError -> HTTP 503` handling across auth dependency/read endpoints (`get_me`, `list_accounts`, `list_audit_logs`, `setup_own_totp`, `confirm_own_totp`, `disable_own_totp`, `cancel_own_totp`).

---

## 4. Recovery & Data Preservation

- **Pre-Recovery Verified Backup:** Created a non-destructive read-only SQLite Online Backup (`conn.backup`) of `local_dev_data/homeguard.db` before touching PID `9554` (`PRAGMA integrity_check == [('ok',)]`, size `237,568` bytes, all 14 core tables verified).
- **Process Termination:** Confirmed `kill -TERM 9554` could not unblock C `pthread_mutex_lock`, then terminated `9554` cleanly (`SIGKILL` after verified backup).
- **Database Integrity & Continuity:** Verified `PRAGMA integrity_check == [('ok',)]`, `PRAGMA quick_check == [('ok',)]`, `WAL_CHECKPOINT(TRUNCATE)` clean (`busy=0`), `ADMIN_PARENT` account active, both `PARENT_CONFIRMED` sessions preserved, all 4 `TASK_STEPS` (`step-demo-1..3`, `step-custom-1`) preserved, and all `67` `AUDIT_LOGS` intact.
- **Post-Recovery Live Verification:** Restarted backend on `127.0.0.1:8443`; `/healthz` (`200`, `4.2ms`), `/readyz` (`200`, `1.8ms`), `/health` (`404`, `1.3ms`), and `30` concurrent requests (`MAX_MS: 67.4`) all succeeded.

---

## 5. Follow-Up Stabilization: Post-Session Simulator Heartbeat & Routine CRUD

- **Post-Session Adapter `OFFLINE` Analysis:** After completing a session (`FSM_STATE=IDLE`, `arrival_status=PARENT_CONFIRMED`, `ended_at_utc` populated), the door simulator intentionally does not run an artificial background keepalive thread; after `heartbeat_timeout_seconds` (`300s`), `DoorAdapterHealthMonitor` marks the adapter `OFFLINE` and rejects non-heartbeat door events (`HTTP 503`) fail-closed rather than fabricating `ONLINE` state.
- **Explicit Heartbeat Recovery & Multi-Session Continuity:** Added `Send Door Heartbeat` (`POST /dev/simulator/door/heartbeat`) in `DiagnosticsView` and an explicit `(completed)` badge on ended-session snapshots, plus replaced misleading active `"Pause monitoring"` controls in `RoutineView` on already-completed sessions with `"Last session completed"`. Verified via `tests/integration/test_post_session_adapter_lifecycle.py` that a fresh heartbeat transitions the simulator back to `ONLINE` and lets a second arrival session run without overwriting the first completed session.
- **Historical-Safe Routine CRUD:** Completed `DELETE /api/v1/routines/{routine_id}/steps/{step_id}` and `POST /api/v1/routines/{routine_id}/steps/reorder` (plus frontend `"Move up"`, `"Move down"`, `"Delete step"`, and edit/add separation) with strict fail-closed protection (`HTTP 409` `STEP_HAS_HISTORICAL_EVIDENCE` / `LAST_STEP_PROTECTED` / `STEP_ORDER_CONFLICT`) so historical session step evidence and reminder records are never erased.
