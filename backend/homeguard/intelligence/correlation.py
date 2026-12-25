"""Deterministic multi-signal correlation & conflict detection across devices & workflows."""

from __future__ import annotations

from datetime import UTC, datetime

from homeguard.domain.enums import ArrivalStatus, FsmState, VerificationStatus
from homeguard.intelligence.models import (
    CorrelatedHouseholdSignals,
    HouseholdSignalInput,
    RoutineStepDependencyView,
    SignalConflict,
)


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def evaluate_routine_step_statuses(
    inputs: HouseholdSignalInput,
) -> tuple[RoutineStepDependencyView, ...]:
    """Compute dependency blockage, overdue state, & reminder counts for each step."""
    states_by_step = {st.step_id: st for st in inputs.step_states}
    reminders_by_step: dict[str, int] = {}
    latest_reminder_by_step: dict[str, datetime] = {}
    for rem in inputs.reminders:
        reminders_by_step[rem.step_id] = max(reminders_by_step.get(rem.step_id, 0), rem.attempt_no)
        fired_ts = _parse_iso(rem.last_fired_at_utc or rem.due_at_utc)
        if fired_ts is not None:
            prev = latest_reminder_by_step.get(rem.step_id)
            if prev is None or fired_ts > prev:
                latest_reminder_by_step[rem.step_id] = fired_ts

    session_start = (
        _parse_iso(inputs.active_session.started_at_utc) if inputs.active_session else None
    )
    arrival_status = inputs.arrival_status
    is_parent_confirmed = arrival_status == ArrivalStatus.PARENT_CONFIRMED

    views: list[RoutineStepDependencyView] = []
    for step in sorted(inputs.routine_steps, key=lambda s: s.step_order):
        rule = inputs.step_rules.get(step.id)
        recorded = states_by_step.get(step.id)
        completed = recorded is not None
        depends_on = rule.depends_on_step_id if rule is not None else None
        req_parent = bool(
            (rule is not None and rule.requires_parent_confirmation)
            or (rule is not None and rule.condition_type == "PARENT_CONFIRMED")
            or inputs.policy.require_parent_confirm_for_routine
        )
        overdue_limit = (
            rule.overdue_after_sec
            if rule is not None
            else inputs.policy.routine_overdue_threshold_sec
        )

        blocked = False
        blocked_reason: str | None = None
        if not completed and inputs.active_session is not None:
            if inputs.emergency_active:
                blocked = True
                blocked_reason = "Blocked while emergency response is active."
            elif req_parent and not is_parent_confirmed:
                blocked = True
                blocked_reason = (
                    "Waiting for parent arrival confirmation before activating or advancing task."
                )
            elif depends_on is not None:
                prereq_state = states_by_step.get(depends_on)
                if (
                    prereq_state is None
                    or prereq_state.verification_status == VerificationStatus.UNVERIFIED
                ):
                    prereq_title = next(
                        (s.title for s in inputs.routine_steps if s.id == depends_on),
                        depends_on,
                    )
                    blocked = True
                    blocked_reason = f"Prerequisite task not yet satisfied: {prereq_title}."

        overdue = False
        if (
            not completed
            and not blocked
            and inputs.active_session is not None
            and inputs.active_session.ended_at_utc is None
            and session_start is not None
            and inputs.fsm_state == FsmState.SESSION_ACTIVE
        ):
            elapsed = (inputs.now_utc.astimezone(UTC) - session_start).total_seconds()
            overdue = elapsed >= float(overdue_limit)

        views.append(
            RoutineStepDependencyView(
                step_id=step.id,
                step_order=step.step_order,
                title=step.title,
                verification_mode=step.verification_mode,
                completed=completed,
                verification_status=recorded.verification_status if recorded else None,
                blocked=blocked,
                blocked_reason=blocked_reason,
                depends_on_step_id=depends_on,
                requires_parent_confirmation=req_parent,
                overdue=overdue,
                overdue_seconds=overdue_limit,
                reminder_attempts=reminders_by_step.get(step.id, 0),
                max_reminders=step.max_reminders,
                completed_at_utc=recorded.completed_at_utc if recorded else None,
            )
        )
    return tuple(views)


class MultiSignalCorrelator:
    """Correlates door, lock, adapter health, arrival, and routine signals into one context."""

    def correlate(self, inputs: HouseholdSignalInput) -> CorrelatedHouseholdSignals:
        session = inputs.active_session
        session_id = session.id if session is not None else None
        door_tel = inputs.door_telemetry or {}
        lock_state = str(door_tel.get("lock_state") or "UNKNOWN").upper()
        door_state = str(door_tel.get("door_state") or "UNKNOWN").upper()
        conn_status = str(door_tel.get("connection_status") or "unknown").lower()
        source_ui = str(door_tel.get("source") or "UNKNOWN").upper()
        last_err_code = door_tel.get("last_error_code")

        conflicts: list[SignalConflict] = []
        dup_count = sum(
            1 for ev in inputs.recent_door_events if ev.disposition == "DUPLICATE_IGNORED"
        )

        # Conflict 1: Lock UNLOCKED while Door contact reports CLOSED (or no door-open event)
        if lock_state == "UNLOCKED" and door_state == "CLOSED":
            conflicts.append(
                SignalConflict(
                    code="LOCK_UNLOCKED_DOOR_CLOSED",
                    severity="INFO",
                    summary="Lock unlocked while door remains closed",
                    explanation=(
                        "Front door lock reported UNLOCKED, while the door contact sensor still "
                        "reports CLOSED. Arrival verification has not started because unlocking "
                        "alone does not prove entry."
                    ),
                    evidence={
                        "lock_state": lock_state,
                        "door_state": door_state,
                        "source": source_ui,
                    },
                )
            )
        elif door_state == "OPEN" and lock_state == "LOCKED":
            conflicts.append(
                SignalConflict(
                    code="DOOR_OPEN_WHILE_LOCKED",
                    severity="HIGH",
                    summary="Contradictory door and lock signals detected",
                    explanation=(
                        "Door contact sensor reports OPEN while the lock still reports LOCKED. "
                        "Preserving separate evidence without automatically verifying identity or "
                        "manufacturing an emergency."
                    ),
                    evidence={
                        "lock_state": lock_state,
                        "door_state": door_state,
                        "source": source_ui,
                    },
                )
            )

        # Conflict 2: Device disconnection/unavailability during active arrival/routine session
        if session is not None and conn_status in {"disconnected", "unavailable", "reconnecting"}:
            conflicts.append(
                SignalConflict(
                    code="DEVICE_DISCONNECTED_DURING_SESSION",
                    severity="HIGH",
                    summary="Sensor device offline during active household session",
                    explanation=(
                        f"Door/lock adapter transitioned to '{conn_status}' while session "
                        f"{session.id} remains unresolved. Existing session state is preserved "
                        "safely without fabricating sensor confirmation."
                    ),
                    evidence={
                        "session_id": session.id,
                        "connection_status": conn_status,
                        "error_code": last_err_code,
                    },
                )
            )

        # Conflict 3: Door opened while storage/system was degraded or adapter offline
        offline_event = bool(
            (inputs.degraded_mode or not inputs.database_ready) and door_state == "OPEN"
        )
        if offline_event:
            conflicts.append(
                SignalConflict(
                    code="DOOR_OPEN_WHILE_OFFLINE",
                    severity="CRITICAL",
                    summary="Door opening observed while persistent storage is degraded",
                    explanation=(
                        "Physical door activity occurred while encrypted persistence was "
                        "unavailable. Degraded recovery guard halts normal progression until "
                        "parent recovery completes."
                    ),
                    evidence={"door_state": door_state, "database_ready": inputs.database_ready},
                )
            )

        # Conflict 4: Routine pending while arrival confirmation is still unverified
        if (
            session is not None
            and session.fsm_state == FsmState.SESSION_ACTIVE
            and session.arrival_status == ArrivalStatus.CHILD_SELF_CONFIRMED
            and inputs.policy.require_parent_confirm_for_routine
        ):
            conflicts.append(
                SignalConflict(
                    code="ROUTINE_PENDING_PARENT_CONFIRMATION",
                    severity="WARNING",
                    summary="Routine gated pending parent arrival confirmation",
                    explanation=(
                        "Child confirmed arrival, but parent policy requires explicit "
                        "PARENT_CONFIRMED verification before routine tasks activate."
                    ),
                    evidence={
                        "session_id": session.id,
                        "arrival_status": session.arrival_status.value,
                    },
                )
            )

        # Conflict 5: Late parent confirmation after dismissal/timeout
        if inputs.late_confirmation_attempt:
            conflicts.append(
                SignalConflict(
                    code="PARENT_CONFIRM_AFTER_TIMEOUT",
                    severity="WARNING",
                    summary="Parent confirmation received after session timed out or closed",
                    explanation=(
                        "An arrival session timed out or closed before confirmation arrived. "
                        "Start or review a fresh arrival check rather than rewriting history."
                    ),
                    evidence={"session_id": session_id},
                )
            )

        # Correlation summary & explanation
        if session is not None:
            corr_key = f"session:{session.id}"
            summary = (
                f"Active session {session.id} · {session.arrival_status.value} · "
                f"FSM {inputs.fsm_state.value}"
            )
            explanation = (
                f"Correlating {len(inputs.recent_door_events)} recent door event(s), "
                f"lock={lock_state}, door={door_state}, adapter={conn_status} ({source_ui}), "
                f"and {len(inputs.step_states)}/{len(inputs.routine_steps)} completed step(s) "
                f"within session {session.id}."
            )
        else:
            date_key = inputs.now_utc.astimezone(UTC).strftime("%Y-%m-%d")
            corr_key = f"standby:{date_key}"
            if lock_state == "UNLOCKED" and door_state != "OPEN":
                summary = "Lock unlocked at front door — awaiting physical door opening or idle"
                explanation = (
                    f"Lock reports {lock_state} while door contact is {door_state}. "
                    "No arrival session created because lock state does not prove door entry."
                )
            else:
                summary = f"Household standby · Door {door_state} · Lock {lock_state} ({source_ui})"
                explanation = (
                    f"No active arrival session. Adapter connection is {conn_status}; "
                    f"monitoring latest signals without fabricating arrivals."
                )

        return CorrelatedHouseholdSignals(
            correlation_key=corr_key,
            active_session_id=session_id,
            summary=summary,
            explanation=explanation,
            conflicts=tuple(conflicts),
            associated_signals={
                "session_id": session_id,
                "arrival_status": inputs.arrival_status.value if inputs.arrival_status else None,
                "fsm_state": inputs.fsm_state.value,
                "lock_state": lock_state,
                "door_state": door_state,
                "connection_status": conn_status,
                "source": source_ui,
                "battery_level": door_tel.get("battery_level"),
                "database_ready": inputs.database_ready,
                "ha_connected": inputs.ha_connected,
                "duplicate_ignored_count": dup_count,
            },
            duplicate_or_replay_count=dup_count,
            offline_event_detected=offline_event,
            late_confirmation_detected=inputs.late_confirmation_attempt,
        )
