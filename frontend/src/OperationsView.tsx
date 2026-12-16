import { useState } from "react";
import type { OperationsDevicesResponse, Role } from "./types.ts";

export interface OperationsViewProps {
  role: Role;
  operations: OperationsDevicesResponse | null;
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
}

export function OperationsView({
  role,
  operations,
  busy,
  devAvailable,
  onControlDevice,
  onCreateMaintenance,
  onCompleteMaintenance,
  onOpenDiagnostics,
}: OperationsViewProps) {
  const isAdmin = role === "ADMIN_PARENT";
  const [maintTitle, setMaintTitle] = useState("");
  const [maintArea, setMaintArea] = useState("");
  const [maintDue, setMaintDue] = useState("");

  return (
    <div className="hg-stack">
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
