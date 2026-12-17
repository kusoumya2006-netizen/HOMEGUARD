# HOMEGUARD AI

### A privacy-first household arrival and routine assistant.

HOMEGUARD AI is a **local-first software prototype** designed to help families coordinate a child's arrival home and after-school routines while keeping parents in control. It combines a parent dashboard, deterministic workflow services, encrypted local persistence, and explicit evidence-verification rules.

<p align="center">
  <img src="https://raw.githubusercontent.com/kusoumya2006-netizen/HOMEGUARD/main/assets/screenshots/home-dashboard.png" alt="HOMEGUARD AI parent dashboard" width="900">
</p>

<p align="center">
  <a href="https://drive.google.com/drive/folders/15VcC3VG2Yn_OvG1J5ihgPS0toh4UqtK6?usp=drive_link">▶ Watch the HOMEGUARD AI architecture overview</a>
  ·
  <a href="https://github.com/kusoumya2006-netizen/HOMEGUARD/tree/main/assets/screenshots">Explore all product screenshots</a>
  ·
  <a href="https://github.com/kusoumya2006-netizen/HOMEGUARD/tree/main/docs">Engineering documentation</a>
  ·
  <a href="https://github.com/kusoumya2006-netizen/HOMEGUARD/tree/main/project">Product vision and decisions</a>
</p>

> **Project status — Software Demo Ready With Documented Exclusions.** HOMEGUARD AI is a software prototype, not a production-ready or safety-certified household security system. Hardware scenarios in the Experience Centre are simulations; physical Aiphone/SwitchBot integrations and physical microphone, speaker, and emergency-button connections are not complete. It is not a substitute for adult supervision or emergency services.

---

## The idea in 30 seconds

A door opening is **not** proof of who entered. A child's spoken response is **not** verified identity. A timer expiring is **not** proof that a physical task happened.

HOMEGUARD makes those distinctions explicit:

1. A door event is received through an adapter or simulator.
2. Arrival remains unverified until the defined confirmation flow is completed.
3. A parent can authoritatively confirm the arrival.
4. The routine engine guides the child through household tasks.
5. Each task outcome retains its evidence provenance.
6. Parents can review activity and intervene through the local dashboard.

**Core principle: events are evidence, not assumptions.**

## What the software demo includes

| Product area | What it does |
|---|---|
| **Home** | Household overview and current status |
| **Daily Routine** | Routine configuration, task guidance and progress |
| **Safety Centre** | Help, emergency and parent-intervention workflows |
| **Activity Timeline** | Reviewable history of household and system events |
| **Experience Centre** | Isolated demo environment and local HOMEGUARD Guide |
| **Settings & Data Privacy** | Application settings, privacy modes and retention controls |

Other implemented software capabilities include deterministic arrival/task workflows, parent authentication and access controls, encrypted local persistence, audit history, backup/recovery support, and an isolated ephemeral demonstration sandbox.

## How HOMEGUARD handles arrival

A physical door event and a verified arrival are separate things.

```text
DOOR_OPEN_DETECTED
        |
        v
CHILD_SELF_CONFIRMED
(identity remains UNVERIFIED)
        |
        v
PARENT_CONFIRMED
(authoritative parent confirmation)

If confirmation is not obtained:
UNCONFIRMED_DISMISSED
(fail-closed outcome)
```

The arrival flow does not infer identity from a door sensor event or a child's self-report.

## Evidence-aware routine tracking

Task outcomes preserve how the system knows something happened:

- `SENSOR_VERIFIED` — supported sensor evidence.
- `PARENT_VERIFIED` — parent-confirmed outcome.
- `CHILD_REPORTED` — child-reported information.
- `UNVERIFIED` — no accepted verification evidence.
- `DURATION_ELAPSED` — a timer finished; **not** proof of physical completion.

An AI model, fuzzy keyword match, child statement, or timer expiry cannot independently establish physical task completion.

## Architecture

HOMEGUARD keeps safety-critical decisions in deterministic application services. Optional speech/model components are assistive; they are not authorities for identity, physical task completion, or emergency clearance.

| Layer | Technologies / responsibility |
|---|---|
| Parent interface | React, TypeScript, Vite |
| API and domain services | Python, FastAPI, Pydantic |
| Persistence | SQLite with SQLCipher-backed encrypted storage |
| Authentication and access | Argon2id, TOTP, CSRF protection, role-based access control |
| Hardware boundary | Manufacturer-independent adapter interface and simulator |
| Experimental speech | Optional native macOS Speech framework bridge |

See the [Architecture](docs/architecture/ARCHITECTURE.md), [System Design](docs/architecture/SYSTEM_DESIGN.md), and [State Machines](docs/architecture/STATE_MACHINES.md) documents for the engineering detail.

## Privacy and safety boundaries

- Version 1 is scoped to a local home-LAN experience; no external communication is part of the v1 scope.
- Raw child utterances, ASR transcripts, prompts containing child speech, and audio payloads must never be written to application logs.
- Parent confirmation remains authoritative in the arrival workflow.
- Emergency fast paths must not depend on LLM availability.
- Demo data is isolated and ephemeral.
- Simulator events must remain distinguishable from real hardware events.

Read [Security & Privacy](docs/security/SECURITY_AND_PRIVACY.md) and the [Safety Principles](project/SAFETY_PRINCIPLES.md).

## Verified software vs. simulated hardware

| Capability | Current status |
|---|---|
| Parent dashboard and routine workflows | Implemented in software |
| Arrival and task state handling | Implemented in software; simulator-backed demo |
| Help and Emergency workflows | Implemented in software |
| Encrypted persistence, authentication and access controls | Implemented in software |
| Experience Centre and Virtual Hardware Lab | Simulation |
| Aiphone JQ-1ME / SwitchBot physical integration | Deferred pending exact device details, client documentation, credentials and authorised access |
| Physical microphone, speaker and emergency button | Not connected |
| Native macOS speech adapter | Experimental and opt-in; simulator remains default |
| Production OS Keychain key custody and LAN TLS appliance deployment | Not completed |
| Real-child acoustic validation and formal safety certification | Not completed |

The product is **not production-ready and is not safety-certified**. Software test results do not establish real-world safety.

## Repository structure

The tree below reflects the current `main` branch. It highlights the main application boundaries and representative entry points; it is not an exhaustive listing of every source file.

```text
HOMEGUARD/
├── .env.example                 # Root environment template
├── config/
│   └── homeguard.example.yaml  # Example application configuration
├── assets/
│   ├── readme-hero.svg
│   └── screenshots/            # Product and dashboard screenshots
├── backend/
│   └── homeguard/
│       ├── adapters/           # AI, door, button, speech and HA adapters
│       ├── api/                # FastAPI routers
│       ├── companion/          # Companion services
│       ├── config/             # Backend settings
│       ├── domain/             # Domain rules and scheduling
│       ├── experience/         # Experience-centre services
│       ├── gateway/             # Integration boundaries
│       ├── gmail/               # Gmail integration
│       ├── orchestrator/       # Arrival and workflow orchestration
│       ├── persistence/        # Repositories and database migrations
│       ├── safety/              # Safety and emergency logic
│       ├── security/            # Authentication and security services
│       ├── tasks/               # Task lifecycle services
│       └── app.py               # FastAPI application entry point
├── frontend/
│   ├── src/                    # React views, API client, types and styles
│   ├── tests/                  # Frontend tests
│   ├── package.json
│   ├── vite.config.ts
│   └── vercel.json              # Vercel routing configuration
├── native/
│   ├── macos_app/               # Native macOS application
│   └── macos_speech/            # Swift speech adapter and tests
├── speech_worker/
│   └── worker.py                # Speech worker process
├── scripts/                     # Setup, development and verification tools
├── tests/
│   ├── chaos/                   # Reliability and fault-injection tests
│   ├── fixtures/                # Test fixtures
│   ├── integration/             # API and workflow integration tests
│   ├── privacy/                 # Privacy and data-handling tests
│   └── unit/                    # Unit tests
├── docs/                        # Architecture, setup, security and release docs
├── project/                     # Product brief, requirements and decisions
├── ops/                         # Operational checks and egress-isolation tools
├── pyproject.toml               # Python project and tool configuration
└── uv.lock                      # Locked Python dependencies
```

### Where to start

| If you are working on… | Start in… |
|---|---|
| HTTP endpoints | `backend/homeguard/api/` |
| Arrival, routines and task rules | `backend/homeguard/domain/`, `orchestrator/`, `tasks/` |
| Hardware and simulator integrations | `backend/homeguard/adapters/` |
| Database schema and stored records | `backend/homeguard/persistence/` |
| Authentication and access control | `backend/homeguard/security/`, `api/auth.py` |
| Dashboard and user interactions | `frontend/src/` |
| Native macOS speech | `native/macos_speech/`, `speech_worker/` |
| Automated verification | `tests/`, `frontend/tests/` |
| Product and engineering decisions | `project/`, `docs/` |

## Run locally

### Prerequisites

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Node.js and npm

### Install

```bash
git clone https://github.com/kusoumya2006-netizen/HOMEGUARD.git
cd HOMEGUARD
uv sync --locked
npm --prefix frontend ci
```

### Prepare development storage

```bash
mkdir -p local_dev_data
chmod 700 local_dev_data
export HOMEGUARD_APP__ENVIRONMENT=development
export HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data"
export HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=dev-local-sqlcipher-key-not-for-prod
```

The placeholder key is for local development only and must not be used for production.

### Start the backend

```bash
PYTHONPATH=backend uv run uvicorn --factory homeguard.app:create_app --host 127.0.0.1 --port 8443
```

### Start the frontend

In a second terminal:

```bash
npm --prefix frontend run dev -- --host 127.0.0.1
```

Open http://127.0.0.1:5173. Backend readiness is available at http://127.0.0.1:8443/readyz.

For account initialization, configuration, troubleshooting and platform-specific details, follow the [Setup Guide](docs/getting-started/SETUP_GUIDE.md).

## Tests and verification

The repository includes backend, frontend, development-scenario and native speech test suites. Run the documented checks:

```bash
uv run --offline ruff check .
uv run --offline mypy backend tests scripts speech_worker
uv run --offline pytest -v
uv run --offline python scripts/run_dev_scenarios.py --json
npm --prefix frontend test
npm --prefix frontend run build
```

On supported macOS environments:

```bash
cd native/macos_speech
swift test
```

The latest project brief records previously reported results of 188 backend tests, 19 frontend tests, 9/9 development scenarios and 5 Swift tests passing, alongside lint, type-check and frontend build checks. These are **reported results, not a fresh run performed by this README update**. Consult the [Final Verification Report](docs/release/FINAL_VERIFICATION_REPORT.md) for scope and caveats.

## Explore the repository

| Start here | Resource |
|---|---|
| Product vision and requirements | [Project Brief](project/PROJECT_BRIEF.md) |
| Product scope and exclusions | [Product Scope](project/PRODUCT_SCOPE.md) |
| Product requirements | [Product Requirements](project/PRODUCT_REQUIREMENTS.md) |
| Architecture and engineering | [Documentation Index](docs/README.md) |
| Install and run | [Setup Guide](docs/getting-started/SETUP_GUIDE.md) |
| Security and privacy | [Security & Privacy](docs/security/SECURITY_AND_PRIVACY.md) |
| Hardware integration boundary | [Hardware Strategy](project/HARDWARE_STRATEGY.md) |
| Testing and release evidence | [Testing](docs/release/TESTING.md) |
| Product decisions | [Decision Log](project/DECISION_LOG.md) |
| All dashboard screenshots | [Screenshot Gallery](assets/screenshots/) |

## Roadmap

The next stages depend on evidence and authorised access, not assumptions:

1. Confirm exact physical device models, protocols, documentation and client permissions.
2. Implement and validate physical adapters while preserving the simulator/real-device distinction.
3. Complete production key-custody and LAN deployment hardening.
4. Conduct appropriate real-world acoustic, usability and safety evaluation.
5. Obtain any required independent review and certification before making safety or production claims.

See the [Product Roadmap](project/PRODUCT_ROADMAP.md) and [Limitations](docs/release/LIMITATIONS.md).

---

<p align="center">
  <strong>HOMEGUARD AI</strong><br>
  Local-first by design. Parent-led by principle. Explicit about its limits.
</p>

<p align="center">
  Maintained by <a href="https://github.com/kusoumya2006-netizen">Soumya K</a>
</p>
