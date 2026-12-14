# Product Scope — HOMEGUARD AI

> **Status:** Reconstructed scope baseline; requires project-owner review.

## 1. Product status

**Software Demo Ready With Documented Exclusions.**

HOMEGUARD AI is a software prototype/demo. It is not production-ready and is not safety-certified.

## 2. Version 1 scope

The current v1 scope is a local home-LAN experience.

### Included in the software demo
- Parent dashboard areas: Home, Daily Routine, Safety Centre, Activity Timeline, Experience Centre, and Settings/Data Privacy Centre.
- Deterministic arrival and task state handling.
- Parent-authorised confirmation and intervention flows.
- Explicit task evidence provenance.
- Help and emergency workflows implemented in software.
- Encrypted local persistence and documented backup/recovery mechanisms.
- Parent authentication and access-control mechanisms described in the engineering documentation.
- Isolated ephemeral demo sandbox.
- Virtual hardware lab and documentation-grounded HOMEGUARD Guide.
- Simulator-first development and demonstration.

### Explicit operating boundaries
- No external communication in v1.
- Simulator events are not physical sensor events.
- Child self-report is not verified identity.
- Timer expiry is not physical task completion.
- AI output is not an authority for safety-critical verification.

## 3. Out of scope / deferred

- Production OS Keychain key custody.
- Production LAN TLS appliance deployment.
- Physical Aiphone JQ-1ME integration.
- Physical SwitchBot integration.
- Connected physical microphone, speaker, or emergency button.
- Real-child acoustic validation.
- Formal safety, regulatory, or security certification.
- Production deployment or production-readiness claims.
- External notification or cloud-connected control paths in v1.

## 4. Demo disclosure requirements

Every demo, presentation, video, or README description must:
1. Call the product a software demo/prototype.
2. State that hardware integrations shown in the Experience Centre are simulated unless independently verified as physical.
3. State that physical microphone, speaker, and emergency button are not connected.
4. Avoid implying identity recognition or verified task completion from child speech.
5. State that the product is not production-ready or safety-certified.

## 5. Scope change control

A proposed feature is not in scope merely because it appears in a mock-up, roadmap, or presentation. Add it to the requirements and decision log, identify its safety/privacy impact, and obtain project-owner approval before implementation.
