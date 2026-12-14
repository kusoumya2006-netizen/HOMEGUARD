<p align="center">
  <img src="assets/readme-hero.svg" alt="HOMEGUARD AI — A calmer, more considered way to guide the after-school routine" width="100%" />
</p>

<p align="center">
  <strong>A LOCAL-FIRST HOME-ENTRY & ROUTINE COMPANION</strong>
  <br />
  <sub>Deterministic guidance · Parent oversight · Privacy-conscious by design</sub>
</p>

<p align="center">
  <a href="#-the-idea"><strong>THE IDEA</strong></a>
  &nbsp; · &nbsp;
  <a href="#-what-it-does">FEATURES</a>
  &nbsp; · &nbsp;
  <a href="#-how-it-works">HOW IT WORKS</a>
  &nbsp; · &nbsp;
  <a href="#-get-started">GET STARTED</a>
  &nbsp; · &nbsp;
  <a href="docs/ARCHITECTURE.md">ARCHITECTURE</a>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.12%2B-242321?style=flat-square&logo=python&logoColor=E9B58B" />
  <img alt="React" src="https://img.shields.io/badge/React-19-242321?style=flat-square&logo=react&logoColor=E9B58B" />
  <img alt="TypeScript" src="https://img.shields.io/badge/TypeScript-5.8-242321?style=flat-square&logo=typescript&logoColor=E9B58B" />
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-242321?style=flat-square&logo=fastapi&logoColor=E9B58B" />
  <img alt="SQLCipher" src="https://img.shields.io/badge/SQLCipher-Encrypted%20storage-242321?style=flat-square&logo=sqlite&logoColor=E9B58B" />
</p>

<p align="center">
  <a href="https://github.com/kusoumya2006-netizen/HOMEGUARD"><strong>✦ EXPLORE THE REPOSITORY</strong></a>
  &nbsp; · &nbsp;
  <a href="docs/SETUP_GUIDE.md">Setup guide</a>
  &nbsp; · &nbsp;
  <a href="docs/API_REFERENCE.md">API reference</a>
</p>

---

> [!IMPORTANT]
> **HOMEGUARD AI is an experimental development prototype. It is not production-ready, not safety-certified, and is not a substitute for adult supervision or emergency services.** Physical door, button, microphone and speaker integrations are not verified as connected. Simulator events are not real-world sensing.

## ✦ The idea

**Coming home should feel simple. The technology behind it should be thoughtful.**

HOMEGUARD AI explores a privacy-conscious way to guide a child through an after-school routine while giving a parent a clear, local dashboard to oversee progress.

Instead of treating every spoken “done” as proof, HOMEGUARD keeps track of *how* a task was completed. Instead of handing safety decisions to a language model, it uses deterministic application logic for state transitions, verification and escalation.

The goal is a calmer household workflow — with clear boundaries around trust, evidence and privacy.

## ✦ What it does

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>01 / A considered arrival flow</h3>
      Separate a door-open event from arrival confirmation. A child's self-report is never silently treated as verified identity.
    </td>
    <td width="50%" valign="top">
      <h3>02 / One step at a time</h3>
      Represent the after-school routine as explicit, ordered tasks that a parent can review and manage.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>03 / Evidence, not assumptions</h3>
      Distinguish child-reported, parent-verified, sensor-verified, duration-elapsed and unverified outcomes.
    </td>
    <td width="50%" valign="top">
      <h3>04 / A parent in the loop</h3>
      Give parents a local dashboard for household status, routine oversight, account access and activity.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>05 / Help and emergency workflows</h3>
      Keep help, acknowledgement, emergency clearance and storage recovery as explicit application states.
    </td>
    <td width="50%" valign="top">
      <h3>06 / Privacy-conscious foundations</h3>
      Use encrypted local persistence, bounded data handling and logging rules that prohibit raw child speech and audio payloads.
    </td>
  </tr>
</table>

## ↳ How it works

The application is organized around a deterministic control path. Optional AI assistance is not the authority for safety-critical decisions.

```text
  A door event is received
           │
           ▼
  Arrival state is established
  (door event ≠ identity proof)
           │
           ▼
  Parent / session workflow begins
           │
           ▼
  Routine steps are presented
           │
           ▼
  Each outcome keeps its evidence type
           │
           ▼
  Parent dashboard reflects the state
```

**The important distinction:** a child report, a parent confirmation, a sensor event and an elapsed timer are not interchangeable forms of evidence.

## ✦ The engineering behind it

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>DETERMINISTIC CONTROL</h3>
      Arrival/session orchestration, routine execution, verification rules, reminder scheduling and safety transitions live in explicit application services.
    </td>
    <td width="50%" valign="top">
      <h3>LOCAL PERSISTENCE</h3>
      SQLCipher-backed storage, migrations, repositories, backup/restore workflows and recovery checks support the local-first design.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>ACCESS CONTROL</h3>
      Parent authentication, session handling, CSRF protection, TOTP support and a fail-closed role/permission model protect dashboard actions.
    </td>
    <td width="50%" valign="top">
      <h3>ADAPTER BOUNDARIES</h3>
      Vendor-independent door and speech interfaces keep device-specific implementations separate from orchestration. Current app composition uses simulators.
    </td>
  </tr>
</table>

## ✦ Implementation status

A clear distinction between software implementation and physical integration matters for a project like this.

| Area | Current repository status |
|:--|:--|
| Parent dashboard and views | Implemented in frontend (`Home`, `Daily Routine`, `Safety`, `Activity`, `Experience Centre`, `Settings & Data Privacy Centre`) |
| Experience Centre & HOMEGUARD Guide | Implemented & verified in software (ephemeral isolated SQLCipher demo sandbox, Virtual Hardware Lab for Aiphone JQ-1ME & SwitchBot, architecture explorer, Beginner/Technical learning mode, local doc-grounded AI Guide + Client Presentation Mode) |
| FastAPI routes and session orchestration | Implemented in software |
| Routine runner, full CRUD, archive & verification provenance | Implemented and verified in software (`create`, `edit`, `reorder`, `archive`/`restore`, historical-safe `delete`) |
| Data & Privacy Centre | Implemented and verified (`GET /api/v1/sessions`, `/api/v1/privacy/overview`, step-up household governance preserving immutable `AUDIT_LOGS`) |
| SQLCipher persistence and recovery components | Implemented in software |
| Parent authentication, TOTP and access controls | Implemented and verified in software & live browser (`Argon2id`, two-phase QR TOTP, household RBAC, step-up clearance) |
| Door and button behavior | Simulated by default (`SimulatorAdapter`); deferred client abstraction ready (`DeferredClientDoorAdapter`) |
| Speech input/output in app composition | Simulated by default (`SimulatedSTTProvider`); opt-in macOS native stdio STT bridge implemented (`native/macos_speech/` + `MacOSNativeSTTProvider`) |
| Native macOS TTS / continuous wake-word audio | Simulated (`SimulatedTTSProvider`, `SimulatedAudioDeviceDriver`) |
| Deferred vendor hardware client integration | API-ready abstraction (`backend/homeguard/adapters/door/deferred_client/`); pending client API spec and hardware |
| Off-site notifications | Outside the v1 scope |
| Safety certification | Not certified |

## 🎙 Native macOS on-device speech adapter (experimental)

An experimental, local-only macOS Speech integration lives in `native/macos_speech/` (`HomeguardSpeechCore`, `homeguard-macos-speech`) paired with `MacOSNativeSTTProvider` (`backend/homeguard/adapters/speech/macos_native.py`) behind `STTProvider`:

- **Verified baseline (Apple Silicon, macOS 27.2.1, Swift 6.4.2):** On-device `SFSpeechRecognizer(en-US)` (`requiresOnDeviceRecognition = true`), `AVAudioEngine` capture (`44.1 kHz` mono `Float32`), in-memory `16 kHz PCM16 mono` conversion, and Python → `homeguard-macos-speech` stdio JSON IPC (`health_check=True`, empty/silence handling) are implemented and unit-tested (`swift test` + `pytest`).
- **Privacy & defaults:** Audio and transcripts never touch disk or logs, temporary buffers are zeroized, and `adapters.speech_provider` stays `"simulator"` by default in development, tests, and unconfigured deployments.
- **Unresolved deployment gates:** Unbundled CLI execution does not carry `.app` bundle `Info.plist` TCC entitlements, TTS/continuous mic capture remain simulated, and real child speech acoustics are not yet validated.

## ⚙ Built with

| Frontend | Backend & persistence | Application foundations |
|:--|:--|:--|
| React 19 | Python 3.12+ | Deterministic state machines |
| TypeScript · Vite | FastAPI · Pydantic | SQLCipher |
| CSS · Inline SVG icons | SQLCipher repositories | Argon2 · TOTP · CSRF |

## 🧱 Major modules

| Module / Directory | Responsibility |
|:--|:--|
| `backend/homeguard/api/` | FastAPI routers (`auth`, `parent`, `experience`, `events` SSE, `health`, `dev_simulator`) |
| `backend/homeguard/experience/` | Isolated ephemeral `ExperienceDemoManager` & local doc-grounded `HomeguardGuideService` |
| `backend/homeguard/orchestrator/` | `ArrivalController` (15-state FSM) and `OperationalRecoveryCoordinator` (3-gate storage recovery) |
| `backend/homeguard/tasks/` | Sequential routine `TaskRunner`, durable `ReminderScheduler`, verification invariants, deterministic voice handler |
| `backend/homeguard/safety/` | `SafetyCoordinator` emergency fast path, acoustic/phrase signals, alarm ack vs. step-up clearance |
| `backend/homeguard/security/` | Argon2id password hashing, two-phase TOTP, sessions, CSRF, fail-closed 8-domain RBAC |
| `backend/homeguard/persistence/` | SQLCipher connection, `PrimaryWriterCoordinator`, migrations `v1..v5`, repositories, backup/restore, `0700` fs checks |
| `backend/homeguard/adapters/` | `DoorAdapterPort` (`SimulatorAdapter`, `deferred_client/`), `STTProvider`/`TTSProvider` (`Simulated*`, `MacOSNativeSTTProvider`) |
| `speech_worker/` & `native/macos_speech/` | Local RAM audio worker and experimental macOS Swift `SFSpeechRecognizer` CLI bridge |
| `frontend/src/` | React 19 + TypeScript + Vite Dashboard (`Home`, `Daily Routine`, `Safety`, `Activity`, `Experience Centre`, `Settings` + Data & Privacy Centre, `HomeguardGuideDrawer`, `Diagnostics`) |
| `scripts/` | Development initialization (`init_parent_account.py`), 9-scenario runner (`run_dev_scenarios.py`), and local SQLCipher/offline checks |
| Responsive dashboard | pytest · Ruff · mypy | Adapter interfaces · SSE |

## 🚀 Get started

### Requirements

- Python 3.12 or newer
- `uv`
- Node.js and npm compatible with the checked-in lockfile
- A platform supported by the project's SQLCipher dependency

### 1. Clone the repository

```bash
git clone https://github.com/kusoumya2006-netizen/HOMEGUARD.git
cd HOMEGUARD
```

### 2. Install dependencies & configure environment

```bash
uv sync --locked
npm --prefix frontend ci
```

Copy `.env.example` or export environment variables (see `config/homeguard.example.yaml` for baseline YAML options):
- `HOMEGUARD_APP__ENVIRONMENT=development` (`development`, `test`, or `local_appliance`)
- `HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data"`
- `HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=<dev-local-key>` (development placeholder; OS keystore integration required for appliance production)

### 3. Set up the SQLCipher database & parent account

Create the persistent directory with strict owner-only permissions (`0700` is enforced by `fs_security.py`):

```bash
mkdir -p local_dev_data
chmod 700 local_dev_data
```

Initialize the `ADMIN_PARENT` account (`parent`) before first sign-in (run `--help` to see all options):

```bash
HOMEGUARD_APP__ENVIRONMENT=development \
HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data" \
HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=dev-local-sqlcipher-key-not-for-prod \
uv run --offline python scripts/init_parent_account.py \
  --data-dir "$PWD/local_dev_data" \
  --username parent
```

Use a strong local password. Keep credentials, database files, backup archives and key material out of Git.

### 4. Start the backend

```bash
PYTHONPATH=backend \
HOMEGUARD_APP__ENVIRONMENT=development \
HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data" \
HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=dev-local-sqlcipher-key-not-for-prod \
uv run uvicorn --factory homeguard.app:create_app --host 127.0.0.1 --port 8443
```

The API binds to loopback at `127.0.0.1:8443` and runs forward migrations automatically on startup. It is launched through the `homeguard.app:create_app` ASGI factory (`GET http://127.0.0.1:8443/readyz`). Keep this terminal open.

### 5. Start the frontend

Open a second terminal:

```bash
npm --prefix frontend run dev
```

Open the local URL printed by Vite (`http://127.0.0.1:5173`), which proxies `/api`, `/dev`, `/healthz`, and `/readyz` to `127.0.0.1:8443`.

### 6. Simulator demonstration

With both servers running in `DEVELOPMENT` mode, sign in at `http://127.0.0.1:5173` and use the isolated **Development Diagnostics — Simulator Only** view to simulate front-door openings, child check-in, routine voice turns, and emergency fast-path alerts while watching SSE updates, audit logs, and restart persistence on the parent views. See the full 12-step walkthrough in [Client demonstration guide](docs/CLIENT_DEMO_GUIDE.md).

## 🧪 Quality checks

Run from the repository root:

```bash
uv run --offline ruff check .
uv run --offline mypy backend tests scripts speech_worker
uv run --offline pytest -v
uv run --offline python scripts/run_dev_scenarios.py --json
npm --prefix frontend test
npm --prefix frontend run build
```

On Apple Silicon macOS (with Swift 6+), run the native speech unit tests:

```bash
cd native/macos_speech && swift test
```

See [Testing](docs/TESTING.md) and [Project release status](docs/PROJECT_RELEASE_STATUS.md) for verified test suites and coverage scope.

## 🔐 Privacy & safety boundaries

- Raw child utterances, transcripts and audio payloads must not be written to application logs.
- A door-open event is not identity verification.
- A child's spoken confirmation is not sensor proof.
- A timer expiring does not prove physical task completion.
- LLM output does not own safety-critical transitions or authorization.
- Simulator routes and simulated providers must not be mistaken for physical device integrations.
- Production OS-backed key custody, appliance hardening and physical hardware validation remain open work.

## Project documentation

| Guide | Description |
|:--|:--|
| [Technical handover](docs/TECHNICAL_HANDOVER.md) | Complete architecture diagram, database schema, FSM, auth, and recovery guide |
| [Client demonstration guide](docs/CLIENT_DEMO_GUIDE.md) | Reproducible 12-step client demonstration sequence (simulator vs. hardware) |
| [Client API requirements](docs/CLIENT_API_REQUIREMENTS.md) | Pending client hardware/API specs and `DoorAdapterPort` integration path |
| [Project release status](docs/PROJECT_RELEASE_STATUS.md) | Evidence-backed freeze status across software, simulator, hardware, and safety gates |
| [Final verification report](docs/FINAL_VERIFICATION_REPORT.md) | Final stabilization results, module classification, and SwitchBot readiness |
| [Final acceptance report](docs/FINAL_ACCEPTANCE_REPORT.md) | Live demo QA audit, test results, and release readiness verdict |
| [Incident report](docs/INCIDENT_REPORT.md) | Root-cause analysis & safe recovery of 2026-12-14 SQLCipher deadlock |
| [Database concurrency](docs/DATABASE_CONCURRENCY.md) | Lock hierarchy, VFS serialization, and FastAPI offloading rules |
| [Recovery & backup](docs/RECOVERY_AND_BACKUP.md) | SQLite-safe pre-recovery backup and post-restart verification |
| [Architecture](docs/ARCHITECTURE.md) | Components, trust boundaries and data flow |
| [System design](docs/SYSTEM_DESIGN.md) | Deterministic control, persistence and failure handling |
| [Security & privacy](docs/SECURITY_AND_PRIVACY.md) | Authentication, authorization, encryption and data lifecycle |
| [Setup guide](docs/SETUP_GUIDE.md) | Installation, configuration and troubleshooting |
| [API reference](docs/API_REFERENCE.md) | Implemented route groups and endpoint inventory |
| [State machines](docs/STATE_MACHINES.md) | Arrival, routine, help and emergency semantics |
| [Testing](docs/TESTING.md) | Test structure and verification guidance |
| [Hardware integration](docs/HARDWARE_INTEGRATION.md) | Door adapter boundary and device integration status |
| [Client integration checklist](docs/CLIENT_INTEGRATION_CHECKLIST.md) | External client hardware/API dependencies and completion classification |
| [Limitations & roadmap](docs/LIMITATIONS.md) | Known gaps and future work |
| [Contributing](docs/CONTRIBUTING.md) | Development and contribution expectations |

## Credits

Designed and developed as the **HOMEGUARD AI** project by [Soumya K](https://github.com/kusoumya2006-netizen).

---

<p align="center">
  <sub>HOMEGUARD AI · A local-first prototype built around clarity, evidence and care.</sub>
</p>
