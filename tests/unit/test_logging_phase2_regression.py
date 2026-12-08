"""Phase 2 §7.3 logging security regression tests across all 16 leak vectors."""

from __future__ import annotations

import array
import base64
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, SecretBytes, SecretStr

from homeguard.config.logging import (
    INVALID_DIAGNOSTIC_EVENT,
    configure_logging,
    log_diagnostic,
)
from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.backup import BackupService
from homeguard.persistence.connection import PrimaryWriterCoordinator, open_encrypted_connection
from homeguard.persistence.keys import DevLocalKeyProvider
from homeguard.persistence.migrations import apply_migrations
from homeguard.persistence.privacy import (
    apply_privacy_policy_consent,
    revoke_or_downgrade_privacy_consent,
)
from homeguard.persistence.rotation import DekRotationManager

_DEK_SENTINEL = "x'00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff'"
_PASS_SENTINEL = "SENTINEL_PARENT_PASSWORD_9911"
_TOTP_SENTINEL = "SENTINEL_TOTP_BASE32_SECRET_ZZ"
_TRANSCRIPT_SENTINEL = "SENTINEL_CHILD_TRANSCRIPT_PHRASE_HOME"
_PCM_BYTES_SENTINEL = b"\x01\x02\x03\x04\x05\x06\x07\x08" * 32
_PCM_B64_SENTINEL = base64.b64encode(_PCM_BYTES_SENTINEL).decode("ascii")
_JWT_SENTINEL = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJzZW50aW5lbCJ9.c2lnbmF0dXJl"
_PRAGMA_SENTINEL = f'PRAGMA key = "{_DEK_SENTINEL}";'


@dataclass(slots=True)
class _SecretDataclass:
    step_id: str
    dek: str
    child_utterance: str
    pcm: bytearray


class _ArbitraryObject:
    def __init__(self) -> None:
        self.password = _PASS_SENTINEL
        self.totp_secret = _TOTP_SENTINEL
        self.transcript = _TRANSCRIPT_SENTINEL

    def __repr__(self) -> str:
        return f"_ArbitraryObject(password={_PASS_SENTINEL!r}, totp={_TOTP_SENTINEL!r})"


class _SecretPydanticModel(BaseModel):
    step_id: str
    api_key: SecretStr
    raw_audio: SecretBytes
    transcript: str


def _assert_no_sentinels(text: str) -> None:
    for marker in (
        _DEK_SENTINEL,
        "00112233445566778899aabbccddeeff",
        _PASS_SENTINEL,
        _TOTP_SENTINEL,
        _TRANSCRIPT_SENTINEL,
        _PCM_B64_SENTINEL,
        _JWT_SENTINEL,
        _PRAGMA_SENTINEL,
    ):
        assert marker not in text


def test_logging_phase2_all_sixteen_secret_leak_vectors(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """§7.3: verify zero leakage of keys, secrets, transcripts, or PCM across all 16 vectors."""
    configure_logging("DEBUG")
    capsys.readouterr()

    hg_logger = logging.getLogger("homeguard")
    third_party_logger = logging.getLogger("httpx.transport")
    uvicorn_logger = logging.getLogger("uvicorn.error")

    # Vector 1: Deeply nested dicts
    hg_logger.info(
        "http_request",
        extra={
            "nested": {
                "l1": {
                    "l2": {
                        "l3": {
                            "dek": _DEK_SENTINEL,
                            "backup_key": _DEK_SENTINEL,
                            "transcript": _TRANSCRIPT_SENTINEL,
                        }
                    }
                }
            }
        },
    )

    # Vector 2: Arbitrary object repr + attributes
    hg_logger.info("step_evaluated", extra={"obj": _ArbitraryObject()})

    # Vector 3: Dataclass instance with sensitive fields + bytearray
    hg_logger.info(
        "speech_turn_processed",
        extra={
            "payload": _SecretDataclass(
                step_id="step-1",
                dek=_DEK_SENTINEL,
                child_utterance=_TRANSCRIPT_SENTINEL,
                pcm=bytearray(_PCM_BYTES_SENTINEL),
            )
        },
    )

    # Vector 4: Pydantic model with SecretStr / SecretBytes
    hg_logger.info(
        "config_loaded",
        extra={
            "model": _SecretPydanticModel(
                step_id="step-2",
                api_key=SecretStr(_PASS_SENTINEL),
                raw_audio=SecretBytes(_PCM_BYTES_SENTINEL),
                transcript=_TRANSCRIPT_SENTINEL,
            )
        },
    )

    # Vector 5 & 6: Exception chains + multi-frame formatted tracebacks
    def _inner_crash(dek: str, password: str) -> None:
        raise ValueError(f"password={password} {_PRAGMA_SENTINEL}")

    def _outer_crash(secret_arg: str) -> None:
        try:
            _inner_crash(_DEK_SENTINEL, secret_arg)
        except ValueError as inner_exc:
            raise RuntimeError(
                f"bearer {_JWT_SENTINEL} transcript={_TRANSCRIPT_SENTINEL}"
            ) from inner_exc

    try:
        _outer_crash(_PASS_SENTINEL)
    except RuntimeError:
        hg_logger.exception("unhandled_error")

    # Vector 7: Positional %s formatting
    hg_logger.info(
        "http_request",
        extra={"detail": "auth"},
    )
    hg_logger.warning("Failed password=%s totp=%s", _PASS_SENTINEL, _TOTP_SENTINEL)

    # Vector 8: Named %(key)s mapping formatting
    hg_logger.warning(
        "Failed dek=%(dek)s transcript=%(transcript)s",
        {"dek": _DEK_SENTINEL, "transcript": _TRANSCRIPT_SENTINEL},
    )

    # Vector 9 & 10: Preformatted message & f-strings containing PRAGMA/Bearer/JWT/base64
    hg_logger.error(f"DB error: {_PRAGMA_SENTINEL} Authorization: Bearer {_JWT_SENTINEL}")
    hg_logger.error(f"Audio dump base64={_PCM_B64_SENTINEL}")

    # Vector 11: Raw bytes and bytearray
    hg_logger.warning("pcm=%s", _PCM_BYTES_SENTINEL)
    hg_logger.warning("audio=%s", bytearray(_PCM_BYTES_SENTINEL))

    # Vector 12: memoryview and array.array (numpy/buffer-protocol audio analogs)
    hg_logger.warning("pcm=%s", memoryview(_PCM_BYTES_SENTINEL))
    hg_logger.warning("samples=%s", array.array("h", [1024, -1024, 2048, -2048]))

    # Vector 13: Base64 payload under sensitive key & long raw base64
    hg_logger.info(
        "speech_turn_processed",
        extra={"raw_audio": _PCM_B64_SENTINEL, "body": _PCM_B64_SENTINEL},
    )

    # Vector 14: Third-party & uvicorn propagated loggers
    third_party_logger.warning("Upstream header Authorization: Bearer %s", _JWT_SENTINEL)
    uvicorn_logger.error("Request secret=%s", _PASS_SENTINEL)

    # Vector 15: Extra handler attached AFTER configure_logging() receives sanitized records
    late_buf = StringIO()
    late_handler = logging.StreamHandler(late_buf)
    hg_logger.addHandler(late_handler)
    try:
        hg_logger.warning(
            "Late check password=%s transcript=%s", _PASS_SENTINEL, _TRANSCRIPT_SENTINEL
        )
    finally:
        hg_logger.removeHandler(late_handler)

    # Vector 16: Strict allowlist enforcement rejects arbitrary free-form keys
    log_diagnostic(
        hg_logger,
        logging.INFO,
        "arbitrary_event_not_in_catalog",
        fields={"transcript": _TRANSCRIPT_SENTINEL, "step_id": "ok-step"},
    )

    err_out = capsys.readouterr().err
    _assert_no_sentinels(err_out)
    _assert_no_sentinels(late_buf.getvalue())
    assert INVALID_DIAGNOSTIC_EVENT in err_out
    # Ensure every stderr output line parses cleanly as valid JSON
    for line in err_out.splitlines():
        if line.strip():
            parsed: dict[str, Any] = json.loads(line)
            assert "message" in parsed


def test_logging_zero_leakage_across_persistence_lifecycle(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """§7.3: verify zero key/transcript leaks across backup, rotation, and privacy revocation."""
    configure_logging("INFO")
    capsys.readouterr()

    dek_v1 = bytes.fromhex("aa" * 32)
    dek_v2 = bytes.fromhex("bb" * 32)
    bak_master = bytes.fromhex("cc" * 32)
    provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        primary_dek=dek_v1,
        backup_master_key=bak_master,
    )
    db_path = tmp_path / "primary.db"
    coord = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        apply_migrations(conn)
        now = datetime.now(tz=UTC)
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            "INSERT INTO PARENT_ACCOUNTS "
            "(id, username, argon2_hash, totp_secret_enc, role, active, created_at_utc) VALUES "
            "('admin-1', 'p1', 'argon', NULL, 'ADMIN_PARENT', 1, ?);",
            (now.isoformat(),),
        )
        conn.execute("INSERT INTO CHILDREN VALUES ('c1', 'Kid', 7, 1.0, 1);")
        conn.execute(
            "INSERT INTO ROUTINES VALUES "
            "('r1', 'c1', 'Morning', 31, '07:00', '08:00', '20:00', 1);"
        )
        conn.execute(
            "INSERT INTO SESSIONS VALUES "
            "('s1', 'c1', 'r1', NULL, 'CHILD_SELF_CONFIRMED', 'SESSION_ACTIVE', "
            "NULL, NULL, ?, NULL);",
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
            approved_at_utc=now,
            writer_lock=coord,
        )
        conn.execute("BEGIN IMMEDIATE;")
        conn.execute(
            "INSERT INTO SESSION_EVENTS VALUES "
            "('e1', 's1', 'i1', 'CHILD_UTTERANCE', 'CHILD', '{}', ?, ?, ?);",
            (_TRANSCRIPT_SENTINEL, now.isoformat(), (now + timedelta(days=2)).isoformat()),
        )
        conn.execute("COMMIT;")
        revoke_or_downgrade_privacy_consent(
            conn,
            approved_by_parent_id="admin-1",
            writer_lock=coord,
        )
    finally:
        conn.close()

    svc = BackupService(
        environment=EnvironmentMode.TEST,
        db_path=db_path,
        local_staging_dir=tmp_path / "staging",
        backup_dir=tmp_path / "backups",
        key_provider=provider,
        writer_coordinator=coord,
    )
    art = svc.create_backup(usage_ratio_provider=lambda _fd: 0.50)
    svc.restore_backup(art.backup_id, target_db_path=db_path)

    mgr = DekRotationManager(
        db_path=db_path,
        state_dir=tmp_path / "state",
        environment=EnvironmentMode.TEST,
        key_provider=provider,
        writer_coordinator=coord,
    )
    mgr.rotate_primary_dek(dek_v2, actor_id="admin-1")

    err_out = capsys.readouterr().err
    for secret in (dek_v1.hex(), dek_v2.hex(), bak_master.hex(), _TRANSCRIPT_SENTINEL):
        assert secret not in err_out


def test_logging_section_e_unpadded_base64_pragma_comments_key_kv_and_hash_preservation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Section E: catch unpadded mult-3 base64, PRAGMA comments, Key=<hex>; keep hashes."""
    configure_logging("DEBUG")
    capsys.readouterr()

    hg_logger = logging.getLogger("homeguard")
    raw_hex_secret = "aabbccddeeff00112233445566778899" * 2
    # Multiples of 3 bytes produce unpadded Base64 (no trailing '=')
    b64_96 = base64.b64encode(b"\x01\x02\x03" * 32).decode("ascii")
    b64_960 = base64.b64encode(bytes(range(256)) * 3 + b"\x11\x22\x33" * 64).decode("ascii")
    assert not b64_96.endswith("=")
    assert not b64_960.endswith("=")

    safe_sha256 = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"
    safe_backup_id = "hg-20261204T120000Z-abcdef123456"

    # 1. Unpadded Base64 audio payloads (both prefixed & standalone high-entropy)
    hg_logger.warning("audio chunk=%s", b64_96)
    hg_logger.warning(f"standalone dump {b64_960}")

    # 2. PRAGMA key/rekey with comments, schema qualifiers, & multiline breaks
    hg_logger.error('PRAGMA /* inline comment */ key = "supersecret-passphrase"')
    hg_logger.error("PRAGMA\n-- line comment\n  main.rekey = \"x'%s'\"", raw_hex_secret)
    hg_logger.error("pragma REKEY='quoted-multiline-secret'")

    # 3. Generic Key=<hex> and structured {"key": ...} redaction
    hg_logger.error(f"Key={raw_hex_secret}")
    hg_logger.info("config_loaded", extra={"key": raw_hex_secret})

    # 4. Safe SHA-256 hashes & key_version / backup_id MUST NOT be over-redacted
    log_diagnostic(
        hg_logger,
        logging.INFO,
        "db_backup_verified",
        fields={"backup_id": safe_backup_id, "key_version": 2, "outcome": "succeeded"},
    )
    hg_logger.info(
        "digest ok payload_sha256=%s",
        safe_sha256,
        extra={
            "old_key_fp_sha256": safe_sha256,
            "transition_idempotency_key": "idem-safe-123",
            "key_version": 2,
        },
    )

    err_out = capsys.readouterr().err
    assert b64_96 not in err_out
    assert b64_960 not in err_out
    assert "supersecret-passphrase" not in err_out
    assert "quoted-multiline-secret" not in err_out
    assert raw_hex_secret not in err_out

    assert safe_sha256 in err_out
    assert safe_backup_id in err_out
    assert '"old_key_fp_sha256": "' + safe_sha256 + '"' in err_out
    assert '"transition_idempotency_key": "idem-safe-123"' in err_out
