# HOMEGUARD AI

### A local-first assistant that helps families manage after-school routines.

HOMEGUARD AI is a household routine assistant designed to help children follow their agreed after-school routine while keeping parents informed and in control.

When a child arrives home, HOMEGUARD can guide them through everyday tasks, show progress on a parent dashboard, and keep a record of what happened. Parents remain responsible for confirming important events and stepping in whenever needed.

<p align="center">
  <img src="https://raw.githubusercontent.com/kusoumya2006-netizen/HOMEGUARD/main/assets/screenshots/home-dashboard.png" alt="HOMEGUARD AI parent dashboard" width="900">
</p>

<p align="center">
  <a href="https://github.com/kusoumya2006-netizen/HOMEGUARD/tree/main/assets/screenshots">View screenshots</a>
  ·
  <a href="https://github.com/kusoumya2006-netizen/HOMEGUARD/tree/main/docs">Technical documentation</a>
  ·
  <a href="https://github.com/kusoumya2006-netizen/HOMEGUARD/tree/main/project">Product plans and decisions</a>
</p>

> **Current status: Software demo.** The dashboard and core workflows are implemented in software and can be demonstrated using simulated hardware. Physical door-device integrations and connected microphone, speaker and emergency button are not complete. HOMEGUARD is not production-ready or safety-certified, and must not replace adult supervision or emergency services.

---

## Why HOMEGUARD?

After-school routines involve more than knowing that someone has opened the door. A family may need to confirm who arrived, remind a child what to do next, keep track of routine progress and know when a parent needs to step in.

HOMEGUARD brings these activities into one parent-controlled dashboard.

Its central rule is simple: **never treat an assumption as proof.**

- A door sensor can report that a door opened. It cannot identify who entered.
- A child can say they arrived. That does not verify their identity.
- A timer can finish. That does not prove a task was completed.
- AI can offer guidance. It cannot make safety-critical decisions.

## How it works

The intended experience follows this flow:

1. **Arrival event:** A supported door adapter or the simulator reports that the door opened.
2. **Confirmation:** The child may respond, but their identity remains unverified until a parent confirms it.
3. **Routine guidance:** HOMEGUARD presents the configured household tasks and reminders.
4. **Progress tracking:** Each task records its status and how that status was established.
5. **Parent oversight:** Parents can review activity, confirm events and intervene through the dashboard.

This keeps parents in control instead of allowing a sensor, timer or AI response to make decisions on their behalf.

## What you can explore

| Dashboard area | What it is for |
|---|---|
| **Home** | A quick overview of household activity and current status. |
| **Daily Routine** | Configure routines, guide tasks and review progress. |
| **Safety Centre** | Access help, emergency and parent-intervention workflows. |
| **Activity Timeline** | Review recorded household and system events. |
| **Experience Centre** | Explore the demo environment, virtual hardware lab and HOMEGUARD Guide. |
| **Settings & Data Privacy** | Manage application settings and available privacy controls. |

See the [screenshots gallery](assets/screenshots/) for examples of the interface.

## How HOMEGUARD records task progress

Not every task update means the same thing. HOMEGUARD keeps the source of each outcome visible.

| Status | Meaning |
|---|---|
| `SENSOR_VERIFIED` | A supported sensor provided evidence. |
| `PARENT_VERIFIED` | A parent confirmed the outcome. |
| `CHILD_REPORTED` | The child said the task was done. |
| `UNVERIFIED` | There is no accepted verification evidence. |
| `DURATION_ELAPSED` | The timer ended; this does not prove the task was completed. |

This distinction is important: a child report, an AI interpretation or an elapsed timer must never be silently upgraded into verified physical completion.

## What is implemented — and what is not

HOMEGUARD is currently a **hardware-independent software demo**.

| Capability | Current status |
|---|---|
| Parent dashboard and its main sections | Implemented in software |
| Arrival and task workflows | Implemented in software; simulator-backed |
| Parent confirmation and intervention flows | Implemented in software |
| Help and emergency workflows | Implemented in software |
| Encrypted local data storage and access controls | Implemented in software |
| Experience Centre and virtual hardware lab | Simulation only |
| Aiphone and SwitchBot physical-device integration | Not connected; awaiting confirmed device details and authorised access |
| Physical microphone, speaker and emergency button | Not connected |
| Native macOS speech support | Experimental and opt-in |
| Production key management and deployment hardening | Still required |
| Real-world child-safety evaluation and certification | Not completed |

**Please do not interpret a simulated hardware demonstration as a working physical installation.** The project is not production-ready or safety-certified.

## Privacy and safety principles

HOMEGUARD is designed around these boundaries:

- Version 1 is intended for a local home network.
- Parents retain authority over arrival confirmation and intervention.
- Child speech is not treated as proof of identity or task completion.
- Raw child audio, speech transcripts and prompts containing child speech must not be written to application logs.
- Emergency handling must not depend on an AI model being available.
- Simulated events must remain clearly distinguishable from real hardware events.

Read the [Security & Privacy documentation](docs/security/SECURITY_AND_PRIVACY.md) and [Safety Principles](project/SAFETY_PRINCIPLES.md).

## How it is built

HOMEGUARD uses separate components so the user interface, application rules, storage and hardware integrations can be developed and tested independently.

| Component | Technology | Responsibility |
|---|---|---|
| Web dashboard | React, TypeScript, Vite | The interface used by parents. |
| Backend | Python, FastAPI, Pydantic | Handles application requests and household workflows. |
| Data storage | SQLite with SQLCipher | Stores application data using encrypted database support. |
| Security | Argon2id, TOTP, CSRF protection and role-based access | Protects accounts and controls access. |
| Hardware adapters | Python interfaces and simulator | Separates device-specific integrations from application logic. |
| Native speech experiment | Swift and macOS Speech framework | Optional speech functionality; not the default safety authority. |

The backend keeps important state changes in explicit application rules. Optional AI and speech components can assist with interaction, but they do not decide identity, physical task completion or emergency clearance.

For the detailed design, see:
- [System Architecture](docs/architecture/ARCHITECTURE.md)
- [System Design](docs/architecture/SYSTEM_DESIGN.md)
- [State Machines](docs/architecture/STATE_MACHINES.md)

## Repository guide

You do not need to understand every folder to get started.

| Folder | What you will find |
|---|---|
| `frontend/` | The React dashboard and its tests. |
| `backend/homeguard/api/` | Backend API endpoints. |
| `backend/homeguard/domain/` | Core household and workflow rules. |
| `backend/homeguard/tasks/` | Task lifecycle logic. |
| `backend/homeguard/adapters/` | Hardware, simulator, speech and AI integrations. |
| `backend/homeguard/persistence/` | Database and storage code. |
| `backend/homeguard/security/` | Authentication and security logic. |
| `native/` | Native macOS application and speech components. |
| `speech_worker/` | Speech worker process. |
| `tests/` | Backend unit, integration, privacy and reliability tests. |
| `frontend/tests/` | Frontend tests. |
| `docs/` | Setup, architecture, security and release documentation. |
| `project/` | Product brief, scope, requirements, roadmap and decisions. |
| `scripts/` | Development, setup and verification scripts. |
| `ops/` | Operational checks and supporting tools. |

## Run HOMEGUARD locally

The following steps start the software demo on your computer. They do not connect physical hardware.

### Requirements

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/)
- Node.js and npm

### 1. Download the project

```bash
git clone https://github.com/kusoumya2006-netizen/HOMEGUARD.git
cd HOMEGUARD
```

### 2. Install dependencies

```bash
uv sync --locked
npm --prefix frontend ci
```

### 3. Prepare local development storage

Run these commands from the project root:

```bash
mkdir -p local_dev_data
chmod 700 local_dev_data
export HOMEGUARD_APP__ENVIRONMENT=development
export HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data"
export HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=dev-local-sqlcipher-key-not-for-prod
```

The placeholder database key is for local development only. Do not use it for a real household deployment.

### 4. Start the backend

```bash
PYTHONPATH=backend uv run uvicorn --factory homeguard.app:create_app --host 127.0.0.1 --port 8443
```

Keep this terminal open.

### 5. Start the dashboard

Open a second terminal, move to the project root and run:

```bash
npm --prefix frontend run dev -- --host 127.0.0.1
```

Open the local address printed by Vite (normally http://127.0.0.1:5173).

For parent-account setup, configuration and troubleshooting, follow the [Setup Guide](docs/getting-started/SETUP_GUIDE.md).

## Run the checks

From the project root:

```bash
uv run --offline ruff check .
uv run --offline mypy backend tests scripts speech_worker
uv run --offline pytest -v
uv run --offline python scripts/run_dev_scenarios.py --json
npm --prefix frontend test
npm --prefix frontend run build
```

On a supported macOS machine, the native speech package can also be tested:

```bash
cd native/macos_speech
swift test
```

Test results can change as the project changes. See the [Testing Guide](docs/release/TESTING.md) and [Final Verification Report](docs/release/FINAL_VERIFICATION_REPORT.md) for the recorded verification scope. Do not treat previously recorded results as a fresh test run.

## What comes next

The next steps depend on real device access and further validation:

1. Confirm the exact Aiphone and SwitchBot models, available APIs and authorised client documentation.
2. Build and test physical device adapters without confusing real events with simulated ones.
3. Complete production-grade key management, network security and deployment hardening.
4. Carry out appropriate usability, privacy and safety evaluations.
5. Obtain any required independent review and certification before making production or safety claims.

See the [Product Roadmap](project/PRODUCT_ROADMAP.md) for the planned stages. This is a planning sequence, not a delivery-date commitment.

---

<p align="center">
  <strong>HOMEGUARD AI</strong><br>
  Local-first by design. Parent-led by principle. Clear about its limits.
</p>

<p align="center">
  Maintained by <a href="https://github.com/kusoumya2006-netizen">Soumya K</a>
</p>
