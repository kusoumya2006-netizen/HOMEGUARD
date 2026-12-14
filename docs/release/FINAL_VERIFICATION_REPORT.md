# HOMEGUARD AI — Hardware-Independent v1 Verification Report

**Date:** 2026-12-14  
**Scope:** Full v1 Completion verification covering core household workflows, Experience Centre isolated demo sandbox, Virtual Hardware Lab (software-only Aiphone JQ-1ME & SwitchBot simulations), HOMEGUARD Guide, Data & Privacy Centre governance, SQLCipher persistence, and developer handover documentation without claiming physical hardware integration.

---

## 1. Automated Test, Installation & Static Verification

All automated suites passed cleanly after the latest edits (zero skipped or disabled tests):

| Check | Command | Observed Result |
|:--|:--|:--|
| Backend lint | `uv run --offline ruff check .` | Passed (`All checks passed!`) |
| Backend type check | `uv run --offline mypy backend tests scripts speech_worker` | Passed (`Success: no issues found in 126 source files`) |
| Full backend suite | `uv run --offline pytest -v` | Passed (`188 passed, 2 warnings in 49.57s`, `0` failed, `0` skipped) |
| Deterministic scenario suite | `uv run --offline python scripts/run_dev_scenarios.py --json` | Passed (`9/9` scenarios passed) |
| Frontend unit/type tests | `npm --prefix frontend test` | Passed (`19` tests, `19` passed, `0` failed, `0` skipped) |
| Frontend production build | `npm --prefix frontend run build` | Passed (`44` modules, `dist/index.html`, `dist/assets/index-DArXbbR1.css`, `dist/assets/index-mksLO7GD.js`, `627ms`) |
| Swift speech adapter tests | `cd native/macos_speech && TMPDIR=/tmp CLANG_MODULE_CACHE_PATH=/tmp/clang_modcache swift test --disable-sandbox --scratch-path /tmp/homeguard_swift_build -Xswiftc -module-cache-path -Xswiftc /tmp/swift_modcache` | Passed (`5 tests, with 0 failures` in `HomeguardSpeechCoreTests`) |

*(Baseline checks also verified `sqlcipher3 cipher_version=4.12.0 community` via `scripts/check_sqlcipher.py` and offline cache readiness via `scripts/verify_offline_cache.py`.)*

---

## 2. Live Application Verification

### 2A. Preserved Development Runtime (`127.0.0.1:8443` & `127.0.0.1:5173`, `local_dev_data`)

- **Database preservation:** `local_dev_data/homeguard.db` remained untouched (`existing parent credentials`, 4 routine steps `step-demo-1..3` + `step-custom-1`, and prior completed sessions preserved; no database reset or password reset performed).
- **Readiness & serving probes:**
  - `GET http://127.0.0.1:8443/readyz` -> `HTTP 200` (`status: ready`, `database_ready: true`, `recovery_ready: true`, `capacity_ok: true`).
  - `GET http://127.0.0.1:5173/readyz` -> `HTTP 200` (`status: ready`) and `GET http://127.0.0.1:5173/` -> `HTTP 200` (`HOMEGUARD` HTML served cleanly).
- **Fail-closed API auth gate:** Unauthenticated requests to `/api/v1/auth/me`, `/api/v1/routines`, `/api/v1/experience/demo`, `/api/v1/sessions`, and `/api/v1/privacy/overview` fail closed with `HTTP 401`.

### 2B. Isolated Live Authenticated HTTP E2E (`127.0.0.1:8444`, ephemeral SQLCipher DB + process restart)

Full authenticated HTTP CRUD and process-restart recovery were verified against an isolated live Uvicorn instance on `127.0.0.1:8444` (cleaned up afterward):

- Verified parent login (`200 OK` + CSRF), default 3 routine steps (`step-demo-1..3`), step create/edit/reorder/delete, Session #1 completion (`IDLE`), `SIGTERM` restart recovery, `409` historical evidence protection, `AUDIT_LOGS` preservation, and distinct Session #2 startup.

---

## 3. Experience Centre, Virtual Hardware Lab, HOMEGUARD Guide & Data/Privacy Verification

Verified in `tests/integration/test_experience_and_privacy_centre.py`, `tests/integration/test_virtual_hardware_lab.py`, and `frontend/tests/dashboard.test.mjs`:

1. **Experience Centre Demo Isolation (`ExperienceDemoManager`):** Runs real `ArrivalController`, `SimulatorAdapter`, `SafetyCoordinator`, and `VoiceTaskCoordinator` over an ephemeral `/tmp` SQLCipher sandbox (`isolated: true`). Stepping through door open, unverified child check-in, parent confirmation, pause/resume, voice turn (`CHILD_REPORTED`), Help pause/resolve, Emergency ack-vs-clear, adapter disconnect (`503`) / heartbeat recovery, and sandbox reset produced **zero mutations** to the primary household database.
2. **Virtual Hardware Lab (`SIMULATED` Only — `virtual_lab.py` & `SimulatorAdapter`):**
   - **Aiphone JQ-1ME Simulation:** Exercises `IDLE`, `INCOMING_CALL`, `ACCEPTED`, `ENDED`, `UNAVAILABLE`, and `RECOVERED` strictly isolated from `DoorAdapterPort` and Arrival FSM (`409` enforced on invalid call states).
   - **SwitchBot Simulation:** Exercises `LOCKED`/`UNLOCKED`, `DOOR_OPENED`/`DOOR_CLOSED` connected through `SimulatorAdapter` (`DoorAdapterPort`) -> Arrival FSM (`DOOR_OPEN_DETECTED` without identity proof), plus `DISCONNECTED` and watchdog `HEARTBEAT_TIMEOUT` (`>300s`) fail-closed refusals (`HTTP 503`) and heartbeat recovery (`HEALTHY`). Every trace entry displays `SIMULATED`, event source, timestamp, adapter status, processing result, and FSM transition.
3. **HOMEGUARD Guide (`HomeguardGuideService`):** Local documentation-grounded assistant (`cloud_ai_used: false`) across sections, Beginner vs Technical toggle, 5-chapter Client Presentation Mode, and safety boundary refusals (`refused_for_safety: true`).
4. **Data & Privacy Centre:** Supports routine create/archive/restore and safeguarded delete (`HTTP 409 ROUTINE_HAS_HISTORICAL_EVIDENCE` & `LAST_ACTIVE_ROUTINE_PROTECTED`), read-only session history (`protected_by_audit_history: true`), append-only `AUDIT_LOGS` triggers, privacy overview, and step-up + typed confirmation household cleanup (`CONFIRM HOUSEHOLD CLEANUP`).

---

## 4. Simulated Hardware & Deterministic Scenarios

Running `uv run --offline python scripts/run_dev_scenarios.py --json` against isolated temporary storage passed **9/9** scenarios:
`successful_arrival`, `parent_verification`, `routine_completion`, `help_request`, `voice_simulation`, `emergency_simulation`, `adapter_offline_and_recovery`, `routine_crud`, and `multiple_sessions`.

---

## 5. Physical Hardware Verification Pending Client Access

1. **Physical Aiphone JQ-1ME & SwitchBot integration:** Software simulations only. Exact physical hardware models, vendor API/protocol documentation, authorized credentials, and physical device testing remain deferred ([CLIENT_API_REQUIREMENTS.md](../integrations/CLIENT_API_REQUIREMENTS.md), [HARDWARE_INTEGRATION.md](../integrations/HARDWARE_INTEGRATION.md)).
2. **Physical entryway audio & button sensors:** Entryway microphones, physical emergency long-press hardware, TTS replacement, `.app` `Info.plist` TCC entitlements, and child acoustics remain simulated or experimental (`native/macos_speech/`).
3. **Production hardening & certification:** OS Keychain DB key custody, LAN TLS appliance deployment, and formal child-safety/regulatory certification remain outside this hardware-independent v1.
