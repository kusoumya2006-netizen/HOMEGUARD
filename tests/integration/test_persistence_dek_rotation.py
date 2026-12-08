"""Integration tests for six-state DEK rotation, retirement gating, & crash recovery."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

import homeguard.persistence as persistence_pkg
import homeguard.persistence.connection as connection_mod
from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.backup import BackupService
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    open_encrypted_connection,
    run_wal_checkpoint,
)
from homeguard.persistence.errors import DekRotationError, KeyProviderError, PersistenceError
from homeguard.persistence.keys import (
    DekRetirementAuthorization,
    DevLocalKeyProvider,
    KeyProviderCapabilities,
    build_retirement_authorization,
)
from homeguard.persistence.migrations import apply_migrations
from homeguard.persistence.rotation import (
    JOURNAL_VERSION,
    ROTATION_JOURNAL_FILENAME,
    DekRotationJournal,
    DekRotationManager,
    DekRotationState,
    _sign_journal,
)


def _init_rotatable_db(
    tmp_path: Path,
) -> tuple[Path, Path, DevLocalKeyProvider, DekRotationManager]:
    db_path = tmp_path / "rot_primary.db"
    state_dir = tmp_path / "rot_state"
    provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=os.urandom(32),
        backup_master_key=os.urandom(32),
    )
    coordinator = PrimaryWriterCoordinator()

    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        apply_migrations(conn)
        now = datetime.now(tz=UTC).isoformat()
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            "INSERT INTO PARENT_ACCOUNTS "
            "(id, username, argon2_hash, totp_secret_enc, role, active, created_at_utc) VALUES "
            "('admin-1', 'parent', 'hash', NULL, 'ADMIN_PARENT', 1, ?);",
            (now,),
        )
        conn.execute("INSERT INTO CHILDREN VALUES ('child-1', 'Sam', 8, 1.0, 1);")
        conn.execute("COMMIT;")
        run_wal_checkpoint(conn, mode="TRUNCATE")
    finally:
        conn.close()

    manager = DekRotationManager(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        state_dir=state_dir,
        key_provider=provider,
        writer_coordinator=coordinator,
    )
    return db_path, state_dir, provider, manager


def test_six_state_dek_rotation_happy_path_and_retirement_gate(tmp_path: Path) -> None:
    """P2-REKEY-01..02: traverses all 6 states, keeps journal secret-free, gates retirement."""
    db_path, state_dir, provider, manager = _init_rotatable_db(tmp_path)
    old_dek = provider.get_primary_dek()
    new_dek = os.urandom(32)

    # Cannot retire active DEK, call without capability token, or supply forged token
    assert not hasattr(persistence_pkg, "rekey_database")
    assert not hasattr(connection_mod, "rekey_database")
    with pytest.raises(TypeError):
        provider.retire_old_dek(1, rotation_verified=False)  # type: ignore[call-arg]
    forged_auth = DekRetirementAuthorization(
        rotation_id="forged-rot",
        old_key_version=1,
        new_key_version=2,
        sequence_no=4,
        proof_hmac_sha256="0" * 64,
    )
    with pytest.raises(KeyProviderError, match="active|versions|before"):
        provider.retire_old_dek(1, authorization=forged_auth)

    journal_snapshots: list[str] = []

    def inspect_before_retire(state: DekRotationState) -> None:
        assert state == DekRotationState.ROTATION_VERIFIED_AWAITING_RETIRE
        raw = (state_dir / ROTATION_JOURNAL_FILENAME).read_text(encoding="utf-8")
        journal_snapshots.append(raw)
        # Old DEK is still retained prior to retire_old_dek
        assert (
            provider.get_primary_dek_by_version(1).get_secret_value()
            == old_dek.get_secret_value()
        )

    result = manager.rotate_primary_dek(
        new_dek,
        actor_id="admin-1",
        before_retire_hook=inspect_before_retire,
    )
    assert result.observed_states == (
        DekRotationState.IDLE,
        DekRotationState.PENDING_REKEY,
        DekRotationState.REKEY_APPLIED_UNVERIFIED,
        DekRotationState.AUDIT_AND_STATE_COMMITTED,
        DekRotationState.ROTATION_VERIFIED_AWAITING_RETIRE,
        DekRotationState.IDLE,
    )
    assert result.final_state == DekRotationState.IDLE
    assert provider.get_primary_dek_version() == 2
    assert provider.get_primary_dek().get_secret_value() == new_dek

    # Retired old key version removed from active provider map
    with pytest.raises(KeyProviderError, match="not available"):
        provider.get_primary_dek_by_version(1)

    # Non-secret journal contains zero DEK bytes
    final_raw = (state_dir / ROTATION_JOURNAL_FILENAME).read_text(encoding="utf-8")
    for raw_text in [*journal_snapshots, final_raw]:
        assert old_dek.get_secret_value().hex() not in raw_text
        assert new_dek.hex() not in raw_text
        parsed = json.loads(raw_text)
        assert "old_key_fp_sha256" in parsed and "new_key_fp_sha256" in parsed

    # Verify ordered audit actions exist inside rotated DB
    conn = open_encrypted_connection(db_path, new_dek, readonly=True, enable_wal=False)
    try:
        actions = [
            str(r[0])
            for r in conn.execute(
                "SELECT action FROM AUDIT_LOGS ORDER BY rowid ASC;"
            ).fetchall()
        ]
        assert actions == [
            "DEK_ROTATION_COMMITTED",
            "DEK_ROTATED",
            "DEK_OLD_KEY_RETIRED",
        ]
    finally:
        conn.close()


def test_crash_recovery_old_only_outcomes(tmp_path: Path) -> None:
    """P2-REKEY-03: old-only recovers cleanly from PENDING_REKEY and fails closed if unexpected."""
    db_path, state_dir, provider, manager = _init_rotatable_db(tmp_path)
    old_dek = provider.get_primary_dek()
    new_dek = os.urandom(32)

    with pytest.raises(DekRotationError, match="PENDING_REKEY"):
        manager.rotate_primary_dek(
            new_dek,
            actor_id="admin-1",
            stop_after_state=DekRotationState.PENDING_REKEY,
        )

    rec = manager.reconcile_dek_rotation()
    assert rec.probe_classification == "old-only"
    assert rec.recovered is True
    assert rec.final_state == DekRotationState.IDLE
    assert rec.active_key_version == 1
    assert provider.get_primary_dek().get_secret_value() == old_dek.get_secret_value()

    # Old-only while state >= REKEY_APPLIED_UNVERIFIED must enter ROTATION_FAILED_RECOVERY_REQUIRED
    with pytest.raises(DekRotationError, match="PENDING_REKEY"):
        manager.rotate_primary_dek(
            new_dek,
            actor_id="admin-1",
            stop_after_state=DekRotationState.PENDING_REKEY,
        )
    # Create an authentic HMAC-signed REKEY_APPLIED_UNVERIFIED journal while DB is still on old_dek
    cur_journal = manager.get_current_journal()
    assert cur_journal is not None
    signed_unverified, signed_bytes = _sign_journal(
        DekRotationJournal(
            journal_version=cur_journal.journal_version,
            sequence_no=cur_journal.sequence_no + 1,
            rotation_id=cur_journal.rotation_id,
            state=DekRotationState.REKEY_APPLIED_UNVERIFIED,
            old_key_version=cur_journal.old_key_version,
            new_key_version=cur_journal.new_key_version,
            backup_key_version=cur_journal.backup_key_version,
            old_key_fp_sha256=cur_journal.old_key_fp_sha256,
            new_key_fp_sha256=cur_journal.new_key_fp_sha256,
            actor_id=cur_journal.actor_id,
            started_at_utc=cur_journal.started_at_utc,
            updated_at_utc=datetime.now(tz=UTC).isoformat(),
            last_error_code=None,
            journal_hmac_sha256="",
        ),
        key_provider=provider,
    )
    assert signed_unverified.state == DekRotationState.REKEY_APPLIED_UNVERIFIED
    jpath = state_dir / ROTATION_JOURNAL_FILENAME
    jpath.write_bytes(signed_bytes)

    with pytest.raises(DekRotationError, match="old key unexpectedly"):
        manager.reconcile_dek_rotation()
    j = manager.get_current_journal()
    assert j is not None and j.state == DekRotationState.ROTATION_FAILED_RECOVERY_REQUIRED


@pytest.mark.parametrize(
    "crash_state",
    [
        DekRotationState.REKEY_APPLIED_UNVERIFIED,
        DekRotationState.AUDIT_AND_STATE_COMMITTED,
        DekRotationState.ROTATION_VERIFIED_AWAITING_RETIRE,
    ],
)
def test_crash_recovery_new_only_resumes_to_idle(
    tmp_path: Path,
    crash_state: DekRotationState,
) -> None:
    """P2-REKEY-04: crash after PRAGMA rekey resumes cleanly under new-only without data loss."""
    db_path, _, provider, manager = _init_rotatable_db(tmp_path)
    new_dek = os.urandom(32)

    with pytest.raises(DekRotationError, match="Simulated crash"):
        manager.rotate_primary_dek(
            new_dek,
            actor_id="admin-1",
            stop_after_state=crash_state,
        )

    rec = manager.reconcile_dek_rotation()
    assert rec.probe_classification == "new-only"
    assert rec.recovered is True
    assert rec.final_state == DekRotationState.IDLE
    assert rec.active_key_version == 2
    assert provider.get_primary_dek().get_secret_value() == new_dek

    # Verify child row intact & old key rejected
    with pytest.raises(PersistenceError):
        open_encrypted_connection(db_path, os.urandom(32), readonly=True)
    conn = open_encrypted_connection(db_path, new_dek, readonly=True, enable_wal=False)
    try:
        row = conn.execute("SELECT display_name FROM CHILDREN WHERE id = 'child-1';").fetchone()
        assert row == ("Sam",)
    finally:
        conn.close()


def test_crash_recovery_both_work_and_neither_work_fail_closed(tmp_path: Path) -> None:
    """P2-REKEY-05..06: both-work and neither-work enter ROTATION_FAILED_RECOVERY_REQUIRED."""
    # Case A: both-work anomaly preserves both keys and fails closed
    case_both = tmp_path / "case_both"
    case_both.mkdir(mode=0o700, parents=True)
    os.chmod(case_both, 0o700)
    db1, _, provider1, manager1 = _init_rotatable_db(case_both)
    new_dek_1 = os.urandom(32)
    with pytest.raises(DekRotationError):
        manager1.rotate_primary_dek(
            new_dek_1,
            actor_id="admin-1",
            stop_after_state=DekRotationState.REKEY_APPLIED_UNVERIFIED,
        )
    with pytest.raises(DekRotationError, match="both-work"):
        manager1.reconcile_dek_rotation(key_probe_override=lambda _old, _new: (True, True))
    j1 = manager1.get_current_journal()
    assert j1 is not None and j1.state == DekRotationState.ROTATION_FAILED_RECOVERY_REQUIRED
    # Neither key retired; both remain retained for manual recovery
    assert provider1.get_primary_dek_by_version(1) is not None
    assert provider1.get_primary_dek_by_version(2) is not None

    # Case B: neither-work (DB corrupted mid-rekey) + verified encrypted backup restore
    case_neither = tmp_path / "case_neither"
    case_neither.mkdir(mode=0o700, parents=True)
    os.chmod(case_neither, 0o700)
    db2, _, provider2, manager2 = _init_rotatable_db(case_neither)
    bak_service = BackupService(
        environment=EnvironmentMode.TEST,
        db_path=db2,
        local_staging_dir=case_neither / "staging",
        backup_dir=case_neither / "backups",
        key_provider=provider2,
    )
    backup = bak_service.create_backup()

    new_dek_2 = os.urandom(32)
    with pytest.raises(DekRotationError):
        manager2.rotate_primary_dek(
            new_dek_2,
            actor_id="admin-1",
            stop_after_state=DekRotationState.REKEY_APPLIED_UNVERIFIED,
        )
    # Corrupt primary DB bytes so neither old nor new key opens DB
    db2.write_bytes(b"CORRUPTED_BYTES" * 512)
    with pytest.raises(DekRotationError, match="neither-work"):
        manager2.reconcile_dek_rotation()
    j2 = manager2.get_current_journal()
    assert j2 is not None and j2.state == DekRotationState.ROTATION_FAILED_RECOVERY_REQUIRED
    # Subsequent automatic recovery refuses silent clear
    with pytest.raises(DekRotationError, match="ROTATION_FAILED_RECOVERY_REQUIRED"):
        manager2.reconcile_dek_rotation()

    # Restore from verified backup under retained DEK recovers cleanly
    restored = bak_service.restore_backup(backup.backup_id, target_db_path=db2)
    assert restored.restored_db_path == db2
    rconn = open_encrypted_connection(
        db2, provider2.get_primary_dek(), readonly=True, enable_wal=False
    )
    try:
        assert rconn.execute("SELECT COUNT(*) FROM CHILDREN;").fetchone() == (1,)
    finally:
        rconn.close()


def _fail_hook(msg: str) -> None:
    raise RuntimeError(msg)


def test_dek_rotation_fault_injection_hooks_and_recovery(tmp_path: Path) -> None:
    """§1.5: crash at before_stage, after_stage, before_rekey, before_audit, & before_retire."""
    # Case 1: before_stage_hook -> zero staged keys, state never leaves IDLE
    c1 = tmp_path / "before_stage"
    c1.mkdir(mode=0o700)
    os.chmod(c1, 0o700)
    db1, _, prov1, mgr1 = _init_rotatable_db(c1)
    with pytest.raises((DekRotationError, RuntimeError)):
        mgr1.rotate_primary_dek(
            actor_id="admin-1",
            before_stage_hook=lambda: _fail_hook("crash before stage"),
        )
    assert mgr1.get_current_journal() is None
    assert prov1.recover_key_state() == (1, None)
    assert prov1.get_primary_dek_version() == 1

    # Case 2: after_stage_hook (staged, before journal write) -> metadata survives restart
    c2 = tmp_path / "after_stage"
    c2.mkdir(mode=0o700)
    os.chmod(c2, 0o700)
    db2, s2, prov2, mgr2 = _init_rotatable_db(c2)
    prov2_disk = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=prov2.get_primary_dek(),
        backup_master_key=prov2.get_backup_master_key()[1],
        metadata_state_dir=s2,
    )
    mgr2_disk = DekRotationManager(
        environment=EnvironmentMode.TEST,
        db_path=db2,
        state_dir=s2,
        key_provider=prov2_disk,
    )
    staged_key_2 = os.urandom(32)
    with pytest.raises((DekRotationError, RuntimeError)):
        mgr2_disk.rotate_primary_dek(
            staged_key_2,
            actor_id="admin-1",
            after_stage_hook=lambda _ver: _fail_hook("crash after stage"),
        )
    # Simulate full process restart with fresh DevLocalKeyProvider loading durable metadata
    restarted_prov2 = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek_versions={1: prov2.get_primary_dek(), 2: staged_key_2},
        backup_master_key=prov2.get_backup_master_key()[1],
        metadata_state_dir=s2,
    )
    assert restarted_prov2.recover_key_state() == (1, 2)
    restarted_mgr2 = DekRotationManager(
        environment=EnvironmentMode.TEST,
        db_path=db2,
        state_dir=s2,
        key_provider=restarted_prov2,
    )
    rec2 = restarted_mgr2.reconcile_dek_rotation()
    assert rec2.probe_classification == "staged-orphan-cleared"
    assert rec2.final_state == DekRotationState.IDLE
    assert restarted_prov2.recover_key_state() == (1, None)
    assert restarted_prov2.get_primary_dek_version() == 1

    # Case 3: before_rekey_hook (PENDING_REKEY written, DB still on old_dek) -> rollback
    c3 = tmp_path / "before_rekey"
    c3.mkdir(mode=0o700)
    os.chmod(c3, 0o700)
    db3, _, prov3, mgr3 = _init_rotatable_db(c3)
    with pytest.raises((DekRotationError, RuntimeError)):
        mgr3.rotate_primary_dek(
            actor_id="admin-1",
            before_rekey_hook=lambda: _fail_hook("crash before rekey"),
        )
    rec3 = mgr3.reconcile_dek_rotation()
    assert rec3.probe_classification == "old-only"
    assert rec3.final_state == DekRotationState.IDLE
    assert prov3.get_primary_dek_version() == 1

    # Case 4: before_audit_hook -> old key NOT retired yet, journal at REKEY_APPLIED_UNVERIFIED
    c4 = tmp_path / "before_audit"
    c4.mkdir(mode=0o700)
    os.chmod(c4, 0o700)
    db4, _, prov4, mgr4 = _init_rotatable_db(c4)
    with pytest.raises((DekRotationError, RuntimeError)):
        mgr4.rotate_primary_dek(
            actor_id="admin-1",
            before_audit_hook=lambda _st: _fail_hook("crash before audit"),
        )
    assert prov4.get_primary_dek_version() == 1
    assert prov4.get_primary_dek_by_version(1) is not None
    rec4 = mgr4.reconcile_dek_rotation()
    assert rec4.probe_classification == "new-only"
    assert rec4.final_state == DekRotationState.IDLE
    assert prov4.get_primary_dek_version() == 2

    # Case 5: before_retire_hook -> DB on new_dek, audit committed, old key retained until recover
    c5 = tmp_path / "before_retire"
    c5.mkdir(mode=0o700)
    os.chmod(c5, 0o700)
    db5, _, prov5, mgr5 = _init_rotatable_db(c5)
    with pytest.raises((DekRotationError, RuntimeError)):
        mgr5.rotate_primary_dek(
            actor_id="admin-1",
            before_retire_hook=lambda _st: _fail_hook("crash before retire"),
        )
    j5 = mgr5.get_current_journal()
    assert j5 is not None and j5.state == DekRotationState.ROTATION_VERIFIED_AWAITING_RETIRE
    assert prov5.get_primary_dek_by_version(1) is not None
    # Repeated idempotent recovery must converge without duplicate DEK_ROTATED audit rows
    rec5 = mgr5.reconcile_dek_rotation()
    rec5_repeat = mgr5.reconcile_dek_rotation()
    assert rec5.final_state == DekRotationState.IDLE
    assert rec5_repeat.probe_classification == "idle"
    assert rec5_repeat.final_state == DekRotationState.IDLE
    with pytest.raises(KeyProviderError):
        prov5.get_primary_dek_by_version(1)

    chk_conn = open_encrypted_connection(db5, prov5.get_primary_dek(), readonly=True)
    try:
        cnt = chk_conn.execute(
            "SELECT COUNT(*) FROM AUDIT_LOGS WHERE action = 'DEK_ROTATED';"
        ).fetchone()
        assert cnt == (1,)
    finally:
        chk_conn.close()


def test_dek_rotation_journal_tamper_stale_sequence_missing_slot_and_capabilities(
    tmp_path: Path,
) -> None:
    """§1.5: HMAC tamper, stale sequence_no, missing key slot, after_retire, and capabilities."""
    db_path, state_dir, provider, manager = _init_rotatable_db(tmp_path)
    caps = provider.get_capabilities()
    assert isinstance(caps, KeyProviderCapabilities)
    assert caps.supports_staged_rotation is True
    assert caps.provider_name == "DevLocalKeyProvider"

    # Trigger crash at AUDIT_AND_STATE_COMMITTED for realistic post-audit checks
    with pytest.raises(DekRotationError):
        manager.rotate_primary_dek(
            actor_id="admin-1",
            stop_after_state=DekRotationState.AUDIT_AND_STATE_COMMITTED,
        )
    jpath = state_dir / ROTATION_JOURNAL_FILENAME
    original_bytes = jpath.read_bytes()
    doc = json.loads(original_bytes.decode("utf-8"))
    assert doc["journal_version"] == JOURNAL_VERSION
    assert doc["sequence_no"] >= 3

    # 1. HMAC tampering must fail closed
    tampered = dict(doc)
    tampered["sequence_no"] = doc["sequence_no"] + 10
    jpath.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(DekRotationError, match="HMAC"):
        manager.reconcile_dek_rotation()

    # 2. Stale sequence_no rollback inside provider metadata vs higher journal rejected cleanly
    jpath.write_bytes(original_bytes)
    older_signed, older_bytes = _sign_journal(
        DekRotationJournal(
            journal_version=JOURNAL_VERSION,
            sequence_no=1,
            rotation_id=doc["rotation_id"],
            state=DekRotationState.PENDING_REKEY,
            old_key_version=doc["old_key_version"],
            new_key_version=doc["new_key_version"],
            backup_key_version=doc["backup_key_version"],
            old_key_fp_sha256=doc["old_key_fp_sha256"],
            new_key_fp_sha256=doc["new_key_fp_sha256"],
            actor_id="admin-1",
            started_at_utc=doc["started_at_utc"],
            updated_at_utc=datetime.now(tz=UTC).isoformat(),
            last_error_code=None,
            journal_hmac_sha256="",
        ),
        key_provider=provider,
    )
    assert older_signed.sequence_no == 1
    jpath.write_bytes(older_bytes)
    with pytest.raises(DekRotationError, match="Stale"):
        manager.reconcile_dek_rotation()

    # Restore valid signed journal, then simulate missing new DEK slot -> RECOVERY_REQUIRED
    jpath.write_bytes(original_bytes)
    saved_v2 = provider.get_primary_dek_by_version(2)
    provider._primary_deks.pop(2)
    with pytest.raises(DekRotationError, match="Missing required DEK slot"):
        manager.reconcile_dek_rotation()
    j_err = manager.get_current_journal()
    assert j_err is not None and j_err.state == DekRotationState.ROTATION_FAILED_RECOVERY_REQUIRED
    provider._primary_deks[2] = saved_v2

    # Separate clean DB testing after_retire_hook failure
    sub = tmp_path / "after_retire_case"
    sub.mkdir(mode=0o700)
    os.chmod(sub, 0o700)
    _, _, prov_ar, mgr_ar = _init_rotatable_db(sub)
    with pytest.raises((DekRotationError, RuntimeError), match="after_retire"):
        mgr_ar.rotate_primary_dek(
            actor_id="admin-1",
            after_retire_hook=lambda _st: _fail_hook("after_retire"),
        )
    # Key was rotated and retired cleanly on provider before after_retire_hook fault
    with pytest.raises(KeyProviderError):
        prov_ar.get_primary_dek_by_version(1)


@pytest.mark.parametrize(
    "crash_state",
    [
        DekRotationState.PENDING_REKEY,
        DekRotationState.REKEY_APPLIED_UNVERIFIED,
        DekRotationState.AUDIT_AND_STATE_COMMITTED,
        DekRotationState.ROTATION_VERIFIED_AWAITING_RETIRE,
    ],
)
def test_dek_rotation_restart_with_durable_provider_metadata_and_auth_guards(
    tmp_path: Path,
    crash_state: DekRotationState,
) -> None:
    """Section A: provider metadata survives restart; forged/reused/tampered state fails closed."""
    db_path, state_dir, base_prov, _ = _init_rotatable_db(tmp_path)
    k1 = base_prov.get_primary_dek()
    k2 = os.urandom(32)
    bak_master = base_prov.get_backup_master_key()[1]

    prov = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=k1,
        backup_master_key=bak_master,
        metadata_state_dir=state_dir,
    )
    mgr = DekRotationManager(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        state_dir=state_dir,
        key_provider=prov,
    )
    with pytest.raises(DekRotationError):
        mgr.rotate_primary_dek(k2, actor_id="admin-1", stop_after_state=crash_state)

    # Fresh restarted provider loads durable HMAC-authenticated metadata from disk
    restarted = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek_versions={1: k1, 2: k2},
        backup_master_key=bak_master,
        metadata_state_dir=state_dir,
    )
    meta = restarted.load_rotation_metadata()
    assert meta is not None and meta["state"] == crash_state.value

    # Premature or forged retirement authorization fails closed on restarted provider
    if crash_state != DekRotationState.ROTATION_VERIFIED_AWAITING_RETIRE:
        bad_auth = build_retirement_authorization(
            rotation_id=str(meta["rotation_id"]),
            old_key_version=1,
            new_key_version=2,
            sequence_no=int(meta["sequence_no"]),
            old_dek=k1,
            new_dek=k2,
        )
        with pytest.raises(KeyProviderError):
            restarted.retire_old_dek(1, authorization=bad_auth)

    mgr2 = DekRotationManager(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        state_dir=state_dir,
        key_provider=restarted,
    )
    rec = mgr2.reconcile_dek_rotation()
    assert rec.final_state == DekRotationState.IDLE

    # Tampered or malformed .dev_key_provider_meta.json fails closed on startup
    meta_file = state_dir / ".dev_key_provider_meta.json"
    doc = json.loads(meta_file.read_text(encoding="utf-8"))
    doc["active_primary_version"] = 99
    meta_file.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(KeyProviderError, match="HMAC"):
        DevLocalKeyProvider(
            environment=EnvironmentMode.TEST,
            primary_dek_versions={1: k1, 2: k2},
            backup_master_key=bak_master,
            metadata_state_dir=state_dir,
        )

    meta_file.write_text("{corrupt json", encoding="utf-8")
    with pytest.raises(KeyProviderError, match="Corrupt"):
        DevLocalKeyProvider(
            environment=EnvironmentMode.TEST,
            primary_dek_versions={1: k1, 2: k2},
            backup_master_key=bak_master,
            metadata_state_dir=state_dir,
        )


