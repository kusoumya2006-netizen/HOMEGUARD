# State Machines and Verification

## Arrival lifecycle

The domain separates a physical door event from the question of who arrived.

```mermaid
stateDiagram-v2
  [*] --> DOOR_OPEN_DETECTED
  DOOR_OPEN_DETECTED --> CHILD_SELF_CONFIRMED: child self-report
  DOOR_OPEN_DETECTED --> PARENT_CONFIRMED: parent confirmation
  CHILD_SELF_CONFIRMED --> PARENT_CONFIRMED: parent confirmation
  DOOR_OPEN_DETECTED --> UNCONFIRMED_DISMISSED: dismissal / timeout path
  CHILD_SELF_CONFIRMED --> UNCONFIRMED_DISMISSED: dismissal / timeout path
  PARENT_CONFIRMED --> [*]
  UNCONFIRMED_DISMISSED --> [*]
```

A child's self-confirmation is explicitly unverified identity. A door event alone cannot prove the identity of the person entering.

## Session FSM

The session domain defines these states:

- `IDLE`
- `ARRIVAL_CONFIRMATION`
- `SESSION_ACTIVE`
- `TASK_PROMPTING`
- `AWAITING_COMPLETION`
- `REMINDER_COOLDOWN`
- `HELP_INTERRUPT`
- `STEP_RESOLVED`
- `STEP_CANNOT_COMPLETE`
- `ESCALATED_UNVERIFIED`
- `ESCALATED_HELP`
- `PARENT_PAUSED`
- `SESSION_COMPLETE`
- `DEGRADED_RECOVERY_MODE`
- `EMERGENCY_ACTIVE`

```mermaid
stateDiagram-v2
  [*] --> IDLE
  IDLE --> ARRIVAL_CONFIRMATION
  ARRIVAL_CONFIRMATION --> SESSION_ACTIVE
  SESSION_ACTIVE --> TASK_PROMPTING
  TASK_PROMPTING --> AWAITING_COMPLETION
  AWAITING_COMPLETION --> REMINDER_COOLDOWN
  REMINDER_COOLDOWN --> AWAITING_COMPLETION
  AWAITING_COMPLETION --> STEP_RESOLVED
  AWAITING_COMPLETION --> STEP_CANNOT_COMPLETE
  STEP_RESOLVED --> TASK_PROMPTING
  STEP_CANNOT_COMPLETE --> ESCALATED_UNVERIFIED
  ESCALATED_UNVERIFIED --> TASK_PROMPTING
  SESSION_ACTIVE --> PARENT_PAUSED
  PARENT_PAUSED --> SESSION_ACTIVE
  AWAITING_COMPLETION --> HELP_INTERRUPT
  HELP_INTERRUPT --> AWAITING_COMPLETION
  HELP_INTERRUPT --> ESCALATED_HELP
  SESSION_ACTIVE --> SESSION_COMPLETE
  SESSION_ACTIVE --> DEGRADED_RECOVERY_MODE
  DEGRADED_RECOVERY_MODE --> SESSION_ACTIVE
  SESSION_ACTIVE --> EMERGENCY_ACTIVE
  AWAITING_COMPLETION --> EMERGENCY_ACTIVE
  HELP_INTERRUPT --> EMERGENCY_ACTIVE
  EMERGENCY_ACTIVE --> SESSION_ACTIVE
```

This is a conceptual overview of the declared states, not an exhaustive transition table. The authoritative guards and allowed transitions are implemented in the orchestrator, task runner and safety coordinator.

## Verification provenance

| Category | Evidence | What it does not prove |
|---|---|---|
| `SENSOR_VERIFIED` | Matching configured sensor ID and expected physical event | Anything outside the configured physical fact |
| `PARENT_VERIFIED` | Explicit parent override | Independent sensor evidence |
| `CHILD_REPORTED` | Child says the step is complete | Physical completion |
| `DURATION_ELAPSED` | Required timer duration elapsed | Physical completion |
| `UNVERIFIED` | No acceptable proof or a timeout/override marks it so | Successful completion |

A sensor mapping requires a sensor ID, expected event and established physical fact. The evaluator rejects indirect/heuristic proxies and stale or invalid timestamps. A child's speech cannot upgrade a sensor-required task to sensor-verified.

## Help and emergency

Help is an interrupting workflow and can be resolved or escalated. Emergency is a separate high-priority state. Acknowledging an alert and clearing an emergency are distinct actions with separate authorization/persistence requirements. Storage failure must not be treated as proof that an emergency is cleared.

See `backend/homeguard/domain/enums.py`, `backend/homeguard/tasks/verification.py`, `backend/homeguard/orchestrator/` and `backend/homeguard/safety/` for executable rules.
