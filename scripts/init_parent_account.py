"""CLI script to provision a parent account or reset an existing dev parent password."""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from homeguard.config import load_settings
from homeguard.domain.enums import EnvironmentMode, Role
from homeguard.persistence import (
    AuthRepository,
    PersistenceError,
    PrimaryWriterCoordinator,
    apply_migrations,
    create_persistent_dev_key_provider,
    open_encrypted_connection,
)
from homeguard.security import build_provisioning_uri, generate_totp_secret, hash_password


def _run_reset_password(*, username: str, data_dir: Path, environment: EnvironmentMode) -> int:
    if environment != EnvironmentMode.DEVELOPMENT:
        print(
            "Error: --reset-password is permitted strictly in DEVELOPMENT mode "
            f"(refused in {environment.value}).",
            file=sys.stderr,
        )
        return 2

    db_path = data_dir / "homeguard.db"
    state_dir = data_dir / "state"
    if not db_path.is_file() or not state_dir.is_dir():
        print(
            "Error: existing database/state directory not found; refusing to create or reset DB.",
            file=sys.stderr,
        )
        return 2

    first = getpass.getpass("New password: ")
    second = getpass.getpass("Confirm new password: ")
    if first != second:
        print("Error: passwords do not match.", file=sys.stderr)
        return 2

    try:
        new_hash = hash_password(first)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    try:
        provider = create_persistent_dev_key_provider(
            environment=environment,
            state_dir=state_dir,
        )
        writer = PrimaryWriterCoordinator()
        repo = AuthRepository(db_path=db_path, key_provider=provider, writer_coordinator=writer)
        updated = repo.reset_dev_password(
            username=username.strip(),
            new_argon2_hash=new_hash,
        )
    except PersistenceError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        f"Reset password for {updated.username!r} ({updated.role.value}) id={updated.id}; "
        f"totp_enabled={updated.totp_secret_enc is not None} preserved."
    )
    return 0


def _run_disable_totp(*, username: str, data_dir: Path, environment: EnvironmentMode) -> int:
    if environment != EnvironmentMode.DEVELOPMENT:
        print(
            "Error: --disable-totp is permitted strictly in DEVELOPMENT mode "
            f"(refused in {environment.value}).",
            file=sys.stderr,
        )
        return 2

    db_path = data_dir / "homeguard.db"
    state_dir = data_dir / "state"
    if not db_path.is_file() or not state_dir.is_dir():
        print(
            "Error: existing database/state directory not found; refusing to create or reset DB.",
            file=sys.stderr,
        )
        return 2

    try:
        provider = create_persistent_dev_key_provider(
            environment=environment,
            state_dir=state_dir,
        )
        writer = PrimaryWriterCoordinator()
        repo = AuthRepository(db_path=db_path, key_provider=provider, writer_coordinator=writer)
        updated = repo.disable_dev_totp(username=username.strip())
    except PersistenceError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(
        f"Disabled TOTP for {updated.username!r} ({updated.role.value}) id={updated.id}; "
        "password hash and existing data preserved (totp_enabled=False)."
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Provision or reset a HOMEGUARD AI parent account.",
    )
    parser.add_argument("--username", required=True, help="Account username")
    parser.add_argument(
        "--role",
        choices=[Role.ADMIN_PARENT.value, Role.CAREGIVER.value],
        default=Role.ADMIN_PARENT.value,
        help="RBAC account role (default: ADMIN_PARENT)",
    )
    parser.add_argument(
        "--password",
        default=None,
        help="Account password when creating (disallowed with --reset-password)",
    )
    parser.add_argument("--enable-totp", action="store_true", help="Provision RFC 6238 TOTP secret")
    parser.add_argument(
        "--reset-password",
        action="store_true",
        help="Development-only password reset for an existing account (prompts twice via getpass)",
    )
    parser.add_argument(
        "--disable-totp",
        action="store_true",
        help="Development-only recovery to disable TOTP on an existing account while keeping data",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="Override HOMEGUARD data directory containing homeguard.db",
    )
    args = parser.parse_args(argv)

    settings = load_settings()
    data_dir = args.data_dir or settings.persistence.data_dir
    if data_dir is None:
        print("Error: --data-dir or HOMEGUARD_PERSISTENCE__DATA_DIR is required.", file=sys.stderr)
        return 2

    if args.reset_password and args.disable_totp:
        print(
            "Error: --reset-password and --disable-totp cannot be combined.",
            file=sys.stderr,
        )
        return 2

    if args.reset_password:
        if args.password is not None or args.enable_totp:
            print(
                "Error: --password and --enable-totp cannot be combined with --reset-password.",
                file=sys.stderr,
            )
            return 2
        return _run_reset_password(
            username=args.username,
            data_dir=data_dir,
            environment=settings.app.environment,
        )

    if args.disable_totp:
        if args.password is not None or args.enable_totp:
            print(
                "Error: --password and --enable-totp cannot be combined with --disable-totp.",
                file=sys.stderr,
            )
            return 2
        return _run_disable_totp(
            username=args.username,
            data_dir=data_dir,
            environment=settings.app.environment,
        )

    password = args.password if args.password is not None else getpass.getpass("Password: ")
    if len(password) < 8:
        print("Error: password must be at least 8 characters.", file=sys.stderr)
        return 2

    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    db_path = data_dir / "homeguard.db"
    state_dir = data_dir / "state"
    existed_state = state_dir.exists()
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not existed_state:
        state_dir.chmod(0o700)

    provider = create_persistent_dev_key_provider(
        environment=settings.app.environment,
        state_dir=state_dir,
    )
    writer = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, provider.get_primary_dek())
    try:
        apply_migrations(conn)
    finally:
        conn.close()

    totp_secret = generate_totp_secret() if args.enable_totp else None
    repo = AuthRepository(db_path=db_path, key_provider=provider, writer_coordinator=writer)
    account = repo.create_account(
        username=args.username.strip(),
        argon2_hash=hash_password(password),
        role=Role(args.role),
        totp_secret_enc=totp_secret,
        actor_id="cli-init-parent",
        actor_role="SYSTEM",
    )
    print(f"Created account {account.username!r} ({account.role.value}) id={account.id}")
    if totp_secret is not None:
        print(f"TOTP provisioning URI: {build_provisioning_uri(totp_secret, account.username)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
