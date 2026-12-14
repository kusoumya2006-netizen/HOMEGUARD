# HOMEGUARD AI — Technical Handover

> **System Scope Notice:** HOMEGUARD AI is a **local-first, privacy-first software prototype** verified in simulator mode (`DEVELOPMENT` environment). Physical smart-door vendor integration, physical hardware soak testing, and formal safety certification remain deferred.

---

## 1. System Architecture

HOMEGUARD AI runs as a loopback-bound local web appliance on macOS/POSIX hosts with zero required cloud dependencies. Deterministic backend state transitions own arrival verification, routine progression, reminders, and emergency safety; AI/speech components remain advisory/input signals only.

```mermaid
flowchart TD
    UI["React + Vite Parent Dashboard\n(Home, Routine, Safety, Activity, Settings, Diagnostics)"]
    API["FastAPI Application Layer\n(auth, parent, events SSE, health, dev_simulator)"]
    SEC["Security & RBAC\n(Argon2id, Two-Phase TOTP, Sessions, CSRF, 8-Domain RBAC, Step-Up)"]
    ORCH["Orchestration & Recovery\n(ArrivalController, OperationalRecoveryCoordinator)"]
    TASKS["Deterministic Routine Engine\n(TaskRunner, ReminderScheduler, Verification, Voice)"]
    SAFETY["Safety Coordinator\n(Button Fast-Path, Emergency Phrases, Acoustic Monitor, Pre-cached Audio)"]
    PORTS["Vendor-Independent Adapter Ports"]
    DOOR["DoorAdapterPort\n- SimulatorAdapter (default)\n- DeferredClientDoorAdapter (opt-in placeholder)"]
    SPEECH["STTProvider / TTSProvider / AudioDevicePort\n- Simulated Providers (default)\n- MacOSNativeSTTProvider -> native/macos_speech (opt-in)"]
    PERSIST["SQLCipher Persistence Layer\n(14 Core Tables, v1-v5 Migrations, Append-Only Audit, Encrypted Backup/Restore)"]

    UI <-->|"REST + CSRF + Cookie + SSE (/api/v1/events/stream)"| API
    API --> SEC
    API --> ORCH
    API --> TASKS
    API --> SAFETY
    API --> PERSIST
    ORCH --> TASKS
    ORCH --> SAFETY
    ORCH --> PERSIST
    TASKS --> PERSIST
    SAFETY --> PERSIST
    ORCH --> PORTS
    TASKS --> PORTS
    SAFETY --> PORTS
    PORTS --> DOOR
    PORTS --> SPEECH
```

---

## 2. Component Responsibilities

| Component / Package | Location | Primary Responsibilities |
| :--- | :--- | :--- |
| **Application Composition** | `backend/homeguard/app.py` | Wires FastAPI routers, lifespan startup/shutdown, SQLCipher recovery checks, `DoorAdapterPort`, `SpeechWorkerService`, `ArrivalController`, and `SafetyCoordinator`. |
| **Configuration & Logging** | `backend/homeguard/config/` | `settings.py` loads YAML/env settings and adapter flags; `logging.py` enforces strict allowlisted `log_diagnostic` fields (zero secrets/transcripts). |
| **Domain Enums** | `backend/homeguard/domain/enums.py` | Authoritative `EnvironmentMode`, `ArrivalStatus`, `VerificationStatus`, `FsmState`, `RecoveryGateState`, `MicState`, and `Role`. |
| **API Routers** | `backend/homeguard/api/` | `auth.py`, `parent.py`, `events.py`, `health.py`, and `dev_simulator.py` (disabled outside `DEVELOPMENT`). |
| **Security & RBAC** | `backend/homeguard/security/` | Argon2id password hashing (`passwords.py`), encrypted TOTP & two-phase setup (`totp.py`), session/CSRF validation (`sessions.py`, `dependencies.py`), fail-closed 8-domain RBAC (`rbac.py`). |
| **Orchestration** | `backend/homeguard/orchestrator/` | `arrival_controller.py` drives arrival verification & 15-state transitions; `recovery.py` enforces 3-gate `DEGRADED_RECOVERY_MODE` reconciliation. |
| **Routine Engine** | `backend/homeguard/tasks/` | Ordered task progression (`runner.py`), durable reminder timers (`scheduler.py`), sensor/parent/child verification invariants (`verification.py`), deterministic voice intent handling (`voice.py`). |
| **Safety Coordinator** | `backend/homeguard/safety/` | Button emergency fast path independent of LLM/DB, emergency phrase/acoustic checks, pre-cached audio playback, ack vs. clear enforcement. |
| **Door & Speech Adapters** | `backend/homeguard/adapters/` | `door/` (`DoorAdapterPort`, `SimulatorAdapter`, `deferred_client/`), `speech/` (`STTProvider`, `TTSProvider`, `AudioDevicePort`, `MacOSNativeSTTProvider`, RAM-only buffers), `button/`, `ai/`. |
| **Speech Worker & Native Swift** | `speech_worker/`, `native/macos_speech/` | `speech_worker/worker.py` manages local RAM audio pipeline; `native/macos_speech/` provides experimental macOS `SFSpeechRecognizer` CLI (`requiresOnDeviceRecognition = true`). |
| **Persistence & Backup** | `backend/homeguard/persistence/` | SQLCipher connection + single-writer serialization (`connection.py`), forward migrations `v1..v5` (`migrations.py`), repositories (`*_repository.py`), HMAC-verified backup/restore (`backup.py`), TTL scrubbing (`privacy.py`), filesystem `0700` checks (`fs_security.py`). |
| **Parent Dashboard Frontend** | `frontend/src/` | React 19 + TypeScript + Vite SPA (`HomeView.tsx`, `RoutineView.tsx`, `SafetyView.tsx`, `ActivityView.tsx`, `SettingsView.tsx`, `DiagnosticsView.tsx`, `ClockPanel.tsx`, `SignInView.tsx`, `api.ts`). |

---

## 3. Frontend / Backend Communication

- **Transport:** FastAPI binds strictly to loopback (`127.0.0.1:8443` by default). During development, Vite (`frontend/vite.config.ts`) proxies `/api`, `/dev`, `/healthz`, and `/readyz` to the backend from `http://127.0.0.1:5173`.
- **Authentication & CSRF:** Cookie-backed authenticated sessions (`HttpOnly`) paired with explicit CSRF header protection on state-mutating requests (`POST`, `DELETE`) and `actionGuard.ts` client-side double-submit guards against duplicate clicks.
- **Real-Time Updates (SSE):** `GET /api/v1/events/stream` pushes state changes to the dashboard. On disconnect, the frontend marks connection status visibly rather than displaying stale data as healthy, reconnects automatically, and reconciles against authoritative `GET /api/v1/sessions/active`.
- **Health Endpoints:**
  - `GET /healthz`: process liveness.
  - `GET /readyz`: SQLCipher readiness, storage capacity, and recovery status.

---

## 4. Database Structure (SQLCipher)

Encrypted via `rotki-pysqlcipher3` with WAL mode, strict `0700` ancestor directory validation (`fs_security.py`), and `PrimaryWriterCoordinator` serializing writes. Forward-only migrations (`backend/homeguard/persistence/migrations.py`, versions `1..5`: `0001_core_schema_and_triggers` through `0005_parent_totp_requirement`) manage `schema_migrations` and 14 `EXPECTED_CORE_TABLES`:

| Table | Purpose |
| :--- | :--- |
| `PARENT_ACCOUNTS` | Parent/caregiver credentials (Argon2id hashes), role (`ADMIN_PARENT`/`CAREGIVER`), active flag, encrypted TOTP state, `totp_required`, and validated `privacy_policy` JSON. |
| `AUDIT_LOGS` | Append-only immutable audit log protected by database triggers against update/delete. |
| `CHILDREN` | Household child profile records. |
| `ROUTINES` | Defined household routine definitions. |
| `TASK_STEPS` | Ordered routine steps (default 5 steps), verification expectations, timeouts, and optional explicit sensor bindings. |
| `HOUSEHOLD_FAQ` | Structured household guidance entries. |
| `DOOR_ADAPTERS` | Registered door adapter metadata, connectivity state, and heartbeat timestamps. |
| `DOOR_EVENTS` | Canonical door events with idempotency tracking. |
| `SESSIONS` | Arrival and routine sessions with current `FsmState` and `ArrivalStatus`. |
| `SESSION_EVENTS` | Per-session deduplicated state transition history. |
| `SESSION_STEP_STATES` | Per-step execution status, completion timestamp, and `VerificationStatus` provenance. |
| `REMINDER_JOBS` | Durable pending/fired/cancelled reminder schedules recovered across restarts. |
| `PARENT_ALERTS` | Active and historical help/emergency alerts, alarm acknowledgement state, and clearance metadata. |
| `SYSTEM_STATE` | Singleton system/recovery flags guarded by migration constraints. |

---

## 5. Deterministic State Machines & Verification

### Arrival Status (`ArrivalStatus`)
1. `DOOR_OPEN_DETECTED` — Physical door open observed (never establishes child identity).
2. `CHILD_SELF_CONFIRMED` — Child check-in signal received (explicitly labeled *identity not verified*).
3. `PARENT_CONFIRMED` — Authoritative confirmation by an authenticated parent/permitted user.
4. `UNCONFIRMED_DISMISSED` — Dismissed without confirmed child arrival.

### 15-State Session FSM (`FsmState`)
`IDLE`, `ARRIVAL_CONFIRMATION`, `SESSION_ACTIVE`, `TASK_PROMPTING`, `AWAITING_COMPLETION`, `REMINDER_COOLDOWN`, `HELP_INTERRUPT`, `STEP_RESOLVED`, `STEP_CANNOT_COMPLETE`, `ESCALATED_UNVERIFIED`, `ESCALATED_HELP`, `PARENT_PAUSED`, `SESSION_COMPLETE`, `DEGRADED_RECOVERY_MODE`, `EMERGENCY_ACTIVE`.

### Routine Execution & Verification Provenance (`VerificationStatus`)
Fresh databases seed three ordered default routine steps from `TaskDefaultsSettings.demo_routine_steps`, and parents can add, edit, reorder, or safely delete unreferenced steps via Routine CRUD:
1. Put your backpack in its place.
2. Wash your hands.
3. Drink some water.

Each `SESSION_STEP_STATES` outcome records one of five immutable trust categories (`VerificationStatus`):
- `SENSOR_VERIFIED` — Established **only** via explicit `(sensor_id, expected_sensor_event, established_physical_fact)` mapping from healthy sensors.
- `PARENT_VERIFIED` — Established **only** via authenticated parent action/override.
- `CHILD_REPORTED` — Child button/voice self-report (never auto-upgraded to sensor or parent verified).
- `DURATION_ELAPSED` — Timer expired without completion proof.
- `UNVERIFIED` — Incomplete/unresolved outcome.

---

## 6. Speech Architecture & Hardware Abstraction

### Speech Pipeline
- **Ports (`backend/homeguard/adapters/speech/ports.py`):** `STTProvider`, `TTSProvider`, `AudioDevicePort`, `AudioPlaybackPort`, `WakeWordDetector`.
- **Buffer Policy (`buffers.py`):** Strict `16 kHz`, `PCM16`, `mono` in-memory `bytearray` buffers with explicit zeroization on completion/error/cancellation and zero disk persistence.
- **Simulator Default:** `SimulatedSTTProvider` and `SimulatedTTSProvider` remain active by default.
- **Experimental Native Adapter (`adapters/speech/macos_native.py` + `native/macos_speech/`):** Opt-in (`adapters.speech_provider = "macos_native"`) subprocess bridge invoking Swift `homeguard-macos-speech`, which converts 44.1 kHz Float32 mic audio to 16 kHz PCM16 mono in memory and enforces `SFSpeechRecognizer.requiresOnDeviceRecognition = true`.

### Smart-Door Abstraction
- **`DoorAdapterPort` (`backend/homeguard/adapters/door/ports.py`):** `start()`, `stop()`, `subscribe_events(handler)`, `get_door_state(door_id)`, and `health_check()`.
- **Adapters:** `SimulatorAdapter` (default) handles heartbeats, stale reading rejection, duplicate filtering, and simulator triggers; `backend/homeguard/adapters/door/deferred_client/` holds the cleanly isolated interface boundary for future client vendor hardware.

---

## 7. Authentication, RBAC & Privacy Controls

- **Password & TOTP Security:** Argon2id (`argon2-cffi`) hashes; two-phase TOTP setup (`POST /api/v1/auth/totp/setup` -> QR scan + 6-digit verification -> `POST /api/v1/auth/totp/confirm`; cancel/disable supported; `totp_required` does not mark TOTP active before verified confirmation).
- **8-Domain Fail-Closed RBAC (`backend/homeguard/security/rbac.py`):**
  - `ADMIN_PARENT` is permitted across all 8 domains: `CONFIRM_ARRIVAL`, `ROUTINE_MODIFY`, `SKIP_OR_VERIFY_STEP`, `PAUSE_RESUME`, `ACK_EMERGENCY`, `CLEAR_EMERGENCY`, `ACCOUNT_AND_SECURITY`, `BACKUP_AND_RECOVERY`.
  - Step-up authentication (`<= 5 min` via `POST /api/v1/auth/step-up`) is mandatory for `CLEAR_EMERGENCY`, `ACCOUNT_AND_SECURITY`, and `BACKUP_AND_RECOVERY`.
  - `CAREGIVER` privileges default to `false` across all toggleable domains (`caregiver_accounts_enabled: false`) and are unconditionally denied on `ROUTINE_MODIFY`, `CLEAR_EMERGENCY`, `ACCOUNT_AND_SECURITY`, and `BACKUP_AND_RECOVERY`.
  - Soft deactivation (`DELETE /api/v1/auth/accounts/{account_id}`) immediately revokes caregiver sessions and prevents self/last-admin removal while preserving historical audit integrity.
- **Privacy Invariants (`config/homeguard.example.yaml`, `persistence/privacy.py`, `persistence/migrations.py`):**
  - `audio_recording_retention_seconds: 0` (hard invariant).
  - `zero_transcript_mode: true` by default; DB triggers validate `privacy_policy` against `AUDIT_LOGS` (`PRIVACY_CONSENT_UPDATED`).
  - `log_diagnostic` drops any non-allowlisted key so raw child speech, transcripts, audio bytes, passwords, hashes, and TOTP secrets cannot be logged.

---

## 8. Error Handling & Recovery Behavior

- **Startup & Scheduler Recovery:** Open sessions, `REMINDER_JOBS`, and `DOOR_EVENTS` reconcile deterministically on startup without duplicating reminders or creating false completions.
- **Database Unavailability & 3-Gate Degraded Recovery (`backend/homeguard/orchestrator/recovery.py`):**
  1. `STORAGE_HEALTHY`: verifies SQLCipher opens, `quick_check == 'ok'`, writable transaction, no unfinished restore markers, and disk capacity OK. Never exits degraded mode automatically.
  2. `OPERATIONAL_RECOVERY_AUTHORIZED`: requires authenticated `ADMIN_PARENT` authorization (`POST /api/v1/recovery/authorize`).
  3. `SESSION_RECONCILIATION_COMPLETE`: closes interrupted sessions (`ENDED_BY_STORAGE_RECOVERY`), cancels stale `REMINDER_JOBS`, commits audit logs, and returns FSM to `IDLE`.
- **Emergency Fast Path:** Physical emergency trigger and alarm activation remain independent of LLM and database availability. Emergency acknowledgement (`ACK_EMERGENCY`) never clears `EMERGENCY_ACTIVE`; clearance strictly requires `CLEAR_EMERGENCY` + step-up authentication.
- **Encrypted Backup & Restore (`backend/homeguard/persistence/backup.py`):** Exports encrypted SQLCipher backups with signed HMAC metadata; restore executes a 10-step consistency check (rejecting wrong keys, corrupt files, incomplete backups, and schema mismatches) before touching live storage via atomic restore markers.
