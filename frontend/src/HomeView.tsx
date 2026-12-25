import { useRef, useState } from "react";
import { ClockPanel } from "./ClockPanel.tsx";
import {
  describeArrivalStatus,
  describeDoorDeviceTelemetry,
  describeDoorHealth,
  describeFsmState,
  describeMicState,
  describeVerificationProvenance,
} from "./formatters.ts";
import { getRoomImage, HERO_SANCTUARY_IMAGE } from "./roomImagery.ts";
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
  onDecideAction?: (actionId: string, decision: "APPROVE" | "REJECT") => void;
  onDecideException?: (
    exceptionId: string,
    decision: "ACKNOWLEDGED" | "RESOLVED" | "DISMISSED",
  ) => void;
  onNavigate: (tab: DashboardTab) => void;
}

interface EditorialRoomShowcase {
  room: string;
  image: string;
  eyebrow: string;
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
  onDecideAction,
  onDecideException,
  onNavigate,
}: HomeViewProps) {
  const carouselRef = useRef<HTMLDivElement | null>(null);
  const [selectedRoomDrawer, setSelectedRoomDrawer] = useState<string | null>(null);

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
        className: isSimulatedDoor ? "hg-badge hg-badge-warn" : "hg-badge-ok hg-badge",
        label: isSimulatedDoor ? "Simulated" : "Ready",
      };
    }
    if (readiness?.checks.door_adapter === "unavailable") {
      return { className: "hg-badge hg-badge-warn", label: "Unavailable" };
    }
    if (isSimulatedDoor) {
      return { className: "hg-badge hg-badge-warn", label: "Simulated" };
    }
    return { className: "hg-badge", label: "Unknown" };
  })();

  const doorPhysicalLabel =
    (doorDevice?.door_state ?? door?.door_state) === "OPEN"
      ? "Open"
      : (doorDevice?.door_state ?? door?.door_state) === "CLOSED"
        ? "Closed"
        : snapshot?.latest_door_event?.event_type === "DOOR_OPENED"
          ? "Recently opened"
          : "Unknown";

  // Real discovered HA device projections (ZERO mock/camera/RoboVac devices)
  const haLocks = haIntegration?.locks ?? [];
  const haClimates = haIntegration?.climates ?? [];
  const haSwitches = haIntegration?.switches ?? [];
  const haLights = haIntegration?.lights ?? [];
  const haWeather = haIntegration?.weather ?? null;
  const primaryLock = haLocks[0] ?? null;
  const activeHaAlerts = (haIntegration?.safety_alerts ?? []).filter(
    (a) => a.status === "ACTIVE",
  );
  const offlineControlledNames = [
    ...haLocks.filter((d) => !d.online).map((d) => d.friendly_name),
    ...haClimates.filter((d) => !d.online).map((d) => d.friendly_name),
    ...haSwitches.filter((d) => !d.online).map((d) => d.friendly_name),
    ...haLights.filter((d) => !d.online).map((d) => d.friendly_name),
  ];

  // Build real room showcases strictly from discovered HA entities
  const roomSummariesByName = new Map(
    (haIntegration?.rooms ?? []).map((rs) => [rs.room, rs]),
  );
  const roomMap = new Map<string, EditorialRoomShowcase>();
  const ensureRoom = (rawRoom: string | null | undefined, tab: DashboardTab): EditorialRoomShowcase => {
    const label = rawRoom?.trim() || "Unassigned";
    let entry = roomMap.get(label);
    if (!entry) {
      const rs = roomSummariesByName.get(label);
      entry = {
        room: label,
        image: getRoomImage(label),
        eyebrow: label === "Front Door" ? "Entry & Security" : "Sanctuary Space",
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
        ? "Climate standby"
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
  for (const sw of haSwitches) {
    const r = ensureRoom(sw.room, "devices");
    r.total += 1;
    if (sw.online) r.online += 1;
    r.deviceNames.push(sw.friendly_name);
  }

  const roomOrder = ["Front Door", "Living Room", "Piano Room", "Office Room", "Hallway", "Kitchen", "Bedroom", "Unassigned"];
  const roomShowcases = Array.from(roomMap.values()).sort((a, b) => {
    const ia = roomOrder.indexOf(a.room);
    const ib = roomOrder.indexOf(b.room);
    if (ia === -1 && ib === -1) return a.room.localeCompare(b.room);
    if (ia === -1) return 1;
    if (ib === -1) return -1;
    return ia - ib;
  });

  // Showcase carousel slides: always leads with The Intelligent Sanctuary hero + real rooms (or architectural spaces preview if HA not connected)
  const carouselSlides =
    roomShowcases.length > 0
      ? roomShowcases.map((rs) => ({
          id: rs.room,
          title: rs.room,
          subtitle: `${rs.temperature ? `${rs.temperature} · ` : ""}${rs.stateSummary || `${rs.online}/${rs.total} online`}`,
          image: rs.image,
          onSelect: () => setSelectedRoomDrawer(rs.room),
        }))
      : [
          {
            id: "sanctuary",
            title: "Living Sanctuary",
            subtitle: stale ? "Offline — awaiting hub" : "Household calm · Privacy active",
            image: HERO_SANCTUARY_IMAGE,
            onSelect: () => onNavigate("devices"),
          },
          {
            id: "entry",
            title: "Front Door",
            subtitle: `Door ${doorPhysicalLabel} · Arrival monitoring`,
            image: getRoomImage("Front Door"),
            onSelect: () => onNavigate("security"),
          },
          {
            id: "piano",
            title: "Piano Room",
            subtitle: "Connect Home Assistant to view live climate",
            image: getRoomImage("Piano Room"),
            onSelect: () => onNavigate("environment"),
          },
          {
            id: "office",
            title: "Office Room",
            subtitle: "Connect Home Assistant to view live devices",
            image: getRoomImage("Office Room"),
            onSelect: () => onNavigate("devices"),
          },
        ];

  const scrollCarousel = (direction: -1 | 1) => {
    carouselRef.current?.scrollBy({ left: direction * 680, behavior: "smooth" });
  };

  const activeLightsCount = haLights.filter((l) => l.online && l.state === "on").length;
  const activeClimates = haClimates.filter((c) => c.online && c.state !== "off");
  const avgTemp = (() => {
    const temps = haClimates
      .map((c) => c.current_temperature)
      .filter((t): t is number => t !== null);
    if (temps.length === 0) return null;
    return `${Math.round((temps.reduce((a, b) => a + b, 0) / temps.length) * 10) / 10}°C`;
  })();
  const drawerRoom = selectedRoomDrawer
    ? roomShowcases.find((r) => r.room === selectedRoomDrawer) ?? null
    : null;

  const statusHeadline = snapshot?.emergency_active
    ? "Emergency active."
    : stale
      ? "Hub reconnecting."
      : safetyNeedsAttention
        ? "Attention requested."
        : "thinks ahead.";

  const statusLead = snapshot?.emergency_active
    ? "Immediate parent attention required in Safety Center."
    : stale
      ? "Showing last known household state while reconnecting locally."
      : `${describeFsmState(snapshot?.fsm_state)}${primaryLock ? ` · ${primaryLock.friendly_name} is ${primaryLock.online ? primaryLock.state : "unavailable"}` : ""}${avgTemp ? ` · ${avgTemp} average` : ""}`;

  const editorialIndexRows: Array<{
    num: string;
    title: string;
    reading: string;
    description: string;
    tab: DashboardTab;
    tone?: "alert" | "ok" | "normal";
  }> = [
    {
      num: "01",
      title: "Security & Entry",
      reading: primaryLock
        ? primaryLock.online
          ? primaryLock.state.toUpperCase()
          : "OFFLINE"
        : doorPhysicalLabel.toUpperCase(),
      description: primaryLock
        ? `${primaryLock.friendly_name} · Door ${primaryLock.door_state ?? "unknown"}${primaryLock.battery_pct !== null ? ` · ${primaryLock.battery_pct}% battery` : ""}${primaryLock.monitoring_only ? " · Monitoring-only" : ""} · ${arrivalInfo.identityVerifiedLabel}.`
        : `${arrivalInfo.headline} · ${arrivalInfo.identityVerifiedLabel}. Parent-verified entry and smart-door monitoring.`,
      tab: "security",
      tone:
        activeHaAlerts.length > 0 || snapshot?.emergency_active
          ? "alert"
          : primaryLock?.online && primaryLock.state === "locked"
            ? "ok"
            : "normal",
    },
    {
      num: "02",
      title: "Climate & Atmosphere",
      reading: avgTemp ?? (haClimates.length > 0 ? "STANDBY" : "—"),
      description:
        haClimates.length > 0
          ? `${activeClimates.length} of ${haClimates.length} AC units active across ${haClimates.map((c) => c.room ?? c.friendly_name).join(", ")}.`
          : "No Home Assistant climate units synced yet.",
      tab: "environment",
    },
    {
      num: "03",
      title: "Lighting & Energy",
      reading:
        haIntegration?.environment
          ? `${haIntegration.environment.total_power_kw.toFixed(2)} kW`
          : haLights.length > 0
            ? `${activeLightsCount} ON`
            : "—",
      description:
        haLights.length > 0 || haSwitches.length > 0
          ? `${activeLightsCount}/${haLights.length} light${haLights.length === 1 ? "" : "s"} illuminated · ${haSwitches.filter((s) => s.online).length}/${haSwitches.length} switches reachable${offlineControlledNames.length > 0 ? ` · ${offlineControlledNames.length} unavailable` : ""}.`
          : "Connect Home Assistant in Settings to monitor lights and smart plugs.",
      tab: "devices",
    },
    {
      num: "04",
      title: "Your Day & Routine",
      reading: `${completedCount} / ${stepsToShow.length}`,
      description:
        completedCount === stepsToShow.length && stepsToShow.length > 0
          ? "All arrival and household routine steps completed today."
          : `${progressPct}% complete. Next: ${stepsToShow.find((s) => s.verification_status === null)?.title ?? "Open routine planner"}.`,
      tab: "automations",
      tone: completedCount === stepsToShow.length && stepsToShow.length > 0 ? "ok" : "normal",
    },
    {
      num: "05",
      title: "AI Companion & Briefings",
      reading: gatewayStatus?.local_ai.available ? "LOCAL AI" : "READY",
      description:
        briefing?.headline ??
        gatewayStatus?.local_ai.detail ??
        "Deterministic local companion ready to coordinate routines, reminders, and home context.",
      tab: "companion",
    },
  ];

  return (
    <div className="hg-ed-overview">
      {/* Urgent Safety Banners (only when active) */}
      {snapshot?.emergency_active ? (
        <div className="hg-ed-urgent-band hg-ed-urgent-critical" role="alert">
          <div className="hg-ed-urgent-inner">
            <div>
              <strong>Emergency Alert Active</strong>
              <p>
                {snapshot.alarm_silenced
                  ? "Alarm silenced locally. Emergency remains active until cleared in Safety."
                  : "Routine paused immediately. Please open Safety right away."}
              </p>
            </div>
            <div style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap" }}>
              {!snapshot.alarm_silenced ? (
                <button
                  type="button"
                  className="hg-ed-btn-primary"
                  disabled={busy}
                  onClick={() => onAckEmergency(snapshot.alert_id ?? "ram-alert")}
                >
                  Silence alarm
                </button>
              ) : null}
              <button type="button" className="hg-ed-btn-outline-light" onClick={() => onNavigate("safety")}>
                Open Safety Center
              </button>
            </div>
          </div>
        </div>
      ) : snapshot?.storage_unavailable || snapshot?.degraded_mode ? (
        <div className="hg-ed-urgent-band" role="alert">
          <div className="hg-ed-urgent-inner">
            <div>
              <strong>Storage recovery needed</strong>
              <p>Encrypted storage is paused for safety. New events cannot be saved until recovered.</p>
            </div>
            <button type="button" className="hg-ed-btn-outline-light" onClick={() => onNavigate("safety")}>
              Review recovery
            </button>
          </div>
        </div>
      ) : snapshot?.help_active || snapshot?.help_escalated ? (
        <div className="hg-ed-urgent-band" role="status">
          <div className="hg-ed-urgent-inner">
            <div>
              <strong>
                {snapshot.help_escalated
                  ? "Help request needs parent attention"
                  : "Child asked for help — routine paused"}
              </strong>
              <p>Prompts are paused until the help check is resolved.</p>
            </div>
            <button type="button" className="hg-ed-btn-outline-light" onClick={() => onNavigate("safety")}>
              View in Safety
            </button>
          </div>
        </div>
      ) : null}

      {/* BAND 1: PURE TYPOGRAPHIC HERO (WARM IVORY CANVAS) */}
      <section className="hg-ed-hero-band" aria-label="Household overview hero">
        <div className="hg-ed-container">
          <div className="hg-ed-hero-top">
            <div>
              <div className="hg-ed-eyebrow-dark">
                {stale
                  ? "Last known status (offline) · Live status unverified"
                  : safetyNeedsAttention
                    ? "Household status · Attention"
                    : "Household status · Household calm"}
              </div>
              <h1 className="hg-ed-hero-title">
                A home that{" "}
                <span
                  className={
                    snapshot?.emergency_active
                      ? "hg-ed-hero-crimson"
                      : "hg-ed-hero-muted"
                  }
                >
                  {statusHeadline}
                </span>
              </h1>
              <p className="hg-ed-hero-lead">{statusLead}</p>
              <div className="hg-ed-hero-links">
                <button
                  type="button"
                  className="hg-ed-text-link-dark"
                  onClick={() => onNavigate("devices")}
                >
                  Manage Devices →
                </button>
                <button
                  type="button"
                  className="hg-ed-text-link-dark"
                  onClick={() => onNavigate("security")}
                >
                  Security &amp; Entry →
                </button>
                {canConfirmArrival && snapshot?.session_id ? (
                  <button
                    type="button"
                    className="hg-ed-btn-primary"
                    disabled={busy}
                    onClick={() => onConfirmArrival(snapshot.session_id!)}
                  >
                    Confirm arrival as parent
                  </button>
                ) : null}
              </div>
            </div>

            <div className="hg-ed-hero-clock">
              <ClockPanel />
              {haWeather ? (
                <div className="hg-ed-hero-weather">
                  <span>{haWeather.state}</span>
                  <strong>
                    {haWeather.temperature !== null
                      ? `${haWeather.temperature}${haWeather.temperature_unit}`
                      : "—"}
                  </strong>
                  {haWeather.humidity_pct !== null ? (
                    <span>{haWeather.humidity_pct}% RH</span>
                  ) : null}
                </div>
              ) : null}
            </div>
          </div>
        </div>

        {/* BAND 2: FULL-BLEED 3:2 ARCHITECTURAL SHOWCASE CAROUSEL */}
        <div className="hg-ed-carousel-wrap" aria-label="Spaces and rooms showcase">
          <div className="hg-ed-carousel-track" ref={carouselRef}>
            {carouselSlides.map((slide, idx) => (
              <button
                key={slide.id}
                type="button"
                className="hg-ed-carousel-slide"
                onClick={slide.onSelect}
              >
                <img
                  src={slide.image}
                  alt={slide.title}
                  loading={idx === 0 ? "eager" : "lazy"}
                  className="hg-ed-carousel-img"
                />
                <div className="hg-ed-carousel-scrim" />
                <div className="hg-ed-carousel-caption">
                  <span className="hg-ed-carousel-title">{slide.title}</span>
                  <span className="hg-ed-carousel-sub">{slide.subtitle}</span>
                </div>
              </button>
            ))}
          </div>
          <div className="hg-ed-container hg-ed-carousel-controls">
            <span className="hg-ed-mono-label">Spaces &amp; Rooms · Live architectural view</span>
            <div className="hg-ed-arrow-pair">
              <button
                type="button"
                className="hg-ed-circle-btn"
                aria-label="Previous room"
                onClick={() => scrollCarousel(-1)}
              >
                ←
              </button>
              <button
                type="button"
                className="hg-ed-circle-btn"
                aria-label="Next room"
                onClick={() => scrollCarousel(1)}
              >
                →
              </button>
            </div>
          </div>
        </div>
      </section>

      {/* BAND 3: DARK OBSIDIAN HAIRLINE EDITORIAL INDEX ("YOUR HOME, RIGHT NOW") */}
      <section className="hg-ed-dark-band" aria-label="Your home, right now">
        <div className="hg-ed-container">
          <div className="hg-ed-band-intro">
            <div className="hg-ed-eyebrow">Your home, right now</div>
            <p className="hg-ed-statement">
              Every signal in your household distilled into calm, verifiable state.
              {haIntegration
                ? ` ${haIntegration.available_device_count} of ${haIntegration.total_entity_count} entities online.`
                : " Connect Home Assistant to populate live room telemetry."}
            </p>
          </div>

          <div className="hg-ed-index-list">
            {editorialIndexRows.map((row) => (
              <button
                key={row.num}
                type="button"
                className="hg-ed-index-row"
                onClick={() => onNavigate(row.tab)}
              >
                <div className="hg-ed-index-left">
                  <span className="hg-ed-index-num">{row.num}</span>
                  <div>
                    <div className="hg-ed-index-title">{row.title}</div>
                    <div
                      className={`hg-ed-index-reading ${
                        row.tone === "alert"
                          ? "is-alert"
                          : row.tone === "ok"
                            ? "is-ok"
                            : ""
                      }`}
                    >
                      {row.reading}
                    </div>
                  </div>
                </div>
                <p className="hg-ed-index-desc">{row.description}</p>
                <span className="hg-ed-index-arrow" aria-hidden="true">→</span>
              </button>
            ))}
          </div>

          {offlineControlledNames.length > 0 ? (
            <div className="hg-ed-notice hg-ed-notice-amber" style={{ marginTop: "2rem" }}>
              <strong>Unavailable devices:</strong> {offlineControlledNames.join(", ")}. Check
              power and Wi-Fi connectivity — controls restore automatically on reconnection.
            </div>
          ) : null}

          {/* BAND 4: ASYMMETRIC ARCHITECTURAL ROOM SHOWCASES */}
          {roomShowcases.length > 0 ? (
            <div className="hg-ed-rooms-section" aria-label="Favorites and rooms">
              <div className="hg-ed-band-intro" style={{ marginBottom: "2.5rem" }}>
                <div className="hg-ed-eyebrow">Favorites · Spaces &amp; Rooms</div>
                <h2 className="hg-ed-section-title">Architectural spaces</h2>
              </div>

              <div className="hg-ed-room-showcases">
                {roomShowcases.map((rs, idx) => (
                  <article
                    key={rs.room}
                    className={`hg-ed-room-spread ${idx % 2 === 1 ? "is-reversed" : ""}`}
                  >
                    <button
                      type="button"
                      className="hg-ed-room-media"
                      onClick={() => setSelectedRoomDrawer(rs.room)}
                    >
                      <img src={rs.image} alt={rs.room} loading="lazy" className="hg-ed-room-img" />
                    </button>
                    <div className="hg-ed-room-meta">
                      <span className="hg-ed-eyebrow">{rs.eyebrow}</span>
                      <h3 className="hg-ed-room-title">{rs.room}</h3>
                      <div className="hg-ed-room-metrics">
                        {rs.temperature ? (
                          <div>
                            <span className="hg-ed-metric-val">{rs.temperature}</span>
                            <span className="hg-ed-metric-lbl">Temperature</span>
                          </div>
                        ) : null}
                        {rs.humidity !== null ? (
                          <div>
                            <span className="hg-ed-metric-val">{rs.humidity}%</span>
                            <span className="hg-ed-metric-lbl">Humidity</span>
                          </div>
                        ) : null}
                        {rs.powerKw !== null ? (
                          <div>
                            <span className="hg-ed-metric-val">{rs.powerKw.toFixed(2)} kW</span>
                            <span className="hg-ed-metric-lbl">Power</span>
                          </div>
                        ) : null}
                        <div>
                          <span className="hg-ed-metric-val">
                            {rs.online}/{rs.total}
                          </span>
                          <span className="hg-ed-metric-lbl">Online</span>
                        </div>
                      </div>
                      <p className="hg-ed-muted-copy">
                        {rs.stateSummary || "Live Home Assistant space."}
                        {rs.deviceNames.length > 0
                          ? ` · ${rs.deviceNames.join(", ")}`
                          : ""}
                      </p>
                      <div className="hg-ed-inline-links">
                        <button
                          type="button"
                          className="hg-ed-text-link"
                          onClick={() => onNavigate(rs.targetTab)}
                        >
                          Control {rs.room} →
                        </button>
                        <button
                          type="button"
                          className="hg-ed-text-link"
                          onClick={() => setSelectedRoomDrawer(rs.room)}
                        >
                          Inspect room
                        </button>
                      </div>
                    </div>
                  </article>
                ))}
              </div>
            </div>
          ) : null}

          {/* BAND 5: ARRIVAL, DAILY ROUTINE, PRIVACY & MAINTENANCE */}
          <div className="hg-ed-detail-columns">
            <div className="hg-ed-detail-col">
              <div className="hg-ed-eyebrow">
                Daily Routine · {completedCount} of {stepsToShow.length} steps completed
              </div>
              <h3 className="hg-ed-sub-title">Arrival &amp; household rhythm</h3>
              <div
                className="hg-progress-track"
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={stepsToShow.length}
                aria-valuenow={completedCount}
                style={{ margin: "1rem 0 1.25rem" }}
              >
                <div className="hg-progress-fill" style={{ width: `${progressPct}%` }} />
              </div>
              <div className="hg-ed-hairline-list">
                {stepsToShow.map((step) => {
                  const prov = describeVerificationProvenance(step);
                  return (
                    <div key={step.step_id} className="hg-ed-hairline-item">
                      <div>
                        <span className="hg-ed-item-title">
                          {step.step_order}. {step.title}
                        </span>
                        <div className="hg-small">{prov.description}</div>
                      </div>
                      <span
                        className={`hg-badge ${
                          prov.tone === "sensor" || prov.tone === "parent"
                            ? "hg-badge-ok"
                            : prov.tone === "child" || prov.tone === "timer" || prov.tone === "unverified"
                              ? "hg-badge-warn"
                              : ""
                        }`}
                      >
                        {prov.label}
                      </span>
                    </div>
                  );
                })}
              </div>
              <div className="hg-ed-inline-links" style={{ marginTop: "1.25rem" }}>
                <button type="button" className="hg-ed-text-link" onClick={() => onNavigate("automations")}>
                  Manage routine →
                </button>
              </div>
            </div>

            <div className="hg-ed-detail-col">
              <div className="hg-ed-eyebrow">Home Security · Maintenance · Privacy</div>
              <h3 className="hg-ed-sub-title">Trust, verification &amp; local sensors</h3>
              <div className="hg-ed-hairline-list" style={{ marginTop: "1rem" }}>
                <div className="hg-ed-hairline-item">
                  <div>
                    <span className="hg-ed-item-title">
                      {doorDevice ? doorDevice.device_name : `Door sensor${isSimulatedDoor ? " (Simulated)" : ""}`}
                    </span>
                    <div className="hg-small">
                      {doorDevice && doorDeviceInfo
                        ? `${doorDeviceInfo.connectionLabel} · Lock: ${doorDeviceInfo.lockStateLabel} · ${doorDeviceInfo.sourceLabel}${doorDevice.monitoring_only ? " · Monitoring-only" : ""}${doorDevice.battery_level !== null ? ` · Battery ${doorDevice.battery_level}%` : ""}`
                        : doorSummary}
                    </div>
                  </div>
                  <span className={doorBadge.className}>{doorBadge.label}</span>
                </div>
                <div className="hg-ed-hairline-item">
                  <div>
                    <span className="hg-ed-item-title">Local encrypted storage</span>
                    <div className="hg-small">
                      {snapshot?.storage_unavailable
                        ? "Storage unavailable — events not saved"
                        : "Encrypted SQLCipher healthy"}
                    </div>
                  </div>
                  <span className={`hg-badge ${snapshot?.storage_unavailable ? "hg-badge-warn" : "hg-badge-ok"}`}>
                    {snapshot?.storage_unavailable ? "Attention" : "Healthy"}
                  </span>
                </div>
                <div className="hg-ed-hairline-item">
                  <div>
                    <span className="hg-ed-item-title">Microphone privacy</span>
                    <div className="hg-small">{micInfo.label}</div>
                  </div>
                  <span className="hg-badge">0s disk retention</span>
                </div>
                <div className="hg-ed-hairline-item">
                  <div>
                    <span className="hg-ed-item-title">Maintenance &amp; availability</span>
                    <div className="hg-small">
                      {offlineControlledNames.length > 0
                        ? `Unavailable: ${offlineControlledNames.join(", ")}`
                        : "All controllable devices reachable."}
                    </div>
                  </div>
                  <span className={`hg-badge ${offlineControlledNames.length > 0 ? "hg-badge-warn" : "hg-badge-ok"}`}>
                    {offlineControlledNames.length > 0 ? `${offlineControlledNames.length} offline` : "Healthy"}
                  </span>
                </div>
              </div>
              <div className="hg-ed-inline-links" style={{ marginTop: "1.25rem" }}>
                <button type="button" className="hg-ed-text-link" onClick={() => onNavigate("safety")}>
                  Open Safety Center →
                </button>
                <button type="button" className="hg-ed-text-link" onClick={() => onNavigate("settings")}>
                  Integrations &amp; Privacy →
                </button>
              </div>
            </div>
          </div>

          {/* Contextual Intelligence (when present) */}
          {intelligenceContext ? (
            <div className="hg-ed-intel-band" aria-label="Contextual household intelligence">
              <div className="hg-ed-eyebrow">Contextual Intelligence</div>
              <div className="hg-ed-intel-head">
                <h3 className="hg-ed-sub-title">{intelligenceContext.correlation.summary}</h3>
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
              <p className="hg-ed-muted-copy">{intelligenceContext.correlation.explanation}</p>

              {intelligenceContext.correlation.conflicts.length > 0 ? (
                <div className="hg-ed-hairline-list" style={{ marginTop: "1rem" }}>
                  {intelligenceContext.correlation.conflicts.map((conflict) => (
                    <div key={conflict.code} className="hg-ed-hairline-item">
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
                <div className="hg-ed-hairline-list" style={{ marginTop: "1.25rem" }}>
                  {intelligenceContext.recent_actions
                    .filter((a) => a.status === "PENDING_APPROVAL")
                    .map((action) => (
                      <div key={action.id} className="hg-ed-hairline-item">
                        <div>
                          <strong>{action.action_type}</strong>
                          <div className="hg-small">
                            Trigger: {action.trigger_condition} · Policy: {action.authorization_policy}
                          </div>
                        </div>
                        {onDecideAction ? (
                          <div style={{ display: "flex", gap: "0.5rem" }}>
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
                <div className="hg-ed-hairline-list" style={{ marginTop: "1rem" }}>
                  {intelligenceContext.open_exceptions.slice(0, 4).map((ex) => (
                    <div key={ex.id} className="hg-ed-hairline-item">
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
            </div>
          ) : null}

          {/* Closing Household Pulse & Gateway Footer */}
          {householdOverview || gatewayStatus ? (
            <div className="hg-ed-closing-band">
              <div>
                <div className="hg-ed-eyebrow">Local-First Intelligence</div>
                <p className="hg-ed-statement">
                  {householdOverview?.household.name ?? "Primary Household"} operates
                  privately on-device.{" "}
                  <span style={{ color: "var(--hg-muted)" }}>
                    {gatewayStatus?.offline_mode
                      ? "Strict offline mode active."
                      : `Home Assistant: ${gatewayStatus?.home_assistant.mode ?? "SIMULATOR_FALLBACK"} · Gmail: ${gatewayStatus?.gmail_status ?? "DISCONNECTED"}.`}
                  </span>
                </p>
              </div>
              <div className="hg-ed-inline-links">
                <button type="button" className="hg-ed-text-link" onClick={() => onNavigate("companion")}>
                  AI Companion →
                </button>
                <button type="button" className="hg-ed-text-link" onClick={() => onNavigate("automations")}>
                  Your Day &amp; Gmail →
                </button>
              </div>
            </div>
          ) : null}
        </div>
      </section>

      {/* Dedicated Room Showcase Modal */}
      {drawerRoom ? (
        <div
          className="hg-modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label={`${drawerRoom.room} room details`}
          onClick={() => setSelectedRoomDrawer(null)}
        >
          <div
            className="hg-ed-room-modal"
            onClick={(e) => e.stopPropagation()}
          >
            <img src={drawerRoom.image} alt={drawerRoom.room} className="hg-ed-room-modal-img" />
            <div className="hg-ed-room-modal-body">
              <div className="hg-modal-header">
                <div>
                  <span className="hg-ed-eyebrow">{drawerRoom.eyebrow}</span>
                  <h2 className="hg-ed-room-title">{drawerRoom.room}</h2>
                </div>
                <button
                  type="button"
                  className="hg-btn hg-btn-ghost hg-btn-sm"
                  onClick={() => setSelectedRoomDrawer(null)}
                >
                  Close
                </button>
              </div>
              <div className="hg-ed-room-metrics" style={{ marginBottom: "1rem" }}>
                {drawerRoom.temperature ? (
                  <div>
                    <span className="hg-ed-metric-val">{drawerRoom.temperature}</span>
                    <span className="hg-ed-metric-lbl">Temperature</span>
                  </div>
                ) : null}
                {drawerRoom.humidity !== null ? (
                  <div>
                    <span className="hg-ed-metric-val">{drawerRoom.humidity}%</span>
                    <span className="hg-ed-metric-lbl">Humidity</span>
                  </div>
                ) : null}
                {drawerRoom.powerKw !== null ? (
                  <div>
                    <span className="hg-ed-metric-val">{drawerRoom.powerKw.toFixed(2)} kW</span>
                    <span className="hg-ed-metric-lbl">Energy</span>
                  </div>
                ) : null}
                <div>
                  <span className="hg-ed-metric-val">
                    {drawerRoom.online}/{drawerRoom.total}
                  </span>
                  <span className="hg-ed-metric-lbl">Available</span>
                </div>
              </div>
              <p className="hg-ed-muted-copy">
                Devices: {drawerRoom.deviceNames.join(", ") || "None discovered yet"}.
                Status: {drawerRoom.stateSummary || "Live telemetry"}.
              </p>
              <div className="hg-ed-inline-links" style={{ marginTop: "1.25rem" }}>
                <button
                  type="button"
                  className="hg-ed-btn-primary"
                  onClick={() => {
                    const target = drawerRoom.targetTab;
                    setSelectedRoomDrawer(null);
                    onNavigate(target);
                  }}
                >
                  Open live controls →
                </button>
              </div>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
