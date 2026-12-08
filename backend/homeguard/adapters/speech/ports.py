"""Vendor-independent ports for local STT, TTS, audio device, wake-word, VAD, and playback."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from homeguard.adapters.speech.models import PlaybackStatus, TranscriptResult


@runtime_checkable
class STTProvider(Protocol):
    """Local speech-to-text port receiving mutable RAM PCM16 buffers (never disk paths)."""

    def transcribe(
        self,
        buffer_bytes: bytes | bytearray,
        initial_prompt: str = "",
    ) -> TranscriptResult:
        """Transcribe PCM16 16kHz mono audio locally."""
        ...

    def health_check(self) -> bool:
        """Return True if local STT engine is ready."""
        ...


@runtime_checkable
class TTSProvider(Protocol):
    """Local text-to-speech synthesis port returning raw PCM16 frames in RAM."""

    def synthesize_to_pcm(self, text: str, rate: float = 1.0) -> bytes:
        """Synthesize PCM16 audio bytes locally without writing to disk."""
        ...

    def health_check(self) -> bool:
        """Return True if local TTS engine is ready."""
        ...


@runtime_checkable
class AudioDevicePort(Protocol):
    """Local entryway microphone/speaker device abstraction."""

    def is_connected(self) -> bool:
        """Return True if entryway audio hardware is attached and healthy."""
        ...

    def is_hardware_muted(self) -> bool:
        """Return True if physical hardware mute switch is engaged."""
        ...

    def read_chunk(self, num_frames: int = 320) -> bytes:
        """Read next PCM16 mono chunk from microphone RAM stream."""
        ...

    def write_playback_pcm(self, samples: bytes) -> None:
        """Play PCM16 mono audio bytes to local speaker."""
        ...


@runtime_checkable
class AudioPlaybackPort(Protocol):
    """Abstract playback port bridging Phase 5 safety prompts and Phase 6 WAV/TTS playback."""

    def play_cached(self, clip_id: str, fallback_text: str = "") -> PlaybackStatus:
        """Play a pre-cached local .wav prompt or fallback chime."""
        ...

    def play_chime(self, tone_hz: float = 659.25, duration_ms: float = 200.0) -> PlaybackStatus:
        """Play an in-memory deterministic chime tone."""
        ...

    def synthesize_stream(self, text: str, rate: float = 1.0) -> PlaybackStatus:
        """Synthesize spoken prompt via TTSProvider with automatic WAV/chime fallback."""
        ...

    def health_check(self) -> bool:
        """Return True if local audio output is operational."""
        ...


@runtime_checkable
class WakeWordDetector(Protocol):
    """Local RAM-only wake-word detection port."""

    def detect(self, ring_bytes: bytes | bytearray) -> bool:
        """Return True when wake word is detected in the bounded ring window."""
        ...


@runtime_checkable
class VADDetector(Protocol):
    """Local voice-activity detection port."""

    def is_speech(self, frame_bytes: bytes | bytearray) -> bool:
        """Return True when voice activity is present in a PCM16 frame."""
        ...
