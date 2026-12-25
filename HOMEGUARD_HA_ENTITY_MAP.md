# HOMEGUARD Home Assistant Entity Map & Implementation Plan

> Read-only discovery snapshot captured from the local Home Assistant UTM instance via `/api/config`, `/api/states`, and `/api/services` on `2026-12-24` without toggling any physical device or exposing credentials/coordinates.

## 1. Instance Overview

| Field | Discovered Value |
| --- | --- |
| Home Assistant Core | `2026.12.3` (`RUNNING`) |
| Location / Time Zone | `Home` · `Asia/Tokyo` (`°C`, `km`, `m/s`, `mm`, `JPY`) |
| Total Entities | `57` |
| Key Loaded Components | `daikin`, `meross_lan`, `robovac` (`vacuum`, `camera`, `sensor`, `switch`, `select`), `climate`, `switch`, `light`, `sensor`, `camera`, `automation`, `todo`, `met`, `backup`, `conversation`, `tts` |
| Auth / Secrets | Bearer token kept strictly in backend env; never stored in docs or logs |

---

## 2. Classified Entity Inventory (`57` Entities)

### 2.1 Climate (`climate.*` & Paired AC Power Switches)

| Room Name (`friendly_name`) | Entity ID | State (`hvac_action`) | Temp / Range | HVAC Modes | Fan Modes | Swing Modes | `supported_features` | Paired AC Power Switch |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `PIANO_ROOM` | `climate.living_room_ac` | `heat` (`heating`) | `21.0 °C` -> target `20.0 °C` (`7–35 °C`, step `1`) | `fan_only`, `dry`, `cool`, `heat`, `heat_cool`, `off` | `Auto`, `Quiet`, `1`–`5` (`1`) | `Off`, `Vertical`, `Horizontal`, `3D` (`3D`) | `425` | `switch.living_room_ac_power` (`on`) |
| `OFFICE_ROOM` | `climate.living_room_ac1` | `off` (`off`) | `23.0 °C` -> target `null` (`7–35 °C`, step `1`) | `fan_only`, `dry`, `cool`, `heat`, `heat_cool`, `off` | `Auto`, `Quiet`, `1`–`5` (`Auto`) | `Off`, `Vertical`, `Horizontal`, `3D` (`Off`) | `425` | `switch.living_room_ac1_power` (`off`) |
| `LIVING_ROOM` | `climate.living_room_ac2` | `heat` (`heating`) | `26.0 °C` -> target `25.5 °C` (`7–35 °C`, step `1`) | `fan_only`, `dry`, `cool`, `heat`, `heat_cool`, `off` | `Auto`, `Quiet`, `1`–`5` (`Auto`) | `Off`, `Vertical`, `Horizontal`, `3D` (`Horizontal`) | `425` | `switch.living_room_ac2_power` (`on`) |

> Note: Friendly names (`PIANO_ROOM`, `OFFICE_ROOM`, `LIVING_ROOM`) differ from internal `living_room_ac*` slugs; all discovery & room mapping uses HA's actual `entity_id` and `friendly_name` dynamically.

### 2.2 Meross MSS110 Smart Plug & Lamp Companion Entities

| Role | Entity ID | Friendly Name | State | Attributes / Notes |
| --- | --- | --- | --- | --- |
| Primary Outlet Plug | `switch.living_room_living_room_lamp_0` | `Living room lamp 0` | `on` | `device_class: outlet`, Meross LAN (`Switch`) |
| Status / DND Light | `light.living_room_living_room_lamp_dnd` | `Living room lamp Dnd` | `on` | `color_mode: onoff`, `supported_color_modes: ["onoff"]`, `supported_features: 0` |
| Wi-Fi Signal Sensor | `sensor.living_room_living_room_lamp_signal_strength` | `Living room lamp Signal strength` | `100.0 %` | `state_class: measurement`, `icon: mdi:wifi` |
| Maintenance Buttons | `button.living_room_living_room_lamp_restart`, `button.living_room_living_room_lamp_update` | `Living room lamp Restart` / `Update` | `unknown` | `device_class: restart` / `update` (maintenance-only; excluded from routine/child control) |
| Firmware Tracker | `update.firmware` | `Firmware` (`Living room lamp`) | `off` | `installed_version: 1.1.28`, `latest_version: 1.1.28` |

### 2.3 RoboVac (`vacuum.*` — Explicitly Excluded from HOMEGUARD)

Per product scope (`EXCLUDING RoboVac`), `vacuum.robovac`, `sensor.robovac_battery`, `sensor.robovac_error`, and `update.eufy_robovac` are explicitly excluded from HOMEGUARD discovery, API routes, Companion telemetry, and UI controls.

### 2.4 Temperature, Humidity, Power & Energy Sensors (`18` Daikin Sensors + Weather)

#### `PIANO_ROOM` (`living_room_ac_*`)
- `sensor.living_room_ac_inside_temperature`: `21.0 °C` (`device_class: temperature`)
- `sensor.living_room_ac_outside_temperature`: `9.5 °C` (`device_class: temperature`)
- `sensor.living_room_ac_humidity`: `30.0 %` (`device_class: humidity`)
- `sensor.living_room_ac_target_humidity`: `30.0 %` (`device_class: humidity`)
- `sensor.living_room_ac_compressor_estimated_power_consumption`: `0.21 kW` (`device_class: power`)
- `sensor.living_room_ac_energy_consumption_today`: `2.2 kWh` (`device_class: energy`, `state_class: total_increasing`)

#### `OFFICE_ROOM` (`living_room_ac1_*`)
- `sensor.living_room_ac1_inside_temperature`: `23.0 °C` (`device_class: temperature`)
- `sensor.living_room_ac1_outside_temperature`: `10.5 °C` (`device_class: temperature`)
- `sensor.living_room_ac1_humidity`: `55.0 %` (`device_class: humidity`)
- `sensor.living_room_ac1_target_humidity`: `55.0 %` (`device_class: humidity`)
- `sensor.living_room_ac1_compressor_estimated_power_consumption`: `0 kW` (`device_class: power`)
- `sensor.living_room_ac1_energy_consumption_today`: `0 kWh` (`device_class: energy`, `state_class: total_increasing`)

#### `LIVING_ROOM` (`living_room_ac2_*`)
- `sensor.living_room_ac2_inside_temperature`: `26.0 °C` (`device_class: temperature`)
- `sensor.living_room_ac2_outside_temperature`: `10.5 °C` (`device_class: temperature`)
- `sensor.living_room_ac2_humidity`: `50.0 %` (`device_class: humidity`)
- `sensor.living_room_ac2_target_humidity`: `50.0 %` (`device_class: humidity`)
- `sensor.living_room_ac2_compressor_estimated_power_consumption`: `0.35 kW` (`device_class: power`)
- `sensor.living_room_ac2_energy_consumption_today`: `4.1 kWh` (`device_class: energy`, `state_class: total_increasing`)

#### Local Weather (`weather.home`)
- `weather.home`: `partlycloudy`, `temperature: 7.4 °C`, `humidity: 73 %`, `pressure: 1024.0 hPa`, `wind_speed: 9.0 km/h`, `uv_index: 0.0`, `supported_features: 3`

### 2.5 Cameras & Other Available Entities

- **Cameras (`camera.*`)**: **0 `camera.*` entities currently registered in `/api/states`**, although the `camera` and `robovac.camera` services/components are loaded in Home Assistant (`camera.turn_on`, `camera.turn_off`, `camera.enable_motion_detection`, `camera.disable_motion_detection`, `camera.snapshot`, `camera.record`, `camera.play_stream`). Camera support in HOMEGUARD should dynamically list any `camera.*` entities if later added, while strictly defaulting cameras to **metadata-only / disabled by child-privacy policy** unless an explicit parent view authorizes inspection (never expose raw streams/snapshots to AI or child views).
- **Shopping List (`todo.shopping_list`)**: `state: "0"`, `supported_features: 15` (`todo.get_items`, `add_item`, `update_item`, `remove_item`, `remove_completed_items`).
- **System / Sun / Backup / Updates (`17` entities)**:
  - `sensor.sun_next_dawn`, `sensor.sun_next_dusk`, `sensor.sun_next_midnight`, `sensor.sun_next_noon`, `sensor.sun_next_rising`, `sensor.sun_next_setting`, `sun.sun` (`below_horizon`)
  - `sensor.backup_backup_manager_state` (`idle`), `sensor.backup_next_scheduled_automatic_backup`, `sensor.backup_last_successful_automatic_backup`, `sensor.backup_last_attempted_automatic_backup`, `sensor.backup_last_successful_automatic_backup_size`, `event.backup_automatic_backup`
  - `update.home_assistant_core_update` (`2026.12.3`), `update.home_assistant_supervisor_update` (`2026.12.4`), `update.home_assistant_operating_system_update` (`18.4`), `update.meross_lan` (`v6.0.4`)
- **Voice / Conversation**: `conversation.home_assistant` (`supported_features: 1`), `tts.google_translate_en_com`.
- **Privacy-Excluded Location / Person Entities (`2` entities)**:
  - `person.sidsidhi` (`unknown`) — excluded from child-facing / AI contexts; never expose user IDs.
  - `zone.home` (`[REDACTED_COORDINATES]`, `radius: 100`) — coordinates strictly redacted and never forwarded to prompts or logs.

---

## 3. Relevant Home Assistant Services (`/api/services`)

- **`switch`**: `turn_on`, `turn_off`, `toggle`
- **`light`**: `turn_on` (`brightness_pct`, `color_temp_kelvin`, `rgb_color`, `effect`, `transition`), `turn_off` (`transition`), `toggle`
- **`climate`**: `set_hvac_mode` (`hvac_mode`), `set_temperature` (`temperature`, `temperature_range`, `hvac_mode`), `set_fan_mode` (`fan_mode`), `set_swing_mode` (`swing_mode`), `set_swing_horizontal_mode` (`swing_horizontal_mode`), `set_preset_mode` (`preset_mode`), `set_humidity` (`humidity`), `turn_on`, `turn_off`, `toggle`
- **`vacuum`**: `start`, `pause`, `stop`, `return_to_base`, `locate`, `clean_spot`, `set_fan_speed` (`fan_speed`), `clean_area`, `send_command`
- **`camera`**: `turn_on`, `turn_off`, `enable_motion_detection`, `disable_motion_detection`, `snapshot`, `record`, `play_stream`
- **`automation`**: `turn_on`, `turn_off`, `toggle`, `trigger`, `reload`
- **`todo`**: `get_items`, `add_item`, `update_item`, `remove_item`, `remove_completed_items`
- **`homeassistant`**: `turn_on`, `turn_off`, `toggle`, `update_entity`, `check_config`, `reload_all`

---

## 4. Phased Implementation Plan

### Phase 1 — Backend HA Client & Typed Models (`home_assistant_client.py`)
1. Generalize `call_entity_service(domain, service, entity_id, data=None)` alongside `call_switch_service(...)`, returning the refreshed `HomeAssistantEntityState` and enforcing domain/entity checks (`HA_INVALID_DOMAIN_ENTITY`), `401/403` (`HA_AUTH_FAILED`), `404` (`HA_ENTITY_NOT_FOUND`), timeout (`HA_TIMEOUT`), and clean connection error codes.
2. Add typed climate, vacuum, light, sensor/energy, and camera parsers derived dynamically from `/api/states`:
   - `HomeAssistantClimateDevice`: `entity_id`, `friendly_name` (room label like `PIANO_ROOM`), `hvac_mode`, `hvac_action`, `current_temperature`, `target_temperature`, `min_temp`, `max_temp`, `target_temp_step`, `temperature_unit`, `hvac_modes`, `fan_mode`, `fan_modes`, `swing_mode`, `swing_modes`, `allowlisted`, paired power/temp/humidity/power/energy readings, `online`, `last_updated_utc`.
   - `HomeAssistantVacuumDevice`: `entity_id`, `friendly_name`, `state`, `error_message` (e.g. `"IP Address not set"`), `battery_pct`, `fan_speed`, `fan_speed_list`, `supported_features`, `allowlisted`, `online`, `last_updated_utc`.
   - `HomeAssistantEnvironmentEnergySnapshot`: per-room & whole-home aggregates from temperature (`°C`), humidity (`%`), instantaneous power (`kW` / `W`), daily energy (`kWh`), Wi-Fi signal, and `weather.home`.
   - `HomeAssistantCameraDevice`: dynamic metadata summary (`entity_id`, `friendly_name`, `state`, `online`, `privacy_restricted=True`, no raw video/image proxy to AI or child views).

### Phase 2 — Persistence Allowlists, Integration Service & API (`repository.py`, `service.py`, `api/home_assistant.py`)
1. Extend SQLCipher `SYSTEM_STATE` allowlisting helpers in `SmartDeviceRepository` cleanly via a single generalized helper (`get_ha_allowed_entity_ids` / `set_ha_entity_allowlisted`, preserving `ha_allowed_switch_ids` backward compatibility while supporting `climate.*`, `vacuum.*`, `light.*`).
2. Add `ADMIN_PARENT` + Step-Up + CSRF control methods on `HomeAssistantIntegrationService`:
   - `execute_climate_action(...)`: validates `hvac_mode` against entity `hvac_modes`, `temperature` within `[min_temp, max_temp]` (default safety clamp `16–30 °C` unless parent explicitly targets device range), `fan_mode` / `swing_mode` against discovered options, `turn_on` / `turn_off`.
   - `execute_vacuum_action(...)`: validates `start`, `pause`, `stop`, `return_to_base`, `locate`, `clean_spot`, `set_fan_speed` against discovered `fan_speed_list`, failing safely on `error`/`unavailable` states.
   - `execute_entity_action(...)` guardrail: ALWAYS rejects `initiated_by_ai=True`, non-`ADMIN_PARENT`, non-allowlisted entities, and never logs tokens.
3. Add routes on `/api/integrations/home-assistant` (`api/home_assistant.py`):
   - `GET /overview` (or enriched `/status` & domain endpoints `/climate`, `/vacuums`, `/telemetry`, `/cameras`)
   - `POST /entities/{entity_id}/allowlist` (Admin + Step-Up + CSRF)
   - `POST /climate/{entity_id}/control` (Admin + Step-Up + CSRF)
   - `POST /vacuums/{entity_id}/control` (Admin + Step-Up + CSRF)

### Phase 3 — Smart Home Adapter, Safe Automation & AI Companion Proposals
1. **SmartHomeAdapter & Automation (`smarthome/adapter.py`, `smarthome/automation.py`, `smarthome/controller.py`)**:
   - Enrich `HomeAssistantSmartHomeAdapter` discovery so `climate.*` (`CLIMATE`), `vacuum.*` (`SWITCH`/appliance metadata or mapped cleanly without breaking existing `SmartDeviceType`), `sensor.*` (`SENSOR`), and `light.*` (`LIGHT`) synchronize cleanly and surface temperature/humidity/power/energy attributes.
   - Allow parent-configured `SmartAutomationRuleRecord` (`CHILD_ARRIVAL`, `NIGHT_ROUTINE`, `EMERGENCY`) to target allowlisted `CLIMATE` / `PLUG` / `LIGHT` entities safely (e.g., comfortable arrival climate target, night plug off) while keeping `LOCK` and child-task verification strictly blocked from automatic completion.
2. **AI Assistant (`companion/service.py`)**:
   - Pass sanitized HA environment, climate, energy, and RoboVac health summary (excluding `person.*`, coordinates, tokens, cameras) into `CompanionService` context so parents can ask natural questions (e.g., *"What are the room temperatures and AC energy today?"*, *"What is wrong with the RoboVac?"*, *"Cool down PIANO_ROOM to 22 degrees"*).
   - When the user asks AI to change a device state (climate, plug/switch, RoboVac), AI ONLY creates a structured `proposed_action` (`action_kind: "HA_DEVICE_CONTROL"`, `requires_confirmation: True`) requiring explicit `ADMIN_PARENT` confirmation + Step-Up + CSRF via parent UI/API (`apply_recommendation` / `/api/integrations/home-assistant/.../control`). AI must NEVER execute hardware commands directly, especially in `child` audience mode.

### Phase 4 — Frontend UI (`HomeAssistantSection.tsx`, `OperationsView.tsx`, `SmartHomeView.tsx`, `api.ts`, `types.ts`)
1. Show structured HA views in `HomeAssistantSection.tsx` (without removing existing controls):
   - **Climate Rooms (`PIANO_ROOM`, `OFFICE_ROOM`, `LIVING_ROOM`)**: current/outside temp, humidity, compressor kW, today kWh, HVAC mode selector, temperature +/- & target input, fan/swing controls, allowlist toggle, Step-Up gate.
   - **Physical Smart Plugs & Indicator Lights**: Meross `switch.living_room_living_room_lamp_0` + paired `light.living_room_living_room_lamp_dnd` + Wi-Fi signal `%`.
   - **RoboVac Status & Control**: clearly surfaces `error` (`"IP Address not set"`) / `unavailable` battery (`%`), fan speed selector, allowlist toggle, `Start` / `Pause` / `Dock` / `Locate`.
   - **Environment & Energy Telemetry + Weather**: whole-home live power (`kW`), today's total energy (`kWh`), room comfort grid, `weather.home`.
   - **Cameras & Privacy Boundary**: shows dynamic `camera.*` count (`0 configured` currently) and child-privacy notice (no AI/child camera feed access).
   - **AI Proposed Hardware Action Card** (when companion proposes a device change): explicit parent review & confirm button gated by Step-Up + CSRF.

### Phase 5 — Verification
- Extend backend integration & unit tests (`tests/integration/test_home_assistant_integration.py`, companion/automation tests) and frontend tests (`frontend/tests/dashboard.test.mjs`).
- Run `ruff`, `mypy`, full `pytest`, `npx tsc --noEmit`, `npm test`, and `npm run build`.
- Re-verify live read-only discovery against `http://192.168.64.3` cleanly without toggling physical devices.
