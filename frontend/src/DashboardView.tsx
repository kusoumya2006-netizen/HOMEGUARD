import type {
  ArrivalStatus,
  ConnectionStatus,
  DashboardSnapshot,
} from "./types.ts";

export interface DashboardActionCallbacks {
  onSimulateDoorOpen: () => void;
  onResetCooldown: () => void;
  onConfirmChild: () => void;
  onDismissArrival: () => void;
  onCompleteTask: () => void;
  onRequestHelp: () => void;
  onResolveHelp: () => void;
  onEscalateHelp: () => void;
  onTriggerEmergency: () => void;
  onAcknowledgeEmergency: () => void;
  onRefresh: () => void;
}

export interface DashboardViewProps {
  snapshot: DashboardSnapshot | null;
  connectionStatus: ConnectionStatus;
  connectionError: string | null;
  actionBusy: boolean;
  actionFeedback: string | null;
  actionError: string | null;
  actions: DashboardActionCallbacks;
}

const ALL_ARRIVAL_STATUSES: ReadonlyArray<{
  status: ArrivalStatus;
  title: string;
  subtitle: string;
}> = [
  {
    status: "DOOR_OPEN_DETECTED",
    title: "DOOR_OPEN_DETECTED",
    subtitle: "Door contact triggered; awaiting child self-confirmation",
  },
  {
    status: "CHILD_SELF_CONFIRMED",
    title: "CHILD_SELF_CONFIRMED (UNVERIFIED ID)",
    subtitle: "Unverified child check-in only — not biometric or parent verified",
  },
  {
    status: "PARENT_CONFIRMED",
    title: "PARENT_CONFIRMED",
    subtitle: "Authoritative parent verification recorded",
  },
  {
    status: "UNCONFIRMED_DISMISSED",
    title: "UNCONFIRMED_DISMISSED",
    subtitle: "Fail-closed dismissal/timeout — routine blocked",
  },
];

export function DashboardView({
  snapshot,
  connectionStatus,
  connectionError,
  actionBusy,
  actionFeedback,
  actionError,
  actions,
}: DashboardViewProps) {
  const session = snapshot?.session ?? null;
  const safety = snapshot?.safety ?? null;
  const door = snapshot?.door ?? null;
  const emergencyActive = safety?.emergency.active ?? false;
  const alarmSilenced = safety?.emergency.alarm_silenced ?? false;
  const storageUnavailable =
    (safety?.storage_unavailable ?? false) || (session?.degraded_mode ?? false);

  const effectiveFsm = safety?.fsm_state ?? session?.fsm_state ?? "IDLE";

  return (
    <div className="hg-shell">
      <header className="hg-header">
        <div>
          <span className="hg-badge hg-badge-dev">
            DEVELOPMENT / SIMULATOR DEMO ONLY (127.0.0.1)
          </span>
          <h1>HOMEGUARD AI — Local Parent Demo Dashboard</h1>
          <p className="hg-subtitle">
            Local appliance prototype with deterministic FSM &amp; SQLCipher persistence. No physical
            hardware, production speech, or external cloud calls.
          </p>
        </div>
        <div className="hg-connection-box">
          <span
            className={`hg-conn-pill hg-conn-${connectionStatus}`}
            data-testid="connection-status"
          >
            API: {connectionStatus.toUpperCase()}
          </span>
          <button
            type="button"
            className="hg-btn hg-btn-subtle"
            onClick={actions.onRefresh}
            disabled={actionBusy}
          >
            Refresh Now
          </button>
          {snapshot && <span className="hg-meta">Updated {snapshot.fetchedAtIso}</span>}
        </div>
      </header>

      {connectionStatus === "disconnected" && (
        <div className="hg-banner hg-banner-warn" role="alert">
          <strong>Backend Disconnected:</strong> Unable to reach local HOMEGUARD API (
          {connectionError ?? "connection lost"}). Polling will automatically retry.
        </div>
      )}

      {storageUnavailable && (
        <div className="hg-banner hg-banner-warn" role="alert">
          <strong>STORAGE UNAVAILABLE:</strong> Durable SQLCipher persistence is degraded. Routine
          execution and emergency clearance requiring durable AUDIT_LOGS remain blocked.
        </div>
      )}

      {emergencyActive && (
        <div className="hg-banner hg-banner-critical" role="alert">
          <div className="hg-banner-title">
            EMERGENCY_ACTIVE — Immediate Parent Attention Required
          </div>
          <div>
            {alarmSilenced
              ? "Alarm Silenced (RAM Only) — Emergency Remains Active until authenticated parent clearance & durable audit log."
              : "Emergency alarm active! Routine execution is preempted."}
          </div>
          {safety?.emergency.preempted_from_state && (
            <div className="hg-meta">
              Preempted from state: <strong>{safety.emergency.preempted_from_state}</strong> | Trigger:{" "}
              <strong>{safety.emergency.trigger_source ?? "LONG_PRESS_EMERGENCY"}</strong>
            </div>
          )}
        </div>
      )}

      {(actionError || actionFeedback) && (
        <div
          className={`hg-banner ${actionError ? "hg-banner-warn" : "hg-banner-info"}`}
          role="status"
        >
          {actionError ? `Action blocked: ${actionError}` : actionFeedback}
        </div>
      )}

      <main className="hg-grid">
        {/* A. Live system status */}
        <section className="hg-card" aria-label="Live system status">
          <h2>A. Live System Status</h2>
          <dl className="hg-kv">
            <dt>FSM State</dt>
            <dd>
              <span
                className={`hg-pill ${emergencyActive ? "hg-pill-critical" : "hg-pill-primary"}`}
              >
                {effectiveFsm}
              </span>
            </dd>
            <dt>Door State</dt>
            <dd>
              <strong>{door?.door_state ?? "UNKNOWN"}</strong> ({door?.health_state ?? "UNKNOWN"})
            </dd>
            <dt>Latest Door Event</dt>
            <dd>
              {door?.latest_door_event ? (
                <span>
                  <code>{door.latest_door_event.event_type}</code> ·{" "}
                  <span className="hg-pill hg-pill-neutral">
                    {door.latest_door_event.disposition}
                  </span>{" "}
                  ({door.latest_door_event.external_event_id})
                </span>
              ) : (
                "No door events recorded yet"
              )}
            </dd>
            <dt>Current Arrival Status</dt>
            <dd>
              <strong>{session?.arrival_status ?? "NONE"}</strong>{" "}
              {session?.arrival_status === "CHILD_SELF_CONFIRMED" && (
                <span className="hg-pill hg-pill-warn">UNVERIFIED ID</span>
              )}
            </dd>
            <dt>Current Session ID</dt>
            <dd>
              <code>{session?.session_id ?? "None (IDLE)"}</code>
            </dd>
            <dt>Current Routine Task</dt>
            <dd>{session?.current_step_title ?? "None active"}</dd>
            <dt>Routine Status</dt>
            <dd>
              <span className="hg-pill hg-pill-neutral">
                {(session?.routine_state ?? "idle").toUpperCase()}
              </span>
            </dd>
          </dl>
        </section>

        {/* B. Arrival status */}
        <section className="hg-card" aria-label="Arrival status">
          <h2>B. Arrival Confirmation Status</h2>
          <ul className="hg-state-list">
            {ALL_ARRIVAL_STATUSES.map((item) => {
              const isCurrent = session?.arrival_status === item.status;
              return (
                <li
                  key={item.status}
                  className={`hg-state-item ${isCurrent ? "hg-state-item-active" : ""}`}
                >
                  <div className="hg-state-title">
                    <span>{item.title}</span>
                    {isCurrent && <span className="hg-pill hg-pill-primary">CURRENT</span>}
                  </div>
                  <div className="hg-meta">{item.subtitle}</div>
                </li>
              );
            })}
          </ul>
        </section>

        {/* C. Routine progress */}
        <section className="hg-card" aria-label="Routine progress">
          <h2>C. Routine Progress ({session?.completed_steps.length ?? 0}/{session?.total_steps ?? 3})</h2>
          {session && session.routine_steps.length > 0 ? (
            <ol className="hg-task-list">
              {session.routine_steps.map((step) => (
                <li key={step.step_id} className={`hg-task-item hg-task-${step.status}`}>
                  <div className="hg-task-row">
                    <strong>
                      {step.step_order}. {step.title}
                    </strong>
                    <span className={`hg-pill hg-pill-task-${step.status}`}>
                      {step.status.toUpperCase()}
                    </span>
                  </div>
                  <div className="hg-meta">{step.prompt_template}</div>
                  {step.verification_status && (
                    <div className="hg-verification-line">
                      Provenance: <strong>{step.verification_status}</strong>
                      {step.verification_status === "CHILD_REPORTED" &&
                        " (Self-reported only — NOT sensor verified)"}
                    </div>
                  )}
                </li>
              ))}
            </ol>
          ) : (
            <p className="hg-meta">Loading configured demo tasks...</p>
          )}
        </section>

        {/* D. Safety & Audio feedback */}
        <section className="hg-card" aria-label="Safety and audio panel">
          <h2>D. Safety &amp; Simulated Audio Panel</h2>
          <dl className="hg-kv">
            <dt>Help Status</dt>
            <dd>
              {safety?.help_active ? (
                <span className="hg-pill hg-pill-warn">HELP_INTERRUPT (Paused)</span>
              ) : safety?.help_escalated ? (
                <span className="hg-pill hg-pill-warn">ESCALATED_HELP (Alert Sent)</span>
              ) : (
                "Inactive"
              )}
            </dd>
            <dt>Emergency Status</dt>
            <dd>
              {emergencyActive ? (
                <span className="hg-pill hg-pill-critical">EMERGENCY_ACTIVE</span>
              ) : (
                "Clear (Not Active)"
              )}
            </dd>
            <dt>Alarm Acknowledgement</dt>
            <dd>
              {emergencyActive
                ? alarmSilenced
                  ? "Silenced in RAM (Emergency Remains Active)"
                  : "Unacknowledged / Audible"
                : "No active alarm"}
            </dd>
            <dt>Storage Availability</dt>
            <dd>
              {storageUnavailable ? (
                <span className="hg-pill hg-pill-warn">UNAVAILABLE (Degraded)</span>
              ) : (
                <span className="hg-pill hg-pill-ok">SQLCipher Healthy</span>
              )}
            </dd>
          </dl>

          <div className="hg-audio-box">
            <div className="hg-audio-header">
              <strong>Simulated Prompt Output</strong>
              <span className="hg-pill hg-pill-neutral">SIMULATED (No Speaker Hardware)</span>
            </div>
            {safety?.last_prompt ? (
              <p className="hg-audio-latest">
                <code>[{safety.last_prompt.clip_id}]</code> ({safety.last_prompt.playback_mode}):{" "}
                &ldquo;{safety.last_prompt.message}&rdquo;
              </p>
            ) : (
              <p className="hg-meta">No simulated prompts emitted in this session yet.</p>
            )}
            {safety && safety.played_prompts.length > 1 && (
              <ul className="hg-prompt-history">
                {safety.played_prompts
                  .slice()
                  .reverse()
                  .slice(0, 5)
                  .map((p, idx) => (
                    <li key={`${p.clip_id}-${idx}`}>
                      <code>{p.clip_id}</code>: {p.message}
                    </li>
                  ))}
              </ul>
            )}
          </div>
        </section>

        {/* E. Development simulator controls */}
        <section className="hg-card hg-card-wide" aria-label="Development simulator controls">
          <h2>E. Development Simulator Controls</h2>
          <p className="hg-meta">
            All buttons invoke loopback <code>/dev/simulator/*</code> APIs directly. Disabled in{" "}
            <code>LOCAL_APPLIANCE</code>.
          </p>
          <div className="hg-controls-grid">
            <div className="hg-control-group">
              <h3>Arrival &amp; Door</h3>
              <button
                type="button"
                className="hg-btn hg-btn-primary"
                onClick={actions.onSimulateDoorOpen}
                disabled={actionBusy}
              >
                Simulate Door Opening
              </button>
              <button
                type="button"
                className="hg-btn"
                onClick={actions.onConfirmChild}
                disabled={actionBusy}
              >
                Simulate Child Confirmation
              </button>
              <button
                type="button"
                className="hg-btn"
                onClick={actions.onDismissArrival}
                disabled={actionBusy}
              >
                Simulate Adult Dismissal
              </button>
              <button
                type="button"
                className="hg-btn hg-btn-subtle"
                onClick={actions.onResetCooldown}
                disabled={actionBusy}
              >
                Reset 120s Demo Cooldown
              </button>
            </div>

            <div className="hg-control-group">
              <h3>Routine &amp; Help</h3>
              <button
                type="button"
                className="hg-btn hg-btn-primary"
                onClick={actions.onCompleteTask}
                disabled={actionBusy}
              >
                Complete Current Task
              </button>
              <button
                type="button"
                className="hg-btn"
                onClick={actions.onRequestHelp}
                disabled={actionBusy}
              >
                Request Help
              </button>
              <button
                type="button"
                className="hg-btn"
                onClick={actions.onResolveHelp}
                disabled={actionBusy}
              >
                Resolve Help
              </button>
              <button
                type="button"
                className="hg-btn"
                onClick={actions.onEscalateHelp}
                disabled={actionBusy}
              >
                Trigger Help Escalation
              </button>
            </div>

            <div className="hg-control-group">
              <h3>Emergency Fast Path</h3>
              <button
                type="button"
                className="hg-btn hg-btn-danger"
                onClick={actions.onTriggerEmergency}
                disabled={actionBusy}
              >
                Trigger 3s Emergency Long-Press
              </button>
              <button
                type="button"
                className="hg-btn hg-btn-warn"
                onClick={actions.onAcknowledgeEmergency}
                disabled={actionBusy}
              >
                Acknowledge Emergency (Silence Alarm)
              </button>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}
