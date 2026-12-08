"""Models and exceptions for local RAM-only speech, audio buffers, and playback."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from homeguard.domain.enums import MicState


class SpeechAdapterError(Exception):
    """Base error raised by local speech, microphone, buffer, or playback components."""


class AudioBufferZeroizedError(SpeechAdapterError):
    """Raised when attempting to read from a zeroized RAM audio buffer."""


class AudioHardwareFaultError(SpeechAdapterError):
    """Raised when audio capture/playback device enters AUDIO_FAULT or HARDWARE_MUTED."""


class AudioBufferCapacityError(SpeechAdapterError):
    """Raised when an audio write exceeds the bounded RAM allocation."""


@dataclass(frozen=True, slots=True)
class TranscriptResult:
    """Output produced strictly locally by an STTProvider."""

    text: str
    language: str
    confidence: float
    duration_ms: float
    degraded: bool = False


@dataclass(frozen=True, slots=True)
class AudioClipRef:
    """Metadata and SHA-256 verification digest of a local pre-cached .wav asset."""

    clip_id: str
    file_name: str
    sha256_hex: str
    sample_rate_hz: int
    channels: int
    sample_width_bytes: int
    duration_ms: float
    verified: bool


@dataclass(frozen=True, slots=True)
class PlaybackStatus:
    """Outcome of playing a static prompt, pre-cached WAV, or chime fallback."""

    clip_id: str
    mode: Literal["WAV_CACHE", "CHIME_FALLBACK", "TTS_LOCAL", "DEGRADED_STATIC"]
    message: str
    duration_ms: float
    degraded: bool


@dataclass(frozen=True, slots=True)
class MicStatusSnapshot:
    """Current 6-state entryway microphone privacy state and LED indicator."""

    mic_state: MicState
    led_indicator: str
    hardware_muted: bool
    capture_active: bool
    updated_at_utc: datetime
    fault_code: str | None = None
