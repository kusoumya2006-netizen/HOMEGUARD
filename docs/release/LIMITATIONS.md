# Limitations and Roadmap

## Current limitations

### Physical devices

The checked-in application composition defaults to `SimulatorAdapter` and simulated button/audio providers. An API-ready, fail-closed `DeferredClientDoorAdapter` package (`backend/homeguard/adapters/door/deferred_client/`) prepares protocol-agnostic vendor onboarding. Installation photos show an external SwitchBot Keypad Touch and an interior SwitchBot motorized lock (circular thumbturn with wood-grain cover), but the exact lock model, SwitchBot Hub presence, firmware, and API/protocol access remain unconfirmed client dependencies (see [HARDWARE_INTEGRATION.md](../integrations/HARDWARE_INTEGRATION.md) and [CLIENT_INTEGRATION_CHECKLIST.md](../integrations/CLIENT_INTEGRATION_CHECKLIST.md)).

### Speech and local AI

The app defaults to simulated STT, TTS and audio-device providers (`adapters.speech_provider = "simulator"`). An experimental macOS on-device Speech subprocess bridge (`native/macos_speech/` + `MacOSNativeSTTProvider`) is implemented and unit-tested behind `STTProvider`, while continuous native microphone `AudioDevicePort` capture, local TTS replacement, `.app` TCC bundling, and child acoustic validation remain open work. The optional local LLM adapter remains strictly non-authoritative with deterministic fallback.

### Deployment and key custody

Development key-provider behavior exists. Production OS-backed key storage, appliance provisioning, TLS certificate lifecycle, firewall policy, unattended restart and update strategy need deployment-specific work and validation.

### Dashboard & routine management status

Two-phase TOTP QR enrollment, household member creation/removal, complete Routine CRUD (create, edit, reorder, and delete with historical verification protection), and post-session simulator heartbeat recovery (`Send Door Heartbeat`) have been implemented and covered by automated tests and local verification checks. Further multi-session endurance and mobile/browser regression sweeps should accompany any hardware integration work.

### Scheduler operations

The reminder scheduler supports persisted scheduling and reconciliation logic. A production always-on appliance deployment must still verify its service supervision, clock behavior, restart handling and operational monitoring.

### Safety and certification

The project has no safety certification or production-readiness claim. It cannot guarantee identity, task completion, emergency detection or response.

## Roadmap

The following are future work, not current capabilities:

1. Close and browser-verify known TOTP and household-access UI defects.
2. Establish reproducible CI checks and publish current test evidence.
3. Select and validate a production OS key provider.
4. Complete local speech stack packaging and hardware privacy controls.
5. Evaluate candidate door devices against the local-first requirement.
6. Implement and test a vendor adapter only after API and device feasibility review.
7. Perform threat modeling, deployment hardening and independent safety review.
8. Conduct controlled hardware-in-the-loop tests before any real household use.

## Status vocabulary

- **Implemented:** code exists in the repository; not necessarily production validated.
- **Simulated:** behavior is provided by an in-memory or development simulator.
- **Partially implemented:** some required components exist but end-to-end behavior is incomplete.
- **Planned:** intended future work; no claim of implementation.
- **Not verified:** evidence is insufficient to claim working behavior.
