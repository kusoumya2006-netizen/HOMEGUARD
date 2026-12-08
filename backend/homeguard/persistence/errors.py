"""Fail-closed persistence, SQLCipher, privacy-trigger, and backup exceptions (Phase 2)."""

from __future__ import annotations


class PersistenceError(RuntimeError):
    """Base error for all fail-closed persistence and backup failures."""

    def __init__(self, message: str, *, error_code: str = "PERSISTENCE_ERROR") -> None:
        super().__init__(message)
        self.error_code = error_code


class SqlCipherUnavailableError(PersistenceError):
    """Raised when SQLCipher bindings or cipher verification fail; sqlite3 is never substituted."""

    def __init__(self, message: str) -> None:
        super().__init__(message, error_code="SQLCIPHER_UNAVAILABLE")


class KeyProviderError(PersistenceError):
    """Raised when encryption keys or backup secrets are missing, invalid, or mis-scoped."""

    def __init__(self, message: str, *, error_code: str = "KEY_PROVIDER_ERROR") -> None:
        super().__init__(message, error_code=error_code)


class DekRotationError(PersistenceError):
    """Raised when DEK rotation transitions, verification, or recovery fail closed."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "DEK_ROTATION_ERROR",
    ) -> None:
        super().__init__(message, error_code=error_code)


class MigrationError(PersistenceError):
    """Raised when schema migrations or checksum verification fail."""

    def __init__(self, message: str, *, error_code: str = "MIGRATION_ERROR") -> None:
        super().__init__(message, error_code=error_code)


class PrivacyConsentError(PersistenceError):
    """Raised when privacy policy consent or transcript governance fails closed."""

    def __init__(self, message: str, *, error_code: str = "PRIVACY_CONSENT_ERROR") -> None:
        super().__init__(message, error_code=error_code)


class StorageHealthError(PersistenceError):
    """Raised when STORAGE_HEALTHY probe checks cannot run cleanly."""

    def __init__(self, message: str, *, error_code: str = "STORAGE_HEALTH_ERROR") -> None:
        super().__init__(message, error_code=error_code)


class PathSecurityError(PersistenceError):
    """Raised when path ancestor, symlink, ownership, or permission checks fail."""

    def __init__(self, message: str, *, error_code: str = "PATH_SECURITY_ERROR") -> None:
        super().__init__(message, error_code=error_code)


class BackupError(PersistenceError):
    """Base error for encrypted backup export, verification, publication, or restore."""

    def __init__(self, message: str, *, error_code: str = "BACKUP_ERROR") -> None:
        super().__init__(message, error_code=error_code)


class BackupBusyError(BackupError):
    """Raised when primary DB locks or WAL checkpoints fail due to contention."""

    def __init__(self, message: str) -> None:
        super().__init__(message, error_code="BACKUP_ABORTED_BUSY")


class BackupUnsupportedFilesystemError(BackupError):
    """Raised when target backup filesystem rejects atomic no-replace hard links."""

    def __init__(self, message: str) -> None:
        super().__init__(message, error_code="BACKUP_UNSUPPORTED_FILESYSTEM")


class BackupMetadataError(BackupError):
    """Raised on malformed, mismatched, unauthenticated, or tampered backup metadata."""

    def __init__(self, message: str, *, error_code: str = "BACKUP_METADATA_INVALID") -> None:
        super().__init__(message, error_code=error_code)


class BackupVerificationError(BackupError):
    """Raised when backup snapshot consistency, sidecar absence, identity, or restore fails."""

    def __init__(self, message: str, *, error_code: str = "BACKUP_VERIFICATION_FAILED") -> None:
        super().__init__(message, error_code=error_code)


class AuditStorageRequiredError(PersistenceError):
    """Raised when durable AUDIT_LOGS storage is unavailable for CLEAR_EMERGENCY."""

    def __init__(
        self,
        message: str = "Durable audit storage is required before clearing EMERGENCY_ACTIVE.",
    ) -> None:
        super().__init__(message, error_code="AUDIT_STORAGE_REQUIRED")
