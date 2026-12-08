# API Reference

## Scope and conventions

The API is implemented with FastAPI. This inventory is derived from the route decorators and router prefixes in the checked-in backend. Request/response schemas are defined beside the routes; consult those models for exact field constraints.

Protected parent routes require an authenticated session and permission checks. Mutating browser requests use CSRF protection where configured. Sensitive operations may require step-up authentication.

## Health

| Method | Path | Purpose |
|---|---|---|
| GET | `/healthz` | Liveness |
| GET | `/readyz` | Readiness and subsystem status |

## Authentication and account management

Prefix: `/api/v1/auth`

| Method | Path | Purpose |
|---|---|---|
| POST | `/login` | Authenticate parent/caregiver |
| POST | `/step-up` | Re-authenticate for sensitive actions |
| POST | `/logout` | End session |
| GET | `/me` | Current authenticated account/session |
| GET | `/accounts` | List household accounts |
| POST | `/accounts` | Create account |
| DELETE | `/accounts/{account_id}` | Deactivate/remove account and revoke sessions |
| POST | `/totp/setup` | Start pending TOTP enrollment |
| POST | `/totp/confirm` | Confirm enrollment using authenticator code |
| POST | `/totp/disable` | Disable TOTP with required credentials |
| POST | `/totp/cancel` | Cancel pending enrollment |

## Parent controls

Prefix: `/api/v1`

| Method | Path | Purpose |
|---|---|---|
| GET | `/sessions/active` | Active session snapshot |
| POST | `/sessions/{session_id}/confirm-arrival` | Parent confirms arrival |
| POST | `/sessions/{session_id}/steps/{step_id}/override` | Parent step verification/override |
| POST | `/sessions/{session_id}/pause` | Pause routine session |
| POST | `/sessions/{session_id}/resume` | Resume routine session |
| POST | `/alerts/{alert_id}/ack-emergency` | Acknowledge emergency alert |
| POST | `/alerts/{alert_id}/clear-emergency` | Clear emergency under authorization rules |
| GET | `/routines` | Read routines |
| POST | `/routines/{routine_id}/steps` | Create/update routine step |
| POST | `/backups/export` | Export backup |
| GET | `/audit-logs` | Read audit history |
| POST | `/recovery/authorize` | Authorize operational recovery |

## Event stream

Prefix: `/api/v1/events`

| Method | Path | Purpose |
|---|---|---|
| GET | `/stream` | Authenticated Server-Sent Events stream |

The event bus uses an allowlist of event types and filters sensitive payload keys. It is not a raw transcript or audio transport.

## Development/test simulator

Prefix: `/dev/simulator`

These routes are intended for development and test use. The router is only mounted for permitted development/test environments and helper dependencies reject other modes.

| Method | Path | Purpose |
|---|---|---|
| POST | `/door/event` | Inject simulated door event |
| POST | `/door/heartbeat` | Inject simulated heartbeat |
| POST | `/door/cooldown` | Reset/update simulator cooldown |
| GET | `/door/state/{door_id}` | Read simulated door state |
| POST | `/button/press` | Simulate button press |
| POST | `/arrival/confirm-child` | Simulate child self-confirmation |
| POST | `/arrival/dismiss` | Dismiss unconfirmed arrival |
| POST | `/session/complete-task` | Advance simulated routine task |
| GET | `/session/status` | Read simulator session status |
| POST | `/safety/help` | Simulate help request |
| POST | `/safety/help/resolve` | Resolve simulated help |
| POST | `/safety/help/escalate` | Escalate simulated help |
| POST | `/safety/emergency` | Trigger simulated emergency |
| POST | `/safety/emergency/acknowledge` | Acknowledge simulated emergency |
| GET | `/safety/state` | Read simulator safety state |

## Discovering schemas

The source of truth for each operation is the corresponding route module:

- `backend/homeguard/api/auth.py`
- `backend/homeguard/api/parent.py`
- `backend/homeguard/api/dev_simulator.py`
- `backend/homeguard/api/events.py`
- `backend/homeguard/api/health.py`

Do not infer that an endpoint exists from a frontend mock or a product requirement. If interactive OpenAPI docs are enabled in the running environment, use them to inspect the live generated schemas.
