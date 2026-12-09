"""Simulated local STT, TTS, audio device, wake-word, and VAD adapters for CI/dev."""

from __future__ import annotations

from collections import deque

from homeguard.adapters.speech.models import (
    AudioHardwareFaultError,
    TranscriptResult,
)
from homeguard.adapters.speech.playback import generate_chime_pcm


class SimulatedAudioDeviceDriver:
    """In-memory audio device driver simulating mic mute switches, disconnects, and frames."""

    def __init__(self) -> None:
        self._connected = True
        self._muted = False
        self._queued_frames: deque[bytes] = deque()
        self._played_pcm: list[bytes] = []

    @property
    def played_pcm_chunks(self) -> tuple[bytes, ...]:
        return tuple(self._played_pcm)

    def set_connected(self, connected: bool) -> None:
        self._connected = connected

    def set_hardware_muted(self, muted: bool) -> None:
        self._muted = muted

    def queue_input_frames(self, frame_bytes: bytes) -> None:
        self._queued_frames.append(frame_bytes)

    def is_connected(self) -> bool:
        return self._connected

    def is_hardware_muted(self) -> bool:
        return self._muted

    def read_chunk(self, num_frames: int = 320) -> bytes:
        if not self._connected:
            raise AudioHardwareFaultError("Entryway audio device disconnected")
        if self._muted:
            return b""
        if self._queued_frames:
            return self._queued_frames.popleft()
        return b"\x00" * (num_frames * 2)

    def write_playback_pcm(self, samples: bytes) -> None:
        if not self._connected:
            raise AudioHardwareFaultError("Entryway audio output disconnected")
        self._played_pcm.append(samples)


class SimulatedSTTProvider:
    """Deterministic local STT simulator supporting scripted outputs and hang/failure injection."""

    def __init__(self, *, healthy: bool = True, default_language: str = "en") -> None:
        self._healthy = healthy
        self._default_language = default_language
        self._scripted: deque[TranscriptResult] = deque()
        self._should_fail = False

    def set_healthy(self, healthy: bool) -> None:
        self._healthy = healthy

    def set_fail(self, fail: bool) -> None:
        self._should_fail = fail

    def queue_transcript(
        self,
        text: str,
        *,
        confidence: float = 0.92,
        duration_ms: float = 900.0,
        degraded: bool = False,
    ) -> None:
        self._scripted.append(
            TranscriptResult(
                text=text,
                language=self._default_language,
                confidence=confidence,
                duration_ms=duration_ms,
                degraded=degraded,
            )
        )

    @property
    def pending_transcript_count(self) -> int:
        return len(self._scripted)

    def discard_last_queued_transcript(self) -> None:
        if self._scripted:
            self._scripted.pop()

    def transcribe(
        self,
        buffer_bytes: bytes | bytearray,
        initial_prompt: str = "",
    ) -> TranscriptResult:
        _ = initial_prompt
        if not self._healthy or self._should_fail:
            raise AudioHardwareFaultError("Simulated STT failure")
        if self._scripted:
            return self._scripted.popleft()
        duration_ms = round((len(buffer_bytes) / 32_000.0) * 1000.0, 2)
        return TranscriptResult(
            text="",
            language=self._default_language,
            confidence=0.0,
            duration_ms=duration_ms,
            degraded=False,
        )

    def health_check(self) -> bool:
        return self._healthy and not self._should_fail


class SimulatedTTSProvider:
    """Deterministic local TTS simulator supporting crash/offline simulation."""

    def __init__(self, *, healthy: bool = True) -> None:
        self._healthy = healthy
        self._synthesized_texts: list[str] = []

    @property
    def synthesized_texts(self) -> tuple[str, ...]:
        return tuple(self._synthesized_texts)

    def set_healthy(self, healthy: bool) -> None:
        self._healthy = healthy

    def synthesize_to_pcm(self, text: str, rate: float = 1.0) -> bytes:
        _ = rate
        if not self._healthy:
            raise AudioHardwareFaultError("Simulated TTS engine unavailable")
        self._synthesized_texts.append(text)
        return generate_chime_pcm(tone_hz=440.0, duration_ms=120.0)

    def health_check(self) -> bool:
        return self._healthy


class SimulatedWakeWordDetector:
    """In-memory wake-word detector using queued triggers or non-silent byte check."""

    def __init__(self) -> None:
        self._next_triggered = False

    def trigger_next(self) -> None:
        self._next_triggered = True

    def detect(self, ring_bytes: bytes | bytearray) -> bool:
        _ = ring_bytes
        if self._next_triggered:
            self._next_triggered = False
            return True
        return False


class SimulatedVADDetector:
    """Energy-threshold VAD detector on PCM16 mono frames."""

    def is_speech(self, frame_bytes: bytes | bytearray) -> bool:
        return any(byte != 0 for byte in frame_bytes)
