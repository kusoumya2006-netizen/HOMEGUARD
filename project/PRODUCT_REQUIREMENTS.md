# Product Requirements — HOMEGUARD AI

> **Status:** Reconstructed requirements baseline; requires project-owner review.  
> **Source basis:** Available HOMEGUARD discussions and [Project Brief](PROJECT_BRIEF.md).

## 1. Product objective

Provide a local-first household arrival and routine assistant that guides a child through agreed routines after arrival, while allowing parents to confirm arrival, review activity, and intervene.

Intended child age range recorded in the earlier product discussions: **6–10 years**.

## 2. Users and roles

### Child
- Receives understandable routine guidance and reminders.
- May self-report arrival or task progress, but such reports remain explicitly unverified unless separately confirmed.
- Can access help/emergency flows appropriate to the implemented experience.

### Parent
- Uses the local dashboard to review household status and activity.
- Can authoritatively confirm arrival.
- Can manage routines and intervene in supported workflows.
- Both parents were included in the earlier parent-notification requirement; delivery channels remain constrained by the v1 no-external-communication boundary.

### System/operator
- Maintains deterministic state, persistence, auditability, and explicit degraded-mode behaviour.
- Must distinguish sensor evidence, parent confirmation, child report, simulation, and unknown state.

## 3. Functional requirements

### Arrival
- **ARR-01:** Receive a door-open event through a hardware adapter or simulator.
- **ARR-02:** Treat door-open detection as a sensor event, not proof of identity.
- **ARR-03:** Support the distinct states `DOOR_OPEN_DETECTED`, `CHILD_SELF_CONFIRMED`, `PARENT_CONFIRMED`, and `UNCONFIRMED_DISMISSED`.
- **ARR-04:** Label child self-confirmation as unverified identity.
- **ARR-05:** Treat parent confirmation as authoritative in the defined workflow.
- **ARR-06:** Fail closed when arrival remains unconfirmed; do not silently promote an unverified event.

### Routines and tasks
- **TASK-01:** Allow supported household routines and tasks to be managed through the parent experience.
- **TASK-02:** Record task outcome provenance using `SENSOR_VERIFIED`, `PARENT_VERIFIED`, `CHILD_REPORTED`, and `UNVERIFIED`.
- **TASK-03:** Record `DURATION_ELAPSED` as timer expiry only, never as proof of physical completion.
- **TASK-04:** Do not let an LLM, fuzzy matching, or a child statement independently establish physical completion.

### Parent experience
- **PAR-01:** Provide Home, Daily Routine, Safety Centre, Activity Timeline, Experience Centre, and Settings/Data Privacy Centre areas.
- **PAR-02:** Provide parent review and intervention paths supported by the current implementation.
- **PAR-03:** Maintain an auditable record of supported actions and state changes.

### Safety and resilience
- **SAFE-01:** Provide the implemented help and emergency workflows.
- **SAFE-02:** Keep emergency fast paths independent of LLM availability.
- **SAFE-03:** Make critical dependency failures and degraded operation explicit.
- **SAFE-04:** Database unavailability must enter a documented degraded recovery mode rather than imply normal persistence.

### Experience Centre
- **EXP-01:** Keep the demo environment isolated and ephemeral.
- **EXP-02:** Clearly label virtual hardware activity as simulated.
- **EXP-03:** Provide the local documentation-grounded HOMEGUARD Guide described in the project brief.

## 4. Non-functional requirements

- **NFR-01 Local-first:** v1 is scoped to a home-LAN experience with no external communication.
- **NFR-02 Privacy:** Raw child audio, ASR transcripts, prompts containing child speech, and audio payloads must never be written to logs.
- **NFR-03 Security:** Parent authentication, authorisation, and audit controls must follow the documented security design.
- **NFR-04 Determinism:** Safety-critical transitions and verification semantics must be explicit and testable.
- **NFR-05 Transparency:** Distinguish real sensor events, parent verification, child reports, unverified states, and simulator events.
- **NFR-06 Recovery:** Document backup, recovery, and degraded-mode behaviour.

## 5. Acceptance evidence

A requirement is not accepted merely because a screen or demo exists. Acceptance should be supported by:
- Relevant automated tests and repeatable verification steps.
- Evidence that provenance and state transitions are correct.
- Privacy/logging checks where child speech or audio is involved.
- Clear labelling of simulated and deferred integrations.
- Parent review of the intended user experience.

## 6. Known limitations and unresolved details

Exact device models, physical integration protocols, production key custody, LAN TLS deployment, real-child acoustic validation, and formal safety/regulatory evaluation remain unresolved or deferred. Do not infer requirements for these areas without new evidence.
