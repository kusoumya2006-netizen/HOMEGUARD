"""Unit tests for Phase 2 KeyProvider, Argon2id/HKDF key separation, & backup metadata."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest
from pydantic import SecretBytes

from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.backup_metadata import (
    METADATA_VERSION,
    build_signed_metadata,
    parse_metadata_strict,
    verify_metadata_hmac,
)
from homeguard.persistence.errors import BackupMetadataError, KeyProviderError
from homeguard.persistence.keys import DevLocalKeyProvider, derive_backup_keys


def test_dev_key_provider_rejected_in_local_appliance() -> None:
    """DevLocalKeyProvider must fail closed in LOCAL_APPLIANCE production mode."""
    with pytest.raises(KeyProviderError, match="LOCAL_APPLIANCE"):
        DevLocalKeyProvider(
            environment=EnvironmentMode.LOCAL_APPLIANCE,
            primary_dek=os.urandom(32),
            backup_master_key=os.urandom(32),
        )


def test_dev_key_provider_rejects_identical_dek_and_backup_key() -> None:
    """Host DEK and Backup Master Key must remain strictly separate."""
    shared = os.urandom(32)
    with pytest.raises(KeyProviderError, match="distinct"):
        DevLocalKeyProvider(
            environment=EnvironmentMode.TEST,
            primary_dek=shared,
            backup_master_key=shared,
        )


def test_dev_key_provider_keyfile_permissions_enforced(tmp_path: Path) -> None:
    """Keyfile loader requires 0600 regular file and rejects unsafe permissions/symlinks."""
    dek_file = tmp_path / "dek.hex"
    bak_file = tmp_path / "bak.hex"
    dek_file.write_text(os.urandom(32).hex(), encoding="ascii")
    bak_file.write_text(os.urandom(32).hex(), encoding="ascii")
    os.chmod(dek_file, 0o644)
    os.chmod(bak_file, 0o600)

    with pytest.raises(KeyProviderError, match="group or world"):
        DevLocalKeyProvider(
            environment=EnvironmentMode.TEST,
            primary_dek_file=dek_file,
            backup_key_file=bak_file,
        )

    os.chmod(dek_file, 0o600)
    link_file = tmp_path / "dek.link"
    os.symlink(dek_file, link_file)
    with pytest.raises(KeyProviderError, match="Unable to open"):
        DevLocalKeyProvider(
            environment=EnvironmentMode.TEST,
            primary_dek_file=link_file,
            backup_key_file=bak_file,
        )

    provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek_file=dek_file,
        backup_key_file=bak_file,
    )
    assert len(provider.get_primary_dek().get_secret_value()) == 32


def test_argon2id_hkdf_key_separation_and_determinism() -> None:
    """HKDF outputs for SQLCipher DB encryption and metadata HMAC are distinct and deterministic."""
    master = SecretBytes(b"M" * 32)
    salt = b"S" * 16
    k1 = derive_backup_keys(
        backup_master_key=master,
        kdf_salt=salt,
        key_version=1,
        backup_id="hg-20261204T000000Z-abc123",
    )
    k1_repeat = derive_backup_keys(
        backup_master_key=master,
        kdf_salt=salt,
        key_version=1,
        backup_id="hg-20261204T000000Z-abc123",
    )
    k2_other_id = derive_backup_keys(
        backup_master_key=master,
        kdf_salt=salt,
        key_version=1,
        backup_id="hg-20261204T000000Z-def456",
    )
    assert k1.backup_db_key.get_secret_value() == k1_repeat.backup_db_key.get_secret_value()
    assert (
        k1.backup_meta_hmac_key.get_secret_value()
        == k1_repeat.backup_meta_hmac_key.get_secret_value()
    )
    assert k1.backup_db_key.get_secret_value() != k1.backup_meta_hmac_key.get_secret_value()
    assert k1.backup_db_key.get_secret_value() != k2_other_id.backup_db_key.get_secret_value()
    assert (
        k1.backup_meta_hmac_key.get_secret_value()
        != k2_other_id.backup_meta_hmac_key.get_secret_value()
    )


def test_canonical_metadata_roundtrip_and_strict_rejection() -> None:
    """P2-BAK-META-01: canonical metadata_version=1 round-trips and rejects tampered fields."""
    provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=os.urandom(32),
        backup_master_key=os.urandom(32),
    )
    ver, master = provider.get_backup_master_key()
    backup_id = "hg-20261204T120000Z-test01"
    derived = derive_backup_keys(
        backup_master_key=master,
        kdf_salt=os.urandom(16),
        key_version=ver,
        backup_id=backup_id,
    )
    meta, serialized = build_signed_metadata(
        derived_keys=derived,
        created_at_utc="2026-12-04T12:00:00+00:00",
        sqlcipher_version="4.12.0 community",
        schema_version=1,
        payload_filename=f"{backup_id}.db.enc",
        payload_sha256="a" * 64,
        payload_size_bytes=4096,
    )
    assert meta.metadata_version == METADATA_VERSION
    parsed = parse_metadata_strict(serialized)
    assert parsed == meta
    authed = verify_metadata_hmac(parsed, key_provider=provider)
    assert authed.backup_db_key.get_secret_value() == derived.backup_db_key.get_secret_value()

    base_dict = meta.to_full_dict()

    # Bool masquerading as int or unsupported metadata_version rejected
    for bad_ver in (2, "1", True, 0):
        mutated = copy.deepcopy(base_dict)
        mutated["metadata_version"] = bad_ver
        with pytest.raises(BackupMetadataError):
            parse_metadata_strict(json.dumps(mutated).encode("utf-8"))

    # Duplicate keys rejected
    dup_json = (
        serialized.decode("ascii").rstrip().removesuffix("}")
        + ',"backup_id":"hg-other"}'
    ).encode("ascii")
    with pytest.raises(BackupMetadataError, match="Duplicate JSON key"):
        parse_metadata_strict(dup_json)

    # Extra/secret keys rejected
    extra = copy.deepcopy(base_dict)
    extra["extra_field"] = "bad"
    with pytest.raises(BackupMetadataError):
        parse_metadata_strict(json.dumps(extra).encode("utf-8"))

    secret_meta = copy.deepcopy(base_dict)
    secret_meta["backup_master_key"] = "deadbeef"
    with pytest.raises(BackupMetadataError, match="Forbidden secret key"):
        parse_metadata_strict(json.dumps(secret_meta).encode("utf-8"))

    # Modified authenticated fields fail HMAC verification before payload touch
    for field, bad_value in (
        ("payload_sha256", "b" * 64),
        ("schema_version", 99),
        ("sqlcipher_version", "4.0.0"),
        ("payload_size_bytes", 8192),
    ):
        tampered = copy.deepcopy(base_dict)
        tampered[field] = bad_value
        parsed_tampered = parse_metadata_strict(json.dumps(tampered).encode("utf-8"))
        with pytest.raises(BackupMetadataError, match="HMAC"):
            verify_metadata_hmac(parsed_tampered, key_provider=provider)
