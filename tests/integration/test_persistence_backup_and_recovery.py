"""Integration tests for encrypted backups, 10-step consistency, FS security, & restore."""

from __future__ import annotations

import errno
import json
import os
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from homeguard.config.logging import (
    INVALID_DIAGNOSTIC_EVENT,
    REDACTED_INVALID_VALUE,
    configure_logging,
)
from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.backup import BackupService
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    WalCheckpointResult,
    check_storage_healthy,
    open_encrypted_connection,
    run_wal_checkpoint,
)
from homeguard.persistence.errors import (
    BackupBusyError,
    BackupError,
    BackupMetadataError,
    BackupUnsupportedFilesystemError,
    BackupVerificationError,
    PathSecurityError,
)
from homeguard.persistence.fs_security import (
    directory_lock,
    measure_filesystem_usage_ratio,
    open_validated_directory_fd,
    sync_and_open_readonly,
)
from homeguard.persistence.keys import DevLocalKeyProvider
from homeguard.persistence.migrations import apply_migrations
from homeguard.persistence.privacy import apply_privacy_policy_consent
from homeguard.persistence.storage_monitor import StorageMonitor


def _setup_populated_db(tmp_path: Path) -> tuple[Path, DevLocalKeyProvider, BackupService]:
    db_path = tmp_path / "primary.db"
    staging_dir = tmp_path / "staging"
    backup_dir = tmp_path / "backups"
    provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=os.urandom(32),
        backup_master_key=os.urandom(32),
    )
    coordinator = PrimaryWriterCoordinator()

    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        apply_migrations(conn)
        now = datetime.now(tz=UTC)
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            INSERT INTO PARENT_ACCOUNTS (
                id, username, argon2_hash, totp_secret_enc, role, active, created_at_utc
            ) VALUES (
                'admin-1', 'parent', 'hash', NULL, 'ADMIN_PARENT', 1, ?
            );
            """,
            (now.isoformat(),),
        )
        conn.execute("INSERT INTO CHILDREN VALUES ('child-1', 'Alex', 9, 1.0, 1);")
        conn.execute(
            """
            INSERT INTO ROUTINES VALUES (
                'routine-1', 'child-1', 'After School', 31, '15:00', '17:00', '20:30', 1
            );
            """
        )
        conn.execute(
            """
            INSERT INTO SESSIONS VALUES (
                'sess-1', 'child-1', 'routine-1', NULL,
                'CHILD_SELF_CONFIRMED', 'SESSION_ACTIVE', NULL, NULL, ?, NULL
            );
            """,
            (now.isoformat(),),
        )
        conn.execute("COMMIT;")

        apply_privacy_policy_consent(
            conn,
            zero_transcript_mode=False,
            retain_emergency_trigger_phrase_opt_in=False,
            transcript_ttl_days=7,
            approved_by_parent_id="admin-1",
            policy_version=1,
            writer_lock=coordinator,
        )

        old_ts = now - timedelta(days=10)
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            """
            INSERT INTO SESSION_EVENTS VALUES (
                'evt-expired', 'sess-1', 'idem-exp', 'CHILD_UTTERANCE', 'CHILD',
                '{"step":"done"}', 'expired text', ?, ?
            );
            """,
            (old_ts.isoformat(), (old_ts + timedelta(days=3)).isoformat()),
        )
        conn.execute(
            """
            INSERT INTO SESSION_EVENTS VALUES (
                'evt-active', 'sess-1', 'idem-act', 'EMERGENCY_TRIGGER', 'CHILD',
                '{"severity":"critical"}', 'active text', ?, ?
            );
            """,
            (now.isoformat(), (now + timedelta(days=5)).isoformat()),
        )
        conn.execute("COMMIT;")
        run_wal_checkpoint(conn, mode="TRUNCATE")
    finally:
        conn.close()

    service = BackupService(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        local_staging_dir=staging_dir,
        backup_dir=backup_dir,
        key_provider=provider,
        writer_coordinator=coordinator,
    )
    return db_path, provider, service


def test_backup_verify_and_restore_roundtrip(tmp_path: Path) -> None:
    """Full Phase A scrub + 10-step backup + ?mode=ro verification + DEK restore round-trip."""
    db_path, provider, service = _setup_populated_db(tmp_path)
    artifact = service.create_backup()

    assert artifact.payload_path.exists()
    assert artifact.metadata_path.exists()
    assert artifact.scrub_result.scrubbed_rows == 1
    assert artifact.payload_path.read_bytes()[:16] != b"SQLite format 3\x00"

    # Staging directory contains zero leftover DB or sidecars (only lock file)
    leftover = [p.name for p in (tmp_path / "staging").iterdir()]
    assert leftover == [".homeguard_backup.lock"]

    report = service.verify_backup(artifact.backup_id)
    assert report.verified is True
    assert report.metadata.metadata_version == 1

    restore_target = tmp_path / "restored.db"
    restored = service.restore_backup(artifact.backup_id, target_db_path=restore_target)
    assert restored.restored_db_path == restore_target

    rconn = open_encrypted_connection(restore_target, provider.get_primary_dek())
    try:
        rows = rconn.execute(
            "SELECT id, transcript_text_nullable FROM SESSION_EVENTS ORDER BY id ASC;"
        ).fetchall()
        assert rows == [("evt-active", "active text"), ("evt-expired", None)]
    finally:
        rconn.close()


def test_tampered_metadata_rejected_before_opening_sqlcipher(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Modified salt, KDF params, backup_id, or payload_sha256 fails before SQLCipher open."""
    _, _, service = _setup_populated_db(tmp_path)
    artifact = service.create_backup()
    original_meta = json.loads(artifact.metadata_path.read_text(encoding="utf-8"))

    # Spy on open_encrypted_connection inside backup module: must NOT be called on MAC failure
    sqlcipher_calls = 0
    real_open = open_encrypted_connection

    def spy_open(*args: Any, **kwargs: Any) -> Any:
        nonlocal sqlcipher_calls
        sqlcipher_calls += 1
        return real_open(*args, **kwargs)

    monkeypatch.setattr("homeguard.persistence.backup.open_encrypted_connection", spy_open)

    mutations: list[tuple[str, Any]] = [
        ("payload_sha256", "0" * 64),
        ("kdf_salt_b64", "AAAAAAAAAAAAAAAAAAAAAA=="),
        ("backup_id", "hg-tampered-id"),
        ("metadata_version", 99),
        (
            "kdf_params",
            {
                "time_cost": 4,
                "memory_cost_kib": 65536,
                "parallelism": 1,
                "version": 19,
                "hash_len": 32,
            },
        ),
    ]
    for key, val in mutations:
        bad = dict(original_meta)
        bad[key] = val
        artifact.metadata_path.write_text(json.dumps(bad), encoding="utf-8")
        with pytest.raises(BackupMetadataError):
            service.verify_backup(artifact.backup_id)
        with pytest.raises(BackupMetadataError):
            service.restore_backup(artifact.backup_id, target_db_path=tmp_path / "nope.db")

    assert sqlcipher_calls == 0

    # Restore valid metadata and tamper payload bytes instead -> rejected via SHA-256 pre-decrypt
    artifact.metadata_path.write_text(json.dumps(original_meta), encoding="utf-8")
    payload_bytes = bytearray(artifact.payload_path.read_bytes())
    payload_bytes[-1] ^= 0xFF
    artifact.payload_path.write_bytes(bytes(payload_bytes))
    with pytest.raises(BackupVerificationError, match="SHA-256"):
        service.verify_backup(artifact.backup_id)
    assert sqlcipher_calls == 0


def test_sync_and_open_ro_uses_writable_fd_and_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2-BAK-SYNC-01: O_RDWR sync -> close -> O_RDONLY pin; fsync error fails closed."""
    staging = tmp_path / "sync_stage"
    dir_fd = open_validated_directory_fd(staging, environment=EnvironmentMode.TEST)
    try:
        fd = os.open("sample.db", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=dir_fd)
        os.write(fd, b"encrypted-payload")
        os.close(fd)

        ro_fd, identity = sync_and_open_readonly(dir_fd, "sample.db")
        try:
            st = os.fstat(ro_fd)
            assert (st.st_dev, st.st_ino) == (identity.st_dev, identity.st_ino)
        finally:
            os.close(ro_fd)

        def fail_fsync(_fd: int) -> None:
            raise OSError(errno.EIO, "simulated disk write failure")

        monkeypatch.setattr("os.fsync", fail_fsync)
        with pytest.raises(BackupVerificationError, match="Synchronization failed"):
            sync_and_open_readonly(dir_fd, "sample.db")
    finally:
        os.close(dir_fd)


def test_concurrent_writer_snapshot_consistency_and_interruption(tmp_path: Path) -> None:
    """P2-BAK-COORD-02: Candidate 1 isolates concurrent writes; crashes keep primary intact."""
    db_path, provider, service = _setup_populated_db(tmp_path)
    low_usage = lambda _fd: 0.50  # noqa: E731
    first_backup = service.create_backup(usage_ratio_provider=low_usage)

    writer_errors: list[str] = []

    def inject_concurrent_commit() -> None:
        def _worker() -> None:
            try:
                wc = open_encrypted_connection(
                    db_path,
                    provider.get_primary_dek(),
                    create_incremental_vacuum=False,
                )
                try:
                    now = datetime.now(tz=UTC).isoformat()
                    wc.execute("BEGIN IMMEDIATE;")
                    wc.execute(
                        """
                        INSERT INTO SESSIONS VALUES (
                            'sess-concurrent', 'child-1', 'routine-1', NULL,
                            'CHILD_SELF_CONFIRMED', 'SESSION_ACTIVE', NULL, NULL, ?, NULL
                        );
                        """,
                        (now,),
                    )
                    wc.execute(
                        """
                        INSERT INTO SESSION_EVENTS VALUES (
                            'evt-concurrent', 'sess-concurrent', 'idem-conc',
                            'ARRIVAL_PROMPT', 'SYSTEM', '{}', NULL, ?, NULL
                        );
                        """,
                        (now,),
                    )
                    wc.execute("COMMIT;")
                finally:
                    wc.close()
            except Exception as exc:
                writer_errors.append(repr(exc))

        t = threading.Thread(target=_worker)
        t.start()
        t.join()

    second_backup = service.create_backup(
        before_export_hook=inject_concurrent_commit,
        usage_ratio_provider=low_usage,
    )
    assert writer_errors == []

    # Exported snapshot must NOT contain partial or post-snapshot concurrent session
    _, bk = provider.get_backup_master_key(second_backup.metadata.key_version)
    from homeguard.persistence.keys import derive_backup_keys

    dk = derive_backup_keys(
        backup_master_key=bk,
        kdf_salt=second_backup.metadata.kdf_salt_bytes(),
        key_version=second_backup.metadata.key_version,
        backup_id=second_backup.backup_id,
    )
    bconn = open_encrypted_connection(
        second_backup.payload_path, dk.backup_db_key, readonly=True, enable_wal=False
    )
    try:
        conc = bconn.execute(
            "SELECT COUNT(*) FROM SESSION_EVENTS WHERE id = 'evt-concurrent';"
        ).fetchone()
        assert conc == (0,)
    finally:
        bconn.close()

    # Live primary database MUST have the concurrent commit intact
    pconn = open_encrypted_connection(
        db_path, provider.get_primary_dek(), create_incremental_vacuum=False
    )
    try:
        conc_live = pconn.execute(
            "SELECT COUNT(*) FROM SESSION_EVENTS WHERE id = 'evt-concurrent';"
        ).fetchone()
        assert conc_live == (1,)
    finally:
        pconn.close()

    # Aborted mid-export run leaves first/second verified backups intact and staging clean
    def abort_export() -> None:
        raise RuntimeError("simulated crash during export")

    with pytest.raises(Exception, match="simulated crash"):
        service.create_backup(
            before_export_hook=abort_export,
            usage_ratio_provider=low_usage,
        )
    assert service.verify_backup(first_backup.backup_id).verified is True
    assert service.verify_backup(second_backup.backup_id).verified is True


def test_mid_transfer_staging_toctou_and_sidecar_rejection(tmp_path: Path) -> None:
    """P2-BAK-SNAP-01 & P2-BAK-SNAP-03: rejects staging TOCTOU changes & unexpected sidecars."""
    _, _, service = _setup_populated_db(tmp_path)

    def mutate_staging(staging_path: Path) -> None:
        # Append 1 byte to staged file after baseline fstat & transfer
        with open(staging_path, "ab") as f:
            f.write(b"\x00")

    with pytest.raises(BackupVerificationError, match="identity mismatch"):
        service.create_backup(before_publish_hook=mutate_staging)
    assert [p.name for p in (tmp_path / "backups").iterdir()] == [".homeguard_backup.lock"]

    # Unexpected sidecar creation right before sidecar check fails closed
    def create_rogue_sidecar() -> None:
        (tmp_path / "staging" / "rogue.db-wal").write_bytes(b"bad-wal")

    with pytest.raises(BackupVerificationError, match="sidecars"):
        service.create_backup(before_export_hook=create_rogue_sidecar)


def test_hardlink_unsupported_fails_closed_without_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2-BAK-FS-01: ENOTSUP on os.link fails closed with zero silent fallback."""
    _, _, service = _setup_populated_db(tmp_path)
    good = service.create_backup()

    def unsupported_link(*args: Any, **kwargs: Any) -> None:
        raise OSError(errno.ENOTSUP, "hard links unsupported")

    monkeypatch.setattr("os.link", unsupported_link)
    with pytest.raises(BackupUnsupportedFilesystemError, match="hard links"):
        service.create_backup()

    # Prior verified backup untouched; no leftover temp files remain
    entries = {p.name for p in (tmp_path / "backups").iterdir()}
    assert entries == {
        ".homeguard_backup.lock",
        good.payload_path.name,
        good.metadata_path.name,
    }


def test_macos_test_vs_local_appliance_ancestor_validation(tmp_path: Path) -> None:
    """P2-BAK-SNAP-04..05: TEST permits macOS root system links; custom symlink & prod fail."""
    # TEST mode validates tmp_path (under macOS /var -> /private/var) cleanly
    test_leaf = tmp_path / "valid_leaf"
    fd = open_validated_directory_fd(test_leaf, environment=EnvironmentMode.TEST)
    os.close(fd)

    # Custom user symlink intermediate dir must fail closed even in TEST mode
    real_parent = tmp_path / "real_parent"
    real_parent.mkdir(mode=0o700)
    sym_parent = tmp_path / "sym_parent"
    os.symlink(real_parent, sym_parent)
    with pytest.raises(PathSecurityError, match="symlink|Blocked"):
        open_validated_directory_fd(
            sym_parent / "child",
            environment=EnvironmentMode.TEST,
        )

    # LOCAL_APPLIANCE rejects /var or /tmp system symlinks AND unsafe group/world-writable dirs
    with pytest.raises(PathSecurityError):
        open_validated_directory_fd(
            Path("/tmp") / "prod_leaf",
            environment=EnvironmentMode.LOCAL_APPLIANCE,
        )
    sticky_parent = tmp_path / "sticky_shared"
    sticky_parent.mkdir(mode=0o1777)
    os.chmod(sticky_parent, 0o1777)
    with pytest.raises(PathSecurityError, match="write permissions"):
        open_validated_directory_fd(
            sticky_parent / "prod_leaf",
            environment=EnvironmentMode.LOCAL_APPLIANCE,
        )


def test_orphan_cleanup_pruning_threshold_and_lock_contention(tmp_path: Path) -> None:
    """Orphan cleanup, >85% pruning preserving >=1 verified backup, and lock contention."""
    _, _, service = _setup_populated_db(tmp_path)
    t0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    b1 = service.create_backup(now_utc=t0, usage_ratio_provider=lambda _fd: 0.50)
    b2 = service.create_backup(
        now_utc=t0 + timedelta(hours=1),
        usage_ratio_provider=lambda _fd: 0.50,
    )

    # Plant an orphaned .db.enc without metadata and a leftover temp file
    backup_dir = tmp_path / "backups"
    (backup_dir / "hg-orphan.db.enc").write_bytes(b"orphan")
    (backup_dir / ".leftover.tmp").write_bytes(b"tmp")

    report = service.cleanup_orphans_and_prune(
        now_utc=t0 + timedelta(hours=2),
        disk_usage_ratio=0.90,
    )
    assert "hg-orphan.db.enc" in report.removed_orphans
    assert ".leftover.tmp" in report.removed_orphans
    assert b1.backup_id in report.pruned_backups
    assert report.retained_backups == (b2.backup_id,)
    assert b2.payload_path.exists() and b2.metadata_path.exists()
    assert not b1.payload_path.exists()

    # Exclusive lock contention fails closed with BackupBusyError
    backup_dir_fd = open_validated_directory_fd(backup_dir, environment=EnvironmentMode.TEST)
    try:
        with (
            directory_lock(backup_dir_fd, label="test_contention"),
            pytest.raises(BackupBusyError),
        ):
            service.create_backup()
    finally:
        os.close(backup_dir_fd)


def test_restore_cross_device_activation_failure_and_crash_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P2-REST-01..03: cross-mount staging, prior DB+WAL preservation, and crash recovery."""
    db_path, provider, service = _setup_populated_db(tmp_path)
    artifact = service.create_backup()

    # Simulate an existing live target DB with uncheckpointed -wal frames (e.g. abrupt crash)
    target_db = tmp_path / "dest_mount" / "live.db"
    target_db.parent.mkdir(mode=0o700)
    tconn = open_encrypted_connection(target_db, provider.get_primary_dek())
    apply_migrations(tconn)
    run_wal_checkpoint(tconn, mode="TRUNCATE")
    tconn.execute("BEGIN IMMEDIATE;")
    tconn.execute("INSERT INTO CHILDREN VALUES ('child-existing', 'Existing', 7, 1.0, 1);")
    tconn.execute("COMMIT;")
    wal_file = Path(f"{target_db}-wal")
    assert wal_file.exists() and wal_file.stat().st_size > 0
    wal_snapshot = wal_file.read_bytes()
    # Close without truncate then restore pre-close WAL frames to simulate crash sidecar on disk
    tconn.close()
    wal_file.write_bytes(wal_snapshot)
    assert wal_file.exists() and wal_file.stat().st_size > 0

    # P2-REST-01: os.replace across devices would fail with EXDEV; restore uses destination FS
    def forbid_os_replace(*args: Any, **kwargs: Any) -> None:
        raise OSError(errno.EXDEV, "cross-device link")

    monkeypatch.setattr("os.replace", forbid_os_replace)

    # P2-REST-02: Activation failure preserves existing DB + WAL intact cleanly
    def abort_activation() -> None:
        raise RuntimeError("disk error during activation")

    with pytest.raises(RuntimeError, match="disk error"):
        service.restore_backup(
            artifact.backup_id,
            target_db_path=target_db,
            before_activate_hook=abort_activation,
        )
    assert wal_file.exists()
    check_existing = open_encrypted_connection(
        target_db, provider.get_primary_dek(), create_incremental_vacuum=False
    )
    try:
        assert (
            check_existing.execute(
                "SELECT display_name FROM CHILDREN WHERE id = 'child-existing';"
            ).fetchone()
            == ("Existing",)
        )
    finally:
        check_existing.close()

    # P2-REST-03: Crash immediately after atomic activation (before old sidecar cleanup)
    def crash_post_activation() -> None:
        raise RuntimeError("simulated crash post activation")

    with pytest.raises(RuntimeError, match="simulated crash post activation"):
        service.restore_backup(
            artifact.backup_id,
            target_db_path=target_db,
            after_activate_hook=crash_post_activation,
        )

    rec = service.reconcile_restore_activation(target_db_path=target_db)
    assert rec.recovered is True
    assert rec.action_taken == "cleaned_stale_sidecars"
    assert not list(target_db.parent.glob("*.pre_restore.*"))
    assert not list(target_db.parent.glob("*.restore-activating.json"))

    # Restored target opens cleanly without stale WAL corruption and holds backup data
    rconn = open_encrypted_connection(target_db, provider.get_primary_dek())
    try:
        assert (
            rconn.execute(
                "SELECT display_name FROM CHILDREN WHERE id = 'child-1';"
            ).fetchone()
            == ("Alex",)
        )
        assert (
            rconn.execute(
                "SELECT COUNT(*) FROM CHILDREN WHERE id = 'child-existing';"
            ).fetchone()
            == (0,)
        )
    finally:
        rconn.close()


def test_seven_day_expiry_incremental_pruning_quarantine_and_zero_backups(
    tmp_path: Path,
) -> None:
    """P2-RET-01..04: 7d expiry, incremental >85% stop, quarantine, & last-good/zero-backup."""
    _, _, service = _setup_populated_db(tmp_path)
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

    low_usage = lambda _fd: 0.50  # noqa: E731
    b_expired = service.create_backup(
        now_utc=now - timedelta(days=7, minutes=5), usage_ratio_provider=low_usage
    )
    b_old_valid = service.create_backup(
        now_utc=now - timedelta(days=6, hours=23), usage_ratio_provider=low_usage
    )
    b_mid_valid = service.create_backup(
        now_utc=now - timedelta(days=3), usage_ratio_provider=low_usage
    )
    b_newest = service.create_backup(
        now_utc=now - timedelta(hours=1), usage_ratio_provider=low_usage
    )

    # Corrupt metadata HMAC on an extra backup pair -> must quarantine, never skip silently
    b_corrupt = service.create_backup(
        now_utc=now - timedelta(days=2), usage_ratio_provider=low_usage
    )
    corrupt_meta = json.loads(b_corrupt.metadata_path.read_text(encoding="utf-8"))
    corrupt_meta["meta_hmac_sha256"] = "f" * 64
    b_corrupt.metadata_path.write_text(json.dumps(corrupt_meta), encoding="utf-8")

    # Simulate incremental pressure relief: 0.90 -> 0.87 (after 7d prune) -> 0.82 (after 1st >85%)
    ratios = iter([0.90, 0.87, 0.82])
    report = service.cleanup_orphans_and_prune(
        now_utc=now,
        usage_ratio_provider=lambda _fd: next(ratios, 0.82),
    )
    assert b_corrupt.backup_id in report.quarantined_corrupt
    quarantine_file = (
        tmp_path / "backups" / ".quarantine" / f"{b_corrupt.backup_id}.db.enc.corrupt"
    )
    assert quarantine_file.exists()
    # Expired (>7d) deleted in Pass 1; oldest remaining (b_old_valid) deleted in Pass 2 to hit 0.82
    assert report.pruned_backups == (b_expired.backup_id, b_old_valid.backup_id)
    assert report.retained_backups == (b_newest.backup_id, b_mid_valid.backup_id)
    assert report.disk_usage_ratio_after == 0.82

    # Even with 1 backup >30d old and 99% usage, last verified backup is preserved
    report_keep_last = service.cleanup_orphans_and_prune(
        now_utc=now + timedelta(days=40),
        disk_usage_ratio=0.99,
    )
    assert report_keep_last.pruned_backups == (b_mid_valid.backup_id,)
    assert report_keep_last.retained_backups == (b_newest.backup_id,)
    assert b_newest.payload_path.exists()

    # Zero valid backups remaining sets explicit diagnostic flag without touching DB
    b_newest.metadata_path.unlink()
    b_newest.payload_path.unlink()
    report_empty = service.cleanup_orphans_and_prune(now_utc=now, disk_usage_ratio=0.99)
    assert report_empty.no_verified_backup_remaining is True
    assert report_empty.retained_backups == ()


def test_storage_monitor_g3_busy_and_runtime_logging_regression(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """P2-MON-01..03: fstatvfs monitor, lock deferral, busy checkpoint, and live JSON logs."""
    configure_logging("INFO")
    capsys.readouterr()

    db_path, provider, service = _setup_populated_db(tmp_path)
    # Verify real fstatvfs returns sensible ratio on local APFS directory
    fd = open_validated_directory_fd(tmp_path / "backups", environment=EnvironmentMode.TEST)
    try:
        real_ratio = measure_filesystem_usage_ratio(fd)
        assert 0.0 <= real_ratio <= 1.0
    finally:
        os.close(fd)

    t0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    low_usage = lambda _fd: 0.50  # noqa: E731
    service.create_backup(now_utc=t0, usage_ratio_provider=low_usage)
    service.create_backup(now_utc=t0 + timedelta(hours=1), usage_ratio_provider=low_usage)

    monitor = StorageMonitor(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        key_provider=provider,
        backup_service=service,
    )

    # Unresolved pressure when only 1 backup remains & ratio stays > 0.85
    mon_report = monitor.check_and_remediate_once(
        now_utc=t0 + timedelta(hours=2),
        db_usage_provider=lambda _fd: 0.50,
        backup_usage_provider=lambda _fd: 0.91,
    )
    assert mon_report.threshold_exceeded is True
    assert mon_report.deferred_due_to_lock is False
    assert mon_report.pressure_unresolved is True
    assert mon_report.prune_report is not None
    assert len(mon_report.prune_report.retained_backups) == 1

    # Concurrent backup lock triggers clean deferral
    bdir_fd = open_validated_directory_fd(service.backup_dir, environment=EnvironmentMode.TEST)
    try:
        with directory_lock(bdir_fd, label="monitor_defer"):
            deferred = monitor.check_and_remediate_once(
                db_usage_provider=lambda _fd: 0.50,
                backup_usage_provider=lambda _fd: 0.91,
            )
            assert deferred.deferred_due_to_lock is True
            assert deferred.pressure_unresolved is False
    finally:
        os.close(bdir_fd)

    # Checkpoint busy != 0 aborts backup fail closed (BackupBusyError)
    monkeypatch.setattr(
        "homeguard.persistence.backup.run_wal_checkpoint",
        lambda _conn, mode="TRUNCATE": WalCheckpointResult(busy=1, log=10, checkpointed=2),
    )
    with pytest.raises(BackupBusyError, match="checkpoint busy"):
        service.create_backup(usage_ratio_provider=low_usage)

    # Runtime logging security regression: verify all emitted homeguard JSON logs are sanitized
    raw_err = capsys.readouterr().err
    json_records = [json.loads(line) for line in raw_err.splitlines() if line.strip()]
    homeguard_records = [r for r in json_records if r.get("logger") == "homeguard"]
    assert len(homeguard_records) >= 6
    primary_hex = provider.get_primary_dek().get_secret_value().hex()
    backup_hex = provider.get_backup_master_key()[1].get_secret_value().hex()
    for rec in homeguard_records:
        assert rec["message"] != INVALID_DIAGNOSTIC_EVENT
        serialized = json.dumps(rec)
        assert REDACTED_INVALID_VALUE not in serialized
        assert primary_hex not in serialized
        assert backup_hex not in serialized
        assert "expired text" not in serialized


@pytest.mark.parametrize(
    ("stage_name", "expected_action", "expect_restored_child"),
    [
        ("before_dest_stage", "none", "Current"),
        ("during_dest_copy", "cleaned_orphaned_stage", "Current"),
        ("after_dest_verify", "cleaned_orphaned_stage", "Current"),
        ("after_activating_marker", "rolled_back_to_previous", "Current"),
        ("after_preserve_originals", "rolled_back_to_previous", "Current"),
        ("after_atomic_activate", "rolled_forward_verified", "Alex"),
        ("after_activated_marker", "cleaned_stale_sidecars", "Alex"),
        ("before_marker_unlink", "cleaned_stale_sidecars", "Alex"),
    ],
)
def test_restore_all_eight_crash_points_and_cross_device_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stage_name: str,
    expected_action: str,
    expect_restored_child: str,
) -> None:
    """§2.3: verify safe recovery across all 8 restore crash points without losing prior DB."""
    db_path, provider, service = _setup_populated_db(tmp_path)
    low_usage = lambda _fd: 0.50  # noqa: E731
    artifact = service.create_backup(usage_ratio_provider=low_usage)

    # Mutate live primary DB & leave active WAL frames so pre-restore WAL is non-trivial
    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("UPDATE CHILDREN SET display_name = 'Current' WHERE id = 'child-1';")
        conn.execute("COMMIT;")
    finally:
        conn.close()

    class _SimulatedCrash(BaseException):
        pass

    def _inject(hook_stage: str) -> None:
        if hook_stage == stage_name:
            raise _SimulatedCrash(f"Crash at {hook_stage}")

    with pytest.raises((BackupError, _SimulatedCrash), match=f"Crash at {stage_name}"):
        service.restore_backup(
            artifact.backup_id,
            target_db_path=db_path,
            stage_hook=_inject,
        )

    rec = service.reconcile_restore_activation(target_db_path=db_path)
    assert rec.action_taken == expected_action

    verify = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        qc = verify.execute("PRAGMA quick_check;").fetchone()
        assert qc == ("ok",)
        row = verify.execute("SELECT display_name FROM CHILDREN WHERE id = 'child-1';").fetchone()
        assert row == (expect_restored_child,)
    finally:
        verify.close()

    leftover = [
        p.name
        for p in db_path.parent.iterdir()
        if "restore-" in p.name or "pre_restore" in p.name
    ]
    assert leftover == []

    # Cross-device guard: differing st_dev between target_tmp_fd and target_parent_fd fails closed
    real_fstat = os.fstat

    class _FakeStat:
        def __init__(self, orig: os.stat_result, dev: int) -> None:
            self._orig = orig
            self.st_dev = dev
            self.st_ino = orig.st_ino
            self.st_mode = orig.st_mode
            self.st_size = orig.st_size
            self.st_uid = orig.st_uid
            self.st_nlink = orig.st_nlink

    parent_seen: set[int] = set()

    def _fake_fstat(fd: int) -> Any:
        st = real_fstat(fd)
        if len(parent_seen) == 0 and os.path.isdir(fd):
            parent_seen.add(fd)
        if not os.path.isdir(fd) and fd not in parent_seen:
            return _FakeStat(st, st.st_dev + 999)
        return st

    if stage_name == "before_dest_stage":
        monkeypatch.setattr("homeguard.persistence.backup.os.fstat", _fake_fstat)
        with pytest.raises(BackupError, match="crosses filesystem"):
            service.restore_backup(artifact.backup_id, target_db_path=db_path)


def test_retention_exact_cutoff_future_anomaly_failed_delete_and_budget(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§3.5: exact 7d cutoff, future timestamp anomaly, failed deletion, & budget bounds."""
    _, _, service = _setup_populated_db(tmp_path)
    low_usage = lambda _fd: 0.50  # noqa: E731
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

    b_before_cutoff = service.create_backup(
        now_utc=now - timedelta(days=7, seconds=1), usage_ratio_provider=low_usage
    )
    b_exact_cutoff = service.create_backup(
        now_utc=now - timedelta(days=7), usage_ratio_provider=low_usage
    )
    b_recent = service.create_backup(
        now_utc=now - timedelta(hours=2), usage_ratio_provider=low_usage
    )
    b_future = service.create_backup(
        now_utc=now + timedelta(days=365), usage_ratio_provider=low_usage
    )

    # Naive timestamp in metadata must fail strict parser
    naive_meta = json.loads(b_recent.metadata_path.read_text(encoding="utf-8"))
    naive_meta["created_at_utc"] = "2026-12-10T10:00:00"
    from homeguard.persistence.backup_metadata import parse_metadata_strict

    with pytest.raises(BackupMetadataError, match="timezone-aware"):
        parse_metadata_strict(json.dumps(naive_meta).encode("utf-8"))

    # Exact cutoff (== now - 7d) stays retained; < cutoff expires; future stays non-eclipsing
    rep_boundary = service.cleanup_orphans_and_prune(
        now_utc=now,
        usage_ratio_provider=low_usage,
    )
    assert rep_boundary.pruned_backups == (b_before_cutoff.backup_id,)
    assert b_exact_cutoff.backup_id in rep_boundary.retained_backups
    assert b_recent.backup_id in rep_boundary.retained_backups
    assert rep_boundary.future_timestamp_anomalies == (b_future.backup_id,)

    # Bounded work budget (max_prune_count=1) stops Pass 2 after 1 deletion
    rep_budget = service.cleanup_orphans_and_prune(
        now_utc=now,
        disk_usage_ratio=0.92,
        max_prune_count=1,
    )
    assert rep_budget.budget_exhausted is True
    assert len(rep_budget.pruned_backups) == 1

    # Failed deletion must NOT mark backup as pruned and must preserve retained state
    b_extra = service.create_backup(
        now_utc=now - timedelta(hours=1), usage_ratio_provider=low_usage
    )
    from homeguard.persistence.fs_security import unlink_if_exists_at as real_unlink

    def _fail_unlink(dir_fd: int, filename: str) -> None:
        if filename.startswith(b_exact_cutoff.backup_id) or filename.startswith(
            b_recent.backup_id
        ):
            raise OSError(errno.EPERM, "Simulated unlink denied")
        real_unlink(dir_fd, filename)

    monkeypatch.setattr("homeguard.persistence.backup.unlink_if_exists_at", _fail_unlink)
    rep_fail = service.cleanup_orphans_and_prune(
        now_utc=now,
        disk_usage_ratio=0.95,
    )
    assert len(rep_fail.failed_prune_deletions) == 1
    assert rep_fail.failed_prune_deletions[0] not in rep_fail.pruned_backups
    assert rep_fail.failed_prune_deletions[0] in rep_fail.retained_backups
    assert b_extra.backup_id in rep_fail.retained_backups


def test_storage_monitoring_thresholds_capacity_errors_and_health_distinction(
    tmp_path: Path,
) -> None:
    """§4.4: <=0.85 vs >0.85, 3 distinct FS ratios, pre-export full volume, & probe flags."""
    db_path, provider, service = _setup_populated_db(tmp_path)
    monitor = StorageMonitor(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        key_provider=provider,
        backup_service=service,
    )

    # Exact 0.85 boundary must NOT trigger threshold_exceeded across any of the 3 dirs
    rep_at = monitor.check_and_remediate_once(
        db_usage_provider=lambda _fd: 0.85,
        backup_usage_provider=lambda _fd: 0.85,
        staging_usage_provider=lambda _fd: 0.85,
    )
    assert rep_at.threshold_exceeded is False
    assert rep_at.staging_fs_usage_ratio == 0.85

    # Staging-only >0.85 cleans stale staging files without requiring backup prune
    stale_file = service.local_staging_dir / "leftover.tmp"
    stale_file.write_bytes(b"stale")
    rep_stg = monitor.check_and_remediate_once(
        db_usage_provider=lambda _fd: 0.40,
        backup_usage_provider=lambda _fd: 0.40,
        staging_usage_provider=lambda _fd: 0.90,
    )
    assert rep_stg.threshold_exceeded is True
    assert not stale_file.exists()

    # Pre-export critical capacity exhaustion fails closed on backup_dir or staging_dir
    with pytest.raises(BackupError, match="Insufficient filesystem headroom"):
        service.create_backup(
            usage_ratio_provider=lambda _fd: 0.50,
            staging_usage_ratio_provider=lambda _fd: 0.99,
        )

    # StorageHealthProbe distinguishes capacity & recovery readiness from integrity/write
    cap_fail = check_storage_healthy(
        db_path,
        provider.get_primary_dek(),
        usage_ratio_provider=lambda _fd: 0.99,
        max_usage_ratio=0.98,
    )
    assert cap_fail.quick_check_ok is True
    assert cap_fail.write_probe_ok is True
    assert cap_fail.capacity_ok is False
    assert cap_fail.healthy is False
    assert cap_fail.recovery_ready is False
    assert cap_fail.detail_code == "STORAGE_CAPACITY_EXCEEDED"

    # Pending restore marker leaves integrity/write OK but marks recovery_ready=False
    marker_path = db_path.parent / f".{db_path.name}.restore-activating.json"
    marker_path.write_text('{"state":"ACTIVATING"}', encoding="utf-8")
    try:
        marker_probe = check_storage_healthy(
            db_path,
            provider.get_primary_dek(),
            usage_ratio_provider=lambda _fd: 0.50,
        )
        assert marker_probe.healthy is True
        assert marker_probe.recovery_ready is False
        assert marker_probe.detail_code == "RESTORE_RECOVERY_PENDING"
    finally:
        marker_path.unlink(missing_ok=True)


def test_g3_snapshot_consistency_concurrent_writers_and_detach_safety(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """§5.3 G3: deterministic Barrier test for snapshot boundary, FK integrity, & detach fault."""
    db_path, provider, service = _setup_populated_db(tmp_path)
    low_usage = lambda _fd: 0.50  # noqa: E731
    barrier = threading.Barrier(2)
    writer_errors: list[BaseException] = []
    writer_lock = service._writer_coordinator

    # Pre-snapshot committed row + rolled-back mutation must reflect exact snapshot boundary
    prep_conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        prep_conn.execute("BEGIN IMMEDIATE;")
        prep_conn.execute("INSERT INTO CHILDREN VALUES ('child-snap', 'Before', 8, 1.0, 1);")
        prep_conn.execute("COMMIT;")
        prep_conn.execute("BEGIN IMMEDIATE;")
        prep_conn.execute("INSERT INTO CHILDREN VALUES ('child-rollback', 'Never', 7, 1.0, 1);")
        prep_conn.execute("ROLLBACK;")
    finally:
        prep_conn.close()

    def _concurrent_writer() -> None:
        try:
            barrier.wait(timeout=5.0)
            # Waits cleanly for PrimaryWriterCoordinator lock while export holds snapshot lock
            with writer_lock.acquire(timeout_sec=5.0):
                wconn = open_encrypted_connection(db_path, provider.get_primary_dek())
                try:
                    wconn.execute("BEGIN IMMEDIATE;")
                    wconn.execute("INSERT INTO CHILDREN VALUES ('child-post', 'After', 6, 1.0, 1);")
                    wconn.execute("COMMIT;")
                finally:
                    wconn.close()
        except BaseException as exc:  # pragma: no cover
            writer_errors.append(exc)

    def _before_export() -> None:
        barrier.wait(timeout=5.0)

    t = threading.Thread(target=_concurrent_writer, daemon=True)
    t.start()
    artifact = service.create_backup(
        before_export_hook=_before_export,
        usage_ratio_provider=low_usage,
    )
    t.join(timeout=5.0)
    assert writer_errors == []

    # Verify exported snapshot has child-snap, ZERO child-rollback, ZERO child-post, & clean FKs
    from homeguard.persistence.keys import derive_backup_keys

    backup_db_key = derive_backup_keys(
        backup_master_key=provider.get_backup_master_key()[1],
        kdf_salt=artifact.metadata.kdf_salt_bytes(),
        key_version=artifact.metadata.key_version,
        backup_id=artifact.backup_id,
    ).backup_db_key
    bconn = open_encrypted_connection(
        artifact.payload_path, backup_db_key, readonly=True, enable_wal=False
    )
    try:
        ids = {
            str(r[0]) for r in bconn.execute("SELECT id FROM CHILDREN;").fetchall()
        }
        assert "child-snap" in ids
        assert "child-rollback" not in ids
        assert "child-post" not in ids
        assert bconn.execute("PRAGMA foreign_key_check;").fetchall() == []
        assert bconn.execute("PRAGMA integrity_check;").fetchone() == ("ok",)
    finally:
        bconn.close()

    # Primary DB has both pre-snapshot and post-snapshot concurrent write intact
    pconn = open_encrypted_connection(db_path, provider.get_primary_dek(), readonly=True)
    try:
        pids = {str(r[0]) for r in pconn.execute("SELECT id FROM CHILDREN;").fetchall()}
        assert {"child-1", "child-snap", "child-post"} <= pids
        assert pconn.execute("PRAGMA integrity_check;").fetchone() == ("ok",)
    finally:
        pconn.close()

    # Rapid repeated backups succeed cleanly without leftover staging files
    for idx in range(3):
        service.create_backup(
            now_utc=datetime(2026, 12, 2, 12, idx, tzinfo=UTC),
            usage_ratio_provider=low_usage,
        )
    assert [
        p.name for p in service.local_staging_dir.iterdir() if not p.name.startswith(".homeguard")
    ] == []

    # Simulated export fault cleans up staging DB without corrupting primary DB
    def _fail_export(
        *_args: Any, **_kwargs: Any
    ) -> None:
        raise BackupError("Simulated DETACH failure", error_code="DETACH_FAILED")

    monkeypatch.setattr("homeguard.persistence.backup._export_snapshot_candidate_1", _fail_export)
    with pytest.raises(BackupError, match="DETACH failure"):
        service.create_backup(usage_ratio_provider=low_usage)
    assert [
        p.name for p in service.local_staging_dir.iterdir() if not p.name.startswith(".homeguard")
    ] == []
    pconn2 = open_encrypted_connection(db_path, provider.get_primary_dek(), readonly=True)
    try:
        assert pconn2.execute("PRAGMA integrity_check;").fetchone() == ("ok",)
    finally:
        pconn2.close()


@pytest.mark.parametrize(
    "exc_stage",
    [
        "during_dest_copy",
        "after_dest_verify",
        "after_activating_marker",
        "after_preserve_originals",
    ],
)
def test_restore_ordinary_exception_cleanup_preserves_originals_without_leftovers(
    tmp_path: Path,
    exc_stage: str,
) -> None:
    """Section B: ordinary exceptions before activation clean up temp/marker files immediately."""
    db_path, provider, service = _setup_populated_db(tmp_path)
    low_usage = lambda _fd: 0.50  # noqa: E731
    artifact = service.create_backup(usage_ratio_provider=low_usage)

    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("UPDATE CHILDREN SET display_name = 'Preserved' WHERE id = 'child-1';")
        conn.execute("COMMIT;")
    finally:
        conn.close()

    def _raise_exc(stage: str) -> None:
        if stage == exc_stage:
            raise RuntimeError(f"Ordinary failure at {stage}")

    with pytest.raises(RuntimeError, match=f"Ordinary failure at {exc_stage}"):
        service.restore_backup(
            artifact.backup_id,
            target_db_path=db_path,
            stage_hook=_raise_exc,
        )

    leftovers = [
        p.name
        for p in db_path.parent.iterdir()
        if "restore-" in p.name or "pre_restore" in p.name
    ]
    assert leftovers == []
    verify = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        assert (
            verify.execute("SELECT display_name FROM CHILDREN WHERE id = 'child-1';").fetchone()
            == ("Preserved",)
        )
    finally:
        verify.close()


def test_restore_marker_authenticity_validation_replay_and_restart_recovery(
    tmp_path: Path,
) -> None:
    """Section B: marker HMAC/schema/duplicate/sequence/replay checks & restart recovery."""
    db_path, provider, service = _setup_populated_db(tmp_path)
    low_usage = lambda _fd: 0.50  # noqa: E731
    artifact = service.create_backup(usage_ratio_provider=low_usage)
    marker_path = db_path.parent / f".{db_path.name}.restore-activating.json"

    class _Crash(BaseException):
        pass

    # Crash at after_atomic_activate -> marker stays on disk in ACTIVATING (sequence_no=1)
    with pytest.raises(_Crash):
        service.restore_backup(
            artifact.backup_id,
            target_db_path=db_path,
            stage_hook=lambda s: (_ for _ in ()).throw(_Crash(s))
            if s == "after_atomic_activate"
            else None,
        )
    assert marker_path.exists()
    raw_valid = marker_path.read_bytes()

    # 1. Tampered HMAC fails closed
    doc = json.loads(raw_valid.decode("utf-8"))
    tampered = dict(doc)
    tampered["expected_sha256"] = "0" * 64
    marker_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(BackupVerificationError, match="HMAC"):
        service.reconcile_restore_activation(target_db_path=db_path)

    # 2. Wrong target_name (cross-DB replay) fails closed
    wrong_db = dict(doc)
    wrong_db["target_name"] = "other.db"
    marker_path.write_text(json.dumps(wrong_db), encoding="utf-8")
    with pytest.raises(BackupVerificationError, match="identity"):
        service.reconcile_restore_activation(target_db_path=db_path)

    # 3. Unsupported marker_version fails closed
    bad_ver = dict(doc)
    bad_ver["marker_version"] = 99
    marker_path.write_text(json.dumps(bad_ver), encoding="utf-8")
    with pytest.raises(BackupVerificationError, match="marker_version"):
        service.reconcile_restore_activation(target_db_path=db_path)

    # 4. Stale / mismatched sequence_no fails closed
    bad_seq = dict(doc)
    bad_seq["sequence_no"] = 2  # ACTIVATING must be sequence 1
    marker_path.write_text(json.dumps(bad_seq), encoding="utf-8")
    with pytest.raises(BackupVerificationError, match="sequence"):
        service.reconcile_restore_activation(target_db_path=db_path)

    # 5. Duplicate JSON keys fail closed
    dup_json = raw_valid.decode("utf-8").rstrip("}\n") + ',"state":"ACTIVATED"}'
    marker_path.write_text(dup_json, encoding="utf-8")
    with pytest.raises(BackupVerificationError, match="Duplicate"):
        service.reconcile_restore_activation(target_db_path=db_path)

    # 6. Malformed JSON fails closed
    marker_path.write_text("{corrupt", encoding="utf-8")
    with pytest.raises(BackupVerificationError, match="Malformed"):
        service.reconcile_restore_activation(target_db_path=db_path)

    # 7. Restarted BackupService with same Backup Master Key verifies & rolls forward idempotently
    marker_path.write_bytes(raw_valid)
    restarted_provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=provider.get_primary_dek(),
        backup_master_key=provider.get_backup_master_key()[1],
    )
    restarted_service = BackupService(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        local_staging_dir=service.local_staging_dir,
        backup_dir=service.backup_dir,
        key_provider=restarted_provider,
    )
    rec = restarted_service.reconcile_restore_activation(target_db_path=db_path)
    assert rec.action_taken == "rolled_forward_verified"
    rec_repeat = restarted_service.reconcile_restore_activation(target_db_path=db_path)
    assert rec_repeat.action_taken == "none"

    # 8. Replaying an authenticated old ACTIVATING marker without artifacts fails closed
    doc_stale = json.loads(raw_valid.decode("utf-8"))
    doc_stale["expected_sha256"] = "a" * 64
    from homeguard.persistence.backup import _build_signed_restore_marker

    stale_bytes = _build_signed_restore_marker(
        op_id="staleop01",
        state="ACTIVATING",
        sequence_no=1,
        target_name=db_path.name,
        backup_id=artifact.backup_id,
        backup_key_version=artifact.metadata.key_version,
        target_tmp_name=f".{db_path.name}.restore-staleop01.tmp",
        backup_prefix=f".{db_path.name}.pre_restore.staleop01",
        expected_sha256="a" * 64,
        key_provider=restarted_provider,
    )
    marker_path.write_bytes(stale_bytes)
    os.chmod(marker_path, 0o600)
    with pytest.raises(BackupVerificationError, match="Stale/replayed"):
        restarted_service.reconcile_restore_activation(target_db_path=db_path)
    marker_path.unlink()

