"""Unit tests for Phase 3 door adapter, signal conditioning, watchdog, reconnect, and button."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from datetime import UTC, datetime

import pytest

from homeguard.adapters.button import (
    ButtonAction,
    ButtonEvent,
    ButtonInputPort,
    ButtonSimulator,
    ButtonTapIntent,
)
from homeguard.adapters.door import (
    ActiveSessionCooldownFilter,
    AdapterHealthReport,
    AdapterHealthState,
    AdapterHeartbeatWatchdog,
    ContactDebouncer,
    DoorAdapterError,
    DoorAdapterPort,
    DoorEvent,
    DoorEventConditioningPipeline,
    DoorEventDeduplicator,
    DoorEventDisposition,
    DoorEventType,
    DoorNormalizationError,
    DoorPhysicalState,
    ExponentialBackoffReconnectController,
    ReconnectExhaustedError,
    SimulatorAdapter,
    normalize_raw_door_payload,
)
from homeguard.config import configure_logging
from homeguard.config.settings import AdaptersSettings, AppSettings, HomeguardSettings
from homeguard.domain.enums import EnvironmentMode


def _make_event(
    *,
    seq: int = 1,
    ext_id: str | None = None,
    event_type: DoorEventType = DoorEventType.DOOR_OPENED,
    door_state: DoorPhysicalState = DoorPhysicalState.OPEN,
    door_id: str = "front_door",
    adapter_id: str = "simulator-door-1",
) -> DoorEvent:
    return DoorEvent(
        event_id=f"evt-{seq}-{ext_id or 'auto'}",
        occurred_at_utc=datetime(2026, 12, 6, 12, 0, seq % 60, tzinfo=UTC),
        door_id=door_id,
        event_type=event_type,
        door_state=door_state,
        sequence_no=seq,
        source_adapter=adapter_id,
        health_state=AdapterHealthState.HEALTHY,
        external_event_id=ext_id or f"ext-{seq}",
    )


def test_canonical_door_event_is_credential_agnostic_and_protocols_match() -> None:
    field_names = {f.name for f in dataclasses.fields(DoorEvent)}
    assert field_names == {
        "event_id",
        "occurred_at_utc",
        "door_id",
        "event_type",
        "door_state",
        "sequence_no",
        "source_adapter",
        "health_state",
        "external_event_id",
    }
    forbidden = {"pin", "user_id", "biometric", "credential", "passcode", "badge_id"}
    assert field_names.isdisjoint(forbidden)

    door_sim = SimulatorAdapter()
    button_sim = ButtonSimulator()
    assert isinstance(door_sim, DoorAdapterPort)
    assert isinstance(button_sim, ButtonInputPort)


def test_normalizer_maps_heterogeneous_payloads_and_rejects_credentials() -> None:
    raw = {
        "type": "opened",
        "door": "front_door",
        "adapter_id": "bridge-1",
        "vendor_event_id": "msg-42",
        "sequence_no": 42,
        "timestamp": "2026-12-06T12:00:00Z",
        "contact_state": "open",
    }
    event = normalize_raw_door_payload(raw)
    assert event.event_type == DoorEventType.DOOR_OPENED
    assert event.door_id == "front_door"
    assert event.source_adapter == "bridge-1"
    assert event.external_event_id == "msg-42"
    assert event.door_state == DoorPhysicalState.OPEN
    assert event.occurred_at_utc == datetime(2026, 12, 6, 12, 0, 0, tzinfo=UTC)

    for bad_key in ("pin", "user_id", "biometric", "fingerprint", "passcode", "badge_id"):
        with pytest.raises(DoorNormalizationError):
            normalize_raw_door_payload({**raw, bad_key: "secret-data"})

    # Stripping mode still removes credential keys before creating canonical DoorEvent.
    stripped = normalize_raw_door_payload({**raw, "pin": "1234"}, reject_credentials=False)
    assert stripped.door_id == "front_door"

    with pytest.raises(DoorNormalizationError):
        normalize_raw_door_payload({**raw, "sequence_no": True})


def test_contact_debouncer_enforces_500_to_1500ms_and_suppresses_chatter() -> None:
    with pytest.raises(ValueError):
        ContactDebouncer(499)
    with pytest.raises(ValueError):
        ContactDebouncer(1501)
    with pytest.raises(ValueError):
        ContactDebouncer(True)

    debouncer = ContactDebouncer(1000)
    assert debouncer.should_accept(
        _make_event(seq=1, event_type=DoorEventType.DOOR_OPENED),
        now_ms=1000.0,
    )
    assert not debouncer.should_accept(
        _make_event(
            seq=2,
            event_type=DoorEventType.DOOR_CLOSED,
            door_state=DoorPhysicalState.CLOSED,
        ),
        now_ms=1500.0,
    )
    assert not debouncer.should_accept(
        _make_event(seq=3, event_type=DoorEventType.DOOR_OPENED),
        now_ms=1999.0,
    )
    # Urgent safety/system events bypass contact chatter debounce.
    assert debouncer.should_accept(
        _make_event(seq=4, event_type=DoorEventType.FORCED_ENTRY),
        now_ms=1999.5,
    )
    assert debouncer.should_accept(
        _make_event(seq=5, event_type=DoorEventType.DOOR_PROPPED_OPEN),
        now_ms=1999.6,
    )
    assert debouncer.should_accept(
        _make_event(seq=6, event_type=DoorEventType.HEARTBEAT),
        now_ms=1999.7,
    )
    # Past 1000 ms window, contact transition succeeds again.
    assert debouncer.should_accept(
        _make_event(
            seq=7,
            event_type=DoorEventType.DOOR_CLOSED,
            door_state=DoorPhysicalState.CLOSED,
        ),
        now_ms=2000.0,
    )


def test_deduplicator_blocks_external_event_replay_and_stale_sequence() -> None:
    dedup = DoorEventDeduplicator(max_seen_per_adapter=100)
    is_dup, reason = dedup.check_and_record(_make_event(seq=10, ext_id="evt-a"))
    assert not is_dup
    assert reason == "unique"

    # Replay with different sequence but identical external_event_id -> blocked.
    is_dup, reason = dedup.check_and_record(_make_event(seq=11, ext_id="evt-a"))
    assert is_dup
    assert reason == "duplicate_external_event_id"

    # Stale or equal sequence_no -> blocked.
    is_dup, reason = dedup.check_and_record(_make_event(seq=10, ext_id="evt-b"))
    assert is_dup
    assert reason == "non_monotonic_sequence"

    is_dup, reason = dedup.check_and_record(_make_event(seq=9, ext_id="evt-c"))
    assert is_dup
    assert reason == "non_monotonic_sequence"

    # Strictly higher sequence_no and fresh external_event_id -> accepted.
    is_dup, reason = dedup.check_and_record(_make_event(seq=11, ext_id="evt-d"))
    assert not is_dup
    assert dedup.last_sequence_no("simulator-door-1", "front_door") == 11


def test_active_session_cooldown_120s_default_behavior() -> None:
    cooldown = ActiveSessionCooldownFilter()
    assert cooldown.cooldown_seconds == 120.0

    # First DOOR_OPENED starts cooldown window.
    assert not cooldown.should_suppress(_make_event(seq=1), now_ms=10_000.0)
    # Re-entry within 120s is suppressed.
    assert cooldown.should_suppress(_make_event(seq=2), now_ms=129_999.0)
    # DOOR_CLOSED and FORCED_ENTRY are NEVER suppressed by entry cooldown.
    assert not cooldown.should_suppress(
        _make_event(seq=3, event_type=DoorEventType.DOOR_CLOSED),
        now_ms=15_000.0,
    )
    assert not cooldown.should_suppress(
        _make_event(seq=4, event_type=DoorEventType.FORCED_ENTRY),
        now_ms=15_000.0,
    )
    # After 120s passes, DOOR_OPENED passes unless active_session is explicitly True.
    assert not cooldown.should_suppress(_make_event(seq=5), now_ms=130_000.0)

    cooldown.set_active_session("front_door", True)
    assert cooldown.should_suppress(_make_event(seq=6), now_ms=500_000.0)
    cooldown.set_active_session("front_door", False)
    assert not cooldown.should_suppress(_make_event(seq=7), now_ms=500_001.0)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_heartbeat_watchdog_emits_door_adapter_offline_once_per_outage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("WARNING")
    watchdog = AdapterHeartbeatWatchdog("sim-1", heartbeat_timeout_seconds=300.0)
    watchdog.mark_started(now_sec=1000.0)

    assert not watchdog.evaluate(now_sec=1300.0)
    assert watchdog.health_state.value == "HEALTHY"

    # Exceeds 5 minutes (300 s) -> single OFFLINE transition & DOOR_ADAPTER_OFFLINE code.
    assert watchdog.evaluate(now_sec=1300.1)
    assert watchdog.health_state.value == "OFFLINE"
    # Second check in same outage does not spam duplicate offline alerts.
    assert not watchdog.evaluate(now_sec=1350.0)
    records = [
        json.loads(line)
        for line in capsys.readouterr().err.strip().splitlines()
        if line.strip()
    ]
    offline_logs = [rec for rec in records if rec.get("message") == "door_adapter_offline"]
    assert len(offline_logs) == 1
    assert offline_logs[0]["fields"]["error_code"] == "DOOR_ADAPTER_OFFLINE"
    assert offline_logs[0]["fields"]["outcome"] == "degraded"

    # Fresh heartbeat recovers HEALTHY state.
    watchdog.record_heartbeat(now_sec=1400.0)
    assert watchdog.health_state.value == "HEALTHY"
    assert watchdog.evaluate(now_sec=1700.1)


@pytest.mark.anyio
async def test_exponential_backoff_reconnect_and_simulator_recovery() -> None:
    controller = ExponentialBackoffReconnectController(
        initial_delay_seconds=0.5,
        max_delay_seconds=2.0,
        backoff_multiplier=2.0,
    )
    recorded_sleeps: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        recorded_sleeps.append(delay)

    adapter = SimulatorAdapter(reconnect_controller=controller)
    await adapter.start()
    try:
        attempts = await adapter.simulate_disconnect_and_reconnect(
            failures_before_recovery=4,
            sleep_fn=_fake_sleep,
        )
        assert attempts == 4
        assert recorded_sleeps == [0.5, 1.0, 2.0, 2.0]
        assert controller.attempts == 0
        health = await adapter.health_check()
        assert health.connected
        assert health.health_state == AdapterHealthState.HEALTHY
    finally:
        await adapter.stop()

    bounded = ExponentialBackoffReconnectController(
        initial_delay_seconds=0.1,
        max_delay_seconds=1.0,
        max_attempts=2,
    )

    async def _always_fail() -> None:
        raise DoorAdapterError("still down")

    with pytest.raises(ReconnectExhaustedError):
        await bounded.reconnect(_always_fail, sleep_fn=_fake_sleep)


@pytest.mark.anyio
async def test_simulator_adapter_pipeline_subscribe_unsubscribe_and_health() -> None:
    received: list[DoorEvent] = []
    offline_reports: list[AdapterHealthReport] = []

    fake_ns = 1_000_000_000_000

    def _clock_ns() -> int:
        return fake_ns

    adapter = SimulatorAdapter(
        debounce_ms=750,
        cooldown_seconds=120.0,
        heartbeat_timeout_seconds=300.0,
        watchdog_poll_interval_seconds=10.0,
        monotonic_ns_fn=_clock_ns,
    )
    unsubscribe = adapter.subscribe_events(received.append)
    adapter.subscribe_offline(offline_reports.append)

    await adapter.start()
    try:
        d1 = await adapter.trigger_door_open(now_ms=10_000.0)
        assert d1.disposition == DoorEventDisposition.EMITTED
        assert await adapter.get_door_state("front_door") == DoorPhysicalState.OPEN

        # Bounce 200 ms later -> debounced.
        d2 = await adapter.trigger_door_close(now_ms=10_200.0)
        assert d2.disposition == DoorEventDisposition.DEBOUNCED
        assert await adapter.get_door_state("front_door") == DoorPhysicalState.OPEN

        # Legitimate close 1000 ms later -> emitted.
        d3 = await adapter.trigger_door_close(now_ms=11_000.0)
        assert d3.disposition == DoorEventDisposition.EMITTED
        assert await adapter.get_door_state("front_door") == DoorPhysicalState.CLOSED

        # Re-open within 120s cooldown -> cooldown ignored.
        d4 = await adapter.trigger_door_open(now_ms=25_000.0)
        assert d4.disposition == DoorEventDisposition.COOLDOWN_IGNORED

        # Forced entry passes during cooldown.
        d5 = await adapter.trigger_forced_entry(now_ms=25_100.0)
        assert d5.disposition == DoorEventDisposition.EMITTED

        unsubscribe()
        d6 = await adapter.trigger_propped_open(now_ms=30_000.0)
        assert d6.disposition == DoorEventDisposition.EMITTED
        # Unsubscribed listener stops receiving after d5.
        assert [ev.event_type for ev in received] == [
            DoorEventType.DOOR_OPENED,
            DoorEventType.DOOR_CLOSED,
            DoorEventType.FORCED_ENTRY,
        ]

        # Advance synthetic clock > 300s to verify DOOR_ADAPTER_OFFLINE via health_check().
        fake_ns += int(305 * 1_000_000_000)
        report = await adapter.health_check()
        assert report.health_state == AdapterHealthState.OFFLINE
        assert report.last_error_code == "DOOR_ADAPTER_OFFLINE"
        assert len(offline_reports) == 1
    finally:
        await adapter.stop()


@pytest.mark.anyio
async def test_button_simulator_distinguishes_tap_and_three_second_emergency_long_press() -> None:
    fake_ns = 1_000_000_000

    def _clock() -> int:
        return fake_ns

    events: list[ButtonEvent] = []
    button = ButtonSimulator(long_press_threshold_ms=3000.0, monotonic_ns_fn=_clock)
    unsub = button.subscribe(events.append)
    await button.start()
    try:
        tap_confirm = await button.press_tap_confirm(150.0)
        assert tap_confirm.action == ButtonAction.TAP_CONFIRM

        tap_help = await button.press_tap_help(400.0)
        assert tap_help.action == ButtonAction.TAP_HELP

        just_below = await button.simulate_press(2999.9, tap_intent=ButtonTapIntent.CONFIRM)
        assert just_below.action == ButtonAction.TAP_CONFIRM

        exact_threshold = await button.simulate_press(3000.0)
        assert exact_threshold.action == ButtonAction.LONG_PRESS_EMERGENCY

        # Physical hold press_down() -> advance 3.2s -> release().
        button.press_down()
        fake_ns += int(3.2 * 1_000_000_000)
        held = await button.release()
        assert held.action == ButtonAction.LONG_PRESS_EMERGENCY
        assert held.physical_hold_duration_ms == pytest.approx(3200.0)

        with pytest.raises(ValueError):
            await button.press_emergency_long_press(2500.0)

        health = await button.health_check()
        assert health.running
        assert health.long_press_threshold_ms == 3000.0
        assert len(events) == 5

        unsub()
    finally:
        await button.stop()


def test_adapters_settings_validation_and_appliance_boundary() -> None:
    with pytest.raises(ValueError):
        AdaptersSettings(door_debounce_ms=400)
    with pytest.raises(ValueError):
        AdaptersSettings(door_debounce_ms=1600)

    dev_settings = HomeguardSettings(app=AppSettings(environment=EnvironmentMode.DEVELOPMENT))
    assert dev_settings.is_dev_simulator_enabled

    test_settings = HomeguardSettings(app=AppSettings(environment=EnvironmentMode.TEST))
    assert test_settings.is_dev_simulator_enabled

    appliance_settings = HomeguardSettings(
        app=AppSettings(environment=EnvironmentMode.LOCAL_APPLIANCE),
    )
    assert not appliance_settings.is_dev_simulator_enabled

    with pytest.raises(ValueError, match="LOCAL_APPLIANCE"):
        HomeguardSettings(
            app=AppSettings(environment=EnvironmentMode.LOCAL_APPLIANCE),
            adapters=AdaptersSettings(enable_dev_simulator=True),
        )


@pytest.mark.anyio
async def test_pipeline_can_be_constructed_and_processed_directly() -> None:
    pipeline = DoorEventConditioningPipeline()
    delivered: list[DoorEvent] = []
    pipeline.subscribe(delivered.append)

    dec = await pipeline.process_event(_make_event(seq=1), now_ms=100.0)
    assert dec.disposition == DoorEventDisposition.EMITTED
    assert dec.delivered
    assert len(delivered) == 1
    # Verify unused async import doesn't trigger linter while ensuring async loop usage.
    await asyncio.sleep(0)
