# Architecture

## Scope

This document describes the software architecture visible in the repository. It does not describe a certified appliance or a verified physical installation.

## Component map

| Component | Code location | Responsibility |
|---|---|---|
| Web dashboard | `frontend/src/` | Parent-facing Home, Routine, Safety, Activity, Settings and Diagnostics views |
| API composition | `backend/homeguard/app.py` | Creates FastAPI app, initializes persistence/services, mounts routers and manages lifecycle |
| API routes | `backend/homeguard/api/` | Authentication, parent controls, health, events and dev simulator |
| Orchestration | `backend/homeguard/orchestrator/` | Arrival/session transitions and operational recovery |
| Routine engine | `backend/homeguard/tasks/` | Deterministic step execution, verification and reminder scheduling |
| Safety engine | `backend/homeguard/safety/` | Help and emergency state handling |
| Persistence | `backend/homeguard/persistence/` | SQLCipher connection, repositories, migrations, backup and recovery |
| Security | `backend/homeguard/security/` | Session, password, TOTP, CSRF and RBAC behavior |
| Adapters | `backend/homeguard/adapters/` | Vendor-neutral ports and simulator/local adapter implementations |
| Speech worker | `speech_worker/` | Separate speech worker service boundary |

## Context diagram

```mermaid
flowchart LR
  Parent[Parent / Caregiver] --> Browser[Browser]
  Browser --> Frontend[React Dashboard]
  Frontend --> LocalAPI[FastAPI API]
  LocalAPI --> Auth[Auth + RBAC]
  LocalAPI --> Orchestrator[Arrival Controller]
  Orchestrator --> Tasks[Routine Runner]
  Orchestrator --> Safety[Safety Coordinator]
  Tasks --> Verify[Verification Evaluator]
  Tasks --> Scheduler[Reminder Scheduler]
  Auth --> Store[(SQLCipher)]
  Tasks --> Store
  Safety --> Store
  Scheduler --> Store
  LocalAPI --> SSE[Authenticated SSE]
  SSE --> Frontend
  Orchestrator --> DoorPort[DoorAdapterPort]
  DoorPort --> DoorSim[SimulatorAdapter]
  LocalAPI --> SpeechPorts[Speech ports]
  SpeechPorts --> SpeechSim[Simulated providers]
  LocalLLM[Optional local LLM adapter] -. non-authoritative .-> Orchestrator
```

## Runtime composition

The FastAPI composition root imports and wires the simulator door adapter, button simulator, simulated audio device, simulated STT and simulated TTS providers. It initializes encrypted persistence and repositories, applies migrations, performs startup recovery checks and starts storage monitoring when enabled by configuration.

Routers mounted by the application include:

- health and readiness;
- authentication and account/TOTP management;
- authenticated event streaming;
- parent session, routine, alert, backup and recovery controls;
- development simulator routes only in permitted development/test environments.

## Trust and authority boundaries

- The backend domain/orchestration layer owns state transitions.
- The routine runner and verification evaluator determine task outcome provenance.
- Parent APIs enforce authentication, CSRF where applicable, role permissions and step-up requirements for sensitive domains.
- The LLM adapter is not the source of truth for physical completion or emergency state.
- A simulator event is test/development input, not physical sensor evidence from a deployed door.

## Door adapter boundary

`DoorAdapterPort` defines asynchronous start/stop, event subscription, state retrieval and health checks. `SimulatorAdapter` implements the interface used by the current application composition. No SwitchBot integration is established by this interface alone.

## Data and event flow

1. A parent uses the browser dashboard.
2. The frontend calls local FastAPI endpoints.
3. The API authenticates and authorizes protected actions.
4. Orchestration delegates routine and safety operations to deterministic services.
5. State is persisted through repositories using SQLCipher-backed connections.
6. Selected privacy-safe events can be streamed to authenticated dashboard clients using Server-Sent Events.

## Deployment boundary

The sample development configuration binds to loopback. The product direction for v1 is a household-local dashboard; do not expose the development server to the public internet. TLS, OS key storage, device provisioning, firewall policy and recovery operations need deployment-specific review.
