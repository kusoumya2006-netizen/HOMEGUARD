"""Isolated RAM-only speech_worker coordinating capture, zeroization, STT, and privacy."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from homeguard.adapters.ai import IntentClassification, IntentType, LLMProvider
from homeguard.adapters.speech import (
    AudioDevicePort,
    AudioHardwareFaultError,
    AudioPlaybackPort,
    MicStateController,
    MicStatusSnapshot,
    PlaybackStatus,
    STTProvider,
    TranscriptResult,
    UtteranceRamBuffer,
    WakeWordDetector,
    WakeWordRingBuffer,
)
from homeguard.config.logging import log_diagnostic
from homeguard.domain.enums import MicState

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SpeechTurnResult:
    """Outcome of processing a single isolated RAM speech turn."""

    mic_state: MicState
    buffer_zeroized: bool
    intent: IntentClassification | None
    retained_text_nullable: str | None
    confidence: float
    degraded: bool
    playback: PlaybackStatus | None = None


class SpeechWorkerService:
    """Coordinates RAM-only audio capture, 35s orphan watchdog, STT, and Zero-Transcript rules."""

    def __init__(
        self,
        *,
        stt_provider: STTProvider,
        playback_port: AudioPlaybackPort,
        intent_provider: LLMProvider,
        device_port: AudioDevicePort | None = None,
        wake_detector: WakeWordDetector | None = None,
        mic_controller: MicStateController | None = None,
        wake_ring: WakeWordRingBuffer | None = None,
        turn_buffer: UtteranceRamBuffer | None = None,
        zero_transcript_mode: bool = True,
        retain_emergency_trigger_phrase_opt_in: bool = False,
    ) -> None:
        self._stt = stt_provider
        self._playback = playback_port
        self._intent_provider = intent_provider
        self._device = device_port
        self._wake_detector = wake_detector
        self._wake_ring = wake_ring or WakeWordRingBuffer()
        self._turn_buffer = turn_buffer or UtteranceRamBuffer()
        self._mic = mic_controller or MicStateController(on_zeroize=self._zeroize_all_buffers)
        self._zero_transcript_mode = zero_transcript_mode
        self._retain_emergency_opt_in = retain_emergency_trigger_phrase_opt_in

    @property
    def mic_controller(self) -> MicStateController:
        return self._mic

    @property
    def wake_ring(self) -> WakeWordRingBuffer:
        return self._wake_ring

    @property
    def turn_buffer(self) -> UtteranceRamBuffer:
        return self._turn_buffer

    def _zeroize_all_buffers(self) -> None:
        self._wake_ring.zeroize()
        self._turn_buffer.zeroize()

    def mic_snapshot(self) -> MicStatusSnapshot:
        """Sync device mute/connectivity flags and return current MicStatusSnapshot."""
        if self._device is not None:
            if not self._device.is_connected():
                self._mic.report_audio_fault("AUDIO_OFFLINE")
            elif self._device.is_hardware_muted():
                self._mic.engage_hardware_mute()
        return self._mic.snapshot()

    def sync_window_state(self, *, window_or_session_active: bool) -> MicState:
        """Keep mic CAPTURE_INACTIVE (LED Off) outside windows/sessions."""
        snap = self.mic_snapshot()
        if snap.hardware_muted or snap.mic_state == MicState.AUDIO_FAULT:
            return snap.mic_state
        if window_or_session_active:
            return self._mic.enter_standby_wakeword()
        return self._mic.enter_capture_inactive()

    def poll_wakeword_chunk(self, chunk_bytes: bytes) -> bool:
        """Feed <= 2.0 s circular RAM ring during STANDBY_WAKEWORD; never write to disk."""
        snap = self.mic_snapshot()
        if snap.hardware_muted or snap.mic_state == MicState.AUDIO_FAULT:
            return False
        if snap.mic_state != MicState.STANDBY_WAKEWORD:
            return False
        self._wake_ring.append_frames(chunk_bytes)
        if self._wake_detector is not None and self._wake_detector.detect(
            self._wake_ring.snapshot_bytes()
        ):
            self._mic.enter_active_listening()
            return True
        return False

    def enforce_orphan_watchdog(self, *, now_sec: float | None = None) -> bool:
        """Zeroize hung turn buffer past 35 s watchdog and reset mic safely."""
        expired = self._turn_buffer.check_orphan_watchdog(now_sec=now_sec)
        if expired:
            if not self._mic.hardware_muted:
                self._mic.enter_standby_wakeword()
            log_diagnostic(
                logger,
                logging.WARNING,
                "speech_turn_processed",
                fields={
                    "mic_state": self._mic.state.value,
                    "outcome": "timeout",
                    "error_code": "ORPHAN_BUFFER_WATCHDOG",
                },
            )
        return expired

    def process_ram_turn(
        self,
        frame_bytes: bytes,
        *,
        step_title: str | None = None,
        is_emergency_active: bool = False,
        window_or_session_active: bool = True,
    ) -> SpeechTurnResult:
        """Capture into bounded RAM buffer, transcribe locally, zeroize immediately, classify."""
        snap = self.mic_snapshot()
        if snap.hardware_muted:
            self._zeroize_all_buffers()
            return SpeechTurnResult(
                mic_state=MicState.HARDWARE_MUTED,
                buffer_zeroized=True,
                intent=None,
                retained_text_nullable=None,
                confidence=0.0,
                degraded=True,
            )
        if snap.mic_state == MicState.AUDIO_FAULT:
            self._zeroize_all_buffers()
            return SpeechTurnResult(
                mic_state=MicState.AUDIO_FAULT,
                buffer_zeroized=True,
                intent=None,
                retained_text_nullable=None,
                confidence=0.0,
                degraded=True,
            )

        self._mic.enter_active_listening()
        try:
            self._turn_buffer.write_frames(frame_bytes)
            self._mic.enter_processing_local()
            asr_res: TranscriptResult = self._stt.transcribe(
                self._turn_buffer.read_active_view().tobytes(),
                initial_prompt=step_title or "",
            )
        except AudioHardwareFaultError:
            self._mic.report_audio_fault("AUDIO_OFFLINE")
            return SpeechTurnResult(
                mic_state=self._mic.state,
                buffer_zeroized=self._turn_buffer.is_zeroized,
                intent=None,
                retained_text_nullable=None,
                confidence=0.0,
                degraded=True,
            )
        finally:
            self._turn_buffer.zeroize()

        classified = self._intent_provider.classify_intent(step_title, asr_res.text)
        emergency_flagged = (
            is_emergency_active
            or classified.intent == IntentType.EMERGENCY_PHRASE
            or classified.safety_flag
        )
        retained: str | None
        if self._zero_transcript_mode:
            retained = (
                asr_res.text
                if (self._retain_emergency_opt_in and emergency_flagged and asr_res.text)
                else None
            )
        else:
            retained = asr_res.text or None

        self.sync_window_state(window_or_session_active=window_or_session_active)
        log_diagnostic(
            logger,
            logging.INFO,
            "speech_turn_processed",
            fields={
                "mic_state": self._mic.state.value,
                "outcome": "succeeded" if not asr_res.degraded else "degraded",
            },
        )
        return SpeechTurnResult(
            mic_state=self._mic.state,
            buffer_zeroized=self._turn_buffer.is_zeroized,
            intent=classified,
            retained_text_nullable=retained,
            confidence=asr_res.confidence,
            degraded=asr_res.degraded,
        )

    def speak_or_fallback(self, *, text: str, clip_id: str | None = None) -> PlaybackStatus:
        """Speak text locally via TTSProvider, falling back cleanly to WAV cache or chime."""
        if clip_id is not None:
            loaded = self._playback.play_cached(clip_id, fallback_text=text)
            if not loaded.degraded:
                return loaded
        return self._playback.synthesize_stream(text)
