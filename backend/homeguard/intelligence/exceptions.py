"""Proactive exception detection, severity classification, deduplication, and resolution."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from homeguard.domain.enums import ArrivalStatus, VerificationStatus
from homeguard.intelligence.models import (
    CorrelatedHouseholdSignals,
    HouseholdSignalInput,
    RoutineStepDependencyView,
)
from homeguard.persistence.intelligence_repository import (
    ExceptionCategory,
    ExceptionSeverity,
    HouseholdExceptionRecord,
    IntelligenceRepository,
)


@dataclass(frozen=True, slots=True)
class DetectedExceptionSpec:
    """Normalized exception candidate emitted deterministically from current signals."""

    dedup_key: str
    category: ExceptionCategory
    code: str
    severity: ExceptionSeverity
    session_id: str | None
    entity_id: str | None
    step_id: str | None
    reason: str
    evidence: dict[str, Any]
    recommended_action: str
    notify_parent: bool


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


class ProactiveExceptionEngine:
    """Detects arrival, routine, and system exceptions and resolves cleared ones automatically."""

    _MANAGED_PREFIXES: tuple[str, ...] = (
        "arrival:",
        "routine:",
        "system:",
    )

    def detect_candidates(
        self,
        inputs: HouseholdSignalInput,
        correlation: CorrelatedHouseholdSignals,
        step_statuses: tuple[RoutineStepDependencyView, ...],
    ) -> list[DetectedExceptionSpec]:
        candidates: list[DetectedExceptionSpec] = []
        session = inputs.active_session
        session_id = session.id if session is not None else None
        door_tel = inputs.door_telemetry or {}
        entity_id = str(door_tel.get("entity_id") or door_tel.get("adapter_id") or "front_door")
        conn_status = str(door_tel.get("connection_status") or "unknown").lower()
        lock_state = str(door_tel.get("lock_state") or "UNKNOWN").upper()
        last_error_code = door_tel.get("last_error_code")
        stale = bool(door_tel.get("stale", False))
        notif_prefs = inputs.policy.notification_preferences

        # 1. Arrival exceptions
        if session is not None and session.arrival_status in (
            ArrivalStatus.DOOR_OPEN_DETECTED,
            ArrivalStatus.CHILD_SELF_CONFIRMED,
        ):
            started = _parse_iso(session.started_at_utc)
            age_sec = (inputs.now_utc.astimezone(UTC) - started).total_seconds() if started else 0.0
            timed_out = age_sec >= float(inputs.policy.arrival_confirm_timeout_sec)

            if timed_out:
                candidates.append(
                    DetectedExceptionSpec(
                        dedup_key=f"arrival:timeout:{session.id}",
                        category="ARRIVAL",
                        code="ARRIVAL_TIMEOUT",
                        severity="HIGH",
                        session_id=session.id,
                        entity_id=entity_id,
                        step_id=None,
                        reason=(
                            f"Arrival session has remained unconfirmed for {int(age_sec)}s "
                            f"(threshold {inputs.policy.arrival_confirm_timeout_sec}s)."
                        ),
                        evidence={
                            "session_id": session.id,
                            "arrival_status": session.arrival_status.value,
                            "elapsed_seconds": round(age_sec, 1),
                        },
                        recommended_action=(
                            "Confirm or dismiss the arrival session in Safety or Home."
                        ),
                        notify_parent=bool(notif_prefs.get("escalate_unconfirmed_arrival", True)),
                    )
                )
            else:
                candidates.append(
                    DetectedExceptionSpec(
                        dedup_key=f"arrival:unconfirmed:{session.id}",
                        category="ARRIVAL",
                        code="UNCONFIRMED_ARRIVAL",
                        severity="INFO"
                        if session.arrival_status == ArrivalStatus.DOOR_OPEN_DETECTED
                        else "WARNING",
                        session_id=session.id,
                        entity_id=entity_id,
                        step_id=None,
                        reason=(
                            "Door open detected; awaiting child check-in and confirmation."
                            if session.arrival_status == ArrivalStatus.DOOR_OPEN_DETECTED
                            else "Child checked in; awaiting parent arrival confirmation."
                        ),
                        evidence={
                            "session_id": session.id,
                            "arrival_status": session.arrival_status.value,
                            "identity_verified": False,
                        },
                        recommended_action="Confirm arrival as parent to verify child identity.",
                        notify_parent=True,
                    )
                )

        # Conflicting signals
        for conflict in correlation.conflicts:
            if conflict.code in {"LOCK_UNLOCKED_DOOR_CLOSED", "DOOR_OPEN_WHILE_LOCKED"}:
                candidates.append(
                    DetectedExceptionSpec(
                        dedup_key=f"arrival:conflict:{conflict.code}:{session_id or 'global'}",
                        category="ARRIVAL",
                        code="CONFLICTING_SIGNALS",
                        severity="HIGH" if conflict.code == "DOOR_OPEN_WHILE_LOCKED" else "INFO",
                        session_id=session_id,
                        entity_id=entity_id,
                        step_id=None,
                        reason=conflict.explanation,
                        evidence=conflict.evidence,
                        recommended_action="Review front door lock and contact sensor alignment.",
                        notify_parent=conflict.code == "DOOR_OPEN_WHILE_LOCKED",
                    )
                )

        # Door sensor unavailable / disconnect during active session
        if conn_status == "unavailable" or lock_state == "UNAVAILABLE":
            candidates.append(
                DetectedExceptionSpec(
                    dedup_key=f"system:door_unavailable:{entity_id}",
                    category="ARRIVAL" if session_id else "SYSTEM",
                    code="DOOR_SENSOR_UNAVAILABLE",
                    severity="HIGH" if session_id else "WARNING",
                    session_id=session_id,
                    entity_id=entity_id,
                    step_id=None,
                    reason=(
                        f"Smart lock/door sensor '{entity_id}' is currently unavailable."
                        + (f" ({last_error_code})" if last_error_code else "")
                    ),
                    evidence={"entity_id": entity_id, "connection_status": conn_status},
                    recommended_action="Check Home Assistant / Bluetooth bridge power and signal.",
                    notify_parent=bool(notif_prefs.get("notify_device_disconnect", True)),
                )
            )
        elif session_id is not None and conn_status in {"disconnected", "reconnecting"}:
            candidates.append(
                DetectedExceptionSpec(
                    dedup_key=f"arrival:device_disconnect:{session_id}:{entity_id}",
                    category="ARRIVAL",
                    code="DEVICE_DISCONNECTED",
                    severity="HIGH",
                    session_id=session_id,
                    entity_id=entity_id,
                    step_id=None,
                    reason=(
                        f"Door adapter '{entity_id}' disconnected during session {session_id}."
                    ),
                    evidence={"session_id": session_id, "connection_status": conn_status},
                    recommended_action="Preserve arrival state and restore adapter connection.",
                    notify_parent=bool(notif_prefs.get("notify_device_disconnect", True)),
                )
            )

        # 2. Routine exceptions
        if session is not None:
            for st in step_statuses:
                if st.blocked and not st.completed:
                    candidates.append(
                        DetectedExceptionSpec(
                            dedup_key=f"routine:blocked:{session.id}:{st.step_id}",
                            category="ROUTINE",
                            code="TASK_BLOCKED",
                            severity="WARNING",
                            session_id=session.id,
                            entity_id=None,
                            step_id=st.step_id,
                            reason=st.blocked_reason or f"Task '{st.title}' is blocked.",
                            evidence={
                                "step_id": st.step_id,
                                "depends_on_step_id": st.depends_on_step_id,
                                "requires_parent_confirmation": st.requires_parent_confirmation,
                            },
                            recommended_action=(
                                "Satisfy prerequisite task or confirm parent approval."
                            ),
                            notify_parent=True,
                        )
                    )
                if st.overdue and not st.completed:
                    candidates.append(
                        DetectedExceptionSpec(
                            dedup_key=f"routine:overdue:{session.id}:{st.step_id}",
                            category="ROUTINE",
                            code="TASK_OVERDUE",
                            severity="WARNING",
                            session_id=session.id,
                            entity_id=None,
                            step_id=st.step_id,
                            reason=(
                                f"Routine task '{st.title}' exceeded {st.overdue_seconds}s window."
                            ),
                            evidence={
                                "step_id": st.step_id,
                                "overdue_seconds": st.overdue_seconds,
                            },
                            recommended_action=(
                                "Check child progress or issue a parent confirmation."
                            ),
                            notify_parent=bool(notif_prefs.get("notify_routine_overdue", True)),
                        )
                    )
                if not st.completed and st.reminder_attempts >= st.max_reminders:
                    candidates.append(
                        DetectedExceptionSpec(
                            dedup_key=f"routine:ineffective_reminders:{session.id}:{st.step_id}",
                            category="ROUTINE",
                            code="INEFFECTIVE_REMINDERS",
                            severity="HIGH",
                            session_id=session.id,
                            entity_id=None,
                            step_id=st.step_id,
                            reason=(
                                f"Reached {st.reminder_attempts}/{st.max_reminders} reminders for "
                                f"'{st.title}' without completion."
                            ),
                            evidence={
                                "step_id": st.step_id,
                                "attempts": st.reminder_attempts,
                                "max_reminders": st.max_reminders,
                            },
                            recommended_action="Parent check-in recommended for unfinished task.",
                            notify_parent=True,
                        )
                    )
                if (
                    st.completed
                    and st.verification_status == VerificationStatus.CHILD_REPORTED
                    and st.verification_mode == VerificationStatus.SENSOR_VERIFIED
                ):
                    candidates.append(
                        DetectedExceptionSpec(
                            dedup_key=f"routine:unverified_child_report:{session.id}:{st.step_id}",
                            category="ROUTINE",
                            code="CHILD_REPORT_UNVERIFIED",
                            severity="WARNING",
                            session_id=session.id,
                            entity_id=None,
                            step_id=st.step_id,
                            reason=(
                                f"'{st.title}' was child-reported only while physical sensor "
                                "verification is unavailable; status kept as CHILD_REPORTED."
                            ),
                            evidence={
                                "step_id": st.step_id,
                                "expected_mode": st.verification_mode.value,
                                "recorded_status": st.verification_status.value,
                            },
                            recommended_action="Verify completion visually or via parent override.",
                            notify_parent=True,
                        )
                    )

        # 3. System exceptions
        if inputs.ha_configured and not inputs.ha_connected:
            candidates.append(
                DetectedExceptionSpec(
                    dedup_key="system:ha_unavailable",
                    category="SYSTEM",
                    code="HA_UNAVAILABLE",
                    severity="HIGH",
                    session_id=session_id,
                    entity_id=entity_id,
                    step_id=None,
                    reason="Configured local Home Assistant server is unreachable or degraded.",
                    evidence={"ha_mode": inputs.ha_mode, "error_code": last_error_code},
                    recommended_action=(
                        "Verify local Home Assistant process at port 8123 and token."
                    ),
                    notify_parent=bool(notif_prefs.get("notify_device_disconnect", True)),
                )
            )
        if conn_status in {"disconnected", "stopped"} and not (
            inputs.ha_configured and not inputs.ha_connected
        ):
            candidates.append(
                DetectedExceptionSpec(
                    dedup_key=f"system:adapter_disconnected:{door_tel.get('adapter_id', 'door')}",
                    category="SYSTEM",
                    code="ADAPTER_DISCONNECTED",
                    severity="HIGH",
                    session_id=session_id,
                    entity_id=entity_id,
                    step_id=None,
                    reason="Door/lock adapter is disconnected or stopped.",
                    evidence={"connection_status": conn_status, "error_code": last_error_code},
                    recommended_action="Check hardware bridge or send development heartbeat.",
                    notify_parent=bool(notif_prefs.get("notify_device_disconnect", True)),
                )
            )
        if not inputs.database_ready or inputs.degraded_mode:
            candidates.append(
                DetectedExceptionSpec(
                    dedup_key="system:db_unavailable",
                    category="SYSTEM",
                    code="DB_UNAVAILABLE",
                    severity="CRITICAL",
                    session_id=session_id,
                    entity_id=None,
                    step_id=None,
                    reason="Encrypted SQLCipher database is degraded or unavailable.",
                    evidence={
                        "database_ready": inputs.database_ready,
                        "degraded_mode": inputs.degraded_mode,
                    },
                    recommended_action=(
                        "Inspect Safety Centre and authorize operational storage recovery."
                    ),
                    notify_parent=True,
                )
            )
        if stale or last_error_code == "STALE_EVENT":
            candidates.append(
                DetectedExceptionSpec(
                    dedup_key=f"system:stale_sensor:{entity_id}",
                    category="SYSTEM",
                    code="STALE_SENSOR_STATE",
                    severity="WARNING",
                    session_id=session_id,
                    entity_id=entity_id,
                    step_id=None,
                    reason=(
                        "Sensor telemetry is stale or delayed beyond freshness threshold."
                    ),
                    evidence={
                        "entity_id": entity_id,
                        "last_event_utc": door_tel.get("last_event_utc"),
                    },
                    recommended_action=(
                        "Confirm fresh state update from Home Assistant or SwitchBot sensor."
                    ),
                    notify_parent=True,
                )
            )
        if last_error_code == "INVALID_HA_PAYLOAD" or correlation.duplicate_or_replay_count > 0:
            candidates.append(
                DetectedExceptionSpec(
                    dedup_key=f"system:invalid_or_dup:{entity_id}:{last_error_code or 'dup'}",
                    category="SYSTEM",
                    code="INVALID_OR_DUPLICATE_EVENT",
                    severity="INFO",
                    session_id=session_id,
                    entity_id=entity_id,
                    step_id=None,
                    reason=(
                        "Ignored invalid or duplicate sensor events safely "
                        f"(duplicates={correlation.duplicate_or_replay_count}, "
                        f"code={last_error_code})."
                    ),
                    evidence={
                        "duplicate_count": correlation.duplicate_or_replay_count,
                        "error_code": last_error_code,
                    },
                    recommended_action=(
                        "No manual intervention needed unless error repeats rapidly."
                    ),
                    notify_parent=False,
                )
            )
        if inputs.last_event_processing_error:
            candidates.append(
                DetectedExceptionSpec(
                    dedup_key="system:event_processing_failed",
                    category="SYSTEM",
                    code="EVENT_PROCESSING_FAILED",
                    severity="HIGH",
                    session_id=session_id,
                    entity_id=entity_id,
                    step_id=None,
                    reason=f"Event processing error: {inputs.last_event_processing_error}",
                    evidence={"error": inputs.last_event_processing_error},
                    recommended_action="Review backend logs and adapter status.",
                    notify_parent=True,
                )
            )
        return candidates

    def reconcile(
        self,
        *,
        repo: IntelligenceRepository,
        inputs: HouseholdSignalInput,
        correlation: CorrelatedHouseholdSignals,
        step_statuses: tuple[RoutineStepDependencyView, ...],
    ) -> tuple[list[HouseholdExceptionRecord], list[HouseholdExceptionRecord]]:
        """Persist current open exceptions idempotently and resolve cleared conditions."""
        candidates = self.detect_candidates(inputs, correlation, step_statuses)
        active_keys = {c.dedup_key for c in candidates}
        newly_created: list[HouseholdExceptionRecord] = []

        for spec in candidates:
            rec, created = repo.upsert_open_exception(
                dedup_key=spec.dedup_key,
                category=spec.category,
                code=spec.code,
                severity=spec.severity,
                session_id=spec.session_id,
                entity_id=spec.entity_id,
                step_id=spec.step_id,
                reason=spec.reason,
                evidence=spec.evidence,
                recommended_action=spec.recommended_action,
                parent_notified=spec.notify_parent,
            )
            if created:
                newly_created.append(rec)

        existing_open = repo.list_exceptions(include_resolved=False, limit=200)
        for ex in existing_open:
            if ex.dedup_key.startswith(self._MANAGED_PREFIXES) and ex.dedup_key not in active_keys:
                repo.resolve_exception_by_dedup_key(
                    dedup_key=ex.dedup_key,
                    resolved_by="SYSTEM",
                    resolution_note="Condition cleared cleanly during contextual re-evaluation.",
                )

        current_open = repo.list_exceptions(include_resolved=False, limit=100)
        return current_open, newly_created
