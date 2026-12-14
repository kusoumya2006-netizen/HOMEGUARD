# Safety Principles — HOMEGUARD AI

> **Status:** Reconstructed safety constraints from prior project decisions. This is not a safety case, certification, or substitute for professional safety engineering.

## 1. Safety authority

Safety-critical behaviour must be deterministic, explicit, testable, and fail-safe. An LLM or language interpretation layer must never become the authority for physical identity, physical task completion, or emergency-state truth.

## 2. Arrival is not identity

- A door-open event proves only that the door sensor/adapter reported an event.
- `DOOR_OPEN_DETECTED` must not be interpreted as a verified child arrival.
- `CHILD_SELF_CONFIRMED` is explicitly unverified identity.
- `PARENT_CONFIRMED` is the authoritative parent confirmation state.
- `UNCONFIRMED_DISMISSED` represents fail-closed dismissal/timeout without authoritative confirmation.
- Do not merge physical door events and identity verification into one state.

## 3. Task completion evidence

Use only the defined provenance categories:
- `SENSOR_VERIFIED`
- `PARENT_VERIFIED`
- `CHILD_REPORTED`
- `UNVERIFIED`

`DURATION_ELAPSED` means only that a timer elapsed. It is not evidence that a physical action occurred.

Never promote a child statement, fuzzy keyword match, local model output, or elapsed timer into physical completion verification.

## 4. Emergency and degraded operation

- Emergency fast paths must not depend on LLM availability.
- Critical dependency failures must be visible and handled through documented degraded states.
- Database unavailability must not be silently treated as successful persistence.
- Emergency timing and recovery claims must be backed by repeatable tests on the relevant target environment.

## 5. Simulation and physical-world distinction

- SimulatorAdapter events must be labelled as simulated.
- Virtual Aiphone/SwitchBot demonstrations do not prove physical device integration.
- Do not claim physical microphone, speaker, or emergency-button operation while those devices are not connected.
- A simulator must not be able to masquerade as a verified real sensor.

## 6. Child-facing design

The intended age range recorded in the project discussions is 6–10 years. Child-facing language and interactions should be understandable, non-coercive, and designed with parent oversight. The current software demo has not completed real-child validation.

## 7. Safety claims and release language

The current product is not production-ready and is not safety-certified. Avoid claims that HOMEGUARD guarantees a child's safety, prevents all incidents, independently identifies a child, or verifies physical tasks through speech.

Any future safety claim requires a defined hazard analysis, supporting evidence, appropriate expert review, and required approvals.
