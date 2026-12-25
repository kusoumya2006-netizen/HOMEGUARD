import { useState } from "react";
import { HomeAssistantSection } from "./HomeAssistantSection.tsx";
import { formatLocalTime } from "./formatters.ts";
import type {
  ActiveParentSnapshot,
  HaAutomationTriggerType,
  HaClimateControlPayload,
  HaLightControlPayload,
  HaWorkflowSummaryView,
  HomeAssistantIntegrationSnapshotView,
  RegisterSmartDevicePayload,
  Role,
  SmartAutomationTrigger,
  SmartCommandName,
  SmartDeviceCommandPayload,
  SmartDeviceProvider,
  SmartDeviceType,
  SmartDeviceView,
  SmartHomeOverviewResponse,
} from "./types.ts";

interface SmartHomeViewProps {
  role: Role;
  overview: SmartHomeOverviewResponse | null;
  haIntegration?: HomeAssistantIntegrationSnapshotView | null;
  parentSnapshot?: ActiveParentSnapshot | null;
  onAskCompanion?: (message: string) => Promise<string | void> | void;
  stepUpValid?: boolean;
  totpEnabled?: boolean;
  busy: boolean;
  onSyncDevices: () => Promise<boolean>;
  onConnectHomeAssistant?: () => Promise<boolean | void> | void;
  onTestHomeAssistant?: () => Promise<boolean | void> | void;
  onSyncHomeAssistant?: () => Promise<boolean | void> | void;
  onDisconnectHomeAssistant?: () => Promise<boolean | void> | void;
  onAllowlistHaSwitch?: (entityId: string, allowed: boolean) => Promise<boolean | void> | void;
  onControlHaSwitch?: (
    entityId: string,
    action: "turn_on" | "turn_off" | "toggle",
  ) => Promise<boolean | void> | void;
  onAllowlistHaEntity?: (entityId: string, allowed: boolean) => Promise<boolean | void> | void;
  onAllowlistHaEntitiesBatch?: (
    entityIds: string[],
    allowed: boolean,
  ) => Promise<boolean | void> | void;
  onControlHaClimate?: (
    entityId: string,
    payload: HaClimateControlPayload,
  ) => Promise<boolean | void> | void;
  onControlHaLight?: (
    entityId: string,
    payload: HaLightControlPayload,
  ) => Promise<boolean | void> | void;
  onControlHaLock?: (
    entityId: string,
    payload: { action: "lock" | "unlock"; confirm_sensitive: boolean },
  ) => Promise<unknown> | void;
  onAcknowledgeHaSafetyAlert?: (alertKey: string, note?: string) => Promise<unknown> | void;
  onSaveHaAutomation?: (payload: {
    rule_id?: string | null;
    name: string;
    purpose: string;
    trigger_type: HaAutomationTriggerType;
    target_entity_id: string;
    target_room: string;
    action_domain: "climate" | "light" | "switch" | "lock";
    action_name: string;
    action_params?: Record<string, unknown>;
    conditions?: Record<string, unknown>;
    enabled?: boolean;
    cooldown_seconds?: number;
  }) => Promise<unknown> | void;
  onDeleteHaAutomation?: (ruleId: string) => Promise<unknown> | void;
  onRunHaAutomation?: (ruleId: string) => Promise<unknown> | void;
  onTriggerHaWorkflow?: (
    triggerType: HaAutomationTriggerType,
  ) => Promise<HaWorkflowSummaryView | boolean | void> | void;
  onStepUp?: (password: string, totpCode: string) => Promise<boolean | void> | void;
  onCommandDevice: (deviceId: string, payload: SmartDeviceCommandPayload) => Promise<boolean>;
  onControlRoomLighting: (
    room: string,
    payload: Omit<SmartDeviceCommandPayload, "mark_manual_override">,
  ) => Promise<boolean>;
  onClearManualOverride: (deviceId: string) => Promise<boolean>;
  onUpdateDevicePermissions: (
    deviceId: string,
    payload: { caregiver_controllable?: boolean; automation_allowed?: boolean },
  ) => Promise<boolean>;
  onUpdateRoomPermissions: (
    room: string,
    payload: {
      automation_enabled?: boolean;
      caregiver_control_allowed?: boolean;
      max_brightness_pct?: number;
      emergency_override_allowed?: boolean;
    },
  ) => Promise<boolean>;
  onToggleAutomationRule: (ruleId: string, enabled: boolean) => Promise<boolean>;
  onTriggerAutomation: (triggerType: SmartAutomationTrigger) => Promise<boolean>;
  onRegisterDevice: (payload: RegisterSmartDevicePayload) => Promise<boolean>;
}

const PROVIDER_LABELS: Record<SmartDeviceProvider, string> = {
  HOME_ASSISTANT: "Physical · Home Assistant",
  MATTER: "Matter Controller",
  SIMULATOR: "Software Simulator",
};

const TRIGGER_LABELS: Record<SmartAutomationTrigger, string> = {
  CHILD_ARRIVAL: "Child Arrival",
  NIGHT_ROUTINE: "Night Routine",
  EMERGENCY: "Emergency Priority",
  DEVICE_DISCONNECTED: "Device Disconnection",
};

function DeviceCard({
  device,
  isAdminParent,
  roomCaregiverAllowed,
  busy,
  onCommandDevice,
  onClearManualOverride,
  onUpdateDevicePermissions,
}: {
  device: SmartDeviceView;
  isAdminParent: boolean;
  roomCaregiverAllowed: boolean;
  busy: boolean;
  onCommandDevice: (deviceId: string, payload: SmartDeviceCommandPayload) => Promise<boolean>;
  onClearManualOverride: (deviceId: string) => Promise<boolean>;
  onUpdateDevicePermissions: (
    deviceId: string,
    payload: { caregiver_controllable?: boolean; automation_allowed?: boolean },
  ) => Promise<boolean>;
}) {
  const [draftBrightness, setDraftBrightness] = useState<number>(device.brightness_pct ?? 75);
  const [draftKelvin, setDraftKelvin] = useState<number>(device.color_temp_kelvin ?? 3200);

  const supportsOnOff = device.capabilities.includes("on_off");
  const supportsBrightness = device.capabilities.includes("brightness");
  const supportsColorTemp = device.capabilities.includes("color_temp");
  const isReadOnlySensor = device.device_type === "SENSOR" || device.device_type === "LOCK";
  const caregiverAllowed =
    isAdminParent || (device.caregiver_controllable && roomCaregiverAllowed);
  const controlsDisabled = busy || !device.online || isReadOnlySensor || !caregiverAllowed;

  const normalizedPower = device.power_state.toUpperCase();
  const isOn = normalizedPower === "ON" || normalizedPower === "OPEN";
  const toggleAction: SmartCommandName = isOn ? "turn_off" : "turn_on";

  return (
    <article
      className={`hg-sh-device-card ${device.online ? "" : "hg-sh-device-offline"}`}
      data-testid={`smart-device-${device.id}`}
    >
      <div className="hg-sh-device-head">
        <div>
          <div className="hg-sh-device-title">{device.name}</div>
          <div className="hg-small">
            {device.room} · {device.device_type} · {PROVIDER_LABELS[device.provider]}
          </div>
        </div>
        <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap", alignItems: "center" }}>
          <span
            className={`hg-badge ${device.online ? "hg-badge-ok" : "hg-badge-warn"}`}
          >
            {device.online ? "Online" : "Offline"}
          </span>
          <span className={`hg-badge ${isOn ? "hg-badge-accent" : "hg-badge-neutral"}`}>
            {device.power_state}
          </span>
        </div>
      </div>

      <div className="hg-sh-meta-row">
        <span className="hg-small">
          Entity: <code>{device.external_entity_id}</code>
        </span>
        <span className="hg-small">
          Last sync: {formatLocalTime(device.last_communicated_utc)}
        </span>
      </div>

      {device.manual_override_active ? (
        <div className="hg-sh-override-row">
          <span className="hg-badge hg-badge-accent">Manual parent override active</span>
          {isAdminParent ? (
            <button
              type="button"
              className="hg-btn hg-btn-ghost"
              disabled={busy}
              onClick={() => void onClearManualOverride(device.id)}
            >
              Resume scheduled automation
            </button>
          ) : null}
        </div>
      ) : null}

      {!device.online ? (
        <div className="hg-sh-offline-note" role="status">
          <strong>Device unreachable.</strong>{" "}
          {device.last_error_detail ?? "Last health check failed."}{" "}
          {device.consecutive_failures >= 3
            ? "Command backoff active until reconnection sync succeeds."
            : null}
        </div>
      ) : null}

      {device.device_type === "LOCK" ? (
        <p className="hg-small" style={{ marginTop: "0.45rem" }}>
          Safety lock is monitoring-only inside HOMEGUARD and cannot be unlocked automatically or remotely.
        </p>
      ) : supportsOnOff && !isReadOnlySensor ? (
        <div className="hg-sh-controls">
          <div className="hg-sh-control-buttons">
            <button
              type="button"
              className={`hg-btn ${isOn ? "hg-btn-ghost" : "hg-btn-primary"}`}
              disabled={controlsDisabled}
              onClick={() =>
                void onCommandDevice(device.id, {
                  action: toggleAction,
                  mark_manual_override: true,
                })
              }
            >
              {isOn ? "Turn off" : "Turn on"}
            </button>
            {supportsBrightness ? (
              <button
                type="button"
                className="hg-btn"
                disabled={controlsDisabled}
                onClick={() => {
                  setDraftBrightness(35);
                  void onCommandDevice(device.id, {
                    action: "set_brightness",
                    brightness_pct: 35,
                    mark_manual_override: true,
                  });
                }}
              >
                Warm dim 35%
              </button>
            ) : null}
          </div>

          {supportsBrightness ? (
            <div className="hg-sh-slider-row">
              <label className="hg-small" htmlFor={`brightness-${device.id}`}>
                Brightness ({device.brightness_pct ?? draftBrightness}%)
              </label>
              <div className="hg-sh-slider-controls">
                <input
                  id={`brightness-${device.id}`}
                  type="range"
                  min={5}
                  max={100}
                  value={draftBrightness}
                  disabled={controlsDisabled}
                  onChange={(e) => setDraftBrightness(Number(e.target.value))}
                />
                <button
                  type="button"
                  className="hg-btn"
                  disabled={controlsDisabled}
                  onClick={() =>
                    void onCommandDevice(device.id, {
                      action: "set_brightness",
                      brightness_pct: draftBrightness,
                      mark_manual_override: true,
                    })
                  }
                >
                  Apply {draftBrightness}%
                </button>
              </div>
            </div>
          ) : null}

          {supportsColorTemp ? (
            <div className="hg-sh-slider-row">
              <label className="hg-small" htmlFor={`kelvin-${device.id}`}>
                Color temp ({device.color_temp_kelvin ?? draftKelvin}K)
              </label>
              <div className="hg-sh-slider-controls">
                <input
                  id={`kelvin-${device.id}`}
                  type="range"
                  min={2200}
                  max={6000}
                  step={100}
                  value={draftKelvin}
                  disabled={controlsDisabled}
                  onChange={(e) => setDraftKelvin(Number(e.target.value))}
                />
                <button
                  type="button"
                  className="hg-btn"
                  disabled={controlsDisabled}
                  onClick={() =>
                    void onCommandDevice(device.id, {
                      action: "set_color_temp",
                      color_temp_kelvin: draftKelvin,
                      mark_manual_override: true,
                    })
                  }
                >
                  Set {draftKelvin}K
                </button>
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      {isAdminParent ? (
        <div className="hg-sh-perm-row">
          <label className="hg-sh-checkbox-label">
            <input
              type="checkbox"
              checked={device.caregiver_controllable}
              disabled={busy}
              onChange={(e) =>
                void onUpdateDevicePermissions(device.id, {
                  caregiver_controllable: e.target.checked,
                })
              }
            />
            <span>Caregiver control</span>
          </label>
          <label className="hg-sh-checkbox-label">
            <input
              type="checkbox"
              checked={device.automation_allowed}
              disabled={busy}
              onChange={(e) =>
                void onUpdateDevicePermissions(device.id, {
                  automation_allowed: e.target.checked,
                })
              }
            />
            <span>Allow automations</span>
          </label>
        </div>
      ) : !caregiverAllowed ? (
        <p className="hg-small" style={{ marginTop: "0.45rem" }}>
          Parent authorization required to control this device.
        </p>
      ) : null}
    </article>
  );
}

export function SmartHomeView({
  role,
  overview,
  haIntegration = null,
  parentSnapshot = null,
  onAskCompanion,
  stepUpValid = true,
  totpEnabled = false,
  busy,
  onSyncDevices,
  onConnectHomeAssistant = () => {},
  onTestHomeAssistant = () => {},
  onSyncHomeAssistant,
  onDisconnectHomeAssistant = () => {},
  onAllowlistHaSwitch,
  onControlHaSwitch,
  onAllowlistHaEntity,
  onAllowlistHaEntitiesBatch,
  onControlHaClimate,
  onControlHaLight,
  onControlHaLock,
  onAcknowledgeHaSafetyAlert,
  onSaveHaAutomation,
  onDeleteHaAutomation,
  onRunHaAutomation,
  onTriggerHaWorkflow,
  onStepUp,
  onCommandDevice,
  onControlRoomLighting,
  onClearManualOverride,
  onUpdateDevicePermissions,
  onUpdateRoomPermissions,
  onToggleAutomationRule,
  onTriggerAutomation,
  onRegisterDevice,
}: SmartHomeViewProps) {
  const isAdminParent = role === "ADMIN_PARENT";
  const hasRealNonHaDevices = (overview?.devices ?? []).some(
    (d) => d.provider !== "HOME_ASSISTANT" && d.provider !== "SIMULATOR",
  );
  const hideDuplicateHaCards = Boolean(
    haIntegration?.configured && !hasRealNonHaDevices,
  );
  const [selectedRoom, setSelectedRoom] = useState<string>("ALL");
  const [regName, setRegName] = useState("");
  const [regEntityId, setRegEntityId] = useState("");
  const [regRoom, setRegRoom] = useState("Hallway");
  const [regType, setRegType] = useState<SmartDeviceType>("LIGHT");
  const [regProvider, setRegProvider] = useState<SmartDeviceProvider>("HOME_ASSISTANT");
  const [regBrightness, setRegBrightness] = useState(true);
  const [regColorTemp, setRegColorTemp] = useState(false);
  const [aiQuestion, setAiQuestion] = useState("");
  const [aiAnswer, setAiAnswer] = useState<string | null>(null);
  const [aiBusy, setAiBusy] = useState(false);

  async function askHomeCompanion(prompt: string) {
    if (!onAskCompanion || !prompt.trim()) {
      return;
    }
    setAiBusy(true);
    try {
      const reply = await onAskCompanion(prompt.trim());
      if (typeof reply === "string" && reply.trim()) {
        setAiAnswer(reply);
      }
    } finally {
      setAiBusy(false);
    }
  }

  const rooms = overview?.rooms ?? [];
  const visibleRooms =
    selectedRoom === "ALL" ? rooms : rooms.filter((group) => group.room === selectedRoom);

  const totalLights = rooms.reduce((acc, r) => acc + r.lights_total, 0);
  const lightsOn = rooms.reduce((acc, r) => acc + r.lights_on, 0);
  const offlineCount = overview?.offline_devices.length ?? 0;

  async function handleRegisterSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!regName.trim() || !regEntityId.trim()) {
      return;
    }
    const capabilities = regType === "SENSOR" || regType === "LOCK" ? ["state"] : ["on_off"];
    if (regType === "LIGHT" && regBrightness) {
      capabilities.push("brightness");
    }
    if (regType === "LIGHT" && regColorTemp) {
      capabilities.push("color_temp");
    }
    const ok = await onRegisterDevice({
      name: regName.trim(),
      external_entity_id: regEntityId.trim(),
      room: regRoom.trim() || "General",
      device_type: regType,
      provider: regProvider,
      capabilities,
    });
    if (ok) {
      setRegName("");
      setRegEntityId("");
    }
  }

  const primaryLock = haIntegration?.locks?.[0] ?? null;
  const activeAlertsCount = (haIntegration?.safety_alerts ?? []).filter(
    (a) => a.status === "ACTIVE" && (a.severity === "CRITICAL" || a.severity === "HIGH"),
  ).length;

  return (
    <div className="hg-stack">
      <section className="hg-sh-hero" aria-label="Smart Home Control Centre">
        <div>
          <p className="hg-sh-eyebrow">HOMEGUARD Household Intelligence &amp; Safety</p>
          <h2 className="hg-sh-hero-title">Smart Home &amp; Entry Intelligence</h2>
          <p className="hg-sh-hero-subtitle">
            Unified view of SwitchBot entry security, room climates, real safety sensors, and
            parent-approved routines — backed by live local hardware verification.
          </p>
          {parentSnapshot ? (
            <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap", marginTop: "0.65rem" }}>
              <span className="hg-badge">
                Household FSM: {parentSnapshot.fsm_state}
              </span>
              {parentSnapshot.arrival_status ? (
                <span className="hg-badge">
                  Arrival: {parentSnapshot.arrival_status}
                </span>
              ) : null}
              {primaryLock ? (
                <span className={`hg-badge ${primaryLock.state === "locked" ? "hg-badge-ok" : "hg-badge-warn"}`}>
                  Front Lock: {primaryLock.state.toUpperCase()} · Door:{" "}
                  {(primaryLock.door_state ?? "unknown").toUpperCase()}
                </span>
              ) : null}
              <span className={`hg-badge ${activeAlertsCount > 0 ? "hg-badge-danger" : "hg-badge-ok"}`}>
                Safety Alerts: {activeAlertsCount > 0 ? `${activeAlertsCount} High/Critical` : "Clear"}
              </span>
            </div>
          ) : null}
        </div>
        <div className="hg-sh-hero-stats">
          {haIntegration ? (
            <>
              <div className="hg-sh-stat-tile">
                <span className="hg-sh-stat-value">{haIntegration.climates?.length ?? 0}</span>
                <span className="hg-sh-stat-label">AC Units</span>
              </div>
              <div className="hg-sh-stat-tile">
                <span className="hg-sh-stat-value">
                  {haIntegration.available_device_count}/{haIntegration.total_entity_count}
                </span>
                <span className="hg-sh-stat-label">HA Live</span>
              </div>
              <div className="hg-sh-stat-tile">
                <span className="hg-sh-stat-value">
                  {haIntegration.environment
                    ? `${haIntegration.environment.total_power_kw.toFixed(2)} kW`
                    : "—"}
                </span>
                <span className="hg-sh-stat-label">AC Power</span>
              </div>
            </>
          ) : (
            <>
              <div className="hg-sh-stat-tile">
                <span className="hg-sh-stat-value">
                  {lightsOn}/{totalLights}
                </span>
                <span className="hg-sh-stat-label">Lights On</span>
              </div>
              <div className="hg-sh-stat-tile">
                <span className="hg-sh-stat-value">{overview?.devices.length ?? 0}</span>
                <span className="hg-sh-stat-label">Managed Devices</span>
              </div>
              <div className="hg-sh-stat-tile">
                <span className="hg-sh-stat-value">{offlineCount}</span>
                <span className="hg-sh-stat-label">Offline Alerts</span>
              </div>
            </>
          )}
          <button
            type="button"
            className="hg-btn hg-btn-primary"
            disabled={busy}
            onClick={() => {
              void onSyncDevices();
              if (haIntegration?.configured && onSyncHomeAssistant) {
                void onSyncHomeAssistant();
              }
            }}
          >
            Sync Device States
          </button>
        </div>
      </section>

      {onAskCompanion && haIntegration?.configured ? (
        <section className="hg-sh-ai-strip" aria-label="Ask HOMEGUARD Smart Home Assistant">
          <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem", alignItems: "center" }}>
            <strong className="hg-small">Ask HOMEGUARD Companion about live household state</strong>
            <div className="hg-row-actions" style={{ flexWrap: "wrap" }}>
              {[
                "Is the front door locked?",
                "Which devices are unavailable?",
                "What is the living room temperature and AC power?",
              ].map((q) => (
                <button
                  key={q}
                  type="button"
                  className="hg-btn hg-btn-sm hg-btn-ghost"
                  disabled={aiBusy || busy}
                  onClick={() => {
                    setAiQuestion(q);
                    void askHomeCompanion(q);
                  }}
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
          <form
            style={{ display: "flex", gap: "0.5rem", marginTop: "0.55rem", flexWrap: "wrap" }}
            onSubmit={(e) => {
              e.preventDefault();
              void askHomeCompanion(aiQuestion);
            }}
          >
            <input
              className="hg-input hg-input-sm"
              style={{ flex: "1 1 260px" }}
              placeholder="Ask about door lock, room temperatures, safety alerts, or unavailable devices…"
              value={aiQuestion}
              disabled={aiBusy}
              onChange={(e) => setAiQuestion(e.target.value)}
            />
            <button type="submit" className="hg-btn hg-btn-sm hg-btn-primary" disabled={aiBusy || !aiQuestion.trim()}>
              {aiBusy ? "Checking…" : "Ask Companion"}
            </button>
          </form>
          {aiAnswer ? (
            <div className="hg-exp-detail-box" style={{ marginTop: "0.55rem" }}>
              <div className="hg-small">{aiAnswer}</div>
            </div>
          ) : null}
        </section>
      ) : null}

      {haIntegration ? (
        <HomeAssistantSection
          role={role}
          haIntegration={haIntegration}
          surfaceMode="smart_home"
          stepUpValid={stepUpValid}
          totpEnabled={totpEnabled}
          busy={busy}
          onConnect={onConnectHomeAssistant}
          onTestConnection={onTestHomeAssistant}
          onSyncEntities={onSyncHomeAssistant ?? (() => {})}
          onDisconnect={onDisconnectHomeAssistant}
          onAllowlistSwitch={onAllowlistHaSwitch}
          onControlSwitch={onControlHaSwitch}
          onAllowlistEntity={onAllowlistHaEntity}
          onAllowlistEntitiesBatch={onAllowlistHaEntitiesBatch}
          onControlClimate={onControlHaClimate}
          onControlLight={onControlHaLight}
          onControlLock={onControlHaLock}
          onAcknowledgeSafetyAlert={onAcknowledgeHaSafetyAlert}
          onSaveHaAutomation={onSaveHaAutomation}
          onDeleteHaAutomation={onDeleteHaAutomation}
          onRunHaAutomation={onRunHaAutomation}
          onTriggerHaWorkflow={onTriggerHaWorkflow}
          onStepUp={onStepUp}
        />
      ) : null}

      {hideDuplicateHaCards ? null : (
        <>

      <section className="hg-card">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Adapter Connectivity</p>
            <h3 className="hg-card-title">Local smart-home integrations</h3>
          </div>
        </div>
        <div className="hg-sh-provider-grid">
          {(overview?.providers ?? []).map((p) => (
            <div key={p.provider} className="hg-sh-provider-card">
              <div style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem" }}>
                <strong>{PROVIDER_LABELS[p.provider]}</strong>
                <span
                  className={`hg-badge ${
                    p.connected ? "hg-badge-ok" : p.configured ? "hg-badge-warn" : "hg-badge-neutral"
                  }`}
                >
                  {p.mode}
                </span>
              </div>
              <p className="hg-small" style={{ marginTop: "0.35rem" }}>
                {p.detail}
              </p>
            </div>
          ))}
        </div>
      </section>

      {offlineCount > 0 ? (
        <section className="hg-alert-banner hg-alert-banner-warn" role="alert">
          <div>
            <strong>
              {offlineCount} smart device(s) offline (
              {overview?.offline_devices.map((d) => d.name).join(", ")})
            </strong>
            <div className="hg-small">
              Safety exception logged for parent review. Run Sync Device States after restoring power
              or network connectivity.
            </div>
          </div>
        </section>
      ) : null}

      <section className="hg-card">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Rooms &amp; Devices</p>
            <h3 className="hg-card-title">Room lighting groups &amp; individual controls</h3>
          </div>
          <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
            <button
              type="button"
              className={`hg-btn ${selectedRoom === "ALL" ? "hg-btn-primary" : "hg-btn-ghost"}`}
              onClick={() => setSelectedRoom("ALL")}
            >
              All rooms ({rooms.length})
            </button>
            {rooms.map((g) => (
              <button
                key={g.room}
                type="button"
                className={`hg-btn ${selectedRoom === g.room ? "hg-btn-primary" : "hg-btn-ghost"}`}
                onClick={() => setSelectedRoom(g.room)}
              >
                {g.room} ({g.online_count}/{g.devices.length})
              </button>
            ))}
          </div>
        </div>

        {visibleRooms.length === 0 ? (
          <p className="hg-small">
            No smart-home devices discovered yet. Connect Home Assistant or Matter on your local
            network or register a device below, then sync.
          </p>
        ) : (
          <div className="hg-stack" style={{ marginTop: "0.75rem" }}>
            {visibleRooms.map((group) => (
              <div key={group.room} className="hg-sh-room-panel">
                <div className="hg-sh-room-header">
                  <div>
                    <h4 className="hg-card-title" style={{ margin: 0 }}>
                      {group.room}
                    </h4>
                    <span className="hg-small">
                      {group.lights_on}/{group.lights_total} lights on · {group.online_count}/
                      {group.devices.length} online · Cap {group.permission.max_brightness_pct}%
                    </span>
                  </div>

                  {group.lights_total > 0 ? (
                    <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                      <button
                        type="button"
                        className="hg-btn hg-btn-primary"
                        disabled={
                          busy ||
                          (!isAdminParent && !group.permission.caregiver_control_allowed)
                        }
                        onClick={() =>
                          void onControlRoomLighting(group.room, { action: "turn_on" })
                        }
                      >
                        Room lights on
                      </button>
                      <button
                        type="button"
                        className="hg-btn"
                        disabled={
                          busy ||
                          (!isAdminParent && !group.permission.caregiver_control_allowed)
                        }
                        onClick={() =>
                          void onControlRoomLighting(group.room, {
                            action: "set_brightness",
                            brightness_pct: Math.min(40, group.permission.max_brightness_pct),
                          })
                        }
                      >
                        Dim 40%
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-ghost"
                        disabled={
                          busy ||
                          (!isAdminParent && !group.permission.caregiver_control_allowed)
                        }
                        onClick={() =>
                          void onControlRoomLighting(group.room, { action: "turn_off" })
                        }
                      >
                        Room lights off
                      </button>
                    </div>
                  ) : null}
                </div>

                {isAdminParent ? (
                  <div className="hg-sh-room-perms">
                    <label className="hg-sh-checkbox-label">
                      <input
                        type="checkbox"
                        checked={group.permission.automation_enabled}
                        disabled={busy}
                        onChange={(e) =>
                          void onUpdateRoomPermissions(group.room, {
                            automation_enabled: e.target.checked,
                          })
                        }
                      />
                      <span>Room automations enabled</span>
                    </label>
                    <label className="hg-sh-checkbox-label">
                      <input
                        type="checkbox"
                        checked={group.permission.caregiver_control_allowed}
                        disabled={busy}
                        onChange={(e) =>
                          void onUpdateRoomPermissions(group.room, {
                            caregiver_control_allowed: e.target.checked,
                          })
                        }
                      />
                      <span>Caregiver control allowed</span>
                    </label>
                    <label className="hg-sh-checkbox-label">
                      <input
                        type="checkbox"
                        checked={group.permission.emergency_override_allowed}
                        disabled={busy}
                        onChange={(e) =>
                          void onUpdateRoomPermissions(group.room, {
                            emergency_override_allowed: e.target.checked,
                          })
                        }
                      />
                      <span>Emergency override lighting</span>
                    </label>
                  </div>
                ) : null}

                <div className="hg-sh-device-grid">
                  {group.devices.map((dev) => (
                    <DeviceCard
                      key={dev.id}
                      device={dev}
                      isAdminParent={isAdminParent}
                      roomCaregiverAllowed={group.permission.caregiver_control_allowed}
                      busy={busy}
                      onCommandDevice={onCommandDevice}
                      onClearManualOverride={onClearManualOverride}
                      onUpdateDevicePermissions={onUpdateDevicePermissions}
                    />
                  ))}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="hg-card">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Parent-Controlled Automation Engine</p>
            <h3 className="hg-card-title">Household safety &amp; routine automations</h3>
          </div>
        </div>
        <p className="hg-small" style={{ marginBottom: "0.75rem" }}>
          New automations start disabled until approved by a parent. Emergency rules prioritize safe
          visibility and never automatically unlock exterior doors.
        </p>

        <div className="hg-sh-auto-grid">
          {(overview?.automations ?? []).map((rule) => (
            <div key={rule.id} className="hg-sh-auto-card">
              <div style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem" }}>
                <div>
                  <strong>{rule.name}</strong>
                  <div className="hg-small">
                    Trigger: {TRIGGER_LABELS[rule.trigger_type]}
                    {rule.target_room ? ` · Room: ${rule.target_room}` : " · All approved rooms"}
                    {rule.respect_manual_override ? " · Respects manual overrides" : ""}
                  </div>
                </div>
                <span className={`hg-badge ${rule.enabled ? "hg-badge-ok" : "hg-badge-neutral"}`}>
                  {rule.enabled ? "Enabled" : "Disabled"}
                </span>
              </div>

              {isAdminParent ? (
                <div style={{ display: "flex", gap: "0.45rem", marginTop: "0.6rem", flexWrap: "wrap" }}>
                  <button
                    type="button"
                    className={`hg-btn ${rule.enabled ? "hg-btn-ghost" : "hg-btn-ok"}`}
                    disabled={busy}
                    onClick={() => void onToggleAutomationRule(rule.id, !rule.enabled)}
                  >
                    {rule.enabled ? "Disable rule" : "Approve & enable"}
                  </button>
                  <button
                    type="button"
                    className="hg-btn"
                    disabled={busy || !rule.enabled}
                    onClick={() => void onTriggerAutomation(rule.trigger_type)}
                  >
                    Run {TRIGGER_LABELS[rule.trigger_type]}
                  </button>
                </div>
              ) : null}
            </div>
          ))}
        </div>
      </section>

      {isAdminParent ? (
        <section className="hg-card">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Parent Device Onboarding</p>
              <h3 className="hg-card-title">Register smart-home device manually</h3>
            </div>
          </div>
          <form className="hg-sh-register-form" onSubmit={(e) => void handleRegisterSubmit(e)}>
            <label className="hg-field">
              <span>Device name</span>
              <input
                className="hg-input"
                type="text"
                placeholder="Study Desk Lamp"
                value={regName}
                disabled={busy}
                onChange={(e) => setRegName(e.target.value)}
                required
              />
            </label>
            <label className="hg-field">
              <span>External Entity / Node ID</span>
              <input
                className="hg-input"
                type="text"
                placeholder="light.study_desk_lamp"
                value={regEntityId}
                disabled={busy}
                onChange={(e) => setRegEntityId(e.target.value)}
                required
              />
            </label>
            <label className="hg-field">
              <span>Room</span>
              <input
                className="hg-input"
                type="text"
                value={regRoom}
                disabled={busy}
                onChange={(e) => setRegRoom(e.target.value)}
                required
              />
            </label>
            <label className="hg-field">
              <span>Type</span>
              <select
                className="hg-input"
                value={regType}
                disabled={busy}
                onChange={(e) => setRegType(e.target.value as SmartDeviceType)}
              >
                <option value="LIGHT">Light</option>
                <option value="SWITCH">Switch</option>
                <option value="PLUG">Smart Plug</option>
                <option value="SENSOR">Sensor (Read-only)</option>
              </select>
            </label>
            <label className="hg-field">
              <span>Provider</span>
              <select
                className="hg-input"
                value={regProvider}
                disabled={busy}
                onChange={(e) => setRegProvider(e.target.value as SmartDeviceProvider)}
              >
                <option value="HOME_ASSISTANT">Home Assistant</option>
                <option value="MATTER">Matter Controller</option>
                <option value="SIMULATOR">Simulator</option>
              </select>
            </label>
            {regType === "LIGHT" ? (
              <div style={{ display: "flex", gap: "0.75rem", alignItems: "center", flexWrap: "wrap" }}>
                <label className="hg-sh-checkbox-label">
                  <input
                    type="checkbox"
                    checked={regBrightness}
                    disabled={busy}
                    onChange={(e) => setRegBrightness(e.target.checked)}
                  />
                  <span>Supports brightness</span>
                </label>
                <label className="hg-sh-checkbox-label">
                  <input
                    type="checkbox"
                    checked={regColorTemp}
                    disabled={busy}
                    onChange={(e) => setRegColorTemp(e.target.checked)}
                  />
                  <span>Supports color temp (K)</span>
                </label>
              </div>
            ) : null}
            <div>
              <button type="submit" className="hg-btn hg-btn-primary" disabled={busy}>
                Register device
              </button>
            </div>
          </form>
        </section>
      ) : null}

      <section className="hg-card">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Audit &amp; Telemetry History</p>
            <h3 className="hg-card-title">Recent smart-home activity</h3>
          </div>
        </div>
        {(overview?.recent_events ?? []).length === 0 ? (
          <p className="hg-small">No smart-home device events recorded yet.</p>
        ) : (
          <ul className="hg-list">
            {(overview?.recent_events ?? []).slice(0, 20).map((ev) => (
              <li key={ev.id} className="hg-list-item">
                <div>
                  <strong>{ev.summary}</strong>
                  <div className="hg-small">
                    {ev.event_type} · Source: {ev.source} · {formatLocalTime(ev.created_at_utc)}
                  </div>
                </div>
                <span
                  className={`hg-badge ${
                    ev.outcome === "OK"
                      ? "hg-badge-ok"
                      : ev.outcome === "FAILED" || ev.outcome === "DENIED"
                        ? "hg-badge-warn"
                        : "hg-badge-neutral"
                  }`}
                >
                  {ev.outcome}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>
        </>
      )}
    </div>
  );
}
