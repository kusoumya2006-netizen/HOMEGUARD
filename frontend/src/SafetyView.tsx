import { useState } from "react";
import { describeFsmState } from "./formatters.ts";
import type {
  ActiveParentSnapshot,
  ContextEvaluationSummaryView,
  ParentAuthSession,
} from "./types.ts";

export interface SafetyViewProps {
  authSession: ParentAuthSession;
  snapshot: ActiveParentSnapshot | null;
  intelligenceContext?: ContextEvaluationSummaryView | null;
  busy: boolean;
  stale?: boolean;
  onAckEmergency: (alertId: string) => void;
  onClearEmergency: (alertId: string) => void;
  onAuthorizeRecovery: () => void;
  onDecideAction?: (actionId: string, decision: "APPROVE" | "REJECT") => void;
  onDecideException?: (
    exceptionId: string,
    decision: "ACKNOWLEDGED" | "RESOLVED" | "DISMISSED",
    note?: string,
  ) => void;
  onStepUp: (password: string, totpCode: string) => void;
  onOpenActivity?: () => void;
}

export function SafetyView({
  authSession,
  snapshot,
  intelligenceContext = null,
  busy,
  stale = false,
  onAckEmergency,
  onClearEmergency,
  onAuthorizeRecovery,
  onDecideAction,
  onDecideException,
  onStepUp,
  onOpenActivity,
}: SafetyViewProps) {
  const [confirmClear, setConfirmClear] = useState(false);
  const [stepUpPassword, setStepUpPassword] = useState("");
  const [stepUpTotp, setStepUpTotp] = useState("");

  const isAdmin = authSession.role === "ADMIN_PARENT";
  const emergencyActive = Boolean(snapshot?.emergency_active);
  const storageUnavailable = Boolean(snapshot?.storage_unavailable);
  const alertId = snapshot?.alert_id ?? "ram-alert";
  const recoveryNeeded = Boolean(
    snapshot?.degraded_mode ||
      storageUnavailable ||
      (snapshot?.recovery_gate_state &&
        snapshot.recovery_gate_state !== "NORMAL_OPERATION" &&
        snapshot.recovery_gate_state !== "SESSION_RECONCILIATION_COMPLETE"),
  );

  return (
    <div className="hg-stack">
      {/* Emergency Center */}
      <section
        className={`hg-card ${emergencyActive ? "hg-card-critical" : ""}`}
        aria-label="Emergency status and parent clearance"
      >
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Emergency Protection</p>
            <h2 className="hg-card-title">
              {emergencyActive
                ? "Emergency alert active — parent action required"
                : "No active emergency"}
            </h2>
          </div>
          <span className={`hg-badge ${emergencyActive ? "hg-badge-critical" : stale ? "hg-badge-warn" : "hg-badge-ok"}`}>
            {emergencyActive ? "Active" : stale ? "Cached (offline)" : "Clear"}
          </span>
        </div>

        {emergencyActive ? (
          <>
            <dl className="hg-kv">
              <dt>Alarm status</dt>
              <dd>
                {snapshot?.alarm_silenced
                  ? "Silenced locally in memory (emergency remains active)"
                  : "Sounding locally"}
              </dd>
              <dt>Interrupted during</dt>
              <dd>{describeFsmState(snapshot?.preempted_from_state)}</dd>
              <dt>Audit record</dt>
              <dd>
                {snapshot?.durable_persisted
                  ? "Recorded in encrypted audit log"
                  : "Memory only while storage is unavailable"}
              </dd>
            </dl>

            <div className="hg-actions">
              <button
                type="button"
                className="hg-btn"
                disabled={busy || Boolean(snapshot?.alarm_silenced)}
                onClick={() => onAckEmergency(alertId)}
              >
                {snapshot?.alarm_silenced ? "Alarm already silenced" : "Acknowledge & silence alarm"}
              </button>

              {isAdmin ? (
                <button
                  type="button"
                  className="hg-btn hg-btn-danger"
                  disabled={busy || storageUnavailable || !authSession.step_up_valid}
                  onClick={() => setConfirmClear(true)}
                >
                  Clear emergency
                </button>
              ) : null}
            </div>

            {!isAdmin ? (
              <p className="hg-small" style={{ marginTop: "0.75rem" }}>
                Clearing an emergency requires an Admin Parent account. Caregivers may silence the alarm only.
              </p>
            ) : null}

            {storageUnavailable ? (
              <p className="hg-small" style={{ marginTop: "0.75rem", color: "#7f1d1d" }}>
                Emergency clearance is blocked until encrypted storage recovers so the parent clearance
                can be permanently recorded in the audit log.
              </p>
            ) : null}

            {confirmClear && !storageUnavailable && isAdmin && authSession.step_up_valid ? (
              <div className="hg-confirm-box" role="region" aria-label="Confirm clearing emergency">
                <strong>Confirm clearing this emergency</strong>
                <p className="hg-muted" style={{ marginTop: "0.25rem" }}>
                  This permanently logs your parent clearance in the audit log and returns HOMEGUARD
                  to normal standby.
                </p>
                <div className="hg-actions">
                  <button
                    type="button"
                    className="hg-btn hg-btn-danger"
                    disabled={busy}
                    onClick={() => {
                      setConfirmClear(false);
                      onClearEmergency(alertId);
                    }}
                  >
                    Yes, clear emergency now
                  </button>
                  <button
                    type="button"
                    className="hg-btn"
                    onClick={() => setConfirmClear(false)}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            ) : null}
          </>
        ) : (
          <p className="hg-muted">
            Holding the physical emergency button or triggering safety phrases bypasses routine prompts
            immediately and alerts parents even if storage or local speech models are offline.
          </p>
        )}
      </section>

      <div className="hg-grid-2">
        {/* Help Requests */}
        <section
          className={`hg-card ${snapshot?.help_active || snapshot?.help_escalated ? "hg-card-attention" : ""}`}
          aria-label="Help requests"
        >
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Child Help</p>
              <h2 className="hg-card-title">
                {snapshot?.help_escalated
                  ? "Unresolved help escalated"
                  : snapshot?.help_active
                    ? "Help pause active"
                    : "No open help requests"}
              </h2>
            </div>
            <span
              className={`hg-badge ${
                snapshot?.help_escalated || snapshot?.help_active ? "hg-badge-warn" : "hg-badge-ok"
              }`}
            >
              {snapshot?.help_escalated
                ? "Escalated"
                : snapshot?.help_active
                  ? "Paused"
                  : "Clear"}
            </span>
          </div>
          <p className="hg-muted">
            {snapshot?.help_escalated
              ? "Your child asked for help and the request stayed open past the check-in timeout."
              : snapshot?.help_active
                ? "Routine prompts are gently paused while your child takes a moment."
                : "When a child asks for help, routine reminders pause automatically."}
          </p>
        </section>

        {/* Storage & Recovery */}
        <section
          className={`hg-card ${recoveryNeeded ? "hg-card-attention" : ""}`}
          aria-label="Storage and recovery health"
        >
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Storage &amp; Recovery</p>
              <h2 className="hg-card-title">
                {recoveryNeeded ? "Recovery authorization needed" : "Encrypted storage healthy"}
              </h2>
            </div>
            <span className={`hg-badge ${recoveryNeeded ? "hg-badge-warn" : "hg-badge-ok"}`}>
              {recoveryNeeded ? "Attention" : "Healthy"}
            </span>
          </div>
          <p className="hg-muted">
            {recoveryNeeded
              ? "Even after storage becomes writable again, an Admin Parent must authorize closing interrupted sessions before normal monitoring resumes."
              : "SQLCipher encryption, health checks, and append-only audit logging are operating normally."}
          </p>
          {isAdmin && recoveryNeeded ? (
            <div className="hg-actions">
              <button
                type="button"
                className="hg-btn hg-btn-primary"
                disabled={busy || !authSession.step_up_valid || emergencyActive}
                onClick={onAuthorizeRecovery}
              >
                Authorize operational recovery
              </button>
            </div>
          ) : null}
        </section>
      </div>

      {/* Proactive household exceptions & parent interventions */}
      {intelligenceContext ? (
        <section className="hg-card" aria-label="Household exception center">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Proactive Exception Engine</p>
              <h2 className="hg-card-title">Household exceptions &amp; interventions</h2>
            </div>
            <span
              className={
                intelligenceContext.open_exceptions.length > 0
                  ? "hg-badge hg-badge-warn"
                  : "hg-badge hg-badge-ok"
              }
            >
              {intelligenceContext.open_exceptions.length} active
            </span>
          </div>

          {intelligenceContext.open_exceptions.length === 0 ? (
            <p className="hg-muted">No open arrival, routine, or system exceptions detected.</p>
          ) : (
            <div className="hg-task-stack">
              {intelligenceContext.open_exceptions.map((ex) => (
                <div key={ex.id} className="hg-task-card">
                  <div className="hg-task-top">
                    <strong>
                      [{ex.category}] {ex.code}
                    </strong>
                    <div style={{ display: "flex", gap: "0.35rem" }}>
                      <span className="hg-badge">{ex.status}</span>
                      <span
                        className={
                          ex.severity === "CRITICAL" || ex.severity === "HIGH"
                            ? "hg-badge hg-badge-critical"
                            : "hg-badge hg-badge-warn"
                        }
                      >
                        {ex.severity}
                      </span>
                    </div>
                  </div>
                  <p className="hg-small">{ex.reason}</p>
                  <p className="hg-small">Recommended action: {ex.recommended_action}</p>
                  {onDecideException ? (
                    <div className="hg-actions">
                      {ex.status === "OPEN" ? (
                        <button
                          type="button"
                          className="hg-btn"
                          disabled={busy}
                          onClick={() => onDecideException(ex.id, "ACKNOWLEDGED")}
                        >
                          Acknowledge
                        </button>
                      ) : null}
                      <button
                        type="button"
                        className="hg-btn hg-btn-ok"
                        disabled={busy}
                        onClick={() => onDecideException(ex.id, "RESOLVED", "parent_resolved")}
                      >
                        Resolve
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-ghost"
                        disabled={busy}
                        onClick={() => onDecideException(ex.id, "DISMISSED", "parent_dismissed")}
                      >
                        Dismiss
                      </button>
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          )}

          {intelligenceContext.recent_actions.some((a) => a.status === "PENDING_APPROVAL") ? (
            <div className="hg-task-stack" style={{ marginTop: "0.85rem" }}>
              <p className="hg-eyebrow" style={{ marginBottom: 0 }}>
                Pending Parent Interventions
              </p>
              {intelligenceContext.recent_actions
                .filter((a) => a.status === "PENDING_APPROVAL")
                .map((action) => (
                  <div key={action.id} className="hg-task-card">
                    <div className="hg-task-top">
                      <strong>{action.action_type}</strong>
                      <span className="hg-badge hg-badge-warn">{action.status}</span>
                    </div>
                    <div className="hg-small">{action.trigger_condition}</div>
                    {onDecideAction ? (
                      <div className="hg-actions">
                        <button
                          type="button"
                          className="hg-btn hg-btn-ok"
                          disabled={busy}
                          onClick={() => onDecideAction(action.id, "APPROVE")}
                        >
                          Approve arrival
                        </button>
                        <button
                          type="button"
                          className="hg-btn hg-btn-danger"
                          disabled={busy}
                          onClick={() => onDecideAction(action.id, "REJECT")}
                        >
                          Reject arrival
                        </button>
                      </div>
                    ) : null}
                  </div>
                ))}
            </div>
          ) : null}
        </section>
      ) : null}

      {/* Step-up re-authentication */}
      {isAdmin && !authSession.step_up_valid ? (
        <section className="hg-card hg-card-soft" aria-label="Parent verification required">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Sensitive Action Verification</p>
              <h2 className="hg-card-title">Confirm password to unlock safety clearance</h2>
            </div>
            <span className="hg-badge hg-badge-warn">Step-up expired (&gt;5 min)</span>
          </div>
          <p className="hg-muted">
            Clearing emergencies and authorizing recovery require confirming your password within the last 5 minutes.
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              onStepUp(stepUpPassword, stepUpTotp);
              setStepUpPassword("");
              setStepUpTotp("");
            }}
          >
            <div className="hg-form-grid">
              <label className="hg-field">
                <span className="hg-label">Password</span>
                <input
                  className="hg-input"
                  type="password"
                  value={stepUpPassword}
                  onChange={(e) => setStepUpPassword(e.target.value)}
                  required
                />
              </label>
              {authSession.totp_enabled ? (
                <label className="hg-field">
                  <span className="hg-label">Authenticator Code</span>
                  <input
                    className="hg-input"
                    value={stepUpTotp}
                    onChange={(e) => setStepUpTotp(e.target.value)}
                    required
                  />
                </label>
              ) : null}
            </div>
            <div className="hg-actions">
              <button type="submit" className="hg-btn hg-btn-primary" disabled={busy}>
                Verify identity for 5 minutes
              </button>
            </div>
          </form>
        </section>
      ) : null}
      {onOpenActivity ? (
        <div className="hg-actions" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="hg-btn hg-btn-sm" onClick={onOpenActivity}>
            View Audit &amp; Live Activity Timeline
          </button>
        </div>
      ) : null}
    </div>
  );
}
