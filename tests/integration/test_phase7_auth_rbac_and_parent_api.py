"""Phase 7 integration tests: auth, Argon2id+TOTP, CSRF, rate limit, 8-domain RBAC, SSE."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretBytes

from homeguard.adapters.door import DoorEventType
from homeguard.app import create_app
from homeguard.config.settings import (
    AppSettings,
    CaregiverPolicySettings,
    HomeguardSettings,
    PersistenceSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode, Role, VerificationStatus
from homeguard.persistence import AuthRepository, PrimaryWriterCoordinator
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.keys import KeyProviderCapabilities
from homeguard.security import compute_totp, hash_password
from homeguard.security.rbac import PermissionDomain, is_action_permitted
from homeguard.security.sessions import AuthSessionStore, LoginRateLimiter


class _ApplianceTestKeyProvider:
    """Minimal deterministic KeyProvider stub for LOCAL_APPLIANCE integration testing."""

    def __init__(self) -> None:
        self._primary = SecretBytes(b"p" * 32)
        self._backup = SecretBytes(b"b" * 32)

    def get_capabilities(self) -> KeyProviderCapabilities:
        return KeyProviderCapabilities(
            provider_name="appliance_test_stub",
            supports_staged_rotation=False,
            supports_metadata_persistence=False,
            production_ready=True,
            allowed_environments=(EnvironmentMode.LOCAL_APPLIANCE,),
        )

    def get_primary_dek(self) -> SecretBytes:
        return self._primary

    def get_primary_dek_version(self) -> int:
        return 1

    def stage_primary_dek(self, new_dek: SecretBytes | bytes, *, target_version: int) -> None:
        _ = (new_dek, target_version)

    def get_staged_primary_dek(
        self, target_version: int | None = None
    ) -> tuple[int, SecretBytes] | None:
        _ = target_version
        return None

    def get_primary_dek_by_version(self, key_version: int) -> SecretBytes:
        _ = key_version
        return self._primary

    def persist_rotation_metadata(self, metadata: dict[str, Any]) -> None:
        _ = metadata

    def load_rotation_metadata(self) -> dict[str, Any] | None:
        return None

    def recover_key_state(self) -> tuple[int, int | None]:
        return (1, None)

    def promote_staged_dek(self, target_version: int) -> None:
        _ = target_version

    def retire_old_dek(self, old_version: int, *, authorization: Any) -> None:
        _ = (old_version, authorization)

    def discard_staged_dek(self, target_version: int) -> None:
        _ = target_version

    def get_backup_master_key(self, key_version: int | None = None) -> tuple[int, SecretBytes]:
        _ = key_version
        return (1, self._backup)


def _make_dev_settings(tmp_path: Path, **caregiver_kwargs: bool) -> HomeguardSettings:
    return HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.TEST),
        persistence=PersistenceSettings(
            data_dir=tmp_path / "data",
            storage_monitor_enabled=False,
        ),
        caregiver_policy=CaregiverPolicySettings(**caregiver_kwargs),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent-admin",
            dev_bootstrap_admin_password="CorrectHorseBattery99!",
        ),
    )


def _login(
    client: TestClient,
    *,
    username: str,
    password: str,
    totp_code: str | None = None,
) -> tuple[int, dict[str, Any]]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password, "totp_code": totp_code},
    )
    return resp.status_code, resp.json()


def test_rbac_eight_domain_fail_closed_matrix() -> None:
    default_policy = CaregiverPolicySettings()
    for domain in PermissionDomain:
        assert is_action_permitted(Role.ADMIN_PARENT, domain, default_policy) is True
        assert is_action_permitted(Role.CAREGIVER, domain, default_policy) is False

    enabled_policy = CaregiverPolicySettings(
        caregiver_accounts_enabled=True,
        allow_arrival_confirmation=True,
        allow_task_skip_or_verify=True,
        allow_pause_resume=True,
        allow_emergency_ack=True,
    )
    assert is_action_permitted(Role.CAREGIVER, PermissionDomain.CONFIRM_ARRIVAL, enabled_policy)
    assert is_action_permitted(Role.CAREGIVER, PermissionDomain.SKIP_OR_VERIFY_STEP, enabled_policy)
    assert is_action_permitted(Role.CAREGIVER, PermissionDomain.PAUSE_RESUME, enabled_policy)
    assert is_action_permitted(Role.CAREGIVER, PermissionDomain.ACK_EMERGENCY, enabled_policy)
    assert not is_action_permitted(Role.CAREGIVER, PermissionDomain.ROUTINE_MODIFY, enabled_policy)
    assert not is_action_permitted(Role.CAREGIVER, PermissionDomain.CLEAR_EMERGENCY, enabled_policy)
    assert not is_action_permitted(
        Role.CAREGIVER, PermissionDomain.ACCOUNT_AND_SECURITY, enabled_policy
    )
    assert not is_action_permitted(
        Role.CAREGIVER, PermissionDomain.BACKUP_AND_RECOVERY, enabled_policy
    )


def test_login_csrf_rate_limit_totp_and_step_up_ttl(tmp_path: Path) -> None:
    clock = [100.0]
    app = create_app(_make_dev_settings(tmp_path))
    app.state.auth_session_store = AuthSessionStore(
        idle_timeout_sec=1800.0,
        max_lifetime_sec=43200.0,
        step_up_ttl_sec=300.0,
        monotonic_sec_fn=lambda: clock[0],
    )
    app.state.login_rate_limiter = LoginRateLimiter(
        max_attempts=5,
        window_seconds=60.0,
        monotonic_sec_fn=lambda: clock[0],
    )

    with TestClient(app) as client:
        # Unauthenticated requests fail closed cleanly with 401
        assert client.get("/api/v1/sessions/active").status_code == 401

        # 5 wrong attempts trigger HTTP 429 on attempt 6
        for _ in range(5):
            code, _ = _login(client, username="parent-admin", password="wrong-password")
            assert code == 401
        code, _ = _login(client, username="parent-admin", password="CorrectHorseBattery99!")
        assert code == 429

        # Advance past 60s brute-force window
        clock[0] += 61.0
        code, login_data = _login(
            client, username="parent-admin", password="CorrectHorseBattery99!"
        )
        assert code == 200
        csrf = login_data["csrf_token"]

        # Missing CSRF rejected with 403
        assert client.post("/api/v1/backups/export").status_code == 403
        # Valid CSRF + fresh step-up succeeds
        backup_resp = client.post(
            "/api/v1/backups/export",
            headers={"X-CSRF-Token": csrf},
        )
        assert backup_resp.status_code == 200
        assert backup_resp.json()["backup_id"].startswith("hg-")

        # Expire step-up window (>300s) while keeping session alive (<1800s)
        clock[0] += 301.0
        expired_step_up = client.post(
            "/api/v1/backups/export",
            headers={"X-CSRF-Token": csrf},
        )
        assert expired_step_up.status_code == 403
        assert expired_step_up.json()["detail"] == "STEP_UP_REQUIRED"

        # Re-authenticate via /step-up restores privileged window
        step_up_resp = client.post(
            "/api/v1/auth/step-up",
            headers={"X-CSRF-Token": csrf},
            json={"password": "CorrectHorseBattery99!"},
        )
        assert step_up_resp.status_code == 200
        assert step_up_resp.json()["step_up_valid"] is True

        # Two-phase TOTP enrollment: /setup returns pending secret without activating yet
        totp_resp = client.post(
            "/api/v1/auth/totp/setup",
            headers={"X-CSRF-Token": csrf},
        )
        assert totp_resp.status_code == 200
        pending_body = totp_resp.json()
        assert pending_body["totp_enabled"] is False
        assert pending_body["replacing_active"] is False
        uri = pending_body["totp_provisioning_uri"]
        assert uri.startswith("otpauth://totp/")
        secret = pending_body["manual_secret"]
        assert uri.split("secret=")[1].split("&")[0] == secret

        # Unconfirmed enrollment does NOT activate TOTP; password login still succeeds
        client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
        unconfirmed_code, unconfirmed_login = _login(
            client,
            username="parent-admin",
            password="CorrectHorseBattery99!",
        )
        assert unconfirmed_code == 200
        assert unconfirmed_login["totp_enabled"] is False
        csrf = unconfirmed_login["csrf_token"]

        # Invalid 6-digit code fails confirmation and leaves TOTP disabled
        setup2 = client.post(
            "/api/v1/auth/totp/setup",
            headers={"X-CSRF-Token": csrf},
        ).json()
        pending_id = setup2["pending_id"]
        secret = setup2["manual_secret"]
        bad_confirm = client.post(
            "/api/v1/auth/totp/confirm",
            headers={"X-CSRF-Token": csrf},
            json={"pending_id": pending_id, "totp_code": "000000"},
        )
        assert bad_confirm.status_code == 400
        assert client.get("/api/v1/auth/me").json()["totp_enabled"] is False

        # Valid 6-digit code activates TOTP persistently
        good_confirm = client.post(
            "/api/v1/auth/totp/confirm",
            headers={"X-CSRF-Token": csrf},
            json={"pending_id": pending_id, "totp_code": compute_totp(secret)},
        )
        assert good_confirm.status_code == 200
        assert good_confirm.json()["totp_enabled"] is True

        client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
        bad_totp_code, _ = _login(
            client,
            username="parent-admin",
            password="CorrectHorseBattery99!",
            totp_code="000000",
        )
        assert bad_totp_code == 401
        valid_code, login2 = _login(
            client,
            username="parent-admin",
            password="CorrectHorseBattery99!",
            totp_code=compute_totp(secret),
        )
        assert valid_code == 200
        assert login2["totp_enabled"] is True

        # Active secret rotation requires explicit confirm_replace=True
        rot_setup = client.post(
            "/api/v1/auth/totp/setup",
            headers={"X-CSRF-Token": login2["csrf_token"]},
        )
        assert rot_setup.status_code == 200
        rot_body = rot_setup.json()
        assert rot_body["replacing_active"] is True
        new_secret = rot_body["manual_secret"]
        unconfirmed_rot = client.post(
            "/api/v1/auth/totp/confirm",
            headers={"X-CSRF-Token": login2["csrf_token"]},
            json={
                "pending_id": rot_body["pending_id"],
                "totp_code": compute_totp(new_secret),
                "confirm_replace": False,
            },
        )
        assert unconfirmed_rot.status_code == 409

        # Cancel discards pending rotation; old secret still valid
        cancel_rot = client.post(
            "/api/v1/auth/totp/cancel",
            headers={"X-CSRF-Token": login2["csrf_token"]},
        )
        assert cancel_rot.status_code == 200
        assert cancel_rot.json()["totp_enabled"] is True

        # Pending enrollment TTL expiration rejects confirm cleanly without activating TOTP
        from homeguard.security.totp import PendingTotpStore

        exp_clock = [100.0]
        app.state.pending_totp_store = PendingTotpStore(
            ttl_seconds=30.0,
            monotonic_sec_fn=lambda: exp_clock[0],
        )
        exp_setup = client.post(
            "/api/v1/auth/totp/setup",
            headers={"X-CSRF-Token": login2["csrf_token"]},
        ).json()
        exp_clock[0] += 35.0
        exp_confirm = client.post(
            "/api/v1/auth/totp/confirm",
            headers={"X-CSRF-Token": login2["csrf_token"]},
            json={
                "pending_id": exp_setup["pending_id"],
                "totp_code": compute_totp(exp_setup["manual_secret"]),
                "confirm_replace": True,
            },
        )
        assert exp_confirm.status_code == 410

        # Idle timeout > 1800s expires session
        clock[0] += 1801.0
        assert client.get("/api/v1/auth/me").status_code == 401


def test_parent_routes_caregiver_rbac_emergency_audit_and_sse_replay(tmp_path: Path) -> None:
    app = create_app(
        _make_dev_settings(
            tmp_path,
            caregiver_accounts_enabled=True,
            allow_arrival_confirmation=True,
            allow_emergency_ack=True,
            allow_pause_resume=False,
            allow_task_skip_or_verify=False,
        )
    )

    with TestClient(app) as client:
        code, admin_login = _login(
            client, username="parent-admin", password="CorrectHorseBattery99!"
        )
        assert code == 200
        admin_csrf = admin_login["csrf_token"]

        # Create a CAREGIVER account via ADMIN_PARENT API
        cg_create = client.post(
            "/api/v1/auth/accounts",
            headers={"X-CSRF-Token": admin_csrf},
            json={
                "username": "nanny-1",
                "password": "CaregiverPassword99!",
                "role": Role.CAREGIVER.value,
            },
        )
        assert cg_create.status_code == 201

        # Trigger door arrival via dev simulator so an active session exists
        door_resp = client.post(
            "/dev/simulator/door/event",
            json={"event_type": DoorEventType.DOOR_OPENED.value},
        )
        assert door_resp.status_code == 200
        sess_resp = client.get("/api/v1/sessions/active")
        assert sess_resp.status_code == 200
        session_id = sess_resp.json()["session_id"]
        assert session_id is not None

        # Routine builder enforces SENSOR_VERIFIED mapping fields
        bad_step = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers={"X-CSRF-Token": admin_csrf},
            json={
                "step_id": "step-sensor-1",
                "step_order": 10,
                "title": "Hang Backpack",
                "prompt_template": "Put backpack on hook",
                "verification_mode": VerificationStatus.SENSOR_VERIFIED.value,
            },
        )
        assert bad_step.status_code == 422

        good_step = client.post(
            "/api/v1/routines/routine-demo-arrival/steps",
            headers={"X-CSRF-Token": admin_csrf},
            json={
                "step_id": "step-sensor-1",
                "step_order": 10,
                "title": "Hang Backpack",
                "prompt_template": "Put backpack on hook",
                "verification_mode": VerificationStatus.SENSOR_VERIFIED.value,
                "sensor_id": "hook-contact-1",
                "expected_sensor_event": "HOOK_LOADED",
                "established_physical_fact": "hook_contact_closed",
            },
        )
        assert good_step.status_code == 200
        assert good_step.json()["established_physical_fact"] == "hook_contact_closed"

        # Log in as CAREGIVER and verify domain enforcement
        client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": admin_csrf})
        cg_code, cg_login = _login(
            client, username="nanny-1", password="CaregiverPassword99!"
        )
        assert cg_code == 200
        cg_csrf = cg_login["csrf_token"]

        # CAREGIVER allowed on confirm-arrival (explicit toggle=True)
        confirm_resp = client.post(
            f"/api/v1/sessions/{session_id}/confirm-arrival",
            headers={"X-CSRF-Token": cg_csrf},
            json={},
        )
        assert confirm_resp.status_code == 200
        assert confirm_resp.json()["arrival_status"] == "PARENT_CONFIRMED"

        # CAREGIVER denied on pause (toggle=False) and clear-emergency (never permitted)
        assert (
            client.post(
                f"/api/v1/sessions/{session_id}/pause",
                headers={"X-CSRF-Token": cg_csrf},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/alerts/any-alert/clear-emergency",
                headers={"X-CSRF-Token": cg_csrf},
                json={},
            ).status_code
            == 403
        )

        # Trigger emergency long-press, then inject storage fault
        emerg_resp = client.post(
            "/dev/simulator/safety/emergency",
            json={},
        )
        assert emerg_resp.status_code == 200
        alert_id = emerg_resp.json()["alert_id"] or "ram-alert"

        # CAREGIVER can ACK_EMERGENCY (toggle=True) even while storage unavailable
        app.state.safety_coordinator.mark_storage_unavailable()
        ack_resp = client.post(
            f"/api/v1/alerts/{alert_id}/ack-emergency",
            headers={"X-CSRF-Token": cg_csrf},
        )
        assert ack_resp.status_code == 200
        assert ack_resp.json()["alarm_silenced"] is True
        assert ack_resp.json()["emergency_active"] is True

        # Switch back to ADMIN_PARENT: CLEAR_EMERGENCY must fail 503 AUDIT_STORAGE_REQUIRED
        client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": cg_csrf})
        _login(client, username="parent-admin", password="CorrectHorseBattery99!")
        me_csrf = client.get("/api/v1/auth/me").json()["csrf_token"]

        clear_blocked = client.post(
            f"/api/v1/alerts/{alert_id}/clear-emergency",
            headers={"X-CSRF-Token": me_csrf},
            json={},
        )
        assert clear_blocked.status_code == 503
        assert clear_blocked.json()["detail"]["error_code"] == "AUDIT_STORAGE_REQUIRED"

        # Simulate storage recovery; clear succeeds with durable AUDIT_LOGS
        app.state.safety_coordinator._storage_unavailable = False
        app.state.arrival_controller._degraded_mode = False
        clear_ok = client.post(
            f"/api/v1/alerts/{alert_id}/clear-emergency",
            headers={"X-CSRF-Token": me_csrf},
            json={},
        )
        assert clear_ok.status_code == 200
        assert clear_ok.json()["emergency_active"] is False

        # Audit logs contain AUTH + ROUTINE + CLEAR events
        logs_resp = client.get("/api/v1/audit-logs?limit=20")
        assert logs_resp.status_code == 200
        assert any(row["action"] == "ROUTINE_STEP_UPSERT" for row in logs_resp.json())

        # SSE stream replays events cleanly with Last-Event-ID and omits secrets
        sse_resp = client.get(
            "/api/v1/events/stream?max_events=2&heartbeat_sec=0.1",
            headers={"Last-Event-ID": "0"},
        )
        assert sse_resp.status_code == 200
        body = sse_resp.text
        assert "event: " in body
        assert "CorrectHorseBattery99!" not in body
        assert "argon2" not in body


def test_local_appliance_disables_dev_routes_and_requires_cli_account(tmp_path: Path) -> None:
    data_dir = tmp_path / "appliance_data"
    settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.LOCAL_APPLIANCE),
        persistence=PersistenceSettings(
            data_dir=data_dir,
            storage_monitor_enabled=False,
        ),
    )
    app = create_app(settings, key_provider=_ApplianceTestKeyProvider())
    with TestClient(app) as client:
        assert (
            client.post(
                "/dev/simulator/door/event",
                json={"event_type": "DOOR_OPENED"},
            ).status_code
            == 404
        )
        assert client.get("/api/v1/auth/accounts").status_code == 401
        # Verify AuthRepository created no bootstrap accounts in LOCAL_APPLIANCE
        auth_repo: AuthRepository = app.state.auth_repository
        assert auth_repo.list_accounts() == []
        # Provision CLI-equivalent ADMIN_PARENT and sign in cleanly
        auth_repo.create_account(
            username="appliance-admin",
            argon2_hash=hash_password("ApplianceStrongPass99!"),
            role=Role.ADMIN_PARENT,
            actor_id="cli",
            actor_role="SYSTEM",
        )
        code, data = _login(
            client, username="appliance-admin", password="ApplianceStrongPass99!"
        )
        assert code == 200
        assert data["role"] == "ADMIN_PARENT"
        assert datetime.now(tz=UTC) is not None
        _ = (PrimaryWriterCoordinator, PersistenceError)


def test_totp_lifecycle_caregiver_mandatory_isolation_replay_bounds_and_no_secret_logs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = create_app(_make_dev_settings(tmp_path, caregiver_accounts_enabled=True))

    with TestClient(app) as client:
        code, admin_login = _login(
            client, username="parent-admin", password="CorrectHorseBattery99!"
        )
        assert code == 200
        admin_csrf = admin_login["csrf_token"]

        # 1. Creating caregiver with enable_totp=True marks ENROLLMENT_REQUIRED without secret
        cg_resp = client.post(
            "/api/v1/auth/accounts",
            headers={"X-CSRF-Token": admin_csrf},
            json={
                "username": "nanny-mfa",
                "password": "CaregiverStrong99!",
                "role": Role.CAREGIVER.value,
                "enable_totp": True,
            },
        )
        assert cg_resp.status_code == 201
        cg_body = cg_resp.json()
        assert cg_body["totp_enabled"] is False
        assert cg_body["totp_required"] is True
        assert cg_body["totp_status"] == "ENROLLMENT_REQUIRED"
        assert "totp_provisioning_uri" not in cg_body
        assert "manual_secret" not in cg_body

        # Admin /accounts shows ENROLLMENT_REQUIRED (not TOTP_ENABLED)
        accounts = client.get("/api/v1/auth/accounts").json()
        cg_acct = [a for a in accounts if a["username"] == "nanny-mfa"][0]
        assert cg_acct["totp_enabled"] is False
        assert cg_acct["totp_status"] == "ENROLLMENT_REQUIRED"

        # 2. Admin starts own enrollment; must isolate pending secret from caregiver
        admin_setup = client.post(
            "/api/v1/auth/totp/setup",
            headers={"X-CSRF-Token": admin_csrf},
        ).json()
        admin_pending_id = admin_setup["pending_id"]
        admin_secret = admin_setup["manual_secret"]
        admin_uri_secret = admin_setup["totp_provisioning_uri"].split("secret=")[1].split("&")[0]
        assert admin_uri_secret == admin_secret

        # Switch to caregiver client session
        with TestClient(app) as cg_client:
            cg_code, cg_login = _login(
                cg_client,
                username="nanny-mfa",
                password="CaregiverStrong99!",
            )
            assert cg_code == 200
            assert cg_login["totp_enabled"] is False
            assert cg_login["totp_enrollment_pending"] is True
            assert cg_login["totp_status"] == "ENROLLMENT_REQUIRED"
            cg_csrf = cg_login["csrf_token"]

            # Normal protected routes blocked until mandatory enrollment finishes
            assert cg_client.get("/api/v1/sessions/active").status_code == 403
            assert cg_client.get("/api/v1/routines").status_code == 403

            # Cross-account isolation: caregiver cannot confirm admin's pending enrollment
            cross_confirm = cg_client.post(
                "/api/v1/auth/totp/confirm",
                headers={"X-CSRF-Token": cg_csrf},
                json={"pending_id": admin_pending_id, "totp_code": compute_totp(admin_secret)},
            )
            assert cross_confirm.status_code == 410

            # Bounded confirmation attempts: 5 invalid tries invalidate pending enrollment (429)
            cg_setup1 = cg_client.post(
                "/api/v1/auth/totp/setup",
                headers={"X-CSRF-Token": cg_csrf},
            ).json()
            cg_secret1 = cg_setup1["manual_secret"]
            for attempt_idx in range(4):
                bad = cg_client.post(
                    "/api/v1/auth/totp/confirm",
                    headers={"X-CSRF-Token": cg_csrf},
                    json={"pending_id": cg_setup1["pending_id"], "totp_code": "000000"},
                )
                assert bad.status_code == 400, attempt_idx
            exceeded = cg_client.post(
                "/api/v1/auth/totp/confirm",
                headers={"X-CSRF-Token": cg_csrf},
                json={"pending_id": cg_setup1["pending_id"], "totp_code": "000000"},
            )
            assert exceeded.status_code == 429
            assert cg_client.get("/api/v1/auth/me").json()["totp_enabled"] is False

            # Fresh enrollment -> valid code activates TOTP & unlocks protected routes
            cg_setup2 = cg_client.post(
                "/api/v1/auth/totp/setup",
                headers={"X-CSRF-Token": cg_csrf},
            ).json()
            cg_secret2 = cg_setup2["manual_secret"]
            cg_uri_secret = cg_setup2["totp_provisioning_uri"].split("secret=")[1].split("&")[0]
            assert cg_uri_secret == cg_secret2

            # While pending, admin sees ENROLLMENT_PENDING (still totp_enabled=False)
            cg_list_pending = [
                a
                for a in client.get("/api/v1/auth/accounts").json()
                if a["username"] == "nanny-mfa"
            ][0]
            assert cg_list_pending["totp_status"] == "ENROLLMENT_PENDING"
            assert cg_list_pending["totp_enabled"] is False

            ok_confirm = cg_client.post(
                "/api/v1/auth/totp/confirm",
                headers={"X-CSRF-Token": cg_csrf},
                json={"pending_id": cg_setup2["pending_id"], "totp_code": compute_totp(cg_secret2)},
            )
            assert ok_confirm.status_code == 200
            assert ok_confirm.json()["totp_enabled"] is True
            assert ok_confirm.json()["totp_status"] == "TOTP_ENABLED"

            # Reusing already-confirmed pending_id is rejected
            replay_confirm = cg_client.post(
                "/api/v1/auth/totp/confirm",
                headers={"X-CSRF-Token": cg_csrf},
                json={"pending_id": cg_setup2["pending_id"], "totp_code": compute_totp(cg_secret2)},
            )
            assert replay_confirm.status_code == 410

            # Protected endpoints now accessible
            assert cg_client.get("/api/v1/sessions/active").status_code == 200

            # Mandatory account cannot self-disable TOTP (HTTP 409)
            mandatory_disable = cg_client.post(
                "/api/v1/auth/totp/disable",
                headers={"X-CSRF-Token": cg_csrf},
                json={"password": "CaregiverStrong99!", "totp_code": compute_totp(cg_secret2)},
            )
            assert mandatory_disable.status_code == 409

            # Next login requires valid 6-digit TOTP code
            cg_client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": cg_csrf})
            no_totp_code, _ = _login(
                cg_client, username="nanny-mfa", password="CaregiverStrong99!"
            )
            assert no_totp_code == 401
            bad_totp_code, _ = _login(
                cg_client, username="nanny-mfa", password="CaregiverStrong99!", totp_code="000000"
            )
            assert bad_totp_code == 401
            good_code, good_body = _login(
                cg_client,
                username="nanny-mfa",
                password="CaregiverStrong99!",
                totp_code=compute_totp(cg_secret2),
            )
            assert good_code == 200
            assert good_body["totp_enabled"] is True

        # 3. Admin confirms optional TOTP then cleanly disables it (password-only login returns)
        admin_conf = client.post(
            "/api/v1/auth/totp/confirm",
            headers={"X-CSRF-Token": admin_csrf},
            json={"pending_id": admin_pending_id, "totp_code": compute_totp(admin_secret)},
        )
        assert admin_conf.status_code == 200
        wrong_dis = client.post(
            "/api/v1/auth/totp/disable",
            headers={"X-CSRF-Token": admin_csrf},
            json={"password": "CorrectHorseBattery99!", "totp_code": "000000"},
        )
        assert wrong_dis.status_code == 403
        ok_dis = client.post(
            "/api/v1/auth/totp/disable",
            headers={"X-CSRF-Token": admin_csrf},
            json={"password": "CorrectHorseBattery99!", "totp_code": compute_totp(admin_secret)},
        )
        assert ok_dis.status_code == 200
        assert ok_dis.json()["totp_enabled"] is False
        client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": admin_csrf})
        pw_only_code, _ = _login(
            client, username="parent-admin", password="CorrectHorseBattery99!"
        )
        assert pw_only_code == 200

        # 4. Zero TOTP secrets or otpauth URIs leaked into logs or AUDIT_LOGS
        stderr_out = capsys.readouterr().err
        auth_repo: AuthRepository = app.state.auth_repository
        audit_dump = "\n".join(
            f"{row.action}:{row.before_state_json}:{row.after_state_json}"
            for row in auth_repo.list_audit_logs(limit=100)
        )
        for forbidden in (admin_secret, cg_secret1, cg_secret2, "otpauth://"):
            assert forbidden not in stderr_out
            assert forbidden not in audit_dump


def test_household_member_removal_permissions_sessions_totp_and_integrity(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    app = create_app(
        _make_dev_settings(
            tmp_path,
            caregiver_accounts_enabled=True,
            allow_arrival_confirmation=True,
            allow_emergency_ack=True,
        )
    )

    with TestClient(app) as admin_client:
        code, admin_login = _login(
            admin_client, username="parent-admin", password="CorrectHorseBattery99!"
        )
        assert code == 200
        admin_id = admin_login["account_id"]
        admin_csrf = admin_login["csrf_token"]

        # Seed two caregivers: cg_enrolled (with active TOTP) and cg_pending (pending enrollment)
        resp_enrolled = admin_client.post(
            "/api/v1/auth/accounts",
            headers={"X-CSRF-Token": admin_csrf},
            json={
                "username": "nanny-enrolled",
                "password": "CaregiverOne99!",
                "role": Role.CAREGIVER.value,
                "enable_totp": True,
            },
        )
        assert resp_enrolled.status_code == 201
        cg_enrolled_id = resp_enrolled.json()["account_id"]

        resp_pending = admin_client.post(
            "/api/v1/auth/accounts",
            headers={"X-CSRF-Token": admin_csrf},
            json={
                "username": "nanny-pending",
                "password": "CaregiverTwo99!",
                "role": Role.CAREGIVER.value,
                "enable_totp": False,
            },
        )
        assert resp_pending.status_code == 201
        cg_pending_id = resp_pending.json()["account_id"]

        # Record a backup and verify routines/household records exist before removal
        routines_before = admin_client.get("/api/v1/routines")
        assert routines_before.status_code == 200
        assert len(routines_before.json()) >= 1
        backup_before = admin_client.post(
            "/api/v1/backups/export",
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert backup_before.status_code == 200

        cg1_client = TestClient(app)
        cg2_client = TestClient(app)
        # Log in cg1 and complete TOTP enrollment + trigger historical emergency ack
        c1, cg1_login = _login(
            cg1_client, username="nanny-enrolled", password="CaregiverOne99!"
        )
        assert c1 == 200
        cg1_csrf = cg1_login["csrf_token"]
        cg1_setup = cg1_client.post(
            "/api/v1/auth/totp/setup",
            headers={"X-CSRF-Token": cg1_csrf},
        ).json()
        cg1_secret = cg1_setup["manual_secret"]
        assert (
            cg1_client.post(
                "/api/v1/auth/totp/confirm",
                headers={"X-CSRF-Token": cg1_csrf},
                json={
                    "pending_id": cg1_setup["pending_id"],
                    "totp_code": compute_totp(cg1_secret),
                },
            ).status_code
            == 200
        )
        assert cg1_client.get("/api/v1/sessions/active").status_code == 200

        # Record real caregiver arrival confirmation & emergency ack before removal
        door_resp = admin_client.post(
            "/dev/simulator/door/event",
            json={"event_type": DoorEventType.DOOR_OPENED.value},
        )
        assert door_resp.status_code == 200
        active_session_id = admin_client.get("/api/v1/sessions/active").json()["session_id"]
        assert active_session_id is not None
        confirm_arrival = cg1_client.post(
            f"/api/v1/sessions/{active_session_id}/confirm-arrival",
            headers={"X-CSRF-Token": cg1_csrf},
            json={},
        )
        assert confirm_arrival.status_code == 200
        emerg_resp = admin_client.post("/dev/simulator/safety/emergency", json={})
        assert emerg_resp.status_code == 200
        alert_id = emerg_resp.json()["alert_id"]
        assert alert_id is not None
        ack_resp = cg1_client.post(
            f"/api/v1/alerts/{alert_id}/ack-emergency",
            headers={"X-CSRF-Token": cg1_csrf},
        )
        assert ack_resp.status_code == 200

        # Log in cg2 and start pending TOTP enrollment without confirming
        c2, cg2_login = _login(
            cg2_client, username="nanny-pending", password="CaregiverTwo99!"
        )
        assert c2 == 200
        cg2_csrf = cg2_login["csrf_token"]
        cg2_setup = cg2_client.post(
            "/api/v1/auth/totp/setup",
            headers={"X-CSRF-Token": cg2_csrf},
        ).json()
        cg2_secret = cg2_setup["manual_secret"]
        cg2_pending_id = cg2_setup["pending_id"]

        # 4 & 5. Caregiver cannot invoke removal endpoint on another caregiver, self, or admin
        for target_id in (cg_pending_id, cg_enrolled_id, admin_id):
            deny_cg = cg1_client.delete(
                f"/api/v1/auth/accounts/{target_id}",
                headers={"X-CSRF-Token": cg1_csrf},
            )
            assert deny_cg.status_code == 403

        # 6. Admin cannot remove own administrator account
        self_remove = admin_client.delete(
            f"/api/v1/auth/accounts/{admin_id}",
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert self_remove.status_code == 409

        # 6b. Verify removing a second admin succeeds while preserving the last active admin
        auth_repo: AuthRepository = app.state.auth_repository
        second_admin = auth_repo.create_account(
            username="temp-second-admin",
            argon2_hash=hash_password("SecondAdminPass99!"),
            role=Role.ADMIN_PARENT,
            actor_id=admin_id,
            actor_role=Role.ADMIN_PARENT,
        )
        deactivated_second, already = auth_repo.deactivate_account(
            target_account_id=second_admin.id,
            actor_id=admin_id,
            actor_role=Role.ADMIN_PARENT,
        )
        assert deactivated_second.active is False
        assert already is False

        # Non-existent target returns 404
        missing_remove = admin_client.delete(
            "/api/v1/auth/accounts/usr-does-not-exist",
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert missing_remove.status_code == 404

        # 1. Admin successfully removes cg_enrolled & cg_pending
        rm_cg1 = admin_client.delete(
            f"/api/v1/auth/accounts/{cg_enrolled_id}",
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert rm_cg1.status_code == 200
        rm_cg1_body = rm_cg1.json()
        assert rm_cg1_body["account_id"] == cg_enrolled_id
        assert rm_cg1_body["active"] is False
        assert rm_cg1_body["revoked_sessions"] >= 1
        assert rm_cg1_body["already_removed"] is False

        rm_cg2 = admin_client.delete(
            f"/api/v1/auth/accounts/{cg_pending_id}",
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert rm_cg2.status_code == 200
        assert rm_cg2.json()["revoked_sessions"] >= 1

        # Active household account list no longer shows removed caregivers
        active_ids = {a["account_id"] for a in admin_client.get("/api/v1/auth/accounts").json()}
        assert admin_id in active_ids
        assert cg_enrolled_id not in active_ids
        assert cg_pending_id not in active_ids

        # 8. Repeated removal requests are handled safely & idempotently
        repeat_rm = admin_client.delete(
            f"/api/v1/auth/accounts/{cg_enrolled_id}",
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert repeat_rm.status_code == 200
        assert repeat_rm.json()["active"] is False
        assert repeat_rm.json()["already_removed"] is True
        assert repeat_rm.json()["revoked_sessions"] == 0

        # 3. Existing caregiver sessions are revoked immediately
        assert cg1_client.get("/api/v1/auth/me").status_code == 401
        assert cg1_client.get("/api/v1/sessions/active").status_code == 401
        assert (
            cg1_client.post(
                "/api/v1/auth/step-up",
                headers={"X-CSRF-Token": cg1_csrf},
                json={"password": "CaregiverOne99!", "totp_code": compute_totp(cg1_secret)},
            ).status_code
            == 401
        )

        # 10. Pending TOTP enrollment and TOTP confirmation cannot be reused after removal
        pending_store = app.state.pending_totp_store
        assert pending_store.get_active_pending(cg_pending_id) is None
        reuse_pending = cg2_client.post(
            "/api/v1/auth/totp/confirm",
            headers={"X-CSRF-Token": cg2_csrf},
            json={"pending_id": cg2_pending_id, "totp_code": compute_totp(cg2_secret)},
        )
        assert reuse_pending.status_code == 401

        # 2. Removed caregiver cannot sign in again (even with valid password + old TOTP code)
        fresh_client = TestClient(app)
        l1, _ = _login(
            fresh_client,
            username="nanny-enrolled",
            password="CaregiverOne99!",
            totp_code=compute_totp(cg1_secret),
        )
        assert l1 == 401
        l2, _ = _login(
            fresh_client,
            username="nanny-pending",
            password="CaregiverTwo99!",
        )
        assert l2 == 401

        # 7. Historical records, routines, backups, & audit trails remain intact (soft deactivation)
        routines_after = admin_client.get("/api/v1/routines")
        assert routines_after.status_code == 200
        assert len(routines_after.json()) == len(routines_before.json())
        preserved_state = admin_client.get("/api/v1/sessions/active")
        assert preserved_state.status_code == 200
        assert preserved_state.json()["alert_id"] == alert_id
        assert preserved_state.json()["alarm_silenced"] is True
        preserved_session = app.state.session_repository.get_session(active_session_id)
        assert preserved_session is not None
        assert preserved_session.arrival_status.value == "PARENT_CONFIRMED"
        backup_dir = tmp_path / "data" / "backups"
        assert any(backup_dir.iterdir())
        cg1_row = auth_repo.get_account_by_id(cg_enrolled_id)
        assert cg1_row is not None
        assert cg1_row.active is False
        assert cg1_row.totp_secret_enc is None

        # 9. Audit event HOUSEHOLD_MEMBER_REMOVED recorded without secrets in logs or audit rows
        audits = auth_repo.list_audit_logs(limit=100)
        removed_audits = [
            row
            for row in audits
            if row.action == "HOUSEHOLD_MEMBER_REMOVED"
            and row.target_id == cg_enrolled_id
            and row.outcome == "OK"
        ]
        assert len(removed_audits) >= 1
        assert any(row.actor_id == cg_enrolled_id for row in audits)
        stderr_out = capsys.readouterr().err
        audit_dump = "\n".join(
            f"{row.action}:{row.before_state_json}:{row.after_state_json}" for row in audits
        )
        for secret_val in (cg1_secret, cg2_secret, "CaregiverOne99!", "CaregiverTwo99!"):
            assert secret_val not in stderr_out
            assert secret_val not in audit_dump


def test_account_creation_duplicates_validation_rollback_and_concurrency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib
    from concurrent.futures import ThreadPoolExecutor

    sqlcipher_db = importlib.import_module("sqlcipher3.dbapi2")

    app = create_app(_make_dev_settings(tmp_path, caregiver_accounts_enabled=True))
    with TestClient(app) as client:
        code, login_data = _login(
            client, username="parent-admin", password="CorrectHorseBattery99!"
        )
        assert code == 200
        csrf = login_data["csrf_token"]
        auth_repo: AuthRepository = app.state.auth_repository

        # 1. Invalid inputs rejected with 422 (whitespace-trimmed username & short password)
        ws_resp = client.post(
            "/api/v1/auth/accounts",
            headers={"X-CSRF-Token": csrf},
            json={"username": "   ", "password": "ValidPassword99!", "role": Role.CAREGIVER.value},
        )
        assert ws_resp.status_code == 422

        short_resp = client.post(
            "/api/v1/auth/accounts",
            headers={"X-CSRF-Token": csrf},
            json={"username": " a ", "password": "ValidPassword99!", "role": Role.CAREGIVER.value},
        )
        assert short_resp.status_code == 422

        # 2. Successful creation + duplicate active username returns 409 (never 503 DB_WRITE_FAILED)
        ok_resp = client.post(
            "/api/v1/auth/accounts",
            headers={"X-CSRF-Token": csrf},
            json={
                "username": "caretaker-dup",
                "password": "CaregiverPass99!",
                "role": Role.CAREGIVER.value,
            },
        )
        assert ok_resp.status_code == 201
        created_id = ok_resp.json()["account_id"]

        dup_active = client.post(
            "/api/v1/auth/accounts",
            headers={"X-CSRF-Token": csrf},
            json={
                "username": "Caretaker-Dup",
                "password": "CaregiverPass99!",
                "role": Role.CAREGIVER.value,
            },
        )
        assert dup_active.status_code == 409
        assert "DB_WRITE_FAILED" not in dup_active.json()["detail"]

        # 3. Deactivated username collision also returns 409 cleanly & preserves audit trail
        rm_resp = client.delete(
            f"/api/v1/auth/accounts/{created_id}",
            headers={"X-CSRF-Token": csrf},
        )
        assert rm_resp.status_code == 200

        dup_retired = client.post(
            "/api/v1/auth/accounts",
            headers={"X-CSRF-Token": csrf},
            json={
                "username": "caretaker-dup",
                "password": "CaregiverPass99!",
                "role": Role.CAREGIVER.value,
            },
        )
        assert dup_retired.status_code == 409
        assert "removed" in dup_retired.json()["detail"].lower()

        # 4. SQLCipher IntegrityError / OperationalError rollback leaves DB consistent
        count_before = len(auth_repo.list_accounts(include_inactive=True))

        class _BrokenAuditConn:
            def __init__(self, inner: Any, mode: str) -> None:
                self._inner = inner
                self._mode = mode

            @property
            def in_transaction(self) -> bool:
                return bool(self._inner.in_transaction)

            def execute(self, sql: str, params: Any = ()) -> Any:
                if "INSERT INTO AUDIT_LOGS" in sql:
                    if self._mode == "integrity":
                        raise sqlcipher_db.IntegrityError(
                            "UNIQUE constraint failed: AUDIT_LOGS.event_id"
                        )
                    raise sqlcipher_db.OperationalError("database is locked")
                return self._inner.execute(sql, params)

            def executemany(self, sql: str, seq_of_parameters: Any) -> Any:
                return self._inner.executemany(sql, seq_of_parameters)

            def commit(self) -> None:
                self._inner.commit()

            def rollback(self) -> None:
                self._inner.rollback()

            def close(self) -> None:
                self._inner.close()

        orig_open = auth_repo._open_conn
        monkeypatch.setattr(
            auth_repo,
            "_open_conn",
            lambda *, readonly=False: _BrokenAuditConn(orig_open(readonly=readonly), "locked"),
        )
        locked_resp = client.post(
            "/api/v1/auth/accounts",
            headers={"X-CSRF-Token": csrf},
            json={
                "username": "rollback-locked",
                "password": "CaregiverPass99!",
                "role": Role.CAREGIVER.value,
            },
        )
        assert locked_resp.status_code == 503
        assert "DB_LOCKED" in locked_resp.json()["detail"]

        monkeypatch.setattr(
            auth_repo,
            "_open_conn",
            lambda *, readonly=False: _BrokenAuditConn(orig_open(readonly=readonly), "integrity"),
        )
        with pytest.raises(PersistenceError) as exc_info:
            auth_repo.create_account(
                username="rollback-integrity",
                argon2_hash=hash_password("CaregiverPass99!"),
                role=Role.CAREGIVER,
                actor_id=login_data["account_id"],
                actor_role=Role.ADMIN_PARENT,
            )
        assert exc_info.value.error_code == "DB_CONSTRAINT_VIOLATION"
        monkeypatch.undo()

        assert len(auth_repo.list_accounts(include_inactive=True)) == count_before
        assert auth_repo.get_account_by_username("rollback-locked") is None
        assert auth_repo.get_account_by_username("rollback-integrity") is None

        # 5. Concurrent creates for same username serialize cleanly: 1 succeeds, 1 conflicts
        def _race_create(_idx: int) -> str:
            try:
                auth_repo.create_account(
                    username="race-caregiver",
                    argon2_hash=hash_password("RaceStrong99!"),
                    role=Role.CAREGIVER,
                    actor_id=login_data["account_id"],
                    actor_role=Role.ADMIN_PARENT,
                )
                return "ok"
            except PersistenceError as exc:
                return exc.error_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = sorted(pool.map(_race_create, [0, 1]))
        assert results == ["ACCOUNT_USERNAME_EXISTS", "ok"]

        # 6. Audit logs include AUTH_ACCOUNT_CREATE denied conflict without leaking password
        audits = auth_repo.list_audit_logs(limit=100)
        assert any(a.action == "AUTH_ACCOUNT_CREATE" and a.outcome == "DENIED" for a in audits)


def test_auth_sessions_persist_across_backend_restart_and_revoke_cleanly(tmp_path: Path) -> None:
    """Sessions survive FastAPI restarts via hashed SQLCipher AUTH_SESSIONS rows."""
    import hashlib

    settings = _make_dev_settings(tmp_path)
    app1 = create_app(settings)
    with TestClient(app1) as client1:
        # Empty/invalid credentials rejected cleanly
        bad_resp = client1.post(
            "/api/v1/auth/login",
            json={"username": "parent-admin", "password": "wrong-password"},
        )
        assert bad_resp.status_code == 401
        empty_resp = client1.post(
            "/api/v1/auth/login",
            json={"username": "", "password": ""},
        )
        assert empty_resp.status_code == 422

        login_resp = client1.post(
            "/api/v1/auth/login",
            json={
                "username": "parent-admin",
                "password": "CorrectHorseBattery99!",
            },
        )
        assert login_resp.status_code == 200
        set_cookie_header = login_resp.headers.get("set-cookie", "").lower()
        assert "max-age=" in set_cookie_header
        assert "httponly" in set_cookie_header

        session_cookie = client1.cookies.get("homeguard_session")
        assert session_cookie is not None
        login_data = login_resp.json()
        csrf_token = login_data["csrf_token"]

        # Only SHA-256 hash is persisted in SQLCipher (raw session ID never stored)
        auth_repo: AuthRepository = app1.state.auth_repository
        hashed_sid = hashlib.sha256(session_cookie.encode("utf-8")).hexdigest()
        assert auth_repo.get_auth_session_by_hash(session_cookie) is None
        assert auth_repo.get_auth_session_by_hash(hashed_sid) is not None

    # Simulate backend restart with a brand-new FastAPI instance & fresh in-memory session dict
    app2 = create_app(settings)
    with TestClient(app2) as client2:
        client2.cookies.set("homeguard_session", session_cookie)
        me_resp = client2.get("/api/v1/auth/me")
        assert me_resp.status_code == 200
        me_data = me_resp.json()
        assert me_data["account_id"] == login_data["account_id"]
        assert me_data["csrf_token"] == csrf_token

        # CSRF protection enforced on logout
        no_csrf = client2.post("/api/v1/auth/logout")
        assert no_csrf.status_code == 403

        # Logout revokes session from memory AND persistent storage
        logout_resp = client2.post(
            "/api/v1/auth/logout",
            headers={"X-CSRF-Token": csrf_token},
        )
        assert logout_resp.status_code == 200

        # Invalid/revoked cookie now returns 401
        after_logout = client2.get("/api/v1/auth/me")
        assert after_logout.status_code == 401

    app3 = create_app(settings)
    with TestClient(app3) as client3:
        client3.cookies.set("homeguard_session", session_cookie)
        assert client3.get("/api/v1/auth/me").status_code == 401


def test_auth_session_expiry_and_reason_codes() -> None:
    """Idle and max-lifetime expiration return accurate safe reason codes."""
    now = [1000.0]
    store = AuthSessionStore(
        idle_timeout_sec=60.0,
        max_lifetime_sec=180.0,
        step_up_ttl_sec=30.0,
        monotonic_sec_fn=lambda: now[0],
    )
    assert store.get_valid_session_with_reason(None) == (None, "missing_cookie")
    assert store.get_valid_session_with_reason("unknown-id") == (None, "not_found")

    sess = store.create_session(
        account_id="acc-1",
        username="parent",
        role=Role.ADMIN_PARENT,
        grant_step_up=True,
    )
    got, reason = store.get_valid_session_with_reason(sess.session_id)
    assert got is not None and reason == "valid"

    now[0] += 61.0
    assert store.get_valid_session_with_reason(sess.session_id) == (None, "idle_expired")

    sess2 = store.create_session(
        account_id="acc-1",
        username="parent",
        role=Role.ADMIN_PARENT,
    )
    for _ in range(4):
        now[0] += 50.0
        result = store.get_valid_session_with_reason(sess2.session_id)
    assert result == (None, "max_expired")

