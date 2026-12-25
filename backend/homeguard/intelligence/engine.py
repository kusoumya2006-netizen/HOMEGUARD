"""Unified ContextualIntelligenceEngine integrating FSM, sensors, routines, & policies."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from homeguard.adapters.door.home_assistant_adapter import resolve_door_device_telemetry
from homeguard.adapters.door.models import DoorEvent, DoorEventType
from homeguard.adapters.home_assistant import HomeAssistantAdapter
from homeguard.api.events import EventBus
from homeguard.api.health import RuntimeStatus
from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import Role
from homeguard.intelligence.actions import ActionOrchestrator
from homeguard.intelligence.correlation import (
    MultiSignalCorrelator,
    evaluate_routine_step_statuses,
)
from homeguard.intelligence.exceptions import ProactiveExceptionEngine
from homeguard.intelligence.models import (
    ContextEvaluationSummary,
    HouseholdSignalInput,
    RoutineStepDependencyView,
)
from homeguard.orchestrator.arrival_controller import ArrivalController
from homeguard.persistence.door_repository import DoorEventRepository
from homeguard.persistence.intelligence_repository import (
    HouseholdExceptionRecord,
    HouseholdPolicyRecord,
    IntelligenceRepository,
    OrchestratedActionRecord,
    TaskStepRuleRecord,
)
from homeguard.persistence.reminder_repository import ReminderRepository
from homeguard.persistence.session_repository import SessionRepository
from homeguard.safety.coordinator import SafetyCoordinator
from homeguard.tasks.scheduler import ReminderScheduler

if TYPE_CHECKING:
    from homeguard.gmail import GmailNotificationService, GmailRepository
    from homeguard.smarthome.automation import SmartHomeAutomationEngine

logger = logging.getLogger("homeguard.intelligence")


class ContextualIntelligenceEngine:
    """Event-driven contextual intelligence coordinator built cleanly around the existing FSM."""

    def __init__(
        self,
        *,
        intelligence_repo: IntelligenceRepository,
        session_repo: SessionRepository,
        arrival_controller: ArrivalController,
        safety_coordinator: SafetyCoordinator,
        reminder_scheduler: ReminderScheduler | None = None,
        reminder_repo: ReminderRepository | None = None,
        door_repo: DoorEventRepository | None = None,
        ha_adapter: HomeAssistantAdapter | None = None,
        smart_home_automation: SmartHomeAutomationEngine | None = None,
        gmail_repo: GmailRepository | None = None,
        gmail_notifier: GmailNotificationService | None = None,
        app_state: Any = None,
        event_bus: EventBus | None = None,
        runtime_status: RuntimeStatus | None = None,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._intel_repo = intelligence_repo
        self._session_repo = session_repo
        self._arrival = arrival_controller
        self._safety = safety_coordinator
        self._scheduler = reminder_scheduler
        self._reminder_repo = reminder_repo
        self._door_repo = door_repo
        self._ha_adapter = ha_adapter
        self._smart_home_automation = smart_home_automation
        self._gmail_repo = gmail_repo
        self._gmail_notifier = gmail_notifier
        self._app_state = app_state
        self._event_bus = event_bus
        self._runtime_status = runtime_status
        self._utc_now_fn = utc_now_fn

        self._correlator = MultiSignalCorrelator()
        self._exception_engine = ProactiveExceptionEngine()
        self._orchestrator = ActionOrchestrator()
        self._lock = asyncio.Lock()
        self._last_error: str | None = None
        self._last_emergency_active: bool = False
        self._last_confirmed_session_id: str | None = None
        self._seen_critical_ha_keys: set[str] = set()
        self._last_summary: ContextEvaluationSummary | None = None
        self._periodic_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    @property
    def repository(self) -> IntelligenceRepository:
        return self._intel_repo

    def record_event_processing_error(self, detail: str | None) -> None:
        self._last_error = detail

    async def start_periodic(self, *, interval_seconds: float = 15.0) -> None:
        """Start bounded periodic evaluation for timeouts, overdue steps, & stale telemetry."""
        self._stop_event.clear()
        if self._periodic_task is not None and not self._periodic_task.done():
            return

        async def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=interval_seconds)
                    return
                except TimeoutError:
                    with contextlib.suppress(Exception):
                        await self.evaluate_context(trigger="periodic")

        self._periodic_task = asyncio.create_task(
            _loop(),
            name="homeguard-contextual-intelligence",
        )

    async def stop(self) -> None:
        """Stop periodic intelligence loop gracefully."""
        self._stop_event.set()
        if self._periodic_task is not None and not self._periodic_task.done():
            self._periodic_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._periodic_task
        self._periodic_task = None

    async def _collect_inputs(
        self,
        *,
        now_utc: datetime,
        late_confirmation_attempt: bool = False,
    ) -> HouseholdSignalInput:
        policy = self._intel_repo.get_policy()
        status_view = await self._arrival.get_status()
        safety_view = self._safety.get_state_view()
        active_session = (
            status_view.session
            if status_view.session and status_view.session.ended_at_utc is None
            else None
        )
        latest_session = status_view.session or self._session_repo.get_latest_session()

        steps = tuple(
            self._session_repo.get_routine_steps(active_session.routine_id)
            if active_session is not None
            else status_view.routine_steps
        )
        rules = (
            self._intel_repo.list_step_rules(active_session.routine_id)
            if active_session is not None
            else (
                self._intel_repo.list_step_rules(latest_session.routine_id)
                if latest_session is not None
                else self._intel_repo.list_step_rules()
            )
        )
        step_states = (
            tuple(self._session_repo.get_session_step_states(active_session.id))
            if active_session is not None
            else ()
        )
        reminders = (
            tuple(self._reminder_repo.list_reminders(active_session.id))
            if active_session is not None and self._reminder_repo is not None
            else ()
        )

        recent_door: tuple[Any, ...] = ()
        latest_door: Any = None
        if self._door_repo is not None:
            with contextlib.suppress(Exception):
                latest_door = self._door_repo.get_latest_door_event()
                adapter_id = latest_door.adapter_id if latest_door is not None else None
                if adapter_id:
                    recent_door = tuple(self._door_repo.list_door_events(adapter_id)[-20:])

        door_tel = (
            await resolve_door_device_telemetry(self._app_state)
            if self._app_state is not None
            else None
        )

        ha_connected = False
        ha_configured = False
        ha_mode = "SIMULATOR_FALLBACK"
        ha_integration = (
            getattr(self._app_state, "home_assistant_integration", None)
            if self._app_state is not None
            else None
        )
        if ha_integration is not None:
            ha_configured = bool(getattr(ha_integration, "is_configured", False))
            if callable(getattr(ha_integration, "get_snapshot", None)):
                ha_snap = ha_integration.get_snapshot()
                if ha_snap.connected:
                    ha_connected = True
                    ha_mode = "HOME_ASSISTANT_LIVE"
                elif ha_configured and ha_snap.connection_status in {
                    "ERROR",
                    "AUTH_FAILED",
                    "RECONNECTING",
                }:
                    ha_mode = "DEGRADED_DISCONNECTED"
        if self._ha_adapter is not None and not ha_connected:
            ha_configured = ha_configured or self._ha_adapter.is_configured
            if (
                ha_configured
                and door_tel is not None
                and door_tel.get("adapter_type") == "home_assistant"
            ):
                ha_connected = str(door_tel.get("connection_status")) not in {
                    "disconnected",
                    "unavailable",
                }
                ha_mode = "HOME_ASSISTANT_LIVE" if ha_connected else "DEGRADED_DISCONNECTED"

        db_ready = (
            self._runtime_status.database_ready
            if self._runtime_status is not None
            else not status_view.degraded_mode
        )

        return HouseholdSignalInput(
            now_utc=now_utc.astimezone(UTC),
            policy=policy,
            active_session=active_session,
            latest_session=latest_session,
            routine_steps=steps,
            step_rules=rules,
            step_states=step_states,
            reminders=reminders,
            latest_door_event=latest_door,
            recent_door_events=recent_door,
            door_telemetry=door_tel,
            ha_connected=ha_connected,
            ha_configured=ha_configured,
            ha_mode=ha_mode,
            emergency_active=safety_view.emergency.active,
            help_active=safety_view.help_active,
            help_escalated=safety_view.help_escalated,
            database_ready=db_ready,
            degraded_mode=status_view.degraded_mode or safety_view.degraded_mode,
            fsm_state=status_view.fsm_state,
            arrival_status=status_view.arrival_status,
            last_event_processing_error=self._last_error,
            late_confirmation_attempt=late_confirmation_attempt,
        )

    async def evaluate_context(
        self,
        *,
        trigger: str = "manual",
        now_utc: datetime | None = None,
        late_confirmation_attempt: bool = False,
        record_decision_always: bool = False,
    ) -> ContextEvaluationSummary:
        """Correlate household signals, detect/resolve exceptions, & orchestrate actions."""
        async with self._lock:
            resolved_now = (now_utc or self._utc_now_fn()).astimezone(UTC)
            inputs = await self._collect_inputs(
                now_utc=resolved_now,
                late_confirmation_attempt=late_confirmation_attempt,
            )
            step_statuses = evaluate_routine_step_statuses(inputs)
            correlation = self._correlator.correlate(inputs)
            if self._smart_home_automation is not None:
                if inputs.emergency_active and not self._last_emergency_active:
                    with contextlib.suppress(Exception):
                        await self._smart_home_automation.on_emergency_triggered()
                self._last_emergency_active = inputs.emergency_active
                with contextlib.suppress(Exception):
                    await self._smart_home_automation.reconcile_device_health_exceptions()

            # Home Assistant purpose-driven workflows & critical safety bypass-dedup alerts
            ha_integration = (
                getattr(self._app_state, "home_assistant_integration", None)
                if self._app_state is not None
                else None
            )
            ha_workflows = (
                getattr(self._app_state, "home_assistant_workflows", None)
                if self._app_state is not None
                else None
            )
            if ha_workflows is not None and ha_integration is not None:
                ha_snap_live = ha_integration.get_snapshot()
                if (
                    inputs.active_session is not None
                    and inputs.arrival_status is not None
                    and inputs.arrival_status.value == "PARENT_CONFIRMED"
                    and self._last_confirmed_session_id != inputs.active_session.id
                ):
                    self._last_confirmed_session_id = inputs.active_session.id
                    with contextlib.suppress(Exception):
                        await ha_workflows.trigger_workflow(
                            trigger_type="ARRIVAL_CONFIRMED",
                            actor_id="system-arrival-workflow",
                            actor_role=Role.ADMIN_PARENT,
                        )
                if trigger in {"ha_state_changed", "periodic"} and ha_snap_live.connected:
                    with contextlib.suppress(Exception):
                        await ha_workflows.trigger_workflow(
                            trigger_type="ROOM_TEMP_HIGH",
                            actor_id="system-climate-monitor",
                            actor_role=Role.ADMIN_PARENT,
                        )
                        await ha_workflows.trigger_workflow(
                            trigger_type="ROOM_TEMP_LOW",
                            actor_id="system-climate-monitor",
                            actor_role=Role.ADMIN_PARENT,
                        )
                if self._gmail_notifier is not None and self._gmail_repo is not None:
                    for alert in ha_snap_live.safety_alerts:
                        if alert.status == "ACTIVE" and alert.bypass_dedup:
                            crit_key = (
                                f"{alert.alert_key}:"
                                f"{alert.last_updated_utc or alert.state_label}"
                            )
                            if crit_key not in self._seen_critical_ha_keys:
                                self._seen_critical_ha_keys.add(crit_key)
                                with contextlib.suppress(Exception):
                                    await asyncio.to_thread(
                                        self._notify_critical_ha_alert,
                                        alert,
                                        crit_key,
                                    )
            open_exceptions, newly_created_exc = self._exception_engine.reconcile(
                repo=self._intel_repo,
                inputs=inputs,
                correlation=correlation,
                step_statuses=step_statuses,
            )
            newly_executed = self._orchestrator.orchestrate(
                intel_repo=self._intel_repo,
                session_repo=self._session_repo,
                scheduler=self._scheduler,
                inputs=inputs,
                correlation=correlation,
                open_exceptions=open_exceptions,
                step_statuses=step_statuses,
            )

            if (
                newly_created_exc
                and self._gmail_notifier is not None
                and self._gmail_repo is not None
            ):
                for exc_rec in newly_created_exc:
                    if exc_rec.severity in {"CRITICAL", "HIGH"}:
                        with contextlib.suppress(Exception):
                            await asyncio.to_thread(self._notify_gmail_alert, exc_rec)

            should_log_decision = (
                record_decision_always
                or bool(newly_created_exc)
                or bool(newly_executed)
                or bool(correlation.conflicts)
                or trigger
                in {"startup_recovery", "door_event", "parent_intervention", "policy_updated"}
            )
            if should_log_decision:
                self._intel_repo.record_decision(
                    session_id=correlation.active_session_id,
                    correlation_key=correlation.correlation_key,
                    decision_kind=trigger.upper(),
                    summary=correlation.summary,
                    explanation=correlation.explanation,
                    evidence={
                        "trigger": trigger,
                        "new_exceptions": [e.code for e in newly_created_exc],
                        "new_actions": [a.action_type for a in newly_executed],
                        "conflicts": [c.code for c in correlation.conflicts],
                    },
                    signals=correlation.associated_signals,
                    outcome="ATTENTION_REQUIRED" if open_exceptions else "OK",
                )

            routine_blocked = bool(
                inputs.active_session is not None
                and step_statuses
                and any(not st.completed for st in step_statuses)
                and all(st.completed or st.blocked for st in step_statuses)
            )
            routine_block_reason = next(
                (st.blocked_reason for st in step_statuses if st.blocked and not st.completed),
                None,
            )
            recent_exc = tuple(self._intel_repo.list_exceptions(include_resolved=True, limit=40))
            recent_acts = tuple(self._intel_repo.list_actions(limit=40))
            pending_interventions = tuple(a for a in recent_acts if a.status == "PENDING_APPROVAL")
            recent_decisions = tuple(self._intel_repo.list_decisions(limit=30))

            parent_action_summary: str | None = None
            if open_exceptions:
                top_exc = open_exceptions[0]
                parent_action_summary = f"{top_exc.code}: {top_exc.recommended_action}"
            elif pending_interventions:
                parent_action_summary = (
                    f"Action pending approval: {pending_interventions[0].action_type}"
                )

            summary = ContextEvaluationSummary(
                evaluated_at_utc=resolved_now.isoformat(),
                correlation=correlation,
                policy=inputs.policy,
                open_exceptions=tuple(open_exceptions),
                recent_exceptions=recent_exc,
                recent_actions=recent_acts,
                pending_interventions=pending_interventions,
                recent_decisions=recent_decisions,
                step_statuses=step_statuses,
                routine_blocked=routine_blocked,
                routine_block_reason=routine_block_reason,
                attention_required=bool(open_exceptions or pending_interventions),
                parent_action_summary=parent_action_summary,
            )
            self._last_summary = summary

            if self._event_bus is not None and (
                newly_created_exc or newly_executed or trigger != "periodic"
            ):
                self._event_bus.publish(
                    "IntelligenceContextUpdated",
                    {
                        "trigger": trigger,
                        "session_id": correlation.active_session_id,
                        "open_exception_count": len(open_exceptions),
                        "pending_intervention_count": len(pending_interventions),
                        "attention_required": summary.attention_required,
                    },
                )
            return summary

    def _notify_gmail_alert(self, exc_rec: HouseholdExceptionRecord) -> None:
        if self._gmail_notifier is None or self._gmail_repo is None:
            return
        settings_obj = getattr(self._app_state, "settings", None)
        config_recipients = (
            settings_obj.gmail.authorized_recipients if settings_obj is not None else ()
        )
        connected = self._gmail_repo.get_connected_admin_accounts()
        for acct_id, _ in connected:
            recipients = self._gmail_repo.get_authorized_recipients(
                acct_id,
                config_recipients=config_recipients,
            )
            for recipient in recipients:
                with contextlib.suppress(Exception):
                    self._gmail_notifier.send_parent_notification(
                        account_id=acct_id,
                        recipient_email=recipient,
                        notification_type=exc_rec.code,
                        subject=f"[HOMEGUARD {exc_rec.severity}] {exc_rec.code}",
                        body_text=(
                            f"HOMEGUARD Alert ({exc_rec.category})\n"
                            f"Severity: {exc_rec.severity}\n"
                            f"Code: {exc_rec.code}\n"
                            f"Detail: {exc_rec.reason}\n"
                            f"Recommended action: {exc_rec.recommended_action}\n"
                        ),
                        dedup_key=f"exc:{exc_rec.dedup_key}",
                    )

    def _notify_critical_ha_alert(self, alert: Any, crit_key: str) -> None:
        if self._gmail_notifier is None or self._gmail_repo is None:
            return
        settings_obj = getattr(self._app_state, "settings", None)
        config_recipients = (
            settings_obj.gmail.authorized_recipients if settings_obj is not None else ()
        )
        connected = self._gmail_repo.get_connected_admin_accounts()
        for acct_id, _ in connected:
            recipients = self._gmail_repo.get_authorized_recipients(
                acct_id,
                config_recipients=config_recipients,
            )
            for recipient in recipients:
                with contextlib.suppress(Exception):
                    self._gmail_notifier.send_parent_notification(
                        account_id=acct_id,
                        recipient_email=recipient,
                        notification_type=alert.alert_code,
                        subject=f"[HOMEGUARD {alert.severity}] {alert.alert_code}",
                        body_text=(
                            f"HOMEGUARD Critical Smart-Home Alert\n"
                            f"Room: {alert.room}\n"
                            f"Device: {alert.friendly_name} ({alert.entity_id})\n"
                            f"State: {alert.state_label}\n"
                            f"Detail: {alert.detail}\n"
                            f"Recommended action: {alert.recommended_action}\n"
                        ),
                        dedup_key=f"ha-crit:{crit_key}",
                    )

    async def evaluate_startup_recovery(self) -> ContextEvaluationSummary:
        """Reconcile persisted intelligence state safely on backend startup."""
        self._intel_repo.ensure_default_policy()
        log_diagnostic(
            logger,
            logging.INFO,
            "recovery_gate_checked",
            fields={"outcome": "ok"},
        )
        return await self.evaluate_context(
            trigger="startup_recovery",
            record_decision_always=True,
        )

    async def on_door_event(self, event: DoorEvent) -> ContextEvaluationSummary:
        """React to a canonical DoorEvent without duplicating FSM transitions."""
        if (
            event.event_type == DoorEventType.DOOR_OPENED
            and self._smart_home_automation is not None
        ):
            with contextlib.suppress(Exception):
                await self._smart_home_automation.on_arrival_door_opened(
                    session_id=event.external_event_id or event.event_id,
                )
        return await self.evaluate_context(trigger="door_event")

    async def handle_parent_intervention_on_action(
        self,
        *,
        action_id: str,
        decision: Literal["APPROVE", "REJECT"],
        actor_id: str,
        actor_role: Role,
    ) -> tuple[OrchestratedActionRecord, ContextEvaluationSummary]:
        """Execute parent-approved or rejected orchestrated action with auditability."""
        actions = {a.id: a for a in self._intel_repo.list_actions(limit=200)}
        target = actions.get(action_id)
        if target is None:
            raise ValueError(f"Action '{action_id}' not found.")
        if target.action_type == "REQUEST_PARENT_CONFIRMATION" and target.session_id:
            if decision == "APPROVE":
                await self._arrival.confirm_arrival_by_parent(
                    session_id=target.session_id,
                    actor_id=actor_id,
                    actor_role=actor_role,
                    origin_key=f"intel-action:{action_id}",
                )
            else:
                await self._arrival.dismiss_arrival(
                    session_id=target.session_id,
                    actor="PARENT",
                    reason="parent_rejected_intervention",
                    origin_key=f"intel-action:{action_id}",
                )
        updated = self._intel_repo.update_action_status(
            action_id=action_id,
            status="EXECUTED" if decision == "APPROVE" else "REJECTED",
            decided_by=actor_id,
            actor_role=actor_role,
        )
        summary = await self.evaluate_context(
            trigger="parent_intervention",
            record_decision_always=True,
        )
        return updated, summary

    async def check_step_completion_allowed(
        self,
        *,
        session_id: str,
        step_id: str | None = None,
    ) -> tuple[bool, str | None]:
        """Verify whether the current or specified step is unblocked by policy & prerequisites."""
        inputs = await self._collect_inputs(now_utc=self._utc_now_fn())
        statuses: tuple[RoutineStepDependencyView, ...] = evaluate_routine_step_statuses(inputs)
        target_id = step_id or (
            inputs.active_session.current_step_id if inputs.active_session else None
        )
        if not target_id:
            return True, None
        match = next((s for s in statuses if s.step_id == target_id), None)
        if match is not None and match.blocked:
            return False, match.blocked_reason
        return True, None

    def get_policy(self) -> HouseholdPolicyRecord:
        return self._intel_repo.get_policy()

    def get_step_rules(self, routine_id: str | None = None) -> dict[str, TaskStepRuleRecord]:
        return self._intel_repo.list_step_rules(routine_id)

    def decide_exception(
        self,
        *,
        exception_id: str,
        decision: Literal["ACKNOWLEDGED", "RESOLVED", "DISMISSED"],
        actor_id: str,
        actor_role: Role,
        note: str | None = None,
    ) -> HouseholdExceptionRecord:
        return self._intel_repo.decide_exception(
            exception_id=exception_id,
            decision=decision,
            actor_id=actor_id,
            actor_role=actor_role,
            note=note,
        )


def serialize_context_summary(summary: ContextEvaluationSummary) -> dict[str, Any]:
    """Serialize ContextEvaluationSummary cleanly for REST API responses."""
    return asdict(summary)
