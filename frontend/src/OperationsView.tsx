import { useState } from "react";
import { HomeAssistantSection } from "./HomeAssistantSection.tsx";
import { describeDoorDeviceTelemetry, formatLocalTime } from "./formatters.ts";
import type {
  HaAutomationTriggerType,
  HaClimateControlPayload,
  HaLightControlPayload,
  HaWorkflowSummaryView,
  HomeAssistantIntegrationSnapshotView,
  OperationsDevicesResponse,
  Role,
} from "./types.ts";

export interface OperationsViewProps {
  role: Role;
  operations: OperationsDevicesResponse | null;
  haIntegration?: HomeAssistantIntegrationSnapshotView | null;
  stepUpValid?: boolean;
  totpEnabled?: boolean;
  busy: boolean;
  devAvailable: boolean;
  onControlDevice: (entityId: string, action: string, value?: number | string) => void;
  onCreateMaintenance: (payload: {
    title: string;
    area: string;
    interval_days: number;
    next_due_local: string;
  }) => Promise<boolean> | void;
  onCompleteMaintenance: (id: string) => void;
  onOpenDiagnostics?: () => void;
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
}

export function OperationsView({
  role,
  operations,
  haIntegration = null,
  stepUpValid = true,
  totpEnabled = false,
  busy,
  devAvailable,
  onControlDevice,
  onCreateMaintenance,
  onCompleteMaintenance,
  onOpenDiagnostics,
  onConnectHomeAssistant = () => {},
  onTestHomeAssistant = () => {},
  onSyncHomeAssistant = () => {},
  onDisconnectHomeAssistant = () => {},
  onAllowlistHaSwitch,
  onControlHaSwitch,
  onAllowlistHaEntity,
  onControlHaClimate,
  onControlHaLight,
  onControlHaLock,
  onAcknowledgeHaSafetyAlert,
  onSaveHaAutomation,
  onDeleteHaAutomation,
  onRunHaAutomation,
  onTriggerHaWorkflow,
  onStepUp,
}: OperationsViewProps) {
  const isAdmin = role === "ADMIN_PARENT";
  const [maintTitle, setMaintTitle] = useState("");
  const [maintArea, setMaintArea] = useState("");
  const [maintDue, setMaintDue] = useState("");

  return (
    <div className="hg-stack">
      <HomeAssistantSection
        role={role}
        haIntegration={haIntegration}
        stepUpValid={stepUpValid}
        totpEnabled={totpEnabled}
        busy={busy}
        onConnect={onConnectHomeAssistant}
        onTestConnection={onTestHomeAssistant}
        onSyncEntities={onSyncHomeAssistant}
        onDisconnect={onDisconnectHomeAssistant}
        onAllowlistSwitch={onAllowlistHaSwitch}
        onControlSwitch={onControlHaSwitch}
        onAllowlistEntity={onAllowlistHaEntity}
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

      <section className="hg-card" aria-label="Home Assistant and smart-home operations">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Home Operations · Local-First Smart Home</p>
            <h2 className="hg-card-title">Home Assistant, door bridge &amp; appliances</h2>
            <p className="hg-small" style={{ marginTop: "0.25rem" }}>
              {operations?.detail ??
                "Connecting locally to Home Assistant or honest software simulator fallback."}
            </p>
          </div>
          <div className="hg-row-actions">
            <span
              className={`hg-badge ${
                operations?.connected
                  ? "hg-badge-ok"
                  : operations?.mode === "SIMULATOR_FALLBACK"
                    ? "hg-badge-warn"
                    : "hg-badge-danger"
              }`}
            >
              {operations?.mode ?? "SIMULATOR_FALLBACK"}
            </span>
            {devAvailable && onOpenDiagnostics ? (
              <button type="button" className="hg-btn hg-btn-sm" onClick={onOpenDiagnostics}>
                Open Door/Voice Simulator
              </button>
            ) : null}
          </div>
        </div>

        {operations?.door_device ? (() => {
          const tel = operations.door_device;
          const telInfo = describeDoorDeviceTelemetry(tel);
          return (
            <div className="hg-health-row" style={{ marginBottom: "0.75rem" }}>
              <div>
                <strong>{tel.device_name}</strong>{" "}
                <span className="hg-badge">
                  lock · {telInfo.sourceLabel}
                  {tel.monitoring_only ? " · monitoring-only" : ""}
                </span>
                <div className="hg-small" style={{ marginTop: "0.2rem" }}>
                  Connection: <strong>{telInfo.connectionLabel}</strong> · Lock state:{" "}
                  <strong>{telInfo.lockStateLabel}</strong>
                  {tel.battery_level !== null ? ` · Battery ${tel.battery_level}%` : ""}
                  {tel.last_event_utc ? ` · Last event ${formatLocalTime(tel.last_event_utc)}` : ""}
                </div>
                {telInfo.reconnectionLabel ? (
                  <div className="hg-small">{telInfo.reconnectionLabel}</div>
                ) : null}
                {tel.last_error_detail || tel.last_error_code ? (
                  <div className="hg-small" style={{ color: "var(--hg-warn-ink, #8a4b00)" }}>
                    Last communication error: {tel.last_error_detail ?? tel.last_error_code}
                  </div>
                ) : null}
              </div>
              <span className={telInfo.badgeClass}>{telInfo.badgeLabel}</span>
            </div>
          );
        })() : null}

        <div className="hg-task-stack">
          {(operations?.devices ?? []).map((dev) => (
            <div key={dev.entity_id} className="hg-health-row">
              <div>
                <strong>{dev.name}</strong>{" "}
                <span className="hg-badge">
                  {dev.domain} · {dev.source}
                </span>
                <div className="hg-small" style={{ marginTop: "0.2rem" }}>
                  State: <strong>{dev.state}</strong>
                  {dev.domain === "climate" && dev.attributes?.temperature !== undefined
                    ? ` · Target ${String(dev.attributes.temperature)}°C`
                    : ""}
                  {typeof dev.attributes?.control_scope === "string"
                    ? ` · ${dev.attributes.control_scope}`
                    : ""}
                  {!dev.controllable ? " · Read-only / capability pending hardware" : ""}
                </div>
                {Array.isArray(dev.attributes?.cloud_dependent_features) ? (
                  <div className="hg-small" style={{ color: "var(--hg-ink-soft)" }}>
                    Local (Matter/HA): {(dev.attributes.local_features as string[])?.join(", ")} · Cloud-only:{" "}
                    {(dev.attributes.cloud_dependent_features as string[]).join(", ")}
                  </div>
                ) : null}
              </div>

              {isAdmin && dev.controllable && dev.available ? (
                <div className="hg-row-actions">
                  {dev.domain === "light" || dev.domain === "switch" ? (
                    <>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy}
                        onClick={() => onControlDevice(dev.entity_id, "turn_on")}
                      >
                        Turn On
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy}
                        onClick={() => onControlDevice(dev.entity_id, "turn_off")}
                      >
                        Turn Off
                      </button>
                    </>
                  ) : dev.domain === "climate" ? (
                    <>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy}
                        onClick={() => onControlDevice(dev.entity_id, "set_temperature", 20)}
                      >
                        Set 20°C
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy}
                        onClick={() => onControlDevice(dev.entity_id, "set_temperature", 22)}
                      >
                        Set 22°C
                      </button>
                    </>
                  ) : dev.domain === "lock" ? (
                    <>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy}
                        onClick={() => onControlDevice(dev.entity_id, "lock")}
                      >
                        Lock
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-warn hg-btn-sm"
                        disabled={busy}
                        onClick={() => onControlDevice(dev.entity_id, "unlock")}
                      >
                        Unlock (Step-Up)
                      </button>
                    </>
                  ) : dev.domain === "scene" ? (
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm"
                      disabled={busy}
                      onClick={() => onControlDevice(dev.entity_id, "turn_on")}
                    >
                      Activate Scene
                    </button>
                  ) : dev.domain === "automation" ? (
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm"
                      disabled={busy}
                      onClick={() => onControlDevice(dev.entity_id, "trigger")}
                    >
                      Run Automation
                    </button>
                  ) : dev.domain === "fan" ? (
                    <>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy}
                        onClick={() => onControlDevice(dev.entity_id, "turn_on")}
                      >
                        Turn On
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy}
                        onClick={() => onControlDevice(dev.entity_id, "turn_off")}
                      >
                        Turn Off
                      </button>
                    </>
                  ) : null}
                </div>
              ) : null}
            </div>
          ))}
        </div>
      </section>

      <section className="hg-card" aria-label="Household maintenance reminders">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Home Maintenance</p>
            <h2 className="hg-card-title">Maintenance &amp; filter reminders</h2>
          </div>
        </div>

        {(operations?.maintenance ?? []).length === 0 ? (
          <p className="hg-muted">No maintenance reminders scheduled yet.</p>
        ) : (
          <div className="hg-task-stack">
            {(operations?.maintenance ?? []).map((item) => (
              <div key={item.id} className="hg-health-row">
                <div>
                  <strong>{item.title}</strong> · <span className="hg-small">{item.area}</span>
                  <div className="hg-small">
                    Due {item.next_due_local} · Every {item.interval_days} days
                  </div>
                </div>
                <div className="hg-row-actions">
                  <span className={`hg-badge ${item.status === "COMPLETED" ? "hg-badge-ok" : "hg-badge-warn"}`}>
                    {item.status}
                  </span>
                  {isAdmin && item.status !== "COMPLETED" ? (
                    <button
                      type="button"
                      className="hg-btn hg-btn-ok hg-btn-sm"
                      disabled={busy}
                      onClick={() => onCompleteMaintenance(item.id)}
                    >
                      Mark Done
                    </button>
                  ) : null}
                </div>
              </div>
            ))}
          </div>
        )}

        {isAdmin ? (
          <form
            style={{ marginTop: "1rem", borderTop: "1px solid var(--hg-border)", paddingTop: "0.85rem" }}
            onSubmit={async (e) => {
              e.preventDefault();
              if (!maintTitle.trim() || !maintArea.trim() || !maintDue.trim()) return;
              const ok = await onCreateMaintenance({
                title: maintTitle.trim(),
                area: maintArea.trim(),
                interval_days: 90,
                next_due_local: maintDue.trim(),
              });
              if (ok !== false) {
                setMaintTitle("");
                setMaintArea("");
                setMaintDue("");
              }
            }}
          >
            <strong>Add maintenance reminder</strong>
            <div className="hg-form-grid">
              <input
                className="hg-input"
                placeholder="Task (e.g. Replace AC filter)"
                value={maintTitle}
                onChange={(e) => setMaintTitle(e.target.value)}
                required
              />
              <input
                className="hg-input"
                placeholder="Area (e.g. Living Room)"
                value={maintArea}
                onChange={(e) => setMaintArea(e.target.value)}
                required
              />
              <input
                className="hg-input"
                type="date"
                value={maintDue}
                onChange={(e) => setMaintDue(e.target.value)}
                required
              />
            </div>
            <div className="hg-actions">
              <button type="submit" className="hg-btn hg-btn-sm" disabled={busy}>
                Add reminder
              </button>
            </div>
          </form>
        ) : null}
      </section>
    </div>
  );
}
