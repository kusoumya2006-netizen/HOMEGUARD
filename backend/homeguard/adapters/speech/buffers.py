"""Bounded RAM-only audio buffers with explicit zeroization and 35s orphan watchdog."""

from __future__ import annotations

import time
from collections.abc import Callable

from homeguard.adapters.speech.models import (
    AudioBufferCapacityError,
    AudioBufferZeroizedError,
)

SAMPLE_RATE_HZ = 16_000
SAMPLE_WIDTH_BYTES = 2
BYTES_PER_SECOND = SAMPLE_RATE_HZ * SAMPLE_WIDTH_BYTES
MAX_WAKEWORD_RING_SECONDS = 2.0
MAX_UTTERANCE_SECONDS = 30.0
ORPHAN_WATCHDOG_TIMEOUT_SEC = 35.0


class WakeWordRingBuffer:
    """Bounded <= 2.0 s circular RAM buffer for local wake-word scanning."""

    def __init__(
        self,
        *,
        max_seconds: float = MAX_WAKEWORD_RING_SECONDS,
    ) -> None:
        if not (0.1 <= max_seconds <= MAX_WAKEWORD_RING_SECONDS):
            raise ValueError("max_seconds must be in [0.1, 2.0]")
        self._capacity_bytes = int(max_seconds * BYTES_PER_SECOND)
        self._buf = bytearray(self._capacity_bytes)
        self._write_pos = 0
        self._filled = 0

    @property
    def capacity_bytes(self) -> int:
        return self._capacity_bytes

    @property
    def length_bytes(self) -> int:
        return self._filled

    def append_frames(self, frame_bytes: bytes | bytearray) -> None:
        """Write PCM frames into the circular ring buffer without growing heap bounds."""
        if not frame_bytes:
            return
        n = len(frame_bytes)
        if n >= self._capacity_bytes:
            tail = frame_bytes[-self._capacity_bytes :]
            self._buf[:] = tail
            self._write_pos = 0
            self._filled = self._capacity_bytes
            return

        first = min(n, self._capacity_bytes - self._write_pos)
        self._buf[self._write_pos : self._write_pos + first] = frame_bytes[:first]
        remaining = n - first
        if remaining > 0:
            self._buf[0:remaining] = frame_bytes[first:]
        self._write_pos = (self._write_pos + n) % self._capacity_bytes
        self._filled = min(self._capacity_bytes, self._filled + n)

    def snapshot_bytes(self) -> bytes:
        """Return chronological PCM bytes currently inside the circular ring."""
        if self._filled < self._capacity_bytes:
            return bytes(self._buf[: self._filled])
        return bytes(self._buf[self._write_pos :] + self._buf[: self._write_pos])

    def zeroize(self) -> None:
        """Overwrite every byte of the circular ring buffer with zeros in RAM."""
        self._buf[:] = b"\x00" * self._capacity_bytes
        self._write_pos = 0
        self._filled = 0

    def is_zeroized(self) -> bool:
        """Return True when buffer contains exclusively zero bytes."""
        return self._filled == 0 and all(b == 0 for b in self._buf)


class UtteranceRamBuffer:
    """Bounded <= 30.0 s pre-allocated RAM buffer for single-turn audio + zeroization."""

    def __init__(
        self,
        *,
        max_seconds: float = MAX_UTTERANCE_SECONDS,
        watchdog_timeout_seconds: float = ORPHAN_WATCHDOG_TIMEOUT_SEC,
        monotonic_sec_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if not (0.1 <= max_seconds <= MAX_UTTERANCE_SECONDS):
            raise ValueError("max_seconds must be in [0.1, 30.0]")
        if watchdog_timeout_seconds <= 0:
            raise ValueError("watchdog_timeout_seconds must be > 0")
        self._capacity_bytes = int(max_seconds * BYTES_PER_SECOND)
        self._watchdog_timeout_seconds = float(watchdog_timeout_seconds)
        self._monotonic_sec_fn = monotonic_sec_fn
        self._buf = bytearray(self._capacity_bytes)
        self._length = 0
        self._opened_at_sec: float | None = None
        self._zeroized = True

    @property
    def capacity_bytes(self) -> int:
        return self._capacity_bytes

    @property
    def length_bytes(self) -> int:
        return self._length

    @property
    def watchdog_timeout_seconds(self) -> float:
        return self._watchdog_timeout_seconds

    @property
    def is_zeroized(self) -> bool:
        return self._zeroized and self._length == 0 and all(b == 0 for b in self._buf)

    def write_frames(self, frame_bytes: bytes | bytearray) -> int:
        """Append PCM frames up to <= 30 s hard capacity; never writes to disk."""
        if not frame_bytes:
            return 0
        n = len(frame_bytes)
        if self._length + n > self._capacity_bytes:
            raise AudioBufferCapacityError("Bounded 30s RAM buffer capacity exceeded")
        if self._opened_at_sec is None:
            self._opened_at_sec = self._monotonic_sec_fn()
        self._buf[self._length : self._length + n] = frame_bytes
        self._length += n
        self._zeroized = False
        return n

    def read_active_view(self) -> memoryview:
        """Return zero-copy memoryview over captured active frames."""
        if self._zeroized or self._length == 0:
            raise AudioBufferZeroizedError("Audio buffer is empty or zeroized")
        return memoryview(self._buf)[: self._length]

    def zeroize(self) -> int:
        """Zero-fill mutable backing slice immediately and reset length."""
        cleared = self._length
        self._buf[:] = b"\x00" * self._capacity_bytes
        self._length = 0
        self._opened_at_sec = None
        self._zeroized = True
        return cleared

    def check_orphan_watchdog(self, *, now_sec: float | None = None) -> bool:
        """Zeroize buffer automatically if opened longer than 35 s without completion."""
        if self._opened_at_sec is None or self._length == 0:
            return False
        current = float(now_sec) if now_sec is not None else self._monotonic_sec_fn()
        if (current - self._opened_at_sec) >= self._watchdog_timeout_seconds:
            self.zeroize()
            return True
        return False
