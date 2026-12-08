"""Integration tests for SQLCipher, 14-table migrations, audit/privacy triggers, & health probe."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import homeguard.persistence as persistence_pkg
import homeguard.persistence.connection as connection_mod
from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    check_storage_healthy,
    load_sqlcipher_module,
    open_encrypted_connection,
    run_wal_checkpoint,
)
from homeguard.persistence.errors import (
    MigrationError,
    PersistenceError,
    PrivacyConsentError,
    SqlCipherUnavailableError,
)
from homeguard.persistence.keys import DevLocalKeyProvider
from homeguard.persistence.migrations import (
    EXPECTED_CORE_TABLES,
    LATEST_SCHEMA_VERSION,
    apply_migrations,
    get_schema_version,
)
from homeguard.persistence.privacy import (
    apply_privacy_policy_consent,
    compute_policy_snapshot_sha256,
    get_privacy_cleanup_state,
    reconcile_pending_privacy_cleanup,
    revoke_or_downgrade_privacy_consent,
    scrub_expired_transcripts,
)
from homeguard.persistence.rotation import DekRotationManager


def _seed_parent_child_session(
    conn: Any,
    *,
    parent_id: str = "parent-admin-1",
    role: str = "ADMIN_PARENT",
    active: int = 1,
) -> None:
    now = datetime.now(tz=UTC).isoformat()
    conn.execute("BEGIN IMMEDIATE;")
    conn.execute(
        """
        INSERT INTO PARENT_ACCOUNTS (
            id, username, argon2_hash, totp_secret_enc, role, active, created_at_utc
        ) VALUES (?, ?, ?, NULL, ?, ?, ?);
        """,
        (parent_id, f"user-{parent_id}", "argon2-placeholder", role, active, now),
    )
    conn.execute(
        "INSERT OR IGNORE INTO CHILDREN VALUES ('child-1', 'Maya', 8, 1.0, 1);"
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO ROUTINES VALUES (
            'routine-1', 'child-1', 'After School', 31, '15:00', '17:30', '20:30', 1
        );
        """
    )
    conn.execute(
        """
        INSERT OR IGNORE INTO SESSIONS VALUES (
            'sess-1', 'child-1', 'routine-1', NULL,
            'CHILD_SELF_CONFIRMED', 'SESSION_ACTIVE', NULL, NULL, ?, NULL
        );
        """,
        (now,),
    )
    conn.execute("COMMIT;")


def test_sqlcipher_encryption_non_substitution_and_rekey(tmp_path: Path) -> None:
    """P2-KEY-01..02: rejects plaintext SQLite, wrong DEK, and verifies PRAGMA rekey."""
    plain_path = tmp_path / "plain.db"
    plain_conn = sqlite3.connect(plain_path)
    plain_conn.execute("CREATE TABLE t(x INT);")
    plain_conn.commit()
    plain_conn.close()

    key1 = os.urandom(32)
    key2 = os.urandom(32)
    with pytest.raises(SqlCipherUnavailableError, match="unencrypted SQLite header"):
        open_encrypted_connection(plain_path, key1)

    enc_path = tmp_path / "homeguard.db"
    conn = open_encrypted_connection(enc_path, key1)
    try:
        assert apply_migrations(conn) == LATEST_SCHEMA_VERSION
        _seed_parent_child_session(conn)
        av_mode = conn.execute("PRAGMA auto_vacuum;").fetchone()
        assert av_mode is not None and int(av_mode[0]) == 2
        run_wal_checkpoint(conn, mode="TRUNCATE")
    finally:
        conn.close()

    with pytest.raises(PersistenceError):
        open_encrypted_connection(enc_path, os.urandom(32))

    assert not hasattr(persistence_pkg, "rekey_database")
    assert not hasattr(connection_mod, "rekey_database")

    state_dir = tmp_path / "rot_state"
    rot_prov = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=key1,
        backup_master_key=os.urandom(32),
        metadata_state_dir=state_dir,
    )
    rot_mgr = DekRotationManager(
        environment=EnvironmentMode.TEST,
        db_path=enc_path,
        state_dir=state_dir,
        key_provider=rot_prov,
    )
    rot_mgr.rotate_primary_dek(key2, actor_id="parent-admin-1")
    with pytest.raises(PersistenceError):
        open_encrypted_connection(enc_path, key1)

    conn2 = open_encrypted_connection(enc_path, key2)
    try:
        row = conn2.execute(
            "SELECT action, actor_role FROM AUDIT_LOGS WHERE action = 'DEK_ROTATED';"
        ).fetchone()
        assert row == ("DEK_ROTATED", "ADMIN_PARENT")
    finally:
        conn2.close()


def test_migrations_14_tables_and_incremental_vacuum_reclamation(tmp_path: Path) -> None:
    """P2-MIG-01..03: idempotent migrations, sensor constraints, & page reclamation."""
    db_path = tmp_path / "vac.db"
    key = os.urandom(32)
    conn = open_encrypted_connection(db_path, key)
    try:
        v1 = apply_migrations(conn)
        assert v1 == LATEST_SCHEMA_VERSION
        assert apply_migrations(conn) == v1
        assert get_schema_version(conn) == v1

        tables = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        }
        assert set(EXPECTED_CORE_TABLES).issubset(tables)

        _seed_parent_child_session(conn)

        # TASK_STEPS SENSOR_VERIFIED constraint requires explicit physical mapping
        sqlcipher_mod = load_sqlcipher_module()
        conn.execute("BEGIN IMMEDIATE;")
        with pytest.raises(sqlcipher_mod.DatabaseError):
            conn.execute(
                """
                INSERT INTO TASK_STEPS VALUES (
                    'step-bad', 'routine-1', 1, 'Wash hands', 'Please wash',
                    'SENSOR_VERIFIED', NULL, NULL, NULL, 0, 180, 3
                );
                """
            )
        conn.execute("ROLLBACK;")

        apply_privacy_policy_consent(
            conn,
            zero_transcript_mode=False,
            retain_emergency_trigger_phrase_opt_in=False,
            transcript_ttl_days=7,
            approved_by_parent_id="parent-admin-1",
            policy_version=1,
        )

        created = datetime.now(tz=UTC) - timedelta(days=10)
        expired = created + timedelta(days=5)
        conn.execute("BEGIN IMMEDIATE;")
        for idx in range(150):
            conn.execute(
                """
                INSERT INTO SESSION_EVENTS VALUES (
                    ?, 'sess-1', ?, 'CHILD_UTTERANCE', 'CHILD',
                    '{"note":"ok"}', ?, ?, ?
                );
                """,
                (
                    f"evt-large-{idx}",
                    f"idem-large-{idx}",
                    "transcript " * 600,
                    created.isoformat(),
                    expired.isoformat(),
                ),
            )
        conn.execute("COMMIT;")
        run_wal_checkpoint(conn, mode="TRUNCATE")
        pages_before_row = conn.execute("PRAGMA page_count;").fetchone()
        assert pages_before_row is not None
        pages_before = int(pages_before_row[0])

        scrub = scrub_expired_transcripts(conn, incremental_vacuum=True)
        assert scrub.scrubbed_rows == 150
        assert scrub.incremental_vacuum_ran is True
        assert scrub.auto_vacuum_mode == 2
        pages_after_row = conn.execute("PRAGMA page_count;").fetchone()
        assert pages_after_row is not None
        assert int(pages_after_row[0]) < pages_before

        # Audit log records SYSTEM actor with canonical action column
        audit_row = conn.execute(
            """
            SELECT action, actor_role, actor_id
            FROM AUDIT_LOGS
            WHERE event_id = ?;
            """,
            (scrub.audit_event_id,),
        ).fetchone()
        assert audit_row == ("PRIVACY_RETENTION_SCRUB", "SYSTEM", "system:retention_worker")

        # Structured SESSION_EVENTS rows remain preserved after scrub
        cnt_row = conn.execute("SELECT COUNT(*) FROM SESSION_EVENTS;").fetchone()
        assert cnt_row is not None and int(cnt_row[0]) == 150
    finally:
        conn.close()


def test_audit_immutability_and_privacy_consent_triggers(tmp_path: Path) -> None:
    """P2-PRIV-01..07: append-only AUDIT_LOGS, actor_id match, Zero-Transcript, & TTL checks."""
    db_path = tmp_path / "privacy.db"
    key = os.urandom(32)
    conn = open_encrypted_connection(db_path, key)
    try:
        apply_migrations(conn)
        _seed_parent_child_session(conn, parent_id="admin-1", role="ADMIN_PARENT", active=1)
        _seed_parent_child_session(conn, parent_id="admin-2", role="ADMIN_PARENT", active=1)
        _seed_parent_child_session(conn, parent_id="caregiver-1", role="CAREGIVER", active=1)

        # Missing privacy_policy must fail closed for non-null transcripts
        now = datetime.now(tz=UTC)
        conn.execute("BEGIN IMMEDIATE;")
        with pytest.raises(Exception, match="privacy consent"):
            conn.execute(
                """
                INSERT INTO SESSION_EVENTS VALUES (
                    'evt-no-policy', 'sess-1', 'idem-no-policy', 'CHILD_UTTERANCE', 'CHILD',
                    '{}', 'hello world', ?, ?
                );
                """,
                (now.isoformat(), (now + timedelta(days=1)).isoformat()),
            )
        conn.execute("ROLLBACK;")

        # CAREGIVER cannot approve privacy consent
        with pytest.raises(PrivacyConsentError, match="ADMIN_PARENT"):
            apply_privacy_policy_consent(
                conn,
                zero_transcript_mode=True,
                retain_emergency_trigger_phrase_opt_in=False,
                transcript_ttl_days=0,
                approved_by_parent_id="caregiver-1",
                policy_version=1,
            )

        # Cross-admin actor mismatch in direct SQL rejected by SYSTEM_STATE trigger
        approved_iso = now.isoformat()
        snap_hash = compute_policy_snapshot_sha256(
            zero_transcript_mode=False,
            retain_emergency_trigger_phrase_opt_in=False,
            transcript_ttl_days=7,
            approved_by_parent_id="admin-1",
            approved_at_utc=approved_iso,
            policy_version=1,
        )
        mismatched_doc = {
            "zero_transcript_mode": False,
            "retain_emergency_trigger_phrase_opt_in": False,
            "transcript_ttl_days": 7,
            "approved_by_parent_id": "admin-1",
            "approved_at_utc": approved_iso,
            "policy_version": 1,
            "consent_audit_event_id": "audit-mismatch-1",
            "policy_snapshot_sha256": snap_hash,
        }
        mismatched_json = json.dumps(mismatched_doc, separators=(",", ":"), sort_keys=True)
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            INSERT INTO AUDIT_LOGS VALUES (
                'audit-mismatch-1', NULL, ?, 'admin-2', 'ADMIN_PARENT',
                '127.0.0.1', 'PRIVACY_CONSENT_UPDATED', 'privacy_policy',
                '{}', ?, 'SUCCEEDED'
            );
            """,
            (approved_iso, mismatched_json),
        )
        with pytest.raises(Exception, match="ADMIN_PARENT consent"):
            conn.execute(
                "INSERT INTO SYSTEM_STATE VALUES ('privacy_policy', ?, ?);",
                (mismatched_json, approved_iso),
            )
        conn.execute("ROLLBACK;")

        # Valid Zero-Transcript Mode + emergency trigger opt-in
        apply_privacy_policy_consent(
            conn,
            zero_transcript_mode=True,
            retain_emergency_trigger_phrase_opt_in=True,
            transcript_ttl_days=7,
            approved_by_parent_id="admin-1",
            policy_version=1,
        )

        # Direct SQL non-null normal utterance blocked under Zero-Transcript Mode
        conn.execute("BEGIN IMMEDIATE;")
        with pytest.raises(Exception, match="Zero-Transcript"):
            conn.execute(
                """
                INSERT INTO SESSION_EVENTS VALUES (
                    'evt-zt-blocked', 'sess-1', 'idem-zt-1', 'CHILD_UTTERANCE', 'CHILD',
                    '{}', 'normal speech', ?, ?
                );
                """,
                (now.isoformat(), (now + timedelta(days=2)).isoformat()),
            )
        conn.execute("ROLLBACK;")

        # NULL utterance allowed & voice EMERGENCY_TRIGGER allowed when opted in
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            INSERT INTO SESSION_EVENTS VALUES (
                'evt-zt-null', 'sess-1', 'idem-zt-2', 'CHILD_UTTERANCE', 'CHILD',
                '{"intent":"done"}', NULL, ?, NULL
            );
            """,
            (now.isoformat(),),
        )
        conn.execute(
            """
            INSERT INTO SESSION_EVENTS VALUES (
                'evt-emg-ok', 'sess-1', 'idem-emg-1', 'EMERGENCY_TRIGGER', 'CHILD',
                '{"severity":"critical"}', 'help there is smoke', ?, ?
            );
            """,
            (now.isoformat(), (now + timedelta(days=7)).isoformat()),
        )
        # Updating a NULL row into non-null under Zero-Transcript Mode also rejected
        with pytest.raises(Exception, match="Zero-Transcript"):
            conn.execute(
                """
                UPDATE SESSION_EVENTS
                SET transcript_text_nullable = 'bypass',
                    transcript_expires_at_utc = ?
                WHERE id = 'evt-zt-null';
                """,
                ((now + timedelta(days=1)).isoformat(),),
            )
        conn.execute("ROLLBACK;")

        # AUDIT_LOGS immutable against UPDATE and DELETE
        conn.execute("BEGIN IMMEDIATE;")
        with pytest.raises(Exception, match="append-only"):
            conn.execute("UPDATE AUDIT_LOGS SET outcome = 'TAMPERED';")
        with pytest.raises(Exception, match="append-only"):
            conn.execute("DELETE FROM AUDIT_LOGS;")
        conn.execute("ROLLBACK;")
    finally:
        conn.close()


def test_atomic_scrub_rollback_leaves_zero_partial_state(tmp_path: Path) -> None:
    """P2-BAK-COORD-01: failed audit write inside Phase A rolls back transcript scrub cleanly."""
    db_path = tmp_path / "scrub_atomic.db"
    key = os.urandom(32)
    conn = open_encrypted_connection(db_path, key)
    try:
        apply_migrations(conn)
        _seed_parent_child_session(conn, parent_id="admin-1")
        apply_privacy_policy_consent(
            conn,
            zero_transcript_mode=False,
            retain_emergency_trigger_phrase_opt_in=False,
            transcript_ttl_days=7,
            approved_by_parent_id="admin-1",
            policy_version=1,
        )
        old = datetime.now(tz=UTC) - timedelta(days=10)
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            INSERT INTO SESSION_EVENTS VALUES (
                'evt-exp', 'sess-1', 'idem-exp', 'CHILD_UTTERANCE', 'CHILD',
                '{}', 'old text', ?, ?
            );
            """,
            (old.isoformat(), (old + timedelta(days=2)).isoformat()),
        )
        # Inject trigger forcing AUDIT_LOGS insert during scrub to abort
        conn.execute(
            """
            CREATE TRIGGER trg_fail_scrub_audit
            BEFORE INSERT ON AUDIT_LOGS
            WHEN NEW.action = 'PRIVACY_RETENTION_SCRUB'
            BEGIN
                SELECT RAISE(ABORT, 'injected audit write fault');
            END;
            """
        )
        conn.execute("COMMIT;")

        with pytest.raises(PersistenceError, match="scrub failed"):
            scrub_expired_transcripts(conn)

        row = conn.execute(
            "SELECT transcript_text_nullable FROM SESSION_EVENTS WHERE id = 'evt-exp';"
        ).fetchone()
        assert row == ("old text",)
    finally:
        conn.close()


def test_storage_healthy_probe_requires_both_quick_check_and_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2-MIG-04: read-only failure fails STORAGE_HEALTHY even when PRAGMA quick_check passes."""
    db_path = tmp_path / "health.db"
    key = os.urandom(32)
    conn = open_encrypted_connection(db_path, key)
    apply_migrations(conn)
    conn.close()

    coordinator = PrimaryWriterCoordinator()
    healthy = check_storage_healthy(db_path, key, writer_lock=coordinator)
    assert healthy.healthy is True
    assert healthy.quick_check_ok is True
    assert healthy.write_probe_ok is True

    # Simulate read-only/unwritable storage on an isolated DB copy
    ro_db = tmp_path / "ro_health.db"
    ro_init = open_encrypted_connection(ro_db, key)
    apply_migrations(ro_init)
    run_wal_checkpoint(ro_init, mode="TRUNCATE")
    ro_init.close()

    os.chmod(ro_db, 0o400)
    try:
        ro_probe = check_storage_healthy(ro_db, key, writer_lock=coordinator)
        assert ro_probe.quick_check_ok is True
        assert ro_probe.write_probe_ok is False
        assert ro_probe.healthy is False
    finally:
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(f"{ro_db}{suffix}")
            if candidate.exists():
                os.chmod(candidate, 0o600)

    # Simulate unmigrated DB (missing SYSTEM_STATE) -> healthy=False
    unmigrated = tmp_path / "empty.db"
    c2 = open_encrypted_connection(unmigrated, key)
    c2.close()
    empty_probe = check_storage_healthy(unmigrated, key)
    assert empty_probe.healthy is False
    assert empty_probe.detail_code == "SCHEMA_UNINITIALIZED"

    # Also test checksum mismatch fails migrations
    bad_conn = open_encrypted_connection(db_path, key)
    try:
        bad_conn.execute("BEGIN IMMEDIATE;")
        bad_conn.execute("UPDATE schema_migrations SET checksum_sha256 = 'deadbeef';")
        bad_conn.execute("COMMIT;")
        with pytest.raises(MigrationError, match="checksum mismatch"):
            apply_migrations(bad_conn)
    finally:
        bad_conn.close()


def test_privacy_revocation_delete_guard_and_ttl_boundaries(tmp_path: Path) -> None:
    """Tests Migration v2 delete guard, consent revocation/deactivation, and TTL bounds."""
    db_path = tmp_path / "revocation.db"
    key = os.urandom(32)
    conn = open_encrypted_connection(db_path, key)
    try:
        apply_migrations(conn)
        _seed_parent_child_session(conn, parent_id="admin-1", role="ADMIN_PARENT", active=1)

        # Direct AUDIT_LOGS consent insert with SYSTEM role must abort
        now = datetime.now(tz=UTC)
        conn.execute("BEGIN IMMEDIATE;")
        with pytest.raises(Exception, match="ADMIN_PARENT"):
            conn.execute(
                """
                INSERT INTO AUDIT_LOGS VALUES (
                    'audit-sys-consent', NULL, ?, 'system:worker', 'SYSTEM',
                    '127.0.0.1', 'PRIVACY_CONSENT_UPDATED', 'privacy_policy',
                    '{}', '{}', 'SUCCEEDED'
                );
                """,
                (now.isoformat(),),
            )
        conn.execute("ROLLBACK;")

        apply_privacy_policy_consent(
            conn,
            zero_transcript_mode=False,
            retain_emergency_trigger_phrase_opt_in=True,
            transcript_ttl_days=7,
            approved_by_parent_id="admin-1",
            policy_version=1,
            approved_at_utc=now,
        )

        # SYSTEM_STATE privacy_policy delete must fail closed (Migration v2 trigger)
        conn.execute("BEGIN IMMEDIATE;")
        with pytest.raises(Exception, match="delete prohibited"):
            conn.execute("DELETE FROM SYSTEM_STATE WHERE key = 'privacy_policy';")
        conn.execute("ROLLBACK;")

        # TTL overflow expiry rejected in standard mode
        conn.execute("BEGIN IMMEDIATE;")
        with pytest.raises(Exception, match="exceeds approved TTL"):
            conn.execute(
                """
                INSERT INTO SESSION_EVENTS VALUES (
                    'evt-over-ttl', 'sess-1', 'idem-over-ttl', 'CHILD_UTTERANCE', 'CHILD',
                    '{}', 'valid text', ?, ?
                );
                """,
                (now.isoformat(), (now + timedelta(days=10)).isoformat()),
            )
        conn.execute("ROLLBACK;")

        # Valid transcript within 7-day TTL written cleanly
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            INSERT INTO SESSION_EVENTS VALUES (
                'evt-std-ok', 'sess-1', 'idem-std-ok', 'CHILD_UTTERANCE', 'CHILD',
                '{"step":"done"}', 'retained temporarily', ?, ?
            );
            """,
            (now.isoformat(), (now + timedelta(days=3)).isoformat()),
        )
        conn.execute("COMMIT;")

        # Revoke/downgrade consent -> policy_version=2 + immediate scrub of retained transcript
        snap, scrub = revoke_or_downgrade_privacy_consent(
            conn,
            approved_by_parent_id="admin-1",
            zero_transcript_mode=True,
            retain_emergency_trigger_phrase_opt_in=False,
            transcript_ttl_days=0,
            now_utc=now + timedelta(minutes=5),
        )
        assert snap.policy_version == 2
        assert snap.zero_transcript_mode is True
        assert scrub.scrubbed_rows == 1
        assert conn.execute(
            "SELECT transcript_text_nullable FROM SESSION_EVENTS WHERE id = 'evt-std-ok';"
        ).fetchone() == (None,)

        # Switch back to standard mode, then deactivate approving admin-1 -> writes fail closed
        apply_privacy_policy_consent(
            conn,
            zero_transcript_mode=False,
            retain_emergency_trigger_phrase_opt_in=False,
            transcript_ttl_days=7,
            approved_by_parent_id="admin-1",
            policy_version=3,
            approved_at_utc=now + timedelta(minutes=10),
        )
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("UPDATE PARENT_ACCOUNTS SET active = 0 WHERE id = 'admin-1';")
        with pytest.raises(Exception, match="privacy consent"):
            conn.execute(
                """
                INSERT INTO SESSION_EVENTS VALUES (
                    'evt-after-deact', 'sess-1', 'idem-deact', 'CHILD_UTTERANCE', 'CHILD',
                    '{}', 'should reject', ?, ?
                );
                """,
                (now.isoformat(), (now + timedelta(days=2)).isoformat()),
            )
        conn.execute("ROLLBACK;")
    finally:
        conn.close()


@pytest.mark.parametrize(
    "crash_stage",
    [
        "before_revocation_commit",
        "after_revocation_commit",
        "during_scrub",
        "during_vacuum",
        "during_wal_checkpoint",
        "before_cleanup_complete",
    ],
)
def test_privacy_revocation_crash_recovery_state_machine(
    tmp_path: Path,
    crash_stage: str,
) -> None:
    """§6.3: crash at every revocation stage keeps CLEANUP_PENDING fail-closed until reconciled."""
    db_path = tmp_path / "privacy_recovery.db"
    key = os.urandom(32)
    coordinator = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, key, create_incremental_vacuum=True)
    try:
        assert apply_migrations(conn) == LATEST_SCHEMA_VERSION
        _seed_parent_child_session(conn, parent_id="admin-1", role="ADMIN_PARENT", active=1)
        now = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)

        apply_privacy_policy_consent(
            conn,
            zero_transcript_mode=False,
            retain_emergency_trigger_phrase_opt_in=True,
            transcript_ttl_days=7,
            approved_by_parent_id="admin-1",
            policy_version=1,
            approved_at_utc=now,
            writer_lock=coordinator,
        )
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            INSERT INTO SESSION_EVENTS VALUES (
                'evt-secret', 'sess-1', 'idem-secret', 'CHILD_UTTERANCE', 'CHILD',
                '{"step":"ask"}', 'sensitive spoken text', ?, ?
            );
            """,
            (now.isoformat(), (now + timedelta(days=3)).isoformat()),
        )
        conn.execute("COMMIT;")

        def _inject(stage: str) -> None:
            if stage == crash_stage:
                raise RuntimeError(f"Crash at {stage}")

        with pytest.raises((PersistenceError, RuntimeError)):
            revoke_or_downgrade_privacy_consent(
                conn,
                approved_by_parent_id="admin-1",
                zero_transcript_mode=True,
                retain_emergency_trigger_phrase_opt_in=False,
                transcript_ttl_days=0,
                now_utc=now + timedelta(minutes=1),
                writer_lock=coordinator,
                stage_hook=_inject,
            )

        if crash_stage == "before_revocation_commit":
            assert get_privacy_cleanup_state(conn) is None
            rec0 = reconcile_pending_privacy_cleanup(conn, writer_lock=coordinator)
            assert rec0.had_pending_cleanup is False
            return

        # All post-commit crashes MUST remain durably in CLEANUP_PENDING and block re-enablement
        state = get_privacy_cleanup_state(conn)
        assert state is not None and state.status == "CLEANUP_PENDING"

        # Health probe distinguishes intact/writable DB from recovery_ready=False
        probe = check_storage_healthy(
            db_path,
            key,
            usage_ratio_provider=lambda _fd: 0.50,
        )
        assert probe.quick_check_ok is True
        assert probe.write_probe_ok is True
        assert probe.recovery_ready is False
        assert probe.detail_code == "PRIVACY_CLEANUP_PENDING"

        # 1. Re-enabling transcript retention via Python API fails closed
        with pytest.raises(PrivacyConsentError, match="CLEANUP_PENDING"):
            apply_privacy_policy_consent(
                conn,
                zero_transcript_mode=False,
                retain_emergency_trigger_phrase_opt_in=False,
                transcript_ttl_days=7,
                approved_by_parent_id="admin-1",
                policy_version=3,
                approved_at_utc=now + timedelta(minutes=2),
                writer_lock=coordinator,
            )

        # 2. Direct SQL trigger guards block non-null transcript writes, delete, & auditless clear
        conn.execute("BEGIN IMMEDIATE;")
        with pytest.raises(Exception, match="privacy consent|CLEANUP_PENDING"):
            conn.execute(
                """
                INSERT INTO SESSION_EVENTS VALUES (
                    'evt-blocked', 'sess-1', 'idem-blocked', 'CHILD_UTTERANCE', 'CHILD',
                    '{}', 'should block', ?, NULL
                );
                """,
                (now.isoformat(),),
            )
        conn.execute("ROLLBACK;")

        conn.execute("BEGIN IMMEDIATE;")
        with pytest.raises(Exception, match="delete prohibited|CLEANUP_PENDING"):
            conn.execute(
                "DELETE FROM SYSTEM_STATE WHERE key = 'privacy_cleanup_state';"
            )
        conn.execute("ROLLBACK;")

        conn.execute("BEGIN IMMEDIATE;")
        with pytest.raises(
            Exception, match="PRIVACY_CLEANUP_COMPLETED|unscrubbed disallowed transcripts remain"
        ):
            conn.execute(
                """
                UPDATE SYSTEM_STATE
                SET value_json = '{"status":"CLEANUP_COMPLETE","cleanup_audit_event_id":"fake"}'
                WHERE key = 'privacy_cleanup_state';
                """
            )
        conn.execute("ROLLBACK;")

        # 3. Startup reconciliation completes scrub + incremental_vacuum + WAL truncate + COMPLETE
        recovery = reconcile_pending_privacy_cleanup(
            conn,
            now_utc=now + timedelta(minutes=3),
            writer_lock=coordinator,
        )
        assert recovery.had_pending_cleanup is True
        assert recovery.status == "CLEANUP_COMPLETE"
        assert recovery.scrub_result is not None
        assert recovery.scrub_result.incremental_vacuum_ran is True
        assert conn.execute(
            "SELECT transcript_text_nullable FROM SESSION_EVENTS WHERE id = 'evt-secret';"
        ).fetchone() == (None,)

        # Idempotent re-run reports no pending cleanup
        recovery_again = reconcile_pending_privacy_cleanup(conn, writer_lock=coordinator)
        assert recovery_again.had_pending_cleanup is False
        assert recovery_again.status == "CLEANUP_COMPLETE"

        # Now parent consent may safely re-enable standard mode if desired
        snap_reenable = apply_privacy_policy_consent(
            conn,
            zero_transcript_mode=False,
            retain_emergency_trigger_phrase_opt_in=False,
            transcript_ttl_days=7,
            approved_by_parent_id="admin-1",
            policy_version=3,
            approved_at_utc=now + timedelta(minutes=4),
            writer_lock=coordinator,
        )
        assert snap_reenable.zero_transcript_mode is False
    finally:
        conn.close()


def test_direct_sql_bypass_attempts_blocked_by_system_state_triggers(tmp_path: Path) -> None:
    """Section D: verify SQLCipher triggers block all 9 direct SQL state bypass attacks."""
    db_path = tmp_path / "sql_bypass.db"
    key = os.urandom(32)
    coordinator = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, key, create_incremental_vacuum=True)
    try:
        assert apply_migrations(conn) == LATEST_SCHEMA_VERSION
        _seed_parent_child_session(conn, parent_id="admin-1", role="ADMIN_PARENT", active=1)
        now = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)

        # 4. Direct INSERT of fabricated CLEANUP_COMPLETE (before any revocation)
        conn.execute("BEGIN IMMEDIATE;")
        with pytest.raises(Exception, match="missing audit|PRIVACY_CLEANUP_COMPLETED"):
            conn.execute(
                "INSERT INTO SYSTEM_STATE VALUES "
                "('privacy_cleanup_state', json_object('status', 'CLEANUP_COMPLETE', "
                "'cleanup_audit_event_id', 'fake-id'), ?);",
                (now.isoformat(),),
            )
        conn.execute("ROLLBACK;")

        # Set valid consent + stored transcript, then crash cleanly after CLEANUP_PENDING commit
        apply_privacy_policy_consent(
            conn,
            zero_transcript_mode=False,
            retain_emergency_trigger_phrase_opt_in=False,
            transcript_ttl_days=7,
            approved_by_parent_id="admin-1",
            policy_version=1,
            approved_at_utc=now,
            writer_lock=coordinator,
        )
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            "INSERT INTO SESSION_EVENTS VALUES "
            "('evt-1', 'sess-1', 'idem-1', 'CHILD_UTTERANCE', 'CHILD', "
            "'{}', 'secret speech', ?, ?);",
            (now.isoformat(), (now + timedelta(days=2)).isoformat()),
        )
        conn.execute("COMMIT;")

        with pytest.raises(RuntimeError, match="Crash at after_revocation_commit"):
            revoke_or_downgrade_privacy_consent(
                conn,
                approved_by_parent_id="admin-1",
                now_utc=now + timedelta(minutes=1),
                writer_lock=coordinator,
                stage_hook=lambda s: (_ for _ in ()).throw(RuntimeError(f"Crash at {s}"))
                if s == "after_revocation_commit"
                else None,
            )

        sqlcipher_mod = load_sqlcipher_module()

        def _assert_sql_aborts(sql: str, *params: Any) -> None:
            conn.execute("BEGIN IMMEDIATE;")
            with pytest.raises(sqlcipher_mod.Error):
                conn.execute(sql, params)
            conn.execute("ROLLBACK;")

        # 1. CLEANUP_PENDING -> IDLE or bogus status
        _assert_sql_aborts(
            "UPDATE SYSTEM_STATE SET value_json = json_object('status', 'IDLE') "
            "WHERE key = 'privacy_cleanup_state';"
        )
        # 2. Renaming privacy_cleanup_state key
        _assert_sql_aborts(
            "UPDATE SYSTEM_STATE SET key = 'renamed_cleanup' "
            "WHERE key = 'privacy_cleanup_state';"
        )
        # 3. Renaming privacy_policy key (away from or onto)
        _assert_sql_aborts(
            "UPDATE SYSTEM_STATE SET key = 'renamed_policy' WHERE key = 'privacy_policy';"
        )
        # 5. Direct INSERT OR REPLACE of protected rows
        _assert_sql_aborts(
            "INSERT OR REPLACE INTO SYSTEM_STATE VALUES "
            "('privacy_cleanup_state', json_object('status', 'CLEANUP_COMPLETE', "
            "'cleanup_audit_event_id', 'fake'), ?);",
            now.isoformat(),
        )
        _assert_sql_aborts(
            "INSERT OR REPLACE INTO SYSTEM_STATE VALUES "
            "('privacy_policy', json_object('zero_transcript_mode', 0), ?);",
            now.isoformat(),
        )
        # 6. Deleting protected rows while pending
        _assert_sql_aborts("DELETE FROM SYSTEM_STATE WHERE key = 'privacy_cleanup_state';")
        _assert_sql_aborts("DELETE FROM SYSTEM_STATE WHERE key = 'privacy_policy';")
        # 7. Policy re-enablement during CLEANUP_PENDING
        _assert_sql_aborts(
            "UPDATE SYSTEM_STATE "
            "SET value_json = json_set(value_json, '$.zero_transcript_mode', 0) "
            "WHERE key = 'privacy_policy';"
        )
        # 8. Fabricated audit reference on CLEANUP_COMPLETE
        _assert_sql_aborts(
            "UPDATE SYSTEM_STATE SET value_json = json_object('status', 'CLEANUP_COMPLETE', "
            "'cleanup_audit_event_id', 'fabricated') WHERE key = 'privacy_cleanup_state';"
        )
        # 9. Transitioning CLEANUP_PENDING -> CLEANUP_COMPLETE while unscrubbed transcripts remain
        #    (even if a SYSTEM PRIVACY_CLEANUP_COMPLETED audit row were inserted!)
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            INSERT INTO AUDIT_LOGS VALUES (
                'audit-clean-unscrubbed', NULL, ?, 'system:test', 'SYSTEM',
                'local:daemon', 'PRIVACY_CLEANUP_COMPLETED', 'privacy_cleanup_state',
                '{}', '{}', 'SUCCEEDED'
            );
            """,
            (now.isoformat(),),
        )
        with pytest.raises(Exception, match="unscrubbed"):
            conn.execute(
                "UPDATE SYSTEM_STATE SET value_json = json_object('status', 'CLEANUP_COMPLETE', "
                "'cleanup_audit_event_id', 'audit-clean-unscrubbed') "
                "WHERE key = 'privacy_cleanup_state';"
            )
        conn.execute("ROLLBACK;")

        # Legitimate recovery reconciles cleanly -> CLEANUP_COMPLETE
        res = reconcile_pending_privacy_cleanup(conn, writer_lock=coordinator)
        assert res.status == "CLEANUP_COMPLETE"
        # Deleting completed state ALSO remains blocked by SQL trigger
        _assert_sql_aborts("DELETE FROM SYSTEM_STATE WHERE key = 'privacy_cleanup_state';")
    finally:
        conn.close()

