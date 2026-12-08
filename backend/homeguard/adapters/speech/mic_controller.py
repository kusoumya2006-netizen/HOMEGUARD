"""Six-state entryway microphone privacy and LED indicator controller."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime

from homeguard.adapters.speech.models import MicStatusSnapshot
from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import MicState

logger = logging.getLogger(__name__)

_MIC_LED_MAP: dict[MicState, str] = {
    MicState.CAPTURE_INACTIVE: "LED_OFF",
    MicState.HARDWARE_MUTED: "SOLID_RED",
    MicState.STANDBY_WAKEWORD: "DIM_WHITE_BREATHING",
    MicState.ACTIVE_LISTENING: "SOLID_BLUE_GREEN",
    MicState.PROCESSING_LOCAL: "SLOW_PULSING_BLUE",
    MicState.AUDIO_FAULT: "AMBER",
}


class MicStateController:
    """Enforces entryway microphone capture privacy rules and zeroization callbacks."""

    def __init__(
        self,
        *,
        on_zeroize: Callable[[], object] | None = None,
        utc_now_fn: Callable[[], datetime] = lambda: datetime.now(tz=UTC),
    ) -> None:
        self._on_zeroize = on_zeroize
        self._utc_now_fn = utc_now_fn
        self._state = MicState.CAPTURE_INACTIVE
        self._hardware_muted = False
        self._fault_code: str | None = None
        self._updated_at_utc = utc_now_fn()

    @property
    def state(self) -> MicState:
        return self._state

    @property
    def hardware_muted(self) -> bool:
        return self._hardware_muted

    def snapshot(self) -> MicStatusSnapshot:
        """Return immutable snapshot of current MicState and LED indicator."""
        return MicStatusSnapshot(
            mic_state=self._state,
            led_indicator=_MIC_LED_MAP[self._state],
            hardware_muted=self._hardware_muted,
            capture_active=self._state
            in (MicState.STANDBY_WAKEWORD, MicState.ACTIVE_LISTENING, MicState.PROCESSING_LOCAL),
            updated_at_utc=self._updated_at_utc,
            fault_code=self._fault_code,
        )

    def _apply_state(self, next_state: MicState, *, fault_code: str | None = None) -> MicState:
        if (
            next_state in (MicState.CAPTURE_INACTIVE, MicState.HARDWARE_MUTED, MicState.AUDIO_FAULT)
            and self._on_zeroize is not None
        ):
            self._on_zeroize()
        previous = self._state
        self._state = next_state
        self._fault_code = fault_code
        self._updated_at_utc = self._utc_now_fn()
        if previous != next_state:
            fields: dict[str, object] = {
                "mic_state": next_state.value,
                "outcome": "degraded" if next_state == MicState.AUDIO_FAULT else "succeeded",
            }
            if fault_code is not None:
                fields["error_code"] = fault_code
            log_diagnostic(logger, logging.INFO, "speech_turn_processed", fields=fields)
        return self._state

    def engage_hardware_mute(self) -> MicState:
        """Physical mute overrides all capture and triggers immediate RAM zeroization."""
        self._hardware_muted = True
        return self._apply_state(MicState.HARDWARE_MUTED)

    def release_hardware_mute(self, *, window_open: bool = False) -> MicState:
        """Release hardware mute into standby (if window open) or inactive (if closed)."""
        self._hardware_muted = False
        target = MicState.STANDBY_WAKEWORD if window_open else MicState.CAPTURE_INACTIVE
        return self._apply_state(target)

    def report_audio_fault(self, error_code: str = "AUDIO_OFFLINE") -> MicState:
        """Enter AUDIO_FAULT (amber LED) and zeroize buffered audio."""
        return self._apply_state(MicState.AUDIO_FAULT, fault_code=error_code)

    def clear_audio_fault(self, *, window_open: bool = False) -> MicState:
        """Recover from AUDIO_FAULT back to CAPTURE_INACTIVE or STANDBY_WAKEWORD."""
        if self._hardware_muted:
            return self._apply_state(MicState.HARDWARE_MUTED)
        return self._apply_state(
            MicState.STANDBY_WAKEWORD if window_open else MicState.CAPTURE_INACTIVE
        )

    def enter_capture_inactive(self) -> MicState:
        """Stop all capture outside arrival windows/sessions (LED Off)."""
        if self._hardware_muted:
            return self._apply_state(MicState.HARDWARE_MUTED)
        return self._apply_state(MicState.CAPTURE_INACTIVE)

    def enter_standby_wakeword(self) -> MicState:
        """Enable bounded <= 2 s ring wake-word scanning while session/window is open."""
        if self._hardware_muted:
            return self._apply_state(MicState.HARDWARE_MUTED)
        return self._apply_state(MicState.STANDBY_WAKEWORD)

    def enter_active_listening(self) -> MicState:
        """Enter active capture state after wake word or arrival prompt."""
        if self._hardware_muted:
            return self._apply_state(MicState.HARDWARE_MUTED)
        return self._apply_state(MicState.ACTIVE_LISTENING)

    def enter_processing_local(self) -> MicState:
        """Indicate local ASR/NLU/TTS computation."""
        if self._hardware_muted:
            return self._apply_state(MicState.HARDWARE_MUTED)
        return self._apply_state(MicState.PROCESSING_LOCAL)
