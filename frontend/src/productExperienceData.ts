export type ProductExperienceSectionId =
  | "overview"
  | "walkthrough"
  | "hardware"
  | "capabilities"
  | "architecture"
  | "security";

export interface WalkthroughChapter {
  id: string;
  chapterNumber: string;
  title: string;
  subtitle: string;
  startSec: number;
  endSec: number;
  durationSec: number;
  topics: string[];
  narrationSummary: string;
  visualFocus: string;
  accentTone: "terracotta" | "amber" | "sage";
}

export interface HardwareGuideCategory {
  id:
    | "smart_door"
    | "smart_lights"
    | "smart_switches"
    | "smart_plugs"
    | "motion_sensors"
    | "home_assistant_hub"
    | "matter_devices";
  label: string;
  tagline: string;
  supportedProtocols: string[];
  supportsQrCommissioning: boolean;
  sampleQrPayload?: string;
  requiredHardware: string[];
  physicalInstallation: string[];
  networkRequirements: string[];
  pairingProcedure: string[];
  homeguardConfiguration: string[];
  connectionVerification: string[];
  troubleshooting: string[];
}

export interface ArchitecturePipelineNode {
  id: string;
  step: string;
  title: string;
  componentPath: string;
  protocol: string;
  summary: string;
  communicatesWithNext: string;
  safetyBoundary: string;
  failureBehavior: string;
}

export interface CapabilityPillar {
  id: string;
  category: string;
  title: string;
  description: string;
  technicalHighlights: string[];
}

export const ECOSYSTEM_PILLARS = [
  {
    id: "smart_door",
    label: "Smart Door Hardware",
    summary: "Deterministic entry detection with monitoring-only lock safeguards.",
  },
  {
    id: "smart_lighting",
    label: "Smart Lighting Systems",
    summary: "Room groups, brightness scaling, Kelvin color temperature, and parent overrides.",
  },
  {
    id: "switches_sensors",
    label: "Switches & Sensors",
    summary: "Real-time hallway occupancy, switches, smart plugs, and offline circuit breakers.",
  },
  {
    id: "home_assistant",
    label: "Home Assistant Hub",
    summary: "Local REST & WebSocket integration running cleanly inside your private home LAN.",
  },
  {
    id: "matter",
    label: "Matter Devices",
    summary: "Vendor-neutral local WebSocket commissioning via Python Matter Server.",
  },
  {
    id: "voice",
    label: "Voice Assistant",
    summary: "On-device macOS speech recognition & structured CHILD_REPORTED routine guidance.",
  },
  {
    id: "automation",
    label: "Household Automation",
    summary: "Parent-approved arrival lighting, night dimming, and full-visibility emergency paths.",
  },
] as const;

export const WALKTHROUGH_CHAPTERS: WalkthroughChapter[] = [
  {
    id: "ch-01",
    chapterNumber: "CHAPTER 01",
    title: "Understanding HOMEGUARD",
    subtitle: "Product architecture, deterministic household workflows & ecosystem scope",
    startSec: 0,
    endSec: 15,
    durationSec: 15,
    topics: [
      "Product architecture: React UI -> FastAPI -> 15-state FSM -> SQLCipher",
      "What HOMEGUARD does: guides children aged 6-10 through safe arrival & routines",
      "Hardware ecosystem: doors, dimmable lights, plugs, switches, sensors & voice",
    ],
    narrationSummary:
      "HOMEGUARD AI unifies local smart-home hardware with a deterministic 15-state arrival and routine engine. All state transitions and audit records live inside encrypted SQLCipher storage under parent control.",
    visualFocus: "Local Appliance Host · Encrypted State Engine · Ecosystem Topology",
    accentTone: "terracotta",
  },
  {
    id: "ch-02",
    chapterNumber: "CHAPTER 02",
    title: "Hardware Installation",
    subtitle: "Smart hub setup, private LAN networking, entry lock & lighting placement",
    startSec: 15,
    endSec: 30,
    durationSec: 15,
    topics: [
      "Smart hub setup: Apple Silicon Mac host + local Home Assistant OS / Matter server",
      "Network connectivity: private home Wi-Fi/Ethernet VLAN with outbound cloud blocked",
      "Smart-door installation: magnetic alignment & Bluetooth/Thread proximity",
      "Smart-light installation & sensor placement in hallway, living room & bedrooms",
    ],
    narrationSummary:
      "Install Home Assistant or the Python Matter Server on your local home subnet. Mount entry sensors cleanly for reliable open/closed telemetry and position hallway lighting to welcome arrivals safely.",
    visualFocus: "Hub Placement · Private Subnet · Entry Magnet Gap · Hallway Sightlines",
    accentTone: "amber",
  },
  {
    id: "ch-03",
    chapterNumber: "CHAPTER 03",
    title: "Hardware Integration",
    subtitle: "Home Assistant token binding, Matter QR pairing, discovery & room mapping",
    startSec: 30,
    endSec: 45,
    durationSec: 15,
    topics: [
      "Connecting Home Assistant via local base URL and long-lived access token",
      "Matter device pairing & 11-digit QR-code commissioning over local IPv6/mDNS",
      "Automatic capability discovery (on_off, brightness, color_temp) & manual registration",
      "Explicit room assignment across Hallway, Living Room, Kitchen, & Bedroom",
    ],
    narrationSummary:
      "Commission Matter devices by scanning their 11-digit setup QR code, or connect Home Assistant on localhost. HOMEGUARD discovers device capabilities automatically and organizes controls by room.",
    visualFocus: "QR Commissioning · Entity Discovery · Capability Inspection · Room Groups",
    accentTone: "sage",
  },
  {
    id: "ch-04",
    chapterNumber: "CHAPTER 04",
    title: "Voice & Intelligence",
    subtitle: "Local voice configuration, natural-language task reporting & context correlation",
    startSec: 45,
    endSec: 60,
    durationSec: 15,
    topics: [
      "Voice assistant configuration: on-device macOS Speech + local Ollama/Qwen companion",
      "Natural-language child commands mapped strictly to deterministic FSM transitions",
      "Device control boundaries: voice never bypasses identity checks or unlocks doors",
      "Contextual intelligence correlating door events, overdue routines & device health",
    ],
    narrationSummary:
      "Children interact naturally through local on-device speech without cloud recording. Spoken completion reports become CHILD_REPORTED evidence, while parent verification and safety guards remain strictly deterministic.",
    visualFocus: "On-Device Speech · Zero Transcripts · Multi-Signal Context Correlator",
    accentTone: "terracotta",
  },
  {
    id: "ch-05",
    chapterNumber: "CHAPTER 05",
    title: "Automation",
    subtitle: "Arrival-triggered lighting, night routine dimming & emergency visibility",
    startSec: 60,
    endSec: 75,
    durationSec: 15,
    topics: [
      "Arrival-triggered lighting activates approved Hallway illumination on door open",
      "Scheduled & Night Routine dimming obeys per-room brightness caps & manual overrides",
      "Smart-device coordination pauses gently if a device trips the offline circuit breaker",
      "Emergency priority safety workflows force 100% lighting visibility immediately",
    ],
    narrationSummary:
      "Parent-approved automation rules respond immediately to household context: welcoming door arrivals in the hallway, respecting manual parent overrides during night dimming, and maximizing emergency light visibility.",
    visualFocus: "Arrival Rule · Manual Override Preservation · Offline Backoff · Emergency 100%",
    accentTone: "amber",
  },
  {
    id: "ch-06",
    chapterNumber: "CHAPTER 06",
    title: "Security & Privacy",
    subtitle: "Parent step-up authorization, LAN-only egress checks & immutable audit logs",
    startSec: 75,
    endSec: 90,
    durationSec: 15,
    topics: [
      "Parent permissions: Argon2id + TOTP step-up required for device & rule changes",
      "Device authorisation: Caregivers receive scoped room/device grants only",
      "Local-first operation: IntegrationGateway blocks public internet device egress",
      "Secure communication: credentials stay backend-only and every command is audited",
    ],
    narrationSummary:
      "Every automation starts disabled until an authenticated Admin Parent approves it. Credentials never leave the encrypted backend, non-LAN egress is blocked by default, and every command enters the immutable audit log.",
    visualFocus: "Argon2id + TOTP · Caregiver RBAC · Gateway Egress Guard · Audit Trail",
    accentTone: "sage",
  },
];

export const HARDWARE_GUIDES: HardwareGuideCategory[] = [
  {
    id: "smart_door",
    label: "Smart Door",
    tagline: "Primary entry-detection boundary combining Smart Lock telemetry and contact state.",
    supportedProtocols: ["Home Assistant REST/WS", "SwitchBot Lock Ultra (via HA)", "SimulatorAdapter"],
    supportsQrCommissioning: false,
    requiredHardware: [
      "Compatible smart lock or magnetic entry contact sensor (e.g., SwitchBot Lock Ultra + Keypad/Magnet)",
      "Mac mini / Apple Silicon host or Home Assistant bridge within 5-8 meters Bluetooth/Thread range",
      "Fresh batteries (>25% charge) and physical door alignment shim if doorframe is recessed",
    ],
    physicalInstallation: [
      "Clean the interior lock escutcheon and frame with isopropyl alcohol before mounting.",
      "Attach the door position magnet within 15-20 mm of the lock body sensor ridge.",
      "Verify smooth deadbolt throw with the door closed — friction causes stalled lock states.",
      "Never rely on adhesive alone on textured metal frames; use included screw anchors where supported.",
    ],
    networkRequirements: [
      "Local Bluetooth / Thread bridge inside Home Assistant OS or ESPHome Bluetooth Proxy on private LAN.",
      "No internet cloud relay needed when integrated over Home Assistant Local API.",
      "Ensure mDNS / private IP reachability between HOMEGUARD host and Home Assistant (port 8123).",
    ],
    pairingProcedure: [
      "Add the door lock / contact entity in Home Assistant → Settings → Devices & Services.",
      "Confirm both lock state (`lock.*`) and door contact (`binary_sensor.*_door`) entities appear.",
      "In `.env` / backend config, point `HOMEGUARD_HOME_ASSISTANT__DOOR_ENTITY_ID` to the canonical entity.",
    ],
    homeguardConfiguration: [
      "HOMEGUARD classifies locks strictly as MONITORING-ONLY in `SmartHomeController`.",
      "Select `door_provider='home_assistant'` for physical entry or `'simulator'` for evaluation.",
      "Configure `door_debounce_ms >= 500` and `door_reentry_cooldown_seconds` to filter door bounce.",
    ],
    connectionVerification: [
      "Open **Home Operations** or **Smart Home** and confirm status shows `ONLINE / CONNECTED` (not `UNKNOWN`).",
      "Open the physical door once and verify `ArrivalStateChanged` transitions session to `DOOR_OPEN_DETECTED`.",
      "Verify identity explicitly remains unverified (`UNVERIFIED ID`) until parent or biometric confirmation.",
    ],
    troubleshooting: [
      "Status stays `UNKNOWN` or `DISCONNECTED`: Check Home Assistant token validity and LAN firewall port 8123.",
      "Duplicate arrival sessions on one door swing: Increase `door_debounce_ms` (default 500 ms+).",
      "Unlock button blocked (HTTP 403): Intentional child-safety guard — HOMEGUARD never triggers remote unlock.",
    ],
  },
  {
    id: "smart_lights",
    label: "Smart Lights",
    tagline: "Room-grouped fixtures with ON/OFF, 0-100% brightness scaling, and Kelvin color temperature.",
    supportedProtocols: ["Matter over Wi-Fi / Thread", "Home Assistant (`light.*`)", "SimulatorAdapter"],
    supportsQrCommissioning: true,
    sampleQrPayload: "MT:Y.K9042C00KA0648G00",
    requiredHardware: [
      "Matter-certified or Home Assistant-compatible smart bulbs, ceiling fixtures, or dimmer switches",
      "Existing wall toggle switch kept in ON position (or smart relay switch behind faceplate)",
      "Optional Thread Border Router if deploying Matter-over-Thread bulbs",
    ],
    physicalInstallation: [
      "Switch OFF circuit breaker before replacing ceiling fixtures or hardwired dimmers.",
      "Install smart bulbs only on non-dimmer standard sockets to avoid flickering power supplies.",
      "Label the physical wall switch so family members keep mains power supplied to smart bulbs.",
    ],
    networkRequirements: [
      "2.4 GHz Wi-Fi (WPA2/WPA3) on the same local subnet as Home Assistant / Matter Server.",
      "IPv6 link-local & mDNS multicast enabled for Matter bulb discovery and keepalive.",
    ],
    pairingProcedure: [
      "Put the bulb in pairing mode (typically 3-5 power cycles until warm pulse).",
      "For Matter: scan the 11-digit QR code in Python Matter Server or Home Assistant Matter add-on.",
      "For Home Assistant native fixtures (Hue/LIFX/Wiz): complete local discovery inside HA Integrations.",
    ],
    homeguardConfiguration: [
      "Open **Smart Home → Sync Device States** so HOMEGUARD imports capabilities (`on_off`, `brightness`, `color_temp`).",
      "Assign or verify the room (`Hallway`, `Living Room`, `Bedroom`, `Kitchen`) for room-group controls.",
      "Set per-room `max_brightness_pct` and toggle **Caregiver control** only where desired.",
    ],
    connectionVerification: [
      "Toggle individual light power and drag the brightness slider in **Smart Home**; confirm state syncs back.",
      "Run **Room lights on / Dim 40% / Off** to verify synchronized room-group execution.",
      "Confirm **Manual parent override active** badge appears and blocks Night Routine overwrite.",
    ],
    troubleshooting: [
      "Device shows `Offline` after 3 failed commands: Circuit breaker halted retries — restore wall switch power and click **Sync Device States**.",
      "Color temp control hidden: Bulb attributes did not advertise `color_temp` / `supported_color_modes`; verify fixture specs.",
    ],
  },
  {
    id: "smart_switches",
    label: "Smart Switches",
    tagline: "Reliable ON/OFF circuit control for hallway sconces, kitchen counters, and study zones.",
    supportedProtocols: ["Home Assistant (`switch.*`)", "Matter On/Off Switch", "SimulatorAdapter"],
    supportsQrCommissioning: true,
    sampleQrPayload: "MT:W8400G0012SW9981K00",
    requiredHardware: [
      "UL/CE-listed smart wall switch or scene switch (`on_off` capability)",
      "Neutral wire in wall box if required by switch hardware specification",
    ],
    physicalInstallation: [
      "Turn off the main circuit breaker and verify zero voltage with a non-contact tester.",
      "Connect Line, Load, Neutral, and Ground conductors firmly to switch terminals.",
      "Mount flush inside gang box before restoring breaker power and testing physical paddle.",
    ],
    networkRequirements: [
      "Private 2.4 GHz Wi-Fi / Thread / Zigbee coordinator connected locally to Home Assistant or Matter.",
    ],
    pairingProcedure: [
      "Hold the switch paddle for 5 seconds to enter pairing mode.",
      "Commission via Matter QR or Home Assistant local integration.",
      "Name the entity cleanly (e.g., `switch.kitchen_counter`) including room name for auto-grouping.",
    ],
    homeguardConfiguration: [
      "Click **Sync Device States** or use **Register smart-home device manually** (`Type: Switch`).",
      "Verify only `on_off` capability is listed — brightness commands are automatically rejected (HTTP 422).",
    ],
    connectionVerification: [
      "Press **Turn on / Turn off** in **Smart Home** and observe physical relay click within 1 second.",
      "Confirm **Recent smart-home activity** records `COMMAND_EXECUTED` with `OK` outcome.",
    ],
    troubleshooting: [
      "Status out of sync after physical wall press: Ensure Home Assistant webhook/polling interval updates switch state cleanly.",
      "Relay clicks off immediately: Check max load wattage rating vs connected appliance.",
    ],
  },
  {
    id: "smart_plugs",
    label: "Smart Plugs",
    tagline: "Appliance & desk-lamp outlet control with strict capability enforcement (no dimming).",
    supportedProtocols: ["Matter Smart Plug", "Home Assistant (`switch.*_plug`)", "SimulatorAdapter"],
    supportsQrCommissioning: true,
    sampleQrPayload: "MT:P1024PLG8821M004400",
    requiredHardware: [
      "15A Matter or Home Assistant local smart plug",
      "Plugged-in desk lamp, fan, or white-noise machine compatible with sudden power cycling",
    ],
    physicalInstallation: [
      "Insert smart plug directly into a grounded wall receptacle (avoid chaining power strips).",
      "Leave the connected lamp/appliance physical switch in ON state.",
    ],
    networkRequirements: [
      "2.4 GHz private home Wi-Fi or Thread mesh reachable by Home Assistant / Matter Server.",
    ],
    pairingProcedure: [
      "Press and hold side button until LED flashes rapid amber/blue.",
      "Commission Matter QR payload or pair into Home Assistant Local API.",
    ],
    homeguardConfiguration: [
      "HOMEGUARD automatically classifies entities containing `plug` or Matter Plug clusters as `PLUG`.",
      "Confirm room assignment (e.g., `Hallway` or `Bedroom`) and Caregiver permission setting.",
    ],
    connectionVerification: [
      "Verify card displays `PLUG` type, ON/OFF toggle button, and NO brightness/Kelvin sliders.",
      "Test toggling ON/OFF and verify audit log records event without exposing tokens.",
    ],
    troubleshooting: [
      "Plug appears as `SWITCH` instead of `PLUG`: Include `plug` in entity name or register manually as `PLUG`.",
      "Plug offline after unplugging from wall: Circuit breaker logs `SMART_DEVICE_OFFLINE` exception until re-plugged and synced.",
    ],
  },
  {
    id: "motion_sensors",
    label: "Motion Sensors",
    tagline: "Read-only occupancy & contact telemetry feeding contextual intelligence without recording video.",
    supportedProtocols: ["Home Assistant (`binary_sensor.*`)", "Matter Occupancy Cluster"],
    supportsQrCommissioning: true,
    sampleQrPayload: "MT:S4410MOT9912T001000",
    requiredHardware: [
      "PIR / mmWave Matter or Home Assistant occupancy sensor",
      "Corner wall bracket mounted at 1.8-2.2 m height facing hallway traffic path",
    ],
    physicalInstallation: [
      "Angle sensor away from heat vents, sunlit windows, and swaying curtains to prevent false triggers.",
      "Test detection cone along entry path so child height (1.1-1.4 m) triggers reliably.",
    ],
    networkRequirements: [
      "Thread / Zigbee / local Wi-Fi link with battery sleep intervals tuned for rapid wake (<500 ms).",
    ],
    pairingProcedure: [
      "Pull battery tab and pair into Home Assistant or Matter controller.",
      "Verify Home Assistant `device_class: motion` or `occupancy` attribute is populated.",
    ],
    homeguardConfiguration: [
      "HOMEGUARD treats sensors strictly as READ-ONLY (`SENSOR`) for situational telemetry and never creates fake commands.",
      "Verify sensor appears in its assigned room panel (`Front Entry Motion Sensor`) during Sync.",
    ],
    connectionVerification: [
      "Walk past sensor and run **Sync Device States**; confirm `power_state` toggles between `off` and `on`.",
      "Confirm **Last sync** timestamp updates cleanly without creating manual command buttons.",
    ],
    troubleshooting: [
      "Stuck `on` for >2 minutes: Normal sensor cooldown holdoff window; check hardware dip-switch cooldown.",
      "Battery drain: Confirm Thread/Zigbee parent repeater is within 10 meters.",
    ],
  },
  {
    id: "home_assistant_hub",
    label: "Home Assistant Hub",
    tagline: "Local automation & hardware bridge running inside UTM/appliance on your private LAN.",
    supportedProtocols: ["Local HTTP REST API (`/api/states`)", "Local WebSocket (`/api/websocket`)"],
    supportsQrCommissioning: false,
    requiredHardware: [
      "Mac mini / MacBook Air running Home Assistant OS in UTM VM (or Raspberry Pi 4/5 appliance)",
      "USB Bluetooth / Thread / Zigbee coordinator passed through to HA OS VM",
    ],
    physicalInstallation: [
      "Boot Home Assistant OS inside UTM with Bridged Networking (not NAT) so LAN devices remain reachable.",
      "Connect host via Ethernet or reliable 5 GHz Wi-Fi on the household primary subnet.",
    ],
    networkRequirements: [
      "Port `8123` open on LAN host firewall between HOMEGUARD FastAPI backend and Home Assistant.",
      "`IntegrationGateway.assert_local_only()` permits private/loopback IPs and blocks public WAN URLs.",
    ],
    pairingProcedure: [
      "In Home Assistant Profile → Security, generate a Long-Lived Access Token.",
      "Store `HOMEGUARD_HOME_ASSISTANT__ENABLED=true`, `BASE_URL=http://<LAN-IP>:8123`, and `TOKEN` in local `.env`.",
    ],
    homeguardConfiguration: [
      "Restart backend so `HomeAssistantSmartHomeAdapter` activates on startup.",
      "Verify **Adapter Connectivity** card reads `HOME_ASSISTANT_LIVE` and discovers entities.",
    ],
    connectionVerification: [
      "Run `GET /api/v1/smart-home/overview` or click **Sync Device States**.",
      "Confirm HA tokens NEVER appear in API responses, React state, or structured logs.",
    ],
    troubleshooting: [
      "`HA_UNREACHABLE`: Verify UTM bridged adapter IP did not change via DHCP — assign a static DHCP lease.",
      "`GATEWAY_BLOCKED`: Ensure `BASE_URL` uses a loopback or RFC-1918 private LAN address.",
    ],
  },
  {
    id: "matter_devices",
    label: "Matter Devices",
    tagline: "Local WebSocket JSON-RPC integration via Python Matter Server with cluster-level control.",
    supportedProtocols: ["Matter JSON-RPC WebSocket (`ws://<host>:5580/ws`)", "Clusters 6 (OnOff) & 8 (Level)"],
    supportsQrCommissioning: true,
    sampleQrPayload: "MT:Y.K9042C00KA0648G00",
    requiredHardware: [
      "Matter-certified bulb, plug, switch, or bridge with 11-digit QR / manual pairing code",
      "Running Python Matter Server instance on localhost or trusted LAN IP (`ws://127.0.0.1:5580/ws`)",
    ],
    physicalInstallation: [
      "Keep commissioning phone/host on the same Wi-Fi/Thread subnet as the Matter accessory.",
      "Keep the printed QR setup label safely archived for future fabric re-commissioning.",
    ],
    networkRequirements: [
      "mDNS (UDP 5353) and IPv6 ULA enabled across host and Thread Border Router.",
      "`HOMEGUARD_MATTER__ENABLED=true` and `HOMEGUARD_MATTER__SERVER_URL=ws://127.0.0.1:5580/ws`.",
    ],
    pairingProcedure: [
      "Commission the device onto your Matter fabric via QR code (`python-matter-server` UI or HA Matter).",
      "Confirm node appears in `get_nodes` RPC with `available: true` and OnOff/Level clusters.",
    ],
    homeguardConfiguration: [
      "HOMEGUARD queries `get_nodes` cleanly (bypassing HTTP proxies with `proxy=None` for direct LAN WS).",
      "Attributes `1/6/0` (OnOff), `1/8/0` (Level), and `1/768/7` (Mireds) map automatically into capabilities.",
    ],
    connectionVerification: [
      "Click **Sync Device States** in **Smart Home** and confirm **Matter Controller** shows `MATTER_LIVE`.",
      "Test brightness control — adapter sends `MoveToLevelWithOnOff` scaled accurately to 0-254.",
    ],
    troubleshooting: [
      "`MATTER_UNCONFIGURED`: Set `HOMEGUARD_MATTER__ENABLED=true` and `SERVER_URL`.",
      "`MATTER_UNREACHABLE`: Confirm Python Matter Server is listening on port 5580 and not hibernated.",
    ],
  },
];

export const ARCHITECTURE_PIPELINE: ArchitecturePipelineNode[] = [
  {
    id: "physical_devices",
    step: "01",
    title: "Physical Devices",
    componentPath: "SwitchBot Lock Ultra · Matter Bulbs · HA Plugs & Motion Sensors",
    protocol: "Bluetooth / Thread / Matter / Local Wi-Fi",
    summary:
      "Hardware endpoints detect door openings, occupancy pulses, and execute verified lighting/switch state changes inside the home.",
    communicatesWithNext:
      "Emits raw state transitions and responds to On/Off, Brightness (0-254), and Kelvin commands.",
    safetyBoundary:
      "Physical door state NEVER grants child identity verification on its own; exterior locks refuse automated unlock.",
    failureBehavior:
      "Dead batteries or unplugged outlets mark node `unavailable` without crashing the household controller.",
  },
  {
    id: "gateway_ha",
    step: "02",
    title: "Home Assistant / Integration Gateway",
    componentPath: "backend/homeguard/gateway/policy.py + HomeAssistant & Matter Adapters",
    protocol: "Private LAN HTTP REST + Local WebSocket (`proxy=None`, `trust_env=False`)",
    summary:
      "Enforces strict local-only egress policy so hardware communication stays on loopback or private RFC-1918 LAN addresses.",
    communicatesWithNext:
      "Normalizes manufacturer-specific attributes into typed `DiscoveredSmartDevice` & `DoorEvent` contracts.",
    safetyBoundary:
      "Blocks public WAN URLs (`LOCAL_ONLY_VIOLATION`) and strips access tokens from all snapshots & telemetry.",
    failureBehavior:
      "Returns structured `HA_UNREACHABLE` / `MATTER_UNREACHABLE` codes rather than hanging FastAPI worker threads.",
  },
  {
    id: "homeguard_backend",
    step: "03",
    title: "HOMEGUARD Backend",
    componentPath: "backend/homeguard/app.py · Arrival FSM · SQLCipher Persistence",
    protocol: "FastAPI ASGI + SSE (`EventBus`) + Serialized WAL SQLCipher",
    summary:
      "Runs the deterministic 15-state household FSM, Argon2id/TOTP RBAC authentication, and encrypted local storage.",
    communicatesWithNext:
      "Publishes canonical arrival/safety transitions and device telemetry to the Contextual Intelligence Engine.",
    safetyBoundary:
      "Enforces CSRF tokens, parent step-up elevation for permissions/automations, and immutable audit logging.",
    failureBehavior:
      "Degraded recovery gate halts unsafe automation if SQLCipher storage health checks fail.",
  },
  {
    id: "intelligence_engine",
    step: "04",
    title: "Intelligence Engine",
    componentPath: "backend/homeguard/intelligence/engine.py · Correlator · Exception Engine",
    protocol: "Async Signal Correlation (`evaluate_context`)",
    summary:
      "Correlates door events, routine prerequisites, overdue tasks, emergency flags, and smart-device health cleanly.",
    communicatesWithNext:
      "Invokes `SmartHomeAutomationEngine` for approved triggers and logs explainable decision records.",
    safetyBoundary:
      "AI/companion layers can explain or propose actions, never alter FSM safety states or bypass parent verification.",
    failureBehavior:
      "Raises open `SMART_DEVICE_OFFLINE` parent exceptions cleanly and auto-resolves once device reconnects.",
  },
  {
    id: "automation_execution",
    step: "05",
    title: "Automation Execution",
    componentPath: "backend/homeguard/smarthome/controller.py & automation.py",
    protocol: "Typed `SmartDeviceCommand` with Circuit Breaker & Override Guard",
    summary:
      "Evaluates per-room brightness caps, caregiver grants, manual override flags, and emergency overrides before dispatch.",
    communicatesWithNext:
      "Sends validated commands back through the chosen `SmartHomeAdapter` (`HOME_ASSISTANT`, `MATTER`, `SIMULATOR`).",
    safetyBoundary:
      "All new automations start DISABLED (`enabled=0`) until approved by Admin Parent; 3 failures trip backoff.",
    failureBehavior:
      "Skips offline devices cleanly instead of flooding home Wi-Fi/Thread radios with doomed retries.",
  },
  {
    id: "physical_loop_complete",
    step: "06",
    title: "Physical Devices (Closed Loop)",
    componentPath: "Room Lights · Hallway Entry Lighting · Audit Log · Live SSE UI",
    protocol: "Verified State Confirmation → `SmartHomeUpdated` SSE Push",
    summary:
      "Updated physical state persists to SQLCipher, writes `SMART_DEVICE_EVENTS`, and updates every open parent dashboard live.",
    communicatesWithNext:
      "Feeds back into Step 01 & Context Engine so UI sliders, overrides, and room counts match physical reality.",
    safetyBoundary:
      "Every automated or manual action leaves an immutable actor + timestamp + outcome record.",
    failureBehavior:
      "Stale/failed commands trigger immediate UI alert banner & recovery instructions.",
  },
];

export const CAPABILITY_PILLARS: CapabilityPillar[] = [
  {
    id: "cap-lighting",
    category: "Room-Aware Lighting",
    title: "Synchronized room groups with manual override protection",
    description:
      "Control individual fixtures or entire room lighting groups across Hallway, Living Room, Kitchen, and Bedroom with per-room brightness caps.",
    technicalHighlights: [
      "Automatic 0-255 (HA) and 0-254 (Matter Cluster 8) brightness normalization",
      "Kelvin warmth control (2200K-6000K) exposed only when hardware supports it",
      "Parent manual changes flag manual override so Night Routine dimming never fights parents",
    ],
  },
  {
    id: "cap-safety-priority",
    category: "Deterministic Safety Priority",
    title: "Arrival assistance without weakening identity or lock safety",
    description:
      "Child arrival can illuminate the hallway immediately upon door opening while identity strictly remains UNVERIFIED ID until confirmed.",
    technicalHighlights: [
      "Emergency trigger elevates visibility lighting to 100% regardless of night dim rules",
      "Exterior smart locks remain monitoring-only (HTTP 403 LOCK_MONITORING_ONLY on control)",
      "Offline circuit breaker trips after 3 consecutive failures and raises parent exception alerts",
    ],
  },
  {
    id: "cap-voice",
    category: "Local Voice & Routine Guidance",
    title: "On-device speech interaction grounded in explicit verification tiers",
    description:
      "Children report completed tasks verbally using macOS on-device speech recognition without uploading audio clips or saving transcripts.",
    technicalHighlights: [
      "Spoken task claims record as CHILD_REPORTED — never SENSOR_VERIFIED or PARENT_VERIFIED",
      "Local Ollama + Qwen companion explains household context using read-only signals",
      "Step dependency gates keep safety-critical chores blocked until prerequisite checks pass",
    ],
  },
];

export const SECURITY_PRIVACY_PILLARS = [
  {
    title: "Parent Permissions & Step-Up RBAC",
    detail:
      "Admin Parents authenticate with Argon2id + optional 2-phase TOTP. Step-up verification protects device registration, room permissions, caregiver delegation, and automation approvals.",
  },
  {
    title: "Local-First Storage & Network Isolation",
    detail:
      "All device states, audit logs, and routines live in encrypted SQLCipher storage on your Mac. IntegrationGateway rejects public external hosts so local bridges stay strictly on LAN.",
  },
  {
    title: "Zero Credential Exposure",
    detail:
      "Home Assistant tokens and Matter endpoints remain inside backend SecretStr configuration. API responses and UI views never receive tokens, and structured logging redacts secrets.",
  },
  {
    title: "Safe-by-Default Automation State",
    detail:
      "Out of the box, automation rules seed disabled (`enabled=0`). Parents explicitly review and enable arrival, night routine, and emergency lighting behaviors per room.",
  },
] as const;
