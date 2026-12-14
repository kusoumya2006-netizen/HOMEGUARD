import { useState } from "react";
import { describeVerificationProvenance, formatLocalTime } from "./formatters.ts";
import type {
  ArchitectureModuleItem,
  ExperienceArchitectureResponse,
  ExperienceDemoState,
} from "./types.ts";

export interface ExperienceCentreViewProps {
  demoState: ExperienceDemoState | null;
  architecture: ExperienceArchitectureResponse | null;
  busy: boolean;
  onRunDemoAction: (action: string, utterance?: string) => void;
  onOpenGuide: (opts?: { presentationMode?: boolean; initialQuestion?: string }) => void;
}

type ExperienceSubTab = "demo" | "hardware_lab" | "architecture" | "learning" | "insights";

export function ExperienceCentreView({
  demoState,
  architecture,
  busy,
  onRunDemoAction,
  onOpenGuide,
}: ExperienceCentreViewProps) {
  const [subTab, setSubTab] = useState<ExperienceSubTab>("demo");
  const [learningMode, setLearningMode] = useState<"beginner" | "technical">("beginner");
  const [selectedModuleId, setSelectedModuleId] = useState<string>("door_adapter");
  const [voiceInput, setVoiceInput] = useState("yes I finished it");

  const modules = architecture?.modules ?? [];
  const selectedModule: ArchitectureModuleItem | null =
    modules.find((m) => m.id === selectedModuleId) ?? modules[0] ?? null;

  const isPaused = Boolean(demoState?.paused_by_user);
  const fsmState = demoState?.fsm_state ?? "IDLE";
  const doorOnline = demoState?.door_adapter.connected ?? true;

  return (
    <div className="hg-stack">
      <section className="hg-card hg-exp-hero" aria-label="Experience Centre header">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Interactive Sandbox &amp; Explorer</p>
            <h2 className="hg-card-title">HOMEGUARD Experience Centre</h2>
            <p className="hg-small" style={{ marginTop: "0.3rem" }}>
              Explore the complete arrival-to-routine-to-safety workflow using an{" "}
              <strong>isolated temporary SQLCipher sandbox</strong>. Household records remain
              untouched.
            </p>
          </div>
          <div className="hg-actions" style={{ marginTop: 0 }}>
            <button
              type="button"
              className="hg-btn hg-btn-primary"
              onClick={() => onOpenGuide({ presentationMode: true })}
            >
              Client Presentation Mode
            </button>
            <button
              type="button"
              className="hg-btn"
              onClick={() =>
                onOpenGuide({
                  presentationMode: false,
                  initialQuestion: "Show me how HOMEGUARD handles a child arriving home.",
                })
              }
            >
              Ask HOMEGUARD Guide
            </button>
          </div>
        </div>

        <div className="hg-subtabs" role="tablist" aria-label="Experience Centre sections">
          {(
            [
              { id: "demo", label: "Live Product Demo" },
              { id: "hardware_lab", label: "Virtual Hardware Lab" },
              { id: "architecture", label: "How HOMEGUARD Works" },
              { id: "learning", label: "Learning Centre" },
              { id: "insights", label: "System Insights" },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={subTab === item.id}
              className={`hg-subtab-btn ${subTab === item.id ? "hg-subtab-btn-active" : ""}`}
              onClick={() => setSubTab(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </section>

      {subTab === "demo" ? (
        <div className="hg-grid-2">
          <section className="hg-card" aria-label="Live Product Demo controls">
            <div className="hg-card-header">
              <div>
                <p className="hg-eyebrow">Isolated Simulation Controls</p>
                <h3 className="hg-card-title">Step through arrival &amp; safety</h3>
              </div>
              <span className="hg-badge">
                {isPaused ? "Demo paused" : `FSM: ${fsmState}`}
              </span>
            </div>

            <div className="hg-banner hg-banner-info" style={{ marginBottom: "0.85rem" }}>
              <div>
                <strong>Recommended next step:</strong>{" "}
                {demoState?.recommended_next_action.label ?? "Simulate Front Door Opening"}
              </div>
              <button
                type="button"
                className="hg-btn hg-btn-primary hg-btn-sm"
                disabled={busy || isPaused}
                onClick={() =>
                  onRunDemoAction(
                    demoState?.recommended_next_action.action ?? "door_open",
                  )
                }
              >
                Run Next Step
              </button>
            </div>

            <div className="hg-exp-control-group">
              <p className="hg-small">
                <strong>Arrival &amp; Verification</strong>
              </p>
              <div className="hg-actions">
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused}
                  onClick={() => onRunDemoAction("door_open")}
                >
                  1. Door Open
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused || fsmState !== "ARRIVAL_CONFIRMATION"}
                  onClick={() => onRunDemoAction("child_checkin")}
                >
                  2. Child Check-In (Unverified)
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm hg-btn-primary"
                  disabled={
                    busy ||
                    isPaused ||
                    !demoState?.session_id ||
                    demoState?.identity_verified
                  }
                  onClick={() => onRunDemoAction("parent_verify")}
                >
                  3. Parent Confirm Arrival
                </button>
              </div>
            </div>

            <div className="hg-exp-control-group">
              <p className="hg-small">
                <strong>Routine &amp; Voice Pipeline</strong>
              </p>
              <div className="hg-exp-inline-form">
                <input
                  className="hg-input"
                  aria-label="Simulated child voice phrase"
                  value={voiceInput}
                  onChange={(e) => setVoiceInput(e.target.value)}
                  placeholder="e.g. yes I finished it"
                />
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused || !demoState?.current_step_id}
                  onClick={() => onRunDemoAction("voice_turn", voiceInput)}
                >
                  Speak Reply (CHILD_REPORTED)
                </button>
              </div>
              <div className="hg-actions" style={{ marginTop: "0.55rem" }}>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused || !demoState?.current_step_id}
                  onClick={() => onRunDemoAction("parent_verify_task")}
                >
                  Verify Step as Parent
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused || !demoState?.current_step_id}
                  onClick={() => onRunDemoAction("duration_elapsed_step")}
                >
                  Simulate Timer Elapsed
                </button>
              </div>
            </div>

            <div className="hg-exp-control-group">
              <p className="hg-small">
                <strong>Help, Emergency &amp; Adapter Faults</strong>
              </p>
              <div className="hg-actions">
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused || !demoState?.session_id || Boolean(demoState?.help_active)}
                  onClick={() => onRunDemoAction("request_help")}
                >
                  Request Help
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused || !demoState?.help_active}
                  onClick={() => onRunDemoAction("resolve_help")}
                >
                  Resolve Help
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm hg-btn-danger-outline"
                  disabled={busy || isPaused || Boolean(demoState?.emergency_active)}
                  onClick={() => onRunDemoAction("trigger_emergency")}
                >
                  Trigger Emergency
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused || !demoState?.emergency_active || Boolean(demoState?.alarm_silenced)}
                  onClick={() => onRunDemoAction("acknowledge_emergency")}
                >
                  Ack Alarm
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm hg-btn-primary"
                  disabled={busy || isPaused || !demoState?.emergency_active}
                  onClick={() => onRunDemoAction("clear_emergency")}
                >
                  Parent Clear Emergency
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused}
                  onClick={() =>
                    onRunDemoAction(doorOnline ? "disconnect_adapter" : "heartbeat_adapter")
                  }
                >
                  {doorOnline ? "Disconnect Door Adapter" : "Send Door Heartbeat"}
                </button>
              </div>
            </div>

            <div className="hg-exp-control-group" style={{ borderBottom: "none", paddingBottom: 0 }}>
              <div className="hg-actions">
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy}
                  onClick={() => onRunDemoAction(isPaused ? "resume_demo" : "pause_demo")}
                >
                  {isPaused ? "Resume Demo" : "Pause Demo"}
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy}
                  onClick={() => onRunDemoAction("restart_demo")}
                >
                  Restart Workflow
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy}
                  onClick={() => onRunDemoAction("reset")}
                >
                  Reset Sandbox DB
                </button>
              </div>
            </div>
          </section>

          <div className="hg-stack">
            <section className="hg-card" aria-label="Decision transparency panel">
              <div className="hg-card-header">
                <div>
                  <p className="hg-eyebrow">What Just Happened &amp; Why</p>
                  <h3 className="hg-card-title">
                    {demoState?.current_stage?.title ?? "Ready for simulation"}
                  </h3>
                </div>
                <span
                  className={`hg-badge ${
                    demoState?.emergency_active
                      ? "hg-badge-danger"
                      : demoState?.identity_verified
                        ? "hg-badge-ok"
                        : "hg-badge-warn"
                  }`}
                >
                  {demoState?.identity_verified
                    ? "Identity Verified"
                    : demoState?.arrival_status ?? "No Active Session"}
                </span>
              </div>

              {demoState?.current_stage ? (
                <dl className="hg-kv">
                  <dt>What happened</dt>
                  <dd>{demoState.current_stage.what_happened}</dd>
                  <dt>Component</dt>
                  <dd>
                    <code>{demoState.current_stage.component}</code>
                  </dd>
                  <dt>State change</dt>
                  <dd>{demoState.current_stage.state_change}</dd>
                  <dt>Why this decision</dt>
                  <dd>{demoState.current_stage.why_decision}</dd>
                  <dt>What happens next</dt>
                  <dd>{demoState.current_stage.next_step}</dd>
                </dl>
              ) : (
                <p className="hg-muted">
                  Run a workflow step on the left to inspect HOMEGUARD&apos;s deterministic decision
                  path.
                </p>
              )}
            </section>

            <section className="hg-card" aria-label="Demo routine progress">
              <div className="hg-card-header">
                <div>
                  <p className="hg-eyebrow">Isolated Routine State</p>
                  <h3 className="hg-card-title">Task steps &amp; honest provenance</h3>
                </div>
                <span className="hg-badge">
                  Adapter: {demoState?.door_adapter.health_state ?? "HEALTHY"}
                </span>
              </div>

              <div className="hg-task-stack">
                {(demoState?.routine_steps ?? []).map((step) => {
                  const prov = describeVerificationProvenance({
                    verification_mode: step.verification_mode,
                    verification_status: step.verification_status,
                    established_physical_fact: null,
                  });
                  return (
                    <div key={step.step_id} className="hg-health-row">
                      <div>
                        <strong>
                          {step.step_order}. {step.title}
                        </strong>
                        <p className="hg-small">{prov.description}</p>
                      </div>
                      <span
                        className={`hg-badge ${
                          step.verification_status === "PARENT_VERIFIED" ||
                          step.verification_status === "SENSOR_VERIFIED"
                            ? "hg-badge-ok"
                            : step.status === "completed"
                              ? "hg-badge-warn"
                              : ""
                        }`}
                      >
                        {step.status === "completed"
                          ? prov.label
                          : step.status === "active"
                            ? "Active"
                            : "Pending"}
                      </span>
                    </div>
                  );
                })}
              </div>
            </section>
          </div>
        </div>
      ) : null}

      {subTab === "hardware_lab" ? (
        <div className="hg-stack">
          <div className="hg-banner" role="status">
            <div>
              <span className="hg-badge hg-badge-warn" style={{ marginRight: "0.5rem" }}>
                SIMULATED ONLY
              </span>
              <span>
                {demoState?.hardware_lab?.notice ??
                  "Software-only Aiphone JQ-1ME and SwitchBot simulations. Zero physical hardware communication."}
              </span>
            </div>
            <span className="hg-badge">FSM: {fsmState}</span>
          </div>

          <div className="hg-grid-2">
            {/* Virtual Aiphone JQ-1ME (Separate from DoorAdapterPort & Arrival FSM) */}
            <section className="hg-card" aria-label="Virtual Aiphone JQ-1ME simulator">
              <div className="hg-card-header">
                <div>
                  <p className="hg-eyebrow">SIMULATED · Intercom Boundary</p>
                  <h3 className="hg-card-title">Aiphone JQ-1ME (Software Only)</h3>
                </div>
                <span
                  className={`hg-badge ${
                    demoState?.hardware_lab?.aiphone.state === "UNAVAILABLE"
                      ? "hg-badge-danger"
                      : demoState?.hardware_lab?.aiphone.state === "INCOMING_CALL" ||
                          demoState?.hardware_lab?.aiphone.state === "ACCEPTED"
                        ? "hg-badge-warn"
                        : "hg-badge-ok"
                  }`}
                >
                  SIMULATED: {demoState?.hardware_lab?.aiphone.state ?? "IDLE"}
                </span>
              </div>

              <dl className="hg-kv">
                <dt>Isolation boundary</dt>
                <dd>Intercom events stay separate from DoorAdapterPort and Arrival FSM.</dd>
                <dt>Last intercom event</dt>
                <dd>
                  {demoState?.hardware_lab?.aiphone.last_event_utc
                    ? formatLocalTime(demoState.hardware_lab.aiphone.last_event_utc)
                    : "No events yet"}
                </dd>
              </dl>

              <div className="hg-actions">
                <button
                  type="button"
                  className="hg-btn hg-btn-sm hg-btn-primary"
                  disabled={
                    busy ||
                    isPaused ||
                    demoState?.hardware_lab?.aiphone.state === "UNAVAILABLE"
                  }
                  onClick={() => onRunDemoAction("aiphone_incoming_call")}
                >
                  Incoming Call
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={
                    busy ||
                    isPaused ||
                    demoState?.hardware_lab?.aiphone.state !== "INCOMING_CALL"
                  }
                  onClick={() => onRunDemoAction("aiphone_accept")}
                >
                  Accept Call
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={
                    busy ||
                    isPaused ||
                    (demoState?.hardware_lab?.aiphone.state !== "INCOMING_CALL" &&
                      demoState?.hardware_lab?.aiphone.state !== "ACCEPTED")
                  }
                  onClick={() => onRunDemoAction("aiphone_end")}
                >
                  End Call
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm hg-btn-danger-outline"
                  disabled={
                    busy ||
                    isPaused ||
                    demoState?.hardware_lab?.aiphone.state === "UNAVAILABLE"
                  }
                  onClick={() => onRunDemoAction("aiphone_unavailable")}
                >
                  Mark Unavailable
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={
                    busy ||
                    isPaused ||
                    demoState?.hardware_lab?.aiphone.state !== "UNAVAILABLE"
                  }
                  onClick={() => onRunDemoAction("aiphone_recover")}
                >
                  Recover Station
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused}
                  onClick={() => onRunDemoAction("aiphone_reset_idle")}
                >
                  Idle
                </button>
              </div>
            </section>

            {/* Virtual SwitchBot Lock & Door Sensor (Connected to DoorAdapterPort & Arrival FSM) */}
            <section className="hg-card" aria-label="Virtual SwitchBot simulator">
              <div className="hg-card-header">
                <div>
                  <p className="hg-eyebrow">SIMULATED · DoorAdapterPort</p>
                  <h3 className="hg-card-title">SwitchBot Lock &amp; Door Sensor</h3>
                </div>
                <span
                  className={`hg-badge ${
                    demoState?.hardware_lab?.switchbot.connected ?? doorOnline
                      ? "hg-badge-ok"
                      : "hg-badge-danger"
                  }`}
                >
                  SIMULATED: {demoState?.hardware_lab?.switchbot.health_state ?? (doorOnline ? "HEALTHY" : "OFFLINE")}
                </span>
              </div>

              <dl className="hg-kv">
                <dt>Lock / Door state</dt>
                <dd>
                  {demoState?.hardware_lab?.switchbot.lock_state ?? "LOCKED"} ·{" "}
                  {demoState?.hardware_lab?.switchbot.door_state ?? "CLOSED"}
                </dd>
                <dt>Connectivity</dt>
                <dd>
                  {(demoState?.hardware_lab?.switchbot.connected ?? doorOnline)
                    ? "Connected via DoorAdapterPort"
                    : `Disconnected (${demoState?.hardware_lab?.switchbot.last_error_code ?? "OFFLINE"})`}
                </dd>
                <dt>Arrival FSM state</dt>
                <dd>{fsmState}</dd>
              </dl>

              <div className="hg-actions">
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused}
                  onClick={() => onRunDemoAction("switchbot_lock")}
                >
                  Lock
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused}
                  onClick={() => onRunDemoAction("switchbot_unlock")}
                >
                  Unlock
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm hg-btn-primary"
                  disabled={busy || isPaused}
                  onClick={() => onRunDemoAction("switchbot_door_open")}
                >
                  Door Open (FSM)
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused}
                  onClick={() => onRunDemoAction("switchbot_door_close")}
                >
                  Door Close
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm hg-btn-danger-outline"
                  disabled={busy || isPaused}
                  onClick={() => onRunDemoAction("switchbot_disconnect")}
                >
                  Disconnect
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm hg-btn-danger-outline"
                  disabled={busy || isPaused}
                  onClick={() => onRunDemoAction("switchbot_heartbeat_timeout")}
                >
                  Heartbeat Timeout
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy || isPaused}
                  onClick={() => onRunDemoAction("switchbot_recover")}
                >
                  Recover Heartbeat
                </button>
              </div>
            </section>
          </div>

          <section className="hg-card" aria-label="Virtual Hardware Lab event trace">
            <div className="hg-card-header">
              <div>
                <p className="hg-eyebrow">SIMULATED Hardware Trace</p>
                <h3 className="hg-card-title">Source, adapter status, processing &amp; FSM transitions</h3>
              </div>
              <span className="hg-badge">All events SIMULATED</span>
            </div>

            {(demoState?.hardware_lab?.events ?? []).length === 0 ? (
              <p className="hg-muted">
                Trigger an Aiphone or SwitchBot action above to inspect the virtual hardware event
                trace.
              </p>
            ) : (
              <div className="hg-task-stack">
                {(demoState?.hardware_lab?.events ?? []).map((ev) => (
                  <div key={ev.id} className="hg-health-row">
                    <div>
                      <span className="hg-badge hg-badge-warn" style={{ marginRight: "0.45rem" }}>
                        SIMULATED
                      </span>
                      <strong>{ev.event_source}</strong>{" "}
                      <span className="hg-small">· Adapter: {ev.adapter_status}</span>
                      <p className="hg-small" style={{ marginTop: "0.2rem" }}>
                        Result: {ev.processing_result} · FSM: <code>{ev.fsm_transition}</code>
                      </p>
                    </div>
                    <span className="hg-small">{formatLocalTime(ev.timestamp_utc)}</span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      ) : null}

      {subTab === "architecture" ? (
        <div className="hg-stack">
          <section className="hg-card" aria-label="Interactive architecture diagram">
            <div className="hg-card-header">
              <div>
                <p className="hg-eyebrow">System Architecture Explorer</p>
                <h3 className="hg-card-title">Click any module to inspect boundaries &amp; contracts</h3>
              </div>
              <span className="hg-badge">100% Local-First</span>
            </div>

            <div className="hg-arch-diagram" role="list" aria-label="Architecture layers">
              {modules.map((mod) => (
                <button
                  key={mod.id}
                  type="button"
                  className={`hg-arch-node ${
                    selectedModule?.id === mod.id ? "hg-arch-node-selected" : ""
                  }`}
                  onClick={() => setSelectedModuleId(mod.id)}
                >
                  <span className="hg-eyebrow">{mod.layer}</span>
                  <strong>{mod.title}</strong>
                  <span className="hg-small">{mod.status}</span>
                </button>
              ))}
            </div>

            {selectedModule ? (
              <div className="hg-exp-detail-box" style={{ marginTop: "1rem" }}>
                <div className="hg-card-header">
                  <h4 className="hg-card-title">{selectedModule.title}</h4>
                  <span className="hg-badge">{selectedModule.status}</span>
                </div>
                <dl className="hg-kv">
                  <dt>Overview</dt>
                  <dd>{selectedModule.beginner_summary}</dd>
                  <dt>Technical implementation</dt>
                  <dd>{selectedModule.technical_summary}</dd>
                  <dt>Safety boundary</dt>
                  <dd>{selectedModule.safety_boundary}</dd>
                  <dt>Source modules</dt>
                  <dd>{selectedModule.source_files.join(" · ")}</dd>
                </dl>
              </div>
            ) : null}

            <p className="hg-small" style={{ marginTop: "0.85rem" }}>
              {architecture?.physical_hardware_note}
            </p>
          </section>
        </div>
      ) : null}

      {subTab === "learning" ? (
        <section className="hg-card" aria-label="Learning Centre">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Interactive Learning Centre</p>
              <h3 className="hg-card-title">Understand every HOMEGUARD component</h3>
            </div>
            <div className="hg-actions" style={{ marginTop: 0 }}>
              <button
                type="button"
                className={`hg-btn hg-btn-sm ${learningMode === "beginner" ? "hg-btn-primary" : ""}`}
                onClick={() => setLearningMode("beginner")}
              >
                Beginner View
              </button>
              <button
                type="button"
                className={`hg-btn hg-btn-sm ${learningMode === "technical" ? "hg-btn-primary" : ""}`}
                onClick={() => setLearningMode("technical")}
              >
                Technical View
              </button>
            </div>
          </div>

          <div className="hg-grid-2">
            {modules.map((mod) => (
              <article key={mod.id} className="hg-step-card">
                <div className="hg-card-header">
                  <strong>{mod.title}</strong>
                  <span className="hg-badge">{mod.status}</span>
                </div>
                <p style={{ margin: "0.45rem 0" }}>
                  {learningMode === "beginner" ? mod.beginner_summary : mod.technical_summary}
                </p>
                <dl className="hg-kv">
                  <dt>Why it exists</dt>
                  <dd>{mod.why_exists}</dd>
                  <dt>Interactions</dt>
                  <dd>{mod.interactions}</dd>
                  <dt>Real example</dt>
                  <dd>{mod.real_example}</dd>
                  <dt>Safety rule</dt>
                  <dd>{mod.safety_boundary}</dd>
                </dl>
              </article>
            ))}
          </div>
        </section>
      ) : null}

      {subTab === "insights" ? (
        <div className="hg-grid-2">
          <section className="hg-card" aria-label="System Insights FSM and timeline">
            <div className="hg-card-header">
              <div>
                <p className="hg-eyebrow">Read-Only Sandbox Explorer</p>
                <h3 className="hg-card-title">FSM transitions &amp; event timeline</h3>
              </div>
              <span className="hg-badge">Zero secrets / zero raw audio</span>
            </div>

            <div className="hg-task-stack">
              {(demoState?.stage_history ?? [])
                .slice()
                .reverse()
                .map((item) => (
                  <div key={`${item.index}-${item.stage_key}`} className="hg-health-row">
                    <div>
                      <strong>
                        #{item.index} · {item.title}
                      </strong>
                      <p className="hg-small">
                        {item.state_change} · {item.component}
                      </p>
                    </div>
                    <span className="hg-small">{formatLocalTime(item.timestamp_utc)}</span>
                  </div>
                ))}
            </div>
          </section>

          <section className="hg-card" aria-label="Sanitized audit insights">
            <div className="hg-card-header">
              <div>
                <p className="hg-eyebrow">Isolated Audit Explanations</p>
                <h3 className="hg-card-title">Verification &amp; safety log trail</h3>
              </div>
            </div>

            {(demoState?.audit_insights ?? []).length === 0 ? (
              <p className="hg-muted">
                Run actions in the Live Product Demo tab to generate sanitized sandbox audit
                records.
              </p>
            ) : (
              <div className="hg-task-stack">
                {(demoState?.audit_insights ?? []).map((audit) => (
                  <div key={audit.event_id} className="hg-health-row">
                    <div>
                      <strong>{audit.action}</strong>{" "}
                      <span className="hg-small">· {audit.actor_role}</span>
                      <p className="hg-small">{audit.explanation}</p>
                    </div>
                    <span className="hg-badge">{audit.outcome}</span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      ) : null}
    </div>
  );
}
