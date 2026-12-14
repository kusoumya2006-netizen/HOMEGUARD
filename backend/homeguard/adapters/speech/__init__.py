"""Local RAM-only speech, mic privacy, WAV cache, and TTS/STT ports & simulators."""

from homeguard.adapters.speech.buffers import (
    BYTES_PER_SECOND,
    MAX_UTTERANCE_SECONDS,
    MAX_WAKEWORD_RING_SECONDS,
    ORPHAN_WATCHDOG_TIMEOUT_SEC,
    SAMPLE_RATE_HZ,
    SAMPLE_WIDTH_BYTES,
    UtteranceRamBuffer,
    WakeWordRingBuffer,
)
from homeguard.adapters.speech.macos_native import MacOSNativeSTTProvider
from homeguard.adapters.speech.mic_controller import MicStateController
from homeguard.adapters.speech.models import (
    AudioBufferCapacityError,
    AudioBufferZeroizedError,
    AudioClipRef,
    AudioHardwareFaultError,
    MicStatusSnapshot,
    PlaybackStatus,
    SpeechAdapterError,
    TranscriptResult,
)
from homeguard.adapters.speech.playback import (
    LocalAudioPlaybackAdapter,
    PreCachedAudioBank,
    generate_chime_pcm,
)
from homeguard.adapters.speech.ports import (
    AudioDevicePort,
    AudioPlaybackPort,
    STTProvider,
    TTSProvider,
    VADDetector,
    WakeWordDetector,
)
from homeguard.adapters.speech.providers import (
    SimulatedAudioDeviceDriver,
    SimulatedSTTProvider,
    SimulatedTTSProvider,
    SimulatedVADDetector,
    SimulatedWakeWordDetector,
)

__all__ = [
    "AudioBufferCapacityError",
    "AudioBufferZeroizedError",
    "AudioClipRef",
    "AudioDevicePort",
    "AudioHardwareFaultError",
    "AudioPlaybackPort",
    "BYTES_PER_SECOND",
    "LocalAudioPlaybackAdapter",
    "MAX_UTTERANCE_SECONDS",
    "MAX_WAKEWORD_RING_SECONDS",
    "MacOSNativeSTTProvider",
    "MicStateController",
    "MicStatusSnapshot",
    "ORPHAN_WATCHDOG_TIMEOUT_SEC",
    "PlaybackStatus",
    "PreCachedAudioBank",
    "SAMPLE_RATE_HZ",
    "SAMPLE_WIDTH_BYTES",
    "STTProvider",
    "SimulatedAudioDeviceDriver",
    "SimulatedSTTProvider",
    "SimulatedTTSProvider",
    "SimulatedVADDetector",
    "SimulatedWakeWordDetector",
    "SpeechAdapterError",
    "TTSProvider",
    "TranscriptResult",
    "UtteranceRamBuffer",
    "VADDetector",
    "WakeWordDetector",
    "WakeWordRingBuffer",
    "generate_chime_pcm",
]
