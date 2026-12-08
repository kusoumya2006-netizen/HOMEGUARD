"""Phase 0 offline dependency-cache verification script.

Distinguishes between dependencies already cached/installed locally and
dependencies that are uncached or deferred to later phases. Never claims full
offline readiness solely from config files.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFERRED_PHASE_PACKAGES: tuple[tuple[str, str], ...] = (
    ("Phase 1", "fastapi, uvicorn, pydantic, pydantic-settings, pyyaml"),
    ("Phase 2", "sqlcipher (system lib), sqlcipher3/pysqlcipher3"),
    ("Phase 3", "paho-mqtt/aiomqtt, websockets, matter/gpio adapters (hardware-gated)"),
    ("Phase 4/6", "faster-whisper, piper-tts/kokoro, silero-vad, openwakeword, llama-cpp-python"),
    ("Phase 7", "argon2-cffi, pyotp, cryptography"),
)


def _check_uv_cache_and_venv() -> tuple[bool, list[str], list[str]]:
    uv_bin = shutil.which("uv")
    venv_dir = ROOT / ".venv"
    uv_lock = ROOT / "uv.lock"

    cached: list[str] = []
    missing: list[str] = []

    if uv_lock.exists():
        cached.append("uv.lock present")
    else:
        missing.append("uv.lock not yet generated")

    if venv_dir.exists():
        cached.append(".venv present")
    else:
        missing.append(".venv not yet created")

    if uv_bin and uv_lock.exists():
        proc = subprocess.run(
            [uv_bin, "sync", "--offline", "--dry-run", "--extra", "dev"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            cached.append("uv offline dry-run succeeded for Phase 0 dev tools")
            return True, cached, missing
        missing.append(f"uv offline dry-run failed: {(proc.stderr or proc.stdout).strip()}")
        return False, cached, missing

    return False, cached, missing


def _check_frontend_cache() -> tuple[bool, list[str], list[str]]:
    frontend_dir = ROOT / "frontend"
    pkg_lock = frontend_dir / "package-lock.json"
    node_modules = frontend_dir / "node_modules"
    npm_bin = shutil.which("npm")

    cached: list[str] = []
    missing: list[str] = []

    if pkg_lock.exists():
        cached.append("frontend/package-lock.json present")
    else:
        missing.append("frontend/package-lock.json missing")

    if node_modules.exists():
        cached.append("frontend/node_modules present")
    else:
        missing.append("frontend/node_modules missing")

    pkg_json_path = frontend_dir / "package.json"
    if pkg_json_path.exists():
        data = json.loads(pkg_json_path.read_text(encoding="utf-8"))
        deps = list(data.get("dependencies", {}).keys()) + list(
            data.get("devDependencies", {}).keys()
        )
        for dep in deps:
            if (node_modules / dep).exists():
                cached.append(f"npm package installed locally: {dep}")
            else:
                missing.append(f"npm package not installed locally: {dep}")

    if npm_bin and pkg_lock.exists() and node_modules.exists() and not any(
        m.startswith("npm package not installed") for m in missing
    ):
        return True, cached, missing
    return False, cached, missing


def main() -> int:
    """Report Phase 0 offline cache status and deferred download requirements."""
    pyproject_path = ROOT / "pyproject.toml"
    pyproject = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    dev_deps: list[str] = pyproject.get("project", {}).get("optional-dependencies", {}).get(
        "dev", []
    )

    uv_cache_dir = os.environ.get("UV_CACHE_DIR", str(Path.home() / ".cache" / "uv"))
    npm_cache_dir = str(Path.home() / ".npm")

    py_ok, py_cached, py_missing = _check_uv_cache_and_venv()
    fe_ok, fe_cached, fe_missing = _check_frontend_cache()

    print("=== HOMEGUARD AI — Offline Dependency Cache Verification (Phase 0) ===")
    print(f"uv cache directory:  {uv_cache_dir}")
    print(f"npm cache directory: {npm_cache_dir}")
    print(f"Phase 0 Python dev dependencies pinned: {', '.join(dev_deps) or 'none'}")

    print("\n[Already Cached / Installed Locally]")
    for item in py_cached + fe_cached:
        print(f"  + {item}")
    if not (py_cached or fe_cached):
        print("  (none)")

    print("\n[Missing / Requiring Download for Phase 0]")
    for item in py_missing + fe_missing:
        print(f"  - {item}")
    if not (py_missing or fe_missing):
        print("  (none — Phase 0 tooling is locally cached/installed)")

    print("\n[Deferred Phase 1-8 Dependencies Still Requiring Future Download/Install]")
    for phase, pkgs in DEFERRED_PHASE_PACKAGES:
        print(f"  * {phase}: {pkgs}")

    if py_ok and fe_ok:
        print("\nSTATUS: Phase 0 tooling offline cache VERIFIED (Phases 1-8 remain uncached).")
        return 0

    print("\nSTATUS: Phase 0 offline cache INCOMPLETE — run uv/npm install online first.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
