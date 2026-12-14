"""Regression tests verifying the repeatable local development scenario runner."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from scripts.run_dev_scenarios import main, run_all_scenarios


def test_dev_scenario_runner_executes_all_scenarios(tmp_path: Path) -> None:
    """Verify all 9 development scenarios pass deterministically in an isolated workspace."""
    results = run_all_scenarios(base_dir=tmp_path / "scenarios")
    names = [item.name for item in results]
    assert names == [
        "successful_arrival",
        "parent_verification",
        "routine_completion",
        "help_request",
        "voice_simulation",
        "emergency_simulation",
        "adapter_offline_and_recovery",
        "routine_crud",
        "multiple_sessions",
    ]
    assert all(item.passed for item in results)


def test_dev_scenario_runner_cli_json_exit_zero() -> None:
    """Verify CLI execution works standalone and produces clean JSON summary."""
    proc = subprocess.run(
        [sys.executable, "scripts/run_dev_scenarios.py", "--json"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert len(payload) == 9
    assert all(item["passed"] is True for item in payload)
    assert main(["--json"]) == 0
