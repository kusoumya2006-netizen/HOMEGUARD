"""Canonical backup metadata generation, strict parsing, & HMAC authentication (v1)."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeguard.persistence.errors import BackupMetadataError
from homeguard.persistence.keys import (
    ARGON2_HASH_LEN,
    ARGON2_MEMORY_COST_KIB,
    ARGON2_PARALLELISM,
    ARGON2_TIME_COST,
    ARGON2_VERSION,
    KDF_SALT_BYTES,
    DerivedBackupKeys,
    KeyProvider,
    compute_hmac_sha256_hex,
    derive_backup_keys,
    verify_hmac_sha256_hex,
)

METADATA_VERSION = 1
KDF_ALGORITHM = "argon2id"
HKDF_ALGORITHM = "hkdf-sha256"

CANONICAL_KDF_PARAMS: dict[str, int] = {
    "time_cost": ARGON2_TIME_COST,
    "memory_cost_kib": ARGON2_MEMORY_COST_KIB,
    "parallelism": ARGON2_PARALLELISM,
    "version": ARGON2_VERSION,
    "hash_len": ARGON2_HASH_LEN,
}

EXPECTED_AUTH_KEYS: frozenset[str] = frozenset(
    {
        "metadata_version",
        "key_version",
        "backup_id",
        "created_at_utc",
        "kdf_algorithm",
        "kdf_params",
        "kdf_salt_b64",
        "hkdf_algorithm",
        "sqlcipher_version",
        "schema_version",
        "payload_filename",
        "payload_sha256",
        "payload_size_bytes",
    }
)
EXPECTED_ALL_KEYS: frozenset[str] = EXPECTED_AUTH_KEYS | frozenset({"meta_hmac_sha256"})
FORBIDDEN_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "backup_master_key",
        "backup_db_key",
        "backup_meta_hmac_key",
        "dek",
        "primary_dek",
        "key",
        "passphrase",
        "secret",
    }
)
_HEX_LOWER_CHARS: frozenset[str] = frozenset("0123456789abcdef")


@dataclass(frozen=True, slots=True)
class BackupMetadata:
    """Canonical metadata_version=1 record protecting an encrypted backup payload."""

    metadata_version: int
    key_version: int
    backup_id: str
    created_at_utc: str
    kdf_algorithm: str
    kdf_params: dict[str, int]
    kdf_salt_b64: str
    hkdf_algorithm: str
    sqlcipher_version: str
    schema_version: int
    payload_filename: str
    payload_sha256: str
    payload_size_bytes: int
    meta_hmac_sha256: str

    def to_auth_dict(self) -> dict[str, Any]:
        """Return exact authenticated payload dictionary (excluding meta_hmac_sha256)."""
        return {
            "metadata_version": self.metadata_version,
            "key_version": self.key_version,
            "backup_id": self.backup_id,
            "created_at_utc": self.created_at_utc,
            "kdf_algorithm": self.kdf_algorithm,
            "kdf_params": dict(self.kdf_params),
            "kdf_salt_b64": self.kdf_salt_b64,
            "hkdf_algorithm": self.hkdf_algorithm,
            "sqlcipher_version": self.sqlcipher_version,
            "schema_version": self.schema_version,
            "payload_filename": self.payload_filename,
            "payload_sha256": self.payload_sha256,
            "payload_size_bytes": self.payload_size_bytes,
        }

    def to_full_dict(self) -> dict[str, Any]:
        """Return complete metadata dictionary including meta_hmac_sha256."""
        doc = self.to_auth_dict()
        doc["meta_hmac_sha256"] = self.meta_hmac_sha256
        return doc

    def kdf_salt_bytes(self) -> bytes:
        """Decode and return exact 16-byte KDF salt."""
        return base64.b64decode(self.kdf_salt_b64.encode("ascii"), validate=True)


def canonical_auth_bytes(auth_obj: dict[str, Any]) -> bytes:
    """Produce canonical compact ASCII JSON bytes authenticated by HMAC-SHA256."""
    return json.dumps(
        auth_obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise BackupMetadataError(
                f"Duplicate JSON key '{k}' rejected in backup metadata.",
                error_code="METADATA_DUPLICATE_KEY",
            )
        if k.lower() in FORBIDDEN_SECRET_KEYS:
            raise BackupMetadataError(
                f"Forbidden secret key '{k}' rejected in backup metadata.",
                error_code="METADATA_SECRET_FORBIDDEN",
            )
        obj[k] = v
    return obj


def _reject_nan_inf(token: str) -> Any:
    raise BackupMetadataError(
        f"Invalid JSON numeric constant '{token}' rejected in backup metadata.",
        error_code="METADATA_INVALID_CONSTANT",
    )


def _require_strict_int(value: Any, field: str, *, minimum: int = 1) -> int:
    if type(value) is not int or value < minimum:
        raise BackupMetadataError(
            f"Metadata field '{field}' must be an integer >= {minimum}.",
            error_code="METADATA_INVALID_FIELD",
        )
    return value


def _require_non_empty_str(value: Any, field: str) -> str:
    if type(value) is not str or not value.strip():
        raise BackupMetadataError(
            f"Metadata field '{field}' must be a non-empty string.",
            error_code="METADATA_INVALID_FIELD",
        )
    return value


def _require_hex64(value: Any, field: str) -> str:
    text = _require_non_empty_str(value, field)
    if len(text) != 64 or any(ch not in _HEX_LOWER_CHARS for ch in text):
        raise BackupMetadataError(
            f"Metadata field '{field}' must be a 64-char lowercase hex string.",
            error_code="METADATA_INVALID_HEX",
        )
    return text


def parse_metadata_strict(raw_bytes: bytes) -> BackupMetadata:
    """Strictly parse and validate serialized backup metadata before touching payload."""
    try:
        text = raw_bytes.decode("utf-8")
        parsed = json.loads(
            text,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_nan_inf,
        )
    except BackupMetadataError:
        raise
    except Exception as exc:
        raise BackupMetadataError(
            f"Malformed backup metadata JSON: {exc}",
            error_code="METADATA_JSON_ERROR",
        ) from exc

    if not isinstance(parsed, dict):
        raise BackupMetadataError("Backup metadata root must be a JSON object.")

    keys = frozenset(parsed.keys())
    if keys != EXPECTED_ALL_KEYS:
        missing = sorted(EXPECTED_ALL_KEYS - keys)
        extra = sorted(keys - EXPECTED_ALL_KEYS)
        raise BackupMetadataError(
            f"Backup metadata keys mismatch (missing={missing}, extra={extra}).",
            error_code="METADATA_KEYSET_MISMATCH",
        )

    metadata_version = _require_strict_int(parsed["metadata_version"], "metadata_version")
    if metadata_version != METADATA_VERSION:
        raise BackupMetadataError(
            f"Unsupported metadata_version={metadata_version} (expected {METADATA_VERSION}).",
            error_code="METADATA_UNSUPPORTED_VERSION",
        )

    key_version = _require_strict_int(parsed["key_version"], "key_version")
    backup_id = _require_non_empty_str(parsed["backup_id"], "backup_id")
    if any(ch in backup_id for ch in ("/", "\\", "\x00", "..")):
        raise BackupMetadataError("Unsafe characters in backup_id.")

    created_at_utc = _require_non_empty_str(parsed["created_at_utc"], "created_at_utc")
    try:
        parsed_dt = datetime.fromisoformat(created_at_utc.replace("Z", "+00:00"))
    except ValueError as exc:
        raise BackupMetadataError(
            "Invalid ISO-8601 created_at_utc in backup metadata.",
            error_code="METADATA_INVALID_TIMESTAMP",
        ) from exc
    if parsed_dt.tzinfo is None:
        raise BackupMetadataError(
            "created_at_utc in backup metadata must be timezone-aware.",
            error_code="METADATA_INVALID_TIMESTAMP",
        )

    kdf_algorithm = _require_non_empty_str(parsed["kdf_algorithm"], "kdf_algorithm")
    if kdf_algorithm != KDF_ALGORITHM:
        raise BackupMetadataError(
            f"Unsupported kdf_algorithm '{kdf_algorithm}'.",
            error_code="METADATA_UNSUPPORTED_KDF",
        )

    raw_kdf_params = parsed["kdf_params"]
    if not isinstance(raw_kdf_params, dict) or frozenset(raw_kdf_params.keys()) != frozenset(
        CANONICAL_KDF_PARAMS.keys()
    ):
        raise BackupMetadataError(
            "kdf_params key set invalid.",
            error_code="METADATA_INVALID_KDF_PARAMS",
        )
    validated_kdf_params: dict[str, int] = {}
    for pk, expected_val in CANONICAL_KDF_PARAMS.items():
        pv = _require_strict_int(raw_kdf_params[pk], f"kdf_params.{pk}")
        if pv != expected_val:
            raise BackupMetadataError(
                f"kdf_params.{pk}={pv} does not match expected {expected_val}.",
                error_code="METADATA_INVALID_KDF_PARAMS",
            )
        validated_kdf_params[pk] = pv

    kdf_salt_b64 = _require_non_empty_str(parsed["kdf_salt_b64"], "kdf_salt_b64")
    try:
        decoded_salt = base64.b64decode(kdf_salt_b64.encode("ascii"), validate=True)
    except Exception as exc:
        raise BackupMetadataError(
            "Invalid base64 kdf_salt_b64.",
            error_code="METADATA_INVALID_SALT",
        ) from exc
    if len(decoded_salt) != KDF_SALT_BYTES:
        raise BackupMetadataError(
            f"kdf_salt_b64 must decode to {KDF_SALT_BYTES} bytes.",
            error_code="METADATA_INVALID_SALT",
        )

    hkdf_algorithm = _require_non_empty_str(parsed["hkdf_algorithm"], "hkdf_algorithm")
    if hkdf_algorithm != HKDF_ALGORITHM:
        raise BackupMetadataError(
            f"Unsupported hkdf_algorithm '{hkdf_algorithm}'.",
            error_code="METADATA_UNSUPPORTED_HKDF",
        )

    sqlcipher_version = _require_non_empty_str(parsed["sqlcipher_version"], "sqlcipher_version")
    schema_version = _require_strict_int(parsed["schema_version"], "schema_version")
    payload_filename = _require_non_empty_str(parsed["payload_filename"], "payload_filename")
    if payload_filename != f"{backup_id}.db.enc":
        raise BackupMetadataError(
            f"payload_filename '{payload_filename}' does not match backup_id '{backup_id}'.",
            error_code="METADATA_FILENAME_MISMATCH",
        )

    payload_sha256 = _require_hex64(parsed["payload_sha256"], "payload_sha256")
    payload_size_bytes = _require_strict_int(parsed["payload_size_bytes"], "payload_size_bytes")
    meta_hmac_sha256 = _require_hex64(parsed["meta_hmac_sha256"], "meta_hmac_sha256")

    return BackupMetadata(
        metadata_version=metadata_version,
        key_version=key_version,
        backup_id=backup_id,
        created_at_utc=created_at_utc,
        kdf_algorithm=kdf_algorithm,
        kdf_params=validated_kdf_params,
        kdf_salt_b64=kdf_salt_b64,
        hkdf_algorithm=hkdf_algorithm,
        sqlcipher_version=sqlcipher_version,
        schema_version=schema_version,
        payload_filename=payload_filename,
        payload_sha256=payload_sha256,
        payload_size_bytes=payload_size_bytes,
        meta_hmac_sha256=meta_hmac_sha256,
    )


def build_signed_metadata(
    *,
    derived_keys: DerivedBackupKeys,
    created_at_utc: str,
    sqlcipher_version: str,
    schema_version: int,
    payload_filename: str,
    payload_sha256: str,
    payload_size_bytes: int,
) -> tuple[BackupMetadata, bytes]:
    """Generate authenticated metadata JSON and verify it round-trips cleanly via strict parser."""
    salt_b64 = base64.b64encode(derived_keys.kdf_salt).decode("ascii")
    auth_obj: dict[str, Any] = {
        "metadata_version": METADATA_VERSION,
        "key_version": derived_keys.key_version,
        "backup_id": derived_keys.backup_id,
        "created_at_utc": created_at_utc,
        "kdf_algorithm": KDF_ALGORITHM,
        "kdf_params": dict(CANONICAL_KDF_PARAMS),
        "kdf_salt_b64": salt_b64,
        "hkdf_algorithm": HKDF_ALGORITHM,
        "sqlcipher_version": sqlcipher_version,
        "schema_version": schema_version,
        "payload_filename": payload_filename,
        "payload_sha256": payload_sha256,
        "payload_size_bytes": payload_size_bytes,
    }
    hmac_hex = compute_hmac_sha256_hex(
        derived_keys.backup_meta_hmac_key,
        canonical_auth_bytes(auth_obj),
    )
    full_obj = dict(auth_obj)
    full_obj["meta_hmac_sha256"] = hmac_hex
    serialized = (
        json.dumps(
            full_obj,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        + "\n"
    ).encode("ascii")
    validated = parse_metadata_strict(serialized)
    return validated, serialized


def verify_metadata_hmac(
    metadata: BackupMetadata,
    *,
    key_provider: KeyProvider,
) -> DerivedBackupKeys:
    """Authenticate parsed metadata using key-separated HMAC key before touching payload."""
    actual_ver, master_key = key_provider.get_backup_master_key(metadata.key_version)
    if actual_ver != metadata.key_version:
        raise BackupMetadataError(
            f"KeyProvider returned key_version={actual_ver}, expected {metadata.key_version}.",
            error_code="METADATA_KEY_VERSION_MISMATCH",
        )
    derived = derive_backup_keys(
        backup_master_key=master_key,
        kdf_salt=metadata.kdf_salt_bytes(),
        key_version=metadata.key_version,
        backup_id=metadata.backup_id,
    )
    canonical = canonical_auth_bytes(metadata.to_auth_dict())
    if not verify_hmac_sha256_hex(
        derived.backup_meta_hmac_key,
        canonical,
        metadata.meta_hmac_sha256,
    ):
        raise BackupMetadataError(
            f"Backup metadata HMAC authentication failed for '{metadata.backup_id}'.",
            error_code="METADATA_HMAC_INVALID",
        )
    return derived
