# HOMEGUARD AI

### A home that thinks ahead.

HOMEGUARD AI is a **local-first, privacy-preserving intelligent home operating system** that combines real Home Assistant hardware control, deterministic child-arrival and household-routine safety workflows, persistent Life Planner task management, encrypted on-device storage, Gmail productivity intelligence, and a local AI Companion — wrapped in a calm, editorial architectural interface.

> **Honest Project Status:** HOMEGUARD AI is an active engineering prototype and demonstrable software platform, **not** a safety-certified security alarm or substitute for adult supervision. See the verified status matrix below for exact boundaries between software verification, live Home Assistant verification, and pending physical/production steps.

---

## Core Design Principles

- **Events are evidence, not assumptions.** A door opening is not proof of identity. A child's spoken confirmation (`CHILD_REPORTED`) is not physical proof (`SENSOR_VERIFIED`). A timer expiring (`DURATION_ELAPSED`) does not prove physical completion.
- **Deterministic safety core.** Finite-state machines, persistence, RBAC, Step-Up re-authentication, CSRF checks, and emergency fast paths remain authoritative and never depend on an LLM.
- **Local-first privacy.** Household data lives in an encrypted SQLCipher database (`local_dev_data/homeguard.db`). Raw audio and child speech transcripts have **0s disk retention** and are redacted from diagnostic logs.
- **Real hardware, never fake controls.** Controls reflect actual Home Assistant entity capabilities (no fabricated brightness sliders on `onoff`-only lamps, no mock devices when HA is configured, explicit RoboVac exclusion).

---

## Architecture

```mermaid
flowchart LR
  UI["React + TypeScript + Vite\n(Editorial UI / Vercel)"] -->|HTTPS + Cookie + CSRF| API["FastAPI Backend\n(Persistent Host / Local Mac)"]
  API --> DB["SQLCipher Encrypted DB\n(Auth, FSM, Routines, Tasks, Audit)"]
  API --> HA["Home Assistant\n(REST + WebSocket, Private LAN)"]
  HA --> HW["SwitchBot Lock Ultra · Daikin ACs\nMeross Plug · ESP32 Proxy"]
  API --> AI["Ollama Local LLM\n(or Deterministic Fallback)"]
  API -. "Allowlisted OAuth 2.0\n(readonly + send)" .-> GMAIL["Gmail API\n(guardhome76@gmail.com)"]
```

### Persistent Task Management & Life Planner API

Tasks, schedules, recurring chores, and approved Gmail-to-task items persist directly in the encrypted SQLCipher database (`LIFE_PLANNER` / `HOUSEHOLD` repositories) and survive backend restarts:

| Method & Endpoint | Capability |
| --- | --- |
| `GET /api/v1/life-planner/overview` | Timeline groups (`OVERDUE`, `TODAY`, `TOMORROW`, `THIS_WEEK`, `NEXT_WEEK`, `LATER`, `UNCERTAIN`), counts, conflicts, and completed tasks |
| `POST /api/v1/life-planner/tasks` | Create persistent task (`title`, `description`, `due_date_local`, `priority`, `category`, `task_audience`, `recurrence`) |
| `PATCH /api/v1/life-planner/tasks/{task_id}` | Edit task title, description, due date, priority, category, or recurrence |
| `DELETE /api/v1/life-planner/tasks/{task_id}` | Delete task with authorization and CSRF |
| `POST /api/v1/life-planner/tasks/{task_id}/complete` | Mark complete with evidence provenance (`PARENT_VERIFIED` / `CHILD_REPORTED`) |
| `POST /api/v1/life-planner/tasks/{task_id}/reopen` | Reopen a completed task |
| `POST /api/v1/life-planner/dates` · `PATCH` · `DELETE` | Manage birthdays, appointments, deadlines, and calendar events |
| `POST /api/v1/life-planner/candidates/{item_id}/approve` | Atomically approve Gmail-extracted items into planner tasks (Step-Up + CSRF + deduplication) |

### Why the backend should stay persistent (not serverless)
A serverless Python function is a poor fit for HOMEGUARD's backend because it requires:
- Long-lived **Home Assistant WebSocket** listeners and **SSE** dashboard streams (`/api/v1/events/stream`).
- Persistent **SQLCipher** file storage with WAL mode and scheduled background tasks (reminders, Gmail sync, storage monitor).
- Private LAN reachability to **Home Assistant** (`192.168.64.x`) and local **Ollama** (`127.0.0.1:11434`).

Recommended topology: host the **frontend on Vercel** (with `VITE_HOMEGUARD_API_BASE_URL` pointing to your HTTPS backend origin), and run the **backend persistently** on a local Mac / Mac mini behind Tailscale Serve (or a private encrypted tunnel). Never expose Home Assistant or Ollama directly to the public internet.

---

## Verified Status Matrix

| Area | Status | Notes |
| --- | --- | --- |
| Backend quality (`ruff`, `mypy`, `pytest`) | **Verified** | `ruff` clean, `mypy` clean (`193` files), **`237/237` pytest passed** |
| Task, rollover, Gmail & auth suites | **Verified** | `17/17` passed (`test_life_planner.py`, `test_daily_task_lifecycle_and_rollover.py`, `test_gmail_weekly_intelligence.py`, `test_phase7_auth_rbac_and_parent_api.py`) |
| Frontend quality (`tsc`, `npm test`, `vite build`) | **Verified** | **`39/39` Node tests passed**, clean Vite production build |
| Persistent auth sessions (v16 `AUTH_SESSIONS`) | **Verified** | Stores SHA-256 hashed session IDs only; survives backend restarts |
| Editorial dual-polarity UI (`johntorres.co`-inspired) | **Verified (Demo Browser)** | Warm alabaster hero, 3:2 room carousel, obsidian hairline rows, full-screen nav overlay |
| Live Home Assistant discovery & state read | **Verified** | Connected to `http://192.168.64.3` (3 Daikin ACs, Meross lamp/plug, Lock Ultra, Keypad Vision, BT proxies, weather) |
| Parent-authorized HA allowlisting (`allowlist-batch`) | **Implemented & Tested** | Inline `Allow Control` & batch enable for `climate`/`light`/`switch`; `lock.*` stays individually approved |
| Physical SwitchBot `lock.unlock` | **Pending operator** | Intentionally gated by `LOCK_MONITORING_ONLY=true` + Step-Up + CSRF + `confirm_sensitive=true` |
| Gmail OAuth `.env` auto-loading | **Fixed & Verified** | `gmail.oauth_configured: True` loaded automatically from `.env` (skipped in `TEST` mode) |
| Live Gmail browser OAuth consent | **Pending operator** | Requires real interactive Google consent for `guardhome76@gmail.com` |
| Ollama local LLM inference | **Not installed locally** | Deterministic offline companion fallback is active until Ollama + model are installed |
| ESP32 Bluetooth Proxy & sensor expansion | **Documented** | See [ESP32_HARDWARE_GUIDE.md](docs/integrations/ESP32_HARDWARE_GUIDE.md); physical flashing pending |
| Regional profiles (`Japan`/`India`) | **Helper added** | [regional.ts](frontend/src/regional.ts) supports `JP`/`IN`, `JPY`/`INR`, `JST`/`IST`, `°C`/`°F` |
| Production Vercel + Tailscale live sign-in | **Pending deploy** | Local build & `vercel.json` rewrite tests pass; verify on live HTTPS deployment |

---

## Repository Guide

| Folder | What you will find |
| --- | --- |
| `frontend/` | The React dashboard, editorial design system, room imagery, and Node tests. |
| `backend/homeguard/api/` | FastAPI endpoints (`auth`, `life_planner`, `home_assistant`, `gmail`, `household`, `smarthome`). |
| `backend/homeguard/domain/` | Core household, schedule, and deterministic FSM rules. |
| `backend/homeguard/tasks/` | Occurrence-based task lifecycle logic. |
| `backend/homeguard/life_planner/` | Persistent planner service and grouping models. |
| `backend/homeguard/adapters/` | Home Assistant, SwitchBot, door simulator, speech, and AI adapters. |
| `backend/homeguard/persistence/` | SQLCipher database, migrations (`v1`–`v16`), backup, and repositories. |
| `backend/homeguard/security/` | Argon2id, TOTP, CSRF, RBAC, Step-Up, and persistent hashed sessions. |
| `native/` | Native macOS application and speech components. |
| `speech_worker/` | Speech worker process. |
| `tests/` | Backend unit, integration, privacy, and reliability tests. |
| `docs/` | Setup, architecture, ESP32, SwitchBot, security, and release documentation. |
| `scripts/` | Development, setup, and verification scripts. |

---

## Technology Stack

- **Frontend:** React, TypeScript, Vite, Vanilla CSS (Editorial Design System)
- **Backend:** Python 3.12+, FastAPI, Pydantic v2, Uvicorn, SQLCipher (`rotki-pysqlcipher3`), Argon2id, offline TOTP
- **Integrations:** Home Assistant (REST + WebSocket), Google Gmail API (OAuth 2.0 + PKCE `S256`), Ollama (local loopback/LAN only)
- **Testing & QA:** pytest, Ruff, MyPy (strict), TypeScript, Node test runner, Swift tests (experimental macOS speech adapter)

---

## Quick Start (Local Development)

### 1. Install dependencies
```bash
git clone https://github.com/kusoumya2006-netizen/HOMEGUARD.git
cd HOMEGUARD
uv sync --locked
npm --prefix frontend ci
```

### 2. Configure environment variables
Copy `.env.example` to `.env` (backend secrets stay **strictly local** and are gitignored):

| Variable | Purpose |
| --- | --- |
| `HOMEGUARD_ENV` | `development` / `test` / `local_appliance` |
| `HOMEGUARD_PERSISTENCE__DATA_DIR` | Persistent SQLCipher directory (e.g. `$PWD/local_dev_data`) |
| `HOMEGUARD_GMAIL__CLIENT_ID` | Google OAuth 2.0 client ID |
| `HOMEGUARD_GMAIL__CLIENT_SECRET` | Optional for public PKCE; required for Web application OAuth client |
| `HOMEGUARD_GMAIL__REDIRECT_URI` | Local default: `http://127.0.0.1:5173/api/integrations/gmail/callback` |
| `HOMEGUARD_HOME_ASSISTANT__ENABLED` | `true` to enable Home Assistant integration |
| `HOMEGUARD_HOME_ASSISTANT__BASE_URL` | Private LAN Home Assistant URL (e.g. `http://192.168.64.3`) |
| `HOMEGUARD_HOME_ASSISTANT__TOKEN` | Home Assistant long-lived access token |
| `HOMEGUARD_HOME_ASSISTANT__LOCK_MONITORING_ONLY` | Keep `true` until running a supervised physical unlock test |
| `VITE_HOMEGUARD_API_BASE_URL` | *(Frontend production only)* HTTPS FastAPI backend origin (no path/query) |

> `load_settings()` automatically loads unset `HOMEGUARD_*` keys from `.env` outside `TEST` mode, and never overrides explicit shell exports (e.g. `source .env.ha.local`).

### 3. Start the backend
```bash
# Auto-attaches local_dev_data/homeguard.db in DEVELOPMENT mode:
set -a && source .env.ha.local && set +a
export HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data"
.venv/bin/python -m homeguard.app
```
Or explicitly via Uvicorn ASGI **factory** (`--factory` is required; `homeguard.app` exports `create_app`, not `app`):
```bash
export HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data"
PYTHONPATH=backend .venv/bin/uvicorn --factory homeguard.app:create_app --host 127.0.0.1 --port 8443
```

### 4. Start the frontend
```bash
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173
```
Verify readiness: `curl -i http://127.0.0.1:8443/readyz`

---

## Documentation Index

- [ESP32 Hardware & Bluetooth Proxy Guide](docs/integrations/ESP32_HARDWARE_GUIDE.md)
- [SwitchBot & Home Assistant Integration](docs/integrations/SWITCHBOT_HOME_ASSISTANT_INTEGRATION.md)
- [Hardware Integration Overview](docs/integrations/HARDWARE_INTEGRATION.md)
- [Home Assistant Entity Map](HOMEGUARD_HA_ENTITY_MAP.md)
- [Local Infrastructure & Setup](docs/LOCAL_INFRASTRUCTURE_AND_SETUP.md)
- [Setup Guide](docs/getting-started/SETUP_GUIDE.md)
- [Architecture](docs/architecture/ARCHITECTURE.md)
- [Security & Privacy](docs/security/SECURITY_AND_PRIVACY.md)
- [Recovery & Backup](docs/operations/RECOVERY_AND_BACKUP.md)

---

## Verification Commands

```bash
# Backend
.venv/bin/ruff check .
.venv/bin/mypy backend tests scripts speech_worker
.venv/bin/pytest -W ignore --tb=short

# Frontend
cd frontend && npx tsc --noEmit && npm test && npm run build
```

---

## Security & Privacy Guarantees

- Argon2id password hashing + optional two-phase TOTP MFA + CSRF tokens + ≤5-minute Step-Up re-authentication for sensitive actions.
- Encrypted SQLCipher database; persistent sessions store **SHA-256 hashes** only (raw session IDs are never written to disk).
- Default-deny Integration Gateway restricting outbound hosts strictly to `accounts.google.com`, `oauth2.googleapis.com`, and `gmail.googleapis.com`.
- Strict Gmail scope enforcement (`gmail.readonly` + `gmail.send` only; `gmail.modify`, `gmail.compose`, `gmail.insert`, and `mail.google.com` are rejected).
- Zero raw audio persistence and structured allowlisted diagnostic logging.
- Explicit exclusion of cameras and RoboVac entities from the household dashboard.

---

## Repository & Credits

- **Repository:** [kusoumya2006-netizen/HOMEGUARD](https://github.com/kusoumya2006-netizen/HOMEGUARD)
- **Maintainer / Repository Owner:** `kusoumya2006-netizen`
- **Contributor Credits:** Verified project contributors including Thoufik *(add exact full name, role, and profile links before publishing)*.

---

## License & Disclaimer

Development prototype provided without safety certification. Do not rely on HOMEGUARD AI as a sole security system, alarm, or emergency dispatch service.
