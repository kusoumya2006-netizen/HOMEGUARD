"""Encrypted SQLCipher repository for smart-home devices, rooms, automations, & history."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar
from uuid import uuid4

from homeguard.domain.enums import Role
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    SqlCipherConnection,
    open_encrypted_connection,
)
from homeguard.persistence.errors import PersistenceError
from homeguard.persistence.keys import KeyProvider
from homeguard.smarthome.models import (
    DiscoveredSmartDevice,
    HaAutomationExecutionRecord,
    HaAutomationRuleRecord,
    HaSafetyAcknowledgementRecord,
    SmartAutomationRuleRecord,
    SmartAutomationTrigger,
    SmartDeviceEventRecord,
    SmartDeviceProvider,
    SmartDeviceRecord,
    SmartDeviceType,
    SmartEventOutcome,
    SmartRoomPermissionRecord,
)


def _utc_iso(ts: datetime | None = None) -> str:
    return (ts or datetime.now(tz=UTC)).astimezone(UTC).isoformat()


_DEFAULT_AUTOMATION_SEED: tuple[
    tuple[str, str, SmartAutomationTrigger, str, dict[str, Any]], ...
] = (
    (
        "auto-child-arrival-hallway",
        "Child arrival hallway lighting",
        "CHILD_ARRIVAL",
        "Hallway",
        {"action": "turn_on", "brightness_pct": 85, "color_temp_kelvin": 3500},
    ),
    (
        "auto-night-routine-dim",
        "Night routine gentle dimming",
        "NIGHT_ROUTINE",
        "Bedroom",
        {"action": "set_brightness", "brightness_pct": 25, "color_temp_kelvin": 2400},
    ),
    (
        "auto-emergency-safety-light",
        "Emergency full visibility lighting",
        "EMERGENCY",
        "Hallway",
        {"action": "turn_on", "brightness_pct": 100, "color_temp_kelvin": 4500},
    ),
)


class SmartDeviceRepository:
    """Thread-safe SQLCipher persistence for devices, permissions, rules, & event logs."""

    def __init__(
        self,
        *,
        db_path: Path,
        key_provider: KeyProvider,
        writer_coordinator: PrimaryWriterCoordinator,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._db_path = db_path
        self._key_provider = key_provider
        self._writer_coordinator = writer_coordinator
        self._utc_now_fn = utc_now_fn

    def _open_conn(self, *, readonly: bool = False) -> SqlCipherConnection:
        return open_encrypted_connection(
            self._db_path,
            self._key_provider.get_primary_dek(),
            readonly=readonly,
        )

    @staticmethod
    def _row_to_device(row: tuple[Any, ...]) -> SmartDeviceRecord:
        caps_raw = json.loads(str(row[6]))
        attrs_raw = json.loads(str(row[11]))
        return SmartDeviceRecord(
            id=str(row[0]),
            external_entity_id=str(row[1]),
            name=str(row[2]),
            room=str(row[3]),
            device_type=str(row[4]),  # type: ignore[arg-type]
            provider=str(row[5]),  # type: ignore[arg-type]
            capabilities=tuple(str(c) for c in caps_raw) if isinstance(caps_raw, list) else (),
            online=bool(int(row[7])),
            power_state=str(row[8]),
            brightness_pct=int(row[9]) if row[9] is not None else None,
            color_temp_kelvin=int(row[10]) if row[10] is not None else None,
            attributes=attrs_raw if isinstance(attrs_raw, dict) else {},
            parent_controllable=bool(int(row[12])),
            caregiver_controllable=bool(int(row[13])),
            automation_allowed=bool(int(row[14])),
            manual_override_active=bool(int(row[15])),
            manual_override_until_utc=str(row[16]) if row[16] is not None else None,
            consecutive_failures=int(row[17]),
            last_error_code=str(row[18]) if row[18] is not None else None,
            last_error_detail=str(row[19]) if row[19] is not None else None,
            last_communicated_utc=str(row[20]),
            updated_at_utc=str(row[21]),
        )

    @staticmethod
    def _row_to_room_perm(row: tuple[Any, ...]) -> SmartRoomPermissionRecord:
        return SmartRoomPermissionRecord(
            room=str(row[0]),
            automation_enabled=bool(int(row[1])),
            caregiver_control_allowed=bool(int(row[2])),
            max_brightness_pct=int(row[3]),
            emergency_override_allowed=bool(int(row[4])),
            updated_at_utc=str(row[5]),
            updated_by=str(row[6]),
        )

    @staticmethod
    def _row_to_rule(row: tuple[Any, ...]) -> SmartAutomationRuleRecord:
        payload_raw = json.loads(str(row[5]))
        return SmartAutomationRuleRecord(
            id=str(row[0]),
            name=str(row[1]),
            trigger_type=str(row[2]),  # type: ignore[arg-type]
            target_room=str(row[3]) if row[3] is not None else None,
            target_device_id=str(row[4]) if row[4] is not None else None,
            action_payload=payload_raw if isinstance(payload_raw, dict) else {},
            enabled=bool(int(row[6])),
            respect_manual_override=bool(int(row[7])),
            updated_at_utc=str(row[8]),
            updated_by=str(row[9]),
        )

    @staticmethod
    def _row_to_event(row: tuple[Any, ...]) -> SmartDeviceEventRecord:
        details_raw = json.loads(str(row[5]))
        return SmartDeviceEventRecord(
            id=str(row[0]),
            device_id=str(row[1]),
            event_type=str(row[2]),
            source=str(row[3]),
            summary=str(row[4]),
            details=details_raw if isinstance(details_raw, dict) else {},
            outcome=str(row[6]),  # type: ignore[arg-type]
            created_at_utc=str(row[7]),
        )

    def ensure_default_automations(self, *, enabled_by_default: bool = False) -> None:
        """Seed safe default smart-home automations (disabled by default until parent approves)."""
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                for rid, name, trig, room, payload in _DEFAULT_AUTOMATION_SEED:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO SMART_AUTOMATION_RULES (
                            id, name, trigger_type, target_room, target_device_id,
                            action_payload_json, enabled, respect_manual_override,
                            updated_at_utc, updated_by
                        ) VALUES (?, ?, ?, ?, NULL, ?, ?, 1, ?, 'SYSTEM');
                        """,
                        (
                            rid,
                            name,
                            trig,
                            room,
                            json.dumps(payload, sort_keys=True),
                            1 if enabled_by_default else 0,
                            now_iso,
                        ),
                    )
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed seeding default smart-home automations: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()

    def upsert_discovered_devices(
        self,
        discovered: Sequence[DiscoveredSmartDevice],
        *,
        prune_providers: Sequence[SmartDeviceProvider] = (),
    ) -> list[SmartDeviceRecord]:
        """Register or synchronize discovered device states without overwriting permissions."""
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                for item in discovered:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO SMART_ROOM_PERMISSIONS (
                            room, automation_enabled, caregiver_control_allowed,
                            max_brightness_pct, emergency_override_allowed,
                            updated_at_utc, updated_by
                        ) VALUES (?, 1, 0, 100, 1, ?, 'SYSTEM');
                        """,
                        (item.room, now_iso),
                    )
                    existing = conn.execute(
                        "SELECT id, online FROM SMART_DEVICES WHERE external_entity_id = ?;",
                        (item.external_entity_id,),
                    ).fetchone()
                    caps_json = json.dumps(list(item.capabilities))
                    attrs_json = json.dumps(dict(item.attributes), sort_keys=True)
                    is_lock = item.device_type == "LOCK"
                    if existing is None:
                        conn.execute(
                            """
                            INSERT INTO SMART_DEVICES (
                                id, external_entity_id, name, room, device_type, provider,
                                capabilities_json, online, power_state, brightness_pct,
                                color_temp_kelvin, attributes_json, parent_controllable,
                                caregiver_controllable, automation_allowed,
                                manual_override_active, manual_override_until_utc,
                                consecutive_failures, last_error_code, last_error_detail,
                                last_communicated_utc, updated_at_utc
                            ) VALUES (
                                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, 0, NULL,
                                ?, ?, ?, ?, ?
                            );
                            """,
                            (
                                item.device_id,
                                item.external_entity_id,
                                item.name,
                                item.room,
                                item.device_type,
                                item.provider,
                                caps_json,
                                1 if item.online else 0,
                                item.power_state,
                                item.brightness_pct,
                                item.color_temp_kelvin,
                                attrs_json,
                                0 if is_lock else 1,
                                0 if is_lock else 1,
                                0 if item.online else 1,
                                None if item.online else "DEVICE_UNAVAILABLE",
                                None if item.online else "Reported unavailable on discovery.",
                                item.last_communicated_utc,
                                now_iso,
                            ),
                        )
                        conn.execute(
                            """
                            INSERT INTO SMART_DEVICE_EVENTS (
                                id, device_id, event_type, source, summary,
                                details_json, outcome, created_at_utc
                            ) VALUES (?, ?, 'DISCOVERED', ?, ?, ?, 'OK', ?);
                            """,
                            (
                                f"sdev-{uuid4().hex[:10]}",
                                item.device_id,
                                item.provider,
                                f"Discovered {item.name} ({item.device_type}) in {item.room}",
                                json.dumps({"state": item.power_state, "online": item.online}),
                                now_iso,
                            ),
                        )
                    else:
                        dev_id = str(existing[0])
                        was_online = bool(int(existing[1]))
                        conn.execute(
                            """
                            UPDATE SMART_DEVICES
                            SET name = ?,
                                room = ?,
                                device_type = ?,
                                provider = ?,
                                capabilities_json = ?,
                                online = ?,
                                power_state = ?,
                                brightness_pct = ?,
                                color_temp_kelvin = ?,
                                attributes_json = ?,
                                consecutive_failures = CASE
                                    WHEN ? = 1 THEN 0 ELSE consecutive_failures
                                END,
                                last_error_code = CASE
                                    WHEN ? = 1 THEN NULL ELSE last_error_code
                                END,
                                last_error_detail = CASE
                                    WHEN ? = 1 THEN NULL ELSE last_error_detail
                                END,
                                last_communicated_utc = ?,
                                updated_at_utc = ?
                            WHERE id = ?;
                            """,
                            (
                                item.name,
                                item.room,
                                item.device_type,
                                item.provider,
                                caps_json,
                                1 if item.online else 0,
                                item.power_state,
                                item.brightness_pct,
                                item.color_temp_kelvin,
                                attrs_json,
                                1 if item.online else 0,
                                1 if item.online else 0,
                                1 if item.online else 0,
                                item.last_communicated_utc,
                                now_iso,
                                dev_id,
                            ),
                        )
                        if was_online and not item.online:
                            conn.execute(
                                """
                                INSERT INTO SMART_DEVICE_EVENTS (
                                    id, device_id, event_type, source, summary,
                                    details_json, outcome, created_at_utc
                                ) VALUES (?, ?, 'DEVICE_OFFLINE', 'SYNC', ?, ?, 'FAILED', ?);
                                """,
                                (
                                    f"sdev-{uuid4().hex[:10]}",
                                    dev_id,
                                    f"{item.name} transitioned offline during sync",
                                    json.dumps({"provider": item.provider}),
                                    now_iso,
                                ),
                            )
                        elif not was_online and item.online:
                            conn.execute(
                                """
                                INSERT INTO SMART_DEVICE_EVENTS (
                                    id, device_id, event_type, source, summary,
                                    details_json, outcome, created_at_utc
                                ) VALUES (?, ?, 'DEVICE_RECOVERED', 'SYNC', ?, ?, 'OK', ?);
                                """,
                                (
                                    f"sdev-{uuid4().hex[:10]}",
                                    dev_id,
                                    f"{item.name} recovered online connectivity",
                                    json.dumps({"provider": item.provider}),
                                    now_iso,
                                ),
                            )
                if prune_providers:
                    seen_ext = {item.external_entity_id for item in discovered}
                    placeholders = ",".join("?" for _ in prune_providers)
                    rows = conn.execute(
                        f"SELECT id, external_entity_id, provider, name FROM SMART_DEVICES "
                        f"WHERE provider IN ({placeholders});",
                        tuple(prune_providers),
                    ).fetchall()
                    for row in rows:
                        if str(row[1]) not in seen_ext and str(row[2]) != "SIMULATOR":
                            conn.execute(
                                """
                                UPDATE SMART_DEVICES
                                SET online = 0,
                                    last_error_code = 'PROVIDER_UNREACHABLE',
                                    last_error_detail = 'Device missing from provider sync.',
                                    updated_at_utc = ?
                                WHERE id = ?;
                                """,
                                (now_iso, str(row[0])),
                            )
                conn.commit()
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed persisting discovered smart devices: {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        return self.list_devices()

    def list_devices(self) -> list[SmartDeviceRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, external_entity_id, name, room, device_type, provider,
                       capabilities_json, online, power_state, brightness_pct,
                       color_temp_kelvin, attributes_json, parent_controllable,
                       caregiver_controllable, automation_allowed,
                       manual_override_active, manual_override_until_utc,
                       consecutive_failures, last_error_code, last_error_detail,
                       last_communicated_utc, updated_at_utc
                FROM SMART_DEVICES
                ORDER BY room ASC, device_type ASC, name ASC;
                """
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_device(r) for r in rows]

    def get_device(self, device_id: str) -> SmartDeviceRecord | None:
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT id, external_entity_id, name, room, device_type, provider,
                       capabilities_json, online, power_state, brightness_pct,
                       color_temp_kelvin, attributes_json, parent_controllable,
                       caregiver_controllable, automation_allowed,
                       manual_override_active, manual_override_until_utc,
                       consecutive_failures, last_error_code, last_error_detail,
                       last_communicated_utc, updated_at_utc
                FROM SMART_DEVICES
                WHERE id = ? OR external_entity_id = ?;
                """,
                (device_id, device_id),
            ).fetchone()
        finally:
            conn.close()
        return self._row_to_device(row) if row is not None else None

    def register_manual_device(
        self,
        *,
        external_entity_id: str,
        name: str,
        room: str,
        device_type: SmartDeviceType,
        provider: SmartDeviceProvider,
        capabilities: Sequence[str],
        actor_id: str,
        actor_role: Role,
    ) -> SmartDeviceRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        clean_ext = external_entity_id.strip()
        dev_id = clean_ext
        item = DiscoveredSmartDevice(
            device_id=dev_id,
            external_entity_id=clean_ext,
            name=name.strip(),
            room=room.strip() or "General",
            device_type=device_type,
            provider=provider,
            capabilities=tuple(capabilities),
            online=provider == "SIMULATOR",
            power_state="off" if provider == "SIMULATOR" else "unknown",
            brightness_pct=0 if device_type == "LIGHT" else None,
            color_temp_kelvin=3500 if "color_temp" in capabilities else None,
            attributes={"registered_by": actor_id},
            last_communicated_utc=now_iso,
        )
        self.upsert_discovered_devices([item])
        self.append_device_event(
            device_id=dev_id,
            event_type="REGISTERED",
            source=actor_role.value,
            summary=f"Registered {item.name} in {item.room} ({item.provider})",
            details={"capabilities": list(capabilities)},
            outcome="OK",
            actor_id=actor_id,
            actor_role=actor_role,
            audit_action="SMART_DEVICE_REGISTERED",
        )
        rec = self.get_device(dev_id)
        assert rec is not None
        return rec

    def update_device_state(
        self,
        *,
        device_id: str,
        online: bool,
        power_state: str,
        brightness_pct: int | None,
        color_temp_kelvin: int | None,
        attributes: Mapping[str, Any] | None = None,
        manual_override_active: bool | None = None,
        manual_override_until_utc: str | None = None,
        last_error_code: str | None = None,
        last_error_detail: str | None = None,
        increment_failure: bool = False,
    ) -> SmartDeviceRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    "SELECT attributes_json, consecutive_failures FROM SMART_DEVICES WHERE id = ?;",
                    (device_id,),
                ).fetchone()
                if cur is None:
                    raise PersistenceError(
                        f"Smart device '{device_id}' not found.",
                        error_code="SMART_DEVICE_NOT_FOUND",
                    )
                next_attrs = (
                    json.dumps(dict(attributes), sort_keys=True)
                    if attributes is not None
                    else str(cur[0])
                )
                next_fail = (
                    int(cur[1]) + 1
                    if increment_failure
                    else (0 if online else int(cur[1]))
                )
                if manual_override_active is None:
                    conn.execute(
                        """
                        UPDATE SMART_DEVICES
                        SET online = ?,
                            power_state = ?,
                            brightness_pct = ?,
                            color_temp_kelvin = ?,
                            attributes_json = ?,
                            consecutive_failures = ?,
                            last_error_code = ?,
                            last_error_detail = ?,
                            last_communicated_utc = ?,
                            updated_at_utc = ?
                        WHERE id = ?;
                        """,
                        (
                            1 if online else 0,
                            power_state,
                            brightness_pct,
                            color_temp_kelvin,
                            next_attrs,
                            next_fail,
                            last_error_code,
                            last_error_detail,
                            now_iso,
                            now_iso,
                            device_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE SMART_DEVICES
                        SET online = ?,
                            power_state = ?,
                            brightness_pct = ?,
                            color_temp_kelvin = ?,
                            attributes_json = ?,
                            manual_override_active = ?,
                            manual_override_until_utc = ?,
                            consecutive_failures = ?,
                            last_error_code = ?,
                            last_error_detail = ?,
                            last_communicated_utc = ?,
                            updated_at_utc = ?
                        WHERE id = ?;
                        """,
                        (
                            1 if online else 0,
                            power_state,
                            brightness_pct,
                            color_temp_kelvin,
                            next_attrs,
                            1 if manual_override_active else 0,
                            manual_override_until_utc,
                            next_fail,
                            last_error_code,
                            last_error_detail,
                            now_iso,
                            now_iso,
                            device_id,
                        ),
                    )
                conn.commit()
            except PersistenceError:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            except Exception as exc:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise PersistenceError(
                    f"Failed updating device '{device_id}': {exc}",
                    error_code="DB_WRITE_FAILED",
                ) from exc
            finally:
                conn.close()
        rec = self.get_device(device_id)
        assert rec is not None
        return rec

    def update_device_permissions(
        self,
        *,
        device_id: str,
        caregiver_controllable: bool | None = None,
        automation_allowed: bool | None = None,
        actor_id: str,
        actor_role: Role,
    ) -> SmartDeviceRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        current = self.get_device(device_id)
        if current is None:
            raise ValueError(f"Smart device '{device_id}' not found.")
        next_cg = (
            current.caregiver_controllable
            if caregiver_controllable is None
            else bool(caregiver_controllable)
        )
        next_auto = (
            current.automation_allowed
            if automation_allowed is None
            else bool(automation_allowed)
        )
        if current.device_type == "LOCK":
            next_cg = False
            next_auto = False

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    UPDATE SMART_DEVICES
                    SET caregiver_controllable = ?,
                        automation_allowed = ?,
                        updated_at_utc = ?
                    WHERE id = ?;
                    """,
                    (1 if next_cg else 0, 1 if next_auto else 0, now_iso, current.id),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (
                        ?, NULL, ?, ?, ?, '127.0.0.1', 'SMART_DEVICE_PERMISSION_UPDATED',
                        ?, ?, ?, 'OK'
                    );
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        actor_id,
                        actor_role.value,
                        current.id,
                        json.dumps(
                            {
                                "caregiver_controllable": current.caregiver_controllable,
                                "automation_allowed": current.automation_allowed,
                            },
                            sort_keys=True,
                        ),
                        json.dumps(
                            {
                                "caregiver_controllable": next_cg,
                                "automation_allowed": next_auto,
                            },
                            sort_keys=True,
                        ),
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        updated = self.get_device(current.id)
        assert updated is not None
        return updated

    def list_room_permissions(self) -> dict[str, SmartRoomPermissionRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT room, automation_enabled, caregiver_control_allowed,
                       max_brightness_pct, emergency_override_allowed,
                       updated_at_utc, updated_by
                FROM SMART_ROOM_PERMISSIONS
                ORDER BY room ASC;
                """
            ).fetchall()
        finally:
            conn.close()
        return {str(r[0]): self._row_to_room_perm(r) for r in rows}

    def upsert_room_permission(
        self,
        *,
        room: str,
        automation_enabled: bool | None = None,
        caregiver_control_allowed: bool | None = None,
        max_brightness_pct: int | None = None,
        emergency_override_allowed: bool | None = None,
        actor_id: str,
        actor_role: Role,
    ) -> SmartRoomPermissionRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        existing = self.list_room_permissions().get(room)
        next_auto = (
            (existing.automation_enabled if existing else True)
            if automation_enabled is None
            else bool(automation_enabled)
        )
        next_cg = (
            (existing.caregiver_control_allowed if existing else False)
            if caregiver_control_allowed is None
            else bool(caregiver_control_allowed)
        )
        next_max_br = (
            (existing.max_brightness_pct if existing else 100)
            if max_brightness_pct is None
            else max(1, min(100, int(max_brightness_pct)))
        )
        next_em = (
            (existing.emergency_override_allowed if existing else True)
            if emergency_override_allowed is None
            else bool(emergency_override_allowed)
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO SMART_ROOM_PERMISSIONS (
                        room, automation_enabled, caregiver_control_allowed,
                        max_brightness_pct, emergency_override_allowed,
                        updated_at_utc, updated_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(room) DO UPDATE SET
                        automation_enabled = excluded.automation_enabled,
                        caregiver_control_allowed = excluded.caregiver_control_allowed,
                        max_brightness_pct = excluded.max_brightness_pct,
                        emergency_override_allowed = excluded.emergency_override_allowed,
                        updated_at_utc = excluded.updated_at_utc,
                        updated_by = excluded.updated_by;
                    """,
                    (
                        room,
                        1 if next_auto else 0,
                        1 if next_cg else 0,
                        next_max_br,
                        1 if next_em else 0,
                        now_iso,
                        actor_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (
                        ?, NULL, ?, ?, ?, '127.0.0.1', 'SMART_ROOM_PERMISSION_UPDATED',
                        ?, '{}', ?, 'OK'
                    );
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        actor_id,
                        actor_role.value,
                        room,
                        json.dumps(
                            {
                                "automation_enabled": next_auto,
                                "caregiver_control_allowed": next_cg,
                                "max_brightness_pct": next_max_br,
                                "emergency_override_allowed": next_em,
                            },
                            sort_keys=True,
                        ),
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return self.list_room_permissions()[room]

    def list_automations(self) -> list[SmartAutomationRuleRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, name, trigger_type, target_room, target_device_id,
                       action_payload_json, enabled, respect_manual_override,
                       updated_at_utc, updated_by
                FROM SMART_AUTOMATION_RULES
                ORDER BY trigger_type ASC, name ASC;
                """
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_rule(r) for r in rows]

    def update_automation_rule(
        self,
        *,
        rule_id: str,
        enabled: bool | None = None,
        target_room: str | None = None,
        target_device_id: str | None = None,
        action_payload: Mapping[str, Any] | None = None,
        respect_manual_override: bool | None = None,
        actor_id: str,
        actor_role: Role,
    ) -> SmartAutomationRuleRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        existing = next((r for r in self.list_automations() if r.id == rule_id), None)
        if existing is None:
            raise ValueError(f"Automation rule '{rule_id}' not found.")
        next_payload = dict(action_payload) if action_payload is not None else dict(
            existing.action_payload
        )
        raw_action = str(next_payload.get("action") or "").lower()
        if raw_action in {"lock", "unlock"}:
            raise ValueError("Smart home automations cannot unlock or lock doors.")
        next_enabled = existing.enabled if enabled is None else bool(enabled)
        next_room = existing.target_room if target_room is None else target_room
        next_dev = existing.target_device_id if target_device_id is None else target_device_id
        next_respect = (
            existing.respect_manual_override
            if respect_manual_override is None
            else bool(respect_manual_override)
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    UPDATE SMART_AUTOMATION_RULES
                    SET enabled = ?,
                        target_room = ?,
                        target_device_id = ?,
                        action_payload_json = ?,
                        respect_manual_override = ?,
                        updated_at_utc = ?,
                        updated_by = ?
                    WHERE id = ?;
                    """,
                    (
                        1 if next_enabled else 0,
                        next_room,
                        next_dev,
                        json.dumps(next_payload, sort_keys=True),
                        1 if next_respect else 0,
                        now_iso,
                        actor_id,
                        rule_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (
                        ?, NULL, ?, ?, ?, '127.0.0.1', 'SMART_AUTOMATION_RULE_UPDATED',
                        ?, ?, ?, 'OK'
                    );
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        actor_id,
                        actor_role.value,
                        rule_id,
                        json.dumps({"enabled": existing.enabled}, sort_keys=True),
                        json.dumps({"enabled": next_enabled}, sort_keys=True),
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        updated = next(r for r in self.list_automations() if r.id == rule_id)
        return updated

    def append_device_event(
        self,
        *,
        device_id: str,
        event_type: str,
        source: str,
        summary: str,
        details: Mapping[str, Any] | None = None,
        outcome: SmartEventOutcome = "OK",
        actor_id: str | None = None,
        actor_role: Role | None = None,
        audit_action: str | None = None,
    ) -> SmartDeviceEventRecord:
        now_iso = _utc_iso(self._utc_now_fn())
        ev_id = f"sdev-{uuid4().hex[:10]}"
        details_json = json.dumps(dict(details or {}), sort_keys=True)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                dev_row = conn.execute(
                    "SELECT id FROM SMART_DEVICES WHERE id = ? OR external_entity_id = ? LIMIT 1;",
                    (device_id, device_id),
                ).fetchone()
                if dev_row is not None:
                    conn.execute(
                        """
                        INSERT INTO SMART_DEVICE_EVENTS (
                            id, device_id, event_type, source, summary,
                            details_json, outcome, created_at_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (
                            ev_id,
                            str(dev_row[0]),
                            event_type,
                            source,
                            summary,
                            details_json,
                            outcome,
                            now_iso,
                        ),
                    )
                if audit_action and actor_id and actor_role:
                    conn.execute(
                        """
                        INSERT INTO AUDIT_LOGS (
                            event_id, transition_idempotency_key, timestamp_utc,
                            actor_id, actor_role, source_ip, action, target_id,
                            before_state_json, after_state_json, outcome
                        ) VALUES (?, NULL, ?, ?, ?, '127.0.0.1', ?, ?, '{}', ?, ?);
                        """,
                        (
                            f"evt-{uuid4()}",
                            now_iso,
                            actor_id,
                            actor_role.value,
                            audit_action,
                            device_id,
                            details_json,
                            "OK" if outcome == "OK" else "DENIED",
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
        return SmartDeviceEventRecord(
            id=ev_id,
            device_id=device_id,
            event_type=event_type,
            source=source,
            summary=summary,
            details=dict(details or {}),
            outcome=outcome,
            created_at_utc=now_iso,
        )

    def list_recent_events(self, *, limit: int = 50) -> list[SmartDeviceEventRecord]:
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, device_id, event_type, source, summary, details_json,
                       outcome, created_at_utc
                FROM SMART_DEVICE_EVENTS
                ORDER BY created_at_utc DESC, rowid DESC
                LIMIT ?;
                """,
                (max(1, min(200, limit)),),
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_event(r) for r in rows]

    _ALLOWLISTED_HA_DOMAINS: ClassVar[frozenset[str]] = frozenset(
        {"switch", "climate", "light", "lock"}
    )

    @staticmethod
    def _parse_entity_id_list(raw: Any, *, prefix: str | None = None) -> list[str]:
        if not raw:
            return []
        try:
            parsed = json.loads(str(raw))
        except ValueError:
            return []
        if not isinstance(parsed, list):
            return []
        result: list[str] = []
        for item in parsed:
            if not isinstance(item, str):
                continue
            clean = item.strip()
            if not clean or "." not in clean:
                continue
            if prefix and not clean.startswith(prefix):
                continue
            result.append(clean)
        return result

    def get_ha_allowed_entity_ids(self) -> tuple[str, ...]:
        """Return parent-approved Home Assistant entity IDs from SYSTEM_STATE."""
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                "SELECT key, value_json FROM SYSTEM_STATE "
                "WHERE key IN ('ha_allowed_entity_ids', 'ha_allowed_switch_ids');"
            ).fetchall()
        finally:
            conn.close()
        merged: list[str] = []
        for k, val in rows:
            for clean in self._parse_entity_id_list(val):
                dom = clean.split(".", 1)[0].lower()
                if (
                    (dom in self._ALLOWLISTED_HA_DOMAINS or str(k) == "ha_allowed_switch_ids")
                    and clean not in merged
                ):
                    merged.append(clean)
        return tuple(merged)

    def get_ha_allowed_switch_ids(self) -> tuple[str, ...]:
        """Return parent-approved Home Assistant switch entity IDs from SYSTEM_STATE."""
        return tuple(
            eid for eid in self.get_ha_allowed_entity_ids() if eid.startswith("switch.")
        )

    def set_ha_entity_allowlisted(
        self,
        *,
        entity_id: str,
        allowed: bool,
        actor_id: str,
        actor_role: Role,
        audit_action: str = "HA_ENTITY_ALLOWLIST_UPDATED",
    ) -> tuple[str, ...]:
        """Persist explicit parent allowlisting for a Home Assistant controllable entity."""
        clean_id = entity_id.strip()
        if "." not in clean_id:
            raise PersistenceError(
                f"Invalid Home Assistant entity_id '{clean_id}'.",
                error_code="INVALID_HA_ENTITY",
            )
        domain = clean_id.split(".", 1)[0].lower()
        if domain not in self._ALLOWLISTED_HA_DOMAINS:
            raise PersistenceError(
                f"Domain '{domain}.*' cannot be allowlisted for direct remote actuation.",
                error_code="INVALID_HA_ENTITY_DOMAIN",
            )
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                rows = conn.execute(
                    "SELECT key, value_json FROM SYSTEM_STATE "
                    "WHERE key IN ('ha_allowed_entity_ids', 'ha_allowed_switch_ids');"
                ).fetchall()
                cur_list: list[str] = []
                for _, raw_val in rows:
                    for item in self._parse_entity_id_list(raw_val):
                        if item not in cur_list:
                            cur_list.append(item)
                before_list = list(cur_list)
                if allowed and clean_id not in cur_list:
                    cur_list.append(clean_id)
                elif not allowed:
                    cur_list = [x for x in cur_list if x != clean_id]
                cur_list = list(dict.fromkeys(cur_list))
                switch_list = [x for x in cur_list if x.startswith("switch.")]
                for state_key, state_list in (
                    ("ha_allowed_entity_ids", cur_list),
                    ("ha_allowed_switch_ids", switch_list),
                ):
                    conn.execute(
                        """
                        INSERT INTO SYSTEM_STATE (key, value_json, updated_at_utc)
                        VALUES (?, ?, ?)
                        ON CONFLICT(key) DO UPDATE SET
                            value_json = excluded.value_json,
                            updated_at_utc = excluded.updated_at_utc;
                        """,
                        (state_key, json.dumps(state_list), now_iso),
                    )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (?, NULL, ?, ?, ?, '127.0.0.1', ?, ?, ?, ?, 'OK');
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        actor_id,
                        actor_role.value,
                        audit_action,
                        clean_id,
                        json.dumps({"allowed": clean_id in before_list}),
                        json.dumps({"allowed": allowed, "entity_id": clean_id, "domain": domain}),
                    ),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        return tuple(cur_list)

    def set_ha_switch_allowlisted(
        self,
        *,
        entity_id: str,
        allowed: bool,
        actor_id: str,
        actor_role: Role,
    ) -> tuple[str, ...]:
        """Persist explicit parent allowlisting for a Home Assistant switch entity."""
        clean_id = entity_id.strip()
        if not clean_id.startswith("switch."):
            raise PersistenceError(
                "Only 'switch.*' Home Assistant entities can be allowlisted for plug control.",
                error_code="INVALID_HA_SWITCH_ENTITY",
            )
        all_allowed = self.set_ha_entity_allowlisted(
            entity_id=clean_id,
            allowed=allowed,
            actor_id=actor_id,
            actor_role=actor_role,
            audit_action="HA_SWITCH_ALLOWLIST_UPDATED",
        )
        return tuple(eid for eid in all_allowed if eid.startswith("switch."))

    def sync_ha_ws_device_state(
        self,
        *,
        external_entity_id: str,
        online: bool,
        power_state: str,
    ) -> SmartDeviceRecord | None:
        """Update an existing HOME_ASSISTANT device row when WS state_changed arrives."""
        dev = self.get_device(external_entity_id)
        if dev is None or dev.provider != "HOME_ASSISTANT":
            return None
        return self.update_device_state(
            device_id=dev.id,
            online=online,
            power_state=power_state,
            brightness_pct=dev.brightness_pct,
            color_temp_kelvin=dev.color_temp_kelvin,
            last_error_code=None if online else "HA_ENTITY_UNAVAILABLE",
            last_error_detail=None if online else f"Home Assistant reported '{power_state}'.",
            increment_failure=False,
        )

    @staticmethod
    def _row_to_ha_rule(row: tuple[Any, ...]) -> HaAutomationRuleRecord:
        params_raw = json.loads(str(row[8] or "{}"))
        cond_raw = json.loads(str(row[9] or "{}"))
        return HaAutomationRuleRecord(
            id=str(row[0]),
            name=str(row[1]),
            purpose=str(row[2]),
            trigger_type=str(row[3]),  # type: ignore[arg-type]
            target_entity_id=str(row[4]),
            target_room=str(row[5]),
            action_domain=str(row[6]),  # type: ignore[arg-type]
            action_name=str(row[7]),
            action_params=params_raw if isinstance(params_raw, dict) else {},
            conditions=cond_raw if isinstance(cond_raw, dict) else {},
            enabled=bool(int(row[10])),
            require_parent_auth=bool(int(row[11])),
            cooldown_seconds=int(row[12]),
            notify_on_execution=bool(int(row[13])),
            notify_on_failure=bool(int(row[14])),
            verification_method=str(row[15]),
            last_executed_at_utc=str(row[16]) if row[16] is not None else None,
            last_outcome=str(row[17]) if row[17] is not None else None,
            last_error_detail=str(row[18]) if row[18] is not None else None,
            updated_at_utc=str(row[19]),
            updated_by=str(row[20]),
        )

    def list_ha_automation_rules(self) -> list[HaAutomationRuleRecord]:
        """List parent-configured Home Assistant workflow automation rules."""
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, name, purpose, trigger_type, target_entity_id, target_room,
                       action_domain, action_name, action_params_json, conditions_json,
                       enabled, require_parent_auth, cooldown_seconds, notify_on_execution,
                       notify_on_failure, verification_method, last_executed_at_utc,
                       last_outcome, last_error_detail, updated_at_utc, updated_by
                FROM HA_AUTOMATION_RULES
                ORDER BY trigger_type ASC, name ASC;
                """
            ).fetchall()
        finally:
            conn.close()
        return [self._row_to_ha_rule(r) for r in rows]

    def upsert_ha_automation_rule(
        self,
        *,
        rule_id: str | None,
        name: str,
        purpose: str,
        trigger_type: str,
        target_entity_id: str,
        target_room: str,
        action_domain: str,
        action_name: str,
        action_params: Mapping[str, Any] | None = None,
        conditions: Mapping[str, Any] | None = None,
        enabled: bool = False,
        require_parent_auth: bool = True,
        cooldown_seconds: int = 300,
        notify_on_execution: bool = True,
        notify_on_failure: bool = True,
        verification_method: str = "HA_STATE_READBACK",
        actor_id: str,
        actor_role: Role,
    ) -> HaAutomationRuleRecord:
        """Create or update a parent-approved Home Assistant workflow automation rule."""
        clean_domain = action_domain.strip().lower()
        clean_action = action_name.strip().lower()
        if clean_domain == "lock" and clean_action in {"unlock", "open"}:
            raise ValueError(
                "Automations may never unlock or unlatch doors; explicit parent action required."
            )
        clean_id = (rule_id or f"ha-auto-{uuid4().hex[:10]}").strip()
        now_iso = _utc_iso(self._utc_now_fn())
        params_json = json.dumps(dict(action_params or {}), sort_keys=True)
        cond_json = json.dumps(dict(conditions or {}), sort_keys=True)
        clamped_cooldown = max(30, min(86400, int(cooldown_seconds)))

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO HA_AUTOMATION_RULES (
                        id, name, purpose, trigger_type, target_entity_id, target_room,
                        action_domain, action_name, action_params_json, conditions_json,
                        enabled, require_parent_auth, cooldown_seconds,
                        notify_on_execution, notify_on_failure, verification_method,
                        updated_at_utc, updated_by
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        purpose = excluded.purpose,
                        trigger_type = excluded.trigger_type,
                        target_entity_id = excluded.target_entity_id,
                        target_room = excluded.target_room,
                        action_domain = excluded.action_domain,
                        action_name = excluded.action_name,
                        action_params_json = excluded.action_params_json,
                        conditions_json = excluded.conditions_json,
                        enabled = excluded.enabled,
                        require_parent_auth = excluded.require_parent_auth,
                        cooldown_seconds = excluded.cooldown_seconds,
                        notify_on_execution = excluded.notify_on_execution,
                        notify_on_failure = excluded.notify_on_failure,
                        verification_method = excluded.verification_method,
                        updated_at_utc = excluded.updated_at_utc,
                        updated_by = excluded.updated_by;
                    """,
                    (
                        clean_id,
                        name.strip(),
                        purpose.strip() or "ROOM_COMFORT",
                        trigger_type.strip().upper(),
                        target_entity_id.strip(),
                        target_room.strip() or "Home",
                        clean_domain,
                        clean_action,
                        params_json,
                        cond_json,
                        1 if enabled else 0,
                        1 if require_parent_auth else 0,
                        clamped_cooldown,
                        1 if notify_on_execution else 0,
                        1 if notify_on_failure else 0,
                        verification_method.strip() or "HA_STATE_READBACK",
                        now_iso,
                        actor_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO AUDIT_LOGS (
                        event_id, transition_idempotency_key, timestamp_utc,
                        actor_id, actor_role, source_ip, action, target_id,
                        before_state_json, after_state_json, outcome
                    ) VALUES (
                        ?, NULL, ?, ?, ?, '127.0.0.1', 'HA_AUTOMATION_RULE_SAVED',
                        ?, '{}', ?, 'OK'
                    );
                    """,
                    (
                        f"evt-{uuid4()}",
                        now_iso,
                        actor_id,
                        actor_role.value,
                        clean_id,
                        json.dumps(
                            {
                                "target_entity_id": target_entity_id.strip(),
                                "action": f"{clean_domain}.{clean_action}",
                                "enabled": enabled,
                            },
                            sort_keys=True,
                        ),
                    ),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    if conn.in_transaction:
                        conn.rollback()
                raise
            finally:
                conn.close()
        return next(r for r in self.list_ha_automation_rules() if r.id == clean_id)

    def delete_ha_automation_rule(
        self,
        *,
        rule_id: str,
        actor_id: str,
        actor_role: Role,
    ) -> bool:
        """Delete a parent-configured Home Assistant automation rule with audit log."""
        now_iso = _utc_iso(self._utc_now_fn())
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                cur = conn.execute(
                    "DELETE FROM HA_AUTOMATION_RULES WHERE id = ?;",
                    (rule_id,),
                )
                deleted = cur.rowcount > 0
                if deleted:
                    conn.execute(
                        """
                        INSERT INTO AUDIT_LOGS (
                            event_id, transition_idempotency_key, timestamp_utc,
                            actor_id, actor_role, source_ip, action, target_id,
                            before_state_json, after_state_json, outcome
                        ) VALUES (
                            ?, NULL, ?, ?, ?, '127.0.0.1', 'HA_AUTOMATION_RULE_DELETED',
                            ?, '{}', '{}', 'OK'
                        );
                        """,
                        (f"evt-{uuid4()}", now_iso, actor_id, actor_role.value, rule_id),
                    )
                conn.commit()
            finally:
                conn.close()
        return deleted

    def record_ha_automation_execution(
        self,
        *,
        rule_id: str | None,
        trigger_source: str,
        target_entity_id: str,
        action_domain: str,
        action_name: str,
        params: Mapping[str, Any] | None,
        verification_stage: str,
        verified: bool,
        detail: str,
        actor_id: str,
        rule_outcome: str | None = None,
        update_last_executed: bool = True,
    ) -> HaAutomationExecutionRecord:
        """Persist verification-staged automation outcome & update rule status."""
        now_iso = _utc_iso(self._utc_now_fn())
        exec_id = f"haexec-{uuid4().hex[:10]}"
        params_json = json.dumps(dict(params or {}), sort_keys=True)
        outcome_val = rule_outcome or (
            verification_stage
            if verification_stage
            in {
                "COMMAND_ACCEPTED",
                "EXECUTION_STARTED",
                "EXECUTION_COMPLETED",
                "STATE_CHANGED",
                "STATE_VERIFIED",
                "VERIFICATION_FAILED",
                "VERIFICATION_UNAVAILABLE",
                "EXECUTION_FAILED",
            }
            else "EXECUTION_FAILED"
        )
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO HA_AUTOMATION_EXECUTIONS (
                        id, rule_id, trigger_source, target_entity_id,
                        action_domain, action_name, params_json,
                        verification_stage, verified, detail, actor_id, executed_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        exec_id,
                        rule_id,
                        trigger_source,
                        target_entity_id,
                        action_domain,
                        action_name,
                        params_json,
                        verification_stage,
                        1 if verified else 0,
                        detail,
                        actor_id,
                        now_iso,
                    ),
                )
                if rule_id:
                    if update_last_executed:
                        conn.execute(
                            """
                            UPDATE HA_AUTOMATION_RULES
                            SET last_executed_at_utc = ?,
                                last_outcome = ?,
                                last_error_detail = ?
                            WHERE id = ?;
                            """,
                            (
                                now_iso,
                                outcome_val,
                                None if verified else detail,
                                rule_id,
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE HA_AUTOMATION_RULES
                            SET last_outcome = ?,
                                last_error_detail = ?
                            WHERE id = ?;
                            """,
                            (
                                outcome_val,
                                None if verified else detail,
                                rule_id,
                            ),
                        )
                conn.commit()
            finally:
                conn.close()
        return HaAutomationExecutionRecord(
            id=exec_id,
            rule_id=rule_id,
            trigger_source=trigger_source,
            target_entity_id=target_entity_id,
            action_domain=action_domain,
            action_name=action_name,
            params=dict(params or {}),
            verification_stage=verification_stage,  # type: ignore[arg-type]
            verified=verified,
            detail=detail,
            actor_id=actor_id,
            executed_at_utc=now_iso,
        )

    def list_ha_automation_executions(
        self,
        *,
        limit: int = 40,
    ) -> list[HaAutomationExecutionRecord]:
        """List recent verification-staged HA automation execution records."""
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT id, rule_id, trigger_source, target_entity_id,
                       action_domain, action_name, params_json,
                       verification_stage, verified, detail, actor_id, executed_at_utc
                FROM HA_AUTOMATION_EXECUTIONS
                ORDER BY executed_at_utc DESC, rowid DESC
                LIMIT ?;
                """,
                (max(1, min(200, limit)),),
            ).fetchall()
        finally:
            conn.close()
        result: list[HaAutomationExecutionRecord] = []
        for r in rows:
            p_raw = json.loads(str(r[6] or "{}"))
            result.append(
                HaAutomationExecutionRecord(
                    id=str(r[0]),
                    rule_id=str(r[1]) if r[1] is not None else None,
                    trigger_source=str(r[2]),
                    target_entity_id=str(r[3]),
                    action_domain=str(r[4]),
                    action_name=str(r[5]),
                    params=p_raw if isinstance(p_raw, dict) else {},
                    verification_stage=str(r[7]),  # type: ignore[arg-type]
                    verified=bool(int(r[8])),
                    detail=str(r[9]),
                    actor_id=str(r[10]),
                    executed_at_utc=str(r[11]),
                )
            )
        return result

    def upsert_ha_safety_acknowledgement(
        self,
        *,
        alert_key: str,
        entity_id: str,
        alert_code: str,
        severity: str,
        status: str,
        actor_id: str | None = None,
        actor_role: Role | None = None,
        note: str | None = None,
    ) -> HaSafetyAcknowledgementRecord:
        """Persist parent acknowledgement or resolution state for a live HA safety alert."""
        now_iso = _utc_iso(self._utc_now_fn())
        ack_ts = now_iso if status == "ACKNOWLEDGED" else None
        ack_by = actor_id if status == "ACKNOWLEDGED" else None
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO HA_SAFETY_ACKNOWLEDGEMENTS (
                        alert_key, entity_id, alert_code, severity, status,
                        acknowledged_by, acknowledged_at_utc, note, updated_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(alert_key) DO UPDATE SET
                        severity = excluded.severity,
                        status = excluded.status,
                        acknowledged_by = COALESCE(
                            excluded.acknowledged_by,
                            HA_SAFETY_ACKNOWLEDGEMENTS.acknowledged_by
                        ),
                        acknowledged_at_utc = COALESCE(
                            excluded.acknowledged_at_utc,
                            HA_SAFETY_ACKNOWLEDGEMENTS.acknowledged_at_utc
                        ),
                        note = COALESCE(excluded.note, HA_SAFETY_ACKNOWLEDGEMENTS.note),
                        updated_at_utc = excluded.updated_at_utc;
                    """,
                    (
                        alert_key,
                        entity_id,
                        alert_code,
                        severity,
                        status,
                        ack_by,
                        ack_ts,
                        note,
                        now_iso,
                    ),
                )
                if actor_id and actor_role and status == "ACKNOWLEDGED":
                    conn.execute(
                        """
                        INSERT INTO AUDIT_LOGS (
                            event_id, transition_idempotency_key, timestamp_utc,
                            actor_id, actor_role, source_ip, action, target_id,
                            before_state_json, after_state_json, outcome
                        ) VALUES (
                            ?, NULL, ?, ?, ?, '127.0.0.1', 'HA_SAFETY_ALERT_ACKNOWLEDGED',
                            ?, '{}', ?, 'OK'
                        );
                        """,
                        (
                            f"evt-{uuid4()}",
                            now_iso,
                            actor_id,
                            actor_role.value,
                            alert_key,
                            json.dumps(
                                {"entity_id": entity_id, "alert_code": alert_code, "note": note},
                                sort_keys=True,
                            ),
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
        return next(
            rec for rec in self.list_ha_safety_acknowledgements() if rec.alert_key == alert_key
        )

    def list_ha_safety_acknowledgements(self) -> list[HaSafetyAcknowledgementRecord]:
        """List persisted safety alert acknowledgements."""
        conn = self._open_conn(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT alert_key, entity_id, alert_code, severity, status,
                       acknowledged_by, acknowledged_at_utc, note, updated_at_utc
                FROM HA_SAFETY_ACKNOWLEDGEMENTS
                ORDER BY updated_at_utc DESC;
                """
            ).fetchall()
        finally:
            conn.close()
        return [
            HaSafetyAcknowledgementRecord(
                alert_key=str(r[0]),
                entity_id=str(r[1]),
                alert_code=str(r[2]),
                severity=str(r[3]),  # type: ignore[arg-type]
                status=str(r[4]),  # type: ignore[arg-type]
                acknowledged_by=str(r[5]) if r[5] is not None else None,
                acknowledged_at_utc=str(r[6]) if r[6] is not None else None,
                note=str(r[7]) if r[7] is not None else None,
                updated_at_utc=str(r[8]),
            )
            for r in rows
        ]
