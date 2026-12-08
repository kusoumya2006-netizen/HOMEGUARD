"""Phase 0 SQLCipher availability smoke check.

Detects whether the SQLCipher CLI, native library, and Python bindings are
installed. Never substitutes ordinary SQLite as encrypted storage.
"""

from __future__ import annotations

import importlib
import shutil
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SqlCipherStatus:
    """Structured SQLCipher environment probe result."""

    cli_path: str | None
    cli_version: str | None
    pkg_config_version: str | None
    python_binding: str | None
    python_cipher_version: str | None
    stdlib_sqlite_version: str
    encryption_available: bool
    missing_components: tuple[str, ...]


def _run_cmd(args: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        output = (proc.stdout or proc.stderr).strip()
        return proc.returncode, output
    except OSError as exc:
        return 127, str(exc)


def _check_python_binding() -> tuple[str | None, str | None]:
    for module_name in ("sqlcipher3", "pysqlcipher3.dbapi2"):
        try:
            mod = importlib.import_module(module_name)
            conn = mod.connect(":memory:")
            try:
                cur = conn.execute("PRAGMA cipher_version;")
                row = cur.fetchone()
                cipher_ver = str(row[0]) if row and row[0] else None
            finally:
                conn.close()
            if cipher_ver:
                return module_name, cipher_ver
        except Exception:
            continue
    return None, None


def probe_sqlcipher() -> SqlCipherStatus:
    """Inspect host SQLCipher CLI, native library, and Python bindings."""
    cli_path = shutil.which("sqlcipher")
    cli_version: str | None = None
    if cli_path:
        rc, out = _run_cmd([cli_path, "-version"])
        if rc == 0 and out:
            cli_version = out.splitlines()[0]

    pkg_config_version: str | None = None
    pkg_config_bin = shutil.which("pkg-config")
    if pkg_config_bin:
        rc, out = _run_cmd([pkg_config_bin, "--modversion", "sqlcipher"])
        if rc == 0 and out:
            pkg_config_version = out

    if pkg_config_version is None:
        homebrew_sqlcipher = Path("/opt/homebrew/opt/sqlcipher")
        if homebrew_sqlcipher.exists():
            pkg_config_version = f"present at {homebrew_sqlcipher} (unlinked in pkg-config)"

    python_binding, python_cipher_version = _check_python_binding()

    missing: list[str] = []
    if cli_path is None:
        missing.append("sqlcipher CLI binary")
    if pkg_config_version is None:
        missing.append("libsqlcipher native library (pkg-config sqlcipher)")
    if python_binding is None:
        missing.append("Python SQLCipher binding (sqlcipher3 or pysqlcipher3)")

    encryption_available = bool(python_binding and python_cipher_version)

    return SqlCipherStatus(
        cli_path=cli_path,
        cli_version=cli_version,
        pkg_config_version=pkg_config_version,
        python_binding=python_binding,
        python_cipher_version=python_cipher_version,
        stdlib_sqlite_version=sqlite3.sqlite_version,
        encryption_available=encryption_available,
        missing_components=tuple(missing),
    )


def main() -> int:
    """Print diagnostic report and return 0 only if SQLCipher encryption works."""
    status = probe_sqlcipher()
    print("=== HOMEGUARD AI — SQLCipher Environment Check ===")
    print(f"Standard sqlite3 version (UNENCRYPTED): {status.stdlib_sqlite_version}")
    print(f"sqlcipher CLI: {status.cli_path or 'MISSING'} ({status.cli_version or 'n/a'})")
    print(f"libsqlcipher (pkg-config): {status.pkg_config_version or 'MISSING'}")
    print(
        f"Python binding: {status.python_binding or 'MISSING'} "
        f"(cipher_version={status.python_cipher_version or 'n/a'})"
    )
    print(f"SQLCipher encryption available: {status.encryption_available}")

    if not status.encryption_available:
        print("\nDIAGNOSTIC: SQLCipher encryption is NOT available.")
        print("Ordinary sqlite3 will NOT be substituted for encrypted storage.")
        if status.missing_components:
            print("Missing components:")
            for item in status.missing_components:
                print(f"  - {item}")
        print(
            "Install guidance:\n"
            "  - macOS (Homebrew): brew install sqlcipher\n"
            "  - Debian/Ubuntu:    sudo apt-get install -y sqlcipher libsqlcipher-dev\n"
            "  - Phase 2 Python:   install sqlcipher3 / pysqlcipher3 linked to libsqlcipher"
        )
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
