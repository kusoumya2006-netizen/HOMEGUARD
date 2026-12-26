import { ClockPanel } from "./ClockPanel.tsx";
import {
  describeArrivalStatus,
  describeDoorDeviceTelemetry,
  describeDoorHealth,
  describeFsmState,
  describeMicState,
  describeVerificationProvenance,
  formatLocalTime,
} from "./formatters.ts";
import type {
  ActiveParentSnapshot,
  ActiveParentStepView,
  ContextEvaluationSummaryView,
  DashboardTab,
  DoorStateResponse,
  GatewayStatusResponse,
  HomeAssistantIntegrationSnapshotView,
  HouseholdBriefingResponse,
  HouseholdOverviewResponse,
  ReadinessResponse,
  RoutineDefinition,
} from "./types.ts";

const DEFAULT_HOME_STEPS: ReadonlyArray<{
  step_id: string;
  step_order: number;
  title: string;
}> = [
  { step_id: "default-1", step_order: 1, title: "Put your backpack in its place" },
  { step_id: "default-2", step_order: 2, title: "Wash your hands" },
  { step_id: "default-3", step_order: 3, title: "Drink some water" },
];

export interface HomeViewProps {
  snapshot: ActiveParentSnapshot | null;
  routines: RoutineDefinition[];
  door: DoorStateResponse | null;
  readiness: ReadinessResponse | null;
  householdOverview?: HouseholdOverviewResponse | null;
  gatewayStatus?: GatewayStatusResponse | null;
  briefing?: HouseholdBriefingResponse | null;
  haIntegration?: HomeAssistantIntegrationSnapshotView | null;
  intelligenceContext?: ContextEvaluationSummaryView | null;
  busy: boolean;
  stale?: boolean;
  onConfirmArrival: (sessionId: string) => void;
  onAckEmergency: (alertId: string) => void;
  onControlHaSwitch?: (entityId: string, action: "turn_on" | "turn_off" | "toggle") => void;
  onControlHaLight?: (
    entityId: string,
    payload: { action: "turn_on" | "turn_off" | "toggle" },
  ) => void;
  onControlHaClimate?: (
    entityId: string,
    payload: {
      action: "turn_on" | "turn_off" | "set_temperature" | "set_hvac_mode";
      temperature?: number;
      hvac_mode?: string;
    },
  ) => void;
  onDecideAction?: (actionId: string, decision: "APPROVE" | "REJECT") => void;
  onDecideException?: (
    exceptionId: string,
    decision: "ACKNOWLEDGED" | "RESOLVED" | "DISMISSED",
  ) => void;
  onNavigate: (tab: DashboardTab) => void;
}

interface RoomCardSummary {
  room: string;
  temperature: string | null;
  humidity: number | null;
  powerKw: number | null;
  total: number;
  online: number;
  stateSummary: string;
  deviceNames: string[];
  targetTab: DashboardTab;
}

export function HomeView({
  snapshot,
  routines,
  door,
  readiness,
  householdOverview = null,
  gatewayStatus = null,
  briefing = null,
  haIntegration = null,
  intelligenceContext = null,
  busy,
  stale = false,
  onConfirmArrival,
  onAckEmergency,
  onControlHaSwitch,
  onControlHaLight,
  onControlHaClimate,
  onDecideAction,
  onDecideException,
  onNavigate,
}: HomeViewProps) {
  const arrivalInfo = describeArrivalStatus(snapshot?.arrival_status);
  const micInfo = describeMicState(snapshot?.mic_state);
  const doorSummary = describeDoorHealth(snapshot?.door_adapter_health ?? door?.health_state);

  const primaryRoutine =
    (snapshot?.routine_id ? routines.find((r) => r.id === snapshot.routine_id) : undefined) ??
    routines.find((r) => r.id === "routine-demo-arrival") ??
    routines.find((r) => r.active) ??
    routines[0] ??
    null;

  const stepsToShow: ActiveParentStepView[] =
    snapshot && snapshot.steps.length > 0
      ? snapshot.steps
      : primaryRoutine?.steps.length
        ? primaryRoutine.steps.map((st) => ({
            step_id: st.id,
            step_order: st.step_order,
            title: st.title,
            verification_mode: st.verification_mode,
            verification_status: null,
            reason: null,
            sensor_id: st.sensor_id,
            expected_sensor_event: st.expected_sensor_event,
            established_physical_fact: st.established_physical_fact,
            completed_at_utc: null,
          }))
        : DEFAULT_HOME_STEPS.map((st) => ({
            step_id: st.step_id,
            step_order: st.step_order,
            title: st.title,
            verification_mode: "CHILD_REPORTED",
            verification_status: null,
            reason: null,
            sensor_id: null,
            expected_sensor_event: null,
            established_physical_fact: null,
            completed_at_utc: null,
          }));

  const completedCount = stepsToShow.filter((st) => st.verification_status !== null).length;
  const progressPct =
    stepsToShow.length > 0 ? Math.round((completedCount / stepsToShow.length) * 100) : 0;

  const canConfirmArrival =
    snapshot?.session_id != null &&
    !snapshot?.ended_at_utc &&
    (snapshot.arrival_status === "DOOR_OPEN_DETECTED" ||
      snapshot.arrival_status === "CHILD_SELF_CONFIRMED");

  const safetyNeedsAttention = Boolean(
    snapshot?.emergency_active ||
      snapshot?.help_active ||
      snapshot?.help_escalated ||
      snapshot?.storage_unavailable ||
      snapshot?.degraded_mode,
  );

  const doorDevice = snapshot?.door_device ?? null;
  const doorDeviceInfo = doorDevice ? describeDoorDeviceTelemetry(doorDevice) : null;
  const isSimulatedDoor = Boolean(
    doorDevice ? doorDevice.source === "SIMULATED" : door?.adapter_id?.startsWith("simulator"),
  );
  const rawDoorHealth = (snapshot?.door_adapter_health ?? door?.health_state ?? "").toLowerCase();

  const doorBadge = (() => {
    if (doorDevice && doorDeviceInfo) {
      return { className: doorDeviceInfo.badgeClass, label: doorDeviceInfo.badgeLabel };
    }
    if (readiness?.checks.door_adapter === "disabled") {
      return { className: "hg-badge", label: "Hardware pending" };
    }
    if (rawDoorHealth === "offline" || rawDoorHealth === "stopped") {
      return {
        className: "hg-badge hg-badge-warn",
        label: isSimulatedDoor ? "Offline (Simulated)" : "Offline",
      };
    }
    if (rawDoorHealth === "degraded") {
      return {
        className: "hg-badge hg-badge-warn",
        label: isSimulatedDoor ? "Intermittent (Simulated)" : "Intermittent",
      };
    }
    if (rawDoorHealth === "healthy" || rawDoorHealth === "ok") {
      return {
        className: isSimulatedDoor ? "hg-badge hg-badge-warn" : "hg-badge hg-badge-ok",
        label: isSimulatedDoor ? "Simulated" : "Ready",
      };
    }
    if (readiness?.checks.door_adapter === "unavailable") {
      return { className: "hg-badge hg-badge-warn", label: "Unavailable" };
    }
    if (isSimulatedDoor) {
      return { className: "hg-badge hg-badge-warn", label: "Simulated" };
    }
    return { className: "hg-badge", label: "Standby" };
  })();

  const doorPhysicalLabel =
    door?.door_state === "OPEN"
      ? "Open"
      : door?.door_state === "CLOSED"
        ? "Closed"
        : doorDevice?.door_state === "OPEN"
          ? "Open"
          : doorDevice?.door_state === "CLOSED"
            ? "Closed"
            : snapshot?.latest_door_event?.event_type === "DOOR_OPENED"
              ? "Recently opened"
              : "Standby";

  // Real discovered HA devices (ZERO mock data, RoboVac excluded by backend)
  const haLocks = haIntegration?.locks ?? [];
  const haClimates = haIntegration?.climates ?? [];
  const haLights = haIntegration?.lights ?? [];
  const pairedAcSwitchIds = new Set(
    haClimates
      .map((c) => c.paired_power_switch_id)
      .filter((id): id is string => Boolean(id)),
  );
  const haStandaloneSwitches = (haIntegration?.switches ?? []).filter(
    (sw) => !pairedAcSwitchIds.has(sw.entity_id),
  );
  const haWeather = haIntegration?.weather ?? null;
  const activeHaAlerts = (haIntegration?.safety_alerts ?? []).filter(
    (a) => a.status === "ACTIVE",
  );
  const offlineControlledNames = [
    ...haLocks.filter((d) => !d.online).map((d) => d.friendly_name),
    ...haClimates.filter((d) => !d.online).map((d) => d.friendly_name),
    ...haStandaloneSwitches.filter((d) => !d.online).map((d) => d.friendly_name),
    ...haLights.filter((d) => !d.online).map((d) => d.friendly_name),
  ];

  // Compact real room summaries (text & telemetry only — zero decorative photos)
  const roomSummariesByName = new Map(
    (haIntegration?.rooms ?? []).map((rs) => [rs.room, rs]),
  );
  const roomMap = new Map<string, RoomCardSummary>();
  const ensureRoom = (
    rawRoom: string | null | undefined,
    tab: DashboardTab,
  ): RoomCardSummary => {
    const label = rawRoom?.trim() || "Unassigned";
    let entry = roomMap.get(label);
    if (!entry) {
      const rs = roomSummariesByName.get(label);
      entry = {
        room: label,
        temperature:
          rs?.temperature_c !== null && rs?.temperature_c !== undefined
            ? `${rs.temperature_c}°C`
            : null,
        humidity: rs?.humidity_pct ?? null,
        powerKw: rs?.power_kw ?? null,
        total: 0,
        online: 0,
        stateSummary: "",
        deviceNames: [],
        targetTab: tab,
      };
      roomMap.set(label, entry);
    }
    return entry;
  };

  for (const lk of haLocks) {
    const r = ensureRoom(lk.room ?? "Front Door", "security");
    r.total += 1;
    if (lk.online) r.online += 1;
    r.deviceNames.push(lk.friendly_name);
    r.stateSummary = lk.online
      ? `${lk.state.toUpperCase()} · Door ${lk.door_state ?? "unknown"}${lk.battery_pct !== null ? ` · ${lk.battery_pct}% battery` : ""}`
      : "Unavailable";
  }
  for (const cl of haClimates) {
    const r = ensureRoom(cl.room, "environment");
    r.total += 1;
    if (cl.online) r.online += 1;
    r.deviceNames.push(cl.friendly_name);
    if (cl.current_temperature !== null && r.temperature === null) {
      r.temperature = `${cl.current_temperature}${cl.temperature_unit}`;
    }
    r.stateSummary = !cl.online
      ? "Climate unavailable"
      : cl.state === "off"
        ? "Climate off"
        : `${cl.state.toUpperCase()}${cl.target_temperature !== null ? ` → ${cl.target_temperature}${cl.temperature_unit}` : ""}`;
  }
  for (const lt of haLights) {
    const r = ensureRoom(lt.room, "devices");
    r.total += 1;
    if (lt.online) r.online += 1;
    r.deviceNames.push(lt.friendly_name);
    const lNote = lt.online ? `Light ${lt.state}` : "Light unavailable";
    r.stateSummary = r.stateSummary ? `${r.stateSummary} · ${lNote}` : lNote;
  }
  for (const sw of haStandaloneSwitches) {
    const r = ensureRoom(sw.room, "devices");
    r.total += 1;
    if (sw.online) r.online += 1;
    r.deviceNames.push(sw.friendly_name);
    const sNote = sw.online ? `Plug ${sw.state}` : "Plug unavailable";
    r.stateSummary = r.stateSummary ? `${r.stateSummary} · ${sNote}` : sNote;
  }

  const roomOrder = [
    "Front Door",
    "Living Room",
    "Piano Room",
    "Office Room",
    "Hallway",
    "Kitchen",
    "Bedroom",
    "Unassigned",
  ];
  const roomSummaries = Array.from(roomMap.values()).sort((a, b) => {
    const ia = roomOrder.indexOf(a.room);
    const ib = roomOrder.indexOf(b.room);
    if (ia === -1 && ib === -1) return a.room.localeCompare(b.room);
    if (ia === -1) return 1;
    if (ib === -1) return -1;
    return ia - ib;
  });

  const hasHaDevices =
    haLocks.length > 0 ||
    haLights.length > 0 ||
    haStandaloneSwitches.length > 0 ||
    haClimates.length > 0;

  const hasTopBanner = Boolean(
    snapshot?.emergency_active ||
      snapshot?.storage_unavailable ||
      snapshot?.degraded_mode ||
      snapshot?.help_active ||
      snapshot?.help_escalated ||
      activeHaAlerts.length > 0,
  );

  return (
    <div className="hg-stack hg-home-terracotta">
      {/* Priority Safety & Recovery Banners */}
      {snapshot?.emergency_active ? (
        <div className="hg-alert-banner hg-alert-banner-critical" role="alert">
          <div>
            <strong>Emergency Alert Active</strong>
            <div className="hg-small" style={{ color: "inherit", marginTop: "0.2rem" }}>
              {snapshot.alarm_silenced
                ? "Alarm has been silenced locally. Emergency stays active until cleared in Safety."
                : "Routine paused immediately. Please check Safety Center right away."}
            </div>
          </div>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            {!snapshot.alarm_silenced ? (
              <button
                type="button"
                className="hg-btn hg-btn-danger"
                disabled={busy}
                onClick={() => onAckEmergency(snapshot.alert_id ?? "ram-alert")}
              >
                Silence alarm
              </button>
            ) : null}
            <button type="button" className="hg-btn" onClick={() => onNavigate("safety")}>
              Open Safety Center
            </button>
          </div>
        </div>
      ) : snapshot?.storage_unavailable || snapshot?.degraded_mode ? (
        <div className="hg-alert-banner hg-alert-banner-warn" role="alert">
          <div>
            <strong>Storage recovery needed</strong>
            <div className="hg-small" style={{ color: "inherit", marginTop: "0.2rem" }}>
              Encrypted storage is currently paused for safety. New events cannot be saved until recovered.
            </div>
          </div>
          <button type="button" className="hg-btn" onClick={() => onNavigate("safety")}>
            Review recovery
          </button>
        </div>
      ) : snapshot?.help_active || snapshot?.help_escalated ? (
        <div className="hg-alert-banner hg-alert-banner-warn" role="status">
          <div>
            <strong>
              {snapshot.help_escalated
                ? "Help request needs parent attention"
                : "Child asked for help — routine paused"}
            </strong>
            <div className="hg-small" style={{ color: "inherit", marginTop: "0.2rem" }}>
              Prompts are paused until the help check is resolved.
            </div>
          </div>
          <button type="button" className="hg-btn" onClick={() => onNavigate("safety")}>
            View in Safety
          </button>
        </div>
      ) : activeHaAlerts.length > 0 ? (
        <div className="hg-alert-banner hg-alert-banner-warn" role="alert">
          <div>
            <strong>
              {activeHaAlerts[0].friendly_name} — {activeHaAlerts[0].state_label}
            </strong>
            <div className="hg-small" style={{ color: "inherit", marginTop: "0.2rem" }}>
              {activeHaAlerts[0].detail}
            </div>
          </div>
          <button type="button" className="hg-btn" onClick={() => onNavigate("security")}>
            Open Security
          </button>
        </div>
      ) : null}

      {/* Restored Compact Orange Command Hero (Clock + Household Status) */}
      <div className={hasTopBanner ? "hg-clock-solo" : "hg-home-hero"}>
        <ClockPanel />

        {!hasTopBanner ? (
          <section className="hg-card hg-card-soft hg-household-card" aria-label="Household status">
            <div className="hg-card-header" style={{ marginBottom: "0.65rem" }}>
              <div>
                <p className="hg-eyebrow">Household status</p>
                <h2 className="hg-card-title">
                  {stale ? "Last known status (offline)" : "Household calm"}
                </h2>
              </div>
              <span className={`hg-badge ${stale ? "hg-badge-warn" : "hg-badge-ok"}`}>
                {stale ? "Live status unverified" : "All safety checks clear"}
              </span>
            </div>
            <p className="hg-lead">{describeFsmState(snapshot?.fsm_state)}</p>
            <p className="hg-muted" style={{ marginTop: "0.35rem" }}>
              {stale
                ? "Showing cached household state while reconnecting to the local hub."
                : completedCount > 0
                  ? `${completedCount} of ${stepsToShow.length} routine steps completed today.`
                  : "Ready to guide your child gently through today's arrival steps."}
            </p>

            {/* Compact Live Telemetry Strip */}
            <div className="hg-home-telemetry-row">
              {haIntegration ? (
                <span className="hg-home-pill">
                  <strong>{haIntegration.available_device_count}</strong> /{" "}
                  {haIntegration.total_entity_count} entities online
                </span>
              ) : null}
              {haIntegration?.environment ? (
                <span className="hg-home-pill">
                  Power: <strong>{haIntegration.environment.total_power_kw.toFixed(2)} kW</strong>
                </span>
              ) : null}
              {haWeather?.temperature !== null && haWeather?.temperature !== undefined ? (
                <span className="hg-home-pill">
                  Outside: <strong>{haWeather.temperature}°C</strong>
                  {haWeather.state ? ` · ${haWeather.state}` : ""}
                </span>
              ) : null}
            </div>

            <div className="hg-actions" style={{ marginTop: "0.85rem" }}>
              {canConfirmArrival && snapshot?.session_id ? (
                <button
                  type="button"
                  className="hg-btn hg-btn-primary"
                  disabled={busy}
                  onClick={() => onConfirmArrival(snapshot.session_id!)}
                >
                  Confirm arrival as parent
                </button>
              ) : null}
              <button type="button" className="hg-btn" onClick={() => onNavigate("devices")}>
                Manage Devices
              </button>
              <button type="button" className="hg-btn" onClick={() => onNavigate("security")}>
                Security &amp; Entry
              </button>
              <button type="button" className="hg-btn" onClick={() => onNavigate("companion")}>
                AI Companion
              </button>
            </div>
          </section>
        ) : null}
      </div>

      {/* Offline Device Warning (when real HA devices drop offline) */}
      {offlineControlledNames.length > 0 ? (
        <div className="hg-alert-banner hg-alert-banner-warn" role="status">
          <div>
            <strong>Unavailable devices:</strong> {offlineControlledNames.join(", ")}
          </div>
          <button type="button" className="hg-btn" onClick={() => onNavigate("devices")}>
            Inspect Devices
          </button>
        </div>
      ) : null}

      {/* Real-Time Quick Device Controls (actual discovered HA entities only) */}
      {hasHaDevices ? (
        <section className="hg-card" aria-label="Quick device controls">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Quick Controls · Live Home Assistant</p>
              <h2 className="hg-card-title">Devices &amp; frequent actions</h2>
            </div>
            <button type="button" className="hg-btn" onClick={() => onNavigate("devices")}>
              All devices
            </button>
          </div>

          <div className="hg-quick-devices-grid">
            {/* Front Door Lock (monitoring-only safety preserved) */}
            {haLocks.map((lk) => {
              const isLocked = lk.state.toLowerCase() === "locked";
              return (
                <div
                  key={lk.entity_id}
                  className={`hg-device-tile ${!lk.online ? "is-offline" : isLocked ? "is-ok" : "is-warn"}`}
                >
                  <div className="hg-device-tile-top">
                    <div>
                      <div className="hg-device-tile-room">{lk.room || "Front Door"} · Lock</div>
                      <div className="hg-device-tile-name">{lk.friendly_name}</div>
                    </div>
                    <span
                      className={`hg-badge ${
                        !lk.online ? "hg-badge-warn" : isLocked ? "hg-badge-ok" : "hg-badge-warn"
                      }`}
                    >
                      {!lk.online ? "Unavailable" : lk.state.toUpperCase()}
                    </span>
                  </div>
                  <div className="hg-device-tile-meta">
                    Door: {lk.door_state ?? "unknown"}
                    {lk.battery_pct !== null ? ` · Battery ${lk.battery_pct}%` : ""}
                    {lk.monitoring_only || haIntegration?.lock_monitoring_only ? " · Monitoring-only" : ""}
                  </div>
                  <div className="hg-device-tile-actions">
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm"
                      onClick={() => onNavigate("security")}
                    >
                      Open Security
                    </button>
                  </div>
                </div>
              );
            })}

            {/* Lights: direct ON / OFF */}
            {haLights.map((lt) => {
              const isOn = lt.state.toLowerCase() === "on";
              const canToggle = lt.online && lt.allowlisted && Boolean(onControlHaLight);
              return (
                <div
                  key={lt.entity_id}
                  className={`hg-device-tile ${!lt.online ? "is-offline" : isOn ? "is-active" : ""}`}
                >
                  <div className="hg-device-tile-top">
                    <div>
                      <div className="hg-device-tile-room">{lt.room || "Unassigned"} · Light</div>
                      <div className="hg-device-tile-name">{lt.friendly_name}</div>
                    </div>
                    <span
                      className={`hg-badge ${
                        !lt.online ? "hg-badge-warn" : isOn ? "hg-badge-accent" : ""
                      }`}
                    >
                      {!lt.online ? "Unavailable" : isOn ? "ON" : "OFF"}
                    </span>
                  </div>
                  <div className="hg-device-tile-meta">
                    {lt.brightness_pct !== null ? `Brightness ${lt.brightness_pct}%` : "On/Off light"}
                    {!lt.allowlisted ? " · Not yet authorized" : ""}
                  </div>
                  <div className="hg-device-tile-actions">
                    {canToggle ? (
                      <button
                        type="button"
                        className={`hg-btn hg-btn-sm ${isOn ? "" : "hg-btn-primary"}`}
                        disabled={busy}
                        onClick={() =>
                          onControlHaLight?.(lt.entity_id, {
                            action: isOn ? "turn_off" : "turn_on",
                          })
                        }
                      >
                        {isOn ? "Turn OFF" : "Turn ON"}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        onClick={() => onNavigate("devices")}
                      >
                        {lt.allowlisted ? "View status" : "Authorize in Devices"}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}

            {/* Smart Plugs & Switches (deduplicated from AC power switches) */}
            {haStandaloneSwitches.map((sw) => {
              const isOn = sw.state.toLowerCase() === "on";
              const canToggle = sw.online && sw.allowlisted && Boolean(onControlHaSwitch);
              return (
                <div
                  key={sw.entity_id}
                  className={`hg-device-tile ${!sw.online ? "is-offline" : isOn ? "is-active" : ""}`}
                >
                  <div className="hg-device-tile-top">
                    <div>
                      <div className="hg-device-tile-room">
                        {sw.room || "Unassigned"} · {sw.is_meross_candidate ? "Smart Plug" : "Switch"}
                      </div>
                      <div className="hg-device-tile-name">{sw.friendly_name}</div>
                    </div>
                    <span
                      className={`hg-badge ${
                        !sw.online ? "hg-badge-warn" : isOn ? "hg-badge-accent" : ""
                      }`}
                    >
                      {!sw.online ? "Unavailable" : isOn ? "ON" : "OFF"}
                    </span>
                  </div>
                  <div className="hg-device-tile-meta">
                    {sw.power_kw !== null && sw.power_kw !== undefined
                      ? `${sw.power_kw.toFixed(2)} kW live`
                      : "Switch state live"}
                    {!sw.allowlisted ? " · Not yet authorized" : ""}
                  </div>
                  <div className="hg-device-tile-actions">
                    {canToggle ? (
                      <button
                        type="button"
                        className={`hg-btn hg-btn-sm ${isOn ? "" : "hg-btn-primary"}`}
                        disabled={busy}
                        onClick={() =>
                          onControlHaSwitch?.(sw.entity_id, isOn ? "turn_off" : "turn_on")
                        }
                      >
                        {isOn ? "Turn OFF" : "Turn ON"}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        onClick={() => onNavigate("devices")}
                      >
                        {sw.allowlisted ? "View status" : "Authorize in Devices"}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}

            {/* Climate / ACs: Power ON/OFF + quick -/+ temperature */}
            {haClimates.map((cl) => {
              const isOff = cl.state.toLowerCase() === "off";
              const canControl = cl.online && cl.allowlisted && Boolean(onControlHaClimate);
              const step = cl.target_temp_step || 1;
              return (
                <div
                  key={cl.entity_id}
                  className={`hg-device-tile ${!cl.online ? "is-offline" : !isOff ? "is-active" : ""}`}
                >
                  <div className="hg-device-tile-top">
                    <div>
                      <div className="hg-device-tile-room">{cl.room || "Climate"} · AC</div>
                      <div className="hg-device-tile-name">{cl.friendly_name}</div>
                    </div>
                    <span
                      className={`hg-badge ${
                        !cl.online ? "hg-badge-warn" : !isOff ? "hg-badge-accent" : ""
                      }`}
                    >
                      {!cl.online ? "Unavailable" : cl.state.toUpperCase()}
                    </span>
                  </div>
                  <div className="hg-device-tile-meta">
                    {cl.current_temperature !== null
                      ? `Now ${cl.current_temperature}${cl.temperature_unit}`
                      : "Temp unavailable"}
                    {cl.target_temperature !== null
                      ? ` → Set ${cl.target_temperature}${cl.temperature_unit}`
                      : ""}
                    {!cl.allowlisted ? " · Not yet authorized" : ""}
                  </div>
                  <div className="hg-device-tile-actions">
                    {canControl ? (
                      <>
                        <button
                          type="button"
                          className={`hg-btn hg-btn-sm ${!isOff ? "" : "hg-btn-primary"}`}
                          disabled={busy}
                          onClick={() =>
                            onControlHaClimate?.(cl.entity_id, {
                              action: isOff ? "turn_on" : "turn_off",
                            })
                          }
                        >
                          {isOff ? "Turn ON" : "Turn OFF"}
                        </button>
                        {cl.target_temperature !== null && cl.supports_target_temperature !== false ? (
                          <>
                            <button
                              type="button"
                              className="hg-btn hg-btn-sm"
                              aria-label={`Decrease ${cl.friendly_name} temperature`}
                              disabled={busy || cl.target_temperature <= cl.min_temp}
                              onClick={() =>
                                onControlHaClimate?.(cl.entity_id, {
                                  action: "set_temperature",
                                  temperature: Math.max(
                                    cl.min_temp,
                                    (cl.target_temperature ?? 22) - step,
                                  ),
                                })
                              }
                            >
                              −
                            </button>
                            <button
                              type="button"
                              className="hg-btn hg-btn-sm"
                              aria-label={`Increase ${cl.friendly_name} temperature`}
                              disabled={busy || cl.target_temperature >= cl.max_temp}
                              onClick={() =>
                                onControlHaClimate?.(cl.entity_id, {
                                  action: "set_temperature",
                                  temperature: Math.min(
                                    cl.max_temp,
                                    (cl.target_temperature ?? 22) + step,
                                  ),
                                })
                              }
                            >
                              +
                            </button>
                          </>
                        ) : null}
                      </>
                    ) : (
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        onClick={() => onNavigate("environment")}
                      >
                        {cl.allowlisted ? "Open Climate" : "Authorize in Climate"}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </section>
      ) : null}

      {/* Compact Room Summaries (no oversized photos) */}
      {roomSummaries.length > 0 ? (
        <section className="hg-card" aria-label="Room summaries">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Favorites · Spaces &amp; Rooms</p>
              <h2 className="hg-card-title">Room-by-room summary</h2>
            </div>
            <button type="button" className="hg-btn" onClick={() => onNavigate("environment")}>
              Environment
            </button>
          </div>
          <div className="hg-room-grid-compact">
            {roomSummaries.map((rs) => (
              <button
                key={rs.room}
                type="button"
                className="hg-room-card-compact"
                onClick={() => onNavigate(rs.targetTab)}
              >
                <div className="hg-room-card-top">
                  <strong>{rs.room}</strong>
                  <span className={`hg-badge ${rs.online === rs.total ? "hg-badge-ok" : "hg-badge-warn"}`}>
                    {rs.online}/{rs.total} online
                  </span>
                </div>
                <div className="hg-room-card-metrics">
                  {rs.temperature ? <span>{rs.temperature}</span> : null}
                  {rs.humidity !== null ? <span>{rs.humidity}% RH</span> : null}
                  {rs.powerKw !== null ? <span>{rs.powerKw.toFixed(2)} kW</span> : null}
                </div>
                <div className="hg-small">{rs.stateSummary || rs.deviceNames.join(" · ")}</div>
              </button>
            ))}
          </div>
        </section>
      ) : null}

      {/* Core 2x2 Operational Grid (restored original orange HOMEGUARD cards) */}
      <div className="hg-grid-2">
        {/* Arrival Card */}
        <section className="hg-card" aria-label="Home arrival summary">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Arrival</p>
              <h2 className="hg-card-title">{arrivalInfo.headline}</h2>
            </div>
            <span
              className={`hg-badge ${
                arrivalInfo.tone === "ok"
                  ? "hg-badge-ok"
                  : arrivalInfo.tone === "warn"
                    ? "hg-badge-warn"
                    : ""
              }`}
            >
              {arrivalInfo.identityVerifiedLabel}
            </span>
          </div>

          <p className="hg-muted">{arrivalInfo.detail}</p>

          <dl className="hg-kv">
            <dt>Front door</dt>
            <dd>{doorPhysicalLabel}</dd>
            <dt>Latest arrival event</dt>
            <dd>
              {snapshot?.latest_door_event
                ? formatLocalTime(snapshot.latest_door_event.occurred_at_utc)
                : formatLocalTime(snapshot?.started_at_utc)}
            </dd>
          </dl>

          {canConfirmArrival && snapshot?.session_id ? (
            <div className="hg-actions">
              <button
                type="button"
                className="hg-btn hg-btn-primary"
                disabled={busy}
                onClick={() => onConfirmArrival(snapshot.session_id!)}
              >
                Confirm arrival as parent
              </button>
            </div>
          ) : null}
        </section>

        {/* Safety Overview Card */}
        <section
          className={`hg-card ${
            snapshot?.emergency_active
              ? "hg-card-critical"
              : safetyNeedsAttention
                ? "hg-card-attention"
                : ""
          }`}
          aria-label="Safety overview"
        >
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Safety</p>
              <h2 className="hg-card-title">
                {snapshot?.emergency_active
                  ? "Immediate attention needed"
                  : safetyNeedsAttention
                    ? "Parent check recommended"
                    : "Home safety is clear"}
              </h2>
            </div>
            <span
              className={`hg-badge ${
                snapshot?.emergency_active
                  ? "hg-badge-critical"
                  : safetyNeedsAttention
                    ? "hg-badge-warn"
                    : "hg-badge-ok"
              }`}
            >
              {snapshot?.emergency_active
                ? "Emergency"
                : safetyNeedsAttention
                  ? "Attention"
                  : "Normal"}
            </span>
          </div>

          <dl className="hg-kv">
            <dt>Help requests</dt>
            <dd>
              {snapshot?.help_escalated
                ? "Escalated — unresolved help request"
                : snapshot?.help_active
                  ? "Active — child asked for help"
                  : "None active"}
            </dd>
            <dt>Emergency status</dt>
            <dd>
              {snapshot?.emergency_active
                ? snapshot.alarm_silenced
                  ? "Active (alarm silenced locally)"
                  : "Active — alarm sounding"
                : "No active emergency"}
            </dd>
            <dt>Parent action</dt>
            <dd>{safetyNeedsAttention ? "Review in Safety Center" : "No action required"}</dd>
          </dl>

          <div className="hg-actions">
            <button type="button" className="hg-btn" onClick={() => onNavigate("safety")}>
              Open Safety Center
            </button>
          </div>
        </section>

        {/* Routine Overview Card */}
        <section className="hg-card" aria-label="Daily routine overview">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Daily Routine</p>
              <h2 className="hg-card-title">
                {completedCount} of {stepsToShow.length} steps completed
              </h2>
            </div>
            <button type="button" className="hg-btn" onClick={() => onNavigate("automations")}>
              Manage routine
            </button>
          </div>

          <div
            className="hg-progress-track"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={stepsToShow.length}
            aria-valuenow={completedCount}
          >
            <div className="hg-progress-fill" style={{ width: `${progressPct}%` }} />
          </div>

          <div className="hg-task-stack">
            {stepsToShow.map((step) => {
              const prov = describeVerificationProvenance(step);
              const isCurrent = snapshot?.current_step_id === step.step_id;
              const badgeClass =
                prov.tone === "sensor" || prov.tone === "parent"
                  ? "hg-badge hg-badge-ok"
                  : prov.tone === "child" || prov.tone === "timer" || prov.tone === "unverified"
                    ? "hg-badge hg-badge-warn"
                    : isCurrent
                      ? "hg-badge hg-badge-accent"
                      : "hg-badge";
              const cardClass =
                prov.tone === "sensor" || prov.tone === "parent"
                  ? "hg-task-card hg-task-card-completed"
                  : prov.tone === "child" || prov.tone === "timer"
                    ? "hg-task-card hg-task-card-child"
                    : isCurrent
                      ? "hg-task-card hg-task-card-active"
                      : "hg-task-card";
              return (
                <div key={step.step_id} className={cardClass}>
                  <div className="hg-task-top">
                    <span className="hg-task-title">
                      {step.step_order}. {step.title}
                    </span>
                    <span className={badgeClass}>{prov.label}</span>
                  </div>
                  <div className="hg-small">{prov.description}</div>
                </div>
              );
            })}
          </div>
        </section>

        {/* Device Health & Privacy Card */}
        <section className="hg-card" aria-label="Household device health">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Home Security · Maintenance · Privacy</p>
              <h2 className="hg-card-title">Local privacy &amp; sensors</h2>
            </div>
            <button type="button" className="hg-btn hg-btn-ghost" onClick={() => onNavigate("settings")}>
              Privacy
            </button>
          </div>

          <div className="hg-health-list">
            <div className="hg-health-row">
              <div>
                <strong>
                  {doorDevice ? doorDevice.device_name : `Door sensor${isSimulatedDoor ? " (Simulated)" : ""}`}
                </strong>
                <div className="hg-small">
                  {doorDevice && doorDeviceInfo
                    ? `${doorDeviceInfo.connectionLabel} · Lock: ${doorDeviceInfo.lockStateLabel} · ${doorDeviceInfo.sourceLabel}${doorDevice.monitoring_only ? " · Monitoring-only" : ""}${doorDevice.battery_level !== null ? ` · Battery ${doorDevice.battery_level}%` : ""}`
                    : doorSummary}
                </div>
              </div>
              <span className={doorBadge.className}>{doorBadge.label}</span>
            </div>

            <div className="hg-health-row">
              <div>
                <strong>Local encrypted storage</strong>
                <div className="hg-small">
                  {snapshot?.storage_unavailable
                    ? "Storage unavailable — events not saved"
                    : "Encrypted SQLCipher healthy"}
                </div>
              </div>
              <span
                className={`hg-badge ${
                  snapshot?.storage_unavailable ? "hg-badge-warn" : "hg-badge-ok"
                }`}
              >
                {snapshot?.storage_unavailable ? "Attention" : "Healthy"}
              </span>
            </div>

            <div className="hg-health-row">
              <div>
                <strong>Microphone privacy</strong>
                <div className="hg-small">{micInfo.label}</div>
              </div>
              <span className="hg-badge">0s disk retention</span>
            </div>
          </div>

          <details className="hg-details">
            <summary>Technical details</summary>
            <dl className="hg-kv">
              <dt>Adapter status</dt>
              <dd>{snapshot?.door_adapter_health ?? door?.health_state ?? "unknown"}</dd>
              <dt>Database check</dt>
              <dd>{readiness?.checks.database ?? (snapshot?.storage_unavailable ? "degraded" : "ok")}</dd>
              <dt>Microphone state</dt>
              <dd>{snapshot?.mic_state ?? "CAPTURE_INACTIVE"}</dd>
              <dt>Recovery gate</dt>
              <dd>{snapshot?.recovery_gate_state ?? "NORMAL_OPERATION"}</dd>
            </dl>
          </details>
        </section>
      </div>

      {/* Contextual Intelligence Card (when present) */}
      {intelligenceContext ? (
        <section className="hg-card" aria-label="Contextual household intelligence">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Contextual Intelligence</p>
              <h2 className="hg-card-title">{intelligenceContext.correlation.summary}</h2>
            </div>
            <span
              className={
                intelligenceContext.open_exceptions.length > 0
                  ? "hg-badge hg-badge-warn"
                  : "hg-badge hg-badge-ok"
              }
            >
              {intelligenceContext.open_exceptions.length} open exception
              {intelligenceContext.open_exceptions.length === 1 ? "" : "s"}
            </span>
          </div>
          <p className="hg-muted">{intelligenceContext.correlation.explanation}</p>

          {intelligenceContext.correlation.conflicts.length > 0 ? (
            <div className="hg-health-list" style={{ marginTop: "0.85rem" }}>
              {intelligenceContext.correlation.conflicts.map((conflict) => (
                <div key={conflict.code} className="hg-health-row">
                  <div>
                    <strong>{conflict.summary}</strong>
                    <div className="hg-small">{conflict.explanation}</div>
                  </div>
                  <span
                    className={
                      conflict.severity === "CRITICAL" || conflict.severity === "HIGH"
                        ? "hg-badge hg-badge-critical"
                        : "hg-badge hg-badge-warn"
                    }
                  >
                    {conflict.severity}
                  </span>
                </div>
              ))}
            </div>
          ) : null}

          {intelligenceContext.recent_actions.some((a) => a.status === "PENDING_APPROVAL") ? (
            <div className="hg-health-list" style={{ marginTop: "0.85rem" }}>
              {intelligenceContext.recent_actions
                .filter((a) => a.status === "PENDING_APPROVAL")
                .map((action) => (
                  <div key={action.id} className="hg-health-row">
                    <div>
                      <strong>{action.action_type}</strong>
                      <div className="hg-small">
                        Trigger: {action.trigger_condition} · Policy: {action.authorization_policy}
                      </div>
                    </div>
                    {onDecideAction ? (
                      <div style={{ display: "flex", gap: "0.45rem" }}>
                        <button
                          type="button"
                          className="hg-btn hg-btn-ok hg-btn-sm"
                          disabled={busy}
                          onClick={() => onDecideAction(action.id, "APPROVE")}
                        >
                          Approve
                        </button>
                        <button
                          type="button"
                          className="hg-btn hg-btn-sm"
                          disabled={busy}
                          onClick={() => onDecideAction(action.id, "REJECT")}
                        >
                          Dismiss
                        </button>
                      </div>
                    ) : null}
                  </div>
                ))}
            </div>
          ) : null}

          {intelligenceContext.open_exceptions.length > 0 ? (
            <div className="hg-health-list" style={{ marginTop: "0.85rem" }}>
              {intelligenceContext.open_exceptions.slice(0, 4).map((ex) => (
                <div key={ex.id} className="hg-health-row">
                  <div>
                    <strong>
                      [{ex.category}] {ex.code}
                    </strong>
                    <div className="hg-small">{ex.reason}</div>
                  </div>
                  {onDecideException ? (
                    <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
                      {ex.status === "OPEN" ? (
                        <button
                          type="button"
                          className="hg-btn hg-btn-sm"
                          disabled={busy}
                          onClick={() => onDecideException(ex.id, "ACKNOWLEDGED")}
                        >
                          Acknowledge
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm hg-btn-ghost"
                        disabled={busy}
                        onClick={() => onDecideException(ex.id, "RESOLVED")}
                      >
                        Resolve
                      </button>
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          ) : null}
        </section>
      ) : null}

      {/* Household Pulse & Local-First Gateway */}
      {householdOverview || gatewayStatus ? (
        <div className="hg-grid-2">
          <section className="hg-card" aria-label="Household coordinator highlights">
            <div className="hg-card-header">
              <div>
                <p className="hg-eyebrow">Household Pulse</p>
                <h2 className="hg-card-title">
                  {householdOverview?.household.name ?? "Primary Household"} highlights
                </h2>
              </div>
              <button
                type="button"
                className="hg-btn hg-btn-ghost"
                onClick={() => onNavigate("automations")}
              >
                Life Planner
              </button>
            </div>
            <dl className="hg-kv">
              <dt>{briefing?.headline ?? "Proactive briefing"}</dt>
              <dd>{briefing?.summary ?? "Evaluating household schedules & inventory"}</dd>
              <dt>Pending chores</dt>
              <dd>
                {(householdOverview?.chores ?? []).filter((c) => c.status === "PENDING").length}
              </dd>
              <dt>Low-stock alerts</dt>
              <dd>
                {(householdOverview?.resources ?? []).filter((r) => r.low_stock).length}
              </dd>
              <dt>Upcoming dates</dt>
              <dd>
                {(householdOverview?.important_dates ?? [])
                  .slice(0, 2)
                  .map((d) => `${d.title} (${d.date_mm_dd})`)
                  .join(" · ") || "None scheduled"}
              </dd>
              <dt>Announcements</dt>
              <dd>
                {householdOverview?.announcements[0]?.title ?? "No active announcements"}
              </dd>
            </dl>
          </section>

          <section className="hg-card" aria-label="Integration gateway status">
            <div className="hg-card-header">
              <div>
                <p className="hg-eyebrow">Local-First Gateway</p>
                <h2 className="hg-card-title">Connected services &amp; offline mode</h2>
              </div>
              <button
                type="button"
                className="hg-btn hg-btn-ghost"
                onClick={() => onNavigate("settings")}
              >
                Integrations
              </button>
            </div>
            <dl className="hg-kv">
              <dt>Connectivity policy</dt>
              <dd>
                {gatewayStatus?.offline_mode
                  ? "Strict Offline Mode (external egress paused)"
                  : "Local-first with allowlisted Gmail gateway"}
              </dd>
              <dt>Local AI (Ollama)</dt>
              <dd>{gatewayStatus?.local_ai.detail ?? "Deterministic offline companion ready"}</dd>
              <dt>Home Assistant</dt>
              <dd>{gatewayStatus?.home_assistant.mode ?? "SIMULATOR_FALLBACK"}</dd>
              <dt>Gmail sync</dt>
              <dd>{gatewayStatus?.gmail_status ?? "DISCONNECTED"}</dd>
            </dl>
          </section>
        </div>
      ) : null}
    </div>
  );
}
