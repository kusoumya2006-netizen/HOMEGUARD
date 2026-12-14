# HOMEGUARD AI

**A local-first home-entry and after-school routine companion.**

HOMEGUARD AI is a software prototype exploring how a household can coordinate a child's arrival and daily routine while keeping a parent in control. It combines a local parent dashboard, deterministic workflow services, encrypted local persistence, and clearly separated verification states.

> [!IMPORTANT]
> **Prototype status:** HOMEGUARD AI is not production-ready or safety-certified. It is suitable for a controlled, simulator-backed software demonstration only. It is not a substitute for adult supervision or emergency services. Physical door, intercom, microphone, speaker, and emergency-button integrations have not been validated as a complete household installation.

---

## Product preview

The screenshots below are captured from the running HOMEGUARD application. They illustrate the software interface; simulated workflows and virtual hardware must not be mistaken for live physical-device sensing.

<table>
  <tr>
    <td width="50%">
      <img src="assets/screenshots/home-dashboard.png" alt="HOMEGUARD parent home dashboard" />
      <p align="center"><strong>Home dashboard</strong><br />Household overview and arrival status</p>
    </td>
    <td width="50%">
      <img src="assets/screenshots/daily-routine.png" alt="HOMEGUARD daily routine screen" />
      <p align="center"><strong>Daily routine</strong><br />Structured tasks and progress</p>
    </td>
  </tr>
  <tr>
    <td>
      <img src="assets/screenshots/safety-centre.png" alt="HOMEGUARD safety centre" />
      <p align="center"><strong>Safety centre</strong><br />Parent-led Help and Emergency workflows</p>
    </td>
    <td>
      <img src="assets/screenshots/activity-timeline.png" alt="HOMEGUARD activity timeline" />
      <p align="center"><strong>Activity timeline</strong><br />Recorded household workflow activity</p>
    </td>
  </tr>
  <tr>
    <td>
      <img src="assets/screenshots/experience-centre.png" alt="HOMEGUARD Experience Centre" />
      <p align="center"><strong>Experience Centre</strong><br />Isolated software demonstration environment</p>
    </td>
    <td>
      <img src="assets/screenshots/experience-guide.png" alt="HOMEGUARD Guide in the Experience Centre" />
      <p align="center"><strong>HOMEGUARD Guide</strong><br />Local, documentation-grounded product guidance</p>
    </td>
  </tr>
  <tr>
    <td colspan="2">
      <img src="assets/screenshots/settings-privacy.png" alt="HOMEGUARD settings and privacy centre" />
      <p align="center"><strong>Settings and privacy</strong><br />Application configuration and data controls</p>
    </td>
  </tr>
</table>

---

## Overview

The central design principle is simple: **an event is not proof**.

A door opening does not establish who entered. A child's spoken response does not become sensor verification. A timer expiring does not prove that a physical task was completed. HOMEGUARD preserves these distinctions in application state and presents them to the parent.

### What the prototype includes

- **Arrival workflow** — separates door-open detection, child self-confirmation, and parent confirmation.
- **Routine management** — ordered household tasks with create, edit, reorder, archive, restore, and historical-evidence safeguards.
- **Verification provenance** — distinguishes child-reported, parent-verified, sensor-verified, duration-elapsed, and unverified outcomes.
- **Parent dashboard** — household overview, daily routine, safety, activity, settings, and data/privacy controls.
- **Safety workflows** — explicit Help and Emergency states, acknowledgement separated from emergency clearance, and recovery handling.
- **Local persistence and access control** — SQLCipher-backed storage, parent authentication, TOTP, CSRF protection, role-based access control, and audit history.
- **Experience Centre** — isolated, ephemeral software demonstration environment with a local documentation-grounded HOMEGUARD Guide.
- **Virtual Hardware Lab** — clearly labelled Aiphone JQ-1ME and SwitchBot simulations; these are not live device integrations.
- **Experimental macOS speech adapter** — opt-in local speech-to-text bridge. Simulator providers remain the default; continuous microphone capture and text-to-speech remain outside the verified v1 integration.

## Architecture at a glance

The application keeps safety-critical decisions in deterministic services. Optional language-model or speech components do not authorize identity, task completion, or emergency clearance.

```text
Door / simulator event
        |
        v
Arrival state machine
        |
        +---- Child self-confirmation (unverified identity)
        |
        +---- Parent confirmation (authoritative confirmation)
        |
        v
Routine session and ordered tasks
        |
        v
Outcome recorded with verification provenance
        |
        v
Parent dashboard, activity history and audit trail
```

See [Architecture](docs/ARCHITECTURE.md), [System Design](docs/SYSTEM_DESIGN.md), and [State Machines](docs/STATE_MACHINES.md) for the detailed design.

## Technology

| Layer | Technologies |
|---|---|
| Frontend | React 19, TypeScript, Vite |
| Backend | Python 3.12+, FastAPI, Pydantic |
| Persistence | SQLCipher, SQLite migrations and repositories |
| Security | Argon2id, TOTP, CSRF protection, role-based access control |
| Quality | pytest, Ruff, mypy, frontend tests, Swift package tests |
| Native experiment | Swift, macOS Speech framework |

## Repository layout

```text
HOMEGUARD/
├── backend/homeguard/     # API, domain services, orchestration and adapters
├── frontend/              # React + TypeScript parent dashboard
├── speech_worker/         # Local speech-processing worker
├── native/macos_speech/   # Experimental macOS speech bridge
├── config/                # Example application configuration
├── scripts/               # Development setup, scenarios and verification helpers
├── tests/                 # Backend and integration tests
├── ops/                   # Operational verification helpers
├── assets/screenshots/    # Actual application screenshots used in this README
├── docs/                  # Architecture, setup, security, testing and handover docs
├── pyproject.toml
├── uv.lock
└── README.md
```

## Getting started

### Prerequisites

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/)
- Node.js and npm
- A platform supported by the project's SQLCipher dependency

### macOS

Open Terminal:

```bash
git clone https://github.com/kusoumya2006-netizen/HOMEGUARD.git
cd HOMEGUARD

uv sync --locked
npm --prefix frontend ci

mkdir -p local_dev_data
chmod 700 local_dev_data

export HOMEGUARD_APP__ENVIRONMENT=development
export HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data"
export HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=dev-local-sqlcipher-key-not-for-prod

uv run --offline python scripts/init_parent_account.py --help
```

Start the backend in the first Terminal window:

```bash
PYTHONPATH=backend uv run uvicorn --factory homeguard.app:create_app --host 127.0.0.1 --port 8443
```

Start the frontend in a second Terminal window:

```bash
cd /path/to/HOMEGUARD
npm --prefix frontend run dev -- --host 127.0.0.1
```

### Windows (PowerShell)

Open PowerShell:

```powershell
git clone https://github.com/kusoumya2006-netizen/HOMEGUARD.git
Set-Location HOMEGUARD

uv sync --locked
npm --prefix frontend ci

New-Item -ItemType Directory -Force local_dev_data | Out-Null

$env:HOMEGUARD_APP__ENVIRONMENT = "development"
$env:HOMEGUARD_PERSISTENCE__DATA_DIR = "$PWD\local_dev_data"
$env:HOMEGUARD_DEV_DB_KEY_PLACEHOLDER = "dev-local-sqlcipher-key-not-for-prod"

uv run --offline python scripts/init_parent_account.py --help
```

Start the backend in the first PowerShell window:

```powershell
$env:PYTHONPATH = "backend"
uv run uvicorn --factory homeguard.app:create_app --host 127.0.0.1 --port 8443
```

Start the frontend in a second PowerShell window:

```powershell
Set-Location path\to\HOMEGUARD
npm --prefix frontend run dev -- --host 127.0.0.1
```

Open the frontend at http://127.0.0.1:5173. Backend readiness is available at http://127.0.0.1:8443/readyz.

> **Development-only credentials:** The placeholder database key above is not suitable for production. Follow the [Setup Guide](docs/SETUP_GUIDE.md) for account initialization, configuration details, platform notes, and troubleshooting.

## Verification

Run the project checks from the repository root:

```bash
uv run --offline ruff check .
uv run --offline mypy backend tests scripts speech_worker
uv run --offline pytest -v
uv run --offline python scripts/run_dev_scenarios.py --json

npm --prefix frontend test
npm --prefix frontend run build
```

On Apple Silicon macOS with Swift 6 or newer:

```bash
cd native/macos_speech
swift test
```

The v1 verification report records the latest reported results: **188 backend tests passed**, **9/9 development scenarios passed**, **19 frontend tests passed**, **5 Swift tests passed**, and lint, type-check, and frontend build checks passed. See the [Final Verification Report](docs/FINAL_VERIFICATION_REPORT.md) for the recorded scope and limitations. These are documented results, not a claim that every command has just been rerun on your machine.

## Scope and limitations

| Capability | v1 status |
|---|---|
| Parent dashboard and household workflows | Implemented in software |
| Arrival, routine, Help and Emergency state handling | Implemented and tested in software/simulator workflows |
| SQLCipher persistence, authentication and access controls | Implemented and tested in software |
| Experience Centre and Virtual Hardware Lab | Software simulation only |
| Aiphone JQ-1ME and SwitchBot physical integration | Pending client hardware, protocol documentation and authorized access |
| Continuous microphone capture and production speech experience | Not verified as a complete integration |
| Production key custody, appliance hardening and LAN TLS deployment | Not completed |
| Safety certification and real-world child-safety validation | Not completed |

HOMEGUARD must not be represented as a live smart-home security system. Simulated device events are not real-world sensing, and software tests do not establish safety certification.

## Documentation

The documentation is grouped by purpose in the [Documentation Index](docs/README.md).

| Start here | Document |
|---|---|
| Install and run locally | [Setup Guide](docs/SETUP_GUIDE.md) |
| Understand components and data flow | [Architecture](docs/ARCHITECTURE.md) |
| Review security and data handling | [Security & Privacy](docs/SECURITY_AND_PRIVACY.md) |
| Explore API routes | [API Reference](docs/API_REFERENCE.md) |
| Run and interpret tests | [Testing](docs/TESTING.md) |
| Understand current release boundaries | [Project Release Status](docs/PROJECT_RELEASE_STATUS.md) |
| Prepare a software demonstration | [Client Demo Guide](docs/CLIENT_DEMO_GUIDE.md) |

## Maintainer

**Soumya K** · [GitHub](https://github.com/kusoumya2006-netizen)

---

<p align="center"><sub>HOMEGUARD AI · Local-first by design. Parent-led by principle. Explicit about its limits.</sub></p>
