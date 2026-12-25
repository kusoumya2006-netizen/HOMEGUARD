"""Idempotent setup & onboarding helper for local Home Assistant Core PoC."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import shutil
import sys
from pathlib import Path

import httpx
import websockets

DEFAULT_HA_URL = "http://127.0.0.1:8123"
DEFAULT_CONFIG_TEMPLATE = (
    Path(__file__).resolve().parents[1] / "config" / "home_assistant" / "configuration.yaml"
)


async def _mint_long_lived_token(base_url: str, access_token: str, client_name: str) -> str:
    ws_url = base_url.replace("http://", "ws://", 1).replace("https://", "wss://", 1)
    async with websockets.connect(f"{ws_url}/api/websocket", open_timeout=5.0) as ws:
        hello = json.loads(await ws.recv())
        if hello.get("type") != "auth_required":
            raise RuntimeError(f"Unexpected HA WebSocket hello: {hello.get('type')}")
        await ws.send(json.dumps({"type": "auth", "access_token": access_token}))
        auth_res = json.loads(await ws.recv())
        if auth_res.get("type") != "auth_ok":
            raise RuntimeError("HA WebSocket rejected onboarding access token.")
        await ws.send(
            json.dumps(
                {
                    "id": 1,
                    "type": "auth/long_lived_access_token",
                    "client_name": client_name,
                    "lifespan": 365,
                }
            )
        )
        res = json.loads(await ws.recv())
        if not res.get("success") or not isinstance(res.get("result"), str):
            raise RuntimeError(f"Failed creating long-lived HA token: {res}")
        return str(res["result"])


def _read_existing_token(env_file: Path) -> str | None:
    if not env_file.is_file():
        return None
    for line in env_file.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("HOMEGUARD_HOME_ASSISTANT__TOKEN="):
            val = stripped.split("=", 1)[1].strip().strip('"').strip("'")
            if val:
                return val
    return None


def _write_env_file(
    env_file: Path,
    *,
    base_url: str,
    token: str,
    lock_entity_id: str | None,
    door_entity_id: str | None,
    battery_entity_id: str | None,
) -> None:
    lines = [
        "# Local Home Assistant PoC environment overrides (auto-generated; gitignored; 0600)",
        "HOMEGUARD_ADAPTERS__DOOR_PROVIDER=home_assistant",
        "HOMEGUARD_HOME_ASSISTANT__ENABLED=true",
        f"HOMEGUARD_HOME_ASSISTANT__BASE_URL={base_url}",
        f"HOMEGUARD_HOME_ASSISTANT__TOKEN={token}",
        "HOMEGUARD_HOME_ASSISTANT__LOCK_MONITORING_ONLY=true",
    ]
    if lock_entity_id:
        lines.append(f"HOMEGUARD_HOME_ASSISTANT__LOCK_ENTITY_ID={lock_entity_id}")
    if door_entity_id:
        lines.append(f"HOMEGUARD_HOME_ASSISTANT__DOOR_ENTITY_ID={door_entity_id}")
    if battery_entity_id:
        lines.append(f"HOMEGUARD_HOME_ASSISTANT__BATTERY_ENTITY_ID={battery_entity_id}")
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(env_file, 0o600)


async def run_setup(args: argparse.Namespace) -> int:
    ha_data_dir = Path(args.ha_data_dir).resolve()
    ha_data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    cfg_dst = ha_data_dir / "configuration.yaml"
    if not cfg_dst.exists() or args.sync_config:
        shutil.copy2(DEFAULT_CONFIG_TEMPLATE, cfg_dst)

    base_url = args.base_url.rstrip("/")
    env_file = Path(args.env_file).resolve()

    async with httpx.AsyncClient(timeout=10.0) as client:
        # Wait briefly if Home Assistant is starting up.
        for _attempt in range(20):
            try:
                probe = await client.get(f"{base_url}/api/onboarding")
                if probe.status_code in {200, 404}:
                    break
            except httpx.HTTPError:
                await asyncio.sleep(0.5)
        else:
            print(
                f"Home Assistant is not responding at {base_url}. Start hass first.",
                file=sys.stderr,
            )
            return 1

        existing_token = _read_existing_token(env_file)
        if existing_token:
            check = await client.get(
                f"{base_url}/api/states",
                headers={"Authorization": f"Bearer {existing_token}"},
            )
            if check.status_code == 200:
                entities = [s.get("entity_id") for s in check.json() if isinstance(s, dict)]
                print(
                    json.dumps(
                        {
                            "status": "already_configured",
                            "base_url": base_url,
                            "env_file": str(env_file),
                            "discovered_entities": [
                                e
                                for e in entities
                                if isinstance(e, str)
                                and e.startswith(("lock.", "binary_sensor.", "sensor."))
                            ],
                        },
                        indent=2,
                    )
                )
                return 0

        onboarding_res = await client.get(f"{base_url}/api/onboarding")
        if onboarding_res.status_code == 404:
            print(
                "Home Assistant onboarding already completed and no valid token found in env file.",
                file=sys.stderr,
            )
            return 1
        steps = {s["step"]: bool(s.get("done")) for s in onboarding_res.json()}
        access_token: str | None = None
        client_id = f"{base_url}/"
        if not steps.get("user", False):
            dev_password = secrets.token_urlsafe(24)
            user_res = await client.post(
                f"{base_url}/api/onboarding/users",
                json={
                    "client_id": client_id,
                    "name": "HOMEGUARD Local Parent",
                    "username": args.username,
                    "password": dev_password,
                    "language": "en",
                },
            )
            user_res.raise_for_status()
            auth_code = user_res.json()["auth_code"]
            tok_res = await client.post(
                f"{base_url}/auth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": auth_code,
                    "client_id": client_id,
                },
            )
            tok_res.raise_for_status()
            access_token = str(tok_res.json()["access_token"])
        elif existing_token:
            access_token = existing_token
        else:
            print(
                "User step already completed without saved token. Generate a token in HA UI and "
                "set HOMEGUARD_HOME_ASSISTANT__TOKEN.",
                file=sys.stderr,
            )
            return 1

        headers = {"Authorization": f"Bearer {access_token}"}
        if not steps.get("core_config", False):
            cc = await client.post(f"{base_url}/api/onboarding/core_config", headers=headers)
            cc.raise_for_status()
        if not steps.get("analytics", False):
            an = await client.post(f"{base_url}/api/onboarding/analytics", headers=headers)
            an.raise_for_status()
        if not steps.get("integration", False):
            ig = await client.post(
                f"{base_url}/api/onboarding/integration",
                headers=headers,
                json={"client_id": client_id, "redirect_uri": client_id},
            )
            ig.raise_for_status()

        ll_token = await _mint_long_lived_token(base_url, access_token, args.client_name)
        states_res = await client.get(
            f"{base_url}/api/states",
            headers={"Authorization": f"Bearer {ll_token}"},
        )
        states_res.raise_for_status()
        all_ids = [
            str(s["entity_id"])
            for s in states_res.json()
            if isinstance(s, dict) and isinstance(s.get("entity_id"), str)
        ]
        lock_id = next((e for e in all_ids if e.startswith("lock.")), None)
        door_id = next(
            (e for e in all_ids if e.startswith("binary_sensor.") and "door" in e), None
        )
        battery_id = next((e for e in all_ids if e.startswith("sensor.") and "battery" in e), None)

        _write_env_file(
            env_file,
            base_url=base_url,
            token=ll_token,
            lock_entity_id=lock_id,
            door_entity_id=door_id,
            battery_entity_id=battery_id,
        )
        print(
            json.dumps(
                {
                    "status": "onboarded",
                    "base_url": base_url,
                    "env_file": str(env_file),
                    "lock_entity_id": lock_id,
                    "door_entity_id": door_id,
                    "battery_entity_id": battery_id,
                },
                indent=2,
            )
        )
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Setup local Home Assistant PoC environment.")
    parser.add_argument("--base-url", default=DEFAULT_HA_URL)
    parser.add_argument(
        "--ha-data-dir",
        default=str(Path(__file__).resolve().parents[1] / "local_ha_data"),
    )
    parser.add_argument(
        "--env-file",
        default=str(Path(__file__).resolve().parents[1] / ".env.ha.local"),
    )
    parser.add_argument("--username", default="homeguard_dev")
    parser.add_argument("--client-name", default="HOMEGUARD Local PoC")
    parser.add_argument("--sync-config", action="store_true")
    args = parser.parse_args()
    return asyncio.run(run_setup(args))


if __name__ == "__main__":
    raise SystemExit(main())
