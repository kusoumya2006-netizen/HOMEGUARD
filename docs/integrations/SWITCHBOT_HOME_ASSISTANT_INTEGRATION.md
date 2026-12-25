# SwitchBot Lock Ultra & Local Home Assistant Integration Guide

## 1. Status Matrix

### A. Implemented and Verified (Local Software & Protocols)
- **Local Home Assistant Core Integration Runtime**: Reproducible loopback-only installation on macOS (`127.0.0.1:8123`, `homeassistant==2026.12.3`) in an isolated Python 3.14 virtual environment (`local_ha_env/`) with persistent SQLite/storage (`local_ha_data/`), kept completely separate from HOMEGUARD's encrypted SQLCipher storage (`local_dev_data/`).
- **Home Assistant REST + WebSocket Client** (`backend/homeguard/adapters/home_assistant/home_assistant_client.py`): Authenticated Bearer REST entity discovery (`/api/states`), WebSocket handshake (`auth_required` → `auth` → `auth_ok`), `state_changed` subscription, `ping`/`pong` heartbeats, bounded exponential backoff reconnection, graceful shutdown, and local-only URL validation via `IntegrationGateway` (`127.0.0.1` / loopback / private LAN / `.local`).
- **Home Assistant Door Adapter** (`backend/homeguard/adapters/door/home_assistant_adapter.py`): Full implementation of `DoorAdapterPort`, initial state synchronization, `LOCK_CHANGED` vs `DOOR_OPENED`/`DOOR_CLOSED` normalization, stale/delayed/out-of-order event rejection, invalid payload rejection, duplicate suppression backed by `DoorEventRepository` (`DOOR_EVENTS`), unavailable/reconnecting states, monitoring-only lock mode by default, and live `DoorStateChanged` SSE broadcasting.
- **Dashboard Telemetry** (`HomeView.tsx`, `OperationsView.tsx`, `formatters.ts`): Displays device name, connection status (`Connected`, `Disconnected`, `Unavailable`, `Reconnecting`, `Stale state`, `Unknown`), lock state, battery level (when reported), event source (`SIMULATED` vs `PHYSICAL`), last event timestamp, reconnection attempts, and last communication error.
- **Safety & FSM Isolation**: Verified that lock unlock (`LOCK_CHANGED`) never infers `DOOR_OPEN`, never establishes `CHILD_SELF_CONFIRMED` or `PARENT_CONFIRMED`, never completes physical routine tasks (`SENSOR_VERIFIED`), and enforces `lock_monitoring_only=True` by default.

### B. Simulated and Verified
- **Simulated SwitchBot Lock Ultra** (`backend/homeguard/adapters/door/switchbot_simulator.py` + `config/home_assistant/configuration.yaml`):
  - States: `LOCKED`, `UNLOCKED`, `UNAVAILABLE`, `RECONNECTING`.
  - Features: Battery %, separate door contact sensor (`binary_sensor`), timestamps, delayed/stale event injection, invalid payload injection, and explicit source tag `SIMULATED_SWITCHBOT`.
  - Verified live end-to-end path: `SimulatedSwitchBotLockUltra → Home Assistant (127.0.0.1:8123) → Local WS/REST → HomeAssistantDoorAdapter → ArrivalController → Dashboard`.

### C. Awaiting Physical Hardware Validation
- **Physical SwitchBot Lock Ultra Bluetooth Bonding**: Live CoreBluetooth / BLE advertisement and GATT event latency from physical hardware to Home Assistant on the client Mac mini.
- **Door Contact Co-Validation**: Confirming physical door-contact sensor availability (built-in Lock Ultra door magnet vs external contact sensor) on the actual front door.

### D. Deferred
- **Automatic Remote Unlock / Child-Triggered Unlock**: Intentionally disabled (`lock_monitoring_only=True`) pending client safety sign-off.
- **SwitchBot Cloud API**: Not used and prohibited under local-first operational guarantees.
- **SwitchBot Keypad Touch Cloud Logs / Remote PIN Codes**: Deferred until client hardware confirmation and explicit gateway policy review.

---

## 2. Integration Architecture

```text
SwitchBot Lock Ultra (BLE or HA Simulated Template Lock)
   │
   ▼  Bluetooth (Physical on Mac mini) / Template + Input Helpers (Dev PoC)
Home Assistant (127.0.0.1:8123, isolated local_ha_data/)
   │  ├── REST /api/states (Initial entity discovery & state sync)
   │  └── WS   /api/websocket (subscribe_events: state_changed, ping/pong)
   ▼
HomeAssistantLocalClient  (IntegrationGateway enforces loopback/private LAN only)
   │
   ▼
HomeAssistantDoorAdapter  (Implements DoorAdapterPort)
   ├── DoorEventConditioningPipeline (dedup, channel-aware debounce, cooldown)
   ├── DoorEventRepository (SQLCipher DOOR_ADAPTERS + DOOR_EVENTS)
   ├── ArrivalController (DOOR_OPENED -> ARRIVAL_CONFIRMATION; ignores LOCK_CHANGED)
   └── EventBus ("DoorStateChanged" SSE)
         │
         ▼
React Dashboard (HomeView + OperationsView)
```

---

## 3. Environment Requirements & Hub Assessment

### Laptop PoC vs Client Mac mini
- **Docker check**: On this macOS laptop, Docker/Colima/OrbStack/Podman were not installed (`docker not found`). Instead of forcing unconfigured VM installs, Home Assistant Core (`2026.12.3`) runs natively on macOS arm64 in an isolated Python 3.14 virtual environment (`local_ha_env/`), with zero overlap with HOMEGUARD's `.venv` or ports (`8443` backend, `5173` frontend).
- **Bluetooth vs SwitchBot Hub Assessment**:
  - **Direct Bluetooth (Recommended Initial Path)**: Modern Apple Silicon Macs (M3 MacBook Air, Mac mini) include built-in Bluetooth and CoreBluetooth support via Home Assistant's `bluetooth` + `switchbot` integrations (`bleak` + `pyobjc-framework-corebluetooth`). This requires **no SwitchBot Hub** and **no cloud API**, operating 100% locally over BLE when the Mac mini is within reliable Bluetooth range (~5–10 m depending on walls) of the front door.
  - **When a SwitchBot Hub / ESPHome Bluetooth Proxy Would Be Needed**: Add a local ESPHome BLE proxy (local Wi-Fi -> HA, still cloud-free) if Bluetooth RSSI at the Mac mini placement is weak, or add a SwitchBot Hub 3 Matter bridge only if client workflows specifically require Matter multi-admin or Hub-resident features (noting cloud PIN codes remain cloud-dependent).

---

## 4. Reproducible Local Setup, Startup & Shutdown

### Initial Installation (Isolated HA Environment)
```bash
# 1. Install HOMEGUARD backend deps (includes websockets)
uv sync --extra dev

# 2. Create isolated Python 3.14 virtualenv for Home Assistant
uv venv local_ha_env --python /opt/homebrew/bin/python3.14
uv pip install --python local_ha_env/bin/python homeassistant

# 3. Copy template HA config (contains simulated SwitchBot Lock Ultra entities)
mkdir -p local_ha_data
cp config/home_assistant/configuration.yaml local_ha_data/configuration.yaml
./local_ha_env/bin/hass --script check_config -c local_ha_data
```

### Start Local Home Assistant + Onboarding (One-Time Token Generation)
```bash
# Terminal 1: Start Home Assistant on 127.0.0.1:8123
./local_ha_env/bin/hass --skip-pip -c ./local_ha_data

# Terminal 2: Complete local onboarding & mint 0600 gitignored .env.ha.local
uv run --offline python scripts/setup_local_home_assistant.py
```

### Launch HOMEGUARD Connected to Local Home Assistant
```bash
# Load .env.ha.local safely in your shell without printing tokens
set -a
source .env.ha.local
set +a

uv run --offline python -m homeguard.app
```
In another terminal, start the frontend (`cd frontend && npm run dev`) and open `http://127.0.0.1:5173`.

### Shutdown & Recovery
- Send `SIGINT`/`SIGTERM` (`Ctrl+C`) to `uvicorn` and `hass` cleanly so SQLCipher WAL checkpoints and HA `.storage/` flush properly.
- Never delete `local_dev_data/homeguard.db*` or `local_ha_data/.storage/`.
- To switch back to HOMEGUARD's built-in `SimulatorAdapter` without Home Assistant: set `HOMEGUARD_ADAPTERS__DOOR_PROVIDER=simulator` and `HOMEGUARD_HOME_ASSISTANT__ENABLED=false`.

---

## 5. Configuration & Entity Mapping

| Environment Variable | Default | Purpose |
|---|---|---|
| `HOMEGUARD_ADAPTERS__DOOR_PROVIDER` | `simulator` | Set to `home_assistant` to enable `HomeAssistantDoorAdapter` |
| `HOMEGUARD_HOME_ASSISTANT__ENABLED` | `false` | Enables HA REST + WebSocket integration |
| `HOMEGUARD_HOME_ASSISTANT__BASE_URL` | `None` | Loopback/private LAN URL (e.g. `http://127.0.0.1:8123`) |
| `HOMEGUARD_HOME_ASSISTANT__TOKEN` | `None` | Long-lived HA token (`SecretStr`; never logged/committed) |
| `HOMEGUARD_HOME_ASSISTANT__LOCK_ENTITY_ID` | `None` | Optional override; auto-discovers SwitchBot `lock.*` if unset |
| `HOMEGUARD_HOME_ASSISTANT__DOOR_ENTITY_ID` | `None` | Optional contact `binary_sensor.*` (`device_class: door`) |
| `HOMEGUARD_HOME_ASSISTANT__BATTERY_ENTITY_ID` | `None` | Optional paired battery `sensor.*` |
| `HOMEGUARD_HOME_ASSISTANT__LOCK_MONITORING_ONLY` | `true` | Blocks remote/automatic lock/unlock actions |
| `HOMEGUARD_HOME_ASSISTANT__STALE_EVENT_TIMEOUT_SEC` | `300.0` | Age threshold before state is flagged stale |

If entity IDs are omitted, `HomeAssistantLocalClient.discover_switchbot_entities()` discovers actual `lock.*`, `binary_sensor.*`, and `sensor.*` entities from `GET /api/states`.

---

## 6. Testing & Verification Commands

```bash
# 1. Static analysis
uv run --offline ruff check .
uv run --offline mypy backend tests scripts speech_worker

# 2. SwitchBot & Home Assistant integration suite
uv run --offline pytest -W ignore --tb=short -q tests/integration/test_home_assistant_switchbot_integration.py

# 3. Full backend regression suite
uv run --offline pytest -W ignore --tb=short -q

# 4. Live E2E verification against running Home Assistant (127.0.0.1:8123)
uv run --offline python scripts/verify_ha_switchbot_e2e.py

# 5. Frontend TypeScript, unit tests, and production build
cd frontend && npx tsc --noEmit && npm test && npm run build
```

---

## 7. Security, Privacy & Failure Recovery

- **Credential Hygiene**: HA tokens live strictly in `SecretStr` / `.env.ha.local` (`chmod 600`, gitignored), never logged (`caplog` verified), and forbidden credential/identity keys (`pin`, `user_id`, `changed_by`, etc.) are stripped before canonical `DoorEvent` creation.
- **No Unintended Unlocking**: `lock_monitoring_only=True` blocks lock actuation (`HA_LOCK_MONITORING_ONLY`) across both REST controls and `HomeAssistantDoorAdapter`.
- **Degraded / Offline / Stale Behaviour**:
  - Bad token (`401` / `auth_invalid`) marks adapter `disconnected` (`HA_AUTH_FAILED`) and stops tight reconnect spam.
  - Missing entity marks device `unavailable` (`HA_ENTITY_NOT_FOUND` / `DEGRADED`).
  - WebSocket drops switch state to `reconnecting`, apply bounded exponential backoff, and re-sync REST state upon reconnect.
  - Delayed events older than `stale_event_timeout_sec` or older than the last accepted timestamp are rejected (`STALE_EVENT`) and flag `stale: true`.
  - Duplicate `external_event_id` values are dropped across process restarts via `DOOR_EVENTS`.

---

## 8. Client Mac mini Physical Lock Ultra Commissioning Procedure

1. Place the Mac mini within Bluetooth range of the front door (verify RSSI in macOS / Home Assistant Bluetooth diagnostics; add a local ESPHome BLE proxy only if RSSI < -80 dBm).
2. Enable **Home Assistant → Settings → Devices & Services → Bluetooth** and **SwitchBot Bluetooth** integration on the Mac mini.
3. Pair the physical **SwitchBot Lock Ultra** (and optional door contact sensor) locally via SwitchBot Home Assistant BLE key retrieval (one-time local pairing step; no SwitchBot Cloud dependency during operation).
4. Record the discovered entity IDs from Home Assistant (`lock.<actual_entity>`, optional `binary_sensor.<door_contact>`, `sensor.<battery>`).
5. Mint a dedicated Home Assistant Long-Lived Access Token on the Mac mini, write it to `0600` `.env` / Keychain-backed config (never in git), set `HOMEGUARD_ADAPTERS__DOOR_PROVIDER=home_assistant`, and verify `source` reports `PHYSICAL` on the dashboard.
6. Execute physical acceptance checks before parent handover: lock/unlock does not start arrival, actual door opening starts `ARRIVAL_CONFIRMATION` (unverified ID), battery loss marks `UNAVAILABLE`, and Mac mini restart deduplicates history without phantom arrivals.
