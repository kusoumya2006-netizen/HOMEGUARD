# Decision Log — HOMEGUARD AI

> **Status:** Reconstructed from available project discussions. Dates are approximate where an exact decision date was not preserved. This is not a verbatim export of Antigravity history.

## Recovered decisions

| ID | Decision | Rationale / constraint | Status |
|---|---|---|---|
| HG-001 | v1 is local-first and home-LAN scoped. | Keep household data local; no external communication in v1. | Current boundary |
| HG-002 | Physical door-open detection is separate from verified arrival. | A door event does not establish identity. | Adopted |
| HG-003 | Use explicit arrival states: `DOOR_OPEN_DETECTED`, `CHILD_SELF_CONFIRMED`, `PARENT_CONFIRMED`, `UNCONFIRMED_DISMISSED`. | Preserve evidence and authority distinctions. | Adopted |
| HG-004 | Child self-confirmation is labelled Unverified Identity. | A child's statement is not authoritative identity proof. | Adopted |
| HG-005 | Parent confirmation is authoritative in the arrival flow. | Preserve parent oversight. | Adopted |
| HG-006 | Task outcomes use `SENSOR_VERIFIED`, `PARENT_VERIFIED`, `CHILD_REPORTED`, and `UNVERIFIED`. | Keep evidence provenance explicit. | Adopted |
| HG-007 | Add `DURATION_ELAPSED` as a timer outcome, not task completion. | Timer expiry does not prove a physical action. | Adopted |
| HG-008 | LLM/fuzzy matching cannot establish physical task completion. | Prevent model interpretation from becoming physical-world evidence. | Adopted |
| HG-009 | SimulatorAdapter is the default hardware path for development/demo. | Physical integration depends on exact models, documentation, credentials, and authorisation. | Current boundary |
| HG-010 | Keep Experience Centre demo data isolated and ephemeral. | Prevent demo activity from being confused with household records. | Adopted |
| HG-011 | Do not log raw child utterances, ASR transcripts, prompts containing child speech, or audio payloads. | Child privacy constraint. | Non-negotiable |
| HG-012 | v1 excludes external communication and external notification hooks. | Maintain strict home-LAN scope. | Current boundary |
| HG-013 | Database unavailability enters a degraded recovery mode. | Do not imply normal persistence when storage is unavailable. | Adopted |
| HG-014 | Emergency fast paths must not depend on LLM availability. | Preserve deterministic emergency handling. | Adopted |
| HG-015 | Current product status is Software Demo Ready With Documented Exclusions. | Prevent prototype/demo from being represented as production-ready. | Current status |

## Open decisions / evidence required

| ID | Question | Required evidence before deciding |
|---|---|---|
| OPEN-001 | Which exact Aiphone JQ-1ME variant and interface are available? | Device identification and official/client documentation. |
| OPEN-002 | Which exact SwitchBot model and API path are authorised? | Device identification, official documentation, client permission. |
| OPEN-003 | What is the production key-custody design? | Security architecture and deployment review. |
| OPEN-004 | What LAN TLS appliance deployment is intended? | Deployment requirements and threat model. |
| OPEN-005 | What real-child acoustic validation is required and permitted? | Approved protocol, consent, expert oversight, and safety review. |
| OPEN-006 | What formal safety/regulatory evaluation is required? | Qualified review for intended jurisdiction and deployment. |

## Change procedure

For every new decision, append:
- ID and date.
- Decision statement.
- Context and alternatives considered.
- Rationale and safety/privacy impact.
- Owner/approver.
- Affected requirements and documents.
- Evidence and follow-up actions.

Do not rewrite a historical decision silently. Record superseding decisions with a new entry and link the affected earlier ID.
