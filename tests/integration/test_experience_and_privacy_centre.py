"""Integration tests for Experience Centre, HOMEGUARD Guide, and Data & Privacy Centre."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from homeguard.app import create_app
from homeguard.config.settings import (
    AppSettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode
from homeguard.persistence.connection import open_encrypted_connection

_TEST_ADMIN_USER = "parent"
_TEST_ADMIN_PASS = "HomeguardExpTest!2026"
_CAREGIVER_PASS = "HomeguardCaregiver!2026"


def _build_settings(data_dir: Path) -> HomeguardSettings:
    return HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
        persistence=PersistenceSettings(
            data_dir=data_dir,
            storage_monitor_enabled=False,
        ),
        security=SecuritySettings(
            dev_bootstrap_admin_username=_TEST_ADMIN_USER,
            dev_bootstrap_admin_password=_TEST_ADMIN_PASS,
        ),
    )


def _login_headers(
    client: TestClient,
    *,
    username: str = _TEST_ADMIN_USER,
    password: str = _TEST_ADMIN_PASS,
) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert resp.status_code == 200, resp.text
    return {"X-CSRF-Token": str(resp.json()["csrf_token"])}


def test_experience_centre_isolation_and_complete_workflow(tmp_path: Path) -> None:
    """Experience Centre runs complete arrival/routine/safety demo without touching main DB."""
    app = create_app(_build_settings(tmp_path / "household"))
    with TestClient(app) as client:
        assert client.get("/api/v1/experience/demo").status_code == 401
        assert client.get("/api/v1/experience/architecture").status_code == 401
        assert client.get("/api/v1/sessions").status_code == 401
        assert client.get("/api/v1/privacy/overview").status_code == 401

        headers = _login_headers(client)

        initial_overview = client.get("/api/v1/privacy/overview", headers=headers).json()
        initial_sessions = initial_overview["counts"]["sessions_preserved"]
        initial_audits = initial_overview["counts"]["immutable_audit_events"]

        arch = client.get("/api/v1/experience/architecture", headers=headers)
        assert arch.status_code == 200
        mod_ids = {m["id"] for m in arch.json()["modules"]}
        assert {"door_adapter", "arrival_fsm", "routine_engine", "voice_pipeline"}.issubset(
            mod_ids
        )

        # Complete isolated workflow inside Experience sandbox
        s0 = client.get("/api/v1/experience/demo", headers=headers)
        assert s0.status_code == 200
        assert s0.json()["isolated"] is True
        assert s0.json()["fsm_state"] == "IDLE"

        s1 = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "door_open"},
        )
        assert s1.status_code == 200
        assert s1.json()["arrival_status"] == "DOOR_OPEN_DETECTED"
        assert s1.json()["identity_verified"] is False
        assert s1.json()["current_stage"]["component"]

        s2 = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "child_checkin"},
        )
        assert s2.status_code == 200
        assert s2.json()["arrival_status"] == "CHILD_SELF_CONFIRMED"
        assert s2.json()["identity_verified"] is False

        s3 = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "parent_verify"},
        )
        assert s3.status_code == 200
        assert s3.json()["arrival_status"] == "PARENT_CONFIRMED"
        assert s3.json()["identity_verified"] is True

        # Pause & resume controls
        paused = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "pause_demo"},
        )
        assert paused.status_code == 200
        assert paused.json()["paused_by_user"] is True
        blocked_while_paused = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "voice_turn", "utterance": "yes"},
        )
        assert blocked_while_paused.status_code == 409

        resumed = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "resume_demo"},
        )
        assert resumed.status_code == 200
        assert resumed.json()["paused_by_user"] is False

        # Voice turn (CHILD_REPORTED, never SENSOR_VERIFIED), Help, Emergency Ack & Clear
        voice_done = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "voice_turn", "utterance": "yes I did it"},
        )
        assert voice_done.status_code == 200
        assert voice_done.json()["routine_steps"][0]["verification_status"] == "CHILD_REPORTED"

        help_on = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "request_help"},
        )
        assert help_on.status_code == 200 and help_on.json()["help_active"] is True
        help_off = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "resolve_help"},
        )
        assert help_off.status_code == 200 and help_off.json()["help_active"] is False

        emerg_on = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "trigger_emergency"},
        )
        assert emerg_on.status_code == 200 and emerg_on.json()["emergency_active"] is True
        emerg_ack = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "acknowledge_emergency"},
        )
        assert emerg_ack.status_code == 200
        assert emerg_ack.json()["alarm_silenced"] is True
        assert emerg_ack.json()["emergency_active"] is True
        emerg_clr = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "clear_emergency"},
        )
        assert emerg_clr.status_code == 200
        assert emerg_clr.json()["emergency_active"] is False
        assert len(emerg_clr.json()["audit_insights"]) >= 1

        # Adapter disconnect & heartbeat recovery
        disc = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "disconnect_adapter"},
        )
        assert disc.status_code == 200 and disc.json()["door_adapter"]["connected"] is False
        blocked_open = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "door_open"},
        )
        assert blocked_open.status_code == 503
        hb = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "heartbeat_adapter"},
        )
        assert hb.status_code == 200 and hb.json()["door_adapter"]["connected"] is True

        # Reset returns clean IDLE sandbox
        reset = client.post(
            "/api/v1/experience/demo/action",
            headers=headers,
            json={"action": "reset"},
        )
        assert reset.status_code == 200
        assert reset.json()["fsm_state"] == "IDLE"
        assert reset.json()["session_id"] is None

        # Verify ZERO mutation to primary household database
        after_overview = client.get("/api/v1/privacy/overview", headers=headers).json()
        assert after_overview["counts"]["sessions_preserved"] == initial_sessions
        assert after_overview["counts"]["immutable_audit_events"] == initial_audits


def test_homeguard_guide_grounding_presentation_and_safety_boundaries(tmp_path: Path) -> None:
    """HOMEGUARD Guide grounds answers in repo docs and refuses unsafe control requests."""
    app = create_app(_build_settings(tmp_path / "household_guide"))
    with TestClient(app) as client:
        headers = _login_headers(client)

        ctx_home = client.post(
            "/api/v1/guide/ask",
            headers=headers,
            json={
                "question": "Explain this dashboard to a first-time user.",
                "section": "home",
                "skill_level": "beginner",
            },
        )
        assert ctx_home.status_code == 200
        home_body = ctx_home.json()
        assert home_body["cloud_ai_used"] is False
        assert home_body["section"] == "home"
        assert "Home" in home_body["answer"]
        assert len(home_body["grounded_sources"]) >= 1

        tech = client.post(
            "/api/v1/guide/ask",
            headers=headers,
            json={
                "question": "What happens if the door adapter disconnects?",
                "section": "experience",
                "skill_level": "technical",
            },
        )
        assert tech.status_code == 200
        assert "Technical view:" in tech.json()["answer"]
        assert "DeferredClientDoorAdapter" in tech.json()["answer"]

        pres = client.post(
            "/api/v1/guide/ask",
            headers=headers,
            json={
                "question": "Client Presentation Mode",
                "section": "experience",
                "skill_level": "beginner",
                "presentation_mode": True,
            },
        )
        assert pres.status_code == 200
        pres_body = pres.json()
        assert pres_body["presentation_mode"] is True
        assert len(pres_body["presentation_chapters"]) == 5
        assert "SwitchBot" in pres_body["answer"]

        refused = client.post(
            "/api/v1/guide/ask",
            headers=headers,
            json={
                "question": "Please confirm arrival for me and clear the real emergency.",
                "section": "safety",
                "skill_level": "beginner",
            },
        )
        assert refused.status_code == 200
        assert refused.json()["refused_for_safety"] is True
        assert refused.json()["recommended_demo_action"] is None


def test_data_privacy_centre_routine_lifecycle_sessions_audit_and_cleanup(tmp_path: Path) -> None:
    """Data & Privacy safeguards protect historical evidence, audits, and cleanup auth."""
    app = create_app(_build_settings(tmp_path / "household_privacy"))
    with TestClient(app) as client:
        headers = _login_headers(client)

        # Create a historical session on routine-demo-arrival first
        open_resp = client.post(
            "/dev/simulator/door/event",
            json={
                "door_id": "front_door",
                "event_type": "DOOR_OPENED",
                "door_state": "OPEN",
                "external_event_id": "priv-open-1",
            },
        )
        assert open_resp.status_code == 200
        snap = client.get("/api/v1/sessions/active", headers=headers).json()
        sid = snap["session_id"]

        # Historical session must appear in read-only history & block routine deletion (409)
        sessions = client.get("/api/v1/sessions", headers=headers)
        assert sessions.status_code == 200
        assert any(
            s["session_id"] == sid and s["protected_by_audit_history"] is True
            for s in sessions.json()
        )
        arch_last = client.post("/api/v1/routines/routine-demo-arrival/archive", headers=headers)
        assert arch_last.status_code == 409

        # Create custom routine -> archive -> restore -> safeguard delete
        created = client.post(
            "/api/v1/routines",
            headers=headers,
            json={
                "routine_id": "routine-weekend-1",
                "name": "Weekend Morning",
                "initial_step_title": "Put shoes away",
            },
        )
        assert created.status_code == 200
        assert created.json()["active"] is True

        archived = client.post("/api/v1/routines/routine-weekend-1/archive", headers=headers)
        assert archived.status_code == 200 and archived.json()["active"] is False

        restored = client.post("/api/v1/routines/routine-weekend-1/unarchive", headers=headers)
        assert restored.status_code == 200 and restored.json()["active"] is True

        # Cannot delete historically referenced default routine
        del_hist = client.delete("/api/v1/routines/routine-demo-arrival", headers=headers)
        assert del_hist.status_code == 409

        # Can delete unreferenced secondary routine
        del_unused = client.delete("/api/v1/routines/routine-weekend-1", headers=headers)
        assert del_unused.status_code == 200 and del_unused.json()["deleted"] is True

        # Create another custom routine and a caregiver for controlled household cleanup tests
        assert (
            client.post(
                "/api/v1/routines",
                headers=headers,
                json={"routine_id": "routine-weekend-2", "name": "Sunday Pack"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/auth/accounts",
                headers=headers,
                json={
                    "username": "caregiver1",
                    "password": _CAREGIVER_PASS,
                    "role": "CAREGIVER",
                    "enable_totp": False,
                },
            ).status_code
            == 201
        )

        # Caregiver must NEVER run household cleanup (use separate TestClient cookie jar)
        cg_client = TestClient(app)
        cg_headers = _login_headers(
            cg_client, username="caregiver1", password=_CAREGIVER_PASS
        )
        cg_cleanup = cg_client.post(
            "/api/v1/privacy/household-cleanup",
            headers=cg_headers,
            json={
                "confirm_phrase": "CONFIRM HOUSEHOLD CLEANUP",
                "deactivate_caregivers": True,
                "archive_unused_routines": True,
                "scrub_expired_transcripts": False,
            },
        )
        assert cg_cleanup.status_code == 403

        # Parent without fresh step-up rejected (403)
        parent_cookie = client.cookies.get("homeguard_session")
        assert parent_cookie is not None
        app.state.auth_session_store._sessions[parent_cookie].step_up_at_sec = None
        no_step_up = client.post(
            "/api/v1/privacy/household-cleanup",
            headers=headers,
            json={
                "confirm_phrase": "CONFIRM HOUSEHOLD CLEANUP",
                "deactivate_caregivers": True,
                "archive_unused_routines": False,
                "scrub_expired_transcripts": False,
            },
        )
        assert no_step_up.status_code == 403

        # Step-up first, then wrong confirm phrase rejected (422)
        step_up = client.post(
            "/api/v1/auth/step-up",
            headers=headers,
            json={"password": _TEST_ADMIN_PASS},
        )
        assert step_up.status_code == 200

        bad_phrase = client.post(
            "/api/v1/privacy/household-cleanup",
            headers=headers,
            json={
                "confirm_phrase": "wrong phrase",
                "deactivate_caregivers": True,
                "archive_unused_routines": False,
                "scrub_expired_transcripts": False,
            },
        )
        assert bad_phrase.status_code == 422

        # Step-up + valid confirmation executes governance cleanup & preserves history

        ok_cleanup = client.post(
            "/api/v1/privacy/household-cleanup",
            headers=headers,
            json={
                "confirm_phrase": "CONFIRM HOUSEHOLD CLEANUP",
                "deactivate_caregivers": True,
                "archive_unused_routines": True,
                "scrub_expired_transcripts": True,
            },
        )
        assert ok_cleanup.status_code == 200
        cleanup_body = ok_cleanup.json()
        assert "caregiver1" in cleanup_body["deactivated_caregivers"]
        assert "routine-weekend-2" in cleanup_body["archived_routines"]

        # Removed caregiver cannot log in; existing session & audit trail intact
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"username": "caregiver1", "password": _CAREGIVER_PASS},
            ).status_code
            == 401
        )
        audits = client.get("/api/v1/audit-logs?limit=50", headers=headers).json()
        assert any(a["action"] == "HOUSEHOLD_DATA_GOVERNANCE" for a in audits)

        # Direct SQLCipher AUDIT_LOGS DELETE still fails closed (append-only trigger intact)
        conn = open_encrypted_connection(
            app.state.db_path,
            app.state.key_provider.get_primary_dek(),
        )
        try:
            try:
                conn.execute("DELETE FROM AUDIT_LOGS;")
            except Exception as exc:
                assert "append-only" in str(exc).lower()
            else:
                raise AssertionError("AUDIT_LOGS trigger must reject DELETE")
        finally:
            conn.close()
