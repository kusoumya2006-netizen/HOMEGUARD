import { useState } from "react";
import type {
  ActiveParentSnapshot,
  ConnectionStatus,
  DashboardSnapshot,
  ReadinessResponse,
} from "./types.ts";

export interface DiagnosticsCallbacks {
  onSimulateDoorOpen: () => void;
  onSendDoorHeartbeat?: () => void;
  onResetCooldown: () => void;
  onConfirmChild: () => void;
  onDismissArrival: () => void;
  onCompleteTask: () => void;
  onSimulateVoiceTurn?: (utterance: string, options?: { simulate_silence?: boolean }) => void;
  onRequestHelp: () => void;
  onResolveHelp: () => void;
  onEscalateHelp: () => void;
  onTriggerEmergency: () => void;
  onAcknowledgeEmergency: () => void;
  onRefresh: () => void;
}

export interface DiagnosticsViewProps {
  devSnapshot: DashboardSnapshot | null;
  parentSnapshot: ActiveParentSnapshot | null;
  readiness: ReadinessResponse | null;
  connectionStatus: ConnectionStatus;
  sseConnected: boolean;
  sseLastEvent: string | null;
  busy: boolean;
  actions: DiagnosticsCallbacks;
}

export function DiagnosticsView({
  devSnapshot,
  parentSnapshot,
  readiness,
  connectionStatus,
  sseConnected,
  sseLastEvent,
  busy,
  actions,
}: DiagnosticsViewProps) {
  const [voiceInput, setVoiceInput] = useState("Yes, I have.");
  const session = devSnapshot?.session ?? null;
  const safety = devSnapshot?.safety ?? null;
  const door = devSnapshot?.door ?? null;

  return (
    <div className="hg-stack">
      <div className="hg-diag-banner" role="region" aria-label="Development diagnostics notice">
        <div>
          <strong>Development Diagnostics — Simulator Only</strong>
          <div className="hg-small">
            Controls invoke loopback <code>/dev/simulator/*</code> APIs and are automatically
            disabled (HTTP 404) in <code>LOCAL_APPLIANCE</code> mode.
          </div>
        </div>
        <button type="button" className="hg-btn" disabled={busy} onClick={actions.onRefresh}>
          Refresh telemetry
        </button>
      </div>

      {/* Simulator Controls */}
      <section className="hg-card" aria-label="Simulator trigger controls">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Simulator Triggers</p>
            <h2 className="hg-card-title">Door, routine, help &amp; emergency test controls</h2>
          </div>
        </div>

        <div className="hg-form-grid">
          <div className="hg-stack" style={{ gap: "0.55rem" }}>
            <strong className="hg-small">Arrival &amp; Door</strong>
            <button type="button" className="hg-btn hg-btn-primary" disabled={busy} onClick={actions.onSimulateDoorOpen}>
              Simulate Door Opening
            </button>
            <button type="button" className="hg-btn" disabled={busy} onClick={actions.onConfirmChild}>
              Simulate Child Confirmation
            </button>
            <button type="button" className="hg-btn" disabled={busy} onClick={actions.onDismissArrival}>
              Simulate Adult Dismissal
            </button>
            <button type="button" className="hg-btn" disabled={busy} onClick={actions.onResetCooldown}>
              Reset 120s Demo Cooldown
            </button>
            {actions.onSendDoorHeartbeat ? (
              <button type="button" className="hg-btn" disabled={busy} onClick={actions.onSendDoorHeartbeat}>
                Send Door Heartbeat
              </button>
            ) : null}
          </div>

          <div className="hg-stack" style={{ gap: "0.55rem" }}>
            <strong className="hg-small">Routine &amp; Help</strong>
            <button type="button" className="hg-btn hg-btn-primary" disabled={busy} onClick={actions.onCompleteTask}>
              Complete Current Task
            </button>
            <button type="button" className="hg-btn" disabled={busy} onClick={actions.onRequestHelp}>
              Request Help
            </button>
            <button type="button" className="hg-btn" disabled={busy} onClick={actions.onResolveHelp}>
              Resolve Help
            </button>
            <button type="button" className="hg-btn" disabled={busy} onClick={actions.onEscalateHelp}>
              Trigger Help Escalation
            </button>
          </div>

          <div className="hg-stack" style={{ gap: "0.55rem" }}>
            <strong className="hg-small">Emergency Fast Path</strong>
            <button type="button" className="hg-btn hg-btn-danger" disabled={busy} onClick={actions.onTriggerEmergency}>
              Trigger 3s Emergency Long-Press
            </button>
            <button type="button" className="hg-btn" disabled={busy} onClick={actions.onAcknowledgeEmergency}>
              Acknowledge Emergency (Silence Alarm)
            </button>
          </div>
        </div>

        {actions.onSimulateVoiceTurn ? (
          <form
            style={{ marginTop: "1rem", borderTop: "1px solid var(--hg-border)", paddingTop: "0.9rem" }}
            onSubmit={(e) => {
              e.preventDefault();
              actions.onSimulateVoiceTurn?.(voiceInput);
            }}
          >
            <strong className="hg-small">Voice-Only Child Turn (RAM Speech Pipeline Simulator)</strong>
            <div className="hg-actions" style={{ marginTop: "0.55rem", alignItems: "center" }}>
              <input
                className="hg-input"
                style={{ maxWidth: "300px" }}
                placeholder='e.g. "Yes, I have." or "No, not yet"'
                value={voiceInput}
                onChange={(e) => setVoiceInput(e.target.value)}
              />
              <button type="submit" className="hg-btn hg-btn-primary" disabled={busy}>
                Send Voice Response
              </button>
              <button
                type="button"
                className="hg-btn"
                disabled={busy}
                onClick={() => actions.onSimulateVoiceTurn?.("", { simulate_silence: true })}
              >
                Simulate Silence
              </button>
            </div>
          </form>
        ) : null}
      </section>

      <div className="hg-grid-2">
        {/* Raw System / FSM / SSE / SQLCipher */}
        <section className="hg-card" aria-label="Raw FSM and subsystem telemetry">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Internal Telemetry</p>
              <h2 className="hg-card-title">FSM, SSE, SQLCipher &amp; readiness</h2>
            </div>
          </div>
          <dl className="hg-kv">
            <dt>API polling status</dt>
            <dd><code>{connectionStatus.toUpperCase()}</code></dd>
            <dt>Raw FSM state</dt>
            <dd><code>{parentSnapshot?.fsm_state ?? safety?.fsm_state ?? session?.fsm_state ?? "IDLE"}</code></dd>
            <dt>Raw arrival_status</dt>
            <dd><code>{parentSnapshot?.arrival_status ?? session?.arrival_status ?? "NONE"}</code></dd>
            <dt>Session ID</dt>
            <dd>
              <code>
                {parentSnapshot?.session_id ?? session?.session_id ?? "None"}
                {parentSnapshot?.ended_at_utc ? " (completed)" : ""}
              </code>
            </dd>
            <dt>SSE stream</dt>
            <dd><code>{sseConnected ? "CONNECTED" : "STANDBY"}</code> {sseLastEvent ? `(${sseLastEvent})` : ""}</dd>
            <dt>SQLCipher database</dt>
            <dd><code>{readiness?.checks.database ?? "unknown"}</code> (ready={String(readiness?.database_ready ?? false)})</dd>
            <dt>Recovery gate</dt>
            <dd><code>{parentSnapshot?.recovery_gate_state ?? "unknown"}</code></dd>
            <dt>Mic state</dt>
            <dd><code>{parentSnapshot?.mic_state ?? "CAPTURE_INACTIVE"}</code></dd>
            <dt>Speech pipeline</dt>
            <dd><code>{readiness?.checks.speech_pipeline ?? "unknown"}</code></dd>
            <dt>LAN security check</dt>
            <dd><code>{readiness?.checks.lan_security ?? "unknown"}</code></dd>
          </dl>
        </section>

        {/* Adapter & Simulated Speech Output */}
        <section className="hg-card" aria-label="Adapter health and simulated audio output">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Adapters &amp; Speech Sim</p>
              <h2 className="hg-card-title">Door adapter &amp; static prompts</h2>
            </div>
          </div>
          <dl className="hg-kv">
            <dt>Adapter ID</dt>
            <dd><code>{door?.adapter_id ?? "simulator-door-1"}</code></dd>
            <dt>Door state</dt>
            <dd><code>{door?.door_state ?? "UNKNOWN"}</code> ({door?.health_state ?? readiness?.checks.door_adapter ?? "unknown"})</dd>
            <dt>Cooldown active</dt>
            <dd><code>{String(door?.active_session_cooldown ?? false)}</code></dd>
            <dt>Last heartbeat</dt>
            <dd><code>{door?.last_heartbeat_utc ?? "n/a"}</code></dd>
            <dt>Latest door event</dt>
            <dd>
              {door?.latest_door_event ? (
                <code>
                  {door.latest_door_event.event_type} · {door.latest_door_event.disposition} (
                  {door.latest_door_event.external_event_id})
                </code>
              ) : (
                "None"
              )}
            </dd>
          </dl>

          <div style={{ marginTop: "1rem", borderTop: "1px solid var(--hg-border)", paddingTop: "0.75rem" }}>
            <strong className="hg-small">Simulated Prompt Output (No Physical Speaker)</strong>
            {safety?.last_prompt ? (
              <p className="hg-small" style={{ marginTop: "0.35rem" }}>
                <code>[{safety.last_prompt.clip_id}]</code> ({safety.last_prompt.playback_mode}):{" "}
                &ldquo;{safety.last_prompt.message}&rdquo;
              </p>
            ) : (
              <p className="hg-small">No simulated prompts emitted yet.</p>
            )}
          </div>
        </section>
      </div>

      {/* Raw Debug Payload */}
      <section className="hg-card" aria-label="Raw API payload inspector">
        <details>
          <summary>Raw API JSON snapshots (debugging)</summary>
          <pre className="hg-code-pre">
            {JSON.stringify({ readiness, parentSnapshot, devSnapshot }, null, 2)}
          </pre>
        </details>
      </section>
    </div>
  );
}
