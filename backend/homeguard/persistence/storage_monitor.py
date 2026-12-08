"""Automatic os.fstatvfs storage pressure monitoring and lock-safe cleanup (Phase 2)."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.backup import BackupService, PruneReport
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    open_encrypted_connection,
)
from homeguard.persistence.errors import BackupBusyError
from homeguard.persistence.fs_security import (
    LOCK_FILENAME,
    directory_lock,
    measure_filesystem_usage_ratio,
    open_validated_directory_fd,
    unlink_if_exists_at,
)
from homeguard.persistence.keys import KeyProvider
from homeguard.persistence.privacy import ScrubResult, scrub_expired_transcripts


@dataclass(frozen=True, slots=True)
class StorageMonitorReport:
    """Result from one automatic storage threshold evaluation cycle."""

    db_fs_usage_ratio: float
    backup_fs_usage_ratio: float
    staging_fs_usage_ratio: float
    threshold_exceeded: bool
    deferred_due_to_lock: bool
    pressure_unresolved: bool
    scrub_result: ScrubResult | None
    prune_report: PruneReport | None


class StorageMonitor:
    """Monitors DB and backup filesystems via os.fstatvfs and triggers safe cleanup."""

    def __init__(
        self,
        *,
        environment: EnvironmentMode,
        db_path: Path,
        key_provider: KeyProvider,
        backup_service: BackupService,
        writer_coordinator: PrimaryWriterCoordinator | None = None,
        high_water_ratio: float = 0.85,
        check_interval_sec: float = 900.0,
        max_prune_count: int = 10,
        max_prune_seconds: float = 10.0,
    ) -> None:
        if max_prune_count < 1 or max_prune_seconds <= 0.0:
            raise ValueError("max_prune_count >= 1 and max_prune_seconds > 0.0 are required.")
        self._environment = environment
        self._db_path = db_path
        self._key_provider = key_provider
        self._backup_service = backup_service
        self._writer_coordinator = writer_coordinator or PrimaryWriterCoordinator()
        self._high_water_ratio = high_water_ratio
        self._check_interval_sec = check_interval_sec
        self._max_prune_count = max_prune_count
        self._max_prune_seconds = max_prune_seconds
        self._run_lock = threading.Lock()

    @property
    def check_interval_sec(self) -> float:
        return self._check_interval_sec

    def check_and_remediate_once(
        self,
        *,
        now_utc: datetime | None = None,
        db_usage_provider: Callable[[int], float] | None = None,
        backup_usage_provider: Callable[[int], float] | None = None,
        staging_usage_provider: Callable[[int], float] | None = None,
        max_prune_count: int | None = None,
        max_prune_seconds: float | None = None,
    ) -> StorageMonitorReport:
        """Evaluate DB, backup, & staging capacity and run bounded non-overlapping remediation."""
        logger = logging.getLogger("homeguard")
        if not self._run_lock.acquire(blocking=False):
            log_diagnostic(
                logger,
                logging.INFO,
                "db_storage_monitor",
                fields={"outcome": "deferred"},
            )
            return StorageMonitorReport(
                db_fs_usage_ratio=0.0,
                backup_fs_usage_ratio=0.0,
                staging_fs_usage_ratio=0.0,
                threshold_exceeded=False,
                deferred_due_to_lock=True,
                pressure_unresolved=False,
                scrub_result=None,
                prune_report=None,
            )

        effective_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
        effective_max_count = (
            self._max_prune_count if max_prune_count is None else max_prune_count
        )
        effective_max_seconds = (
            self._max_prune_seconds if max_prune_seconds is None else max_prune_seconds
        )
        try:
            db_dir_fd = open_validated_directory_fd(
                self._db_path.parent,
                environment=self._environment,
                create_leaf=False,
            )
            backup_dir_fd = open_validated_directory_fd(
                self._backup_service.backup_dir,
                environment=self._environment,
                create_leaf=True,
            )
            staging_dir_fd = open_validated_directory_fd(
                self._backup_service.local_staging_dir,
                environment=self._environment,
                create_leaf=True,
            )
            try:
                db_ratio = (db_usage_provider or measure_filesystem_usage_ratio)(db_dir_fd)
                bak_ratio = (backup_usage_provider or measure_filesystem_usage_ratio)(
                    backup_dir_fd
                )
                stg_ratio = (staging_usage_provider or measure_filesystem_usage_ratio)(
                    staging_dir_fd
                )
            finally:
                os.close(db_dir_fd)
                os.close(backup_dir_fd)
                os.close(staging_dir_fd)

            threshold_exceeded = (
                db_ratio > self._high_water_ratio
                or bak_ratio > self._high_water_ratio
                or stg_ratio > self._high_water_ratio
            )
            scrub_result: ScrubResult | None = None
            prune_report: PruneReport | None = None
            deferred = False

            if threshold_exceeded:
                # 1. Separate stale staging cleanup (independent of backup pruning).
                if stg_ratio > self._high_water_ratio:
                    try:
                        stg_cleanup_fd = open_validated_directory_fd(
                            self._backup_service.local_staging_dir,
                            environment=self._environment,
                            create_leaf=True,
                        )
                        try:
                            with directory_lock(stg_cleanup_fd, label="local_staging_dir"):
                                for item in list(os.listdir(stg_cleanup_fd)):
                                    if item != LOCK_FILENAME:
                                        unlink_if_exists_at(stg_cleanup_fd, item)
                        finally:
                            os.close(stg_cleanup_fd)
                    except BackupBusyError:
                        deferred = True

                # 2. Separate bounded backup pruning when backup FS > 85%.
                if bak_ratio > self._high_water_ratio:
                    try:
                        prune_report = self._backup_service.cleanup_orphans_and_prune(
                            now_utc=effective_now,
                            high_water_ratio=self._high_water_ratio,
                            usage_ratio_provider=backup_usage_provider,
                            max_prune_count=effective_max_count,
                            max_prune_seconds=effective_max_seconds,
                            clean_staging_orphans=False,
                        )
                    except BackupBusyError:
                        deferred = True

                # 3. DB transcript scrub + incremental vacuum when DB FS > 85%.
                if db_ratio > self._high_water_ratio and self._db_path.exists():
                    try:
                        with self._writer_coordinator.acquire(timeout_sec=0.25):
                            conn = open_encrypted_connection(
                                self._db_path,
                                self._key_provider.get_primary_dek(),
                                create_incremental_vacuum=False,
                            )
                            try:
                                scrub_result = scrub_expired_transcripts(
                                    conn,
                                    now_utc=effective_now,
                                    writer_lock=self._writer_coordinator,
                                    incremental_vacuum=True,
                                )
                            finally:
                                conn.close()
                    except BackupBusyError:
                        deferred = True

            # Re-check post-cleanup ratios cleanly across all three directories.
            post_db_fd = open_validated_directory_fd(
                self._db_path.parent,
                environment=self._environment,
                create_leaf=False,
            )
            post_bak_fd = open_validated_directory_fd(
                self._backup_service.backup_dir,
                environment=self._environment,
                create_leaf=True,
            )
            post_stg_fd = open_validated_directory_fd(
                self._backup_service.local_staging_dir,
                environment=self._environment,
                create_leaf=True,
            )
            try:
                db_after = (db_usage_provider or measure_filesystem_usage_ratio)(post_db_fd)
                bak_after = (backup_usage_provider or measure_filesystem_usage_ratio)(post_bak_fd)
                stg_after = (staging_usage_provider or measure_filesystem_usage_ratio)(
                    post_stg_fd
                )
            finally:
                os.close(post_db_fd)
                os.close(post_bak_fd)
                os.close(post_stg_fd)

            pressure_unresolved = not deferred and (
                db_after > self._high_water_ratio
                or bak_after > self._high_water_ratio
                or stg_after > self._high_water_ratio
            )

            if deferred:
                log_diagnostic(
                    logger,
                    logging.INFO,
                    "db_storage_monitor",
                    fields={"outcome": "deferred"},
                )
            elif pressure_unresolved:
                log_diagnostic(
                    logger,
                    logging.WARNING,
                    "db_storage_monitor",
                    fields={
                        "outcome": "degraded",
                        "error_code": "STORAGE_PRESSURE_UNRESOLVED",
                    },
                )
            else:
                log_diagnostic(
                    logger,
                    logging.INFO,
                    "db_storage_monitor",
                    fields={"outcome": "ok"},
                )

            return StorageMonitorReport(
                db_fs_usage_ratio=db_after,
                backup_fs_usage_ratio=bak_after,
                staging_fs_usage_ratio=stg_after,
                threshold_exceeded=threshold_exceeded,
                deferred_due_to_lock=deferred,
                pressure_unresolved=pressure_unresolved,
                scrub_result=scrub_result,
                prune_report=prune_report,
            )
        finally:
            self._run_lock.release()
