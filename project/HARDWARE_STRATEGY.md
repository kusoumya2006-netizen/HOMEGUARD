# Hardware Strategy — HOMEGUARD AI

> **Status:** Reconstructed integration strategy. Physical integrations are deferred and must not be represented as complete.

## 1. Design objective

Keep HOMEGUARD independent of any one smart-door manufacturer through a hardware abstraction boundary. The application should consume a stable, explicit event contract rather than embed vendor-specific behaviour in domain logic.

## 2. Known hardware contexts

Prior project discussions identified:
- Aiphone JQ-1ME video intercom.
- SwitchBot smart-door device.
- Manufacturer-independent smart-door HAL/interface.
- `SimulatorAdapter` for development and demonstrations.

The exact device variants, firmware, protocols, API support, permissions, and client access have not been established in this brief.

## 3. Adapter strategy

- Keep vendor-specific communication behind an adapter boundary.
- Normalise events into explicit domain events.
- Preserve source and provenance metadata so simulator events cannot be confused with physical sensor events.
- Treat missing, stale, duplicated, malformed, or disconnected-device events as explicit conditions.
- Never let a hardware adapter bypass the arrival verification state machine.

## 4. Simulator-first development

The simulator is the default for development and demonstrations until physical integration is authorised and validated.

The Experience Centre may demonstrate virtual Aiphone and SwitchBot scenarios. All such flows must be visibly identified as simulated. Simulator success is not evidence of physical hardware capability.

## 5. Physical integration prerequisites

Before implementing a physical adapter, obtain and record:
1. Exact model and firmware information.
2. Official device/API/protocol documentation.
3. Client-authorised credentials and access.
4. Supported event and command semantics.
5. Network, pairing, and permission requirements.
6. Failure, timeout, retry, and reconnection behaviour.
7. A test environment and acceptance criteria.
8. Privacy and security review.

Do not guess endpoints, protocols, or capabilities from product names.

## 6. Audio and emergency peripherals

The physical microphone, speaker, and emergency button are not connected in the current demo. The native macOS speech adapter is experimental and opt-in; simulator behaviour remains the default.

Any future physical audio path must preserve the privacy rule: raw child audio, ASR transcripts, prompts containing child speech, and audio payloads must never be written to logs. Emergency handling must not rely on LLM availability.

## 7. Integration acceptance

A physical integration is complete only after device-specific tests verify event authenticity/provenance, state-machine compatibility, disconnection behaviour, recovery, security, and privacy. Update the project brief and decision log with the evidence and remaining limitations.
