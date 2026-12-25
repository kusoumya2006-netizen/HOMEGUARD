"""Integration tests for 1-click Try Demo mode, isolation, reset, and live triggers."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from homeguard.app import create_app
from homeguard.config.settings import (
    AppSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import ArrivalStatus, EnvironmentMode, FsmState, Role


def _make_prod_like_settings(tmp_path: Path) -> HomeguardSettings:
    return HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "real_household_data",
            storage_monitor_enabled=False,
        ),
        security=SecuritySettings(
            dev_bootstrap_admin_username="real-parent-admin",
            dev_bootstrap_admin_password="RealSecretPassword99!",
        ),
    )


def test_try_demo_complete_interactive_workflow_and_strict_isolation(tmp_path: Path) -> None:
    """1-click Try Demo launches isolated DB/FSM, blocks real data leakage, & resets cleanly."""
    app = create_app(_make_prod_like_settings(tmp_path))

    # 1. Seed private real household data in the primary database
    with TestClient(app) as admin_client:
        login = admin_client.post(
            "/api/v1/auth/login",
            json={
                "username": "real-parent-admin",
                "password": "RealSecretPassword99!",
            },
        )
        assert login.status_code == 200
        admin_csrf = login.json()["csrf_token"]
        admin_headers = {"X-CSRF-Token": admin_csrf}

        hh_update = admin_client.put(
            "/api/v1/household/profile",
            headers=admin_headers,
            json={
                "name": "Private Real Family Sanctuary",
                "locale": "en-US",
                "timezone_name": "Local",
            },
        )
        assert hh_update.status_code == 200

        # Non-demo users cannot call /api/v1/demo/actions
        forbidden_demo_act = admin_client.post(
            "/api/v1/demo/actions",
            headers=admin_headers,
            json={"action": "simulate_door_open"},
        )
        assert forbidden_demo_act.status_code == 403

        # 2. Evaluator opens fresh client with ZERO credentials and clicks "Try Demo"
        with TestClient(app) as demo_client:
            demo_resp = demo_client.post("/api/v1/auth/demo")
            assert demo_resp.status_code == 200, demo_resp.text
            demo_auth = demo_resp.json()
            assert demo_auth["is_demo"] is True
            assert demo_auth["username"] == "demo-parent"
            assert demo_auth["role"] == Role.ADMIN_PARENT.value
            assert "RealSecretPassword99!" not in demo_resp.text

            demo_headers = {"X-CSRF-Token": demo_auth["csrf_token"]}

            # Verify strict isolation from real household & accounts
            accounts = demo_client.get("/api/v1/auth/accounts").json()
            usernames = {a["username"] for a in accounts}
            assert "demo-parent" in usernames
            assert "real-parent-admin" not in usernames

            overview = demo_client.get("/api/v1/household/overview").json()
            assert overview["household"]["name"] == "Oakridge Demo Household"
            assert "Private Real Family Sanctuary" not in json.dumps(overview)
            assert any(
                c["status"] == "PENDING" and c["due_date_local"] is not None
                for c in overview["chores"]
            ), "Expected seeded due/overdue demo chore"

            # Populated Home / Routine / Safety / Activity / Settings views
            active_snap = demo_client.get("/api/v1/sessions/active").json()
            assert active_snap["arrival_status"] == ArrivalStatus.DOOR_OPEN_DETECTED.value
            assert active_snap["identity_verified"] is False

            ctx0 = demo_client.get("/api/v1/intelligence/context").json()
            assert any(ex["code"] == "UNCONFIRMED_ARRIVAL" for ex in ctx0["open_exceptions"])
            assert any(s["blocked"] for s in ctx0["step_statuses"])
            assert len(ctx0["recent_decisions"]) >= 1
            assert ctx0["policy"]["allow_automatic_unlock"] is False

            # 3. Interactive Demo Triggers through real backend engines:
            # A) Simulate Door Opening -> fresh arrival session
            act_door = demo_client.post(
                "/api/v1/demo/actions",
                headers=demo_headers,
                json={"action": "simulate_door_open"},
            )
            assert act_door.status_code == 200
            snap_door = demo_client.get("/api/v1/sessions/active").json()
            assert snap_door["arrival_status"] == ArrivalStatus.DOOR_OPEN_DETECTED.value

            # B) Child Confirmed Arrival -> unverified arrival state updates
            act_child = demo_client.post(
                "/api/v1/demo/actions",
                headers=demo_headers,
                json={"action": "confirm_child"},
            )
            assert act_child.status_code == 200
            snap_child = demo_client.get("/api/v1/sessions/active").json()
            assert snap_child["arrival_status"] == ArrivalStatus.CHILD_SELF_CONFIRMED.value
            assert snap_child["identity_verified"] is False
            assert snap_child["fsm_state"] == FsmState.SESSION_ACTIVE.value

            # C) Parent Confirm -> arrival becomes PARENT_CONFIRMED
            act_parent = demo_client.post(
                "/api/v1/demo/actions",
                headers=demo_headers,
                json={"action": "confirm_parent"},
            )
            assert act_parent.status_code == 200
            snap_parent = demo_client.get("/api/v1/sessions/active").json()
            assert snap_parent["arrival_status"] == ArrivalStatus.PARENT_CONFIRMED.value
            assert snap_parent["identity_verified"] is True

            # D) Trigger Device Disconnection -> exception appears
            act_disc = demo_client.post(
                "/api/v1/demo/actions",
                headers=demo_headers,
                json={"action": "disconnect_device"},
            )
            assert act_disc.status_code == 200
            disc_ctx = act_disc.json()["context"]
            disc_exc = next(
                (
                    ex
                    for ex in disc_ctx["open_exceptions"]
                    if ex["code"] in {"DEVICE_DISCONNECTED", "ADAPTER_DISCONNECTED"}
                ),
                None,
            )
            assert disc_exc is not None

            # E) Resolve an exception -> timeline & decisions update
            res_exc = demo_client.post(
                f"/api/v1/intelligence/exceptions/{disc_exc['id']}/decide",
                headers=demo_headers,
                json={"decision": "RESOLVED", "note": "demo_resolved"},
            )
            assert res_exc.status_code == 200
            assert res_exc.json()["exception"]["status"] == "RESOLVED"
            audit_logs = demo_client.get("/api/v1/audit-logs").json()
            assert len(audit_logs) >= 1

            # F) Reset Demo wipes sandbox mutations and restores fresh sample state
            pol_mut = demo_client.put(
                "/api/v1/intelligence/policies",
                headers=demo_headers,
                json={"arrival_confirm_timeout_sec": 777},
            )
            assert pol_mut.status_code == 200

            reset_resp = demo_client.post("/api/v1/auth/demo/reset", headers=demo_headers)
            assert reset_resp.status_code == 200
            reset_headers = {"X-CSRF-Token": reset_resp.json()["csrf_token"]}
            ctx_reset = demo_client.get("/api/v1/intelligence/context").json()
            assert ctx_reset["policy"]["arrival_confirm_timeout_sec"] == 300
            snap_reset = demo_client.get("/api/v1/sessions/active").json()
            assert snap_reset["arrival_status"] == ArrivalStatus.DOOR_OPEN_DETECTED.value

            # G) Exit Demo destroys sandbox cleanly
            out = demo_client.post("/api/v1/auth/logout", headers=reset_headers)
            assert out.status_code == 200
            assert demo_client.get("/api/v1/auth/me").status_code == 401

        # 4. Confirm real household database remained completely untouched!
        real_hh = admin_client.get("/api/v1/household/overview").json()
        assert real_hh["household"]["name"] == "Private Real Family Sanctuary"
        real_accts = admin_client.get("/api/v1/auth/accounts").json()
        assert {a["username"] for a in real_accts} == {"real-parent-admin"}
