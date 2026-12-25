# Hardware Integration

## Adapter-first approach

HOMEGUARD defines a vendor-independent door adapter protocol in `backend/homeguard/adapters/door/ports.py`. The protocol covers lifecycle start/stop, event subscription, current door-state retrieval and adapter health.

The current application composition wires `SimulatorAdapter`. The simulator exercises canonical event handling, normalization, deduplication, health and recovery paths without requiring a physical lock.

## Current status

| Component | Status |
|---|---|
| Door adapter protocol | Implemented |
| Door simulator | Implemented for development/test |
| Home Assistant REST + WebSocket bridge | Implemented (`HomeAssistantLocalClient`, `HomeAssistantIntegrationService`, REST `/api/states`, `/api/services/switch/*`, WS `state_changed`) |
| Home Assistant Meross MSS110 (Meross LAN) | Implemented via HA `switch.*` discovery & parent-allowlisted ON/OFF control (`HOMEGUARD_HA_ENABLED`, `HOMEGUARD_HA_BASE_URL`, `HOMEGUARD_HA_TOKEN`, `HOMEGUARD_HA_MEROSS_ENTITY_ID`) |
| Home Assistant SwitchBot PoC adapter | Implemented (`HomeAssistantDoorAdapter`, REST + WS, monitoring-only default) — see [SWITCHBOT_HOME_ASSISTANT_INTEGRATION.md](SWITCHBOT_HOME_ASSISTANT_INTEGRATION.md) |
| Simulated SwitchBot Lock Ultra | Implemented (`SimulatedSwitchBotLockUltra` + local HA template entity) |
| Physical SwitchBot Lock Ultra BLE validation | Pending physical hardware commissioning on client Mac mini |
| Button protocol/simulator | Implemented for development/test |
| Physical emergency button | Not verified |
| Speech/audio adapter interfaces | Present (`ports.py`, `buffers.py`) |
| App-wired STT/TTS/audio providers | Simulated by default (`providers.py`) |
| Native macOS Speech subprocess adapter | Experimental opt-in (`native/macos_speech/` + `macos_native.py`); non-production |

## Adding a vendor adapter

A future adapter should:

1. Implement the existing port without leaking vendor-specific types into orchestration.
2. Authenticate to the vendor using locally protected credentials and a documented credential lifecycle.
3. Normalize vendor events into canonical door events.
4. Preserve source identity, event ID and observed timestamp.
5. Handle duplicate, delayed, out-of-order and reconnect events.
6. Expose health/heartbeat state and bounded retry behavior.
7. Never claim child identity based only on a door-open event.
8. Add contract tests and hardware-in-the-loop tests where safe and available.

## SwitchBot Hardware Preparation (Pending Client Confirmation)

### Observed hardware from provided installation photos

Inspection of installation photos shows:

- **Exterior:** Wall-mounted **SwitchBot Keypad Touch**.
- **Interior:** Motorized SwitchBot smart lock mounted over a circular thumbturn with a wood-grain exterior cover.

### Unconfirmed facts (not guessed or hardcoded)

The visual photos alone do **not** confirm:

- The exact interior SwitchBot lock hardware revision/model.
- Whether a SwitchBot Hub (and which model/firmware) is present and paired on the local network.
- Whether reliable local BLE or LAN event streaming exists versus SwitchBot Cloud API polling/webhooks.
- Supported event granularity (for example, whether keypad unlock vs. manual thumbturn vs. door-contact state is emitted reliably and with what latency).

### Model-independent integration boundaries

0. **Software-only Virtual Hardware Lab (`SIMULATED`):** Inside **Experience Centre → Virtual Hardware Lab** (`backend/homeguard/experience/virtual_lab.py`), evaluators can test software-only **Aiphone JQ-1ME** intercom states (`IDLE`, `INCOMING_CALL`, `ACCEPTED`, `ENDED`, `UNAVAILABLE`, `RECOVERED` — kept isolated from `DoorAdapterPort` and Arrival FSM) alongside **SwitchBot** lock/unlock, door open/close, disconnect, and heartbeat-timeout/recovery actions (wired through `SimulatorAdapter` -> `DoorAdapterPort` -> `ArrivalController` inside an ephemeral sandbox). All Virtual Hardware Lab events are explicitly labeled `SIMULATED` and perform zero physical device communication.
1. **Preserve `DoorAdapterPort`:** Future SwitchBot support must implement `DoorAdapterPort` (`backend/homeguard/adapters/door/ports.py`) and reuse `DeferredClientDoorAdapter` patterns cleanly without changing `ArrivalController`, deterministic FSM rules, or verification categories.
2. **Keep `SimulatorAdapter` as default:** Simulator mode remains fully active and default for development, automated tests, and client demonstrations.
3. **No unverified BLE or cloud shortcuts:** Do not reverse-engineer/guess BLE GATT characteristics or call SwitchBot cloud APIs without explicit client authorization and privacy review (local-first rules prohibit unapproved external cloud dependencies).
4. **No identity inference:** A SwitchBot lock unlock or keypad event cannot establish child identity alone; `DOOR_OPEN_DETECTED` still transitions through child check-in (`CHILD_SELF_CONFIRMED`) and parent confirmation (`PARENT_CONFIRMED`).
5. **Fail-closed adapter health:** Missing heartbeats, BLE/network disconnects, or stale events must keep the adapter `OFFLINE` and refuse non-heartbeat events (`HTTP 503`), never fabricating `SENSOR_VERIFIED`.

### Exact client information required before implementation

Before implementing a vendor adapter, the client must confirm:

1. **Exact device models & firmware:** Interior motorized lock model/revision, external SwitchBot Keypad Touch revision, door-contact sensor availability, and whether any SwitchBot Hub / Matter bridge is installed.
2. **Protocol & local capability:** Whether the integration target is local BLE (and host Bluetooth adapter specs), local Hub Matter/LAN API, or authorized SwitchBot OpenAPI.
3. **Authentication & credentials:** Authorized API token/secret or BLE local key lifecycle and secure local custody requirements (never committed to repo or logs).
4. **Event format & delivery:** Exact door/lock/keypad event schemas, polling rate limits or webhook transport, sequence/idempotency identifiers, and disconnect/battery-low signals.
5. **Physical test access:** Approved access to physical hardware on a non-production test door for reconnect, duplicate, out-of-order, and stale-heartbeat verification.

Do not put vendor API credentials in source code, README files, screenshots or logs. A cloud-mediated vendor API may also conflict with the intended local-only operating boundary and must be explicitly evaluated before adoption.

## Speech hardware

The default application composition uses simulated audio-device, STT and TTS providers (`adapters.speech_provider = "simulator"`).

An experimental, macOS-only on-device Speech adapter is implemented as a bounded stdio subprocess boundary:

- Native Swift package: `native/macos_speech/` (`HomeguardSpeechCore`, `homeguard-macos-speech`). Captures via `AVAudioEngine` (`44.1 kHz` mono `Float32`), requires `SFSpeechRecognizer(en-US)` with `requiresOnDeviceRecognition = true`, supports in-memory conversion to `16 kHz PCM16 mono`, handles permission denial/disconnection/timeouts/cancellation, writes zero audio or transcripts to disk or logs, and zeroizes temporary audio buffers.
- Python adapter: `backend/homeguard/adapters/speech/macos_native.py` (`MacOSNativeSTTProvider`) implements `STTProvider.transcribe(buffer_bytes, initial_prompt="")` over `stdin`/`stdout` pipes (`shell=False`, zero temp files, bounded `<= 30 s` subprocess timeout, active `cancel()` kill/reap, optional degraded fallback to `SimulatedSTTProvider`).

This remains a prototype boundary: production microphone hardware wiring, continuous wake-word capture, acoustic child-voice accuracy benchmarking, OS-specific bundling/TCC provisioning, and local TTS replacement remain separate integration tasks.

## Hardware test gate

A physical integration is not complete until it has documented hardware identity, threat/failure analysis, credential handling, event normalization, reconnect behavior, test evidence and an explicit statement of which physical facts its signals can establish.

## Home Assistant (macOS UTM VM) + Meross MSS110 Setup

1. Ensure the Home Assistant UTM VM is running on macOS and reachable on your private LAN/host subnet (e.g. `http://192.168.64.3`).
2. Pair the Meross MSS110 smart Wi-Fi plug locally with Home Assistant via **Meross LAN** (HOMEGUARD never stores Meross cloud passwords or device keys).
3. In Home Assistant, generate a **Long-Lived Access Token** and place the local settings in a gitignored `.env` / `.env.ha.local` file:
   - `HOMEGUARD_HA_ENABLED=true`
   - `HOMEGUARD_HA_BASE_URL=http://192.168.64.3`
   - `HOMEGUARD_HA_TOKEN=<long-lived-access-token>`
   - `HOMEGUARD_HA_MEROSS_ENTITY_ID=<discovered-switch-entity-id>` (optional; can be discovered from `/api/integrations/home-assistant/switches` or pinned explicitly)
4. Start the backend (`uv run --offline python -m homeguard.app`), sign in as `ADMIN_PARENT`, verify **Step-Up Authentication**, allowlist the discovered `switch.*` entity if not already pinned in env, and issue explicit ON/OFF actions through `/api/integrations/home-assistant/switches/{entity_id}/control` or the dashboard Operations / Smart Home panels.
