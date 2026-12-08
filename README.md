# HOMEGUARD AI

**A privacy-preserving, local-first home-entry guidance and household routine system.**

HOMEGUARD AI is an engineering prototype designed to help a child move through a structured after-school arrival routine while giving a parent a local dashboard for household status, routine oversight and safety-related events. Its design separates deterministic, auditable control logic from optional language-model assistance and keeps the v1 operating boundary inside the household.

> [!WARNING]
> **Development prototype — not production-ready, not safety-certified, and not a substitute for adult supervision or emergency services.** Physical door, microphone, speaker and emergency-button integrations are not established by the current repository. Development simulator behavior must not be mistaken for real-world sensing or actuation.

<p align="left">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white">
  <img alt="React" src="https://img.shields.io/badge/React-19-149ECA?logo=react&logoColor=white">
  <img alt="TypeScript" src="https://img.shields.io/badge/TypeScript-5.8-3178C6?logo=typescript&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="License not specified" src="https://img.shields.io/badge/License-not%20specified-lightgrey">
</p>

## Contents

- [Why HOMEGUARD exists](#why-homeguard-exists)
- [Design principles](#design-principles)
- [What is in the repository](#what-is-in-the-repository)
- [Architecture at a glance](#architecture-at-a-glance)
- [Implementation status](#implementation-status)
- [Technology](#technology)
- [Run locally](#run-locally)
- [Application areas](#application-areas)
- [Security and privacy](#security-and-privacy)
- [Tests and verification](#tests-and-verification)
- [Known limitations](#known-limitations)
- [Documentation map](#documentation-map)
- [Contributing](#contributing)
- [Safety notice](#safety-notice)

## Why HOMEGUARD exists

A child's arrival home can involve several small but important transitions: entering the home, putting away belongings, washing hands, handling a lunchbox, bathing and drinking water. A parent may want visibility into the routine without relying on a cloud-connected assistant or treating a child's spoken confirmation as proof that a physical task happened.

HOMEGUARD explores a local system that can:

- represent arrival and routine progress explicitly;
- guide a child through one step at a time;
- let a parent review and manage the routine from a household dashboard;
- surface help, emergency and degraded-storage states;
- preserve the provenance of each task outcome instead of overstating certainty.

## Design principles

1. **Local-first operation.** The intended v1 operating model is household-local. Off-site parent notifications and cloud services are outside the v1 scope.
2. **Deterministic safety control.** State transitions, task verification, authorization and emergency persistence belong to explicit application logic—not an LLM.
3. **Honest verification.** A door-open event is not identity verification. A child saying “done” is not sensor proof. A timer expiring does not prove physical completion.
4. **Hardware abstraction.** The application defines a vendor-independent door adapter port; the current composition uses a simulator.
5. **Privacy by design.** Raw child speech and audio must not be written to application logs. Retention behavior must remain explicit and bounded.
6. **Fail closed.** Missing storage, authorization or verification evidence must not be silently converted into success.

## What is in the repository

| Area | Responsibility |
|---|---|
| `backend/homeguard/api/` | FastAPI health, authentication, parent-control, event-stream and development-simulator routes |
| `backend/homeguard/orchestrator/` | Arrival/session orchestration and operational recovery |
| `backend/homeguard/tasks/` | Deterministic routine execution, verification and persistent reminder scheduling |
| `backend/homeguard/safety/` | Help and emergency coordination |
| `backend/homeguard/persistence/` | SQLCipher connection, migrations, repositories, backups, key and storage handling |
| `backend/homeguard/security/` | Password, session, TOTP and role/permission enforcement |
| `backend/homeguard/adapters/` | AI, door, button and speech adapter boundaries and implementations |
| `speech_worker/` | Isolated speech-worker service |
| `frontend/src/` | React parent dashboard and its views |
| `config/` | Non-secret example YAML configuration |
| `scripts/` | SQLCipher, offline-cache and parent-account utilities |
| `tests/` | Unit, integration, privacy and reliability/chaos-oriented tests |

## Architecture at a glance

```mermaid
flowchart TB
  Parent[Parent / Caregiver] --> UI[React + TypeScript Dashboard]
  UI --> API[FastAPI Local API]
  API --> Auth[Authentication + RBAC + Sessions]
  API --> Controller[Arrival / Session Controller]
  Controller --> Runner[Deterministic Routine Runner]
  Controller --> Safety[Safety Coordinator]
  Runner --> Verify[Verification Rules]
  Runner --> Scheduler[Persistent Reminder Scheduler]
  Auth --> DB[(Encrypted SQLCipher Store)]
  Runner --> DB
  Safety --> DB
  Scheduler --> DB
  API --> Events[Authenticated SSE Event Stream]
  Events --> UI
  Controller --> DoorPort[DoorAdapterPort]
  DoorPort --> SimDoor[Simulator Adapter]
  API --> Speech[Speech Adapter Boundary]
  Speech --> SimSpeech[Simulated STT / TTS / Audio Device]
  AI[Optional Local LLM Adapter] -. non-authoritative assistance .-> Controller
```

The diagram describes code boundaries, not a claim that physical devices or a production local speech/LLM runtime are currently connected. See [Architecture](docs/ARCHITECTURE.md) and [System design](docs/SYSTEM_DESIGN.md).

## Implementation status

Status labels are deliberately conservative and describe the checked-in code, not a production deployment.

| Capability | Repository status | Notes |
|---|---|---|
| Parent web dashboard | **Implemented** | React views for Home, Routine, Safety, Activity, Settings and development Diagnostics |
| FastAPI application and parent routes | **Implemented** | Local API composition, health/readiness, authentication and parent-control routes |
| Arrival/session state handling | **Implemented in software** | Explicit arrival states and deterministic session FSM; physical identity is not established by a door event |
| Routine runner and verification provenance | **Implemented in software** | Child-reported, parent-verified, sensor-verified, duration-elapsed and unverified outcomes are distinct |
| SQLCipher persistence and recovery workflows | **Implemented in software** | Encrypted connection factory, migrations, backup/recovery and storage checks are present |
| Parent authentication and TOTP enrollment flow | **Implemented in code; UI flow requires live verification** | Do not treat the QR enrollment experience as verified until tested in a real browser |
| Door hardware | **Simulated** | `DoorAdapterPort` exists; the app composition currently uses `SimulatorAdapter` |
| Button hardware | **Simulated** | Development/test simulator implementation |
| Speech input/output | **Simulated** | Simulated STT/TTS and audio-device providers are wired in the application composition |
| Production local ASR/TTS/LLM runtime | **Not verified / not bundled as an active production pipeline** | Interfaces and optional local-LLM adapter code do not establish a complete deployed runtime |
| SwitchBot lock/door integration | **Planned / not verified** | No verified vendor adapter or live-device test is documented in this repository |
| Off-site notifications | **Out of v1 scope** | Parent dashboard is intended for household-LAN use |
| Safety certification | **Not certified** | No certification claim is made |

## Technology

- **Backend:** Python 3.12+, FastAPI, Pydantic Settings, Uvicorn
- **Persistence:** SQLCipher-backed database access, migration and repository layers
- **Security:** Argon2 password hashing, session and CSRF controls, TOTP MFA, role/permission checks
- **Frontend:** React 19, TypeScript 5.8, Vite 6
- **Testing and quality:** pytest, Ruff, mypy, Node's built-in test runner and TypeScript build
- **Project tooling:** `uv` and `npm`

See [Technology and setup details](docs/SETUP_GUIDE.md).

## Run locally

### Prerequisites

- Python **3.12 or newer**
- `uv`
- Node.js and npm compatible with the checked-in lockfile
- macOS, Linux or another environment supported by the project's SQLCipher dependency

### 1. Get the code and install backend dependencies

```bash
git clone https://github.com/kusoumya2006-netizen/HOMEGUARD.git
cd HOMEGUARD
uv sync --locked
```

### 2. Start the backend

For a persistent local development database, run from the repository root:

```bash
mkdir -p local_dev_data
HOMEGUARD_APP__ENVIRONMENT=development \
HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data" \
uv run python -m homeguard.app
```

The default development API bind is loopback on port `8443`. Keep the backend terminal open. The development database and key material are local machine data; do not commit them.

### 3. Install and start the frontend

In a second terminal:

```bash
cd HOMEGUARD/frontend
npm ci
npm run dev
```

Open the Vite URL printed by the development server (the current local setup is expected at `http://127.0.0.1:5173`).

### 4. Initialize or reset a development parent account

Use the project's helper script only for a local development environment:

```bash
cd HOMEGUARD
HOMEGUARD_APP__ENVIRONMENT=development \
HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data" \
uv run python scripts/init_parent_account.py --username parent
```

The script's help output describes supported account actions. Choose a strong local password and never paste credentials into issues, screenshots or logs.

> [!NOTE]
> Development mode may expose simulator-only routes and may use development key-provider behavior. It is not an appliance deployment profile. Review [Setup guide](docs/SETUP_GUIDE.md) before changing environment or persistence settings.

## Application areas

- **Home:** household/arrival summary, routine overview and device/readiness indicators.
- **Daily Routine:** routine steps, parent overrides and verification provenance.
- **Safety:** help and emergency status, acknowledgement/clearance and recovery state.
- **Activity:** audit/activity information and live event updates.
- **Settings:** account security, TOTP, household access, privacy-related and backup controls.
- **Diagnostics:** development-only simulator and technical status surfaces; not a parent-facing production feature.

These are dashboard surfaces. Their presence does not imply that every physical input or device is connected.

## Security and privacy

The implementation includes an encrypted SQLCipher connection path, a key-provider abstraction, password hashing, authenticated sessions, CSRF protection, TOTP support, role-based authorization, audit records and storage-recovery controls. The event stream filters sensitive payload fields.

The product's privacy rules include not logging raw child utterances, transcripts or audio payloads. The current speech providers in the app composition are simulated, so production microphone behavior, OS key storage and real device hardening remain deployment work.

Read [Security and privacy](docs/SECURITY_AND_PRIVACY.md) and [Limitations](docs/LIMITATIONS.md).

## Tests and verification

Run the checks from the repository root:

```bash
uv run ruff check .
uv run mypy backend tests scripts
uv run pytest
npm --prefix frontend test
npm --prefix frontend run build
```

The repository contains unit, integration, privacy and reliability-oriented test modules. These commands are instructions for reproducing checks; this README does not claim a fresh test run was performed while writing the documentation. See [Testing](docs/TESTING.md).

## Known limitations

- Physical door, button, microphone and speaker devices are not verified as connected.
- Speech providers wired into the app are simulators.
- The local LLM adapter is not the authority for safety-critical transitions and does not establish a complete production inference deployment.
- OS-backed production key management and appliance hardening require deployment-specific work.
- The reminder scheduler has persistent scheduling/reconciliation logic; a production always-on appliance process and its operational lifecycle still require deployment verification.
- TOTP QR enrollment and caregiver removal require browser-level regression verification before being called fully validated.
- No safety certification, clinical validation or production-readiness assessment is claimed.

See [Limitations and roadmap](docs/LIMITATIONS.md).

## Documentation map

| Document | What it covers |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | Components, boundaries and data flow |
| [System design](docs/SYSTEM_DESIGN.md) | Deterministic orchestration, persistence and failure handling |
| [Security & privacy](docs/SECURITY_AND_PRIVACY.md) | Authentication, authorization, encryption and data lifecycle |
| [Setup guide](docs/SETUP_GUIDE.md) | Prerequisites, installation, configuration and troubleshooting |
| [API reference](docs/API_REFERENCE.md) | Implemented route groups and endpoint inventory |
| [State machines](docs/STATE_MACHINES.md) | Arrival, task, help and emergency state semantics |
| [Testing](docs/TESTING.md) | Test layout, commands and verification gaps |
| [Hardware integration](docs/HARDWARE_INTEGRATION.md) | Adapter contract and simulator/device boundary |
| [Limitations](docs/LIMITATIONS.md) | Deferred work, known gaps and roadmap |
| [Contributing](docs/CONTRIBUTING.md) | Development and contribution expectations |

## Contributing

Contributions should preserve deterministic safety boundaries, verification provenance, local-first scope and privacy guarantees. Start with [CONTRIBUTING.md](docs/CONTRIBUTING.md), add regression tests for behavior changes and never include real credentials, child speech or local database artifacts.

## Safety notice

HOMEGUARD AI is an experimental software prototype. It must not be relied upon to determine whether a child is safe, identify who entered a home, detect every emergency, or replace a responsible adult, emergency services, certified security equipment or professional safety review.
