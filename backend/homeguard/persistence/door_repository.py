"""Encrypted SQLCipher repository for DOOR_ADAPTERS and DOOR_EVENTS."""

from __future__ import annotations

import json
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from homeguard.adapters.door.models import (
    AdapterHealthState,
    DoorEvent,
    DoorEventDisposition,
)
from homeguard.persistence.connection import (
    PrimaryWriterCoordinator,
    open_encrypted_connection,
)
from homeguard.persistence.keys import KeyProvider


def _utc_iso(ts: datetime) -> str:
    if ts.tzinfo is None:
        raise ValueError("timestamp must be timezone-aware")
    return ts.astimezone(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class DoorAdapterRecord:
    """Persisted row from DOOR_ADAPTERS."""

    id: str
    adapter_type: str
    door_name: str
    config_enc_json: str
    last_heartbeat_utc: str | None
    health_status: str


@dataclass(frozen=True, slots=True)
class DoorEventRecord:
    """Persisted row from DOOR_EVENTS."""

    id: str
    adapter_id: str
    external_event_id: str
    event_type: str
    occurred_at_utc: str
    disposition: str


class DoorEventRepository:
    """Thread-safe SQLCipher repository for door adapter health and conditioned events."""

    def __init__(
        self,
        *,
        db_path: Path,
        key_provider: KeyProvider,
        writer_coordinator: PrimaryWriterCoordinator,
    ) -> None:
        self._db_path = db_path
        self._key_provider = key_provider
        self._writer_coordinator = writer_coordinator

    def _open_conn(self, *, readonly: bool = False) -> Any:
        dek = self._key_provider.get_primary_dek()
        return open_encrypted_connection(self._db_path, dek, readonly=readonly)

    def upsert_adapter(
        self,
        adapter_id: str,
        adapter_type: str,
        door_name: str,
        *,
        config: Mapping[str, Any] | None = None,
        health_status: AdapterHealthState = AdapterHealthState.HEALTHY,
        last_heartbeat_utc: datetime | None = None,
    ) -> DoorAdapterRecord:
        """Insert or update a registered door adapter row."""
        config_json = json.dumps(dict(config or {}), sort_keys=True)
        heartbeat_iso = _utc_iso(last_heartbeat_utc) if last_heartbeat_utc is not None else None
        status_str = health_status.value

        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT INTO DOOR_ADAPTERS (
                        id, adapter_type, door_name, config_enc_json,
                        last_heartbeat_utc, health_status
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        adapter_type = excluded.adapter_type,
                        door_name = excluded.door_name,
                        config_enc_json = excluded.config_enc_json,
                        last_heartbeat_utc = COALESCE(
                            excluded.last_heartbeat_utc,
                            DOOR_ADAPTERS.last_heartbeat_utc
                        ),
                        health_status = excluded.health_status;
                    """,
                    (
                        adapter_id,
                        adapter_type,
                        door_name,
                        config_json,
                        heartbeat_iso,
                        status_str,
                    ),
                )
                row = conn.execute(
                    """
                    SELECT id, adapter_type, door_name, config_enc_json,
                           last_heartbeat_utc, health_status
                    FROM DOOR_ADAPTERS
                    WHERE id = ?;
                    """,
                    (adapter_id,),
                ).fetchone()
                conn.commit()
            except Exception:
                with suppress(Exception):
                    conn.rollback()
                raise
            finally:
                conn.close()

        assert row is not None
        return DoorAdapterRecord(
            id=str(row[0]),
            adapter_type=str(row[1]),
            door_name=str(row[2]),
            config_enc_json=str(row[3]),
            last_heartbeat_utc=str(row[4]) if row[4] is not None else None,
            health_status=str(row[5]),
        )

    def update_adapter_heartbeat(
        self,
        adapter_id: str,
        *,
        last_heartbeat_utc: datetime | None,
        health_status: AdapterHealthState,
    ) -> None:
        """Update heartbeat timestamp and health status for an existing adapter."""
        heartbeat_iso = _utc_iso(last_heartbeat_utc) if last_heartbeat_utc is not None else None
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    UPDATE DOOR_ADAPTERS
                    SET last_heartbeat_utc = COALESCE(?, last_heartbeat_utc),
                        health_status = ?
                    WHERE id = ?;
                    """,
                    (heartbeat_iso, health_status.value, adapter_id),
                )
                conn.commit()
            except Exception:
                with suppress(Exception):
                    conn.rollback()
                raise
            finally:
                conn.close()

    def get_adapter(self, adapter_id: str) -> DoorAdapterRecord | None:
        """Fetch an adapter record by ID, or None if not registered."""
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT id, adapter_type, door_name, config_enc_json,
                       last_heartbeat_utc, health_status
                FROM DOOR_ADAPTERS
                WHERE id = ?;
                """,
                (adapter_id,),
            ).fetchone()
        finally:
            conn.close()

        if row is None:
            return None
        return DoorAdapterRecord(
            id=str(row[0]),
            adapter_type=str(row[1]),
            door_name=str(row[2]),
            config_enc_json=str(row[3]),
            last_heartbeat_utc=str(row[4]) if row[4] is not None else None,
            health_status=str(row[5]),
        )

    def has_external_event(self, adapter_id: str, external_event_id: str) -> bool:
        """Return True if ``(adapter_id, external_event_id)`` already exists in DOOR_EVENTS."""
        conn = self._open_conn(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT 1
                FROM DOOR_EVENTS
                WHERE adapter_id = ? AND external_event_id = ?
                LIMIT 1;
                """,
                (adapter_id, external_event_id),
            ).fetchone()
        finally:
            conn.close()
        return row is not None

    def record_door_event(
        self,
        event: DoorEvent,
        disposition: DoorEventDisposition,
        *,
        ensure_adapter_type: str = "simulator",
    ) -> tuple[str, bool]:
        """Persist a DoorEvent idempotently in DOOR_EVENTS; return ``(event_id, inserted_now)``."""
        occurred_iso = _utc_iso(event.occurred_at_utc)
        with self._writer_coordinator.acquire():
            conn = self._open_conn(readonly=False)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO DOOR_ADAPTERS (
                        id, adapter_type, door_name, config_enc_json,
                        last_heartbeat_utc, health_status
                    ) VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (
                        event.source_adapter,
                        ensure_adapter_type,
                        event.door_id,
                        "{}",
                        occurred_iso,
                        event.health_state.value,
                    ),
                )
                existing = conn.execute(
                    """
                    SELECT id
                    FROM DOOR_EVENTS
                    WHERE adapter_id = ? AND external_event_id = ?;
                    """,
                    (event.source_adapter, event.external_event_id),
                ).fetchone()
                if existing is not None:
                    conn.commit()
                    return str(existing[0]), False

                conn.execute(
                    """
                    INSERT INTO DOOR_EVENTS (
                        id, adapter_id, external_event_id, event_type,
                        occurred_at_utc, disposition
                    ) VALUES (?, ?, ?, ?, ?, ?);
                    """,
                    (
                        event.event_id,
                        event.source_adapter,
                        event.external_event_id,
                        event.event_type.value,
                        occurred_iso,
                        disposition.value,
                    ),
                )
                conn.commit()
                return event.event_id, True
            except Exception:
                with suppress(Exception):
                    conn.rollback()
                raise
            finally:
                conn.close()

    def list_door_events(
        self,
        adapter_id: str | None = None,
        *,
        limit: int = 100,
    ) -> list[DoorEventRecord]:
        """Return persisted DOOR_EVENTS ordered from oldest to newest within ``limit``."""
        if limit < 1:
            raise ValueError("limit must be >= 1")
        conn = self._open_conn(readonly=True)
        try:
            if adapter_id is None:
                rows = conn.execute(
                    """
                    SELECT id, adapter_id, external_event_id, event_type,
                           occurred_at_utc, disposition
                    FROM DOOR_EVENTS
                    ORDER BY occurred_at_utc ASC, rowid ASC
                    LIMIT ?;
                    """,
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, adapter_id, external_event_id, event_type,
                           occurred_at_utc, disposition
                    FROM DOOR_EVENTS
                    WHERE adapter_id = ?
                    ORDER BY occurred_at_utc ASC, rowid ASC
                    LIMIT ?;
                    """,
                    (adapter_id, limit),
                ).fetchall()
        finally:
            conn.close()

        return [
            DoorEventRecord(
                id=str(row[0]),
                adapter_id=str(row[1]),
                external_event_id=str(row[2]),
                event_type=str(row[3]),
                occurred_at_utc=str(row[4]),
                disposition=str(row[5]),
            )
            for row in rows
        ]

    def get_latest_door_event(self, adapter_id: str | None = None) -> DoorEventRecord | None:
        """Return the most recently persisted DOOR_EVENTS row, if any."""
        conn = self._open_conn(readonly=True)
        try:
            if adapter_id is None:
                row = conn.execute(
                    """
                    SELECT id, adapter_id, external_event_id, event_type,
                           occurred_at_utc, disposition
                    FROM DOOR_EVENTS
                    ORDER BY occurred_at_utc DESC, rowid DESC
                    LIMIT 1;
                    """
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT id, adapter_id, external_event_id, event_type,
                           occurred_at_utc, disposition
                    FROM DOOR_EVENTS
                    WHERE adapter_id = ?
                    ORDER BY occurred_at_utc DESC, rowid DESC
                    LIMIT 1;
                    """,
                    (adapter_id,),
                ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return DoorEventRecord(
            id=str(row[0]),
            adapter_id=str(row[1]),
            external_event_id=str(row[2]),
            event_type=str(row[3]),
            occurred_at_utc=str(row[4]),
            disposition=str(row[5]),
        )
