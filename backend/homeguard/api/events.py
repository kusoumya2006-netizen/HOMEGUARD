"""Local SSE EventBus and authenticated real-time parent event stream (Phase 7)."""

from __future__ import annotations

import asyncio
import json
import threading
from collections import deque
from collections.abc import AsyncIterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from homeguard.security.dependencies import require_authenticated_session
from homeguard.security.sessions import AuthSession

router = APIRouter(prefix="/api/v1/events", tags=["events"])

ALLOWED_SSE_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "ArrivalStateChanged",
        "StepStatusChanged",
        "HelpRequested",
        "EmergencyTriggered",
        "StorageFaultChanged",
        "RecoveryGateChanged",
        "MicStateChanged",
        "DoorStateChanged",
        "IntelligenceContextUpdated",
        "IntelligenceHubUpdated",
        "SmartHomeUpdated",
        "HomeAssistantStatusUpdated",
        "HomeAssistantStateChanged",
        "GmailIncomingEmail",
        "GmailNotificationUpdated",
    }
)

_FORBIDDEN_SSE_PAYLOAD_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "password_hash",
        "argon2_hash",
        "totp_secret",
        "totp_secret_enc",
        "csrf_token",
        "session_id_cookie",
        "transcript",
        "utterance",
        "raw_audio",
        "pcm_bytes",
        "db_path",
    }
)


@dataclass(frozen=True, slots=True)
class RealtimeEvent:
    """Typed, privacy-safe Server-Sent Event pushed to authenticated parent UIs."""

    event_id: int
    event_type: str
    emitted_at_utc: str
    payload: dict[str, Any]

    def format_sse(self) -> str:
        """Render the event in W3C Server-Sent Events wire format."""
        body = json.dumps(
            {
                "event_id": self.event_id,
                "event_type": self.event_type,
                "emitted_at_utc": self.emitted_at_utc,
                "payload": self.payload,
            },
            sort_keys=True,
        )
        return f"id: {self.event_id}\nevent: {self.event_type}\ndata: {body}\n\n"


def _sanitize_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, value in payload.items():
        lowered = key.lower()
        if lowered in _FORBIDDEN_SSE_PAYLOAD_KEYS:
            continue
        if isinstance(value, str | int | float | bool) or value is None:
            clean[key] = value
        elif isinstance(value, list):
            clean[key] = [
                item for item in value if isinstance(item, str | int | float | bool) or item is None
            ]
        elif isinstance(value, Mapping):
            clean[key] = _sanitize_payload(value)
        else:
            clean[key] = str(value)
    return clean


class EventBus:
    """In-process bounded SSE ring buffer with Last-Event-ID replay support."""

    def __init__(self, *, max_history: int = 256, max_queue_size: int = 128) -> None:
        if max_history <= 0:
            raise ValueError("max_history must be positive")
        self._lock = threading.Lock()
        self._history: deque[RealtimeEvent] = deque(maxlen=max_history)
        self._next_id = 1
        self._max_queue_size = max_queue_size
        self._subscribers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[RealtimeEvent]]] = (
            set()
        )

    def publish(self, event_type: str, payload: Mapping[str, Any]) -> RealtimeEvent:
        """Record an event in the ring buffer and fan out safely across event loops."""
        if event_type not in ALLOWED_SSE_EVENT_TYPES:
            raise ValueError(f"Unsupported SSE event type: {event_type}")

        clean_payload = _sanitize_payload(payload)
        emitted_iso = datetime.now(tz=UTC).isoformat()

        with self._lock:
            event = RealtimeEvent(
                event_id=self._next_id,
                event_type=event_type,
                emitted_at_utc=emitted_iso,
                payload=clean_payload,
            )
            self._next_id += 1
            self._history.append(event)
            subscribers = list(self._subscribers)

        for loop, queue in subscribers:
            if loop.is_closed():
                continue
            loop.call_soon_threadsafe(self._enqueue_nonblocking, queue, event)

        return event

    @staticmethod
    def _enqueue_nonblocking(queue: asyncio.Queue[RealtimeEvent], event: RealtimeEvent) -> None:
        if queue.full():
            with suppress(asyncio.QueueEmpty):
                queue.get_nowait()
        with suppress(asyncio.QueueFull):
            queue.put_nowait(event)

    def replay_since(self, last_event_id: int | None) -> list[RealtimeEvent]:
        """Return buffered events strictly newer than ``last_event_id``."""
        with self._lock:
            if last_event_id is None:
                return []
            return [event for event in self._history if event.event_id > last_event_id]

    def recent_events(self, limit: int = 20) -> list[RealtimeEvent]:
        """Return up to ``limit`` most recent buffered events."""
        with self._lock:
            items = list(self._history)
            return items[-limit:] if limit > 0 else []

    def subscribe(
        self,
        *,
        last_event_id: int | None = None,
    ) -> tuple[list[RealtimeEvent], asyncio.Queue[RealtimeEvent]]:
        """Subscribe the current async loop, returning replay backlog and live queue."""
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[RealtimeEvent] = asyncio.Queue(maxsize=self._max_queue_size)
        with self._lock:
            backlog = (
                [event for event in self._history if event.event_id > last_event_id]
                if last_event_id is not None
                else []
            )
            self._subscribers.add((loop, queue))
        return backlog, queue

    def unsubscribe(self, queue: asyncio.Queue[RealtimeEvent]) -> None:
        """Remove a subscriber queue cleanly."""
        with self._lock:
            self._subscribers = {
                pair for pair in self._subscribers if pair[1] is not queue
            }


def get_event_bus(request: Request) -> EventBus:
    """Resolve the application's shared EventBus."""
    bus = getattr(request.app.state, "event_bus", None)
    if not isinstance(bus, EventBus):
        bus = EventBus()
        request.app.state.event_bus = bus
    return bus


def _parse_last_event_id(raw: str | None) -> int | None:
    if raw is None or not raw.strip():
        return None
    try:
        parsed = int(raw.strip())
    except ValueError:
        return None
    return parsed if parsed >= 0 else None


@router.get("/stream")
async def stream_events(
    request: Request,
    _session: AuthSession = Depends(require_authenticated_session),  # noqa: B008
    last_event_id_header: str | None = Header(default=None, alias="Last-Event-ID"),
    max_events: int | None = Query(default=None, ge=1, le=500),
    heartbeat_sec: float = Query(default=15.0, ge=0.05, le=60.0),
) -> StreamingResponse:
    """Stream authenticated real-time UI updates over SSE with Last-Event-ID replay."""
    bus = get_event_bus(request)
    last_id = _parse_last_event_id(last_event_id_header)
    backlog, queue = bus.subscribe(last_event_id=last_id)

    async def _event_generator() -> AsyncIterator[str]:
        sent = 0
        try:
            yield ": connected\n\n"
            for event in backlog:
                yield event.format_sse()
                sent += 1
                if max_events is not None and sent >= max_events:
                    return

            while True:
                if await request.is_disconnected():
                    return
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=heartbeat_sec)
                except TimeoutError:
                    yield ": keepalive\n\n"
                    if max_events is not None and sent == 0:
                        # Avoid hanging finite test streams if no events arrived within heartbeat.
                        return
                    continue
                yield event.format_sse()
                sent += 1
                if max_events is not None and sent >= max_events:
                    return
        finally:
            bus.unsubscribe(queue)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-store",
            "X-Accel-Buffering": "no",
        },
    )
