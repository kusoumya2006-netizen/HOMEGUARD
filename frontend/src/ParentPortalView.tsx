import { useState } from "react";
import type {
  ActiveParentSnapshot,
  ActiveParentStepView,
  AuditLogSummary,
  ParentAuthSession,
  RoutineDefinition,
  VerificationStatus,
} from "./types.ts";

export interface ParentPortalCallbacks {
  onLogin: (username: string, password: string, totpCode: string) => void;
  onStepUp: (password: string, totpCode: string) => void;
  onLogout: () => void;
  onRefresh: () => void;
  onConfirmArrival: (sessionId: string) => void;
  onOverrideStep: (
    sessionId: string,
    stepId: string,
    status: "PARENT_VERIFIED" | "UNVERIFIED",
  ) => void;
  onPauseSession: (sessionId: string) => void;
  onResumeSession: (sessionId: string) => void;
  onAckEmergency: (alertId: string) => void;
  onClearEmergency: (alertId: string) => void;
  onExportBackup: () => void;
  onAuthorizeRecovery: () => void;
  onAddStep: (payload: {
    routineId: string;
    step_id: string;
    step_order: number;
    title: string;
    prompt_template: string;
    verification_mode: VerificationStatus;
    sensor_id: string;
    expected_sensor_event: string;
    established_physical_fact: string;
  }) => void;
}

export interface ParentPortalViewProps {
  authSession: ParentAuthSession | null;
  snapshot: ActiveParentSnapshot | null;
  routines: RoutineDefinition[];
  auditLogs: AuditLogSummary[];
  sseConnected: boolean;
  sseLastEvent: string | null;
  busy: boolean;
  feedback: string | null;
  error: string | null;
  actions: ParentPortalCallbacks;
}

export function formatVerificationBadge(step: ActiveParentStepView): string {
  const status = step.verification_status ?? step.verification_mode;
  if (status === "SENSOR_VERIFIED") {
    return step.established_physical_fact
      ? `SENSOR_VERIFIED: ${step.established_physical_fact}`
      : "SENSOR_VERIFIED (Physical Fact Required)";
  }
  if (status === "PARENT_VERIFIED") {
    return "PARENT_VERIFIED";
  }
  if (status === "CHILD_REPORTED") {
    return "CHILD_REPORTED (Unverified)";
  }
  if (status === "DURATION_ELAPSED") {
    return "Timer Elapsed (Unverified Physical Completion)";
  }
  return "UNVERIFIED";
}

export function ParentPortalView({
  authSession,
  snapshot,
  routines,
  auditLogs,
  sseConnected,
  sseLastEvent,
  busy,
  feedback,
  error,
  actions,
}: ParentPortalViewProps) {
  const [username, setUsername] = useState("parent");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [stepUpPassword, setStepUpPassword] = useState("");
  const [stepUpTotp, setStepUpTotp] = useState("");

  const [newStepId, setNewStepId] = useState("step-custom-1");
  const [newStepOrder, setNewStepOrder] = useState("10");
  const [newStepTitle, setNewStepTitle] = useState("Hang Coat");
  const [newStepPrompt, setNewStepPrompt] = useState("Hang your coat on hook 1");
  const [newStepMode, setNewStepMode] = useState<VerificationStatus>("SENSOR_VERIFIED");
  const [sensorId, setSensorId] = useState("coat-hook-1");
  const [expectedSensorEvent, setExpectedSensorEvent] = useState("HOOK_LOADED");
  const [establishedFact, setEstablishedFact] = useState("coat_hook_contact_closed");

  const sessionId = snapshot?.session_id ?? null;
  const alertId = snapshot?.alert_id ?? "ram-alert";
  const isAdmin = authSession?.role === "ADMIN_PARENT";

  return (
    <section className="hg-panel" aria-label="Authenticated Parent Control Portal">
      <div className="hg-panel-header">
        <h2>Authenticated Parent Control Portal (/api/v1 + SSE)</h2>
        <div>
          <span className={`hg-pill ${sseConnected ? "hg-pill-ok" : "hg-pill-warn"}`}>
            {sseConnected ? "SSE Stream Connected" : "SSE Standby"}
          </span>
          {sseLastEvent ? <span className="hg-pill hg-pill-primary">{sseLastEvent}</span> : null}
        </div>
      </div>

      {feedback ? <div className="hg-feedback hg-feedback-ok">{feedback}</div> : null}
      {error ? <div className="hg-feedback hg-feedback-err">{error}</div> : null}

      {authSession === null ? (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            actions.onLogin(username, password, totpCode);
          }}
        >
          <p className="hg-subtitle">
            Sign in with Argon2id parent credentials (and TOTP code if enrolled) to manage arrival,
            routines, step-up safety clearance, backups, and storage recovery.
          </p>
          <div className="hg-form-grid">
            <input
              className="hg-input"
              aria-label="Username"
              placeholder="Username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
            <input
              className="hg-input"
              type="password"
              aria-label="Password"
              placeholder="Password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <input
              className="hg-input"
              aria-label="TOTP Code (optional)"
              placeholder="TOTP Code (if enrolled)"
              value={totpCode}
              onChange={(e) => setTotpCode(e.target.value)}
            />
            <button className="hg-btn hg-btn-primary" type="submit" disabled={busy}>
              Sign In
            </button>
          </div>
        </form>
      ) : (
        <div>
          <div className="hg-kv-grid">
            <div>
              <strong>Account:</strong> {authSession.username} ({authSession.role})
            </div>
            <div>
              <strong>Step-Up Window (&le;5m):</strong>{" "}
              {authSession.step_up_valid ? "VALID" : "EXPIRED — Re-verify below"}
            </div>
            <div>
              <strong>Mic Privacy State:</strong> {snapshot?.mic_state ?? "CAPTURE_INACTIVE"}
            </div>
            <div>
              <strong>Door Adapter Health:</strong> {snapshot?.door_adapter_health ?? "unknown"}
            </div>
            <div>
              <strong>FSM State:</strong> {snapshot?.fsm_state ?? "IDLE"}
            </div>
            <div>
              <strong>Arrival Status:</strong> {snapshot?.arrival_status ?? "NONE"}
            </div>
          </div>

          <div className="hg-actions-row">
            <button className="hg-btn hg-btn-subtle" type="button" onClick={actions.onRefresh} disabled={busy}>
              Refresh Parent State
            </button>
            {sessionId ? (
              <>
                <button
                  className="hg-btn hg-btn-primary"
                  type="button"
                  onClick={() => actions.onConfirmArrival(sessionId)}
                  disabled={busy}
                >
                  Confirm Arrival (PARENT_CONFIRMED)
                </button>
                {snapshot?.fsm_state === "PARENT_PAUSED" ? (
                  <button
                    className="hg-btn hg-btn-primary"
                    type="button"
                    onClick={() => actions.onResumeSession(sessionId)}
                    disabled={busy}
                  >
                    Resume Monitoring
                  </button>
                ) : (
                  <button
                    className="hg-btn hg-btn-warn"
                    type="button"
                    onClick={() => actions.onPauseSession(sessionId)}
                    disabled={busy}
                  >
                    Pause Monitoring (PARENT_PAUSED)
                  </button>
                )}
              </>
            ) : null}
            <button className="hg-btn hg-btn-subtle" type="button" onClick={actions.onLogout} disabled={busy}>
              Sign Out
            </button>
          </div>

          {snapshot?.storage_unavailable ? (
            <div className="hg-banner-storage-fault" role="alert">
              STORAGE UNAVAILABLE — EVENTS ARE NOT BEING DURABLY SAVED. Clear Emergency disabled
              until SQLCipher storage is healthy and reconciled.
            </div>
          ) : null}

          {snapshot?.emergency_active ? (
            <div className="hg-emergency-box">
              <h3>EMERGENCY_ACTIVE — Parent Controls</h3>
              <p>
                Preempted From: {snapshot.preempted_from_state ?? "UNKNOWN"} | Alarm Silenced:{" "}
                {snapshot.alarm_silenced ? "YES (RAM)" : "NO"} | Durable:{" "}
                {snapshot.durable_persisted ? "YES" : "RAM_ONLY"}
              </p>
              <div className="hg-actions-row">
                <button
                  className="hg-btn hg-btn-warn"
                  type="button"
                  onClick={() => actions.onAckEmergency(alertId)}
                  disabled={busy}
                >
                  Acknowledge &amp; Silence Alarm
                </button>
                <button
                  className="hg-btn hg-btn-danger"
                  type="button"
                  onClick={() => actions.onClearEmergency(alertId)}
                  disabled={busy || snapshot.storage_unavailable || !isAdmin || !authSession.step_up_valid}
                >
                  Clear Emergency (ADMIN_PARENT + Step-Up + Durable Audit)
                </button>
              </div>
            </div>
          ) : null}

          {snapshot && snapshot.steps.length > 0 && sessionId ? (
            <div>
              <h3>Live Routine Step Verification Provenance</h3>
              <table className="hg-table">
                <thead>
                  <tr>
                    <th>Step</th>
                    <th>Mode</th>
                    <th>Provenance Badge</th>
                    <th>Override</th>
                  </tr>
                </thead>
                <tbody>
                  {snapshot.steps.map((st) => (
                    <tr key={st.step_id}>
                      <td>
                        #{st.step_order} {st.title}
                      </td>
                      <td>{st.verification_mode}</td>
                      <td>{formatVerificationBadge(st)}</td>
                      <td>
                        <button
                          className="hg-btn hg-btn-primary"
                          type="button"
                          onClick={() =>
                            actions.onOverrideStep(sessionId, st.step_id, "PARENT_VERIFIED")
                          }
                          disabled={busy}
                        >
                          PARENT_VERIFIED
                        </button>{" "}
                        <button
                          className="hg-btn hg-btn-subtle"
                          type="button"
                          onClick={() => actions.onOverrideStep(sessionId, st.step_id, "UNVERIFIED")}
                          disabled={busy}
                        >
                          UNVERIFIED
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : null}

          {isAdmin ? (
            <>
              <h3>Step-Up Re-Authentication (&le;5 min TTL) &amp; Operational Recovery</h3>
              <div className="hg-form-grid">
                <input
                  className="hg-input"
                  type="password"
                  placeholder="Step-Up Password"
                  value={stepUpPassword}
                  onChange={(e) => setStepUpPassword(e.target.value)}
                />
                <input
                  className="hg-input"
                  placeholder="Step-Up TOTP (if enrolled)"
                  value={stepUpTotp}
                  onChange={(e) => setStepUpTotp(e.target.value)}
                />
                <button
                  className="hg-btn hg-btn-primary"
                  type="button"
                  onClick={() => actions.onStepUp(stepUpPassword, stepUpTotp)}
                  disabled={busy}
                >
                  Refresh 5m Step-Up
                </button>
                <button
                  className="hg-btn hg-btn-subtle"
                  type="button"
                  onClick={actions.onExportBackup}
                  disabled={busy || !authSession.step_up_valid}
                >
                  Export Encrypted Backup
                </button>
                <button
                  className="hg-btn hg-btn-warn"
                  type="button"
                  onClick={actions.onAuthorizeRecovery}
                  disabled={busy || !authSession.step_up_valid}
                >
                  Authorize Recovery ({snapshot?.recovery_gate_state ?? "NORMAL"})
                </button>
              </div>

              <h3>Routine Step Builder (Explicit SensorMapping Required for SENSOR_VERIFIED)</h3>
              <div className="hg-form-grid">
                <input
                  className="hg-input"
                  value={newStepId}
                  onChange={(e) => setNewStepId(e.target.value)}
                  placeholder="Step ID"
                />
                <input
                  className="hg-input"
                  value={newStepOrder}
                  onChange={(e) => setNewStepOrder(e.target.value)}
                  placeholder="Order"
                />
                <input
                  className="hg-input"
                  value={newStepTitle}
                  onChange={(e) => setNewStepTitle(e.target.value)}
                  placeholder="Title"
                />
                <input
                  className="hg-input"
                  value={newStepPrompt}
                  onChange={(e) => setNewStepPrompt(e.target.value)}
                  placeholder="Prompt"
                />
                <select
                  className="hg-input"
                  value={newStepMode}
                  onChange={(e) => setNewStepMode(e.target.value as VerificationStatus)}
                >
                  <option value="SENSOR_VERIFIED">SENSOR_VERIFIED</option>
                  <option value="CHILD_REPORTED">CHILD_REPORTED</option>
                  <option value="DURATION_ELAPSED">DURATION_ELAPSED</option>
                  <option value="PARENT_VERIFIED">PARENT_VERIFIED</option>
                  <option value="UNVERIFIED">UNVERIFIED</option>
                </select>
                {newStepMode === "SENSOR_VERIFIED" ? (
                  <>
                    <input
                      className="hg-input"
                      value={sensorId}
                      onChange={(e) => setSensorId(e.target.value)}
                      placeholder="sensor_id"
                    />
                    <input
                      className="hg-input"
                      value={expectedSensorEvent}
                      onChange={(e) => setExpectedSensorEvent(e.target.value)}
                      placeholder="expected_sensor_event"
                    />
                    <input
                      className="hg-input"
                      value={establishedFact}
                      onChange={(e) => setEstablishedFact(e.target.value)}
                      placeholder="established_physical_fact"
                    />
                  </>
                ) : null}
                <button
                  className="hg-btn hg-btn-primary"
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    actions.onAddStep({
                      routineId: routines[0]?.id ?? "routine-demo-arrival",
                      step_id: newStepId,
                      step_order: Number(newStepOrder) || 10,
                      title: newStepTitle,
                      prompt_template: newStepPrompt,
                      verification_mode: newStepMode,
                      sensor_id: sensorId,
                      expected_sensor_event: expectedSensorEvent,
                      established_physical_fact: establishedFact,
                    })
                  }
                >
                  Save Routine Step
                </button>
              </div>

              {auditLogs.length > 0 ? (
                <div>
                  <h3>Recent Immutable Audit Trail</h3>
                  <table className="hg-table">
                    <thead>
                      <tr>
                        <th>Timestamp</th>
                        <th>Actor</th>
                        <th>Action</th>
                        <th>Outcome</th>
                      </tr>
                    </thead>
                    <tbody>
                      {auditLogs.slice(0, 5).map((row) => (
                        <tr key={row.event_id}>
                          <td>{row.timestamp_utc}</td>
                          <td>
                            {row.actor_id} ({row.actor_role})
                          </td>
                          <td>{row.action}</td>
                          <td>{row.outcome}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : null}
            </>
          ) : null}
        </div>
      )}
    </section>
  );
}
