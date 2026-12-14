# HOMEGUARD AI — Client API & Hardware Integration Requirements

> **Integration Status:** **DEFERRED — CLIENT INPUT REQUIRED.**
> HOMEGUARD AI currently runs against `SimulatorAdapter` by default. No client vendor SDKs, undocumented protocols, fabricated event schemas, or placeholder credentials have been activated.

---

## 1. Information Required From the Client

Before replacing or supplementing `SimulatorAdapter` with live smart-door hardware, the client must supply and sign off on every item below:

| # | Requirement Category | Current Status | Information Needed From Client |
| :--- | :--- | :--- | :--- |
| 1 | **Hardware manufacturer** | `PENDING CLIENT INPUT` | Official vendor/manufacturer name for the physical entryway lock or contact sensor. |
| 2 | **Exact device model** | `PENDING CLIENT INPUT` | Exact SKU, hardware revision, and firmware version installed on the target door. |
| 3 | **API documentation** | `PENDING CLIENT INPUT` | Official developer/protocol reference manual (local SDK specification, GATT/BLE profile, Matter cluster docs, or local hub REST/WebSocket spec). |
| 4 | **Supported communication protocols** | `PENDING CLIENT INPUT` | Supported local transport (e.g., BLE, Matter/Thread, Zigbee via local bridge, local LAN HTTPS/WebSocket) keeping HOMEGUARD's local-first offline requirement intact. |
| 5 | **Authentication method** | `PENDING CLIENT INPUT` | Device pairing/auth mechanism (e.g., local hub token, mutual TLS, BLE bonding/HMAC challenge, pairing key rotation). |
| 6 | **Authorized API credentials or access** | `PENDING CLIENT INPUT` | Non-production sandbox/test credentials, pairing keys, or local hub service access provided securely at integration time (never committed to Git). |
| 7 | **Device capabilities** | `PENDING CLIENT INPUT` | Supported physical signals (door open/close reed state, lock/unlock state, tamper alerts, battery telemetry, firmware heartbeat interval). |
| 8 | **Door-state event format** | `PENDING CLIENT INPUT` | Exact payload schema, field types, enum values (open/closed/locked/unlocked/unknown), timestamp format, and sequence/deduplication identifiers. |
| 9 | **Event delivery mechanism** | `PENDING CLIENT INPUT` | Whether state updates arrive via local push webhook, persistent WebSocket, BLE notifications, or bounded local polling (plus expected latency/debounce behavior). |
| 10 | **Rate limits and connectivity requirements** | `PENDING CLIENT INPUT` | Polling ceilings, reconnection backoff limits, heartbeat cadence, Wi-Fi/BLE range constraints, and offline buffering behavior. |
| 11 | **Hardware testing access** | `PENDING CLIENT INPUT` | Provisioned physical test unit/kit and test harness sign-off criteria for soak testing, disconnect/reconnect fault injection, and real-door acceptance tests. |

> Note: See also the engineering sign-off checklist in [CLIENT_INTEGRATION_CHECKLIST.md](./CLIENT_INTEGRATION_CHECKLIST.md).

---

## 2. How the Future Vendor Adapter Connects Without Modifying the FSM

HOMEGUARD AI isolates hardware details behind `DoorAdapterPort` (`backend/homeguard/adapters/door/ports.py`) and the prepared deferred-adapter boundary (`backend/homeguard/adapters/door/deferred_client/`). Adding the real vendor integration requires **zero changes** to the deterministic 15-state FSM, arrival safety rules, routine engine, or parent dashboard:

1. **Implement `DoorAdapterPort` (`backend/homeguard/adapters/door/ports.py`):**
   - `async def start(self) -> None` — Initialize the local device transport and begin listening/polling.
   - `async def stop(self) -> None` — Cleanly shut down subscriptions and release sockets/handles.
   - `def subscribe_events(self, handler: DoorEventHandler) -> Callable[[], None]` — Translate verified vendor payloads into canonical `DoorEvent` records and invoke registered orchestrator handlers.
   - `async def get_door_state(self, door_id: str) -> DoorPhysicalState` — Query latest authoritative physical door state (`OPEN`, `CLOSED`, `UNKNOWN`, lock state, timestamp).
   - `async def health_check(self) -> AdapterHealthReport` — Report connectivity, heartbeat freshness, and error state to `/readyz`, Home Device Health, and diagnostics.

2. **Preserve Canonical Safety Boundaries:**
   - **Vendor -> Canonical Translation Only:** Payload validation, HMAC/token verification, timestamp skew checks, and duplicate event suppression happen inside the adapter (`deferred_client/adapter.py`) before any event reaches `ArrivalController`.
   - **No Identity Inference:** A physical door-open or unlock event emitted via `DoorEvent` may transition `IDLE -> ARRIVAL_CONFIRMATION` (`DOOR_OPEN_DETECTED`), **never** `PARENT_CONFIRMED` or `CHILD_SELF_CONFIRMED` identity proof.
   - **Explicit Sensor Mapping for `SENSOR_VERIFIED`:** Even after a real door sensor is integrated, physical routine task completion (`SENSOR_VERIFIED`) still requires an explicit `(sensor_id, expected_sensor_event, established_physical_fact)` rule and healthy non-stale adapter telemetry.
   - **Opt-In Feature Flag:** Hardware adapters remain disabled until explicitly configured via `adapters.door_provider` (while keeping `simulator` as the safe fallback for local development and automated CI tests).
