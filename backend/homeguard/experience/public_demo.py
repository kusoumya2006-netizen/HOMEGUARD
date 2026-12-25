"""Isolated ephemeral public-demo runtime & ASGI session isolation middleware."""

from __future__ import annotations

import asyncio
import secrets
import tempfile
import time
from collections.abc import Awaitable, Callable, MutableMapping
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI

from homeguard.adapters.door import SimulatorAdapter
from homeguard.config.settings import (
    AdaptersSettings,
    AppSettings,
    CaregiverPolicySettings,
    HomeAssistantSettings,
    HomeguardSettings,
    IntegrationGatewaySettings,
    PersistenceSettings,
    SecuritySettings,
    TaskDefaultsSettings,
)
from homeguard.domain.enums import EnvironmentMode, FsmState, Role, VerificationStatus
from homeguard.intelligence import ContextualIntelligenceEngine, serialize_context_summary
from homeguard.orchestrator import ArrivalController
from homeguard.persistence import (
    AuthRepository,
    IntelligenceRepository,
    InvalidSessionTransitionError,
    SessionRepository,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.household_repository import HouseholdRepository
from homeguard.safety import SafetyCoordinator, SafetyTransitionError
from homeguard.security import hash_password
from homeguard.security.sessions import AuthSession, AuthSessionStore
from homeguard.smarthome import (
    SimulatedSmartHomeAdapter,
    SmartDeviceRegistry,
    SmartDeviceRepository,
    SmartHomeAutomationEngine,
)

DEMO_SESSION_COOKIE_NAME = "homeguard_demo_session"
_DEMO_BYPASS_EXACT_PATHS = frozenset(
    {
        "/",
        "/health",
        "/readyz",
        "/api/v1/auth/demo",
        "/api/v1/auth/demo/reset",
        "/api/v1/auth/login",
    }
)


class PublicDemoError(Exception):
    """Controlled error raised during public interactive demo operations."""

    def __init__(self, message: str, *, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(slots=True)
class DemoSandbox:
    """Single isolated disposable FastAPI + SQLCipher runtime for one demo session."""

    demo_id: str
    temp_dir: tempfile.TemporaryDirectory[str]
    demo_app: FastAPI
    exit_stack: AsyncExitStack
    created_at_sec: float
    last_accessed_sec: float
    account_id: str


def _parse_cookie_value(headers: list[tuple[bytes, bytes]], name: str) -> str | None:
    for key, val in headers:
        if key.lower() == b"cookie":
            jar: SimpleCookie = SimpleCookie()
            with suppress(Exception):
                jar.load(val.decode("latin-1"))
                morsel = jar.get(name)
                if morsel is not None and morsel.value:
                    return str(morsel.value)
    return None


async def _seed_demo_household(demo_app: FastAPI) -> str:
    """Populate realistic household, routine dependencies, history, & active demo arrival."""
    auth_repo: AuthRepository = demo_app.state.auth_repository
    session_repo: SessionRepository = demo_app.state.session_repository
    household_repo: HouseholdRepository = demo_app.state.household_repository
    intel_repo: IntelligenceRepository = demo_app.state.intelligence_repository
    door_adapter: SimulatorAdapter = demo_app.state.door_adapter
    controller: ArrivalController = demo_app.state.arrival_controller
    intel_engine: ContextualIntelligenceEngine = demo_app.state.intelligence_engine

    demo_parent = auth_repo.get_account_by_username("demo-parent")
    if demo_parent is None:
        raise RuntimeError("Demo bootstrap account 'demo-parent' missing.")

    # Secondary caregiver account strictly inside the disposable demo database
    if auth_repo.get_account_by_username("demo-caregiver") is None:
        auth_repo.create_account(
            username="demo-caregiver",
            argon2_hash=hash_password(secrets.token_urlsafe(24)),
            role=Role.CAREGIVER,
            totp_required=False,
        )

    # Household profile, family, announcements, calendar dates, overdue chores, & resources
    household_repo.upsert_household(
        name="Oakridge Demo Household",
        locale="en-US",
        timezone_name="Local",
        actor_id=demo_parent.id,
        actor_role=Role.ADMIN_PARENT,
    )
    household_repo.add_member(
        display_name="Maya (Demo Child)",
        member_role="CHILD",
        birthday_mm_dd="05-14",
        preferences={"routine_focus": "After-school transition"},
        private_notes="Simulated demo child profile",
        actor_id=demo_parent.id,
        actor_role=Role.ADMIN_PARENT,
    )
    household_repo.add_member(
        display_name="Jordan (Demo Caregiver)",
        member_role="CAREGIVER",
        birthday_mm_dd="11-02",
        preferences={"role": "Afternoon pickup support"},
        private_notes=None,
        actor_id=demo_parent.id,
        actor_role=Role.ADMIN_PARENT,
    )
    household_repo.create_announcement(
        title="Simulated Demo Environment Active",
        body="Explore arrivals, routines, exceptions, and policies safely with sample data.",
        audience="ALL_MEMBERS",
        pinned=True,
        actor_id=demo_parent.id,
    )
    household_repo.create_announcement(
        title="Soccer practice moved to 5:30 PM",
        body="Pack shin guards and water bottle after afternoon routine.",
        audience="ADULTS_ONLY",
        pinned=False,
        actor_id=demo_parent.id,
    )
    today_local = datetime.now(tz=UTC).date()
    household_repo.add_important_date(
        title="Science Fair Poster Check-in",
        date_mm_dd=(today_local + timedelta(days=2)).strftime("%m-%d"),
        full_date_local=(today_local + timedelta(days=2)).isoformat(),
        category="FAMILY_EVENT",
    )
    household_repo.add_important_date(
        title="Piano Recital Rehearsal",
        date_mm_dd=(today_local + timedelta(days=5)).strftime("%m-%d"),
        full_date_local=(today_local + timedelta(days=5)).isoformat(),
        category="FAMILY_EVENT",
    )
    # Seed overdue and pending chores so Daily Routine shows overdue activity immediately
    yesterday = (today_local - timedelta(days=1)).isoformat()
    household_repo.create_chore(
        title="Finish Math Practice Sheet (Overdue)",
        assigned_member_name="Maya",
        recurrence="ONCE",
        due_date_local=yesterday,
        age_appropriate_note="Sample overdue homework task",
    )
    household_repo.create_chore(
        title="Feed Luna the cat",
        assigned_member_name="Maya",
        recurrence="DAILY",
        due_date_local=today_local.isoformat(),
        age_appropriate_note="1 scoop before dinner",
    )
    household_repo.upsert_resource(
        name="Fresh Milk",
        category="GROCERY",
        quantity=1,
        unit="carton",
        low_stock_threshold=2,
        is_recurring=True,
        in_shopping_list=True,
    )
    household_repo.upsert_resource(
        name="Foaming Hand Soap",
        category="ESSENTIAL",
        quantity=1,
        unit="bottle",
        low_stock_threshold=2,
        is_recurring=True,
        in_shopping_list=True,
    )
    household_repo.upsert_memory(
        owner_account_id=demo_parent.id,
        category="ROUTINE_NOTE",
        title="After-school check-in rule",
        content="Require parent confirmation on dashboard after simulated door arrival.",
        visibility_scope="HOUSEHOLD_SHARED",
    )

    # Configure demo policy & task dependency/confirmation rules
    intel_repo.update_policy(
        actor_id=demo_parent.id,
        actor_role=Role.ADMIN_PARENT,
        require_parent_confirm_for_routine=False,
        arrival_confirm_timeout_sec=300,
        routine_overdue_threshold_sec=120,
        reminder_interval_sec=180,
        max_reminders=3,
        auto_start_routine_on_confirmed_arrival=True,
        auto_escalate_unconfirmed_arrival=True,
        auto_pause_blocked_routine=True,
        notification_preferences={
            "in_app_alerts": True,
            "escalate_unconfirmed_arrival": True,
            "notify_routine_overdue": True,
            "notify_device_disconnect": True,
        },
    )
    routines = session_repo.list_routines()
    if routines:
        steps = routines[0][1]
        if len(steps) >= 2:
            intel_repo.upsert_step_rule(
                step_id=steps[1].id,
                depends_on_step_id=steps[0].id,
                requires_parent_confirmation=False,
                overdue_after_sec=120,
                condition_type="PREREQUISITE_COMPLETED",
                actor_id=demo_parent.id,
                actor_role=Role.ADMIN_PARENT,
            )
        if len(steps) >= 3:
            intel_repo.upsert_step_rule(
                step_id=steps[2].id,
                depends_on_step_id=steps[1].id,
                requires_parent_confirmation=True,
                overdue_after_sec=180,
                condition_type="PARENT_CONFIRMED",
                actor_id=demo_parent.id,
                actor_role=Role.ADMIN_PARENT,
            )

    # Seed realistic earlier completed arrival session for Activity Timeline history
    await door_adapter.trigger_door_open(
        door_id="front_door",
        external_event_id=f"demo-hist-door-{uuid4().hex[:6]}",
    )
    hist_sess, _ = await controller.confirm_arrival_by_child(
        confirmation_source="demo_morning_checkin",
    )
    await controller.confirm_arrival_by_parent(
        session_id=hist_sess.id,
        actor_id=demo_parent.id,
        actor_role=Role.ADMIN_PARENT,
        origin_key=f"demo-hist-confirm-{uuid4().hex[:6]}",
    )
    # Complete historical session steps quickly so Timeline shows real completed session history
    for st in session_repo.get_routine_steps(hist_sess.routine_id):
        session_repo.override_step_by_parent(
            session_id=hist_sess.id,
            step_id=st.id,
            verification_status=VerificationStatus.PARENT_VERIFIED,
            reason="demo_previous_session_complete",
            actor_id=demo_parent.id,
            actor_role=Role.ADMIN_PARENT,
        )
    controller.sync_persisted_session_state(
        session_id=hist_sess.id,
        fsm_state=FsmState.SESSION_COMPLETE,
        ended=True,
    )
    door_adapter.cooldown.clear("front_door")
    door_adapter.cooldown.set_active_session("front_door", False)
    door_adapter.pipeline.debouncer.reset("front_door")

    # Seed current active simulated child arrival in Home & Safety Centre
    await door_adapter.trigger_door_open(
        door_id="front_door",
        external_event_id=f"demo-live-door-{uuid4().hex[:6]}",
    )
    await intel_engine.evaluate_context(
        trigger="demo_session_seeded",
        record_decision_always=True,
    )
    smart_repo: SmartDeviceRepository | None = getattr(
        demo_app.state, "smart_home_repository", None
    )
    smart_registry: SmartDeviceRegistry | None = getattr(
        demo_app.state, "smart_home_registry", None
    )
    if smart_repo is not None and smart_registry is not None:
        await smart_registry.sync_all()
        for rule_id in (
            "auto-child-arrival-hallway",
            "auto-night-routine-dim",
            "auto-emergency-safety-light",
        ):
            with suppress(Exception):
                smart_repo.update_automation_rule(
                    rule_id=rule_id,
                    enabled=True,
                    actor_id=demo_parent.id,
                    actor_role=Role.ADMIN_PARENT,
                )
    return demo_parent.id


class PublicDemoManager:
    """Manages isolated ephemeral FastAPI sandboxes for 1-click product evaluation."""

    def __init__(
        self,
        *,
        app_factory: Callable[..., FastAPI],
        base_settings: HomeguardSettings,
        max_concurrent_demos: int = 5,
        ttl_seconds: float = 3600.0,
    ) -> None:
        self._app_factory = app_factory
        self._base_settings = base_settings
        self._max_concurrent = max_concurrent_demos
        self._ttl_seconds = ttl_seconds
        self._lock = asyncio.Lock()
        self._sandboxes: dict[str, DemoSandbox] = {}

    async def start_or_reset_demo(
        self,
        *,
        existing_demo_id: str | None = None,
    ) -> tuple[DemoSandbox, AuthSession]:
        """Provision a fresh isolated demo sandbox, resetting any prior state for the caller."""
        async with self._lock:
            if existing_demo_id and existing_demo_id in self._sandboxes:
                await self._close_sandbox_unlocked(existing_demo_id)
            await self._evict_expired_or_overflow_unlocked()

            demo_id = secrets.token_urlsafe(24)
            temp_dir = tempfile.TemporaryDirectory(prefix="homeguard-public-demo-")
            try:
                demo_settings = HomeguardSettings(
                    app=AppSettings(environment=EnvironmentMode.DEVELOPMENT),
                    persistence=PersistenceSettings(
                        data_dir=Path(temp_dir.name) / "demo_db",
                        storage_monitor_enabled=False,
                    ),
                    tasks=TaskDefaultsSettings(
                        demo_routine_steps=(
                            "Put backpack in hallway",
                            "Wash hands with soap",
                            "Refill school water bottle",
                            "Read for 15 minutes",
                        )
                    ),
                    adapters=AdaptersSettings(
                        door_provider="simulator",
                        enable_dev_simulator=True,
                        door_debounce_ms=500,
                        door_reentry_cooldown_seconds=0.0,
                    ),
                    gateway=IntegrationGatewaySettings(
                        offline_mode=True,
                        allow_outbound_integrations=False,
                    ),
                    home_assistant=HomeAssistantSettings(),
                    security=SecuritySettings(
                        dev_bootstrap_admin_username="demo-parent",
                        dev_bootstrap_admin_password=secrets.token_urlsafe(24),
                        step_up_ttl_sec=900,
                        cors_allowed_origins=(),
                        session_cookie_samesite=self._base_settings.security.session_cookie_samesite,
                        session_cookie_secure=self._base_settings.security.session_cookie_secure,
                        tls_enabled=self._base_settings.security.tls_enabled,
                    ),
                    caregiver_policy=CaregiverPolicySettings(
                        caregiver_accounts_enabled=True,
                        allow_arrival_confirmation=True,
                        allow_task_skip_or_verify=True,
                        allow_pause_resume=True,
                        allow_emergency_ack=True,
                    ),
                )
                demo_app = self._app_factory(demo_settings, enable_public_demo=False)
                stack = AsyncExitStack()
                await stack.enter_async_context(demo_app.router.lifespan_context(demo_app))
                account_id = await _seed_demo_household(demo_app)

                auth_repo: AuthRepository = demo_app.state.auth_repository
                session_store: AuthSessionStore = demo_app.state.auth_session_store
                account = auth_repo.get_account_by_id(account_id)
                if account is None:
                    raise RuntimeError("Demo account unavailable after seeding.")
                auth_session = session_store.create_session(
                    account_id=account.id,
                    username=account.username,
                    role=account.role,
                    grant_step_up=True,
                    totp_enrollment_pending=False,
                    is_demo=True,
                )
                now = time.monotonic()
                sandbox = DemoSandbox(
                    demo_id=demo_id,
                    temp_dir=temp_dir,
                    demo_app=demo_app,
                    exit_stack=stack,
                    created_at_sec=now,
                    last_accessed_sec=now,
                    account_id=account.id,
                )
                self._sandboxes[demo_id] = sandbox
                return sandbox, auth_session
            except Exception:
                with suppress(Exception):
                    temp_dir.cleanup()
                raise

    def get_demo(self, demo_id: str | None) -> DemoSandbox | None:
        if not demo_id:
            return None
        sandbox = self._sandboxes.get(demo_id)
        if sandbox is None:
            return None
        now = time.monotonic()
        if (now - sandbox.last_accessed_sec) > self._ttl_seconds:
            return None
        sandbox.last_accessed_sec = now
        return sandbox

    async def destroy_demo(self, demo_id: str | None) -> None:
        if not demo_id:
            return
        async with self._lock:
            await self._close_sandbox_unlocked(demo_id)

    async def close_all(self) -> None:
        async with self._lock:
            for demo_id in list(self._sandboxes.keys()):
                await self._close_sandbox_unlocked(demo_id)

    async def _evict_expired_or_overflow_unlocked(self) -> None:
        now = time.monotonic()
        expired = [
            did
            for did, sbx in self._sandboxes.items()
            if (now - sbx.last_accessed_sec) > self._ttl_seconds
        ]
        for did in expired:
            await self._close_sandbox_unlocked(did)
        while len(self._sandboxes) >= self._max_concurrent:
            oldest_id = min(
                self._sandboxes.keys(),
                key=lambda did: self._sandboxes[did].last_accessed_sec,
            )
            await self._close_sandbox_unlocked(oldest_id)

    async def _close_sandbox_unlocked(self, demo_id: str) -> None:
        sandbox = self._sandboxes.pop(demo_id, None)
        if sandbox is None:
            return
        with suppress(Exception):
            await sandbox.exit_stack.aclose()
        with suppress(Exception):
            sandbox.temp_dir.cleanup()

    @staticmethod
    async def execute_sandbox_action(
        *,
        demo_app: FastAPI,
        action: str,
        session: AuthSession,
    ) -> dict[str, Any]:
        """Execute an interactive demo trigger through the sandbox's real backend engines."""
        door_adapter: SimulatorAdapter = demo_app.state.door_adapter
        controller: ArrivalController = demo_app.state.arrival_controller
        safety_coord: SafetyCoordinator = demo_app.state.safety_coordinator
        intel_engine: ContextualIntelligenceEngine = demo_app.state.intelligence_engine

        message = ""
        clean = action.strip().lower()
        try:
            if clean == "simulate_door_open":
                health = await door_adapter.health_check()
                if not health.connected:
                    raise PublicDemoError(
                        "Simulated door sensor is currently disconnected — reconnect device first.",
                        status_code=409,
                    )
                status_view = await controller.get_status()
                if status_view.session is not None and status_view.session.ended_at_utc is None:
                    await controller.dismiss_arrival(
                        session_id=status_view.session.id,
                        actor="SYSTEM",
                        reason="demo_restart_arrival",
                    )
                door_adapter.cooldown.clear("front_door")
                door_adapter.cooldown.set_active_session("front_door", False)
                door_adapter.pipeline.debouncer.reset("front_door")
                await door_adapter.trigger_door_open(
                    door_id="front_door",
                    external_event_id=f"demo-door-{uuid4().hex[:8]}",
                )
                message = "Simulated front door opening processed through Arrival FSM."
            elif clean == "confirm_child":
                await controller.confirm_arrival_by_child(
                    confirmation_source="demo_child_checkin",
                )
                message = "Child arrival check-in recorded (identity remains unverified)."
            elif clean == "confirm_parent":
                await controller.confirm_arrival_by_parent(
                    actor_id=session.account_id,
                    actor_role=session.role,
                    origin_key=f"demo-parent-confirm-{uuid4().hex[:8]}",
                )
                message = "Arrival upgraded to PARENT_CONFIRMED via parent verification."
            elif clean == "disconnect_device":
                door_adapter.disconnect(error_code="DEMO_DEVICE_DISCONNECTED")
                message = "Simulated door sensor disconnection triggered."
            elif clean == "reconnect_device":
                await door_adapter.emit_heartbeat(
                    external_event_id=f"demo-hb-{uuid4().hex[:8]}",
                )
                message = "Simulated door sensor reconnected via heartbeat."
            elif clean == "complete_task_voice":
                res = await controller.report_task_completed(reason="child_reported_via_voice")
                message = f"Step recorded as {res.step_state.verification_status.value}."
            elif clean == "trigger_help":
                await safety_coord.request_help(reason="demo_child_help")
                message = "Child help request paused routine monitoring."
            elif clean == "resolve_help":
                await safety_coord.resolve_help()
                message = "Help request resolved; routine resumed."
            elif clean == "smart_home_disconnect":
                sim_sh: SimulatedSmartHomeAdapter | None = getattr(
                    demo_app.state, "smart_home_sim_adapter", None
                )
                sh_reg: SmartDeviceRegistry | None = getattr(
                    demo_app.state, "smart_home_registry", None
                )
                if sim_sh is None or sh_reg is None:
                    raise PublicDemoError("Smart home simulator unavailable.", status_code=409)
                sim_sh.set_device_online("light.hallway_ceiling", online=False)
                await sh_reg.sync_all()
                message = "Hallway Ceiling Light disconnected in simulated smart home."
            elif clean == "smart_home_reconnect":
                sim_sh = getattr(demo_app.state, "smart_home_sim_adapter", None)
                sh_reg = getattr(demo_app.state, "smart_home_registry", None)
                if sim_sh is None or sh_reg is None:
                    raise PublicDemoError("Smart home simulator unavailable.", status_code=409)
                sim_sh.set_device_online("light.hallway_ceiling", online=True)
                await sh_reg.sync_all()
                message = "Hallway Ceiling Light reconnected and synchronized."
            elif clean == "trigger_night_routine":
                sh_auto: SmartHomeAutomationEngine | None = getattr(
                    demo_app.state, "smart_home_automation", None
                )
                if sh_auto is None:
                    raise PublicDemoError(
                        "Smart home automation engine unavailable.",
                        status_code=409,
                    )
                executions = await sh_auto.execute_trigger("NIGHT_ROUTINE")
                message = (
                    f"Night routine dimming executed across {len(executions)} device action(s)."
                )
            else:
                raise PublicDemoError(f"Unsupported demo action: {action}", status_code=400)

            summary = await intel_engine.evaluate_context(
                trigger=f"demo_{clean}",
                record_decision_always=True,
            )
        except (InvalidSessionTransitionError, SafetyTransitionError) as exc:
            raise PublicDemoError(str(exc), status_code=409) from exc
        except PersistenceError as exc:
            raise PublicDemoError(f"Demo storage error: {exc.error_code}", status_code=503) from exc

        return {
            "action": clean,
            "message": message,
            "context": serialize_context_summary(summary),
        }


class DemoSessionAsgiMiddleware:
    """Route HTTP requests carrying a valid demo cookie to their isolated ephemeral demo app."""

    def __init__(self, app: Callable[..., Awaitable[Any]], *, outer_app: FastAPI) -> None:
        self._app = app
        self._outer_app = outer_app

    async def __call__(
        self,
        scope: MutableMapping[str, Any],
        receive: Callable[[], Awaitable[MutableMapping[str, Any]]],
        send: Callable[[MutableMapping[str, Any]], Awaitable[None]],
    ) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        if path in _DEMO_BYPASS_EXACT_PATHS or path.startswith("/assets/"):
            await self._app(scope, receive, send)
            return

        if not (
            path.startswith("/api/v1/")
            or path.startswith("/api/integrations/")
            or path.startswith("/dev/simulator/")
        ):
            await self._app(scope, receive, send)
            return

        manager: PublicDemoManager | None = getattr(
            self._outer_app.state,
            "public_demo_manager",
            None,
        )
        if manager is None:
            await self._app(scope, receive, send)
            return

        headers = list(scope.get("headers") or [])
        demo_id = _parse_cookie_value(headers, DEMO_SESSION_COOKIE_NAME)
        sandbox = manager.get_demo(demo_id)
        if sandbox is None:
            await self._app(scope, receive, send)
            return

        if path == "/api/v1/auth/logout":
            async def _logout_send(message: MutableMapping[str, Any]) -> None:
                if message.get("type") == "http.response.start":
                    raw_headers = list(message.get("headers") or [])
                    raw_headers.append(
                        (
                            b"set-cookie",
                            (
                                f"{DEMO_SESSION_COOKIE_NAME}=; Max-Age=0; "
                                "Path=/; HttpOnly"
                            ).encode("latin-1"),
                        )
                    )
                    message = {**message, "headers": raw_headers}
                await send(message)

            await sandbox.demo_app(scope, receive, _logout_send)
            await manager.destroy_demo(demo_id)
            return

        await sandbox.demo_app(scope, receive, send)
