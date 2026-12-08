"""Normalization from heterogeneous smart-door payloads to canonical DoorEvent."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from homeguard.adapters.door.models import (
    AdapterHealthState,
    DoorEvent,
    DoorEventType,
    DoorNormalizationError,
    DoorPhysicalState,
)

# Forbidden credential, biometric, and identity keys that must never enter canonical events.
_FORBIDDEN_CREDENTIAL_KEYS: frozenset[str] = frozenset(
    {
        "badge_id",
        "biometric",
        "biometric_id",
        "code",
        "credential",
        "credential_id",
        "face_id",
        "fingerprint",
        "key_fob",
        "nfc_uid",
        "passcode",
        "pin",
        "pin_code",
        "rfid",
        "template",
        "unlock_user",
        "user_id",
        "user_name",
        "username",
    }
)

_EVENT_TYPE_ALIASES: dict[str, DoorEventType] = {
    "door_opened": DoorEventType.DOOR_OPENED,
    "open": DoorEventType.DOOR_OPENED,
    "opened": DoorEventType.DOOR_OPENED,
    "contact_open": DoorEventType.DOOR_OPENED,
    "entry_open": DoorEventType.DOOR_OPENED,
    "door_closed": DoorEventType.DOOR_CLOSED,
    "close": DoorEventType.DOOR_CLOSED,
    "closed": DoorEventType.DOOR_CLOSED,
    "contact_closed": DoorEventType.DOOR_CLOSED,
    "lock_changed": DoorEventType.LOCK_CHANGED,
    "locked": DoorEventType.LOCK_CHANGED,
    "unlocked": DoorEventType.LOCK_CHANGED,
    "lock_state_changed": DoorEventType.LOCK_CHANGED,
    "door_propped_open": DoorEventType.DOOR_PROPPED_OPEN,
    "propped_open": DoorEventType.DOOR_PROPPED_OPEN,
    "ajar": DoorEventType.DOOR_PROPPED_OPEN,
    "forced_entry": DoorEventType.FORCED_ENTRY,
    "tamper": DoorEventType.FORCED_ENTRY,
    "forced": DoorEventType.FORCED_ENTRY,
    "heartbeat": DoorEventType.HEARTBEAT,
    "ping": DoorEventType.HEARTBEAT,
    "keepalive": DoorEventType.HEARTBEAT,
}

_DOOR_STATE_ALIASES: dict[str, DoorPhysicalState] = {
    "open": DoorPhysicalState.OPEN,
    "opened": DoorPhysicalState.OPEN,
    "ajar": DoorPhysicalState.OPEN,
    "closed": DoorPhysicalState.CLOSED,
    "shut": DoorPhysicalState.CLOSED,
    "unknown": DoorPhysicalState.UNKNOWN,
}


def _strip_forbidden_fields(
    payload: Mapping[str, Any],
    *,
    reject_credentials: bool,
) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for raw_key, value in payload.items():
        if not isinstance(raw_key, str):
            raise DoorNormalizationError("payload keys must be strings")
        normalized_key = raw_key.strip().lower()
        if normalized_key in _FORBIDDEN_CREDENTIAL_KEYS:
            if reject_credentials:
                raise DoorNormalizationError(
                    f"credential/biometric field {raw_key!r} is forbidden in canonical door events"
                )
            continue
        if isinstance(value, Mapping):
            cleaned[raw_key] = _strip_forbidden_fields(value, reject_credentials=reject_credentials)
        else:
            cleaned[raw_key] = value
    return cleaned


def _require_non_empty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DoorNormalizationError(f"{field_name} must be a non-empty string")
    return value.strip()


def _parse_int_non_bool(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DoorNormalizationError(f"{field_name} must be a non-negative integer")
    return int(value)


def _parse_timestamp_utc(raw_value: Any) -> datetime:
    if raw_value is None:
        return datetime.now(tz=UTC)
    if isinstance(raw_value, datetime):
        if raw_value.tzinfo is None:
            raise DoorNormalizationError("occurred_at_utc datetime must be timezone-aware")
        return raw_value.astimezone(UTC)
    if isinstance(raw_value, str):
        candidate = raw_value.strip()
        if not candidate:
            raise DoorNormalizationError("occurred_at_utc string must be non-empty")
        if candidate.endswith("Z"):
            candidate = candidate[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(candidate)
        except ValueError as exc:
            raise DoorNormalizationError(
                f"invalid occurred_at_utc timestamp: {raw_value!r}"
            ) from exc
        if parsed.tzinfo is None:
            raise DoorNormalizationError("occurred_at_utc timestamp must include timezone offset")
        return parsed.astimezone(UTC)
    raise DoorNormalizationError(
        "occurred_at_utc must be an ISO-8601 string or timezone-aware datetime"
    )


def _parse_event_type(raw_event_type: Any) -> DoorEventType:
    if isinstance(raw_event_type, DoorEventType):
        return raw_event_type
    if not isinstance(raw_event_type, str):
        raise DoorNormalizationError("event_type must be a string")
    normalized = raw_event_type.strip().lower().replace("-", "_").replace(" ", "_")
    mapped = _EVENT_TYPE_ALIASES.get(normalized)
    if mapped is None:
        raise DoorNormalizationError(f"unsupported door event_type: {raw_event_type!r}")
    return mapped


def _parse_door_state(raw_state: Any, event_type: DoorEventType) -> DoorPhysicalState:
    if isinstance(raw_state, DoorPhysicalState):
        return raw_state
    if raw_state is None:
        if event_type in (DoorEventType.DOOR_OPENED, DoorEventType.DOOR_PROPPED_OPEN):
            return DoorPhysicalState.OPEN
        if event_type == DoorEventType.DOOR_CLOSED:
            return DoorPhysicalState.CLOSED
        return DoorPhysicalState.UNKNOWN
    if not isinstance(raw_state, str):
        raise DoorNormalizationError("door_state must be a string when provided")
    mapped = _DOOR_STATE_ALIASES.get(raw_state.strip().lower())
    if mapped is None:
        raise DoorNormalizationError(f"unsupported door_state: {raw_state!r}")
    return mapped


def _parse_health_state(raw_health: Any) -> AdapterHealthState:
    if raw_health is None:
        return AdapterHealthState.HEALTHY
    if isinstance(raw_health, AdapterHealthState):
        return raw_health
    if not isinstance(raw_health, str):
        raise DoorNormalizationError("health_state must be a string")
    candidate = raw_health.strip().upper()
    try:
        return AdapterHealthState(candidate)
    except ValueError as exc:
        raise DoorNormalizationError(f"unsupported health_state: {raw_health!r}") from exc


def normalize_raw_door_payload(
    payload: Mapping[str, Any],
    *,
    default_adapter_id: str | None = None,
    reject_credentials: bool = True,
) -> DoorEvent:
    """Normalize a raw bridge/simulator payload into a credential-agnostic DoorEvent.

    Args:
        payload: Raw payload dictionary from a smart-door bridge or simulator.
        default_adapter_id: Fallback adapter identifier when not in ``payload``.
        reject_credentials: When True (default), raise ``DoorNormalizationError`` if
            biometric/PIN/user credential keys are present. When False, strip them.
    """
    if not isinstance(payload, Mapping):
        raise DoorNormalizationError("payload must be a mapping")

    sanitized = _strip_forbidden_fields(payload, reject_credentials=reject_credentials)

    raw_event_type = sanitized.get("event_type") or sanitized.get("type") or sanitized.get("event")
    event_type = _parse_event_type(raw_event_type)

    raw_door_id = sanitized.get("door_id") or sanitized.get("door") or sanitized.get("entity_id")
    door_id = _require_non_empty_str(raw_door_id, "door_id")

    raw_adapter = (
        sanitized.get("source_adapter")
        or sanitized.get("adapter_id")
        or default_adapter_id
    )
    source_adapter = _require_non_empty_str(raw_adapter, "source_adapter")

    if "sequence_no" not in sanitized:
        raise DoorNormalizationError("sequence_no is required")
    sequence_no = _parse_int_non_bool(sanitized["sequence_no"], "sequence_no")

    raw_external_id = (
        sanitized.get("external_event_id")
        or sanitized.get("vendor_event_id")
        or sanitized.get("message_id")
    )
    if raw_external_id is not None:
        external_event_id = _require_non_empty_str(raw_external_id, "external_event_id")
    else:
        external_event_id = f"{source_adapter}:{door_id}:{sequence_no}"

    raw_event_id = sanitized.get("event_id")
    event_id = (
        _require_non_empty_str(raw_event_id, "event_id")
        if raw_event_id is not None
        else str(uuid4())
    )

    raw_timestamp = sanitized.get("occurred_at_utc") or sanitized.get("timestamp")
    occurred_at_utc = _parse_timestamp_utc(raw_timestamp)

    raw_state = (
        sanitized.get("door_state")
        if "door_state" in sanitized
        else sanitized.get("contact_state")
    )
    door_state = _parse_door_state(raw_state, event_type)
    health_state = _parse_health_state(sanitized.get("health_state"))

    return DoorEvent(
        event_id=event_id,
        occurred_at_utc=occurred_at_utc,
        door_id=door_id,
        event_type=event_type,
        door_state=door_state,
        sequence_no=sequence_no,
        source_adapter=source_adapter,
        health_state=health_state,
        external_event_id=external_event_id,
    )
