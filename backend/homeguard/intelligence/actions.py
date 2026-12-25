"""Idempotent, restart-recoverable, policy-checked action orchestration layer."""

from __future__ import annotations

from homeguard.domain.enums import ArrivalStatus, FsmState
from homeguard.intelligence.models import (
    CorrelatedHouseholdSignals,
    HouseholdSignalInput,
    RoutineStepDependencyView,
)
from homeguard.persistence.intelligence_repository import (
    HouseholdExceptionRecord,
    IntelligenceRepository,
    OrchestratedActionRecord,
)
from homeguard.persistence.session_repository import SessionRepository
from homeguard.tasks.scheduler import ReminderScheduler


class ActionOrchestrator:
    """Executes permitted contextual actions once per idempotency key."""

    def orchestrate(
        self,
        *,
        intel_repo: IntelligenceRepository,
        session_repo: SessionRepository,
        scheduler: ReminderScheduler | None,
        inputs: HouseholdSignalInput,
        correlation: CorrelatedHouseholdSignals,
        open_exceptions: list[HouseholdExceptionRecord],
        step_statuses: tuple[RoutineStepDependencyView, ...],
    ) -> list[OrchestratedActionRecord]:
        executed_now: list[OrchestratedActionRecord] = []
        policy = inputs.policy
        session = inputs.active_session
        exc_by_code = {ex.code: ex for ex in open_exceptions}

        # Never trigger non-emergency workflow mutations while EMERGENCY_ACTIVE or DB degraded
        if inputs.emergency_active or inputs.degraded_mode or not inputs.database_ready:
            return executed_now

        # 1. Request parent confirmation on unconfirmed arrival session
        if session is not None and session.arrival_status in (
            ArrivalStatus.DOOR_OPEN_DETECTED,
            ArrivalStatus.CHILD_SELF_CONFIRMED,
        ):
            ex_unconf = exc_by_code.get("UNCONFIRMED_ARRIVAL")
            rec, created = intel_repo.record_action_idempotent(
                idempotency_key=f"req-parent-confirm:{session.id}",
                action_type="REQUEST_PARENT_CONFIRMATION",
                trigger_condition=f"arrival_status={session.arrival_status.value}",
                supporting_evidence={
                    "session_id": session.id,
                    "arrival_status": session.arrival_status.value,
                    "correlation_key": correlation.correlation_key,
                },
                authorization_policy="policy.notification_preferences.in_app_alerts",
                session_id=session.id,
                exception_id=ex_unconf.id if ex_unconf else None,
                status="PENDING_APPROVAL",
                decided_by=None,
            )
            if created:
                executed_now.append(rec)

        # 2. Escalate unconfirmed arrival timeout
        if (
            session is not None
            and "ARRIVAL_TIMEOUT" in exc_by_code
            and policy.auto_escalate_unconfirmed_arrival
        ):
            ex_timeout = exc_by_code["ARRIVAL_TIMEOUT"]
            rec, created = intel_repo.record_action_idempotent(
                idempotency_key=f"escalate-arrival:{session.id}",
                action_type="ESCALATE_UNCONFIRMED_ARRIVAL",
                trigger_condition=f"elapsed >= {policy.arrival_confirm_timeout_sec}s",
                supporting_evidence=ex_timeout.evidence,
                authorization_policy="policy.auto_escalate_unconfirmed_arrival",
                session_id=session.id,
                exception_id=ex_timeout.id,
                status="EXECUTED",
            )
            if created:
                executed_now.append(rec)

        # 3. Start authorised routine once permitted
        if session is not None and session.fsm_state == FsmState.SESSION_ACTIVE:
            parent_gate_ok = (
                not policy.require_parent_confirm_for_routine
                or session.arrival_status == ArrivalStatus.PARENT_CONFIRMED
            )
            if parent_gate_ok and policy.auto_start_routine_on_confirmed_arrival:
                rec, created = intel_repo.record_action_idempotent(
                    idempotency_key=f"start-routine:{session.id}:{session.routine_id}",
                    action_type="START_ROUTINE",
                    trigger_condition=f"arrival_status={session.arrival_status.value}",
                    supporting_evidence={
                        "session_id": session.id,
                        "routine_id": session.routine_id,
                    },
                    authorization_policy="policy.auto_start_routine_on_confirmed_arrival",
                    session_id=session.id,
                    status="EXECUTED",
                )
                if created:
                    executed_now.append(rec)
            elif not parent_gate_ok:
                ex_blocked = exc_by_code.get("TASK_BLOCKED")
                rec, created = intel_repo.record_action_idempotent(
                    idempotency_key=f"await-parent-start:{session.id}:{session.routine_id}",
                    action_type="START_ROUTINE",
                    trigger_condition="policy.require_parent_confirm_for_routine=true",
                    supporting_evidence={
                        "session_id": session.id,
                        "arrival_status": session.arrival_status.value,
                    },
                    authorization_policy="policy.require_parent_confirm_for_routine",
                    session_id=session.id,
                    exception_id=ex_blocked.id if ex_blocked else None,
                    status="PENDING_APPROVAL",
                    decided_by=None,
                )
                if created:
                    executed_now.append(rec)

        # 4. Issue reminder via ReminderScheduler when routine active & step unblocked/overdue
        if (
            session is not None
            and session.fsm_state == FsmState.SESSION_ACTIVE
            and scheduler is not None
        ):
            next_unblocked = next(
                (st for st in step_statuses if not st.completed and not st.blocked),
                None,
            )
            if (
                next_unblocked is not None
                and next_unblocked.overdue
                and next_unblocked.reminder_attempts < policy.max_reminders
            ):
                next_attempt = next_unblocked.reminder_attempts + 1
                step_obj = next(
                    (s for s in inputs.routine_steps if s.id == next_unblocked.step_id),
                    None,
                )
                if step_obj is not None:
                    rec, created = intel_repo.record_action_idempotent(
                        idempotency_key=f"issue-reminder:{session.id}:{step_obj.id}:{next_attempt}",
                        action_type="ISSUE_REMINDER",
                        trigger_condition=f"step_overdue_attempt_{next_attempt}",
                        supporting_evidence={
                            "session_id": session.id,
                            "step_id": step_obj.id,
                            "attempt_no": next_attempt,
                        },
                        authorization_policy="policy.max_reminders",
                        session_id=session.id,
                        step_id=step_obj.id,
                        status="EXECUTED",
                    )
                    if created:
                        scheduler.schedule_step_reminder(
                            session_id=session.id,
                            step=step_obj,
                            attempt_no=next_attempt,
                            delay_seconds=policy.reminder_interval_sec,
                            now_utc=inputs.now_utc,
                        )
                        executed_now.append(rec)

        # 5. Record device / HA failure cleanly
        for sys_code in (
            "HA_UNAVAILABLE",
            "ADAPTER_DISCONNECTED",
            "DOOR_SENSOR_UNAVAILABLE",
            "DEVICE_DISCONNECTED",
        ):
            if sys_code in exc_by_code:
                ex = exc_by_code[sys_code]
                rec, created = intel_repo.record_action_idempotent(
                    idempotency_key=f"device-failure:{ex.dedup_key}:{ex.detected_at_utc}",
                    action_type="RECORD_DEVICE_FAILURE",
                    trigger_condition=f"exception={sys_code}",
                    supporting_evidence=ex.evidence,
                    authorization_policy="system.fault_recording",
                    session_id=ex.session_id,
                    exception_id=ex.id,
                    status="EXECUTED",
                )
                if created:
                    executed_now.append(rec)

        # 6. Pause blocked routine when policy enables it and all active steps are blocked
        if (
            session is not None
            and session.fsm_state == FsmState.SESSION_ACTIVE
            and policy.auto_pause_blocked_routine
            and step_statuses
            and any(not st.completed for st in step_statuses)
            and all(st.completed or st.blocked for st in step_statuses)
        ):
            ex_blk = exc_by_code.get("TASK_BLOCKED")
            rec, created = intel_repo.record_action_idempotent(
                idempotency_key=f"pause-blocked:{session.id}:{session.routine_id}",
                action_type="PAUSE_BLOCKED_ROUTINE",
                trigger_condition="all_pending_steps_blocked_by_dependencies_or_policy",
                supporting_evidence={
                    "session_id": session.id,
                    "blocked_steps": [st.step_id for st in step_statuses if st.blocked],
                },
                authorization_policy="policy.auto_pause_blocked_routine",
                session_id=session.id,
                exception_id=ex_blk.id if ex_blk else None,
                status="EXECUTED",
            )
            if created:
                executed_now.append(rec)

        return executed_now
