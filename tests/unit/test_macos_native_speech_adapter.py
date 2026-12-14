from __future__ import annotations

import asyncio
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from speech_worker import SpeechWorkerService

from homeguard.adapters.ai import DeterministicIntentClassifier
from homeguard.adapters.door import (
    AdapterHealthState,
    DoorEvent,
    DoorEventType,
    DoorPhysicalState,
)
from homeguard.adapters.speech import (
    AudioHardwareFaultError,
    LocalAudioPlaybackAdapter,
    MacOSNativeSTTProvider,
    PreCachedAudioBank,
    SimulatedAudioDeviceDriver,
    SimulatedSTTProvider,
    SimulatedTTSProvider,
    TranscriptResult,
    UtteranceRamBuffer,
    WakeWordRingBuffer,
)
from homeguard.adapters.speech.macos_native import _zeroize_bytearray
from homeguard.app import create_app
from homeguard.config.logging import configure_logging
from homeguard.config.settings import (
    AdaptersSettings,
    AppSettings,
    HomeguardSettings,
    PersistenceSettings,
    TaskDefaultsSettings,
)
from homeguard.domain.enums import EnvironmentMode, MicState, Role, VerificationStatus
from homeguard.orchestrator import ArrivalController
from homeguard.persistence import (
    DevLocalKeyProvider,
    PrimaryWriterCoordinator,
    SessionRepository,
    apply_migrations,
    open_encrypted_connection,
)
from homeguard.tasks import (
    DeterministicRoutineRunner,
    VoiceTaskCoordinator,
    build_demo_task_specs,
)


class _FakeProcess:
    def __init__(
        self,
        *,
        returncode: int | None = 0,
        stdout: bytes = b"",
        stderr: bytes = b"",
        raise_on_communicate: Exception | None = None,
        on_communicate: Any = None,
    ) -> None:
        self.returncode = returncode
        self._stdout = stdout
        self._stderr = stderr
        self._raise_on_communicate = raise_on_communicate
        self._on_communicate = on_communicate
        self.killed = False
        self.waited = False
        self.received_input: bytes | None = None
        self.received_timeout: float | None = None

    def communicate(
        self,
        input: bytes | None = None,
        timeout: float | None = None,
    ) -> tuple[bytes, bytes]:
        self.received_input = input
        self.received_timeout = timeout
        if self._on_communicate is not None:
            self._on_communicate(self)
        if self._raise_on_communicate is not None:
            raise self._raise_on_communicate
        return self._stdout, self._stderr

    def kill(self) -> None:
        self.killed = True
        if self.returncode is None:
            self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        _ = timeout
        self.waited = True
        return self.returncode if self.returncode is not None else -9


def test_default_settings_keep_simulator_provider() -> None:
    cfg = HomeguardSettings()
    assert cfg.adapters.speech_provider == "simulator"
    assert cfg.adapters.macos_speech_binary_path is None
    assert cfg.adapters.macos_speech_timeout_sec == 15.0
    assert cfg.adapters.macos_speech_fallback_to_simulator is True


def test_empty_odd_oversized_and_zeroization() -> None:
    spawned: list[list[str]] = []

    def spawner(args: list[str], *, env: dict[str, str]) -> _FakeProcess:
        _ = env
        spawned.append(args)
        return _FakeProcess()

    stt = MacOSNativeSTTProvider(
        binary_path=Path("/usr/local/bin/homeguard-macos-speech"),
        platform_name="darwin",
        spawner=spawner,
    )

    empty_res = stt.transcribe(b"")
    assert empty_res == TranscriptResult(
        text="",
        language="en-US",
        confidence=0.0,
        duration_ms=0.0,
        degraded=False,
    )
    assert spawned == []

    with pytest.raises(AudioHardwareFaultError, match="MACOS_INVALID_AUDIO_INPUT"):
        stt.transcribe(b"\x01\x02\x03")

    with pytest.raises(AudioHardwareFaultError, match="MACOS_INVALID_AUDIO_INPUT"):
        stt.transcribe(b"\x01" * (30 * 32_000 + 2))

    tmp = bytearray(b"\x11\x22\x33\x44")
    _zeroize_bytearray(tmp)
    assert len(tmp) == 0


def test_macos_native_success_health_permission_crash_timeout_and_cancel(
    tmp_path: Path,
) -> None:
    seen_envs: list[dict[str, str]] = []
    procs: list[_FakeProcess] = []
    mode_to_proc: dict[str, _FakeProcess] = {}

    def spawner(args: list[str], *, env: dict[str, str]) -> _FakeProcess:
        seen_envs.append(env)
        mode_idx = args.index("--mode") + 1
        mode = args[mode_idx]
        proc = mode_to_proc[mode]
        procs.append(proc)
        return proc

    stt = MacOSNativeSTTProvider(
        binary_path=tmp_path / "homeguard-macos-speech",
        timeout_sec=5.0,
        platform_name="darwin",
        spawner=spawner,
    )

    # 1. Health check OK vs degraded
    mode_to_proc["health"] = _FakeProcess(
        stdout=json.dumps({"ok": True, "supportsOnDevice": True}).encode("utf-8")
    )
    assert stt.health_check() is True
    assert seen_envs[-1] == {"PATH": "/usr/bin:/bin"}

    mode_to_proc["health"] = _FakeProcess(
        stdout=json.dumps({"ok": True, "supportsOnDevice": False}).encode("utf-8")
    )
    assert stt.health_check() is False

    # 2. Recognition success (returns transcript cleanly, exact stdin PCM bytes delivered)
    payload = b"\x10\x00" * 1_600  # 100 ms at 16 kHz PCM16 mono
    mode_to_proc["transcribe-pcm16"] = _FakeProcess(
        stdout=json.dumps(
            {
                "ok": True,
                "text": "Yes, I have.",
                "language": "en-US",
                "confidence": 0.93,
                "durationMs": 100.0,
                "degraded": False,
                "partialCount": 1,
                "finalCount": 1,
                "timedOut": False,
                "cancelled": False,
            }
        ).encode("utf-8")
    )
    res = stt.transcribe(payload)
    assert res.text == "Yes, I have."
    assert res.confidence == 0.93
    assert res.duration_ms == 100.0
    assert res.degraded is False
    assert procs[-1].received_input == payload

    # 3. Permission denial fails closed
    mode_to_proc["transcribe-pcm16"] = _FakeProcess(
        stdout=json.dumps(
            {"ok": False, "errorCode": "MACOS_SPEECH_PERMISSION_DENIED"}
        ).encode("utf-8")
    )
    with pytest.raises(AudioHardwareFaultError, match="MACOS_SPEECH_PERMISSION_DENIED"):
        stt.transcribe(payload)

    # 4. Subprocess crash fails closed
    mode_to_proc["transcribe-pcm16"] = _FakeProcess(returncode=139, stdout=b"")
    with pytest.raises(AudioHardwareFaultError, match="MACOS_SPEECH_PROCESS_FAILED"):
        stt.transcribe(payload)

    # 5. Timeout kills and reaps subprocess cleanly
    timeout_proc = _FakeProcess(
        returncode=None,
        raise_on_communicate=subprocess.TimeoutExpired(cmd="swift", timeout=5.0),
    )
    mode_to_proc["transcribe-pcm16"] = timeout_proc
    with pytest.raises(AudioHardwareFaultError, match="MACOS_SPEECH_TIMEOUT"):
        stt.transcribe(payload)
    assert timeout_proc.killed is True
    assert timeout_proc.waited is True

    # 6. Cancellation kills running subprocess and requires reset_cancellation()
    def _trigger_cancel(proc: _FakeProcess) -> None:
        _ = proc
        stt.cancel()

    cancel_proc = _FakeProcess(returncode=None, on_communicate=_trigger_cancel, stdout=b"{}")
    mode_to_proc["transcribe-pcm16"] = cancel_proc
    with pytest.raises(AudioHardwareFaultError, match="MACOS_SPEECH_CANCELLED"):
        stt.transcribe(payload)
    assert cancel_proc.killed is True
    stt.reset_cancellation()

    # 7. Non-macOS host returns unhealthy and fails closed
    linux_stt = MacOSNativeSTTProvider(
        binary_path=tmp_path / "homeguard-macos-speech",
        platform_name="linux",
        spawner=spawner,
    )
    assert linux_stt.health_check() is False
    with pytest.raises(AudioHardwareFaultError, match="MACOS_SPEECH_UNAVAILABLE"):
        linux_stt.transcribe(payload)


def test_simulator_fallback_and_zero_leakage_through_voice_fsm(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO")
    canary = "canary-macos-child-secret-9921 yes i have"

    # A) Fallback simulator produces degraded TranscriptResult on subprocess failure
    sim_fb = SimulatedSTTProvider()
    sim_fb.queue_transcript("yes, i have.", confidence=0.9)
    crashing_proc = _FakeProcess(returncode=1, stdout=b"")
    native_with_fb = MacOSNativeSTTProvider(
        binary_path=tmp_path / "homeguard-macos-speech",
        platform_name="darwin",
        fallback_provider=sim_fb,
        spawner=lambda args, env: crashing_proc,
    )
    fb_res = native_with_fb.transcribe(b"\x01\x02" * 320)
    assert fb_res.degraded is True
    assert fb_res.text == "yes, i have."

    # B) Full SpeechWorkerService + VoiceTaskCoordinator + Deterministic FSM safety check
    data_dir = tmp_path / "db_dir"
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    db_path = data_dir / "homeguard.db"
    key_provider = DevLocalKeyProvider(
        environment=EnvironmentMode.TEST,
        metadata_state_dir=data_dir / "state",
    )
    writer = PrimaryWriterCoordinator()
    conn = open_encrypted_connection(db_path, key_provider.get_primary_dek())
    try:
        apply_migrations(conn)
    finally:
        conn.close()

    repo = SessionRepository(db_path=db_path, key_provider=key_provider, writer_coordinator=writer)
    demo_tasks = build_demo_task_specs(
        (
            "Put your backpack in its place",
            "Wash your hands",
            "Drink some water",
        )
    )
    runner = DeterministicRoutineRunner(repo, demo_tasks=demo_tasks)
    arrival = ArrivalController(repository=repo, routine_runner=runner)
    arrival.initialize()

    async def _run_voice_flow() -> None:
        door_res = await arrival.handle_door_event(
            DoorEvent(
                event_id="evt-macos-1",
                occurred_at_utc=datetime.now(tz=UTC),
                door_id="front_door",
                event_type=DoorEventType.DOOR_OPENED,
                door_state=DoorPhysicalState.OPEN,
                sequence_no=1,
                source_adapter="simulator-door-1",
                health_state=AdapterHealthState.HEALTHY,
                external_event_id="ext-macos-1",
            )
        )
        assert door_res.session is not None
        await arrival.confirm_arrival_by_child(
            session_id=door_res.session.id,
            confirmation_source="voice_test",
        )

        canary_proc = _FakeProcess(
            stdout=json.dumps(
                {
                    "ok": True,
                    "text": canary,
                    "language": "en-US",
                    "confidence": 0.96,
                    "durationMs": 500.0,
                    "degraded": False,
                }
            ).encode("utf-8")
        )
        native_stt = MacOSNativeSTTProvider(
            binary_path=tmp_path / "homeguard-macos-speech",
            platform_name="darwin",
            spawner=lambda args, env: canary_proc,
        )
        audio_dev = SimulatedAudioDeviceDriver()
        playback = LocalAudioPlaybackAdapter(
            wav_bank=PreCachedAudioBank(),
            tts_provider=SimulatedTTSProvider(),
            audio_device=audio_dev,
        )
        turn_buf = UtteranceRamBuffer()
        worker = SpeechWorkerService(
            stt_provider=native_stt,
            playback_port=playback,
            intent_provider=DeterministicIntentClassifier(),
            device_port=audio_dev,
            wake_ring=WakeWordRingBuffer(),
            turn_buffer=turn_buf,
            zero_transcript_mode=True,
        )
        voice = VoiceTaskCoordinator(arrival_controller=arrival, speech_worker=worker)

        outcome = await voice.process_voice_turn(b"\x11\x22" * 400)
        assert outcome.status == "child_reported_completed"
        assert outcome.verification_status == VerificationStatus.CHILD_REPORTED
        assert outcome.verification_status.value not in (
            VerificationStatus.SENSOR_VERIFIED.value,
            VerificationStatus.PARENT_VERIFIED.value,
        )
        assert outcome.buffer_zeroized is True
        assert turn_buf.is_zeroized is True
        assert worker.mic_snapshot().mic_state != MicState.AUDIO_FAULT

        # Confirm arrival identity stays CHILD_SELF_CONFIRMED (voice never upgrades parent identity)
        status_view = await arrival.get_status()
        assert status_view.session is not None
        assert status_view.session.arrival_status.value == "CHILD_SELF_CONFIRMED"

    asyncio.run(_run_voice_flow())

    # Verify zero canary transcript and zero audio leaked into structured logs
    stderr_out = capsys.readouterr().err
    assert "canary-macos-child-secret-9921" not in stderr_out
    assert canary not in stderr_out
    assert "Yes, I have." not in stderr_out

    # Keep default PersistenceSettings / TaskDefaultsSettings / Role referenced cleanly
    _ = (PersistenceSettings, TaskDefaultsSettings, Role)


def test_app_composition_defaults_to_simulator_and_supports_opt_in_macos_adapter(
    tmp_path: Path,
) -> None:
    from fastapi.testclient import TestClient

    default_app = create_app(
        HomeguardSettings(
            app=AppSettings(environment=EnvironmentMode.TEST),
            persistence=PersistenceSettings(
                data_dir=tmp_path / "default_sim",
                storage_monitor_enabled=False,
            ),
        )
    )
    with TestClient(default_app):
        assert isinstance(default_app.state.stt_provider, SimulatedSTTProvider)

    opt_in_app = create_app(
        HomeguardSettings(
            app=AppSettings(environment=EnvironmentMode.TEST),
            persistence=PersistenceSettings(
                data_dir=tmp_path / "opt_in_macos",
                storage_monitor_enabled=False,
            ),
            adapters=AdaptersSettings(
                speech_provider="macos_native",
                macos_speech_binary_path=tmp_path / "missing-binary",
                macos_speech_fallback_to_simulator=True,
            ),
        )
    )
    with TestClient(opt_in_app):
        assert isinstance(opt_in_app.state.stt_provider, MacOSNativeSTTProvider)
        degraded = opt_in_app.state.stt_provider.transcribe(b"\x01\x02" * 320)
        assert degraded.degraded is True
        assert degraded.text == ""
