"""Focused privacy, buffer zeroization, WAV fallback, and local AI tests (Phase 6)."""

from __future__ import annotations

from pathlib import Path

import pytest
from speech_worker import SpeechWorkerService

from homeguard.adapters.ai import (
    DeterministicIntentClassifier,
    IntentType,
    LLMProviderError,
    LocalLoopbackLLMProvider,
    validate_loopback_endpoint,
)
from homeguard.adapters.speech import (
    AudioBufferCapacityError,
    AudioBufferZeroizedError,
    LocalAudioPlaybackAdapter,
    PreCachedAudioBank,
    SimulatedAudioDeviceDriver,
    SimulatedSTTProvider,
    SimulatedTTSProvider,
    SimulatedWakeWordDetector,
    UtteranceRamBuffer,
    WakeWordRingBuffer,
)
from homeguard.domain.enums import MicState


def test_mic_state_zeroization_orphan_watchdog_and_zero_disk_audio(tmp_path: Path) -> None:
    fake_sec = 100.0
    device = SimulatedAudioDeviceDriver()
    stt = SimulatedSTTProvider()
    tts = SimulatedTTSProvider()
    wake = SimulatedWakeWordDetector()
    wav_dir = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "audio"
    bank = PreCachedAudioBank(wav_dir)
    playback = LocalAudioPlaybackAdapter(wav_bank=bank, tts_provider=tts, audio_device=device)
    turn_buf = UtteranceRamBuffer(
        watchdog_timeout_seconds=35.0,
        monotonic_sec_fn=lambda: fake_sec,
    )
    ring_buf = WakeWordRingBuffer(max_seconds=2.0)

    worker = SpeechWorkerService(
        stt_provider=stt,
        playback_port=playback,
        intent_provider=DeterministicIntentClassifier(),
        device_port=device,
        wake_detector=wake,
        wake_ring=ring_buf,
        turn_buffer=turn_buf,
        zero_transcript_mode=True,
        retain_emergency_trigger_phrase_opt_in=False,
    )

    # Outside window -> CAPTURE_INACTIVE
    assert worker.sync_window_state(window_or_session_active=False) == MicState.CAPTURE_INACTIVE
    assert worker.poll_wakeword_chunk(b"\x01\x02" * 160) is False

    # Window open -> STANDBY_WAKEWORD -> wake detected -> ACTIVE_LISTENING
    assert worker.sync_window_state(window_or_session_active=True) == MicState.STANDBY_WAKEWORD
    wake.trigger_next()
    assert worker.poll_wakeword_chunk(b"\x01\x02" * 160) is True
    assert worker.mic_controller.state == MicState.ACTIVE_LISTENING

    # Process speech turn -> STT returns text, buffer immediately zeroized, Zero-Transcript holds.
    stt.queue_transcript("all done", confidence=0.95)
    before_tmp = set(tmp_path.iterdir())
    turn = worker.process_ram_turn(
        b"\x11\x22" * 400,
        step_title="Wash your hands",
        window_or_session_active=True,
    )
    assert set(tmp_path.iterdir()) == before_tmp
    assert turn.buffer_zeroized is True
    assert turn_buf.is_zeroized is True
    with pytest.raises(AudioBufferZeroizedError):
        turn_buf.read_active_view()
    assert turn.retained_text_nullable is None
    assert turn.intent is not None
    assert turn.intent.intent == IntentType.COMPLETE_STEP
    assert turn.intent.claimed_step_completed is True

    # Hardware mute immediately sets HARDWARE_MUTED & zeroizes ring buffer.
    ring_buf.append_frames(b"\x55\x66" * 100)
    device.set_hardware_muted(True)
    snap = worker.mic_snapshot()
    assert snap.mic_state == MicState.HARDWARE_MUTED
    assert ring_buf.is_zeroized() is True
    device.set_hardware_muted(False)
    worker.mic_controller.release_hardware_mute(window_open=True)

    # 35s orphan watchdog zeroizes stuck utterance buffer when STT hangs.
    turn_buf.write_frames(b"\x33\x44" * 200)
    assert worker.enforce_orphan_watchdog(now_sec=134.9) is False
    assert worker.enforce_orphan_watchdog(now_sec=135.0) is True
    assert turn_buf.is_zeroized is True

    # Bounded 30s utterance buffer refuses unbounded writes.
    with pytest.raises(AudioBufferCapacityError):
        turn_buf.write_frames(b"\x01" * (turn_buf.capacity_bytes + 2))


def test_wav_cache_chime_fallback_and_zero_transcript_emergency_opt_in() -> None:
    wav_dir = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "audio"
    bank = PreCachedAudioBank(wav_dir)
    assert bank.get_clip("emergency_active_v1") is not None
    assert bank.get_clip("arrival_greeting_v1") is not None

    tts = SimulatedTTSProvider(healthy=False)
    device = SimulatedAudioDeviceDriver()
    playback = LocalAudioPlaybackAdapter(wav_bank=bank, tts_provider=tts, audio_device=device)

    # Cached WAV succeeds even when TTS crashes.
    wav_status = playback.play_cached("emergency_active_v1", fallback_text="Emergency")
    assert wav_status.mode == "WAV_CACHE"
    assert wav_status.degraded is False

    # Missing WAV + dead TTS falls back cleanly to in-memory chime synthesis.
    chime_status = playback.synthesize_stream("Wash your hands")
    assert chime_status.mode == "CHIME_FALLBACK"
    assert chime_status.degraded is True
    assert len(device.played_pcm_chunks) == 2

    # Opt-in emergency phrase retention works ONLY for emergency-flagged turns.
    stt = SimulatedSTTProvider()
    worker = SpeechWorkerService(
        stt_provider=stt,
        playback_port=playback,
        intent_provider=DeterministicIntentClassifier(),
        device_port=device,
        zero_transcript_mode=True,
        retain_emergency_trigger_phrase_opt_in=True,
    )
    stt.queue_transcript("all done")
    normal_turn = worker.process_ram_turn(b"\x10\x20" * 100, is_emergency_active=False)
    assert normal_turn.retained_text_nullable is None

    stt.queue_transcript("there is a fire")
    emg_turn = worker.process_ram_turn(b"\x10\x20" * 100, is_emergency_active=True)
    assert emg_turn.retained_text_nullable == "there is a fire"

    # Mic disconnect reports AUDIO_FAULT cleanly.
    device.set_connected(False)
    fault_res = worker.process_ram_turn(b"\x10\x20" * 100)
    assert fault_res.mic_state == MicState.AUDIO_FAULT
    assert fault_res.degraded is True


def test_local_llm_rejects_remote_endpoints_and_falls_back_deterministically() -> None:
    with pytest.raises(LLMProviderError):
        validate_loopback_endpoint("https://api.openai.com/v1")
    with pytest.raises(LLMProviderError):
        validate_loopback_endpoint("http://192.168.1.50:8080")
    assert validate_loopback_endpoint("http://127.0.0.1:8080/") == "http://127.0.0.1:8080"

    llm = LocalLoopbackLLMProvider(enabled=False)
    ambiguous = llm.classify_intent("Wash your hands", "maybe later")
    assert ambiguous.intent == IntentType.AMBIGUOUS
    assert ambiguous.claimed_step_completed is False

    completed = llm.classify_intent("Wash your hands", "I finished washing my hands")
    assert completed.intent == IntentType.COMPLETE_STEP
    assert completed.claimed_step_completed is True
