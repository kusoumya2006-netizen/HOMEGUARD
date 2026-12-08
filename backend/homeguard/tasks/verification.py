"""Five-category step verification & strict SENSOR_VERIFIED mapping checks (Phase 8)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from homeguard.domain.enums import VerificationStatus
from homeguard.persistence.session_repository import TaskStepRecord

DEFAULT_MAX_SENSOR_AGE_SECONDS = 300.0
DEFAULT_MAX_SENSOR_FUTURE_SKEW_SECONDS = 30.0

_FORBIDDEN_INDIRECT_PROXY_PREFIXES: tuple[str, ...] = (
    "inferred",
    "motion_near",
    "voice_claim",
    "timer_proxy",
    "assumed",
    "heuristic",
)


class SensorMappingValidationError(ValueError):
    """Raised when a SENSOR_VERIFIED step omits hardware proof or uses an indirect proxy."""


@dataclass(frozen=True, slots=True)
class SensorMapping:
    """Explicit hardware sensor-to-physical-fact mapping for SENSOR_VERIFIED tasks."""

    sensor_id: str
    expected_sensor_event: str
    established_physical_fact: str


@dataclass(frozen=True, slots=True)
class PhysicalSensorEvent:
    """Canonical physical hardware event consumed strictly for SENSOR_VERIFIED proof."""

    sensor_id: str
    event_name: str
    observed_at_utc: datetime
    source_adapter: str


@dataclass(frozen=True, slots=True)
class StepEvaluationResult:
    """Authoritative 5-category provenance result preventing false physical claims."""

    verification_status: VerificationStatus
    display_badge: str
    reason: str
    established_physical_fact: str | None = None
    step_completed: bool = True


def validate_sensor_mapping(
    *,
    verification_mode: VerificationStatus,
    sensor_id: str | None,
    expected_sensor_event: str | None,
    established_physical_fact: str | None,
) -> SensorMapping | None:
    """Validate strict SENSOR_VERIFIED mapping rules and reject indirect heuristic proxies."""
    if verification_mode != VerificationStatus.SENSOR_VERIFIED:
        return None

    sid = (sensor_id or "").strip()
    evt = (expected_sensor_event or "").strip()
    fact = (established_physical_fact or "").strip()
    if not sid or not evt or not fact:
        raise SensorMappingValidationError(
            "SENSOR_VERIFIED step requires non-empty sensor_id, "
            "expected_sensor_event, and established_physical_fact."
        )

    fact_lower = fact.lower()
    evt_lower = evt.lower()
    for bad in _FORBIDDEN_INDIRECT_PROXY_PREFIXES:
        if bad in fact_lower or bad in evt_lower:
            raise SensorMappingValidationError(
                f"Indirect proxy '{bad}' cannot establish SENSOR_VERIFIED physical proof."
            )

    return SensorMapping(
        sensor_id=sid,
        expected_sensor_event=evt,
        established_physical_fact=fact,
    )


def evaluate_step_completion(
    step: TaskStepRecord,
    *,
    sensor_event: PhysicalSensorEvent | None = None,
    parent_override: VerificationStatus | None = None,
    child_reported: bool = False,
    elapsed_seconds: float | None = None,
    required_duration_seconds: float | None = None,
    timed_out: bool = False,
    now_utc: datetime | None = None,
    session_started_at_utc: datetime | None = None,
    max_sensor_age_seconds: float = DEFAULT_MAX_SENSOR_AGE_SECONDS,
    max_future_skew_seconds: float = DEFAULT_MAX_SENSOR_FUTURE_SKEW_SECONDS,
) -> StepEvaluationResult | None:
    """Deterministically evaluate a step across all 5 verification categories.

    Returns ``None`` if no completion condition has been met yet (e.g., child speech on
    a ``SENSOR_VERIFIED`` step does NOT establish ``SENSOR_VERIFIED``).
    """
    if parent_override == VerificationStatus.PARENT_VERIFIED:
        return StepEvaluationResult(
            verification_status=VerificationStatus.PARENT_VERIFIED,
            display_badge="Verified by Parent",
            reason="parent_override_verified",
            established_physical_fact=None,
        )
    if parent_override == VerificationStatus.UNVERIFIED:
        return StepEvaluationResult(
            verification_status=VerificationStatus.UNVERIFIED,
            display_badge="Marked Unverified by Parent",
            reason="parent_override_unverified",
            established_physical_fact=None,
        )

    if step.verification_mode == VerificationStatus.SENSOR_VERIFIED:
        mapping = validate_sensor_mapping(
            verification_mode=step.verification_mode,
            sensor_id=step.sensor_id,
            expected_sensor_event=step.expected_sensor_event,
            established_physical_fact=step.established_physical_fact,
        )
        assert mapping is not None
        if (
            sensor_event is not None
            and sensor_event.sensor_id == mapping.sensor_id
            and sensor_event.event_name == mapping.expected_sensor_event
        ):
            observed = sensor_event.observed_at_utc
            if observed.tzinfo is None:
                return None
            observed_utc = observed.astimezone(UTC)
            if (
                session_started_at_utc is not None
                and session_started_at_utc.tzinfo is not None
                and observed_utc < session_started_at_utc.astimezone(UTC)
            ):
                return None
            if now_utc is not None:
                ref_utc = now_utc.astimezone(UTC) if now_utc.tzinfo else now_utc.replace(tzinfo=UTC)
                age_sec = (ref_utc - observed_utc).total_seconds()
                if age_sec > max_sensor_age_seconds or age_sec < -max_future_skew_seconds:
                    return None
            return StepEvaluationResult(
                verification_status=VerificationStatus.SENSOR_VERIFIED,
                display_badge=f"Sensor Verified: {mapping.established_physical_fact}",
                reason=f"sensor_event:{mapping.expected_sensor_event}",
                established_physical_fact=mapping.established_physical_fact,
            )
        if timed_out:
            return StepEvaluationResult(
                verification_status=VerificationStatus.UNVERIFIED,
                display_badge="Unverified (No Sensor Confirmation)",
                reason="sensor_confirmation_timeout",
                established_physical_fact=None,
            )
        # Child voice alone cannot upgrade a SENSOR_VERIFIED task.
        return None

    if step.verification_mode == VerificationStatus.DURATION_ELAPSED:
        if (
            elapsed_seconds is not None
            and required_duration_seconds is not None
            and elapsed_seconds >= required_duration_seconds
        ):
            return StepEvaluationResult(
                verification_status=VerificationStatus.DURATION_ELAPSED,
                display_badge="Timer Elapsed (Unverified Physical Completion)",
                reason="duration_elapsed_timer",
                established_physical_fact=None,
            )
        if timed_out:
            return StepEvaluationResult(
                verification_status=VerificationStatus.UNVERIFIED,
                display_badge="Unverified (Timer Cancelled/Timed Out)",
                reason="duration_not_completed",
                established_physical_fact=None,
            )
        return None

    if step.verification_mode == VerificationStatus.CHILD_REPORTED and child_reported:
        return StepEvaluationResult(
            verification_status=VerificationStatus.CHILD_REPORTED,
            display_badge="Child Self-Reported (Unverified)",
            reason="child_reported",
            established_physical_fact=None,
        )

    if timed_out or step.verification_mode == VerificationStatus.UNVERIFIED and child_reported:
        return StepEvaluationResult(
            verification_status=VerificationStatus.UNVERIFIED,
            display_badge="Unverified",
            reason="timed_out_or_unverified" if timed_out else "explicit_unverified",
            established_physical_fact=None,
        )

    return None
