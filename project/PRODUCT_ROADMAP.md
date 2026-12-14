# Product Roadmap — HOMEGUARD AI

> **Status:** Proposed planning sequence based on recovered decisions. This is not a committed delivery schedule.

## Guiding rule

Preserve the current local-first, privacy-first, deterministic safety boundaries. Do not move a feature into a later stage simply because a demo can simulate it.

## Stage 1 — Preserve and verify the software demo
- Keep the project brief, requirements, scope, safety, privacy, hardware strategy, and decision log aligned.
- Re-run backend, frontend, native speech, and scenario checks before publishing new verification claims.
- Check README links and screenshot references after documentation changes.
- Confirm simulator labelling and demo sandbox isolation.
- Review privacy-sensitive logging paths.

**Exit evidence:** repeatable test output, clean build, accurate demo disclosures, and reviewed documentation.

## Stage 2 — Client integration discovery
- Confirm exact Aiphone and SwitchBot model variants.
- Obtain client-authorised documentation and access.
- Establish supported protocols, API capabilities, permissions, and failure behaviour.
- Document a hardware integration test plan before connecting physical devices.

**Exit evidence:** approved integration requirements and a reviewed adapter contract. No physical integration should be claimed before it is tested.

## Stage 3 — Hardware integration validation
- Implement physical adapters only after Stage 2 evidence exists.
- Keep simulator and physical adapter behaviour distinguishable.
- Test disconnects, stale events, duplicate events, invalid states, and recovery.
- Verify that hardware events cannot bypass arrival confirmation rules.

**Exit evidence:** device-specific integration tests and clear operational limitations.

## Stage 4 — Deployment and security hardening
- Resolve production key custody.
- Design and validate LAN TLS appliance deployment.
- Review authentication, authorisation, audit, backup, restore, and degraded-mode behaviour.
- Conduct security testing appropriate to the intended deployment.

**Exit evidence:** documented deployment architecture and independent/repeatable security verification.

## Stage 5 — Human factors and safety evaluation
- Conduct appropriately approved usability and accessibility evaluation.
- Validate speech/acoustic behaviour under controlled, consented conditions.
- Review child-safety hazards, emergency workflows, failure modes, and parent understanding.
- Obtain relevant expert review and formal certification where required before any safety claims.

**Exit evidence:** documented evaluation, resolved hazards, and any required approvals/certifications.

## Roadmap cautions

- No dates or delivery commitments are assigned here.
- Stages may require additional review or may be blocked by client access, hardware capabilities, privacy review, or safety evaluation.
- Production readiness is not implied by completion of the software demo.
