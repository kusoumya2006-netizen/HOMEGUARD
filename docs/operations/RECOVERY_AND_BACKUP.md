# HOMEGUARD AI — Safe Database Recovery & Backup Procedure

> **Rule:** Never delete `local_dev_data/`, never delete `-wal` or `-shm` sidecar files while a process may own them or before creating an encrypted SQLite-safe backup, and never copy only a live `homeguard.db` file without WAL-safe backup APIs.

---

## 1. SQLite-Safe Pre-Recovery Backup Procedure

When recovering a hung backend or inspecting an active encrypted database:

1. **Inspect process & open descriptors first (read-only):**
   - Identify any live backend PID and open handles (`ps -p <PID>`, `lsof +D <DATA_DIR>`).
   - Attempt graceful `kill -TERM <PID>`. Only escalate to `SIGKILL` if confirmed blocked inside uninterruptible/mutex wait **after** taking a verified backup.
2. **Create a consistent encrypted online backup from a `readonly=True` connection:**
   - Use SQLite's online backup API (`src_conn.backup(dst_conn)`) or `BackupService.create_backup()` so WAL frames and main DB pages are copied consistently without mutating the live database or logging secrets.
   - Verify the backup immediately before any further action:
     - Non-plaintext header check (`assert_not_plaintext_sqlite`).
     - Open read-only with the target SQLCipher key and run `PRAGMA integrity_check;` (`[('ok',)]`).
     - Verify non-empty row counts across expected tables (`PARENT_ACCOUNTS`, `ROUTINES`, `TASK_STEPS`, `SESSIONS`, `AUDIT_LOGS`).

For the 2026-12-14 incident, a verified SQLCipher online backup (`237,568` bytes, `PRAGMA integrity_check == [('ok',)]`) was created and validated prior to terminating deadlocked PID `9554`.

---

## 2. Post-Recovery Integrity Verification & Restart Checklist

After ensuring the prior backend process has completely exited:

1. Open `local_dev_data/homeguard.db` via `open_encrypted_connection(..., readonly=False)` with `create_persistent_dev_key_provider(environment=DEVELOPMENT, state_dir=local_dev_data/state)`.
2. Verify:
   - `PRAGMA cipher_version;` returns active SQLCipher (`4.12.0 community`).
   - `PRAGMA integrity_check;` returns `[('ok',)]`.
   - `PRAGMA quick_check;` returns `[('ok',)]`.
   - `PRAGMA journal_mode;` returns `('wal',)`.
   - `run_wal_checkpoint(conn, mode="TRUNCATE")` completes with `busy=0`.
   - Confirm `PARENT_ACCOUNTS` (`ADMIN_PARENT`), `ROUTINES`, `TASK_STEPS`, `SESSIONS`, and `AUDIT_LOGS` rows remain intact.
3. Restart the backend against the preserved `local_dev_data/` directory:
   ```bash
   HOMEGUARD_APP__ENVIRONMENT=development \
   HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data" \
   HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=dev-local-sqlcipher-key-not-for-prod \
   uv run --offline python -m homeguard.app
   ```
4. Confirm `/readyz` (`status: "ready"`, `database_ready: true`, `recovery_ready: true`, `capacity_ok: true`) and `/healthz` (`status: "alive"`) respond cleanly.

---

## 3. Encrypted Application Backups & Restore (`BackupService`)

Application-level parent exports (`POST /api/v1/backups/export`, protected by `ADMIN_PARENT`, CSRF, and <=5m step-up) produce encrypted `.db.enc` archives plus signed HMAC metadata (`.meta.json`) using `BackupService` in [backup.py](../backend/homeguard/persistence/backup.py). Restores validate keys, HMAC metadata, `journal_mode=delete`, `auto_vacuum=2`, cipher integrity, and atomic `.restore-activating.json` markers before replacing live storage.
