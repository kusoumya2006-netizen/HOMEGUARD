"""Pre-cached local .wav bank, chime fallback, and AudioPlaybackPort adapter."""

from __future__ import annotations

import hashlib
import math
import struct
import wave
from pathlib import Path
from typing import Protocol

from homeguard.adapters.speech.models import AudioClipRef, PlaybackStatus
from homeguard.adapters.speech.ports import AudioDevicePort, TTSProvider


class _StaticPromptLike(Protocol):
    @property
    def clip_id(self) -> str: ...
    @property
    def message(self) -> str: ...
    @property
    def degraded(self) -> bool: ...
    @property
    def playback_mode(self) -> str: ...


def generate_chime_pcm(
    *,
    tone_hz: float = 659.25,
    duration_ms: float = 200.0,
    sample_rate_hz: int = 16_000,
) -> bytes:
    """Generate a deterministic PCM16 mono alert chime strictly in memory."""
    frame_count = max(1, int((duration_ms / 1000.0) * sample_rate_hz))
    buf = bytearray(frame_count * 2)
    for idx in range(frame_count):
        sample = int(8000 * math.sin(2.0 * math.pi * tone_hz * (idx / sample_rate_hz)))
        struct.pack_into("<h", buf, idx * 2, sample)
    return bytes(buf)


class PreCachedAudioBank:
    """Startup-verified local pre-cached .wav asset bank (never writes recorded audio)."""

    def __init__(self, asset_dir: Path | None = None) -> None:
        self._asset_dir = asset_dir
        self._clips: dict[str, tuple[AudioClipRef, bytes]] = {}
        if asset_dir is not None and asset_dir.is_dir():
            self.verify_and_load_directory(asset_dir)

    def verify_and_load_directory(self, asset_dir: Path) -> list[AudioClipRef]:
        """Load and verify PCM16 WAV assets from ``asset_dir``."""
        loaded: list[AudioClipRef] = []
        for wav_file in sorted(asset_dir.glob("*.wav")):
            clip_id = wav_file.stem
            try:
                raw_file = wav_file.read_bytes()
                digest = hashlib.sha256(raw_file).hexdigest()
                with wave.open(str(wav_file), "rb") as wf:
                    channels = wf.getnchannels()
                    sampwidth = wf.getsampwidth()
                    framerate = wf.getframerate()
                    n_frames = wf.getnframes()
                    frames = wf.readframes(n_frames)
                if channels < 1 or sampwidth != 2 or framerate <= 0 or n_frames < 1:
                    continue
                duration_ms = round((n_frames / float(framerate)) * 1000.0, 2)
                ref = AudioClipRef(
                    clip_id=clip_id,
                    file_name=wav_file.name,
                    sha256_hex=digest,
                    sample_rate_hz=framerate,
                    channels=channels,
                    sample_width_bytes=sampwidth,
                    duration_ms=duration_ms,
                    verified=True,
                )
                self._clips[clip_id] = (ref, frames)
                loaded.append(ref)
            except (OSError, wave.Error):
                continue
        return loaded

    def get_clip(self, clip_id: str) -> tuple[AudioClipRef, bytes] | None:
        return self._clips.get(clip_id)

    def list_clips(self) -> tuple[AudioClipRef, ...]:
        return tuple(ref for ref, _frames in self._clips.values())


class LocalAudioPlaybackAdapter:
    """Implements AudioPlaybackPort & StaticPromptPlayerPort via local WAV and chime."""

    def __init__(
        self,
        *,
        wav_bank: PreCachedAudioBank | None = None,
        tts_provider: TTSProvider | None = None,
        audio_device: AudioDevicePort | None = None,
    ) -> None:
        self._wav_bank = wav_bank or PreCachedAudioBank()
        self._tts_provider = tts_provider
        self._audio_device = audio_device
        self._static_history: list[_StaticPromptLike] = []
        self._playback_history: list[PlaybackStatus] = []

    @property
    def played_prompts(self) -> tuple[_StaticPromptLike, ...]:
        return tuple(self._static_history)

    @property
    def latest_prompt(self) -> _StaticPromptLike | None:
        return self._static_history[-1] if self._static_history else None

    @property
    def playback_history(self) -> tuple[PlaybackStatus, ...]:
        return tuple(self._playback_history)

    @property
    def wav_bank(self) -> PreCachedAudioBank:
        return self._wav_bank

    def _output_pcm_safe(self, pcm: bytes) -> None:
        if self._audio_device is not None and self._audio_device.is_connected():
            self._audio_device.write_playback_pcm(pcm)

    def play_cached(self, clip_id: str, fallback_text: str = "") -> PlaybackStatus:
        """Play verified pre-cached WAV clip, or fall back to chime tone if missing/corrupt."""
        loaded = self._wav_bank.get_clip(clip_id)
        if loaded is not None:
            ref, frames = loaded
            self._output_pcm_safe(frames)
            status = PlaybackStatus(
                clip_id=clip_id,
                mode="WAV_CACHE",
                message=fallback_text or f"[{clip_id}]",
                duration_ms=ref.duration_ms,
                degraded=False,
            )
            self._playback_history.append(status)
            return status
        return self.play_chime(fallback_text=fallback_text, clip_id=clip_id)

    def play_chime(
        self,
        tone_hz: float = 659.25,
        duration_ms: float = 200.0,
        *,
        fallback_text: str = "",
        clip_id: str = "chime_alert_v1",
    ) -> PlaybackStatus:
        """Synthesize and emit an in-memory chime fallback cleanly."""
        chime_pcm = generate_chime_pcm(tone_hz=tone_hz, duration_ms=duration_ms)
        self._output_pcm_safe(chime_pcm)
        status = PlaybackStatus(
            clip_id=clip_id,
            mode="CHIME_FALLBACK",
            message=fallback_text or "[chime]",
            duration_ms=duration_ms,
            degraded=True,
        )
        self._playback_history.append(status)
        return status

    def synthesize_stream(self, text: str, rate: float = 1.0) -> PlaybackStatus:
        """Synthesize speech locally via TTSProvider; fall back to chime if TTS fails."""
        if self._tts_provider is not None and self._tts_provider.health_check():
            try:
                pcm = self._tts_provider.synthesize_to_pcm(text, rate=rate)
                self._output_pcm_safe(pcm)
                duration_ms = round((len(pcm) / 32_000.0) * 1000.0, 2)
                status = PlaybackStatus(
                    clip_id="tts_stream",
                    mode="TTS_LOCAL",
                    message=text,
                    duration_ms=duration_ms,
                    degraded=False,
                )
                self._playback_history.append(status)
                return status
            except Exception:
                pass
        return self.play_chime(fallback_text=text, clip_id="tts_fallback_chime")

    def play_static(self, prompt: _StaticPromptLike) -> None:
        """Implement Phase 5 StaticPromptPlayerPort via pre-cached WAV or chime fallback."""
        self._static_history.append(prompt)
        loaded = self._wav_bank.get_clip(prompt.clip_id)
        if loaded is not None:
            self.play_cached(prompt.clip_id, fallback_text=prompt.message)
        elif prompt.degraded:
            self.play_chime(
                tone_hz=392.0,
                duration_ms=250.0,
                fallback_text=prompt.message,
                clip_id=prompt.clip_id,
            )
        else:
            self.synthesize_stream(prompt.message)

    def health_check(self) -> bool:
        if self._audio_device is not None:
            return self._audio_device.is_connected()
        return True
