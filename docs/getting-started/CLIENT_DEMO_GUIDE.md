# HOMEGUARD AI — Client Demonstration Guide

> **Demonstration Boundary:** HOMEGUARD AI ships in **simulator-first mode** (`DEVELOPMENT` environment, `SimulatorAdapter`, `SimulatedSTTProvider`). This guide demonstrates complete end-to-end backend, persistence, authentication, deterministic state-machine, voice-flow, emergency, and parent-dashboard software behavior without physical smart-door hardware or production/safety certification.

---

## Simulated vs. Real Software Capabilities

| Capability in Demo | Backing Implementation | Classification |
| :--- | :--- | :--- |
| FastAPI server, SQLCipher encrypted DB, Argon2id + TOTP auth, RBAC, CSRF, SSE | Live production-style backend code (`backend/homeguard/`) | **Real Software (Verified)** |
| 15-state deterministic FSM, seeded 3-step default routine (+ parent CRUD), audit triggers, backup/recovery | Live deterministic engine & SQLite/SQLCipher triggers | **Real Software (Verified)** |
| React + Vite Parent Dashboard (Home, Daily Routine, Safety, Activity, Settings) | Live UI connected to FastAPI REST & SSE APIs | **Real Software (Verified)** |
| Smart-door events, heartbeat, emergency long-press, simulated voice prompt/turn | `SimulatorAdapter`, `/dev/simulator/*` endpoints | **Simulated Hardware/Input** |
| Default speech recognition & TTS fallback | `SimulatedSTTProvider` / in-memory chime & fallback | **Simulated Speech Provider** |
| Native macOS Apple Speech CLI bridge (`native/macos_speech/`) | Experimental local-only adapter (opt-in, disabled by default) | **Experimental (Deferred Default)** |

---

## Prerequisites

- Python `3.12+` with dependencies installed via `uv sync --locked`
- Node.js `20+` with frontend dependencies installed via `npm --prefix frontend install`
- Development data directory initialized with `0700` permissions (e.g., `./local_dev_data`) and an initialized `ADMIN_PARENT` account (`parent`). See the root [README](../../README.md) for setup commands.

---

## Reproducible 12-Step Client Demonstration Sequence

### Step 1 — Launch HOMEGUARD

Start the FastAPI backend in terminal 1 from the repository root:

```bash
chmod 700 local_dev_data
HOMEGUARD_APP__ENVIRONMENT=development \
HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data" \
HOMEGUARD_DEV_DB_KEY_PLACEHOLDER=dev-local-sqlcipher-key-not-for-prod \
uv run --offline python -m homeguard.app
```

Start the Vite frontend in terminal 2:

```bash
npm --prefix frontend run dev
```

Verify readiness in a browser or shell:
- Backend readiness: `http://127.0.0.1:8443/readyz` returns HTTP `200` with `database_ready: true`.
- Parent UI: `http://127.0.0.1:5173`.

### Step 2 — Log In as Parent

1. Open `http://127.0.0.1:5173`.
2. Sign in with the `parent` (`ADMIN_PARENT`) username and password (plus 6-digit TOTP code if TOTP was previously enrolled in Settings).
3. Observe the **Home** dashboard header greeting, large live local clock, calm Household Status summary, and Connection indicator (`Connected`).

### Step 3 — Show Simulator Mode

1. Inspect the **Home → Device health** panel and **Settings** page: adapter status clearly shows simulator mode rather than claiming connected physical hardware.
2. Open **Development Diagnostics — Simulator Only** (only exposed in `DEVELOPMENT` mode, isolated from ordinary parent screens) to access simulator triggers alongside live FSM state and SQLCipher status.

### Step 4 — Trigger Simulated Door Opening

1. In **Development Diagnostics**, trigger a simulated front door opening (`DOOR_OPEN` via `POST /dev/simulator/door/event`).
2. Switch back to **Home** (updates arrive automatically over SSE `/api/v1/events/stream`).
3. Confirm the **Arrival** card displays *"Front door opened"* (`DOOR_OPEN_DETECTED`) and prompts for arrival confirmation.
4. Highlight to the client: **a physical door opening alone never marks a child as verified.**

### Step 5 — Show Arrival Verification

1. In **Development Diagnostics**, optionally simulate a child check-in (`POST /dev/simulator/arrival/confirm-child`).
2. Observe on **Home** that the arrival state changes to *"Child check-in received — identity not verified"* (`CHILD_SELF_CONFIRMED`).
3. Highlight the explicit safety invariant: self-confirmation or voice input never establishes identity or upgrades trust to `PARENT_CONFIRMED`.

### Step 6 — Confirm Arrival Through the Parent Dashboard

1. On the **Home** (or **Safety**) screen, click the parent **Confirm arrival** action (`POST /api/v1/sessions/{session_id}/confirm-arrival`).
2. Verify the arrival state transitions authoritatively to *"Arrival confirmed by parent"* (`PARENT_CONFIRMED`) and the deterministic FSM moves into `SESSION_ACTIVE` / `TASK_PROMPTING`.

### Step 7 — Start a Household Routine

1. Navigate to **Daily Routine**.
2. Observe the three default household routine steps loaded from SQLCipher persistence (`TaskDefaultsSettings.demo_routine_steps`), which parents can extend, edit, reorder, or safely remove via Routine CRUD:
   1. Put your backpack in its place.
   2. Wash your hands.
   3. Drink some water.
   *(Optional custom additions such as "Wash your lunchbox" or "Take a bath" can be created right from Daily Routine.)*
3. Point out the explicit verification method and trust labels supported across steps (`Sensor verified`, `Parent verified`, `Child reported`, `Duration elapsed`, `Unverified`).

### Step 8 — Demonstrate Task Progression

1. Trigger a simulated task action or override from **Daily Routine** (`POST /api/v1/sessions/{session_id}/steps/{step_id}/override`) or simulator completion.
2. Show how a child-reported completion renders clearly as **Child reported** (`CHILD_REPORTED`), visually distinct from **Parent verified** (`PARENT_VERIFIED`).
3. Emphasize that timers elapsing (`DURATION_ELAPSED`) or unmapped events can never upgrade a step to `SENSOR_VERIFIED`.

### Step 9 — Demonstrate Safe Voice-Provider Fallback

1. In **Development Diagnostics**, exercise the voice prompt and turn simulator (`GET /dev/simulator/voice/prompt` and `POST /dev/simulator/voice/turn`).
2. Show three safe outcomes:
   - Positive reply (e.g., `"yes"`): advances deterministic state as `CHILD_REPORTED` (never `SENSOR_VERIFIED` or `PARENT_VERIFIED`).
   - Unclear / negative reply: prompts gently without advancing completion.
   - Silent / degraded ASR fallback: handles unavailable audio gracefully, while enforcing zero raw child transcript/audio retention in logs or database by default.

### Step 10 — Demonstrate Emergency Test Mode

1. In **Development Diagnostics**, trigger an emergency test event (`POST /dev/simulator/safety/emergency` or long-press button simulation).
2. Observe immediate transition to `EMERGENCY_ACTIVE` across **Home** and **Safety** (calm visual mode shifts immediately to high-visibility emergency alert banners).
3. On **Safety**, click **Acknowledge emergency** (`POST /api/v1/alerts/{alert_id}/ack-emergency`): explain that acknowledgement silences the alarm indicator **without clearing the emergency**.
4. Click **Clear emergency** (`POST /api/v1/alerts/{alert_id}/clear-emergency`), complete the required **step-up password/TOTP verification**, and confirm `EMERGENCY_ACTIVE` clears cleanly only after authenticated parent authorization.

### Step 11 — Show Audit History

1. Navigate to the **Activity** page (`GET /api/v1/audit-logs`).
2. Show the chronological, human-readable timeline recording arrival events, parent confirmation, task verification, emergency trigger/acknowledgement/clearance, and authentication actions.
3. Expand an entry to inspect underlying actor, outcome, and structured metadata—highlighting SQLCipher append-only triggers preventing audit deletion or tampering.

### Step 12 — Restart the Application and Demonstrate Persistence

1. Note the current household state and recent **Activity** timeline items.
2. Stop the Uvicorn backend process (`Ctrl+C`) in terminal 1, then start it again with the exact same `HOMEGUARD_PERSISTENCE__DATA_DIR="$PWD/local_dev_data"` and key settings.
3. Refresh the browser (`http://127.0.0.1:5173`).
4. Confirm:
   - All `PARENT_ACCOUNTS`, active or recovered sessions, routine step states, and `AUDIT_LOGS` persist across restart.
   - No duplicate sessions or false physical task completions are manufactured during startup reconciliation.
   - Sign out (`POST /api/v1/auth/logout`) to conclude the demo cleanly.
