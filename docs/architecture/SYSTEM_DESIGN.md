# System Design

## Design goals

HOMEGUARD is structured around explicit state, deterministic decisions, privacy boundaries and recoverable persistence. The AI component is deliberately non-authoritative.

## Deterministic control plane

The control plane consists of the arrival/session controller, deterministic routine runner, verification evaluator, reminder scheduler, safety coordinator, persistence repositories and authorization dependencies.

These components own:

- permitted state transitions;
- routine ordering and completion status;
- the evidence category attached to a task outcome;
- reminder persistence and reconciliation;
- help/emergency state;
- authorization and durable audit behavior.

An LLM must not independently mark a physical task complete, confirm a child's identity, clear an emergency or bypass an authorization decision.

## Verification provenance

The domain defines five distinct verification statuses:

| Status | Meaning |
|---|---|
| `SENSOR_VERIFIED` | A matching, explicit sensor ID and expected event establish the configured physical fact |
| `PARENT_VERIFIED` | A parent explicitly verifies the step |
| `CHILD_REPORTED` | The child reports completion; this is not independent physical proof |
| `DURATION_ELAPSED` | A configured duration has elapsed; this does not prove the physical task happened |
| `UNVERIFIED` | Completion is not supported by the required evidence |

A sensor-verified step requires `sensor_id`, `expected_sensor_event` and `established_physical_fact`. Indirect proxies such as inferred activity, nearby motion or voice claims are rejected by the validation logic.

## Arrival and identity

Door opening is a physical event. It is not proof of who entered. The arrival model distinguishes:

- `DOOR_OPEN_DETECTED`
- `CHILD_SELF_CONFIRMED` (self-report, unverified identity)
- `PARENT_CONFIRMED`
- `UNCONFIRMED_DISMISSED`

The application must not represent a child's self-confirmation as identity verification.

## Persistence and recovery

The persistence layer uses a SQLCipher connection factory and refuses to silently fall back to plaintext SQLite when cipher support is unavailable. It includes migration handling, repositories, backup/restore workflows, key rotation support, storage health checks and recovery reconciliation.

Startup recovery is ordered and readiness-gated. Database unavailability must be represented as a degraded/recovery condition rather than treated as successful operation. Emergency state must not be silently cleared merely because storage is unavailable.

## Reminder scheduling

The reminder scheduler stores jobs through a repository and uses persisted UTC timing alongside monotonic deadlines. It supports coalescing overdue reminders and help-related pause/resume behavior. A scheduler class and persisted jobs do not by themselves prove that a production appliance service is continuously running under a supervised deployment.

## Help and emergency handling

The safety coordinator manages help and emergency states and uses a multi-signal emergency evaluator. Emergency persistence, acknowledgement and clearance are distinct operations. Acknowledgement is not equivalent to clearance. When durable storage is unavailable, the system must retain the degraded/emergency semantics defined by the safety implementation.

## Side effects and failure behavior

The design favors explicit outcomes, bounded operations, recovery checkpoints and fail-closed behavior. A failed database write, unavailable adapter, invalid permission or missing verification event must not be converted into a successful physical-world claim.

## Non-goals

- Cloud AI inference or cloud-hosted persistence in v1.
- Off-site parent monitoring or push notifications in v1.
- LLM-controlled safety-critical decisions.
- Treating speech as biometric identity proof.
- Treating a timer as evidence of physical completion.
