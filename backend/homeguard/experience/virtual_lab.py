"""Software-only Virtual Hardware Lab helpers (Aiphone JQ-1ME & SwitchBot traces)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4


class VirtualAiphoneState(StrEnum):
    """Explicit intercom states for the software-only Aiphone JQ-1ME simulation."""

    IDLE = "IDLE"
    INCOMING_CALL = "INCOMING_CALL"
    ACCEPTED = "ACCEPTED"
    ENDED = "ENDED"
    UNAVAILABLE = "UNAVAILABLE"
    RECOVERED = "RECOVERED"


@dataclass(frozen=True, slots=True)
class VirtualHardwareEventRecord:
    """Structured telemetry item rendered in the Virtual Hardware Lab trace."""

    id: str
    simulated: bool
    event_source: str
    timestamp_utc: str
    adapter_status: str
    processing_result: str
    fsm_transition: str

    def to_dict(self) -> dict[str, object]:
        """Serialize record into JSON-friendly dictionary."""
        return {
            "id": self.id,
            "simulated": self.simulated,
            "event_source": self.event_source,
            "timestamp_utc": self.timestamp_utc,
            "adapter_status": self.adapter_status,
            "processing_result": self.processing_result,
            "fsm_transition": self.fsm_transition,
        }


class VirtualAiphoneError(ValueError):
    """Raised when an invalid virtual Aiphone transition is requested."""


class VirtualAiphoneSimulator:
    """Isolated software-only Aiphone JQ-1ME intercom state machine.

    Keeps intercom calls strictly separate from `DoorAdapterPort` and Arrival FSM.
    """

    def __init__(self) -> None:
        self._state: VirtualAiphoneState = VirtualAiphoneState.IDLE
        self._last_event_utc: str | None = None

    @property
    def state(self) -> VirtualAiphoneState:
        return self._state

    @property
    def last_event_utc(self) -> str | None:
        return self._last_event_utc

    def apply_action(self, action: str) -> tuple[VirtualAiphoneState, str]:
        """Execute a deterministic Aiphone intercom action without altering Arrival FSM."""
        clean = action.strip().lower()
        now_iso = datetime.now(tz=UTC).isoformat()

        if clean == "aiphone_incoming_call":
            if self._state == VirtualAiphoneState.UNAVAILABLE:
                raise VirtualAiphoneError(
                    "Virtual Aiphone JQ-1ME is UNAVAILABLE. Recover connectivity first."
                )
            self._state = VirtualAiphoneState.INCOMING_CALL
            self._last_event_utc = now_iso
            return self._state, "Simulated visitor call started (isolated from Arrival FSM)."

        if clean == "aiphone_accept":
            if self._state != VirtualAiphoneState.INCOMING_CALL:
                raise VirtualAiphoneError(
                    "Accept requires an active INCOMING_CALL on the virtual intercom."
                )
            self._state = VirtualAiphoneState.ACCEPTED
            self._last_event_utc = now_iso
            return self._state, "Parent accepted simulated Aiphone intercom call."

        if clean == "aiphone_end":
            if self._state not in (
                VirtualAiphoneState.INCOMING_CALL,
                VirtualAiphoneState.ACCEPTED,
            ):
                raise VirtualAiphoneError(
                    "End call requires an INCOMING_CALL or ACCEPTED virtual call."
                )
            self._state = VirtualAiphoneState.ENDED
            self._last_event_utc = now_iso
            return self._state, "Simulated Aiphone intercom call ended cleanly."

        if clean == "aiphone_unavailable":
            self._state = VirtualAiphoneState.UNAVAILABLE
            self._last_event_utc = now_iso
            return (
                self._state,
                "Virtual Aiphone station marked UNAVAILABLE (Arrival FSM unaffected).",
            )

        if clean == "aiphone_recover":
            if self._state != VirtualAiphoneState.UNAVAILABLE:
                raise VirtualAiphoneError(
                    "Recover is used when virtual Aiphone station is UNAVAILABLE."
                )
            self._state = VirtualAiphoneState.RECOVERED
            self._last_event_utc = now_iso
            return (
                self._state,
                "Virtual Aiphone station RECOVERED and ready for calls.",
            )

        if clean == "aiphone_reset_idle":
            self._state = VirtualAiphoneState.IDLE
            self._last_event_utc = now_iso
            return self._state, "Virtual Aiphone station returned to IDLE."

        raise VirtualAiphoneError(f"Unknown virtual Aiphone action: {action}")


def build_virtual_event(
    *,
    event_source: str,
    adapter_status: str,
    processing_result: str,
    fsm_transition: str,
) -> VirtualHardwareEventRecord:
    """Create a clearly labeled SIMULATED Virtual Hardware Lab trace item."""
    return VirtualHardwareEventRecord(
        id=f"vhw-{uuid4().hex[:8]}",
        simulated=True,
        event_source=event_source,
        timestamp_utc=datetime.now(tz=UTC).isoformat(),
        adapter_status=adapter_status,
        processing_result=processing_result,
        fsm_transition=fsm_transition,
    )
