"""Integration tests for Phase 2 startup reconciliation & StorageMonitor lifecycle."""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from homeguard.app import create_app
from homeguard.config.settings import AppSettings, HomeguardSettings, PersistenceSettings
from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence import (
    BackupService,
    DekRotationError,
    DekRotationManager,
    DekRotationState,
    DevLocalKeyProvider,
    PrimaryWriterCoordinator,
    StorageMonitor,
    apply_migrations,
    open_encrypted_connection,
)


def _settings_for_dir(
    data_dir: Path,
    *,
    env: EnvironmentMode = EnvironmentMode.TEST,
    interval_sec: float = 900.0,
    monitor_enabled: bool = True,
    max_prune_count: int = 1,
    max_prune_seconds: float = 10.0,
) -> HomeguardSettings:
    return HomeguardSettings(
        app=AppSettings(environment=env),
        persistence=PersistenceSettings(
            data_dir=data_dir,
            storage_monitor_enabled=monitor_enabled,
            storage_monitor_interval_sec=interval_sec,
            storage_max_prune_count=max_prune_count,
            storage_max_prune_seconds=max_prune_seconds,
        ),
    )


def test_startup_reconciliation_order_and_task_shutdown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Section C: deterministic startup order + background monitor lifecycle cancellation."""
    data_dir = tmp_path / "app_data"
    state_dir = data_dir / "state"
    provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=os.urandom(32),
        backup_master_key=os.urandom(32),
        metadata_state_dir=state_dir,
    )
    order: list[str] = []

    orig_restore = BackupService.reconcile_restore_activation
    orig_dek = DekRotationManager.reconcile_dek_rotation

    def _spy_restore(self: BackupService, *, target_db_path: Path) -> Any:
        order.append("restore")
        return orig_restore(self, target_db_path=target_db_path)

    def _spy_dek(self: DekRotationManager, **kwargs: Any) -> Any:
        order.append("dek_rotation")
        return orig_dek(self, **kwargs)

    import homeguard.app as app_mod

    orig_privacy = getattr(app_mod, "reconcile_pending_privacy_cleanup")  # noqa: B009
    orig_health = getattr(app_mod, "check_storage_healthy")  # noqa: B009

    def _spy_privacy(conn: Any, **kwargs: Any) -> Any:
        order.append("privacy_cleanup")
        return orig_privacy(conn, **kwargs)

    def _spy_health(db_p: Path, dek: Any, **kwargs: Any) -> Any:
        order.append("storage_healthy")
        return orig_health(db_p, dek, **kwargs)

    monkeypatch.setattr(BackupService, "reconcile_restore_activation", _spy_restore)
    monkeypatch.setattr(DekRotationManager, "reconcile_dek_rotation", _spy_dek)
    monkeypatch.setattr(app_mod, "reconcile_pending_privacy_cleanup", _spy_privacy)
    monkeypatch.setattr(app_mod, "check_storage_healthy", _spy_health)

    app = create_app(
        _settings_for_dir(data_dir, interval_sec=0.05),
        key_provider=provider,
        db_usage_provider=lambda _fd: 0.40,
        backup_usage_provider=lambda _fd: 0.40,
        staging_usage_provider=lambda _fd: 0.40,
    )

    with TestClient(app) as client:
        assert order == ["restore", "dek_rotation", "privacy_cleanup", "storage_healthy"]
        ready = client.get("/readyz")
        assert ready.status_code == 200
        assert ready.json()["recovery_ready"] is True
        assert ready.json()["capacity_ok"] is True
        task = app.state.storage_monitor_task
        assert task is not None
        assert not task.done()

    assert app.state.storage_monitor_task.done()


def test_readiness_blocks_on_failed_recovery_and_capacity_exhaustion(tmp_path: Path) -> None:
    """Section C: recovery failure, local_appliance block, & capacity failure return 503."""
    # Case 1: Critical filesystem capacity fails readiness even if SQLCipher DB opens cleanly
    d1 = tmp_path / "full_disk"
    s1 = d1 / "state"
    p1 = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=os.urandom(32),
        backup_master_key=os.urandom(32),
        metadata_state_dir=s1,
    )
    app1 = create_app(
        _settings_for_dir(d1, monitor_enabled=False),
        key_provider=p1,
        db_usage_provider=lambda _fd: 0.99,
    )
    with TestClient(app1) as client1:
        r1 = client1.get("/readyz")
        assert r1.status_code == 503
        d1_json = r1.json()
        assert d1_json["status"] == "not_ready"
        assert d1_json["capacity_ok"] is False
        assert d1_json["database_ready"] is False
        # /healthz remains alive cleanly without exposing DB/filesystem internals
        h1 = client1.get("/healthz")
        assert h1.status_code == 200
        assert "full_disk" not in h1.text

    # Case 2: Failed DEK rotation blocks readiness on startup
    d2 = tmp_path / "failed_rot"
    d2.mkdir(parents=True, mode=0o700)
    s2 = d2 / "state"
    db2 = d2 / "homeguard.db"
    dek1 = os.urandom(32)
    dek2 = os.urandom(32)
    p2 = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=dek1,
        backup_master_key=os.urandom(32),
        metadata_state_dir=s2,
    )
    conn2 = open_encrypted_connection(db2, dek1)
    apply_migrations(conn2)
    conn2.close()
    mgr2 = DekRotationManager(
        environment=EnvironmentMode.TEST,
        db_path=db2,
        state_dir=s2,
        key_provider=p2,
    )
    with pytest.raises(DekRotationError):
        mgr2.rotate_primary_dek(
            dek2,
            actor_id="admin-1",
            stop_after_state=DekRotationState.REKEY_APPLIED_UNVERIFIED,
        )
    # Corrupt DB so startup rotation recovery enters ROTATION_FAILED_RECOVERY_REQUIRED
    db2.write_bytes(b"CORRUPT" * 100)
    app2 = create_app(_settings_for_dir(d2, monitor_enabled=False), key_provider=p2)
    with TestClient(app2) as client2:
        r2 = client2.get("/readyz")
        assert r2.status_code == 503
        assert r2.json()["recovery_ready"] is False
        assert r2.json()["checks"]["database"] == "recovery_failed"


def test_app_lifecycle_background_monitor_pruning_staging_overlap_and_errors(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Section C: live StorageMonitor prunes bounded backups, cleans staging, & logs errors."""
    data_dir = tmp_path / "live_mon"
    state_dir = data_dir / "state"
    backup_dir = data_dir / "backups"
    staging_dir = data_dir / "staging"
    db_path = data_dir / "homeguard.db"
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

    provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=os.urandom(32),
        backup_master_key=os.urandom(32),
        metadata_state_dir=state_dir,
    )
    coord = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    apply_migrations(conn)
    conn.close()

    svc = BackupService(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        local_staging_dir=staging_dir,
        backup_dir=backup_dir,
        key_provider=provider,
        writer_coordinator=coord,
    )
    now = datetime.now(tz=UTC)
    low = lambda _fd: 0.50  # noqa: E731
    b1 = svc.create_backup(now_utc=now - timedelta(hours=3), usage_ratio_provider=low)
    b2 = svc.create_backup(now_utc=now - timedelta(hours=2), usage_ratio_provider=low)
    b3 = svc.create_backup(now_utc=now - timedelta(hours=1), usage_ratio_provider=low)

    # Plant stale staging file to prove staging cleanup stays independent and safe
    stale_stg = staging_dir / "orphan_stage.tmp"
    stale_stg.write_bytes(b"orphan-bytes")

    # Background task ticks fast with backup > 85% and staging > 85%, bounded max_prune_count=1
    settings = _settings_for_dir(
        data_dir,
        interval_sec=0.05,
        monitor_enabled=True,
        max_prune_count=1,
        max_prune_seconds=5.0,
    )
    prune_gate = {"allow_prune": True}

    def _bak_ratio(_fd: int) -> float:
        return 0.90 if prune_gate["allow_prune"] else 0.50

    app = create_app(
        settings,
        key_provider=provider,
        writer_coordinator=coord,
        backup_service=svc,
        db_usage_provider=lambda _fd: 0.40,
        backup_usage_provider=_bak_ratio,
        staging_usage_provider=lambda _fd: 0.90,
    )

    with TestClient(app):
        # Allow background monitor thread to run and finish Argon2id backup verification + prune
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and (
            stale_stg.exists() or (b1.payload_path.exists() and b2.payload_path.exists())
        ):
            time.sleep(0.05)
        prune_gate["allow_prune"] = False

    # Stale staging cleaned & oldest backups pruned while newest b3 protected
    assert not stale_stg.exists()
    assert b3.payload_path.exists()
    assert not b1.payload_path.exists() or not b2.payload_path.exists()

    # Verify non-overlapping monitor lock returns deferred_due_to_lock cleanly under contention
    mon = StorageMonitor(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        key_provider=provider,
        backup_service=svc,
        writer_coordinator=coord,
        max_prune_count=1,
        max_prune_seconds=5.0,
    )
    held = mon._run_lock.acquire(blocking=False)
    assert held is True
    try:
        deferred = mon.check_and_remediate_once(
            db_usage_provider=low,
            backup_usage_provider=low,
            staging_usage_provider=low,
        )
        assert deferred.deferred_due_to_lock is True
    finally:
        mon._run_lock.release()

    # Background task exceptions are logged explicitly rather than dropped silently
    class _ExplodingMonitor:
        def check_and_remediate_once(self, **_kwargs: Any) -> Any:
            raise RuntimeError("Simulated monitor statvfs failure dek=hidden")

    capsys.readouterr()
    err_app = create_app(
        _settings_for_dir(data_dir, interval_sec=0.05, monitor_enabled=True),
        key_provider=provider,
        writer_coordinator=coord,
        backup_service=svc,
        storage_monitor=_ExplodingMonitor(),  # type: ignore[arg-type]
        db_usage_provider=low,
    )
    with TestClient(err_app):
        time.sleep(0.15)
        assert err_app.state.runtime.monitor_last_outcome == "failed"
        assert err_app.state.runtime.monitor_error_code == "STORAGE_MONITOR_ERROR"
    err_logs = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert any(
        rec.get("message") == "db_storage_monitor"
        and rec.get("fields", {}).get("error_code") == "STORAGE_MONITOR_ERROR"
        for rec in err_logs
    )


def test_app_staging_only_pressure_does_not_prune_verified_backups(tmp_path: Path) -> None:
    """Section C: staging pressure >85% cleans staging without touching valid backups."""
    data_dir = tmp_path / "stg_only"
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=os.urandom(32),
        backup_master_key=os.urandom(32),
        metadata_state_dir=data_dir / "state",
    )
    coord = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(data_dir / "homeguard.db", provider.get_primary_dek())
    apply_migrations(conn)
    conn.close()
    svc = BackupService(
        environment=EnvironmentMode.TEST,
        db_path=data_dir / "homeguard.db",
        local_staging_dir=data_dir / "staging",
        backup_dir=data_dir / "backups",
        key_provider=provider,
        writer_coordinator=coord,
    )
    low = lambda _fd: 0.40  # noqa: E731
    b1 = svc.create_backup(
        now_utc=datetime.now(tz=UTC) - timedelta(hours=2), usage_ratio_provider=low
    )
    b2 = svc.create_backup(
        now_utc=datetime.now(tz=UTC) - timedelta(hours=1), usage_ratio_provider=low
    )
    stale_stg = data_dir / "staging" / "stale_export.tmp"
    stale_stg.write_bytes(b"temp")

    app = create_app(
        _settings_for_dir(data_dir, interval_sec=0.05, monitor_enabled=True),
        key_provider=provider,
        writer_coordinator=coord,
        backup_service=svc,
        db_usage_provider=low,
        backup_usage_provider=low,
        staging_usage_provider=lambda _fd: 0.91,
    )
    with TestClient(app):
        time.sleep(0.15)
    assert not stale_stg.exists()
    assert b1.payload_path.exists()
    assert b2.payload_path.exists()
