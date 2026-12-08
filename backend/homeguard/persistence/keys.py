"""KeyProvider abstraction, DevLocalKeyProvider, and Argon2id/HKDF backup KDF (Phase 2)."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from argon2 import low_level as argon2_low_level
from pydantic import SecretBytes

from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.errors import KeyProviderError
from homeguard.persistence.fs_security import (
    open_readonly_checked,
    open_validated_directory_fd,
    write_atomic_file_at,
)

KEY_BYTES = 32
KDF_SALT_BYTES = 16

ARGON2_TIME_COST = 3
ARGON2_MEMORY_COST_KIB = 65536
ARGON2_PARALLELISM = 1
ARGON2_VERSION = 19
ARGON2_HASH_LEN = 32


_PROVIDER_META_FILENAME = ".dev_key_provider_meta.json"
_PROVIDER_META_VERSION = 1


@dataclass(frozen=True, slots=True)
class DekRetirementAuthorization:
    """Manager-issued cryptographic authorization required to retire an old primary DEK."""

    rotation_id: str
    old_key_version: int
    new_key_version: int
    sequence_no: int
    proof_hmac_sha256: str


@dataclass(frozen=True, slots=True)
class KeyProviderCapabilities:
    """Explicitly reported capabilities and environment constraints of a KeyProvider."""

    provider_name: str
    supports_staged_rotation: bool
    supports_metadata_persistence: bool
    production_ready: bool
    allowed_environments: tuple[EnvironmentMode, ...]


@runtime_checkable
class KeyProvider(Protocol):
    """Port supplying separated primary database DEK and independent backup master key."""

    def get_capabilities(self) -> KeyProviderCapabilities:
        """Report provider capabilities and allowed runtime environments."""

    def get_primary_dek(self) -> SecretBytes:
        """Return the currently active 256-bit SQLCipher database encryption key."""

    def get_primary_dek_version(self) -> int:
        """Return the active primary DEK integer version (>= 1)."""

    def stage_primary_dek(self, new_dek: SecretBytes | bytes, *, target_version: int) -> None:
        """Stage a replacement DEK without retiring the active DEK."""

    def get_staged_primary_dek(
        self, target_version: int | None = None
    ) -> tuple[int, SecretBytes] | None:
        """Return ``(staged_version, staged_dek)`` if a staged DEK exists."""

    def get_primary_dek_by_version(self, key_version: int) -> SecretBytes:
        """Return a specific retained primary DEK version (active or staged) for recovery."""

    def persist_rotation_metadata(self, metadata: dict[str, Any]) -> None:
        """Persist non-secret rotation tracking metadata associated with provider state."""

    def load_rotation_metadata(self) -> dict[str, Any] | None:
        """Return previously persisted provider rotation metadata, or None."""

    def recover_key_state(self) -> tuple[int, int | None]:
        """Return ``(active_primary_version, staged_primary_version)`` for startup recovery."""

    def promote_staged_dek(self, target_version: int) -> None:
        """Switch active primary DEK pointer to verified staged version (keeps old retained)."""

    def retire_old_dek(
        self, old_version: int, *, authorization: DekRetirementAuthorization
    ) -> None:
        """Retire prior DEK version strictly after verified rotation authorization."""

    def discard_staged_dek(self, target_version: int) -> None:
        """Discard an unused staged DEK after verified pre-rekey abort."""

    def get_backup_master_key(self, key_version: int | None = None) -> tuple[int, SecretBytes]:
        """Return ``(key_version, backup_master_key)`` distinct from the primary DB DEK."""


@dataclass(frozen=True, slots=True)
class DerivedBackupKeys:
    """Domain-separated subkeys derived from a single backup master secret and salt."""

    key_version: int
    backup_id: str
    kdf_salt: bytes
    backup_db_key: SecretBytes
    backup_meta_hmac_key: SecretBytes


def _validate_32byte_secret(secret: SecretBytes | bytes, label: str) -> SecretBytes:
    raw = secret.get_secret_value() if isinstance(secret, SecretBytes) else secret
    if len(raw) != KEY_BYTES:
        raise KeyProviderError(
            f"{label} must be exactly {KEY_BYTES} bytes (got {len(raw)}).",
            error_code="INVALID_KEY_LENGTH",
        )
    return SecretBytes(raw)


def _read_protected_hex_keyfile(path: Path, label: str) -> SecretBytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise KeyProviderError(
            f"Unable to open {label} keyfile '{path}': {exc}",
            error_code="KEYFILE_OPEN_FAILED",
        ) from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise KeyProviderError(
                f"{label} keyfile '{path}' is not a regular file.",
                error_code="KEYFILE_NOT_REGULAR",
            )
        if st.st_uid != os.geteuid():
            raise KeyProviderError(
                f"{label} keyfile '{path}' owner UID mismatch.",
                error_code="KEYFILE_OWNER_MISMATCH",
            )
        if (st.st_mode & 0o077) != 0:
            raise KeyProviderError(
                f"{label} keyfile '{path}' must not have group or world permissions.",
                error_code="KEYFILE_PERMISSIONS_UNSAFE",
            )
        content = os.read(fd, 512).decode("ascii").strip()
    except UnicodeDecodeError as exc:
        raise KeyProviderError(
            f"{label} keyfile '{path}' contains non-ASCII content.",
            error_code="KEYFILE_INVALID_FORMAT",
        ) from exc
    finally:
        os.close(fd)

    try:
        raw = bytes.fromhex(content)
    except ValueError as exc:
        raise KeyProviderError(
            f"{label} keyfile '{path}' is not valid hex.",
            error_code="KEYFILE_INVALID_HEX",
        ) from exc
    return _validate_32byte_secret(raw, label)


class DevLocalKeyProvider:
    """Development- and test-only KeyProvider; strictly rejected in LOCAL_APPLIANCE mode."""

    def __init__(
        self,
        *,
        environment: EnvironmentMode,
        primary_dek: SecretBytes | bytes | None = None,
        primary_dek_versions: dict[int, SecretBytes | bytes] | None = None,
        active_primary_key_version: int = 1,
        staged_primary_key_version: int | None = None,
        backup_master_key: SecretBytes | bytes | None = None,
        backup_master_key_versions: dict[int, SecretBytes | bytes] | None = None,
        active_backup_key_version: int = 1,
        primary_dek_file: Path | None = None,
        backup_key_file: Path | None = None,
        metadata_state_dir: Path | None = None,
    ) -> None:
        if environment == EnvironmentMode.LOCAL_APPLIANCE:
            raise KeyProviderError(
                "DevLocalKeyProvider is prohibited in LOCAL_APPLIANCE production mode.",
                error_code="DEV_KEY_PROVIDER_PROHIBITED",
            )
        if active_primary_key_version < 1:
            raise KeyProviderError(
                "active_primary_key_version must be >= 1.",
                error_code="INVALID_KEY_VERSION",
            )
        if active_backup_key_version < 1:
            raise KeyProviderError(
                "active_backup_key_version must be >= 1.",
                error_code="INVALID_KEY_VERSION",
            )
        self._environment = environment
        self._active_primary_version = active_primary_key_version
        self._staged_primary_version: int | None = staged_primary_key_version
        self._active_backup_key_version = active_backup_key_version
        self._metadata_state_dir = metadata_state_dir
        self._rotation_metadata: dict[str, Any] | None = None
        self._consumed_retirements: set[str] = set()

        self._primary_deks: dict[int, SecretBytes] = {}
        if primary_dek_versions is not None:
            for pver, pkey in primary_dek_versions.items():
                if pver < 1:
                    raise KeyProviderError(
                        "Primary DEK versions must be >= 1.",
                        error_code="INVALID_KEY_VERSION",
                    )
                self._primary_deks[pver] = _validate_32byte_secret(pkey, f"primary_dek_v{pver}")

        if primary_dek is not None:
            initial_dek = _validate_32byte_secret(primary_dek, "primary_dek")
            self._primary_deks[active_primary_key_version] = initial_dek
        elif primary_dek_file is not None:
            initial_dek = _read_protected_hex_keyfile(primary_dek_file, "primary_dek")
            self._primary_deks[active_primary_key_version] = initial_dek
        elif active_primary_key_version not in self._primary_deks:
            initial_dek = SecretBytes(os.urandom(KEY_BYTES))
            self._primary_deks[active_primary_key_version] = initial_dek
        else:
            initial_dek = self._primary_deks[active_primary_key_version]

        self._backup_keys: dict[int, SecretBytes] = {}
        if backup_master_key_versions is not None:
            for ver, key_val in backup_master_key_versions.items():
                if ver < 1:
                    raise KeyProviderError(
                        "Backup key versions must be >= 1.",
                        error_code="INVALID_KEY_VERSION",
                    )
                self._backup_keys[ver] = _validate_32byte_secret(
                    key_val, f"backup_master_key_v{ver}"
                )

        if backup_master_key is not None:
            self._backup_keys[active_backup_key_version] = _validate_32byte_secret(
                backup_master_key, "backup_master_key"
            )
        elif backup_key_file is not None:
            self._backup_keys[active_backup_key_version] = _read_protected_hex_keyfile(
                backup_key_file, "backup_master_key"
            )
        elif active_backup_key_version not in self._backup_keys:
            self._backup_keys[active_backup_key_version] = SecretBytes(os.urandom(KEY_BYTES))

        active_backup = self._backup_keys[active_backup_key_version].get_secret_value()
        if hmac.compare_digest(initial_dek.get_secret_value(), active_backup):
            raise KeyProviderError(
                "backup_master_key MUST be distinct from primary_dek.",
                error_code="KEY_SEPARATION_VIOLATION",
            )
        if self._metadata_state_dir is not None:
            self._load_provider_state_from_disk()

    def _provider_meta_mac_key(self, backup_key_version: int) -> bytes:
        _, bkey = self.get_backup_master_key(backup_key_version)
        prk = hkdf_sha256_extract(
            salt=b"homeguard-ai:dev-key-provider-meta:v1",
            ikm=bkey.get_secret_value(),
        )
        info = f"homeguard-ai:v{backup_key_version}:dev-provider-meta-hmac".encode("ascii")
        return hkdf_sha256_expand(prk, info, KEY_BYTES)

    def _save_provider_state_to_disk(self) -> None:
        if self._metadata_state_dir is None:
            return
        auth_obj: dict[str, Any] = {
            "meta_version": _PROVIDER_META_VERSION,
            "backup_key_version": self._active_backup_key_version,
            "active_primary_version": self._active_primary_version,
            "staged_primary_version": self._staged_primary_version,
            "consumed_retirements": sorted(self._consumed_retirements),
            "rotation_metadata": self._rotation_metadata,
        }
        canonical = json.dumps(
            auth_obj,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")
        mac = compute_hmac_sha256_hex(
            self._provider_meta_mac_key(self._active_backup_key_version), canonical
        )
        full_doc = dict(auth_obj)
        full_doc["meta_hmac_sha256"] = mac
        payload = (
            json.dumps(
                full_doc,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
                allow_nan=False,
            )
            + "\n"
        ).encode("ascii")
        dir_fd = open_validated_directory_fd(
            self._metadata_state_dir,
            environment=self._environment,
            create_leaf=True,
        )
        try:
            write_atomic_file_at(dir_fd, _PROVIDER_META_FILENAME, payload)
        finally:
            os.close(dir_fd)

    def _load_provider_state_from_disk(self) -> None:
        if self._metadata_state_dir is None or not self._metadata_state_dir.exists():
            return
        dir_fd = open_validated_directory_fd(
            self._metadata_state_dir,
            environment=self._environment,
            create_leaf=False,
        )
        try:
            if _PROVIDER_META_FILENAME not in set(os.listdir(dir_fd)):
                return
            fd, _ = open_readonly_checked(dir_fd, _PROVIDER_META_FILENAME)
            try:
                raw = os.read(fd, 32768)
            finally:
                os.close(fd)
        finally:
            os.close(dir_fd)

        expected_keys = frozenset(
            {
                "meta_version",
                "backup_key_version",
                "active_primary_version",
                "staged_primary_version",
                "consumed_retirements",
                "rotation_metadata",
                "meta_hmac_sha256",
            }
        )

        def _no_dups(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            obj: dict[str, Any] = {}
            for k, v in pairs:
                if k in obj:
                    raise KeyProviderError(
                        "Duplicate key in provider metadata.",
                        error_code="PROVIDER_METADATA_CORRUPT",
                    )
                obj[k] = v
            return obj

        def _no_nan(tok: str) -> Any:
            raise KeyProviderError(
                f"Invalid JSON constant '{tok}' in provider metadata.",
                error_code="PROVIDER_METADATA_CORRUPT",
            )

        try:
            parsed = json.loads(
                raw.decode("utf-8"),
                object_pairs_hook=_no_dups,
                parse_constant=_no_nan,
            )
        except KeyProviderError:
            raise
        except Exception as exc:
            raise KeyProviderError(
                f"Corrupt provider metadata JSON: {exc}",
                error_code="PROVIDER_METADATA_CORRUPT",
            ) from exc

        if not isinstance(parsed, dict) or frozenset(parsed.keys()) != expected_keys:
            raise KeyProviderError(
                "Provider metadata schema mismatch.",
                error_code="PROVIDER_METADATA_CORRUPT",
            )
        if (
            type(parsed["meta_version"]) is not int
            or parsed["meta_version"] != _PROVIDER_META_VERSION
        ):
            raise KeyProviderError(
                "Unsupported provider metadata version.",
                error_code="PROVIDER_METADATA_CORRUPT",
            )
        bver = parsed["backup_key_version"]
        active_ver = parsed["active_primary_version"]
        staged_ver = parsed["staged_primary_version"]
        consumed = parsed["consumed_retirements"]
        rot_meta = parsed["rotation_metadata"]
        mac_hex = parsed["meta_hmac_sha256"]
        if (
            type(bver) is not int
            or bver < 1
            or type(active_ver) is not int
            or active_ver < 1
            or (staged_ver is not None and (type(staged_ver) is not int or staged_ver < 1))
            or not isinstance(consumed, list)
            or not all(isinstance(x, str) for x in consumed)
            or (rot_meta is not None and not isinstance(rot_meta, dict))
            or type(mac_hex) is not str
        ):
            raise KeyProviderError(
                "Invalid field type in provider metadata.",
                error_code="PROVIDER_METADATA_CORRUPT",
            )

        auth_obj = {k: parsed[k] for k in parsed if k != "meta_hmac_sha256"}
        canonical = json.dumps(
            auth_obj,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")
        if not verify_hmac_sha256_hex(self._provider_meta_mac_key(bver), canonical, mac_hex):
            raise KeyProviderError(
                "Provider metadata HMAC authentication failed.",
                error_code="PROVIDER_METADATA_HMAC_INVALID",
            )

        self._active_primary_version = active_ver
        self._staged_primary_version = staged_ver
        self._consumed_retirements = set(consumed)
        self._rotation_metadata = dict(rot_meta) if rot_meta is not None else None

    def get_capabilities(self) -> KeyProviderCapabilities:
        return KeyProviderCapabilities(
            provider_name="DevLocalKeyProvider",
            supports_staged_rotation=True,
            supports_metadata_persistence=True,
            production_ready=False,
            allowed_environments=(EnvironmentMode.DEVELOPMENT, EnvironmentMode.TEST),
        )

    def get_primary_dek(self) -> SecretBytes:
        if self._active_primary_version not in self._primary_deks:
            raise KeyProviderError(
                f"Active primary DEK v{self._active_primary_version} not loaded.",
                error_code="UNKNOWN_PRIMARY_KEY_VERSION",
            )
        return self._primary_deks[self._active_primary_version]

    def persist_rotation_metadata(self, metadata: dict[str, Any]) -> None:
        if self._rotation_metadata is not None:
            old_seq = self._rotation_metadata.get("sequence_no")
            new_seq = metadata.get("sequence_no")
            if type(old_seq) is int and type(new_seq) is int and new_seq < old_seq:
                raise KeyProviderError(
                    f"Cannot regress provider metadata sequence_no ({new_seq} < {old_seq}).",
                    error_code="PROVIDER_METADATA_STALE_SEQUENCE",
                )
        self._rotation_metadata = dict(metadata)
        self._save_provider_state_to_disk()

    def load_rotation_metadata(self) -> dict[str, Any] | None:
        if self._metadata_state_dir is not None:
            self._load_provider_state_from_disk()
        return dict(self._rotation_metadata) if self._rotation_metadata is not None else None

    def recover_key_state(self) -> tuple[int, int | None]:
        return self._active_primary_version, self._staged_primary_version

    def get_primary_dek_version(self) -> int:
        return self._active_primary_version

    def _assert_not_equal_to_backup_keys(self, candidate: SecretBytes) -> None:
        raw = candidate.get_secret_value()
        for bver, bkey in self._backup_keys.items():
            if hmac.compare_digest(raw, bkey.get_secret_value()):
                raise KeyProviderError(
                    f"Primary DEK cannot equal backup_master_key v{bver}.",
                    error_code="KEY_SEPARATION_VIOLATION",
                )

    def stage_primary_dek(self, new_dek: SecretBytes | bytes, *, target_version: int) -> None:
        if target_version <= self._active_primary_version:
            raise KeyProviderError(
                "target_version must be strictly greater than active primary version.",
                error_code="INVALID_KEY_VERSION",
            )
        validated = _validate_32byte_secret(new_dek, "staged_primary_dek")
        self._assert_not_equal_to_backup_keys(validated)
        if hmac.compare_digest(
            validated.get_secret_value(), self.get_primary_dek().get_secret_value()
        ):
            raise KeyProviderError(
                "New staged primary DEK must differ from active primary DEK.",
                error_code="KEY_REUSE_FORBIDDEN",
            )
        self._primary_deks[target_version] = validated
        self._staged_primary_version = target_version
        self._save_provider_state_to_disk()

    def get_staged_primary_dek(
        self, target_version: int | None = None
    ) -> tuple[int, SecretBytes] | None:
        ver = self._staged_primary_version if target_version is None else target_version
        if ver is None or ver not in self._primary_deks or ver == self._active_primary_version:
            return None
        return ver, self._primary_deks[ver]

    def get_primary_dek_by_version(self, key_version: int) -> SecretBytes:
        if key_version not in self._primary_deks:
            raise KeyProviderError(
                f"Primary DEK version {key_version} is not available.",
                error_code="UNKNOWN_PRIMARY_KEY_VERSION",
            )
        return self._primary_deks[key_version]

    def promote_staged_dek(self, target_version: int) -> None:
        if (
            target_version != self._staged_primary_version
            or target_version not in self._primary_deks
        ):
            raise KeyProviderError(
                f"Primary DEK version {target_version} is not staged for promotion.",
                error_code="STAGED_KEY_MISSING",
            )
        if self._rotation_metadata is None or self._rotation_metadata.get("state") not in (
            "AUDIT_AND_STATE_COMMITTED",
            "ROTATION_VERIFIED_AWAITING_RETIRE",
        ):
            raise KeyProviderError(
                "Cannot promote staged DEK before AUDIT_AND_STATE_COMMITTED.",
                error_code="PREMATURE_KEY_PROMOTION_BLOCKED",
            )
        self._active_primary_version = target_version
        self._staged_primary_version = None
        self._save_provider_state_to_disk()

    def retire_old_dek(
        self, old_version: int, *, authorization: DekRetirementAuthorization
    ) -> None:
        if not isinstance(authorization, DekRetirementAuthorization):
            raise KeyProviderError(
                "Old DEK retirement requires DekRetirementAuthorization.",
                error_code="PREMATURE_KEY_RETIREMENT_BLOCKED",
            )
        if old_version == self._active_primary_version:
            raise KeyProviderError(
                "Cannot retire the currently active primary DEK.",
                error_code="CANNOT_RETIRE_ACTIVE_KEY",
            )
        if (
            authorization.old_key_version != old_version
            or authorization.new_key_version != self._active_primary_version
        ):
            raise KeyProviderError(
                "Retirement authorization key versions do not match provider state.",
                error_code="KEY_RETIREMENT_UNAUTHORIZED",
            )
        meta = self._rotation_metadata
        if (
            meta is None
            or meta.get("state") != "ROTATION_VERIFIED_AWAITING_RETIRE"
            or meta.get("rotation_id") != authorization.rotation_id
            or meta.get("old_key_version") != old_version
            or meta.get("new_key_version") != authorization.new_key_version
            or meta.get("sequence_no") != authorization.sequence_no
        ):
            raise KeyProviderError(
                "Old DEK cannot be retired before ROTATION_VERIFIED_AWAITING_RETIRE.",
                error_code="PREMATURE_KEY_RETIREMENT_BLOCKED",
            )
        replay_key = f"{authorization.rotation_id}:{authorization.sequence_no}:{old_version}"
        if replay_key in self._consumed_retirements:
            raise KeyProviderError(
                "Retirement authorization has already been consumed (replay rejected).",
                error_code="KEY_RETIREMENT_REPLAY_REJECTED",
            )
        if old_version not in self._primary_deks:
            raise KeyProviderError(
                f"Old DEK v{old_version} is not present for authorized retirement.",
                error_code="UNKNOWN_PRIMARY_KEY_VERSION",
            )
        expected = build_retirement_authorization(
            rotation_id=authorization.rotation_id,
            old_key_version=authorization.old_key_version,
            new_key_version=authorization.new_key_version,
            sequence_no=authorization.sequence_no,
            old_dek=self._primary_deks[old_version],
            new_dek=self.get_primary_dek(),
        )
        if not hmac.compare_digest(authorization.proof_hmac_sha256, expected.proof_hmac_sha256):
            raise KeyProviderError(
                "Retirement authorization cryptographic proof mismatch.",
                error_code="KEY_RETIREMENT_UNAUTHORIZED",
            )
        self._consumed_retirements.add(replay_key)
        self._primary_deks.pop(old_version, None)
        self._save_provider_state_to_disk()

    def discard_staged_dek(self, target_version: int) -> None:
        if target_version == self._active_primary_version:
            raise KeyProviderError(
                "Cannot discard the active primary DEK.",
                error_code="CANNOT_DISCARD_ACTIVE_KEY",
            )
        if target_version != self._staged_primary_version:
            raise KeyProviderError(
                "Can only discard the currently staged unpromoted primary DEK.",
                error_code="STAGED_KEY_MISSING",
            )
        self._primary_deks.pop(target_version, None)
        self._staged_primary_version = None
        self._save_provider_state_to_disk()

    def get_backup_master_key(self, key_version: int | None = None) -> tuple[int, SecretBytes]:
        target_version = (
            self._active_backup_key_version if key_version is None else key_version
        )
        if target_version not in self._backup_keys:
            raise KeyProviderError(
                f"Backup key_version={target_version} is unavailable.",
                error_code="UNKNOWN_BACKUP_KEY_VERSION",
            )
        return target_version, self._backup_keys[target_version]


def hkdf_sha256_extract(salt: bytes, ikm: bytes) -> bytes:
    """RFC 5869 HKDF-Extract with SHA-256."""
    actual_salt = salt if salt else b"\x00" * hashlib.sha256().digest_size
    return hmac.new(actual_salt, ikm, hashlib.sha256).digest()


def hkdf_sha256_expand(prk: bytes, info: bytes, length: int = KEY_BYTES) -> bytes:
    """RFC 5869 HKDF-Expand with SHA-256."""
    hash_len = hashlib.sha256().digest_size
    if length <= 0 or length > 255 * hash_len:
        raise ValueError("Invalid HKDF output length")
    blocks = math.ceil(length / hash_len)
    okm = bytearray()
    prev = b""
    for counter in range(1, blocks + 1):
        prev = hmac.new(prk, prev + info + bytes([counter]), hashlib.sha256).digest()
        okm.extend(prev)
    return bytes(okm[:length])


def derive_backup_keys(
    *,
    backup_master_key: SecretBytes | bytes,
    kdf_salt: bytes,
    key_version: int,
    backup_id: str,
) -> DerivedBackupKeys:
    """Derive distinct SQLCipher DB encryption and metadata HMAC keys via Argon2id + HKDF-SHA256."""
    if len(kdf_salt) != KDF_SALT_BYTES:
        raise KeyProviderError(
            f"kdf_salt must be exactly {KDF_SALT_BYTES} bytes.",
            error_code="INVALID_KDF_SALT",
        )
    if key_version < 1:
        raise KeyProviderError("key_version must be >= 1.", error_code="INVALID_KEY_VERSION")
    if not backup_id or any(ch in backup_id for ch in ("/", "\\", "\x00")):
        raise KeyProviderError("backup_id must be a safe non-empty identifier.")

    secret_bytes = (
        backup_master_key.get_secret_value()
        if isinstance(backup_master_key, SecretBytes)
        else backup_master_key
    )
    if not secret_bytes:
        raise KeyProviderError("backup_master_key must be non-empty.")

    argon2_ikm = argon2_low_level.hash_secret_raw(
        secret=secret_bytes,
        salt=kdf_salt,
        time_cost=ARGON2_TIME_COST,
        memory_cost=ARGON2_MEMORY_COST_KIB,
        parallelism=ARGON2_PARALLELISM,
        hash_len=ARGON2_HASH_LEN,
        type=argon2_low_level.Type.ID,
        version=ARGON2_VERSION,
    )
    prk = hkdf_sha256_extract(salt=kdf_salt, ikm=argon2_ikm)
    db_info = f"homeguard-ai:v{key_version}:backup-sqlcipher-dek:{backup_id}".encode("ascii")
    hmac_info = f"homeguard-ai:v{key_version}:backup-meta-hmac:{backup_id}".encode("ascii")

    backup_db_key = hkdf_sha256_expand(prk, db_info, KEY_BYTES)
    backup_meta_hmac_key = hkdf_sha256_expand(prk, hmac_info, KEY_BYTES)
    if hmac.compare_digest(backup_db_key, backup_meta_hmac_key):
        raise KeyProviderError(
            "Derived backup DB key and metadata HMAC key failed domain separation.",
            error_code="KDF_SEPARATION_ERROR",
        )

    return DerivedBackupKeys(
        key_version=key_version,
        backup_id=backup_id,
        kdf_salt=kdf_salt,
        backup_db_key=SecretBytes(backup_db_key),
        backup_meta_hmac_key=SecretBytes(backup_meta_hmac_key),
    )


def compute_hmac_sha256_hex(key: SecretBytes | bytes, payload: bytes) -> str:
    """Compute lowercase hex HMAC-SHA256."""
    raw = key.get_secret_value() if isinstance(key, SecretBytes) else key
    return hmac.new(raw, payload, hashlib.sha256).hexdigest()


def verify_hmac_sha256_hex(key: SecretBytes | bytes, payload: bytes, expected_hex: str) -> bool:
    """Constant-time verification of lowercase hex HMAC-SHA256."""
    computed = compute_hmac_sha256_hex(key, payload)
    return hmac.compare_digest(computed, expected_hex)


def derive_rotation_journal_key(
    *,
    backup_master_key: SecretBytes | bytes,
    backup_key_version: int,
    rotation_id: str,
) -> SecretBytes:
    """Derive domain-separated HMAC key for DEK rotation journal authentication."""
    secret_bytes = (
        backup_master_key.get_secret_value()
        if isinstance(backup_master_key, SecretBytes)
        else backup_master_key
    )
    if not secret_bytes:
        raise KeyProviderError("backup_master_key must be non-empty.")
    if backup_key_version < 1 or not rotation_id.strip():
        raise KeyProviderError("Invalid backup_key_version or rotation_id for journal HMAC.")
    prk = hkdf_sha256_extract(
        salt=b"homeguard-ai:dek-rotation-journal-salt:v1",
        ikm=secret_bytes,
    )
    info = f"homeguard-ai:v{backup_key_version}:dek-rotation-journal-hmac:{rotation_id}".encode(
        "ascii"
    )
    return SecretBytes(hkdf_sha256_expand(prk, info, KEY_BYTES))


def derive_restore_marker_key(
    *,
    backup_master_key: SecretBytes | bytes,
    backup_key_version: int,
    db_name: str,
) -> SecretBytes:
    """Derive domain-separated HMAC key for destination restore activation marker."""
    secret_bytes = (
        backup_master_key.get_secret_value()
        if isinstance(backup_master_key, SecretBytes)
        else backup_master_key
    )
    if not secret_bytes:
        raise KeyProviderError("backup_master_key must be non-empty.")
    if backup_key_version < 1 or not db_name.strip():
        raise KeyProviderError("Invalid backup_key_version or db_name for restore marker HMAC.")
    prk = hkdf_sha256_extract(
        salt=b"homeguard-ai:restore-marker-salt:v1",
        ikm=secret_bytes,
    )
    info = f"homeguard-ai:v{backup_key_version}:restore-marker-hmac:{db_name}".encode("ascii")
    return SecretBytes(hkdf_sha256_expand(prk, info, KEY_BYTES))


def build_retirement_authorization(
    *,
    rotation_id: str,
    old_key_version: int,
    new_key_version: int,
    sequence_no: int,
    old_dek: SecretBytes | bytes,
    new_dek: SecretBytes | bytes,
) -> DekRetirementAuthorization:
    """Build cryptographic proof binding rotation metadata with verified old & new DEKs."""
    old_raw = old_dek.get_secret_value() if isinstance(old_dek, SecretBytes) else old_dek
    new_raw = new_dek.get_secret_value() if isinstance(new_dek, SecretBytes) else new_dek
    msg = (
        f"homeguard-retire:{rotation_id}:{old_key_version}:{new_key_version}:{sequence_no}"
    ).encode("ascii")
    inner = hmac.new(old_raw, msg, hashlib.sha256).digest()
    proof = hmac.new(new_raw, inner, hashlib.sha256).hexdigest()
    return DekRetirementAuthorization(
        rotation_id=rotation_id,
        old_key_version=old_key_version,
        new_key_version=new_key_version,
        sequence_no=sequence_no,
        proof_hmac_sha256=proof,
    )


def create_persistent_dev_key_provider(
    *,
    environment: EnvironmentMode,
    state_dir: Path,
) -> DevLocalKeyProvider:
    """Create or load persistent 0600 dev keyfiles for DEVELOPMENT/TEST restarts."""
    if environment == EnvironmentMode.LOCAL_APPLIANCE:
        raise KeyProviderError(
            "DevLocalKeyProvider is prohibited in LOCAL_APPLIANCE production mode.",
            error_code="DEV_KEY_PROVIDER_PROHIBITED",
        )
    dir_fd = open_validated_directory_fd(
        state_dir,
        environment=environment,
        create_leaf=True,
    )
    os.close(dir_fd)

    primary_path = state_dir / ".dev_primary.key"
    backup_path = state_dir / ".dev_backup.key"
    if primary_path.exists() and backup_path.exists():
        return DevLocalKeyProvider(
            environment=environment,
            primary_dek_file=primary_path,
            backup_key_file=backup_path,
            metadata_state_dir=state_dir,
        )

    if not primary_path.exists():
        primary_bytes = os.urandom(KEY_BYTES)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(primary_path, flags, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, (primary_bytes.hex() + "\n").encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)
    else:
        primary_bytes = _read_protected_hex_keyfile(primary_path, "primary_dek").get_secret_value()

    if not backup_path.exists():
        backup_bytes = os.urandom(KEY_BYTES)
        while hmac.compare_digest(primary_bytes, backup_bytes):
            backup_bytes = os.urandom(KEY_BYTES)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(backup_path, flags, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, (backup_bytes.hex() + "\n").encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)

    return DevLocalKeyProvider(
        environment=environment,
        primary_dek_file=primary_path,
        backup_key_file=backup_path,
        metadata_state_dir=state_dir,
    )
