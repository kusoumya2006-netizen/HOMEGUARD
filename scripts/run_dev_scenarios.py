"""Safe, deterministic local development scenario runner (isolated ephemeral storage)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from homeguard.adapters.door.models import AdapterHealthState  # noqa: E402
from homeguard.app import create_app  # noqa: E402
from homeguard.config.settings import (  # noqa: E402
    AppSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode  # noqa: E402

_SCENARIO_ADMIN_USER = "parent"
# Ephemeral non-production credential scoped strictly to this isolated temporary run.
_SCENARIO_ADMIN_PASS = "HomeguardScenario!2026"


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    """Outcome summary for a single deterministic development scenario."""

    name: str
    passed: bool
    detail: str


def _build_isolated_settings(data_dir: Path) -> HomeguardSettings:
    return HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(
            data_dir=data_dir,
            storage_monitor_enabled=False,
        ),
        security=SecuritySettings(
            dev_bootstrap_admin_username=_SCENARIO_ADMIN_USER,
            dev_bootstrap_admin_password=_SCENARIO_ADMIN_PASS,
        ),
    )


def _login_with_csrf(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": _SCENARIO_ADMIN_USER, "password": _SCENARIO_ADMIN_PASS},
    )
    if resp.status_code != 200:
        raise AssertionError(f"Scenario login failed: {resp.status_code}")
    return {"X-CSRF-Token": str(resp.json()["csrf_token"])}


def _start_door_session(
    client: TestClient,
    headers: dict[str, str],
    *,
    external_id: str,
    reset_cooldown: bool = True,
    debounce_wait_sec: float = 0.8,
) -> str:
    if reset_cooldown:
        cd_resp = client.post(
            "/dev/simulator/door/cooldown",
            json={"door_id": "front_door", "active_session": False, "reset_cooldown": True},
        )
        assert cd_resp.status_code == 200
    if debounce_wait_sec > 0:
        time.sleep(debounce_wait_sec)
    open_resp = client.post(
        "/dev/simulator/door/event",
        json={
            "door_id": "front_door",
            "event_type": "DOOR_OPENED",
            "door_state": "OPEN",
            "external_event_id": external_id,
        },
    )
    assert open_resp.status_code == 200, open_resp.text
    assert open_resp.json()["disposition"] == "EMITTED"
    snap = client.get("/api/v1/sessions/active", headers=headers)
    assert snap.status_code == 200
    sid = str(snap.json()["session_id"])
    assert snap.json()["fsm_state"] == "ARRIVAL_CONFIRMATION"
    assert snap.json()["arrival_status"] == "DOOR_OPEN_DETECTED"
    return sid


def run_all_scenarios(*, base_dir: Path | None = None) -> list[ScenarioResult]:
    """Execute all 9 deterministic development scenarios against isolated temporary storage."""
    results: list[ScenarioResult] = []
    temp_ctx: tempfile.TemporaryDirectory[str] | None = None
    if base_dir is None:
        temp_ctx = tempfile.TemporaryDirectory(prefix="homeguard-scenarios-")
        root_dir = Path(temp_ctx.name)
    else:
        root_dir = base_dir
        root_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

    data_dir = root_dir / "isolated_dev_data"
    settings = _build_isolated_settings(data_dir)

    try:
        app1 = create_app(settings)
        with TestClient(app1) as client:
            headers = _login_with_csrf(client)

            # 1. Successful arrival
            sid1 = _start_door_session(
                client,
                headers,
                external_id="scen-open-1",
                reset_cooldown=False,
                debounce_wait_sec=0.0,
            )
            results.append(
                ScenarioResult(
                    name="successful_arrival",
                    passed=True,
                    detail=f"session={sid1} DOOR_OPEN_DETECTED -> ARRIVAL_CONFIRMATION",
                )
            )

            # 2. Parent verification (child check-in alone stays unverified)
            child_resp = client.post(
                "/dev/simulator/arrival/confirm-child",
                json={"confirmation_source": "SCENARIO_CHILD_SIM"},
            )
            assert child_resp.status_code == 200
            assert child_resp.json()["identity_verified"] is False
            parent_resp = client.post(
                f"/api/v1/sessions/{sid1}/confirm-arrival",
                headers=headers,
                json={},
            )
            assert parent_resp.status_code == 200
            assert parent_resp.json()["arrival_status"] == "PARENT_CONFIRMED"
            assert parent_resp.json()["identity_verified"] is True
            results.append(
                ScenarioResult(
                    name="parent_verification",
                    passed=True,
                    detail="CHILD_SELF_CONFIRMED unverified -> PARENT_CONFIRMED verified",
                )
            )

            # 3. Routine completion (mix CHILD_REPORTED + PARENT_VERIFIED -> SESSION_COMPLETE)
            snap1 = client.get("/api/v1/sessions/active", headers=headers).json()
            steps = [s["step_id"] for s in snap1["steps"]]
            assert len(steps) == 3
            child_task = client.post("/dev/simulator/session/complete-task", json={})
            assert child_task.status_code == 200
            assert child_task.json()["verification_status"] == "CHILD_REPORTED"
            for sid_step in steps[1:]:
                ov = client.post(
                    f"/api/v1/sessions/{sid1}/steps/{sid_step}/override",
                    headers=headers,
                    json={"verification_status": "PARENT_VERIFIED", "reason": "scenario_check"},
                )
                assert ov.status_code == 200
            post_snap = client.get("/api/v1/sessions/active", headers=headers).json()
            assert post_snap["fsm_state"] == "IDLE"
            assert post_snap["ended_at_utc"] is not None
            results.append(
                ScenarioResult(
                    name="routine_completion",
                    passed=True,
                    detail="Completed 3 steps (CHILD_REPORTED + PARENT_VERIFIED) -> IDLE",
                )
            )

            # 4. Help request and resolution
            sid2 = _start_door_session(client, headers, external_id="scen-open-2")
            assert (
                client.post(
                    "/dev/simulator/arrival/confirm-child",
                    json={"confirmation_source": "SCENARIO_CHILD_SIM"},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    f"/api/v1/sessions/{sid2}/confirm-arrival",
                    headers=headers,
                    json={},
                ).status_code
                == 200
            )
            help_req = client.post(
                "/dev/simulator/safety/help",
                json={"reason": "scenario_help_check"},
            )
            assert help_req.status_code == 200
            assert help_req.json()["fsm_state"] == "HELP_INTERRUPT"
            help_res = client.post("/dev/simulator/safety/help/resolve")
            assert help_res.status_code == 200
            assert help_res.json()["fsm_state"] == "SESSION_ACTIVE"
            assert help_res.json()["routine_paused"] is False
            results.append(
                ScenarioResult(
                    name="help_request",
                    passed=True,
                    detail=f"session={sid2} HELP_INTERRUPT triggered and resolved",
                )
            )

            # 5. Voice simulation (prompt, negative, silence, ASR fallback, positive CHILD_REPORTED)
            voice_prompt = client.get(f"/dev/simulator/voice/prompt?session_id={sid2}")
            assert voice_prompt.status_code == 200
            assert voice_prompt.json()["step_id"] == steps[0]

            voice_no = client.post(
                "/dev/simulator/voice/turn",
                json={"session_id": sid2, "utterance": "no not yet"},
            )
            assert voice_no.status_code == 200
            assert voice_no.json()["buffer_zeroized"] is True
            assert voice_no.json()["verification_status"] != "CHILD_REPORTED"

            voice_silence = client.post(
                "/dev/simulator/voice/turn",
                json={"session_id": sid2, "simulate_silence": True},
            )
            assert voice_silence.status_code == 200
            assert voice_silence.json()["buffer_zeroized"] is True
            assert voice_silence.json()["verification_status"] != "CHILD_REPORTED"

            voice_asr_fail = client.post(
                "/dev/simulator/voice/turn",
                json={"session_id": sid2, "simulate_stt_failure": True},
            )
            assert voice_asr_fail.status_code == 200
            assert voice_asr_fail.json()["status"] == "asr_failed"
            assert voice_asr_fail.json()["buffer_zeroized"] is True

            voice_yes = client.post(
                "/dev/simulator/voice/turn",
                json={"session_id": sid2, "utterance": "yes I finished it"},
            )
            assert voice_yes.status_code == 200
            assert voice_yes.json()["status"] == "child_reported_completed"
            assert voice_yes.json()["verification_status"] == "CHILD_REPORTED"
            assert voice_yes.json()["buffer_zeroized"] is True
            results.append(
                ScenarioResult(
                    name="voice_simulation",
                    passed=True,
                    detail=(
                        f"session={sid2} prompt, negative/silence/ASR fallbacks, "
                        "and CHILD_REPORTED verified with buffer zeroization"
                    ),
                )
            )

            # 6. Emergency simulation (ack silences alarm, step-up + clear required)
            em_trig = client.post(
                "/dev/simulator/safety/emergency",
                json={"hold_duration_ms": 3400},
            )
            assert em_trig.status_code == 200
            assert em_trig.json()["active"] is True
            alert_id = str(em_trig.json()["alert_id"])
            ack_resp = client.post(
                f"/api/v1/alerts/{alert_id}/ack-emergency",
                headers=headers,
            )
            assert ack_resp.status_code == 200
            assert ack_resp.json()["alarm_silenced"] is True
            assert ack_resp.json()["emergency_active"] is True
            step_up = client.post(
                "/api/v1/auth/step-up",
                headers=headers,
                json={"password": _SCENARIO_ADMIN_PASS},
            )
            assert step_up.status_code == 200
            clr_resp = client.post(
                f"/api/v1/alerts/{alert_id}/clear-emergency",
                headers=headers,
                json={},
            )
            assert clr_resp.status_code == 200
            assert clr_resp.json()["emergency_active"] is False
            results.append(
                ScenarioResult(
                    name="emergency_simulation",
                    passed=True,
                    detail="Emergency ack kept active; cleared only via step-up + clear",
                )
            )

            # 6. Adapter offline and recovery
            adapter = app1.state.door_adapter
            assert adapter._watchdog._last_heartbeat_mono_sec is not None
            adapter._watchdog._last_heartbeat_mono_sec -= 301.0
            offline_state = client.get("/dev/simulator/door/state/front_door").json()
            assert offline_state["health_state"] == "OFFLINE"
            refused = client.post(
                "/dev/simulator/door/event",
                json={
                    "door_id": "front_door",
                    "event_type": "DOOR_OPENED",
                    "door_state": "OPEN",
                    "external_event_id": "scen-offline-refuse",
                },
            )
            assert refused.status_code == 503
            hb = client.post("/dev/simulator/door/heartbeat", json={})
            assert hb.status_code == 200
            healthy_state = client.get("/dev/simulator/door/state/front_door").json()
            assert healthy_state["health_state"] == AdapterHealthState.HEALTHY.value
            results.append(
                ScenarioResult(
                    name="adapter_offline_and_recovery",
                    passed=True,
                    detail="OFFLINE rejected event (503); explicit heartbeat restored HEALTHY",
                )
            )

            # 8 (pre-restart): Routine CRUD (Create, Edit, Reorder, Historical 409 & Safe Delete)
            created = client.post(
                "/api/v1/routines/routine-demo-arrival/steps",
                headers=headers,
                json={
                    "step_id": "step-scenario-custom",
                    "step_order": 4,
                    "title": "Hang backpack tag",
                    "prompt_template": "Hang your tag on the hook.",
                    "verification_mode": "PARENT_VERIFIED",
                },
            )
            assert created.status_code == 200
            edited = client.post(
                "/api/v1/routines/routine-demo-arrival/steps",
                headers=headers,
                json={
                    "step_id": "step-scenario-custom",
                    "step_order": 4,
                    "title": "Hang coat and tag",
                    "prompt_template": "Hang coat and tag neatly.",
                    "verification_mode": "PARENT_VERIFIED",
                },
            )
            assert edited.status_code == 200
            routines = client.get("/api/v1/routines", headers=headers).json()
            step_ids = [s["id"] for s in routines[0]["steps"]]
            assert step_ids[-1] == "step-scenario-custom"
            reordered_ids = [step_ids[0], step_ids[1], step_ids[3], step_ids[2]]
            reordered = client.post(
                "/api/v1/routines/routine-demo-arrival/steps/reorder",
                headers=headers,
                json={"step_ids": reordered_ids},
            )
            assert reordered.status_code == 200
            blocked_del = client.delete(
                f"/api/v1/routines/routine-demo-arrival/steps/{steps[0]}",
                headers=headers,
            )
            assert blocked_del.status_code == 409
            deleted = client.delete(
                "/api/v1/routines/routine-demo-arrival/steps/step-scenario-custom",
                headers=headers,
            )
            assert deleted.status_code == 200
            results.append(
                ScenarioResult(
                    name="routine_crud",
                    passed=True,
                    detail="Create, edit, reorder, 409 historical protection, and delete verified",
                )
            )

            # 7a. Start Session #3 before restart
            sid3 = _start_door_session(client, headers, external_id="scen-open-3")
            assert sid3 not in (sid1, sid2)

        # 7b. Restart app against same isolated directory & verify preserved history
        app2 = create_app(settings)
        with TestClient(app2) as client2:
            headers2 = _login_with_csrf(client2)
            assert client2.get("/readyz").status_code == 200
            snap_after_restart = client2.get("/api/v1/sessions/active", headers=headers2).json()
            assert snap_after_restart["session_id"] == sid3
            sess1_rec = app2.state.session_repository.get_session(sid1)
            assert sess1_rec is not None and sess1_rec.fsm_state.value == "SESSION_COMPLETE"
            audits: list[dict[str, Any]] = client2.get(
                "/api/v1/audit-logs?limit=100",
                headers=headers2,
            ).json()
            actions = {entry["action"] for entry in audits}
            assert {
                "CONFIRM_ARRIVAL",
                "CLEAR_EMERGENCY",
                "ROUTINE_STEP_UPSERT",
                "ROUTINE_STEPS_REORDERED",
                "ROUTINE_STEP_DELETED",
            }.issubset(actions)
            results.append(
                ScenarioResult(
                    name="multiple_sessions",
                    passed=True,
                    detail=f"Multiple sessions ({sid1}, {sid2}, {sid3}) & audit history persisted",
                )
            )
    finally:
        if temp_ctx is not None:
            temp_ctx.cleanup()

    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run HOMEGUARD deterministic development scenarios against isolated storage.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print structured JSON summary instead of plain lines.",
    )
    args = parser.parse_args(argv)
    results = run_all_scenarios()
    if args.json:
        print(json.dumps([asdict(item) for item in results], indent=2))
    else:
        for item in results:
            status_label = "PASS" if item.passed else "FAIL"
            print(f"[{status_label}] {item.name}: {item.detail}")
    return 0 if all(item.passed for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
