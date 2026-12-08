"""Phase 0 environment smoke tests."""

from __future__ import annotations

import sys

from scripts.check_sqlcipher import probe_sqlcipher

import homeguard


def test_python_version_supported() -> None:
    """Python interpreter meets minimum >= 3.12 requirement."""
    assert sys.version_info >= (3, 12)


def test_homeguard_package_importable() -> None:
    """Backend homeguard package imports cleanly with expected Phase 0 version."""
    assert homeguard.__version__ == "0.1.0"


def test_sqlcipher_probe_does_not_substitute_sqlite3() -> None:
    """If SQLCipher bindings are missing, probe reports encryption unavailable."""
    status = probe_sqlcipher()
    if status.python_binding is None:
        assert status.encryption_available is False
        assert len(status.missing_components) > 0
    else:
        assert status.encryption_available is True
        assert status.python_cipher_version is not None
