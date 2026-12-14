# HOMEGUARD AI — Project Brief

> **Document status:** Reconstructed source-of-truth brief  
> **Last consolidated:** 14 December 2026  
> **Product status:** Software Demo Ready With Documented Exclusions  
>
> This document consolidates decisions and requirements recovered from prior HOMEGUARD AI discussions and the current project context. It is **not** a recovered copy of the original Antigravity workspace files. Where original wording or artifacts were unavailable, this brief records the known decision in clear, current language. Unknowns and deferred work are called out rather than assumed.

## 1. Product vision

HOMEGUARD AI is a **local-first, privacy-focused home-arrival and household-routine assistant**. It is intended to help a child follow agreed household routines after arriving home, while giving parents clear visibility and authority to confirm, guide, intervene, and respond to exceptions.

The experience is designed around a simple flow:

1. A door event is detected by a supported door adapter or simulator.
2. The system treats that event as a physical sensor event—not proof of who entered.
3. Arrival identity is resolved only through the defined confirmation process.
4. The assistant presents age-appropriate routine guidance and reminders.
5. Task progress is recorded with explicit evidence provenance.
6. Parents can review activity and take authoritative actions.
7. Safety and emergency paths remain deterministic and do not depend on an AI model being available.

**Intended child age range:** 6–10 years, as specified in the earlier product brief discussions.

## 2. Product principles

### 2.1 Local-first operation

- Version 1 is scoped to a home-LAN experience.
- No external communication or cloud-dependent control path is part of the v1 scope.
- The local dashboard is the parent-facing control surface.
- Degraded operation must be explicit when local dependencies such as the database are unavailable.

### 2.2 Parent authority

- Parent confirmation is authoritative for arrival identity.
- A child's self-confirmation is always labelled unverified.
- Parents retain the ability to review, dismiss, confirm, and intervene through the dashboard.
- Parent notifications were intended for both parents in the earlier requirements.

### 2.3 Deterministic safety

- Safety-critical state transitions are governed by explicit state machines and rules.
- An LLM, local model, fuzzy keyword matcher, or casual natural-language interpretation must not establish physical task completion or identity.
- Emergency handling must not depend on LLM availability.
- Timer expiry is not evidence that a physical task was completed.

### 2.4 Privacy by design

- Raw child audio, ASR transcripts, prompts containing child speech, and audio payloads must never be written to application logs.
- Audio processing is local and transient in the intended v1 design.
- Privacy modes include transcript TTL/purge choices and a Zero-Transcript Privacy Mode.
- Any future change to data retention or external communication requires an explicit product and privacy decision.

## 3. Primary product experience

The current parent dashboard is organised around these areas:

| Area | Purpose |
|---|---|
| Home | Household overview and current status |
| Daily Routine | Routine configuration, task guidance, and progress |
| Safety Centre | Help, emergency, and parent-intervention workflows |
| Activity Timeline | Reviewable record of household and system events |
| Experience Centre | Isolated demo environment, virtual hardware lab, and HOMEGUARD Guide |
| Settings / Data Privacy Centre | Privacy modes, retention controls, and application settings |

These are software product modules. Their presence does not imply that physical sensors, speakers, microphones, or emergency buttons are connected.

## 4. Arrival verification model

A door opening and a verified child arrival are separate events. The arrival flow must not infer identity from a door sensor event.

The explicitly documented arrival states are:

- `DOOR_OPEN_DETECTED` — a physical door-open event has been received.
- `CHILD_SELF_CONFIRMED` — the child has self-confirmed; identity remains explicitly **Unverified**.
- `PARENT_CONFIRMED` — a parent has confirmed arrival through the authoritative dashboard flow.
- `UNCONFIRMED_DISMISSED` — the event was dismissed or timed out without authoritative confirmation; the system fails closed.

Do not collapse these states or relabel a child report as parent verification.

## 5. Task evidence and completion semantics

Task outcomes use explicit provenance categories:

- `SENSOR_VERIFIED`
- `PARENT_VERIFIED`
- `CHILD_REPORTED`
- `UNVERIFIED`

A separate `DURATION_ELAPSED` outcome records that a timer finished. It does **not** prove that a physical task occurred.

The system must not promote a child statement, an LLM interpretation, fuzzy keyword match, or elapsed timer into verified physical completion.

## 6. System architecture and boundaries

The project uses a layered, adapter-oriented architecture:

- **Parent dashboard:** local interface for household status, routines, activity, safety, and privacy settings.
- **Backend and domain services:** deterministic business rules, state transitions, task semantics, and parent-authorised actions.
- **Persistence:** encrypted SQLite storage, with recovery and backup considerations documented in the engineering documentation.
- **Smart-door abstraction:** a manufacturer-independent hardware interface, with a simulator adapter for development and demonstration.
- **Speech pipeline:** local and optional/experimental; it must have clear degraded-mode behaviour and must not become an authority for identity or physical completion.
- **Experience Centre:** isolated, ephemeral demo sandbox for demonstrations and virtual hardware exercises.

A database-unavailable condition must transition the application into a documented degraded recovery mode rather than silently pretending that normal persistence is available.

## 7. Hardware and integration strategy

The discussions identified these hardware contexts:

- Aiphone JQ-1ME video intercom.
- SwitchBot smart-door device.
- A manufacturer-independent smart-door HAL/interface.
- A `SimulatorAdapter` for safe development and demonstrations.

**Current boundary:** physical integrations remain deferred pending exact device models, confirmed protocols/API capabilities, client documentation, credentials, and authorised access. A simulator event must always be distinguishable from a real hardware event.

The physical microphone, speaker, and emergency button are not connected in the current demo. The native macOS speech adapter is experimental and opt-in; the simulator remains the default.

Do not claim that HOMEGUARD currently controls, monitors, or verifies a physical Aiphone or SwitchBot installation.

## 8. Security, privacy, and child-safety constraints

The following are product constraints, not optional polish:

1. Do not log raw child utterances, ASR transcripts, prompts containing child speech, or audio payloads.
2. Do not infer a child's identity from a door-open event or a child's own statement.
3. Do not treat natural-language model output as proof of physical task completion.
4. Do not let timer expiry imply task completion.
5. Keep emergency fast paths independent of the LLM.
6. Make degraded states explicit when storage or other critical local dependencies fail.
7. Keep demo/simulator data isolated from real household records.
8. Clearly label unverified, child-reported, simulated, and sensor-verified events.
9. Do not represent the current prototype as safety-certified or production-ready.

## 9. Current implementation snapshot

The project context reports implementation of:

- Parent dashboard modules for home, routines, safety, activity, Experience Centre, and privacy settings.
- Deterministic arrival and task-state handling.
- Routine management and task verification provenance.
- Help and emergency workflows.
- Encrypted SQLite persistence and backup/recovery documentation.
- Parent authentication and authorisation controls, including Argon2id, TOTP, CSRF protections, RBAC, and audit trails.
- An isolated ephemeral SQLCipher-backed demo sandbox.
- Virtual hardware demonstrations for Aiphone JQ-1ME and SwitchBot scenarios.
- A local, documentation-grounded HOMEGUARD Guide.

These are consolidated from prior project reports and are not a fresh code audit in this document.

## 10. Explicit exclusions and unfinished work

The current product status is **Software Demo Ready With Documented Exclusions**.

The following are not complete or must not be implied to be complete:

- Production OS Keychain key custody.
- Production LAN TLS appliance deployment.
- Physical Aiphone/SwitchBot integration.
- Physical microphone, speaker, and emergency-button connection.
- Real-child acoustic validation.
- Formal safety, regulatory, or security certification.
- Production readiness.

This prototype is **not production-ready and is not safety-certified**.

## 11. Reported verification snapshot

The latest project context supplied the following results on 14 December 2026:

| Area | Reported result |
|---|---:|
| Backend pytest | 188 passed, 2 warnings |
| Frontend tests | 19 passed |
| Development scenarios | 9/9 |
| Swift speech tests | 5 passed |
| Ruff | Passed |
| mypy | No issues in 126 source files |
| Frontend production build | Passed |

These are previously reported results, not a test run performed while writing this brief. Re-run the relevant checks before using them as release evidence.

## 12. Open questions and decision discipline

The following must remain open until supported by exact requirements or client evidence:

- Exact Aiphone and SwitchBot model variants and their supported interfaces.
- Physical integration protocol, permissions, and credentials.
- Final production key-custody and LAN TLS deployment design.
- Real-world acoustic validation and formal safety evaluation.
- Any proposed external notifications or cloud connectivity beyond the v1 LAN-only boundary.

When a new decision changes one of these boundaries, record the decision, rationale, owner, date, and affected requirements in a decision log. Do not silently overwrite earlier safety or privacy constraints.

## 13. Relationship to engineering documentation

This brief records **what HOMEGUARD AI is intended to be and the constraints that shape it**. The existing `docs/` tree remains the detailed engineering reference for architecture, setup, integrations, operations, security, and release verification.

This document is a reconstructed product brief based on available project history. It should be reviewed by the project owner before being treated as a formally approved product requirements baseline.
