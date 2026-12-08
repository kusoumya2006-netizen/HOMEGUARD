"""Directory-relative filesystem safety, locking, & macOS ancestor validation (Phase 2)."""

from __future__ import annotations

import errno
import fcntl
import os
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.errors import (
    BackupBusyError,
    BackupError,
    BackupUnsupportedFilesystemError,
    BackupVerificationError,
    PathSecurityError,
)

LOCK_FILENAME = ".homeguard_backup.lock"

# Explicit top-level macOS system symlink/firmlink prefix allowlist for DEV/TEST only.
_MACOS_DEV_TEST_ROOT_SYMLINKS: dict[str, tuple[str, str]] = {
    "var": ("private", "var"),
    "tmp": ("private", "tmp"),
    "etc": ("private", "etc"),
}
_MACOS_TEST_STICKY_SYSTEM_DIRS: frozenset[str] = frozenset(
    {"/private/tmp", "/private/var/folders"}
)


@dataclass(frozen=True, slots=True)
class FileIdentity:
    """Immutable POSIX file identity captured from fstat."""

    st_dev: int
    st_ino: int
    st_size: int
    st_mtime_ns: int


def file_identity_from_stat(st: os.stat_result) -> FileIdentity:
    """Build FileIdentity from os.stat_result."""
    return FileIdentity(
        st_dev=st.st_dev,
        st_ino=st.st_ino,
        st_size=st.st_size,
        st_mtime_ns=st.st_mtime_ns,
    )


def fsync_fd_strict(fd: int, *, label: str) -> None:
    """Synchronize descriptor via os.fsync and macOS F_FULLFSYNC, failing closed on error."""
    try:
        os.fsync(fd)
        if sys.platform == "darwin" and hasattr(fcntl, "F_FULLFSYNC"):
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
    except OSError as exc:
        raise BackupVerificationError(
            f"Synchronization failed for {label}: {exc}",
            error_code="BACKUP_FSYNC_FAILED",
        ) from exc


def fsync_dir_fd(dir_fd: int, *, label: str) -> None:
    """Synchronize directory metadata updates via dir_fd."""
    try:
        os.fsync(dir_fd)
    except OSError as exc:
        raise BackupError(
            f"Directory fsync failed for {label}: {exc}",
            error_code="BACKUP_DIR_FSYNC_FAILED",
        ) from exc


def _dir_flags() -> int:
    return (
        os.O_RDONLY
        | os.O_DIRECTORY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )


def _validate_component_stat(
    st: os.stat_result,
    *,
    canonical_path: str,
    environment: EnvironmentMode,
    is_leaf: bool,
) -> None:
    euid = os.geteuid()
    if not stat.S_ISDIR(st.st_mode):
        raise PathSecurityError(
            f"Path component '{canonical_path}' is not a directory.",
            error_code="ANCESTOR_NOT_DIRECTORY",
        )
    if is_leaf:
        if st.st_uid != euid:
            raise PathSecurityError(
                f"Directory '{canonical_path}' is not owned by effective UID {euid}.",
                error_code="LEAF_OWNER_MISMATCH",
            )
        if (st.st_mode & 0o077) != 0:
            raise PathSecurityError(
                f"Directory '{canonical_path}' must enforce 0700 (no group/other bits).",
                error_code="LEAF_PERMISSIONS_UNSAFE",
            )
        return

    if st.st_uid not in (0, euid):
        raise PathSecurityError(
            f"Ancestor '{canonical_path}' owned by untrusted UID {st.st_uid}.",
            error_code="ANCESTOR_OWNER_UNTRUSTED",
        )

    if (st.st_mode & 0o022) != 0:
        is_allowed_sticky = (
            environment == EnvironmentMode.TEST
            and sys.platform == "darwin"
            and canonical_path in _MACOS_TEST_STICKY_SYSTEM_DIRS
            and st.st_uid == 0
            and bool(st.st_mode & stat.S_ISVTX)
        )
        if not is_allowed_sticky:
            raise PathSecurityError(
                f"Ancestor '{canonical_path}' has unsafe group/world write permissions.",
                error_code="ANCESTOR_WRITABLE_UNSAFE",
            )


def _normalize_components(path: Path, *, environment: EnvironmentMode) -> tuple[str, ...]:
    if not path.is_absolute():
        raise PathSecurityError(
            f"Path '{path}' must be absolute.",
            error_code="PATH_NOT_ABSOLUTE",
        )
    parts = [part for part in path.parts if part not in ("", "/")]
    if any(part in (".", "..") for part in parts):
        raise PathSecurityError(
            f"Relative dot segments are forbidden in '{path}'.",
            error_code="PATH_DOT_SEGMENT",
        )
    if (
        parts
        and sys.platform == "darwin"
        and environment in (EnvironmentMode.DEVELOPMENT, EnvironmentMode.TEST)
        and parts[0] in _MACOS_DEV_TEST_ROOT_SYMLINKS
    ):
        root_link = Path("/") / parts[0]
        try:
            lst = os.lstat(root_link)
        except OSError as exc:
            raise PathSecurityError(
                f"Unable to inspect macOS root component '{root_link}': {exc}",
                error_code="ANCESTOR_STAT_FAILED",
            ) from exc
        if stat.S_ISLNK(lst.st_mode):
            if lst.st_uid != 0 or (lst.st_mode & 0o022) != 0:
                raise PathSecurityError(
                    f"Allowlisted macOS root symlink '{root_link}' failed root-ownership check.",
                    error_code="SYMLINK_UNTRUSTED",
                )
            rebased = _MACOS_DEV_TEST_ROOT_SYMLINKS[parts[0]]
            parts = [*rebased, *parts[1:]]
    return tuple(parts)


def _open_or_create_dir_step(
    *,
    cur_fd: int,
    comp: str,
    canonical_accum: str,
    flags: int,
    allow_create: bool,
) -> int:
    try:
        if cur_fd >= 0:
            return os.open(comp, flags, dir_fd=cur_fd)
        return os.open(canonical_accum, flags)
    except FileNotFoundError as exc:
        if allow_create and cur_fd >= 0:
            try:
                os.mkdir(comp, 0o700, dir_fd=cur_fd)
            except OSError as mkdir_exc:
                raise PathSecurityError(
                    f"Failed creating protected directory '{canonical_accum}': {mkdir_exc}",
                    error_code="LEAF_MKDIR_FAILED",
                ) from mkdir_exc
            return os.open(comp, flags, dir_fd=cur_fd)
        raise PathSecurityError(
            f"Missing path component '{canonical_accum}'.",
            error_code="PATH_COMPONENT_MISSING",
        ) from exc


def open_validated_directory_fd(
    target_dir: Path,
    *,
    environment: EnvironmentMode,
    create_leaf: bool = True,
) -> int:
    """Validate every ancestor component with O_NOFOLLOW and return an open leaf dir_fd."""
    components = _normalize_components(target_dir, environment=environment)
    if not components:
        raise PathSecurityError("Target directory cannot be filesystem root '/'.")

    flags = _dir_flags()
    try:
        cur_fd = os.open("/", flags)
    except OSError as exc:
        raise PathSecurityError(
            f"Failed opening root directory descriptor: {exc}",
            error_code="ROOT_DIR_OPEN_FAILED",
        ) from exc

    canonical_accum = ""
    try:
        _validate_component_stat(
            os.fstat(cur_fd),
            canonical_path="/",
            environment=environment,
            is_leaf=False,
        )
        for idx, comp in enumerate(components):
            is_leaf = idx == len(components) - 1
            canonical_accum = f"{canonical_accum}/{comp}"
            try:
                lst = os.lstat(canonical_accum)
            except FileNotFoundError:
                lst = None
            except OSError as exc:
                raise PathSecurityError(
                    f"Blocked path component '{canonical_accum}': {exc}",
                    error_code="ANCESTOR_STAT_FAILED",
                ) from exc

            if lst is not None and stat.S_ISLNK(lst.st_mode):
                raise PathSecurityError(
                    f"Forbidden symlink component '{canonical_accum}'.",
                    error_code="SYMLINK_FORBIDDEN",
                )

            try:
                next_fd = _open_or_create_dir_step(
                    cur_fd=cur_fd,
                    comp=comp,
                    canonical_accum=canonical_accum,
                    flags=flags,
                    allow_create=is_leaf and create_leaf,
                )
            except OSError as exc:
                # On macOS Seatbelt sandboxes, system/user temp ancestors above $TMPDIR
                # may deny O_RDONLY dir listing (EPERM) while permitting lstat validation.
                if (
                    exc.errno == errno.EPERM
                    and not is_leaf
                    and sys.platform == "darwin"
                    and lst is not None
                    and lst.st_uid in (0, os.geteuid())
                ):
                    _validate_component_stat(
                        lst,
                        canonical_path=canonical_accum,
                        environment=environment,
                        is_leaf=False,
                    )
                    if cur_fd >= 0:
                        os.close(cur_fd)
                        cur_fd = -1
                    continue
                code = "SYMLINK_FORBIDDEN" if exc.errno == errno.ELOOP else "DIR_OPEN_FAILED"
                raise PathSecurityError(
                    f"Blocked path component '{canonical_accum}': {exc}",
                    error_code=code,
                ) from exc

            if cur_fd >= 0:
                os.close(cur_fd)
            cur_fd = next_fd
            _validate_component_stat(
                os.fstat(cur_fd),
                canonical_path=canonical_accum,
                environment=environment,
                is_leaf=is_leaf,
            )

        if cur_fd < 0:
            raise PathSecurityError("Target leaf directory descriptor was not opened.")
        return cur_fd
    except Exception:
        if cur_fd >= 0:
            os.close(cur_fd)
        raise


@contextmanager
def directory_lock(dir_fd: int, *, label: str) -> Iterator[None]:
    """Acquire non-blocking exclusive flock on dir_fd-relative .homeguard_backup.lock."""
    flags = (
        os.O_CREAT
        | os.O_RDWR
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        lock_fd = os.open(LOCK_FILENAME, flags, 0o600, dir_fd=dir_fd)
    except OSError as exc:
        raise PathSecurityError(
            f"Unable to open backup lock in {label}: {exc}",
            error_code="LOCK_OPEN_FAILED",
        ) from exc

    locked = False
    try:
        st = os.fstat(lock_fd)
        if not stat.S_ISREG(st.st_mode):
            raise PathSecurityError(
                f"Lock path in {label} is not a regular file.",
                error_code="LOCK_NOT_REGULAR",
            )
        if st.st_uid != os.geteuid() or (st.st_mode & 0o077) != 0:
            raise PathSecurityError(
                f"Lock file permissions/owner unsafe in {label}.",
                error_code="LOCK_PERMISSIONS_UNSAFE",
            )
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except BlockingIOError as exc:
            raise BackupBusyError(
                f"Another backup or cleanup holds exclusive lock on {label}."
            ) from exc
        except OSError as exc:
            raise BackupError(
                f"Lock acquisition failed in {label}: {exc}",
                error_code="LOCK_FAILED",
            ) from exc
        yield
    finally:
        if locked:
            with suppress(OSError):
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


def sync_and_open_readonly(dir_fd: int, filename: str) -> tuple[int, FileIdentity]:
    """Close-verified writable O_RDWR sync + Darwin F_FULLFSYNC, then separate O_RDONLY pin."""
    rw_flags = os.O_RDWR | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    ro_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    euid = os.geteuid()

    try:
        sync_fd = os.open(filename, rw_flags, dir_fd=dir_fd)
    except OSError as exc:
        raise BackupVerificationError(
            f"Unable to open staged file '{filename}' for writable sync: {exc}",
            error_code="STAGING_SYNC_OPEN_FAILED",
        ) from exc

    try:
        st_sync = os.fstat(sync_fd)
        if not stat.S_ISREG(st_sync.st_mode):
            raise BackupVerificationError(
                f"Staged file '{filename}' is not a regular file.",
                error_code="STAGING_NOT_REGULAR",
            )
        if st_sync.st_uid != euid or (st_sync.st_mode & 0o077) != 0:
            raise BackupVerificationError(
                f"Staged file '{filename}' has unsafe owner or permissions.",
                error_code="STAGING_PERMISSIONS_UNSAFE",
            )
        fsync_fd_strict(sync_fd, label=filename)
        sync_dev_ino = (st_sync.st_dev, st_sync.st_ino)
    finally:
        os.close(sync_fd)

    try:
        ro_fd = os.open(filename, ro_flags, dir_fd=dir_fd)
    except OSError as exc:
        raise BackupVerificationError(
            f"Unable to open staged file '{filename}' read-only after sync: {exc}",
            error_code="STAGING_RO_OPEN_FAILED",
        ) from exc

    try:
        st_ro = os.fstat(ro_fd)
        if (
            not stat.S_ISREG(st_ro.st_mode)
            or st_ro.st_uid != euid
            or (st_ro.st_mode & 0o077) != 0
            or (st_ro.st_dev, st_ro.st_ino) != sync_dev_ino
        ):
            raise BackupVerificationError(
                f"Staged file '{filename}' identity or permission changed between sync and open.",
                error_code="STAGING_IDENTITY_CHANGED",
            )
        return ro_fd, file_identity_from_stat(st_ro)
    except Exception:
        os.close(ro_fd)
        raise


def open_readonly_checked(dir_fd: int, filename: str) -> tuple[int, os.stat_result]:
    """Open regular owner-only file read-only relative to dir_fd with O_NOFOLLOW."""
    ro_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(filename, ro_flags, dir_fd=dir_fd)
    except OSError as exc:
        raise BackupVerificationError(
            f"Unable to open '{filename}' read-only: {exc}",
            error_code="BACKUP_RO_OPEN_FAILED",
        ) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or (st.st_mode & 0o077) != 0:
            raise BackupVerificationError(
                f"File '{filename}' failed regular/owner/0600 check.",
                error_code="BACKUP_FILE_UNSAFE",
            )
        return fd, st
    except Exception:
        os.close(fd)
        raise


def link_no_replace(dir_fd: int, src_name: str, dst_name: str) -> None:
    """Publish dst_name atomically via dir_fd hard link; fail closed on EEXIST or ENOTSUP."""
    try:
        os.link(
            src_name,
            dst_name,
            src_dir_fd=dir_fd,
            dst_dir_fd=dir_fd,
            follow_symlinks=False,
        )
    except FileExistsError as exc:
        raise BackupError(
            f"Backup publication collision: '{dst_name}' already exists.",
            error_code="BACKUP_COLLISION_ERROR",
        ) from exc
    except OSError as exc:
        if exc.errno in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM, errno.EXDEV):
            raise BackupUnsupportedFilesystemError(
                f"Backup filesystem does not support atomic no-overwrite hard links: {exc}"
            ) from exc
        raise BackupError(
            f"Atomic hard-link publication failed for '{dst_name}': {exc}",
            error_code="BACKUP_PUBLISH_FAILED",
        ) from exc


def unlink_if_exists_at(dir_fd: int, filename: str) -> None:
    """Unlink filename relative to dir_fd if present."""
    try:
        os.unlink(filename, dir_fd=dir_fd)
    except FileNotFoundError:
        return


def rename_at(src_dir_fd: int, src_name: str, dst_dir_fd: int, dst_name: str) -> None:
    """Atomically rename within/between dir_fds (same filesystem required)."""
    try:
        os.rename(src_name, dst_name, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)
    except OSError as exc:
        if exc.errno == errno.EXDEV:
            raise BackupUnsupportedFilesystemError(
                f"Atomic rename failed across filesystem boundary: {exc}"
            ) from exc
        raise BackupError(
            f"Atomic rename '{src_name}' -> '{dst_name}' failed: {exc}",
            error_code="BACKUP_RENAME_FAILED",
        ) from exc


def write_atomic_file_at(dir_fd: int, target_name: str, data: bytes) -> None:
    """Write data via dir_fd exclusive temp file, fsync, atomic rename, and sync dir."""
    tmp_name = f".{target_name}.{os.getpid()}.tmp"
    unlink_if_exists_at(dir_fd, tmp_name)
    flags = (
        os.O_RDWR
        | os.O_CREAT
        | os.O_EXCL
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    fd = os.open(tmp_name, flags, 0o600, dir_fd=dir_fd)
    try:
        view = memoryview(data)
        offset = 0
        while offset < len(view):
            written = os.write(fd, view[offset:])
            if written <= 0:
                raise BackupError("Short write to atomic state file.")
            offset += written
        fsync_fd_strict(fd, label=tmp_name)
    except Exception:
        os.close(fd)
        unlink_if_exists_at(dir_fd, tmp_name)
        raise
    os.close(fd)
    try:
        rename_at(dir_fd, tmp_name, dir_fd, target_name)
        fsync_dir_fd(dir_fd, label=target_name)
    except Exception:
        unlink_if_exists_at(dir_fd, tmp_name)
        raise


def measure_filesystem_usage_ratio(fd: int) -> float:
    """Measure non-privileged filesystem utilization ratio from open descriptor."""
    try:
        st = os.fstatvfs(fd)
    except OSError as exc:
        raise BackupError(
            f"Unable to measure filesystem capacity via fstatvfs: {exc}",
            error_code="STORAGE_STATVFS_FAILED",
        ) from exc
    if st.f_blocks <= 0:
        raise BackupError(
            "Filesystem reported zero total blocks.",
            error_code="STORAGE_STATVFS_INVALID",
        )
    used_blocks = max(0, st.f_blocks - st.f_bavail)
    return min(1.0, used_blocks / st.f_blocks)
