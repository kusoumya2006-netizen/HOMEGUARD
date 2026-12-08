# Hardware Integration

## Adapter-first approach

HOMEGUARD defines a vendor-independent door adapter protocol in `backend/homeguard/adapters/door/ports.py`. The protocol covers lifecycle start/stop, event subscription, current door-state retrieval and adapter health.

The current application composition wires `SimulatorAdapter`. The simulator exercises canonical event handling, normalization, deduplication, health and recovery paths without requiring a physical lock.

## Current status

| Component | Status |
|---|---|
| Door adapter protocol | Implemented |
| Door simulator | Implemented for development/test |
| Physical smart-door adapter | Not verified in this repository |
| SwitchBot API integration | Not implemented/verified in this repository |
| Button protocol/simulator | Implemented for development/test |
| Physical emergency button | Not verified |
| Speech/audio adapter interfaces | Present |
| App-wired STT/TTS/audio providers | Simulated |

## Adding a vendor adapter

A future adapter should:

1. Implement the existing port without leaking vendor-specific types into orchestration.
2. Authenticate to the vendor using locally protected credentials and a documented credential lifecycle.
3. Normalize vendor events into canonical door events.
4. Preserve source identity, event ID and observed timestamp.
5. Handle duplicate, delayed, out-of-order and reconnect events.
6. Expose health/heartbeat state and bounded retry behavior.
7. Never claim child identity based only on a door-open event.
8. Add contract tests and hardware-in-the-loop tests where safe and available.

## SwitchBot considerations

A SwitchBot device having an API does not mean HOMEGUARD is integrated with it. Before implementation, confirm the exact device model, API capabilities, local-versus-cloud behavior, authentication requirements, event delivery mechanism, latency, availability and failure modes. Then implement a dedicated adapter behind `DoorAdapterPort` and test it independently.

Do not put vendor API credentials in source code, README files, screenshots or logs. A cloud-mediated vendor API may also conflict with the intended local-only operating boundary and must be explicitly evaluated before adoption.

## Speech hardware

The current application composition uses simulated audio-device, STT and TTS providers. Production microphone capture, speaker playback, acoustic validation, physical mute/indicator behavior, device permissions and local model packaging are separate integration tasks.

## Hardware test gate

A physical integration is not complete until it has documented hardware identity, threat/failure analysis, credential handling, event normalization, reconnect behavior, test evidence and an explicit statement of which physical facts its signals can establish.
