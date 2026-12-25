"""Live end-to-end verification: Simulated SwitchBot -> Local HA -> WS -> HOMEGUARD."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from pydantic import SecretStr

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from homeguard.adapters.door import (  # noqa: E402
    SimulatedSwitchBotLockUltra,
    SwitchBotLockState,
)
from homeguard.app import create_app  # noqa: E402
from homeguard.config.settings import (  # noqa: E402
    AdaptersSettings,
    AppSettings,
    HomeAssistantSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode  # noqa: E402


def _load_ha_env(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip().strip('"').strip("'")
    return values


async def _wait_for_condition(
    predicate: Any,
    *,
    timeout_sec: float = 8.0,
    interval_sec: float = 0.2,
) -> Any:
    deadline = asyncio.get_running_loop().time() + timeout_sec
    last_val: Any = None
    while asyncio.get_running_loop().time() < deadline:
        last_val = predicate()
        if last_val:
            return last_val
        await asyncio.sleep(interval_sec)
    return last_val


async def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    env_vars = _load_ha_env(repo_root / ".env.ha.local")
    base_url = os.environ.get(
        "HOMEGUARD_HOME_ASSISTANT__BASE_URL",
        env_vars.get("HOMEGUARD_HOME_ASSISTANT__BASE_URL", "http://127.0.0.1:8123"),
    )
    raw_token = os.environ.get(
        "HOMEGUARD_HOME_ASSISTANT__TOKEN",
        env_vars.get("HOMEGUARD_HOME_ASSISTANT__TOKEN", ""),
    )
    if not raw_token:
        print(
            "Missing HOMEGUARD_HOME_ASSISTANT__TOKEN. Run scripts/setup_local_home_assistant.py.",
            file=sys.stderr,
        )
        return 1

    token = SecretStr(raw_token)
    sim = SimulatedSwitchBotLockUltra(
        entity_id=env_vars.get(
            "HOMEGUARD_HOME_ASSISTANT__LOCK_ENTITY_ID",
            "lock.front_door_switchbot_lock_ultra_simulated",
        ),
        door_entity_id=env_vars.get(
            "HOMEGUARD_HOME_ASSISTANT__DOOR_ENTITY_ID",
            "binary_sensor.front_door_contact_simulated",
        ),
        battery_entity_id=env_vars.get(
            "HOMEGUARD_HOME_ASSISTANT__BATTERY_ENTITY_ID",
            "sensor.front_door_switchbot_lock_ultra_battery_simulated",
        ),
    )

    # Start clean in HA
    await sim.sync_to_live_home_assistant(base_url=base_url, token=token)
    await asyncio.sleep(0.5)

    evidence: dict[str, Any] = {"base_url": base_url, "stages": []}
    with tempfile.TemporaryDirectory(prefix="hg_ha_e2e_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        tmp_path.chmod(0o700)
        settings = HomeguardSettings(
            app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
            persistence=PersistenceSettings(data_dir=tmp_path, storage_monitor_enabled=False),
            adapters=AdaptersSettings(door_provider="home_assistant", enable_dev_simulator=False),
            home_assistant=HomeAssistantSettings(
                enabled=True,
                base_url=base_url,
                token=token,
                lock_monitoring_only=True,
                ws_reconnect_base_delay_sec=0.5,
            ),
            security=SecuritySettings(
                dev_bootstrap_admin_username="parent",
                dev_bootstrap_admin_password="DevPassword123!",
            ),
            dev_db_key_placeholder=SecretStr("test-dev-sqlcipher-key-32-bytes-ok"),
        )
        app = create_app(settings)
        with TestClient(app) as client:
            login_res = client.post(
                "/api/v1/auth/login",
                json={"username": "parent", "password": "DevPassword123!"},
            )
            assert login_res.status_code == 200
            headers = {"X-CSRF-Token": login_res.json()["csrf_token"]}

            # 1. Initial sync
            snap0 = client.get("/api/v1/sessions/active", headers=headers).json()
            assert snap0["door_device"]["lock_state"] == "LOCKED"
            assert snap0["door_device"]["source"] == "SIMULATED"
            assert snap0["door_device"]["raw_source"] == "SIMULATED_SWITCHBOT"
            evidence["stages"].append(
                {"stage": "initial_sync", "door_device": snap0["door_device"]}
            )

            # 2. Unlock via live HA -> WS -> HOMEGUARD (never verifies arrival!)
            sim.unlock()
            sim.set_battery_level(81)
            await sim.sync_to_live_home_assistant(base_url=base_url, token=token)

            def _check_unlocked() -> dict[str, Any] | None:
                s = client.get("/api/v1/sessions/active", headers=headers).json()
                dev = s["door_device"]
                if dev["lock_state"] == "UNLOCKED" and dev["battery_level"] == 81:
                    return dict(s)
                return None

            snap1 = await _wait_for_condition(_check_unlocked)
            assert snap1 is not None, "Timed out waiting for HA WebSocket UNLOCKED state_changed"
            assert snap1["arrival_status"] is None
            assert snap1["identity_verified"] is False
            evidence["stages"].append(
                {
                    "stage": "unlocked_via_ha_ws",
                    "door_device": snap1["door_device"],
                    "arrival_status": snap1["arrival_status"],
                    "identity_verified": snap1["identity_verified"],
                }
            )

            # 3. Physical door contact open via HA -> WS -> HOMEGUARD ArrivalController
            sim.open_door()
            await sim.sync_to_live_home_assistant(base_url=base_url, token=token)

            def _check_door_open() -> dict[str, Any] | None:
                s = client.get("/api/v1/sessions/active", headers=headers).json()
                if (
                    s["door_device"]["door_state"] == "OPEN"
                    and s["arrival_status"] == "DOOR_OPEN_DETECTED"
                ):
                    return dict(s)
                return None

            snap2 = await _wait_for_condition(_check_door_open)
            assert snap2 is not None, "Timed out waiting for HA WebSocket DOOR_OPENED"
            assert snap2["identity_verified"] is False
            assert snap2["fsm_state"] == "ARRIVAL_CONFIRMATION"
            evidence["stages"].append(
                {
                    "stage": "door_opened_arrival_created",
                    "door_device": snap2["door_device"],
                    "arrival_status": snap2["arrival_status"],
                    "identity_verified": snap2["identity_verified"],
                    "fsm_state": snap2["fsm_state"],
                }
            )

            # 4. Device unavailable via HA -> WS -> HOMEGUARD DEGRADED/unavailable
            sim.set_unavailable()
            await sim.sync_to_live_home_assistant(base_url=base_url, token=token)

            def _check_unavail() -> dict[str, Any] | None:
                s = client.get("/api/v1/sessions/active", headers=headers).json()
                if s["door_device"]["connection_status"] == "unavailable":
                    return dict(s)
                return None

            snap3 = await _wait_for_condition(_check_unavail)
            assert snap3 is not None, "Timed out waiting for UNAVAILABLE state"
            assert snap3["door_device"]["health_state"] == "DEGRADED"
            assert snap3["door_device"]["source"] == "SIMULATED"
            evidence["stages"].append({"stage": "unavailable", "door_device": snap3["door_device"]})

            # 5. Reconnecting -> Restored LOCKED
            sim.set_reconnecting()
            await sim.sync_to_live_home_assistant(base_url=base_url, token=token)

            def _check_reconnecting() -> dict[str, Any] | None:
                s = client.get("/api/v1/sessions/active", headers=headers).json()
                if s["door_device"]["connection_status"] == "reconnecting":
                    return dict(s)
                return None

            snap4 = await _wait_for_condition(_check_reconnecting)
            assert snap4 is not None, "Timed out waiting for RECONNECTING state"
            assert snap4["door_device"]["source"] == "SIMULATED"
            evidence["stages"].append(
                {"stage": "reconnecting", "door_device": snap4["door_device"]}
            )

            sim.close_door()
            sim.set_battery_level(92)
            sim.restore_available(lock_state=SwitchBotLockState.LOCKED)
            await sim.sync_to_live_home_assistant(base_url=base_url, token=token)

            def _check_restored() -> dict[str, Any] | None:
                s = client.get("/api/v1/sessions/active", headers=headers).json()
                if (
                    s["door_device"]["connection_status"] == "connected"
                    and s["door_device"]["lock_state"] == "LOCKED"
                    and s["door_device"]["door_state"] == "CLOSED"
                ):
                    return dict(s)
                return None

            snap5 = await _wait_for_condition(_check_restored)
            assert snap5 is not None, "Timed out waiting for restored LOCKED state"
            evidence["stages"].append({"stage": "restored", "door_device": snap5["door_device"]})

    print(json.dumps(evidence, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
