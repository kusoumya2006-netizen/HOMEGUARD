"""QNAP NAS TS-231P optional storage, encrypted backup sync, & vault indexer."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from homeguard.config.logging import log_diagnostic
from homeguard.config.settings import QnapNasSettings

logger = logging.getLogger("homeguard.nas")

VaultCategory = Literal[
    "homeguard_backups",
    "home_assistant_backups",
    "household_documents",
    "household_photos",
    "ai_knowledge_base",
]

VAULT_DIRECTORIES: tuple[VaultCategory, ...] = (
    "homeguard_backups",
    "home_assistant_backups",
    "household_documents",
    "household_photos",
    "ai_knowledge_base",
)


@dataclass(frozen=True, slots=True)
class QnapNasStatus:
    """Live connectivity, capacity, & directory readiness for optional QNAP NAS."""

    configured: bool
    connected: bool
    writable: bool
    status: Literal["NOT_CONFIGURED", "DISCONNECTED", "READ_ONLY", "CONNECTED"]
    host: str | None
    share_name: str
    mount_path: str | None
    dedicated_account: str
    free_bytes: int | None
    total_bytes: int | None
    category_counts: dict[str, int]
    detail: str


@dataclass(frozen=True, slots=True)
class QnapVaultItem:
    """Safe metadata-only listing entry for NAS backup/document/photo/KB files."""

    category: VaultCategory
    filename: str
    size_bytes: int
    modified_utc: str
    sha256_prefix: str


@dataclass(frozen=True, slots=True)
class QnapBackupSyncResult:
    """Outcome of syncing encrypted HOMEGUARD backup bundles to QNAP NAS."""

    synced_files: int
    verified_bundles: int
    destination_dir: str
    last_synced_utc: str


class QnapNasError(RuntimeError):
    """Raised on explicit NAS sync/read failure when NAS is unavailable."""

    def __init__(self, message: str, *, error_code: str = "NAS_UNREACHABLE") -> None:
        super().__init__(message)
        self.error_code = error_code


class QnapNasStorageService:
    """Local mount-based QNAP TS-231P adapter that never blocks offline core operations."""

    def __init__(self, settings: QnapNasSettings) -> None:
        self._settings = settings

    def _resolved_mount(self) -> Path | None:
        if not self._settings.enabled or self._settings.mount_path is None:
            return None
        return self._settings.mount_path.expanduser().resolve()

    def _safe_child(self, mount_root: Path, category: VaultCategory) -> Path:
        target = (mount_root / category).resolve()
        if not target.is_relative_to(mount_root):
            raise QnapNasError("Unsafe NAS category path.", error_code="NAS_PATH_INVALID")
        return target

    def get_status(self) -> QnapNasStatus:
        """Return honest NAS availability, storage headroom, & category counts."""
        mount_root = self._resolved_mount()
        if mount_root is None:
            return QnapNasStatus(
                configured=False,
                connected=False,
                writable=False,
                status="NOT_CONFIGURED",
                host=self._settings.host,
                share_name=self._settings.share_name,
                mount_path=None,
                dedicated_account=self._settings.dedicated_account,
                free_bytes=None,
                total_bytes=None,
                category_counts={cat: 0 for cat in VAULT_DIRECTORIES},
                detail=(
                    "QNAP TS-231P mount is not configured yet. Core HOMEGUARD operations remain "
                    "fully available locally without a NAS connection."
                ),
            )

        if not mount_root.exists() or not mount_root.is_dir():
            return QnapNasStatus(
                configured=True,
                connected=False,
                writable=False,
                status="DISCONNECTED",
                host=self._settings.host,
                share_name=self._settings.share_name,
                mount_path=str(mount_root),
                dedicated_account=self._settings.dedicated_account,
                free_bytes=None,
                total_bytes=None,
                category_counts={cat: 0 for cat in VAULT_DIRECTORIES},
                detail=(
                    f"Configured NAS mount '{mount_root}' is offline or unmounted; local storage "
                    "remains authoritative."
                ),
            )

        writable = os.access(mount_root, os.W_OK | os.X_OK)
        counts: dict[str, int] = {}
        for cat in VAULT_DIRECTORIES:
            subdir = self._safe_child(mount_root, cat)
            if writable and not subdir.exists():
                with suppress(OSError):
                    subdir.mkdir(mode=0o700, parents=True, exist_ok=True)
            if subdir.exists() and subdir.is_dir():
                counts[cat] = sum(
                    1
                    for p in subdir.iterdir()
                    if p.is_file() and not p.is_symlink() and not p.name.startswith(".")
                )
            else:
                counts[cat] = 0

        free_bytes: int | None = None
        total_bytes: int | None = None
        with suppress(OSError):
            st = os.statvfs(mount_root)
            free_bytes = int(st.f_bavail * st.f_frsize)
            total_bytes = int(st.f_blocks * st.f_frsize)

        return QnapNasStatus(
            configured=True,
            connected=True,
            writable=writable,
            status="CONNECTED" if writable else "READ_ONLY",
            host=self._settings.host,
            share_name=self._settings.share_name,
            mount_path=str(mount_root),
            dedicated_account=self._settings.dedicated_account,
            free_bytes=free_bytes,
            total_bytes=total_bytes,
            category_counts=counts,
            detail=(
                "Connected to mounted QNAP NAS vault with least-privilege backups."
                if writable
                else "Mounted QNAP NAS vault is currently read-only."
            ),
        )

    def sync_backups(self, *, source_backup_dir: Path) -> QnapBackupSyncResult:
        """Atomically replicate local encrypted .enc & .meta.json backups to QNAP NAS."""
        status_info = self.get_status()
        if not status_info.configured or status_info.mount_path is None:
            raise QnapNasError("QNAP NAS mount is not configured.", error_code="NAS_NOT_CONFIGURED")
        if not status_info.connected:
            raise QnapNasError(
                "QNAP NAS mount is currently disconnected.",
                error_code="NAS_OFFLINE",
            )
        if not status_info.writable:
            raise QnapNasError("QNAP NAS mount is read-only.", error_code="NAS_READ_ONLY")

        mount_root = Path(status_info.mount_path)
        dest_dir = self._safe_child(mount_root, "homeguard_backups")
        dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

        synced_files = 0
        verified_bundles = 0
        if source_backup_dir.exists() and source_backup_dir.is_dir():
            for src in sorted(source_backup_dir.iterdir()):
                if not src.is_file() or src.is_symlink():
                    continue
                if not (src.name.endswith(".enc") or src.name.endswith(".meta.json")):
                    continue
                dest = (dest_dir / src.name).resolve()
                if not dest.is_relative_to(dest_dir):
                    continue
                tmp_dest = dest.with_name(f".{src.name}.tmp")
                shutil.copy2(src, tmp_dest)
                if src.stat().st_size != tmp_dest.stat().st_size:
                    tmp_dest.unlink(missing_ok=True)
                    raise QnapNasError(
                        "Backup verification size mismatch.", error_code="NAS_SYNC_VERIFY_FAILED"
                    )
                os.replace(tmp_dest, dest)
                synced_files += 1
                if src.name.endswith(".enc"):
                    verified_bundles += 1

        log_diagnostic(
            logger,
            logging.INFO,
            "security_audit",
            fields={"outcome": "succeeded"},
        )
        return QnapBackupSyncResult(
            synced_files=synced_files,
            verified_bundles=verified_bundles,
            destination_dir=str(dest_dir),
            last_synced_utc=datetime.now(tz=UTC).isoformat(),
        )

    def list_vault_items(
        self,
        *,
        category: VaultCategory | None = None,
        limit: int = 50,
    ) -> list[QnapVaultItem]:
        """List non-executable metadata entries from QNAP NAS vault subdirectories."""
        status_info = self.get_status()
        if not status_info.connected or status_info.mount_path is None:
            return []
        mount_root = Path(status_info.mount_path)
        targets = (category,) if category is not None else VAULT_DIRECTORIES
        items: list[QnapVaultItem] = []
        for cat in targets:
            subdir = self._safe_child(mount_root, cat)
            if not subdir.exists() or not subdir.is_dir():
                continue
            for entry in sorted(subdir.iterdir(), key=lambda p: p.name):
                if not entry.is_file() or entry.is_symlink() or entry.name.startswith("."):
                    continue
                stat = entry.stat()
                digest = hashlib.sha256()
                with entry.open("rb") as fh:
                    digest.update(fh.read(65536))
                items.append(
                    QnapVaultItem(
                        category=cat,
                        filename=entry.name,
                        size_bytes=int(stat.st_size),
                        modified_utc=datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat(),
                        sha256_prefix=digest.hexdigest()[:16],
                    )
                )
                if len(items) >= max(1, min(limit, 200)):
                    return items
        return items
