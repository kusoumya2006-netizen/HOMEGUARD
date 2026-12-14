"""Native macOS on-device STT subprocess bridge implementing STTProvider (16 kHz PCM16 mono)."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Protocol

from homeguard.adapters.speech.buffers import (
    BYTES_PER_SECOND,
    MAX_UTTERANCE_SECONDS,
)
from homeguard.adapters.speech.models import AudioHardwareFaultError, TranscriptResult
from homeguard.adapters.speech.ports import STTProvider
from homeguard.config.logging import log_diagnostic

logger = logging.getLogger(__name__)

_MAX_PCM16_BYTES = int(MAX_UTTERANCE_SECONDS) * BYTES_PER_SECOND
_MAX_STDOUT_BYTES = 65_536


class SubprocessHandlePort(Protocol):
    """Minimal process handle interface enabling mocked subprocess failure/timeout testing."""

    @property
    def returncode(self) -> int | None: ...

    def communicate(
        self, input: bytes | None = None, timeout: float | None = None
    ) -> tuple[bytes, bytes]: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


class SubprocessSpawnerPort(Protocol):
    """Callable factory creating a SubprocessHandlePort without invoking shell."""

    def __call__(
        self,
        args: list[str],
        *,
        env: dict[str, str],
    ) -> SubprocessHandlePort: ...


def _default_popen_spawner(args: list[str], *, env: dict[str, str]) -> SubprocessHandlePort:
    return subprocess.Popen(
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        shell=False,
        env=env,
    )


def _zeroize_bytearray(buf: bytearray) -> None:
    if buf:
        buf[:] = b"\x00" * len(buf)
        buf.clear()


class MacOSNativeSTTProvider:
    """STTProvider executing Apple on-device Speech in an isolated stdio subprocess.

    Privacy & boundary invariants:
    - Communicates strictly over stdin/stdout pipes (`shell=False`, zero temp files).
    - Sends raw 16 kHz PCM16 mono RAM bytes on stdin and zeroizes temporary RAM buffers.
    - Never logs audio bytes, transcripts, or subprocess stdout/stderr text.
    - Enforces bounded subprocess timeouts (< 35 s watchdog) and reaps killed processes.
    - Optionally delegates to a simulator fallback provider if configured.
    """

    def __init__(
        self,
        *,
        binary_path: Path | None,
        locale: str = "en-US",
        timeout_sec: float = 15.0,
        fallback_provider: STTProvider | None = None,
        platform_name: str | None = None,
        spawner: SubprocessSpawnerPort | None = None,
    ) -> None:
        self._binary_path = binary_path
        self._locale = locale
        self._timeout_sec = max(1.0, min(float(timeout_sec), 30.0))
        self._fallback = fallback_provider
        self._platform_name = platform_name or sys.platform
        self._spawner: SubprocessSpawnerPort = spawner or _default_popen_spawner
        self._proc_lock = threading.Lock()
        self._active_proc: SubprocessHandlePort | None = None
        self._cancel_event = threading.Event()

    def _is_binary_usable(self) -> bool:
        if self._platform_name != "darwin" or self._binary_path is None:
            return False
        if self._spawner is not _default_popen_spawner:
            return True
        return self._binary_path.is_file() and os.access(self._binary_path, os.X_OK)

    def cancel(self) -> None:
        """Terminate any in-flight recognition subprocess cleanly."""
        self._cancel_event.set()
        with self._proc_lock:
            proc = self._active_proc
        if proc is not None:
            try:
                proc.kill()
                proc.wait(timeout=1.0)
            except Exception:
                pass

    def reset_cancellation(self) -> None:
        """Clear cancellation latch before starting a new independent turn."""
        self._cancel_event.clear()

    def _fallback_or_raise(
        self,
        *,
        error_code: str,
        payload_bytes: bytes | bytearray,
        initial_prompt: str,
    ) -> TranscriptResult:
        log_diagnostic(
            logger,
            logging.WARNING,
            "speech_turn_processed",
            fields={"outcome": "degraded", "error_code": error_code},
        )
        if self._fallback is not None:
            fb_res = self._fallback.transcribe(payload_bytes, initial_prompt=initial_prompt)
            return TranscriptResult(
                text=fb_res.text,
                language=fb_res.language,
                confidence=fb_res.confidence,
                duration_ms=fb_res.duration_ms,
                degraded=True,
            )
        raise AudioHardwareFaultError(error_code)

    def health_check(self) -> bool:
        """Verify local macOS speech binary capability metadata cleanly."""
        if not self._is_binary_usable() or self._binary_path is None:
            return False
        proc: SubprocessHandlePort | None = None
        try:
            proc = self._spawner(
                [
                    str(self._binary_path),
                    "--mode",
                    "health",
                    "--locale",
                    self._locale,
                ],
                env={"PATH": "/usr/bin:/bin"},
            )
            raw_out, _ = proc.communicate(input=b"", timeout=min(self._timeout_sec, 3.0))
            if proc.returncode != 0 or len(raw_out) > _MAX_STDOUT_BYTES:
                return False
            parsed = json.loads(raw_out.decode("utf-8"))
            if not isinstance(parsed, dict):
                return False
            return bool(parsed.get("ok") and parsed.get("supportsOnDevice"))
        except Exception:
            if proc is not None:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
            return False

    def transcribe(
        self,
        buffer_bytes: bytes | bytearray,
        initial_prompt: str = "",
    ) -> TranscriptResult:
        """Transcribe bounded 16 kHz PCM16 mono RAM bytes via macOS on-device Speech subprocess."""
        _ = initial_prompt
        byte_len = len(buffer_bytes)
        if byte_len == 0:
            return TranscriptResult(
                text="",
                language=self._locale,
                confidence=0.0,
                duration_ms=0.0,
                degraded=False,
            )
        if byte_len % 2 != 0 or byte_len > _MAX_PCM16_BYTES:
            return self._fallback_or_raise(
                error_code="MACOS_INVALID_AUDIO_INPUT",
                payload_bytes=b"",
                initial_prompt=initial_prompt,
            )

        if self._cancel_event.is_set():
            return self._fallback_or_raise(
                error_code="MACOS_SPEECH_CANCELLED",
                payload_bytes=buffer_bytes,
                initial_prompt=initial_prompt,
            )

        if not self._is_binary_usable() or self._binary_path is None:
            return self._fallback_or_raise(
                error_code="MACOS_SPEECH_UNAVAILABLE",
                payload_bytes=buffer_bytes,
                initial_prompt=initial_prompt,
            )

        mutable_copy = bytearray(buffer_bytes)
        proc: SubprocessHandlePort | None = None
        try:
            proc = self._spawner(
                [
                    str(self._binary_path),
                    "--mode",
                    "transcribe-pcm16",
                    "--locale",
                    self._locale,
                    "--timeout-sec",
                    f"{self._timeout_sec:.2f}",
                ],
                env={"PATH": "/usr/bin:/bin"},
            )
            with self._proc_lock:
                self._active_proc = proc

            raw_out, _raw_err = proc.communicate(
                input=bytes(mutable_copy),
                timeout=self._timeout_sec,
            )
            _zeroize_bytearray(mutable_copy)

            if self._cancel_event.is_set():
                return self._fallback_or_raise(
                    error_code="MACOS_SPEECH_CANCELLED",
                    payload_bytes=buffer_bytes,
                    initial_prompt=initial_prompt,
                )

            if proc.returncode != 0 or not raw_out or len(raw_out) > _MAX_STDOUT_BYTES:
                return self._fallback_or_raise(
                    error_code="MACOS_SPEECH_PROCESS_FAILED",
                    payload_bytes=buffer_bytes,
                    initial_prompt=initial_prompt,
                )

            parsed: Any = json.loads(raw_out.decode("utf-8"))
            if not isinstance(parsed, dict):
                return self._fallback_or_raise(
                    error_code="MACOS_SPEECH_BAD_RESPONSE",
                    payload_bytes=buffer_bytes,
                    initial_prompt=initial_prompt,
                )

            if not bool(parsed.get("ok")):
                err_tag = str(parsed.get("errorCode") or "MACOS_SPEECH_RECOGNITION_FAILED")
                return self._fallback_or_raise(
                    error_code=err_tag,
                    payload_bytes=buffer_bytes,
                    initial_prompt=initial_prompt,
                )

            duration_ms = float(
                parsed.get("durationMs")
                or round((byte_len / float(BYTES_PER_SECOND)) * 1000.0, 2)
            )
            confidence = float(parsed.get("confidence") or 0.0)
            text_val = str(parsed.get("text") or "")
            lang_val = str(parsed.get("language") or self._locale)
            degraded_val = bool(parsed.get("degraded", False))

            log_diagnostic(
                logger,
                logging.INFO,
                "speech_turn_processed",
                fields={
                    "outcome": "succeeded" if not degraded_val else "degraded",
                    "duration_ms": duration_ms,
                },
            )
            return TranscriptResult(
                text=text_val,
                language=lang_val,
                confidence=max(0.0, min(1.0, confidence)),
                duration_ms=duration_ms,
                degraded=degraded_val,
            )

        except subprocess.TimeoutExpired:
            if proc is not None:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
            return self._fallback_or_raise(
                error_code="MACOS_SPEECH_TIMEOUT",
                payload_bytes=buffer_bytes,
                initial_prompt=initial_prompt,
            )
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
            return self._fallback_or_raise(
                error_code="MACOS_SPEECH_IPC_ERROR",
                payload_bytes=buffer_bytes,
                initial_prompt=initial_prompt,
            )
        finally:
            _zeroize_bytearray(mutable_copy)
            with self._proc_lock:
                if self._active_proc is proc:
                    self._active_proc = None
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
