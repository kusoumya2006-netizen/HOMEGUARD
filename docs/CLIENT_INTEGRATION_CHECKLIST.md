# Client Hardware & API Integration Checklist

## Purpose

Track all external client inputs required before binding HOMEGUARD AI to a physical smart-door or entryway sensor device. Until every item below is supplied and verified against actual hardware, `SimulatorAdapter` remains the default provider and `DeferredClientDoorAdapter` fails closed as `OFFLINE` (`CLIENT_API_PENDING`) without emitting synthetic hardware telemetry.

## Dependency Status Matrix

| Dependency Item | Status | Information Needed From Client | HOMEGUARD Impact Until Resolved |
|---|---|---|---|
| Client API documentation | **Pending** | Official REST/SDK/BLE/Matter/Webhook schema, rate limits, error codes, and event payload definitions | Adapter transport remains unimplemented behind `VendorTransportPort` |
| Hardware manufacturer & exact model | **Pending confirmation** | Exact lock/contact sensor make, hardware revision, and hub/bridge model (if any) | Cannot map device capabilities (`VendorDeviceCapability.confirmed_with_client=False`) |
| Hardware communication protocol | **Pending confirmation** | Confirmed protocol (`REST`, `WebSocket`, `BLE`, `MQTT`, `Matter`, etc.) and LAN vs cloud boundary | `TransportProtocol.PENDING_CONFIRMATION` stays active |
| Authentication mechanism | **Pending** | OAuth2, HMAC challenge, API token lifecycle, local pairing secret, or certificate flow | `VendorAuthProviderPort` cannot be bound to OS key storage |
| API credentials or authorized access | **Pending** | Scoped test/device credentials provisioned on local test unit (never placed in repo/logs) | Live adapter cannot authenticate |
| Device capabilities | **Pending verification** | Whether hardware pushes open/close contact state vs lock-only state, heartbeat cadence, and battery telemetry | `get_door_state()` returns `UNKNOWN` if unconfigured |
| Physical hardware testing | **Pending** | Hardware unit in test setup with contact open/close, chatter, and disconnect tests | Only simulated / mocked behavior is verified |
| Vendor adapter implementation | **Deferred** | Concrete implementation of `VendorTransportPort`, `VendorAuthProviderPort`, and `VendorPayloadMapperPort` | Zero vendor-specific transport code exists in `backend/homeguard` |
| End-to-end hardware validation | **Deferred** | Verification against physical device that `DOOR_OPENED` triggers `ARRIVAL_CONFIRMATION` cleanly while never establishing child identity | Software completion proceeds cleanly using `SimulatorAdapter` |

## Completion Classification Legend

- **IMPLEMENTED AND TESTED:** Implemented in codebase with automated passing tests (`ArrivalController`, `DeterministicRoutineRunner`, `ReminderScheduler`, `SafetyCoordinator`, `Auth/RBAC/TOTP`, `SQLCipher persistence & backup/restore`, `Frontend dashboard`).
- **IMPLEMENTED WITH SIMULATOR:** Functional in application composition using deterministic simulators (`SimulatorAdapter`, `ButtonSimulator`, `SimulatedAudioDeviceDriver`, `SimulatedSTTProvider`, `SimulatedTTSProvider`).
- **API-READY — CLIENT INPUT REQUIRED:** Architectural ports, config schema, retry/timeout/lifecycle wrapper, normalization pipeline, and mock test harness ready (`backend/homeguard/adapters/door/deferred_client/`), awaiting client hardware specification.
- **DEFERRED — HARDWARE VALIDATION REQUIRED:** Physical smart door lock/sensor, physical emergency hardware button, real child acoustic validation on target room acoustics, hardware mute LED verification.
- **NOT IMPLEMENTED:** Production cloud/off-site push notifications (intentionally outside v1 scope), OS Keychain production key custody integration, vendor-specific SwitchBot/hardware client code.
