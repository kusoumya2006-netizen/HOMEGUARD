"""Focused tests for guarded development-only parent password reset."""

from __future__ import annotations

import getpass
from pathlib import Path

import pytest
from scripts import init_parent_account

from homeguard.app import _resolve_cli_settings
from homeguard.config.settings import AppSettings, HomeguardSettings, PersistenceSettings
from homeguard.domain.enums import EnvironmentMode, Role, VerificationStatus
from homeguard.persistence import (
    AuthRepository,
    DemoTaskSpec,
    PersistenceError,
    PrimaryWriterCoordinator,
    SessionRepository,
    apply_migrations,
    create_persistent_dev_key_provider,
    open_encrypted_connection,
)
from homeguard.security import generate_totp_secret, hash_password, verify_password


def _seed_dev_db(tmp_path: Path) -> tuple[Path, Path, AuthRepository, SessionRepository]:
    data_dir = tmp_path / "dev_data"
    state_dir = data_dir / "state"
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    data_dir.chmod(0o700)
    state_dir.chmod(0o700)
    db_path = data_dir / "homeguard.db"

    provider = create_persistent_dev_key_provider(
        environment=EnvironmentMode.DEVELOPMENT,
        state_dir=state_dir,
    )
    writer = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        apply_migrations(conn)
    finally:
        conn.close()

    auth_repo = AuthRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=writer,
    )
    sess_repo = SessionRepository(
        db_path=db_path,
        key_provider=provider,
        writer_coordinator=writer,
    )
    return data_dir, db_path, auth_repo, sess_repo


def test_dev_password_reset_preserves_totp_role_id_and_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data_dir, _db_path, auth_repo, sess_repo = _seed_dev_db(tmp_path)

    totp_secret = generate_totp_secret()
    original = auth_repo.create_account(
        username="parent",
        argon2_hash=hash_password("OldPassword!2026"),
        role=Role.ADMIN_PARENT,
        totp_secret_enc=totp_secret,
        actor_id="dev-bootstrap",
        actor_role="SYSTEM",
    )
    other = auth_repo.create_account(
        username="nanny-helper",
        argon2_hash=hash_password("NannyPassword!2026"),
        role=Role.CAREGIVER,
    )
    sess_repo.ensure_demo_routine(
        [
            DemoTaskSpec(
                step_id="step-keep-1",
                step_order=1,
                title="Wash Hands",
                prompt_template="Wash hands",
                verification_mode=VerificationStatus.CHILD_REPORTED,
            )
        ]
    )
    prior_audit_id = auth_repo.append_audit_log(
        actor_id=original.id,
        actor_role=Role.ADMIN_PARENT,
        source_ip="127.0.0.1",
        action="ROUTINE_CUSTOM_ACTION",
        target_id="routine-demo-arrival",
        before_state={},
        after_state={"ok": True},
    )

    monkeypatch.setenv("HOMEGUARD_APP__ENVIRONMENT", "development")
    monkeypatch.setenv("HOMEGUARD_PERSISTENCE__DATA_DIR", str(data_dir))
    prompts = iter(["NewResetPass!2026", "NewResetPass!2026"])
    monkeypatch.setattr(getpass, "getpass", lambda _prompt="": next(prompts))

    rc = init_parent_account.main(["--username", "parent", "--reset-password"])
    assert rc == 0

    captured = capsys.readouterr()
    assert "NewResetPass!2026" not in captured.out
    assert "OldPassword!2026" not in captured.out
    assert "$argon2" not in captured.out
    assert totp_secret not in captured.out

    updated = auth_repo.get_account_by_username("parent")
    assert updated is not None
    assert updated.id == original.id
    assert updated.username == original.username
    assert updated.role == Role.ADMIN_PARENT
    assert updated.totp_secret_enc == totp_secret
    assert updated.active == original.active
    assert updated.created_at_utc == original.created_at_utc
    assert verify_password("OldPassword!2026", updated.argon2_hash) is False
    assert verify_password("NewResetPass!2026", updated.argon2_hash) is True

    # Other account, routine data, and prior audit trail remain intact.
    other_after = auth_repo.get_account_by_username("nanny-helper")
    assert other_after is not None
    assert other_after.id == other.id
    assert verify_password("NannyPassword!2026", other_after.argon2_hash) is True
    assert len(sess_repo.get_routine_steps("routine-demo-arrival")) == 1

    logs = auth_repo.list_audit_logs(limit=20)
    assert any(row.event_id == prior_audit_id for row in logs)
    reset_logs = [row for row in logs if row.action == "DEV_PASSWORD_RESET"]
    assert len(reset_logs) == 1
    assert reset_logs[0].target_id == original.id
    assert "NewResetPass!2026" not in reset_logs[0].after_state_json
    assert "$argon2" not in reset_logs[0].after_state_json


def test_dev_password_reset_rejects_mismatch_non_dev_and_missing_user(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir, _db_path, auth_repo, _sess_repo = _seed_dev_db(tmp_path)
    auth_repo.create_account(
        username="parent",
        argon2_hash=hash_password("OriginalPass!2026"),
        role=Role.ADMIN_PARENT,
    )

    monkeypatch.setenv("HOMEGUARD_PERSISTENCE__DATA_DIR", str(data_dir))

    # 1) LOCAL_APPLIANCE and TEST environments must refuse reset
    for disallowed_env in ("local_appliance", "test"):
        monkeypatch.setenv("HOMEGUARD_APP__ENVIRONMENT", disallowed_env)
        assert init_parent_account.main(["--username", "parent", "--reset-password"]) == 2

    # 2) Password confirmation mismatch leaves original password intact
    monkeypatch.setenv("HOMEGUARD_APP__ENVIRONMENT", "development")
    mismatch = iter(["NewPassAlpha99!", "DifferentBeta99!"])
    monkeypatch.setattr(getpass, "getpass", lambda _prompt="": next(mismatch))
    assert init_parent_account.main(["--username", "parent", "--reset-password"]) == 2

    # 3) Short password (<8 chars) leaves original password intact
    short_pw = iter(["short1", "short1"])
    monkeypatch.setattr(getpass, "getpass", lambda _prompt="": next(short_pw))
    assert init_parent_account.main(["--username", "parent", "--reset-password"]) == 2

    # 4) Unknown username fails safely
    unknown_pw = iter(["ValidNewPass99!", "ValidNewPass99!"])
    monkeypatch.setattr(getpass, "getpass", lambda _prompt="": next(unknown_pw))
    assert init_parent_account.main(["--username", "nobody", "--reset-password"]) == 1

    # Confirm original password still verifies cleanly
    parent_after = auth_repo.get_account_by_username("parent")
    assert parent_after is not None
    assert verify_password("OriginalPass!2026", parent_after.argon2_hash) is True

    # Repository direct error on nonexistent user
    with pytest.raises(PersistenceError) as exc_info:
        auth_repo.reset_dev_password(
            username="does-not-exist",
            new_argon2_hash=hash_password("ValidNewPass99!"),
        )
    assert exc_info.value.error_code == "ACCOUNT_NOT_FOUND"


def test_cli_settings_auto_attaches_existing_local_dev_data_in_development_only(
    tmp_path: Path,
) -> None:
    dev_dir = tmp_path / "local_dev_data"
    dev_dir.mkdir(parents=True)
    # No homeguard.db yet -> stays None
    base_dev = HomeguardSettings(app=AppSettings(environment=EnvironmentMode.DEVELOPMENT))
    assert _resolve_cli_settings(base_dev, base_dir=tmp_path).persistence.data_dir is None

    # Create existing homeguard.db -> resolves local_dev_data in DEVELOPMENT only
    (dev_dir / "homeguard.db").write_bytes(b"placeholder")
    resolved_dev = _resolve_cli_settings(base_dev, base_dir=tmp_path)
    assert resolved_dev.persistence.data_dir == dev_dir.resolve()

    # TEST and LOCAL_APPLIANCE never auto-attach
    for env_mode in (EnvironmentMode.TEST, EnvironmentMode.LOCAL_APPLIANCE):
        non_dev = HomeguardSettings(app=AppSettings(environment=env_mode))
        assert _resolve_cli_settings(non_dev, base_dir=tmp_path).persistence.data_dir is None

    # Explicit data_dir is preserved unchanged
    explicit = tmp_path / "custom_data"
    custom = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(data_dir=explicit),
    )
    assert _resolve_cli_settings(custom, base_dir=tmp_path).persistence.data_dir == explicit


def test_dev_disable_totp_preserves_password_account_and_refuses_non_dev(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data_dir, _db_path, auth_repo, sess_repo = _seed_dev_db(tmp_path)
    totp_secret = generate_totp_secret()
    pw_hash = hash_password("KeepThisPassword!2026")
    original = auth_repo.create_account(
        username="parent",
        argon2_hash=pw_hash,
        role=Role.ADMIN_PARENT,
        totp_secret_enc=totp_secret,
        actor_id="dev-bootstrap",
        actor_role="SYSTEM",
    )
    sess_repo.ensure_demo_routine(
        [
            DemoTaskSpec(
                step_id="step-keep-totp-1",
                step_order=1,
                title="Wash Hands",
                prompt_template="Wash hands",
                verification_mode=VerificationStatus.CHILD_REPORTED,
            )
        ]
    )
    prior_audit_id = auth_repo.append_audit_log(
        actor_id=original.id,
        actor_role=Role.ADMIN_PARENT,
        source_ip="127.0.0.1",
        action="ROUTINE_CUSTOM_ACTION",
        target_id="routine-demo-arrival",
        before_state={},
        after_state={"ok": True},
    )

    monkeypatch.setenv("HOMEGUARD_PERSISTENCE__DATA_DIR", str(data_dir))

    # Non-DEVELOPMENT environments must refuse --disable-totp cleanly
    for disallowed_env in ("local_appliance", "test"):
        monkeypatch.setenv("HOMEGUARD_APP__ENVIRONMENT", disallowed_env)
        assert init_parent_account.main(["--username", "parent", "--disable-totp"]) == 2
        unchanged = auth_repo.get_account_by_username("parent")
        assert unchanged is not None and unchanged.totp_secret_enc == totp_secret

    # Non-existent DB path must refuse without creating DB
    monkeypatch.setenv("HOMEGUARD_APP__ENVIRONMENT", "development")
    missing_dir = tmp_path / "missing_dev_dir"
    assert (
        init_parent_account.main(
            ["--username", "parent", "--disable-totp", "--data-dir", str(missing_dir)]
        )
        == 2
    )
    assert not missing_dir.exists()

    # Unknown username returns non-zero without side effects
    assert init_parent_account.main(["--username", "unknown-user", "--disable-totp"]) == 1

    # Authorized DEVELOPMENT recovery clears TOTP and preserves password hash & data
    rc = init_parent_account.main(["--username", "parent", "--disable-totp"])
    assert rc == 0
    captured = capsys.readouterr()
    assert totp_secret not in captured.out
    assert "$argon2" not in captured.out
    assert "KeepThisPassword!2026" not in captured.out

    updated = auth_repo.get_account_by_username("parent")
    assert updated is not None
    assert updated.id == original.id
    assert updated.username == original.username
    assert updated.role == original.role
    assert updated.active == original.active
    assert updated.created_at_utc == original.created_at_utc
    assert updated.totp_secret_enc is None
    assert updated.argon2_hash == pw_hash
    assert verify_password("KeepThisPassword!2026", updated.argon2_hash) is True
    assert len(sess_repo.get_routine_steps("routine-demo-arrival")) == 1

    logs = auth_repo.list_audit_logs(limit=20)
    assert any(row.event_id == prior_audit_id for row in logs)
    totp_disable_logs = [row for row in logs if row.action == "DEV_TOTP_DISABLED"]
    assert len(totp_disable_logs) == 1
    assert totp_disable_logs[0].target_id == original.id
    assert totp_secret not in totp_disable_logs[0].before_state_json
    assert totp_secret not in totp_disable_logs[0].after_state_json
