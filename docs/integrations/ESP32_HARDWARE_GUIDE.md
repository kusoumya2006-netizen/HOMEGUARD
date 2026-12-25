# ESP32 Hardware & Bluetooth Proxy Guide

HOMEGUARD prioritises reusing hardware you already own before purchasing additional parts.

> **Status:** Architecture and ESPHome configuration documented below. Physical flashing, wiring, and range measurements have **not** been executed in this automated session and must be verified on your physical ESP32 board.

---

## 1. Existing Owned Hardware (Do Not Re-Buy)

- **ESP32 development board** (primary prototype controller / Bluetooth Proxy)
- **SwitchBot Lock Ultra** (`lock.lock_ultra_1b74`, door contact `binary_sensor.lock_ultra_1b74`, battery `sensor.lock_ultra_1b74_battery`)
- **Daikin Air Conditioners** (`climate.living_room_ac`, `climate.living_room_ac1`, `climate.living_room_ac2`)
- **Meross MSS110 Smart Plug** (`switch.living_room_living_room_lamp_0`, `light.living_room_living_room_lamp_dnd`)

---

## 2. Step 1 — ESP32 Bluetooth Proxy (Zero Additional Cost)

Use ESPHome to turn your existing ESP32 into a Home Assistant Bluetooth Proxy to evaluate BLE coverage for the SwitchBot Lock Ultra.

### Starter ESPHome YAML

```yaml
esphome:
  name: homeguard-bt-proxy
  friendly_name: HOMEGUARD ESP32 Proxy

esp32:
  board: esp32dev
  framework:
    type: esp-idf

wifi:
  ssid: !secret wifi_ssid
  password: !secret wifi_password

api:
  encryption:
    key: !secret api_encryption_key

ota:
  - platform: esphome

bluetooth_proxy:
  active: true

esp32_ble_tracker:
  scan_parameters:
    active: true
```

### Verification checklist
1. Flash over USB using ESPHome CLI or ESPHome Web.
2. Add the device in Home Assistant → **Settings → Devices & Services → ESPHome**.
3. Confirm SwitchBot Lock Ultra RSSI improves and `lock.lock_ultra_1b74` remains reachable without dropouts.
4. Confirm Home Assistant reports the proxy inside HOMEGUARD's **Security & Entry** view.

---

## 3. Optional Low-Voltage Prototype Expansion (¥5,000 Target Budget)

All wiring is strictly **3.3V / 5V low-voltage** — never connect mains AC directly to a breadboard or ESP32.

| Component | Purpose | Typical GPIO (verify for your board) | Price status |
| --- | --- | --- | --- |
| Magnetic reed switch | Backup door open/closed contact | `GPIO27` (with `INPUT_PULLUP` to GND) | Check Akizuki / Switch Science / Amazon JP |
| PIR motion sensor (HC-SR501 / AM312) | Entry motion presence | `GPIO26` | Check retailer quote |
| SHT31 / BME280 module | Entry temperature & humidity | `I2C`: SDA `GPIO21`, SCL `GPIO22` | Check retailer quote |
| Low-voltage LED + 330 Ω resistor | Visual arrival/status indicator | `GPIO25` | Check retailer quote |
| Active piezo buzzer (3.3V) | Optional local chime | `GPIO33` | Check retailer quote |
| Breadboard + jumper kit + enclosure | Safe bench mounting | — | Check retailer quote |

*(Exact JPY prices change by stock/shipping and are intentionally not fabricated here; confirm live Akizuki Denshi / Switch Science / Amazon JP prices before ordering to stay within ¥5,000.)*

---

## 4. Safety & Integration Rules

- Keep `HOMEGUARD_HOME_ASSISTANT__LOCK_MONITORING_ONLY=true` until you explicitly perform a supervised physical unlock test while standing at the front door.
- Sensor events feed Home Assistant first, which pushes normalized state updates over WebSocket/REST to HOMEGUARD FastAPI.
- Do **not** expose ESPHome, Home Assistant, or MQTT directly to the public internet.
