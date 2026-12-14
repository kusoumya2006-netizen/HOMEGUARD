"""Vendor-independent smart-door SimulatorAdapter with programmatic API and CLI."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from homeguard.adapters.door.cooldown import (
    DEFAULT_REENTRY_COOLDOWN_SEC,
    ActiveSessionCooldownFilter,
)
from homeguard.adapters.door.debouncer import DEFAULT_DEBOUNCE_MS, ContactDebouncer
from homeguard.adapters.door.deduplicator import DoorEventDeduplicator
from homeguard.adapters.door.health import (
    DEFAULT_HEARTBEAT_TIMEOUT_SEC,
    AdapterHeartbeatWatchdog,
)
from homeguard.adapters.door.models import (
    AdapterHealthReport,
    AdapterHealthState,
    DoorAdapterError,
    DoorConditioningDecision,
    DoorEventDisposition,
    DoorEventType,
    DoorPhysicalState,
)
from homeguard.adapters.door.normalizer import normalize_raw_door_payload
from homeguard.adapters.door.pipeline import DoorEventConditioningPipeline
from homeguard.adapters.door.ports import DoorEventHandler
from homeguard.adapters.door.reconnect import ExponentialBackoffReconnectController

if TYPE_CHECKING:
    from homeguard.persistence.door_repository import DoorEventRepository


class SimulatorAdapter:
    """In-memory and CLI-drivable smart-door simulator implementing DoorAdapterPort."""

    def __init__(
        self,
        *,
        adapter_id: str = "simulator-door-1",
        door_id: str = "front_door",
        adapter_type: str = "simulator",
        debounce_ms: int = DEFAULT_DEBOUNCE_MS,
        cooldown_seconds: float = DEFAULT_REENTRY_COOLDOWN_SEC,
        heartbeat_timeout_seconds: float = DEFAULT_HEARTBEAT_TIMEOUT_SEC,
        watchdog_poll_interval_seconds: float = 1.0,
        repository: DoorEventRepository | None = None,
        reconnect_controller: ExponentialBackoffReconnectController | None = None,
        monotonic_ns_fn: Callable[[], int] = time.monotonic_ns,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._adapter_id = adapter_id
        self._default_door_id = door_id
        self._adapter_type = adapter_type
        self._repository = repository
        self._monotonic_ns_fn = monotonic_ns_fn
        self._utc_now_fn = utc_now_fn
        self._watchdog_poll_interval_seconds = watchdog_poll_interval_seconds

        self._deduplicator = DoorEventDeduplicator()
        self._debouncer = ContactDebouncer(debounce_ms, monotonic_ns_fn=monotonic_ns_fn)
        self._cooldown = ActiveSessionCooldownFilter(
            cooldown_seconds,
            monotonic_ns_fn=monotonic_ns_fn,
        )
        self._pipeline = DoorEventConditioningPipeline(
            deduplicator=self._deduplicator,
            debouncer=self._debouncer,
            cooldown=self._cooldown,
            repository=repository,
        )
        self._watchdog = AdapterHeartbeatWatchdog(
            adapter_id,
            heartbeat_timeout_seconds=heartbeat_timeout_seconds,
            monotonic_ns_fn=monotonic_ns_fn,
            utc_now_fn=utc_now_fn,
        )
        self._reconnect = reconnect_controller or ExponentialBackoffReconnectController()

        self._door_states: dict[str, DoorPhysicalState] = {
            door_id: DoorPhysicalState.CLOSED,
        }
        self._sequence_no = 0
        self._started = False
        self._connected = False
        self._offline_callbacks: list[Callable[[AdapterHealthReport], Awaitable[None] | None]] = []
        self._last_error_code: str | None = None

    @property
    def adapter_id(self) -> str:
        return self._adapter_id

    @property
    def default_door_id(self) -> str:
        return self._default_door_id

    @property
    def pipeline(self) -> DoorEventConditioningPipeline:
        return self._pipeline

    @property
    def cooldown(self) -> ActiveSessionCooldownFilter:
        return self._cooldown

    @property
    def watchdog(self) -> AdapterHeartbeatWatchdog:
        return self._watchdog

    @property
    def reconnect_controller(self) -> ExponentialBackoffReconnectController:
        return self._reconnect

    def subscribe_events(self, handler: DoorEventHandler) -> Callable[[], None]:
        """Register an event subscriber and return an unsubscribe callback."""
        self._pipeline.subscribe(handler)
        return lambda: self._pipeline.unsubscribe(handler)

    def subscribe_offline(
        self,
        handler: Callable[[AdapterHealthReport], Awaitable[None] | None],
    ) -> Callable[[], None]:
        """Register a listener invoked when heartbeat silence triggers OFFLINE."""
        if handler not in self._offline_callbacks:
            self._offline_callbacks.append(handler)
        return lambda: (
            self._offline_callbacks.remove(handler)
            if handler in self._offline_callbacks
            else None
        )

    async def start(self) -> None:
        """Start the simulator adapter, seed DOOR_ADAPTERS, and launch heartbeat watchdog."""
        if self._started:
            return
        self._started = True
        self._connected = True
        self._last_error_code = None
        now_utc = self._utc_now_fn()
        self._watchdog.mark_started()
        if self._repository is not None:
            self._repository.upsert_adapter(
                self._adapter_id,
                self._adapter_type,
                self._default_door_id,
                config={
                    "debounce_ms": self._debouncer.debounce_ms,
                    "cooldown_seconds": self._cooldown.cooldown_seconds,
                    "heartbeat_timeout_seconds": self._watchdog.timeout_seconds,
                },
                health_status=AdapterHealthState.HEALTHY,
                last_heartbeat_utc=now_utc,
            )
        self._watchdog.start_background(
            poll_interval_seconds=self._watchdog_poll_interval_seconds,
            on_offline=self._handle_watchdog_offline,
        )

    async def stop(self) -> None:
        """Stop the heartbeat watchdog and disconnect cleanly."""
        await self._watchdog.stop_background()
        self._started = False
        self._connected = False
        if self._repository is not None:
            self._repository.update_adapter_heartbeat(
                self._adapter_id,
                last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
                health_status=AdapterHealthState.STOPPED,
            )

    async def get_door_state(self, door_id: str) -> DoorPhysicalState:
        """Return latest known physical state for ``door_id``."""
        return self._door_states.get(door_id, DoorPhysicalState.UNKNOWN)

    async def health_check(self) -> AdapterHealthReport:
        """Evaluate heartbeat freshness and return adapter health report."""
        if not self._started:
            return AdapterHealthReport(
                adapter_id=self._adapter_id,
                adapter_type=self._adapter_type,
                health_state=AdapterHealthState.STOPPED,
                connected=False,
                last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
                heartbeat_age_seconds=None,
                reconnect_attempts=self._reconnect.attempts,
                last_error_code=self._last_error_code,
                checked_at_utc=self._utc_now_fn(),
            )

        transitioned_offline = self._watchdog.evaluate()
        if transitioned_offline:
            await self._handle_watchdog_offline()

        health_state = self._watchdog.health_state
        if not self._connected and health_state == AdapterHealthState.HEALTHY:
            health_state = AdapterHealthState.DEGRADED

        return AdapterHealthReport(
            adapter_id=self._adapter_id,
            adapter_type=self._adapter_type,
            health_state=health_state,
            connected=self._connected,
            last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
            heartbeat_age_seconds=self._watchdog.heartbeat_age_seconds(),
            reconnect_attempts=self._reconnect.attempts,
            last_error_code=self._last_error_code,
            checked_at_utc=self._utc_now_fn(),
        )

    async def inject_raw_payload(
        self,
        payload: Mapping[str, Any],
        *,
        now_ms: float | None = None,
    ) -> DoorConditioningDecision:
        """Normalize a raw bridge/simulator payload and process it through conditioning."""
        enriched = dict(payload)
        if "sequence_no" not in enriched:
            self._sequence_no += 1
            enriched["sequence_no"] = self._sequence_no
        else:
            seq_val = enriched["sequence_no"]
            if (
                isinstance(seq_val, int)
                and not isinstance(seq_val, bool)
                and seq_val > self._sequence_no
            ):
                self._sequence_no = seq_val

        event = normalize_raw_door_payload(
            enriched,
            default_adapter_id=self._adapter_id,
            reject_credentials=True,
        )
        if self._started and self._watchdog.evaluate():
            await self._handle_watchdog_offline()

        if event.event_type == DoorEventType.HEARTBEAT:
            self._connected = True
            self._last_error_code = None
            self._watchdog.record_heartbeat(event.occurred_at_utc)
            if self._repository is not None:
                self._repository.update_adapter_heartbeat(
                    self._adapter_id,
                    last_heartbeat_utc=event.occurred_at_utc,
                    health_status=AdapterHealthState.HEALTHY,
                )
        elif self._started and (
            not self._connected
            or self._watchdog.health_state
            in (AdapterHealthState.OFFLINE, AdapterHealthState.STOPPED)
        ):
            raise DoorAdapterError(
                "Door adapter is disconnected or offline; non-heartbeat event refused."
            )

        decision = await self._pipeline.process_event(event, now_ms=now_ms)
        if (
            decision.disposition == DoorEventDisposition.EMITTED
            and event.door_state != DoorPhysicalState.UNKNOWN
        ):
            self._door_states[event.door_id] = event.door_state
        return decision

    async def trigger_door_open(
        self,
        door_id: str | None = None,
        *,
        external_event_id: str | None = None,
        sequence_no: int | None = None,
        now_ms: float | None = None,
    ) -> DoorConditioningDecision:
        """Simulate a physical door open event."""
        return await self._emit_simulated_event(
            DoorEventType.DOOR_OPENED,
            door_id=door_id,
            door_state=DoorPhysicalState.OPEN,
            external_event_id=external_event_id,
            sequence_no=sequence_no,
            now_ms=now_ms,
        )

    async def trigger_door_close(
        self,
        door_id: str | None = None,
        *,
        external_event_id: str | None = None,
        sequence_no: int | None = None,
        now_ms: float | None = None,
    ) -> DoorConditioningDecision:
        """Simulate a physical door close event."""
        return await self._emit_simulated_event(
            DoorEventType.DOOR_CLOSED,
            door_id=door_id,
            door_state=DoorPhysicalState.CLOSED,
            external_event_id=external_event_id,
            sequence_no=sequence_no,
            now_ms=now_ms,
        )

    async def trigger_lock_changed(
        self,
        door_id: str | None = None,
        *,
        door_state: DoorPhysicalState | None = None,
        external_event_id: str | None = None,
        sequence_no: int | None = None,
        now_ms: float | None = None,
    ) -> DoorConditioningDecision:
        """Simulate a credential-agnostic lock state transition event."""
        target_door = door_id or self._default_door_id
        resolved_state = door_state or self._door_states.get(target_door, DoorPhysicalState.CLOSED)
        return await self._emit_simulated_event(
            DoorEventType.LOCK_CHANGED,
            door_id=target_door,
            door_state=resolved_state,
            external_event_id=external_event_id,
            sequence_no=sequence_no,
            now_ms=now_ms,
        )

    async def trigger_propped_open(
        self,
        door_id: str | None = None,
        *,
        external_event_id: str | None = None,
        sequence_no: int | None = None,
        now_ms: float | None = None,
    ) -> DoorConditioningDecision:
        """Simulate a door propped-open alert event."""
        return await self._emit_simulated_event(
            DoorEventType.DOOR_PROPPED_OPEN,
            door_id=door_id,
            door_state=DoorPhysicalState.OPEN,
            external_event_id=external_event_id,
            sequence_no=sequence_no,
            now_ms=now_ms,
        )

    async def trigger_forced_entry(
        self,
        door_id: str | None = None,
        *,
        external_event_id: str | None = None,
        sequence_no: int | None = None,
        now_ms: float | None = None,
    ) -> DoorConditioningDecision:
        """Simulate a forced-entry/tamper alarm event (bypasses debounce & cooldown)."""
        return await self._emit_simulated_event(
            DoorEventType.FORCED_ENTRY,
            door_id=door_id,
            door_state=DoorPhysicalState.OPEN,
            external_event_id=external_event_id,
            sequence_no=sequence_no,
            now_ms=now_ms,
        )

    async def emit_heartbeat(
        self,
        *,
        external_event_id: str | None = None,
        sequence_no: int | None = None,
    ) -> DoorConditioningDecision:
        """Emit an adapter heartbeat, restoring HEALTHY state."""
        return await self._emit_simulated_event(
            DoorEventType.HEARTBEAT,
            door_id=self._default_door_id,
            door_state=self._door_states.get(self._default_door_id, DoorPhysicalState.CLOSED),
            external_event_id=external_event_id,
            sequence_no=sequence_no,
        )

    def disconnect(self, *, error_code: str = "DOOR_ADAPTER_DISCONNECTED") -> None:
        """Mark the simulator adapter disconnected until heartbeat or reconnect recovery."""
        self._connected = False
        self._last_error_code = error_code
        if self._repository is not None:
            self._repository.update_adapter_heartbeat(
                self._adapter_id,
                last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
                health_status=AdapterHealthState.DEGRADED,
            )

    async def simulate_heartbeat_timeout(self) -> AdapterHealthReport:
        """Force watchdog heartbeat expiry so adapter enters fail-closed OFFLINE state."""
        future_sec = (
            (self._watchdog.heartbeat_age_seconds() or 0.0)
            + self._watchdog.timeout_seconds
            + 60.0
            + (time.monotonic_ns() / 1_000_000_000.0)
        )
        self._connected = False
        self._watchdog.evaluate(now_sec=future_sec)
        await self._handle_watchdog_offline()
        self._last_error_code = "HEARTBEAT_TIMEOUT"
        return await self.health_check()

    async def simulate_disconnect_and_reconnect(
        self,
        *,
        failures_before_recovery: int = 2,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> int:
        """Simulate a LAN disconnect and reconnect using exponential backoff."""
        self._connected = False
        self._last_error_code = "DOOR_ADAPTER_DISCONNECTED"
        if self._repository is not None:
            self._repository.update_adapter_heartbeat(
                self._adapter_id,
                last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
                health_status=AdapterHealthState.DEGRADED,
            )

        remaining_failures = failures_before_recovery

        async def _attempt_connect() -> None:
            nonlocal remaining_failures
            if remaining_failures > 0:
                remaining_failures -= 1
                raise DoorAdapterError("simulated transient LAN bridge disconnect")
            self._connected = True
            self._last_error_code = None
            now_utc = self._utc_now_fn()
            self._watchdog.record_heartbeat(now_utc)
            if self._repository is not None:
                self._repository.update_adapter_heartbeat(
                    self._adapter_id,
                    last_heartbeat_utc=now_utc,
                    health_status=AdapterHealthState.HEALTHY,
                )

        return await self._reconnect.reconnect(_attempt_connect, sleep_fn=sleep_fn)

    async def _emit_simulated_event(
        self,
        event_type: DoorEventType,
        *,
        door_id: str | None,
        door_state: DoorPhysicalState,
        external_event_id: str | None = None,
        sequence_no: int | None = None,
        now_ms: float | None = None,
    ) -> DoorConditioningDecision:
        target_door = door_id or self._default_door_id
        seq = self._sequence_no + 1 if sequence_no is None else sequence_no
        if sequence_no is None or sequence_no > self._sequence_no:
            self._sequence_no = seq
        payload: dict[str, Any] = {
            "event_id": str(uuid4()),
            "occurred_at_utc": self._utc_now_fn(),
            "door_id": target_door,
            "event_type": event_type.value,
            "door_state": door_state.value,
            "sequence_no": seq,
            "source_adapter": self._adapter_id,
            "health_state": self._watchdog.health_state.value,
            "external_event_id": external_event_id or f"sim-{seq}-{uuid4().hex[:8]}",
        }
        return await self.inject_raw_payload(payload, now_ms=now_ms)

    async def _handle_watchdog_offline(self) -> None:
        self._last_error_code = "DOOR_ADAPTER_OFFLINE"
        if self._repository is not None:
            self._repository.update_adapter_heartbeat(
                self._adapter_id,
                last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
                health_status=AdapterHealthState.OFFLINE,
            )
        report = AdapterHealthReport(
            adapter_id=self._adapter_id,
            adapter_type=self._adapter_type,
            health_state=AdapterHealthState.OFFLINE,
            connected=self._connected,
            last_heartbeat_utc=self._watchdog.last_heartbeat_utc,
            heartbeat_age_seconds=self._watchdog.heartbeat_age_seconds(),
            reconnect_attempts=self._reconnect.attempts,
            last_error_code=self._last_error_code,
            checked_at_utc=self._utc_now_fn(),
        )
        for callback in list(self._offline_callbacks):
            result = callback(report)
            if result is not None:
                await result


async def _run_cli_action(args: argparse.Namespace) -> dict[str, Any]:
    adapter = SimulatorAdapter(
        adapter_id=args.adapter_id,
        door_id=args.door_id,
    )
    await adapter.start()
    try:
        if args.action == "open":
            decision = await adapter.trigger_door_open(args.door_id)
        elif args.action == "close":
            decision = await adapter.trigger_door_close(args.door_id)
        elif args.action == "lock":
            decision = await adapter.trigger_lock_changed(args.door_id)
        elif args.action == "propped":
            decision = await adapter.trigger_propped_open(args.door_id)
        elif args.action == "forced":
            decision = await adapter.trigger_forced_entry(args.door_id)
        elif args.action == "heartbeat":
            decision = await adapter.emit_heartbeat()
        elif args.action == "state":
            state = await adapter.get_door_state(args.door_id)
            report = await adapter.health_check()
            return {
                "door_id": args.door_id,
                "door_state": state.value,
                "health_state": report.health_state.value,
                "connected": report.connected,
            }
        else:
            raise ValueError(f"Unsupported simulator action: {args.action}")

        return {
            "event_id": decision.event.event_id,
            "external_event_id": decision.event.external_event_id,
            "door_id": decision.event.door_id,
            "event_type": decision.event.event_type.value,
            "door_state": decision.event.door_state.value,
            "disposition": decision.disposition.value,
            "reason": decision.reason,
        }
    finally:
        await adapter.stop()


def build_cli_parser() -> argparse.ArgumentParser:
    """Construct the CLI parser for the smart-door simulator."""
    parser = argparse.ArgumentParser(
        prog="homeguard-door-simulator",
        description="Trigger credential-agnostic smart-door simulator events.",
    )
    parser.add_argument(
        "--action",
        choices=("open", "close", "lock", "propped", "forced", "heartbeat", "state"),
        required=True,
        help="Simulator action to execute.",
    )
    parser.add_argument("--adapter-id", default="simulator-door-1", help="Adapter ID.")
    parser.add_argument("--door-id", default="front_door", help="Door identifier.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `python -m homeguard.adapters.door.simulator`."""
    parser = build_cli_parser()
    args = parser.parse_args(argv)
    output = asyncio.run(_run_cli_action(args))
    if args.json:
        os.write(1, (json.dumps(output, sort_keys=True) + "\n").encode())
    else:
        for key, value in output.items():
            os.write(1, f"{key}={value}\n".encode())
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
