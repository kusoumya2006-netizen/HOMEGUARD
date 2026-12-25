"""Integration & security tests for Architecture v1.0, offline guarantees, & full platform."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from homeguard.adapters.home_assistant import HomeAssistantAdapter
from homeguard.app import create_app
from homeguard.companion import CompanionService, OllamaClient
from homeguard.config.settings import (
    AdaptersSettings,
    AppSettings,
    CaregiverPolicySettings,
    GmailSettings,
    HomeAssistantSettings,
    HomeguardSettings,
    IntegrationGatewaySettings,
    LocalAiSettings,
    PersistenceSettings,
    QnapNasSettings,
    SecuritySettings,
)
from homeguard.domain.enums import EnvironmentMode
from homeguard.gateway import EgressBlockedError, IntegrationGateway
from homeguard.gmail.oauth_client import (
    GMAIL_REQUIRED_SCOPES,
    GmailOAuthClient,
    GmailSyncService,
    HttpResponseData,
    QueryParams,
)
from homeguard.persistence.connection import assert_not_plaintext_sqlite


def _build_settings(
    tmp_path: Path,
    *,
    ha_settings: HomeAssistantSettings | None = None,
    nas_settings: QnapNasSettings | None = None,
) -> HomeguardSettings:
    data_dir = tmp_path / "arch_v1_data"
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    data_dir.chmod(0o700)
    return HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.DEVELOPMENT, port=8443),
        persistence=PersistenceSettings(data_dir=data_dir, storage_monitor_enabled=False),
        adapters=AdaptersSettings(enable_dev_simulator=True),
        caregiver_policy=CaregiverPolicySettings(caregiver_accounts_enabled=True),
        security=SecuritySettings(
            dev_bootstrap_admin_username="parent",
            dev_bootstrap_admin_password="DevPassword123!",
        ),
        gmail=GmailSettings(
            client_id="test-client-id.apps.googleusercontent.com",
            redirect_uri="http://127.0.0.1:5173/gmail-callback",
        ),
        home_assistant=ha_settings or HomeAssistantSettings(),
        local_ai=LocalAiSettings(provider="ollama", model_name="qwen3:8b"),
        gateway=IntegrationGatewaySettings(),
        nas=nas_settings or QnapNasSettings(),
        dev_db_key_placeholder=SecretStr("test-dev-sqlcipher-key-32-bytes-ok"),
    )


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert res.status_code == 200
    return {"X-CSRF-Token": res.json()["csrf_token"]}


class _FakeOllamaTransport:
    def __init__(self, *, available: bool = True) -> None:
        self.available = available
        self.calls: list[str] = []

    def get_json(self, url: str, *, timeout_sec: float) -> tuple[int, dict[str, Any]]:
        self.calls.append(url)
        if not self.available:
            raise OSError("connection refused")
        return 200, {"models": [{"name": "qwen3:8b"}]}

    def post_json(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        timeout_sec: float,
    ) -> tuple[int, dict[str, Any]]:
        self.calls.append(url)
        if not self.available:
            raise OSError("connection refused")
        return 200, {
            "message": {
                "content": "Local Qwen response: everything is organized for your household today.",
            }
        }


class _FakeHaTransport:
    def __init__(self) -> None:
        self.reachable = True
        self.light_state = "off"
        self.service_calls: list[tuple[str, dict[str, Any]]] = []

    def request_json(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any] | None = None,
        timeout_sec: float = 5.0,
        verify_tls: bool = True,
    ) -> tuple[int, Any]:
        if not self.reachable:
            raise OSError("Home Assistant offline")
        if method == "GET" and url.endswith("/api/states"):
            return 200, [
                {
                    "entity_id": "light.kitchen",
                    "state": self.light_state,
                    "attributes": {"friendly_name": "Kitchen Light"},
                },
                {
                    "entity_id": "lock.back_door",
                    "state": "unavailable",
                    "attributes": {"friendly_name": "Back Door Lock"},
                },
            ]
        if method == "POST" and "/api/services/light/turn_on" in url:
            self.light_state = "on"
            self.service_calls.append((url, dict(json_body or {})))
            return 200, []
        return 404, {}


class _FakeGmailHttp:
    def __init__(self) -> None:
        self.access_count = 0

    def post_form(
        self,
        url: str,
        *,
        data: dict[str, str],
        timeout_sec: float,
    ) -> HttpResponseData:
        if "revoke" in url:
            return HttpResponseData(status_code=200, body={})
        self.access_count += 1
        return HttpResponseData(
            status_code=200,
            body={
                "access_token": f"tok-{self.access_count}",
                "refresh_token": "ref-1",
                "expires_in": 3600,
                "token_type": "Bearer",
                "scope": GMAIL_REQUIRED_SCOPES,
            },
        )

    def get_json(
        self,
        url: str,
        *,
        params: QueryParams = None,
        headers: dict[str, str] | None = None,
        timeout_sec: float = 10.0,
    ) -> HttpResponseData:
        if url.endswith("/profile"):
            return HttpResponseData(
                status_code=200,
                body={"emailAddress": "guardhome76@gmail.com", "historyId": "100"},
            )
        if url.endswith("/history"):
            return HttpResponseData(status_code=200, body={"historyId": "100"})
        return HttpResponseData(status_code=200, body={"messages": []})

    def post_json(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str] | None = None,
        timeout_sec: float = 10.0,
    ) -> HttpResponseData:
        return HttpResponseData(status_code=200, body={"id": "sent-1"})


def test_integration_gateway_rejects_unauthorized_egress_and_cloud_llm() -> None:
    """Default-deny gateway rejects non-allowlisted outbound hosts & public LLM URLs."""
    with pytest.raises(ValidationError, match="Public external LLM"):
        LocalAiSettings(ollama_base_url="https://api.openai.com/v1")

    gw = IntegrationGateway(IntegrationGatewaySettings())
    gw.assert_external_allowed("https://gmail.googleapis.com/gmail/v1/users/me", purpose="test")
    gw.assert_local_only("http://127.0.0.1:11434", purpose="ollama")
    gw.assert_local_only("http://192.168.1.50:8123", purpose="ha")

    with pytest.raises(EgressBlockedError) as exc_cloud:
        gw.assert_external_allowed("https://api.openai.com/v1/chat", purpose="llm")
    assert exc_cloud.value.error_code == "GATEWAY_EGRESS_BLOCKED"

    with pytest.raises(EgressBlockedError) as exc_http:
        gw.assert_external_allowed("http://gmail.googleapis.com/gmail/v1", purpose="gmail")
    assert exc_http.value.error_code == "GATEWAY_EGRESS_BLOCKED"

    with pytest.raises(EgressBlockedError) as exc_local:
        gw.assert_local_only("https://public.example.com", purpose="ha")
    assert exc_local.value.error_code == "LOCAL_ONLY_VIOLATION"

    gw.set_offline_mode(True)
    with pytest.raises(EgressBlockedError) as exc_off:
        gw.assert_external_allowed("https://gmail.googleapis.com/gmail/v1/users/me", purpose="sync")
    assert exc_off.value.error_code == "OFFLINE_MODE_ACTIVE"


def test_family_isolation_chores_resources_companion_and_offline_mode(tmp_path: Path) -> None:
    """Verify full household workflows, private member isolation, Ollama + fallback, & offline."""
    settings = _build_settings(tmp_path)
    app = create_app(settings)
    ollama_transport = _FakeOllamaTransport(available=True)
    gmail_http = _FakeGmailHttp()

    with TestClient(app) as client:
        gw: IntegrationGateway = app.state.integration_gateway
        app.state.companion_service = CompanionService(
            household_repo=app.state.household_repository,
            ollama_client=OllamaClient(
                settings=settings.local_ai,
                gateway=gw,
                transport=ollama_transport,
            ),
        )
        oauth = GmailOAuthClient(
            settings=settings.gmail,
            repository=app.state.gmail_repository,
            transport=gmail_http,
            gateway=gw,
        )
        app.state.gmail_oauth_client = oauth
        app.state.gmail_sync_service = GmailSyncService(
            settings=settings.gmail,
            oauth_client=oauth,
            repository=app.state.gmail_repository,
            transport=gmail_http,
            gateway=gw,
        )

        # Confirm SQLCipher file on disk is NOT plaintext SQLite.
        assert_not_plaintext_sqlite(settings.persistence.data_dir / "homeguard.db")  # type: ignore[operator]

        admin_headers = _login(client, "parent", "DevPassword123!")

        # Create Caregiver account for isolation verification.
        assert (
            client.post(
                "/api/v1/auth/accounts",
                headers=admin_headers,
                json={"username": "cg_user", "password": "CaregiverPass123!", "role": "CAREGIVER"},
            ).status_code
            == 201
        )

        # 1. Family Intelligence CRUD + private notes/memories isolation
        assert (
            client.put(
                "/api/v1/household/profile",
                headers=admin_headers,
                json={"name": "Subramanian Household", "locale": "en-US", "timezone_name": "JST"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/household/members",
                headers=admin_headers,
                json={
                    "display_name": "Parent Medical Note",
                    "member_role": "ADMIN_PARENT",
                    "private_notes": "TOP_SECRET_PARENT_INFO",
                    "visibility_scope": "PARENT_PRIVATE",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/v1/household/announcements",
                headers=admin_headers,
                json={
                    "title": "Adult Budget Discussion",
                    "body": "ADULT_ONLY_SECRET_BODY",
                    "audience": "ADULTS_ONLY",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/v1/household/memories",
                headers=admin_headers,
                json={
                    "category": "PREFERENCE",
                    "title": "Secret Safe Combo",
                    "content": "PRIVATE_SAFE_CODE_9988",
                    "visibility_scope": "PARENT_PRIVATE",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/v1/household/memories",
                headers=admin_headers,
                json={
                    "category": "APPLIANCE_INFO",
                    "title": "Dishwasher Filter",
                    "content": "Clean the lower dishwasher filter every first Sunday.",
                    "visibility_scope": "HOUSEHOLD_SHARED",
                },
            ).status_code
            == 201
        )

        # Verify Caregiver/Child view NEVER receives private records or private memories.
        # Note: omit context manager so lifespan doesn't re-run & replace injected transports.
        cg_client = TestClient(app)
        cg_headers = _login(cg_client, "cg_user", "CaregiverPass123!")
        cg_overview = cg_client.get("/api/v1/household/overview", headers=cg_headers).json()
        serialized_cg = str(cg_overview)
        assert "TOP_SECRET_PARENT_INFO" not in serialized_cg
        assert "ADULT_ONLY_SECRET_BODY" not in serialized_cg
        assert "PRIVATE_SAFE_CODE_9988" not in serialized_cg
        assert "Dishwasher Filter" in serialized_cg

        # Child-safe / caregiver companion chat cannot execute parent-only grocery add
        cg_chat = cg_client.post(
            "/api/v1/companion/chat",
            headers=cg_headers,
            json={"message": "Add oat milk to grocery list", "member_audience": "child"},
        ).json()
        assert cg_chat["cloud_ai_used"] is False
        assert cg_chat["proposed_action"]["type"] == "RESOURCE_ADD_REQUIRES_PARENT"
        assert cg_chat["executed_action"] is None

        # 2. Chores & Resources workflows
        chore_res = client.post(
            "/api/v1/household/chores",
            headers=admin_headers,
            json={
                "title": "Set the dinner table",
                "assigned_member_name": "Leo",
                "recurrence": "DAILY",
                "max_reminders": 2,
            },
        )
        assert chore_res.status_code == 201
        chore_id = chore_res.json()["id"]
        done_chore = client.post(
            f"/api/v1/household/chores/{chore_id}/complete",
            headers=admin_headers,
        )
        assert done_chore.status_code == 200
        assert done_chore.json()["status"] == "COMPLETED"

        milk_res = client.post(
            "/api/v1/household/resources",
            headers=admin_headers,
            json={
                "name": "Milk",
                "category": "GROCERY",
                "quantity": 2,
                "unit": "carton",
                "low_stock_threshold": 1,
                "is_recurring": True,
            },
        )
        assert milk_res.status_code == 201
        milk_id = milk_res.json()["id"]
        adj = client.post(
            f"/api/v1/household/resources/{milk_id}/adjust",
            headers=admin_headers,
            json={"delta": -1},
        )
        assert adj.status_code == 200
        assert adj.json()["low_stock"] is True
        assert adj.json()["in_shopping_list"] is True

        # 3. Companion with live Ollama Qwen3 vs offline fallback
        gw_status = client.get("/api/v1/gateway/status", headers=admin_headers).json()
        assert gw_status["local_ai"]["model_name"] == "qwen3:8b"
        assert "acceleration_detail" in gw_status["local_ai"]
        live_chat = client.post(
            "/api/v1/companion/chat",
            headers=admin_headers,
            json={"message": "Tell me about the dishwasher", "member_audience": "parent"},
        ).json()
        assert live_chat["engine_used"] == "ollama_local"
        assert live_chat["cloud_ai_used"] is False
        assert live_chat["memory_hits"] >= 1

        ollama_transport.available = False
        fallback_chat = client.post(
            "/api/v1/companion/chat",
            headers=admin_headers,
            json={"message": "Any low stock groceries right now?", "member_audience": "parent"},
        ).json()
        assert fallback_chat["engine_used"] == "deterministic_fallback"
        assert fallback_chat["offline_fallback_used"] is True
        assert "Milk" in fallback_chat["reply"]

        # 4. Authorize Gmail, then enable Strict Offline Mode & verify graceful pause + recovery.
        oauth_start = client.post("/api/v1/gmail/oauth/start", headers=admin_headers).json()
        assert (
            client.post(
                "/api/v1/gmail/oauth/callback",
                headers=admin_headers,
                json={"code": "ok-code", "state": oauth_start["state"]},
            ).status_code
            == 200
        )

        # Enable offline mode via Integration Gateway
        off_res = client.post(
            "/api/v1/gateway/offline-mode",
            headers=admin_headers,
            json={"offline_mode": True},
        )
        assert off_res.status_code == 200
        assert off_res.json()["offline_mode"] is True

        sync_blocked = client.post("/api/v1/gmail/sync", headers=admin_headers)
        assert sync_blocked.status_code == 502
        assert sync_blocked.json()["detail"]["error_code"] == "OFFLINE_MODE_ACTIVE"

        # Household & safety core remain 100% functional while offline!
        assert client.get("/api/v1/household/overview", headers=admin_headers).status_code == 200
        em_res = client.post("/dev/simulator/safety/emergency", json={"hold_duration_ms": 3200})
        assert em_res.status_code == 200

        # Reconnect / disable offline mode -> Gmail sync recovers immediately!
        assert (
            client.post(
                "/api/v1/gateway/offline-mode",
                headers=admin_headers,
                json={"offline_mode": False},
            ).status_code
            == 200
        )
        sync_ok = client.post("/api/v1/gmail/sync", headers=admin_headers)
        assert sync_ok.status_code == 200


def test_home_assistant_capability_check_disconnection_and_simulator_fallback(
    tmp_path: Path,
) -> None:
    """Verify HA simulator fallback, verified live control, capability denial, & disconnection."""
    # Unconfigured HA falls back honestly to simulator
    sim_app = create_app(_build_settings(tmp_path / "sim"))
    with TestClient(sim_app) as sim_client:
        headers = _login(sim_client, "parent", "DevPassword123!")
        ops = sim_client.get("/api/v1/operations/devices", headers=headers).json()
        assert ops["mode"] == "SIMULATOR_FALLBACK"
        assert ops["connected"] is False

        toggle_ok = sim_client.post(
            "/api/v1/operations/devices/light.hallway_entry/control",
            headers=headers,
            json={"action": "turn_on"},
        )
        assert toggle_ok.status_code == 200
        assert toggle_ok.json()["state"] == "on"

        # Simulated scene invocation works
        scene_ok = sim_client.post(
            "/api/v1/operations/devices/scene.evening_arrival_prep/control",
            headers=headers,
            json={"action": "turn_on"},
        )
        assert scene_ok.status_code == 200
        assert scene_ok.json()["state"] == "activated"

        # Expire step-up window -> lock action must require step-up (403) before SwitchBot 409
        for sess in sim_app.state.auth_session_store._sessions.values():
            sess.step_up_at_sec = None
        lock_needs_stepup = sim_client.post(
            "/api/v1/operations/devices/lock.front_door_ha/control",
            headers=headers,
            json={"action": "unlock"},
        )
        assert lock_needs_stepup.status_code == 403
        assert lock_needs_stepup.json()["detail"] == "STEP_UP_REQUIRED"
        assert (
            sim_client.post(
                "/api/v1/auth/step-up",
                headers=headers,
                json={"password": "DevPassword123!"},
            ).status_code
            == 200
        )
        lock_denied = sim_client.post(
            "/api/v1/operations/devices/lock.front_door_ha/control",
            headers=headers,
            json={"action": "unlock"},
        )
        assert lock_denied.status_code == 409
        lock_item = next(d for d in ops["devices"] if d["entity_id"] == "lock.front_door_ha")
        assert lock_item["attributes"]["control_scope"] == "MATTER_OR_HA_LOCAL_PENDING_PAIRING"
        assert "remote_pin_codes" in lock_item["attributes"]["cloud_dependent_features"]

    # Configured HA over local private URL
    ha_cfg = HomeAssistantSettings(
        enabled=True,
        base_url="http://127.0.0.1:8123",
        token=SecretStr("ha-local-test-token"),
    )
    ha_app = create_app(_build_settings(tmp_path / "ha", ha_settings=ha_cfg))
    ha_transport = _FakeHaTransport()
    with TestClient(ha_app) as ha_client:
        ha_app.state.home_assistant_adapter = HomeAssistantAdapter(
            settings=ha_cfg,
            gateway=ha_app.state.integration_gateway,
            transport=ha_transport,
        )
        headers = _login(ha_client, "parent", "DevPassword123!")
        live_ops = ha_client.get("/api/v1/operations/devices", headers=headers).json()
        assert live_ops["mode"] == "HOME_ASSISTANT_LIVE"
        assert live_ops["connected"] is True

        ctrl = ha_client.post(
            "/api/v1/operations/devices/light.kitchen/control",
            headers=headers,
            json={"action": "turn_on"},
        )
        assert ctrl.status_code == 200
        assert ctrl.json()["state"] == "on"

        # Simulate Home Assistant disconnection -> degrades cleanly without crashing
        ha_transport.reachable = False
        degraded = ha_client.get("/api/v1/operations/devices", headers=headers).json()
        assert degraded["connected"] is False
        assert degraded["mode"] == "DEGRADED_DISCONNECTED"


def test_qnap_nas_backup_sync_vault_listing_and_disconnection_resilience(tmp_path: Path) -> None:
    """Verify QNAP TS-231P private host guard, backup sync, vault index, & disconnect safety."""
    with pytest.raises(ValidationError, match="QNAP NAS host"):
        QnapNasSettings(enabled=True, host="backup.public-cloud.example")

    nas_mount = tmp_path / "nas_mount"
    nas_mount.mkdir(mode=0o700, parents=True, exist_ok=True)
    nas_cfg = QnapNasSettings(
        enabled=True,
        mount_path=nas_mount,
        host="192.168.1.50",
        share_name="HomeguardVault",
    )
    app = create_app(_build_settings(tmp_path, nas_settings=nas_cfg))
    with TestClient(app) as client:
        headers = _login(client, "parent", "DevPassword123!")
        st = client.get("/api/v1/nas/status", headers=headers)
        assert st.status_code == 200
        assert st.json()["status"] == "CONNECTED"
        assert st.json()["writable"] is True

        # Seed local encrypted backup + NAS knowledge doc
        assert (
            client.post(
                "/api/v1/auth/step-up",
                headers=headers,
                json={"password": "DevPassword123!"},
            ).status_code
            == 200
        )
        exp = client.post("/api/v1/backups/export", headers=headers)
        assert exp.status_code == 200

        (nas_mount / "ai_knowledge_base" / "family_notes.md").write_text("Lunchbox rules")
        sync_res = client.post("/api/v1/nas/sync-backups", headers=headers)
        assert sync_res.status_code == 200
        assert sync_res.json()["verified_bundles"] >= 1
        assert sync_res.json()["synced_files"] >= 2

        items = client.get("/api/v1/nas/items", headers=headers).json()["items"]
        assert any(it["category"] == "homeguard_backups" for it in items)
        assert any(
            it["category"] == "ai_knowledge_base" and it["filename"] == "family_notes.md"
            for it in items
        )

        # Simulate NAS disconnection -> status reports DISCONNECTED, sync refuses safely,
        # while household overview continues working normally.
        for sub in list(nas_mount.iterdir()):
            for child in list(sub.iterdir()):
                child.unlink()
            sub.rmdir()
        nas_mount.rmdir()

        dis = client.get("/api/v1/nas/status", headers=headers)
        assert dis.status_code == 200
        assert dis.json()["status"] == "DISCONNECTED"
        assert client.post("/api/v1/nas/sync-backups", headers=headers).status_code == 503
        assert client.get("/api/v1/household/overview", headers=headers).status_code == 200

        # Verify standalone FastAPI app serves built frontend SPA root cleanly
        root_html = client.get("/")
        assert root_html.status_code == 200
        assert "HOMEGUARD" in root_html.text


def test_proactive_household_intelligence_briefings_recommendations_and_confirmation(
    tmp_path: Path,
) -> None:
    """Verify proactive briefings, explainable recs, child isolation, & controlled confirmation."""
    settings = _build_settings(tmp_path)
    app = create_app(settings)
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    today_str = date.today().isoformat()

    with TestClient(app) as client:
        admin_headers = _login(client, "parent", "DevPassword123!")
        assert (
            client.post(
                "/api/v1/auth/accounts",
                headers=admin_headers,
                json={"username": "cg_pro", "password": "CaregiverPass123!", "role": "CAREGIVER"},
            ).status_code
            == 201
        )

        # Seed upcoming important dates (shared & parent-private), overdue chore, expiring pantry
        # item, low-stock recurring item, and maintenance reminder due soon.
        assert (
            client.post(
                "/api/v1/household/dates",
                headers=admin_headers,
                json={
                    "title": "Leo Science Exam",
                    "date_mm_dd": tomorrow[5:],
                    "full_date_local": tomorrow,
                    "category": "APPOINTMENT",
                    "visibility_scope": "HOUSEHOLD_SHARED",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/v1/household/dates",
                headers=admin_headers,
                json={
                    "title": "SECRET_PARENT_TAX_DEADLINE",
                    "date_mm_dd": tomorrow[5:],
                    "full_date_local": tomorrow,
                    "category": "APPOINTMENT",
                    "visibility_scope": "PARENT_PRIVATE",
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/v1/household/chores",
                headers=admin_headers,
                json={
                    "title": "Empty kitchen recycling",
                    "assigned_member_name": "Leo",
                    "due_date_local": today_str,
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/v1/household/resources",
                headers=admin_headers,
                json={
                    "name": "Fresh Yogurt",
                    "category": "PANTRY",
                    "quantity": 1,
                    "unit": "tub",
                    "low_stock_threshold": 1,
                    "expires_on_local": tomorrow,
                    "is_recurring": True,
                },
            ).status_code
            == 201
        )
        assert (
            client.post(
                "/api/v1/operations/maintenance",
                headers=admin_headers,
                json={
                    "title": "Replace HVAC HEPA filter",
                    "area": "Living Room",
                    "interval_days": 90,
                    "next_due_local": tomorrow,
                },
            ).status_code
            == 201
        )

        # 1. Proactive briefings (morning & weekly) separate confirmed facts from suggestions
        morning = client.get(
            "/api/v1/companion/briefing?horizon=morning", headers=admin_headers
        ).json()
        assert morning["horizon"] == "morning"
        assert morning["confirmed_facts"]
        categories = {r["category"] for r in morning["recommendations"]}
        assert {"IMPORTANT_DATE", "CHORE", "GROCERY", "EXPIRY", "MAINTENANCE"} <= categories
        for rec in morning["recommendations"]:
            assert rec["why"]

        weekly = client.get(
            "/api/v1/companion/briefing?horizon=weekly", headers=admin_headers
        ).json()
        assert weekly["horizon"] == "weekly"

        # 2. Strict privacy: child audience & caregiver MUST NOT see PARENT_PRIVATE deadlines
        child_briefing = client.get(
            "/api/v1/companion/briefing?member_audience=child", headers=admin_headers
        ).json()
        assert "SECRET_PARENT_TAX_DEADLINE" not in str(child_briefing)

        # 3. Context-aware conversations prepare proposals WITHOUT silent mutation
        before_chores = len(
            client.get("/api/v1/household/overview", headers=admin_headers).json()["chores"]
        )
        assign_chat = client.post(
            "/api/v1/companion/chat",
            headers=admin_headers,
            json={"message": "I have an assignment due tomorrow."},
        ).json()
        assert assign_chat["proposed_action"]["type"] == "SCHEDULE_ASSIGNMENT_PREP"
        assert assign_chat["proposed_action"]["requires_confirmation"] is True
        assert assign_chat["executed_action"] is None

        grocery_chat = client.post(
            "/api/v1/companion/chat",
            headers=admin_headers,
            json={"message": "We are running out of groceries."},
        ).json()
        assert grocery_chat["proposed_action"]["type"] == "GROCERY_PROMPT"
        assert "Fresh Yogurt" in grocery_chat["reply"]

        guest_chat = client.post(
            "/api/v1/companion/chat",
            headers=admin_headers,
            json={"message": "We have guests coming this weekend."},
        ).json()
        assert guest_chat["proposed_action"]["type"] == "CONFIRM_PREPARATION_PLAN"
        assert guest_chat["executed_action"] is None

        prio_chat = client.post(
            "/api/v1/companion/chat",
            headers=admin_headers,
            json={"message": "I have three things to finish tomorrow."},
        ).json()
        assert "organize" in prio_chat["reply"].lower()

        # Verify zero unconfirmed mutations happened during chat proposals
        mid_chores = len(
            client.get("/api/v1/household/overview", headers=admin_headers).json()["chores"]
        )
        assert mid_chores == before_chores

        # 4. Controlled confirmation: caregiver forbidden (403); Admin Parent confirms & persists
        cg_client = TestClient(app)
        cg_headers = _login(cg_client, "cg_pro", "CaregiverPass123!")
        assert (
            cg_client.post(
                "/api/v1/companion/recommendations/apply",
                headers=cg_headers,
                json={
                    "action_kind": guest_chat["proposed_action"]["action_kind"],
                    "action_payload": guest_chat["proposed_action"]["action_payload"],
                },
            ).status_code
            == 403
        )

        applied = client.post(
            "/api/v1/companion/recommendations/apply",
            headers=admin_headers,
            json={
                "action_kind": guest_chat["proposed_action"]["action_kind"],
                "action_payload": guest_chat["proposed_action"]["action_payload"],
            },
        )
        assert applied.status_code == 200
        assert applied.json()["applied"] is True
        after_chores = len(
            client.get("/api/v1/household/overview", headers=admin_headers).json()["chores"]
        )
        assert after_chores == before_chores + 2


def test_vercel_cors_preflight_cross_origin_cookie_and_csrf_flow(tmp_path: Path) -> None:
    """Verify explicit CORS allowlist, SameSite=None;Secure cookie, CSRF, and logout."""
    with pytest.raises(ValidationError, match="Wildcard"):
        SecuritySettings(cors_allowed_origins=("*",))
    with pytest.raises(ValidationError, match="must use https://"):
        SecuritySettings(cors_allowed_origins=("http://homeguard-roan.vercel.app",))

    vercel_origin = "https://homeguard-roan.vercel.app"
    preview_origin = "https://homeguard-pl05g8l5p-kusoumya2006-netizens-projects.vercel.app"
    settings = _build_settings(tmp_path)
    sec = settings.security.model_copy(
        update={"cors_allowed_origins": (vercel_origin, preview_origin)}
    )
    cors_app = create_app(settings.model_copy(update={"security": sec}))

    with TestClient(cors_app, base_url="https://hub.example.ts.net") as client:
        # 1. Preflight allowed for production and exact preview origins, denied untrusted
        for allowed_origin in (vercel_origin, preview_origin):
            preflight = client.options(
                "/api/v1/auth/login",
                headers={
                    "Origin": allowed_origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "Content-Type,X-CSRF-Token",
                    "Access-Control-Request-Private-Network": "true",
                },
            )
            assert preflight.status_code == 200, allowed_origin
            assert preflight.headers.get("access-control-allow-origin") == allowed_origin
            assert preflight.headers.get("access-control-allow-credentials") == "true"
            assert preflight.headers.get("access-control-allow-private-network") == "true"

            for route_path, method in (
                ("/readyz", "GET"),
                ("/api/v1/auth/me", "GET"),
                ("/api/v1/companion/briefing", "GET"),
                ("/dev/simulator/session/status", "GET"),
            ):
                devtools_preflight = client.options(
                    route_path,
                    headers={
                        "Origin": allowed_origin,
                        "Access-Control-Request-Method": method,
                        "Access-Control-Request-Headers": "Cache-Control,Pragma,Last-Event-ID",
                        "Access-Control-Request-Private-Network": "true",
                    },
                )
                assert devtools_preflight.status_code == 200, (allowed_origin, route_path)
                assert (
                    devtools_preflight.headers.get("access-control-allow-origin") == allowed_origin
                )
                assert devtools_preflight.headers.get("access-control-allow-credentials") == "true"
                assert (
                    devtools_preflight.headers.get("access-control-allow-private-network") == "true"
                )

            unauth_me = client.get("/api/v1/auth/me", headers={"Origin": allowed_origin})
            assert unauth_me.status_code == 401
            assert unauth_me.headers.get("access-control-allow-origin") == allowed_origin
            assert unauth_me.headers.get("access-control-allow-credentials") == "true"

        for disallowed_origin in (
            "https://untrusted.example.com",
            "https://homeguard-other-preview.vercel.app",
        ):
            evil_preflight = client.options(
                "/api/v1/auth/me",
                headers={
                    "Origin": disallowed_origin,
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Private-Network": "true",
                },
            )
            assert evil_preflight.status_code == 400
            assert "access-control-allow-origin" not in evil_preflight.headers

        # 2. Invalid credentials rejected with 401 + CORS header preserved
        bad_login = client.post(
            "/api/v1/auth/login",
            headers={"Origin": vercel_origin},
            json={"username": "parent", "password": "WrongPassword!"},
        )
        assert bad_login.status_code == 401
        assert bad_login.headers.get("access-control-allow-origin") == vercel_origin

        # 3. Valid login sets SameSite=None + Secure session cookie and requires CSRF for mutations
        ok_login = client.post(
            "/api/v1/auth/login",
            headers={"Origin": vercel_origin},
            json={"username": "parent", "password": "DevPassword123!"},
        )
        assert ok_login.status_code == 200
        set_cookie_hdr = ok_login.headers.get("set-cookie", "").lower()
        assert "samesite=none" in set_cookie_hdr
        assert "secure" in set_cookie_hdr
        assert "httponly" in set_cookie_hdr
        csrf_token = ok_login.json()["csrf_token"]

        # Protected read & CSRF-enforced mutation succeed across origin
        assert (
            client.get("/api/v1/auth/me", headers={"Origin": vercel_origin}).status_code == 200
        )
        assert (
            client.post(
                "/api/v1/household/chores",
                headers={"Origin": vercel_origin},
                json={"title": "Blocked without CSRF", "assigned_member_name": "Leo"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/household/chores",
                headers={"Origin": vercel_origin, "X-CSRF-Token": csrf_token},
                json={"title": "Pack backpack", "assigned_member_name": "Leo"},
            ).status_code
            == 201
        )

        # Logout clears cookie with matching SameSite=None; Secure
        out = client.post(
            "/api/v1/auth/logout",
            headers={"Origin": vercel_origin, "X-CSRF-Token": csrf_token},
        )
        assert out.status_code == 200
        del_cookie_hdr = out.headers.get("set-cookie", "").lower()
        assert "samesite=none" in del_cookie_hdr
        assert "secure" in del_cookie_hdr
