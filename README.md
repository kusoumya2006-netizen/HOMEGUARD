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
| Parent dashboard and views | Implemented in frontend |
| FastAPI routes and session orchestration | Implemented in software |
| Routine runner and verification provenance | Implemented in software |
| SQLCipher persistence and recovery components | Implemented in software |
| Parent authentication, TOTP and access controls | Implemented in code; end-to-end UI flows need browser regression verification |
| Door and button behavior | Simulated |
| Speech input/output in app composition | Simulated |
| Production local ASR/TTS/LLM deployment | Not verified as a complete running pipeline |
| SwitchBot integration | Planned; no live adapter/device test verified |
| Off-site notifications | Outside the v1 scope |
| Safety certification | Not certified |

## 🎙 Native macOS speech feasibility check

A separate development-only experiment was run on an Apple Silicon MacBook Air to evaluate whether macOS Speech can provide an on-device transcription path before selecting or packaging a production STT engine. This experiment is **not wired into the HOMEGUARD application** and does not change the simulated speech providers used by the app.

| Check | Observed result |
|:--|:--|
| macOS environment | macOS 27.2.1 · Apple Silicon (`arm64`) |
| Swift toolchain | Swift 6.4.2 |
| Speech permission | Authorized |
| Microphone capture | Engine started; a separate capture check recorded 44.1 kHz mono input (127,890 samples) |
| Speech recognizer | `en-US` recognizer available; on-device recognition reported as supported |
| On-device transcription attempts | Two live attempts timed out without partial or final transcription text |
| Audio retention | Diagnostic capture was not retained as an audio file |

**Result:** microphone permission, capture startup and advertised on-device recognition support were confirmed, but successful transcription was **not**. The Speech framework callback path remains unresolved, so this is a feasibility investigation—not a working STT integration or evidence of reliable speech recognition.

**Next validation gate:** inspect captured audio levels and buffer delivery, then repeat a controlled transcription test and verify that partial/final callbacks arrive. Keep diagnostic audio and transcripts out of logs and avoid retaining child speech. Do not replace the simulator or claim production voice support until the complete local pipeline is demonstrated and privacy behavior is tested.

## ⚙ Built with

| Frontend | Backend & persistence | Application foundations |
|:--|:--|:--|
| React 19 | Python 3.12+ | Deterministic state machines |
| TypeScript · Vite | FastAPI · Pydantic | SQLCipher |
| CSS · Lucide | SQLCipher repositories | Argon2 · TOTP · CSRF |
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

### 2. Install backend dependencies

```bash
uv sync --locked
```

### 3. Start the backend

For a persistent local development data directory:

```bash
mkdir -p local_dev_data
HOMEGUARD_APP__ENVIRONMENT=development \
HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data" \
uv run python -m homeguard.app
```

The development API uses a loopback bind by default. Keep this terminal open.

### 4. Start the frontend

Open a second terminal:

```bash
cd HOMEGUARD/frontend
npm ci
npm run dev
```

Open the local URL printed by Vite (the current development setup is expected at `http://127.0.0.1:5173`).

### 5. Initialize a development parent account

Use the helper's help output to review the supported development account actions:

```bash
cd HOMEGUARD
HOMEGUARD_APP__ENVIRONMENT=development \
HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data" \
uv run python scripts/init_parent_account.py --help
```

Use a strong local password. Keep credentials, database files, backup archives and key material out of Git.

## 🧪 Quality checks

Run from the repository root:

```bash
uv run ruff check .
uv run mypy backend tests scripts
uv run pytest
npm --prefix frontend test
npm --prefix frontend run build
```

These are reproducible check commands, not a claim that a fresh test run was performed while preparing this README. See [Testing](docs/TESTING.md) for the test layout and verification gaps.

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
| [Architecture](docs/ARCHITECTURE.md) | Components, trust boundaries and data flow |
| [System design](docs/SYSTEM_DESIGN.md) | Deterministic control, persistence and failure handling |
| [Security & privacy](docs/SECURITY_AND_PRIVACY.md) | Authentication, authorization, encryption and data lifecycle |
| [Setup guide](docs/SETUP_GUIDE.md) | Installation, configuration and troubleshooting |
| [API reference](docs/API_REFERENCE.md) | Implemented route groups and endpoint inventory |
| [State machines](docs/STATE_MACHINES.md) | Arrival, routine, help and emergency semantics |
| [Testing](docs/TESTING.md) | Test structure and verification guidance |
| [Hardware integration](docs/HARDWARE_INTEGRATION.md) | Door adapter boundary and device integration status |
| [Limitations & roadmap](docs/LIMITATIONS.md) | Known gaps and future work |
| [Contributing](docs/CONTRIBUTING.md) | Development and contribution expectations |

## Credits

Designed and developed as the **HOMEGUARD AI** project by [Soumya K](https://github.com/kusoumya2006-netizen).

---

<p align="center">
  <sub>HOMEGUARD AI · A local-first prototype built around clarity, evidence and care.</sub>
</p>
