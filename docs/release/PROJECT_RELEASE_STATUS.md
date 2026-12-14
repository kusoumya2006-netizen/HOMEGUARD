# HOMEGUARD AI — Hardware-Independent v1 Release Status

> **Release Verdict:** **HOMEGUARD AI v1 Complete (Hardware-Independent Software Scope)** — Software Demo Ready With Documented Exclusions. Physical Aiphone JQ-1ME and SwitchBot integration, production key custody, and safety certification remain deferred pending client hardware access.

---

## Summary Classification Matrix

| Release Gate | Classification | Verified Evidence |
| :--- | :--- | :--- |
| **Core Software, Experience Centre & Parent Dashboard** | **Software complete and verified** | `188 passed, 2 warnings` (`uv run --offline pytest -v`, `49.57s`), `19 passed, 0 failed` frontend tests (`npm --prefix frontend test`), `tsc -b && vite build` clean (`627ms`, 44 modules), `ruff check .` clean, `mypy backend tests scripts speech_worker` clean (`126 source files`), SQLCipher verified (`sqlcipher3 cipher_version=4.12.0 community`). |
| **End-to-End Household, Virtual Lab & AI Guide Workflows** | **Software complete in simulator mode** | Deterministic 15-state FSM, 3 seeded default steps + full routine lifecycle (`create`, `edit`, `reorder`, `archive`/`restore`, historical `409` delete protection), arrival separation (`DOOR_OPEN_DETECTED` -> `CHILD_SELF_CONFIRMED` -> `PARENT_CONFIRMED`), voice fallback (`CHILD_REPORTED` + zeroization), emergency ack-vs-clear, Experience Centre ephemeral sandbox, **Virtual Hardware Lab (`SIMULATED` Aiphone JQ-1ME + SwitchBot via `DoorAdapterPort`)**, local doc-grounded HOMEGUARD Guide + Presentation Mode, Data & Privacy governance, and **9/9 scenarios** (`scripts/run_dev_scenarios.py`). Experimental `native/macos_speech` Swift package passes `5 tests, 0 failures`. |
| **Physical Aiphone & SwitchBot SDK / API** | **Client API integration pending** | Decoupled behind `DoorAdapterPort` (`backend/homeguard/adapters/door/ports.py`) and `DeferredClientDoorAdapter` (`OFFLINE` / `CLIENT_API_PENDING`). All vendor specs remain `PENDING CLIENT INPUT` in [CLIENT_API_REQUIREMENTS.md](../integrations/CLIENT_API_REQUIREMENTS.md) and [CLIENT_INTEGRATION_CHECKLIST.md](../integrations/CLIENT_INTEGRATION_CHECKLIST.md). `SimulatorAdapter` remains default. |
| **Physical Device & Audio Soak Testing** | **Real hardware validation pending** | Physical SwitchBot lock/keypad/sensor access, Aiphone JQ-1ME hardware wiring, physical emergency button hardware, and real entryway acoustics remain deferred pending client hardware access. |
| **Production Hardening & Compliance** | **Production and safety certification pending** | Uses development placeholder DB key custody (`HOMEGUARD_DEV_DB_KEY_PLACEHOLDER`) and loopback dev servers; OS keystore integration and formal safety certification remain pending. |

---

## Project Freeze State

- Simulator defaults remain active (`adapters.door_provider = "simulator"`, `adapters.speech_provider = "simulator"`).
- No client vendor credentials, guessed SwitchBot/Aiphone protocols, or external cloud AI calls exist in normal local operation.
- No commits, pushes, tags, or external deployments were executed without authorization.
- Existing `local_dev_data/` persistent SQLCipher database and parent credentials were preserved untouched.
