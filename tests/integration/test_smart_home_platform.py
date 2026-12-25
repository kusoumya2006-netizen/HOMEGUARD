"""Integration tests for Smart Home Control Centre, adapters, Matter/HA, RBAC, & automations."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from homeguard.app import create_app
from homeguard.config.settings import (
    AdaptersSettings,
    AppSettings,
    CaregiverPolicySettings,
    HomeAssistantSettings,
    HomeguardSettings,
    IntegrationGatewaySettings,
    MatterSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import ArrivalStatus, EnvironmentMode, Role
from homeguard.gateway import IntegrationGateway
from homeguard.persistence import (
    PrimaryWriterCoordinator,
    create_persistent_dev_key_provider,
    open_encrypted_connection,
)
from homeguard.persistence.migrations import apply_migrations
from homeguard.smarthome import (
    HomeAssistantSmartHomeAdapter,
    MatterSmartHomeAdapter,
    SmartDeviceCommand,
    SmartDeviceRegistry,
    SmartDeviceRepository,
    SmartHomeCommandError,
    SmartHomeController,
)


def _make_settings(
    tmp_path: Path,
    *,
    env: EnvironmentMode = EnvironmentMode.DEVELOPMENT,
    simulator: bool = True,
) -> HomeguardSettings:
    return HomeguardSettings(
        app=AppSettings(environment=env),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "sh_data",
            storage_monitor_enabled=False,
        ),
        adapters=AdaptersSettings(
            door_provider="simulator",
            enable_dev_simulator=simulator,
            door_debounce_ms=500,
            door_reentry_cooldown_seconds=0.0,
        ),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent-sh",
            dev_bootstrap_admin_password="StrongParentPassword9!",
            step_up_ttl_sec=900,
        ),
        caregiver_policy=CaregiverPolicySettings(
            caregiver_accounts_enabled=True,
            allow_arrival_confirmation=True,
            allow_task_skip_or_verify=True,
            allow_pause_resume=True,
            allow_emergency_ack=True,
        ),
    )


def _login(
    client: TestClient,
    username: str,
    password: str,
) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 200, resp.text
    csrf = resp.json()["csrf_token"]
    return {"X-CSRF-Token": csrf}


def test_migration_v10_and_safe_default_automations_disabled(tmp_path: Path) -> None:
    """Migration v10 creates smart-home tables and keeps automation rules disabled by default."""
    settings = _make_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        headers = _login(client, "parent-sh", "StrongParentPassword9!")
        overview = client.get("/api/v1/smart-home/overview").json()

        assert len(overview["devices"]) >= 5
        assert len(overview["rooms"]) >= 3
        # Safe default: rules require explicit parent activation
        assert all(rule["enabled"] is False for rule in overview["automations"])

        # Capability check: plugs reject brightness adjustment
        plug = next(d for d in overview["devices"] if d["device_type"] == "PLUG")
        bad_bright = client.post(
            f"/api/v1/smart-home/devices/{plug['id']}/command",
            headers=headers,
            json={"action": "set_brightness", "brightness_pct": 50},
        )
        assert bad_bright.status_code == 422

        # Security check: locks registered in Home Assistant/Matter are strictly monitoring-only
        reg_lock = client.post(
            "/api/v1/smart-home/devices/register",
            headers=headers,
            json={
                "external_entity_id": "lock.front_door_ultra",
                "name": "Front Door Lock",
                "room": "Hallway",
                "device_type": "LOCK",
                "provider": "HOME_ASSISTANT",
                "capabilities": ["state"],
            },
        )
        assert reg_lock.status_code == 201
        lock_id = reg_lock.json()["id"]
        unlock_attempt = client.post(
            f"/api/v1/smart-home/devices/{lock_id}/command",
            headers=headers,
            json={"action": "turn_on"},
        )
        assert unlock_attempt.status_code == 403
        assert "monitoring-only" in unlock_attempt.json()["detail"].lower()

    assert settings.persistence.data_dir is not None
    assert list(settings.persistence.data_dir.glob("*.db"))


def test_smart_home_child_arrival_night_override_and_emergency_safety(tmp_path: Path) -> None:
    """Verify arrival lighting (unverified ID), night overrides, & emergency visibility."""
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        headers = _login(client, "parent-sh", "StrongParentPassword9!")

        # Enable all three default automation rules as parent
        overview = client.get("/api/v1/smart-home/overview").json()
        for rule in overview["automations"]:
            resp = client.put(
                f"/api/v1/smart-home/automations/{rule['id']}",
                headers=headers,
                json={"enabled": True},
            )
            assert resp.status_code == 200
            assert resp.json()["rule"]["enabled"] is True

        # 1. Trigger door open -> arrival light turns on; identity stays unverified
        door_resp = client.post(
            "/dev/simulator/door/event",
            headers=headers,
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "door_state": "OPEN",
                "external_event_id": "sh-test-door-1",
            },
        )
        assert door_resp.status_code == 200, door_resp.text

        after_arrival = client.get("/api/v1/smart-home/overview").json()
        hallway_light = next(
            d
            for d in after_arrival["devices"]
            if d["external_entity_id"] == "light.hallway_ceiling"
        )
        assert hallway_light["power_state"] == "on"
        assert hallway_light["brightness_pct"] == 85

        parent_active = client.get("/api/v1/sessions/active").json()
        assert parent_active["arrival_status"] == ArrivalStatus.DOOR_OPEN_DETECTED.value
        assert parent_active["identity_verified"] is False

        # 2. Manual parent control sets manual override; Night Routine dimming MUST respect it
        bedroom_light = next(
            d for d in after_arrival["devices"] if d["external_entity_id"] == "light.bedroom_lamp"
        )
        cmd_resp = client.post(
            f"/api/v1/smart-home/devices/{bedroom_light['id']}/command",
            headers=headers,
            json={"action": "set_brightness", "brightness_pct": 90, "mark_manual_override": True},
        )
        assert cmd_resp.status_code == 200
        assert cmd_resp.json()["device"]["manual_override_active"] is True
        assert cmd_resp.json()["device"]["brightness_pct"] == 90

        night_resp = client.post(
            "/api/v1/smart-home/automations/NIGHT_ROUTINE/trigger",
            headers=headers,
        )
        assert night_resp.status_code == 200
        bedroom_after_night = next(
            d
            for d in night_resp.json()["overview"]["devices"]
            if d["external_entity_id"] == "light.bedroom_lamp"
        )
        assert bedroom_after_night["brightness_pct"] == 90  # Respected manual override!

        # Clearing override lets Night Routine dim bedroom light safely
        clear_resp = client.post(
            f"/api/v1/smart-home/devices/{bedroom_light['id']}/override/clear",
            headers=headers,
        )
        assert clear_resp.status_code == 200
        assert clear_resp.json()["device"]["manual_override_active"] is False

        night_resp_2 = client.post(
            "/api/v1/smart-home/automations/NIGHT_ROUTINE/trigger",
            headers=headers,
        )
        assert night_resp_2.status_code == 200
        bedroom_dimmed = next(
            d
            for d in night_resp_2.json()["overview"]["devices"]
            if d["external_entity_id"] == "light.bedroom_lamp"
        )
        assert bedroom_dimmed["brightness_pct"] == 25

        # 3. Trigger EMERGENCY -> Emergency rule sets Hallway Ceiling Light to 100% visibility
        # Even if parent manually dimmed Hallway light to 20% first
        hallway_dim = client.post(
            f"/api/v1/smart-home/devices/{hallway_light['id']}/command",
            headers=headers,
            json={"action": "set_brightness", "brightness_pct": 20, "mark_manual_override": True},
        )
        assert hallway_dim.status_code == 200
        assert hallway_dim.json()["device"]["brightness_pct"] == 20

        emg_resp = client.post("/dev/simulator/safety/emergency", headers=headers)
        assert emg_resp.status_code == 200, emg_resp.text
        after_emg = client.get("/api/v1/smart-home/overview").json()
        hallway_emg = next(
            d for d in after_emg["devices"] if d["external_entity_id"] == "light.hallway_ceiling"
        )
        assert hallway_emg["power_state"] == "on"
        assert hallway_emg["brightness_pct"] == 100


def test_caregiver_rbac_and_offline_circuit_breaker(tmp_path: Path) -> None:
    """Caregivers obey parent-granted room/device permissions; offline devices enter backoff."""
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as client:
        parent_headers = _login(client, "parent-sh", "StrongParentPassword9!")

        # Create caregiver account
        create_cg = client.post(
            "/api/v1/auth/accounts",
            headers=parent_headers,
            json={
                "username": "nanny-emma",
                "password": "CaregiverPassword9!",
                "role": "CAREGIVER",
                "enable_totp": False,
            },
        )
        assert create_cg.status_code == 201, create_cg.text

        overview = client.get("/api/v1/smart-home/overview").json()
        living_light = next(
            d for d in overview["devices"] if d["external_entity_id"] == "light.living_room_main"
        )

        # Log in as Caregiver in a separate session client
        with TestClient(app) as cg_client:
            cg_headers = _login(cg_client, "nanny-emma", "CaregiverPassword9!")

            # Denied by default (neither room nor device granted)
            denied = cg_client.post(
                f"/api/v1/smart-home/devices/{living_light['id']}/command",
                headers=cg_headers,
                json={"action": "turn_off"},
            )
            assert denied.status_code == 403

            # Parent grants both Living Room & device caregiver permissions
            r_perm = client.put(
                "/api/v1/smart-home/rooms/Living%20Room/permissions",
                headers=parent_headers,
                json={"caregiver_control_allowed": True, "max_brightness_pct": 80},
            )
            assert r_perm.status_code == 200
            d_perm = client.put(
                f"/api/v1/smart-home/devices/{living_light['id']}/permissions",
                headers=parent_headers,
                json={"caregiver_controllable": True},
            )
            assert d_perm.status_code == 200

            # Now caregiver succeeds and obeys room brightness cap (80% max)
            allowed_cmd = cg_client.post(
                f"/api/v1/smart-home/devices/{living_light['id']}/command",
                headers=cg_headers,
                json={"action": "set_brightness", "brightness_pct": 95},
            )
            assert allowed_cmd.status_code == 200
            assert allowed_cmd.json()["device"]["brightness_pct"] == 80

            # Caregiver cannot approve automations or update permissions
            cg_auto = cg_client.put(
                "/api/v1/smart-home/automations/auto-child-arrival-hallway",
                headers=cg_headers,
                json={"enabled": True},
            )
            assert cg_auto.status_code == 403

        # Disconnect simulated Hallway light -> offline backoff + safety exception
        sim_sh = app.state.smart_home_sim_adapter
        sim_sh.set_device_online("light.hallway_ceiling", online=False)
        synced = client.post("/api/v1/smart-home/sync", headers=parent_headers)
        assert synced.status_code == 200
        hallway_off = next(
            d
            for d in synced.json()["devices"]
            if d["external_entity_id"] == "light.hallway_ceiling"
        )
        assert hallway_off["online"] is False

        cmd_offline = client.post(
            f"/api/v1/smart-home/devices/{hallway_off['id']}/command",
            headers=parent_headers,
            json={"action": "turn_on"},
        )
        assert cmd_offline.status_code == 503

        intel_ctx = client.get("/api/v1/intelligence/context").json()
        assert any(
            exc["code"] == "SMART_DEVICE_OFFLINE" and exc["status"] == "OPEN"
            for exc in intel_ctx["open_exceptions"]
        )

        # Reconnect -> exception auto-resolves on sync
        sim_sh.set_device_online("light.hallway_ceiling", online=True)
        resynced = client.post("/api/v1/smart-home/sync", headers=parent_headers)
        assert resynced.status_code == 200
        intel_after = client.get("/api/v1/intelligence/context").json()
        assert not any(
            exc["code"] == "SMART_DEVICE_OFFLINE" and exc["status"] == "OPEN"
            for exc in intel_after["open_exceptions"]
        )


def test_async_ha_and_matter_websocket_adapters_real_contracts(tmp_path: Path) -> None:
    """Verify async Home Assistant REST & Matter WebSocket JSON-RPC adapters end-to-end."""

    async def _run() -> None:
        db_path = tmp_path / "adapters.db"
        key_provider = create_persistent_dev_key_provider(
            environment=EnvironmentMode.DEVELOPMENT,
            state_dir=tmp_path,
        )
        coord = PrimaryWriterCoordinator()
        conn = open_encrypted_connection(
            db_path,
            key_provider.get_primary_dek(),
            create_incremental_vacuum=True,
        )
        try:
            apply_migrations(conn)
        finally:
            conn.close()
        repo = SmartDeviceRepository(
            db_path=db_path,
            key_provider=key_provider,
            writer_coordinator=coord,
        )
        repo.ensure_default_automations(enabled_by_default=False)

        # 1. Mock Home Assistant HTTP transport (verifies brightness 0-255 & color temp)
        ha_calls: list[tuple[str, str, dict[str, Any] | None]] = []
        ha_attrs: dict[str, Any] = {
            "friendly_name": "Kitchen Pendant Light",
            "area": "Kitchen",
            "supported_color_modes": ["brightness", "color_temp"],
            "color_temp_kelvin": 3000,
        }
        ha_state: dict[str, Any] = {
            "entity_id": "light.kitchen_pendant",
            "state": "off",
            "attributes": ha_attrs,
            "last_updated": "2026-12-23T08:00:00+00:00",
        }

        def _ha_handler(request: httpx.Request) -> httpx.Response:
            body_json = json.loads(request.content.decode()) if request.content else None
            ha_calls.append((request.method, request.url.path, body_json))
            # Verify token is present on outgoing auth header
            assert request.headers.get("Authorization") == "Bearer secret-ha-token-123"
            if request.url.path == "/api/states":
                return httpx.Response(200, json=[ha_state])
            if request.url.path == "/api/services/light/turn_on" and body_json:
                ha_state["state"] = "on"
                if "brightness_pct" in body_json:
                    ha_attrs["brightness"] = round(
                        int(body_json["brightness_pct"]) * 255 / 100
                    )
                if "color_temp_kelvin" in body_json:
                    ha_attrs["color_temp_kelvin"] = int(
                        body_json["color_temp_kelvin"]
                    )
                return httpx.Response(200, json=[ha_state])
            return httpx.Response(404, json={"error": "not_found"})

        ha_adapter = HomeAssistantSmartHomeAdapter(
            settings=HomeAssistantSettings(
                enabled=True,
                base_url="http://127.0.0.1:8123",
                token=SecretStr("secret-ha-token-123"),
                verify_tls=False,
            ),
            gateway=IntegrationGateway(
                settings=IntegrationGatewaySettings(
                    offline_mode=False,
                    allow_outbound_integrations=True,
                )
            ),
            client_factory=lambda **kw: httpx.AsyncClient(  # type: ignore[arg-type]
                transport=httpx.MockTransport(_ha_handler),
                **kw,
            ),
        )

        # 2. In-process Matter Server JSON-RPC WebSocket transport double
        matter_nodes: list[dict[str, Any]] = [
            {
                "node_id": 7,
                "name": "Hallway Matter Bulb",
                "area_name": "Hallway",
                "available": True,
                "attributes": {
                    "1/6/0": False,
                    "1/8/0": 0,
                    "1/768/7": 333,
                },
            }
        ]
        matter_rpc_commands: list[tuple[str, dict[str, Any]]] = []
        matter_server_online = {"up": True}

        class _FakeMatterWsSession:
            def __init__(self) -> None:
                self._queue: asyncio.Queue[str] = asyncio.Queue()

            async def __aenter__(self) -> _FakeMatterWsSession:
                if not matter_server_online["up"]:
                    raise ConnectionRefusedError("Matter server offline")
                await self._queue.put(
                    json.dumps({"fabric_id": 1, "compressed_fabric_id": 1, "schema_version": 11})
                )
                return self

            async def __aexit__(self, *args: object) -> None:
                return None

            async def send(self, raw: str) -> None:
                req = json.loads(raw)
                cmd = req["command"]
                args = req.get("args", {})
                if cmd == "get_nodes":
                    await self._queue.put(
                        json.dumps({"message_id": req["message_id"], "result": matter_nodes})
                    )
                elif cmd == "device_command":
                    matter_rpc_commands.append((str(args["command_name"]), args))
                    node = matter_nodes[0]["attributes"]
                    if args["cluster_id"] == 6:
                        node["1/6/0"] = args["command_name"] in {"On", "Toggle"}
                    elif args["cluster_id"] == 8 and args["command_name"] == "MoveToLevelWithOnOff":
                        node["1/6/0"] = True
                        node["1/8/0"] = args["payload"]["level"]
                    await self._queue.put(
                        json.dumps({"message_id": req["message_id"], "result": {"ok": True}})
                    )

            async def recv(self) -> str:
                return await self._queue.get()

        matter_adapter = MatterSmartHomeAdapter(
            settings=MatterSettings(
                enabled=True,
                server_url="ws://127.0.0.1:5580/ws",
            ),
            gateway=IntegrationGateway(
                settings=IntegrationGatewaySettings(
                    offline_mode=False,
                    allow_outbound_integrations=True,
                )
            ),
            ws_connect=lambda *a, **kw: _FakeMatterWsSession(),
        )
        registry = SmartDeviceRegistry(
            repository=repo,
            adapters=[ha_adapter, matter_adapter],
        )
        ctrl = SmartHomeController(repository=repo, registry=registry)
        devices, statuses = await registry.sync_all()

        assert all(s.connected for s in statuses), f"statuses={statuses}"
        assert len(devices) == 2, f"statuses={statuses}"

        ha_dev = next(d for d in devices if d.provider == "HOME_ASSISTANT")
        matter_dev = next(d for d in devices if d.provider == "MATTER")

        # Command HA light -> updates power, brightness, kelvin & omits secret token
        updated_ha = await ctrl.execute_device_command(
            device_id=ha_dev.id,
            command=SmartDeviceCommand(
                action="set_color_temp",
                brightness_pct=60,
                color_temp_kelvin=4200,
            ),
            actor_id="parent-1",
            actor_role=Role.ADMIN_PARENT,
        )
        assert updated_ha.power_state == "on"
        assert updated_ha.brightness_pct == 60
        assert updated_ha.color_temp_kelvin == 4200
        assert "secret-ha-token-123" not in json.dumps(updated_ha.attributes)

        # Command Matter light brightness -> sends cluster 8 MoveToLevelWithOnOff
        updated_matter = await ctrl.execute_device_command(
            device_id=matter_dev.id,
            command=SmartDeviceCommand(action="set_brightness", brightness_pct=50),
            actor_id="parent-1",
            actor_role=Role.ADMIN_PARENT,
        )
        assert updated_matter.power_state == "on"
        assert updated_matter.brightness_pct == 50
        assert any(c[0] == "MoveToLevelWithOnOff" for c in matter_rpc_commands)

        # Now Matter WS server goes offline -> 3 failures open circuit breaker cleanly
        matter_server_online["up"] = False
        for _ in range(3):
            with pytest.raises(SmartHomeCommandError):
                await ctrl.execute_device_command(
                    device_id=matter_dev.id,
                    command=SmartDeviceCommand(action="turn_off"),
                    actor_id="parent-1",
                    actor_role=Role.ADMIN_PARENT,
                )

        # Next attempt hits DEVICE_OFFLINE circuit breaker before dialing socket
        with pytest.raises(SmartHomeCommandError) as exc_info:
            await ctrl.execute_device_command(
                device_id=matter_dev.id,
                command=SmartDeviceCommand(action="turn_on"),
                actor_id="parent-1",
                actor_role=Role.ADMIN_PARENT,
            )
        assert exc_info.value.error_code == "DEVICE_OFFLINE"
        assert exc_info.value.status_code == 503

    asyncio.run(_run())


def test_try_demo_smart_home_actions_and_reset_isolation(tmp_path: Path) -> None:
    """Try Demo seeds isolated smart devices & automations and runs interactive triggers."""
    app = create_app(_make_settings(tmp_path))
    with TestClient(app) as real_client:
        real_headers = _login(real_client, "parent-sh", "StrongParentPassword9!")

        with TestClient(app) as demo_client:
            demo_resp = demo_client.post("/api/v1/auth/demo")
            assert demo_resp.status_code == 200
            demo_headers = {"X-CSRF-Token": demo_resp.json()["csrf_token"]}

            demo_sh = demo_client.get("/api/v1/smart-home/overview").json()
            assert len(demo_sh["devices"]) >= 5
            assert all(r["enabled"] is True for r in demo_sh["automations"])

            # Night routine action inside demo dims Bedroom light cleanly
            night = demo_client.post(
                "/api/v1/demo/actions",
                headers=demo_headers,
                json={"action": "trigger_night_routine"},
            )
            assert night.status_code == 200, night.text
            demo_after_night = demo_client.get("/api/v1/smart-home/overview").json()
            bedroom = next(
                d
                for d in demo_after_night["devices"]
                if d["external_entity_id"] == "light.bedroom_lamp"
            )
            assert bedroom["brightness_pct"] == 25

            # Disconnect & reconnect simulated smart light inside demo
            disc = demo_client.post(
                "/api/v1/demo/actions",
                headers=demo_headers,
                json={"action": "smart_home_disconnect"},
            )
            assert disc.status_code == 200
            assert any(
                e["code"] == "SMART_DEVICE_OFFLINE" and e["status"] == "OPEN"
                for e in disc.json()["context"]["open_exceptions"]
            )

            reconn = demo_client.post(
                "/api/v1/demo/actions",
                headers=demo_headers,
                json={"action": "smart_home_reconnect"},
            )
            assert reconn.status_code == 200
            assert not any(
                e["code"] == "SMART_DEVICE_OFFLINE" and e["status"] == "OPEN"
                for e in reconn.json()["context"]["open_exceptions"]
            )

        # Primary household smart-home rules remain disabled (unmodified by demo!)
        real_sh = real_client.get("/api/v1/smart-home/overview", headers=real_headers).json()
        assert all(r["enabled"] is False for r in real_sh["automations"])
