# Limitations and Roadmap

## Current limitations

### Physical devices

The checked-in application composition uses a simulated door adapter and simulated button/audio providers. A generic adapter interface is not proof of a working physical device integration. No SwitchBot adapter or live-device test is verified here.

### Speech and local AI

The app wires simulated STT, TTS and audio-device implementations. The repository includes an optional local LLM adapter boundary, but this must not be interpreted as a fully packaged, benchmarked or production-running local inference pipeline.

### Deployment and key custody

Development key-provider behavior exists. Production OS-backed key storage, appliance provisioning, TLS certificate lifecycle, firewall policy, unattended restart and update strategy need deployment-specific work and validation.

### Dashboard regression status

TOTP QR enrollment and household member removal have had reported UI issues during development. Their presence in the code is not proof that the end-to-end browser flows are correct. Re-test both on the current checkout before marking them complete.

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
