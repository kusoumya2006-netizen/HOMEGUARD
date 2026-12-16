import { useState } from "react";
import { describeAuditEvent, formatLocalTime } from "./formatters.ts";
import type { AuditLogSummary, LiveStreamEventItem, ParentAuthSession } from "./types.ts";

export interface ActivityViewProps {
  authSession: ParentAuthSession;
  auditLogs: AuditLogSummary[];
  liveEvents: LiveStreamEventItem[];
  busy: boolean;
  onRefresh: () => void;
  onStepUp: (password: string, totpCode: string) => void;
}

type CategoryFilter = "all" | "arrival" | "safety" | "security";

export function ActivityView({
  authSession,
  auditLogs,
  liveEvents,
  busy,
  onRefresh,
  onStepUp,
}: ActivityViewProps) {
  const [filter, setFilter] = useState<CategoryFilter>("all");
  const [stepUpPassword, setStepUpPassword] = useState("");
  const [stepUpTotp, setStepUpTotp] = useState("");

  const isAdmin = authSession.role === "ADMIN_PARENT";

  const filteredLogs = auditLogs.filter((entry) => {
    if (filter === "all") {
      return true;
    }
    return describeAuditEvent(entry).category === filter;
  });

  return (
    <div className="hg-stack">
      <section className="hg-card" aria-label="Household activity timeline">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Activity</p>
            <h2 className="hg-card-title">Household activity timeline</h2>
            <p className="hg-muted">
              Immutable, encrypted household events translated into plain language. No audio or
              child speech transcripts are ever stored.
            </p>
          </div>
          <button type="button" className="hg-btn" disabled={busy} onClick={onRefresh}>
            Refresh activity
          </button>
        </div>

        <div className="hg-actions" style={{ marginTop: 0, marginBottom: "1rem" }}>
          {(
            [
              ["all", "All events"],
              ["arrival", "Arrivals & routines"],
              ["safety", "Safety"],
              ["security", "Account & backups"],
            ] as const
          ).map(([value, label]) => (
            <button
              key={value}
              type="button"
              className={`hg-btn ${filter === value ? "hg-btn-primary" : ""}`}
              onClick={() => setFilter(value)}
            >
              {label}
            </button>
          ))}
        </div>

        {!isAdmin ? (
          <p className="hg-muted">
            Detailed audit history is restricted to Admin Parent accounts. Live session changes still
            stream below while connected.
          </p>
        ) : !authSession.step_up_valid ? (
          <div className="hg-card hg-card-soft" style={{ marginBottom: "1rem" }}>
            <strong>Step-up verification required to view protected audit history</strong>
            <p className="hg-muted" style={{ marginTop: "0.25rem" }}>
              Confirm your password to inspect the encrypted audit log (5-minute window).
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
                <input
                  className="hg-input"
                  type="password"
                  placeholder="Password"
                  value={stepUpPassword}
                  onChange={(e) => setStepUpPassword(e.target.value)}
                  required
                />
                {authSession.totp_enabled ? (
                  <input
                    className="hg-input"
                    placeholder="Authenticator code"
                    value={stepUpTotp}
                    onChange={(e) => setStepUpTotp(e.target.value)}
                    required
                  />
                ) : null}
                <button type="submit" className="hg-btn hg-btn-primary" disabled={busy}>
                  Unlock activity log
                </button>
              </div>
            </form>
          </div>
        ) : null}

        {filteredLogs.length === 0 ? (
          <p className="hg-muted">
            {isAdmin && authSession.step_up_valid
              ? "No recorded events match this filter yet."
              : "No live events captured in this browser session yet."}
          </p>
        ) : (
          <ul className="hg-timeline">
            {filteredLogs.map((entry) => {
              const info = describeAuditEvent(entry);
              const badgeClass =
                info.tone === "ok"
                  ? "hg-badge hg-badge-ok"
                  : info.tone === "warn"
                    ? "hg-badge hg-badge-warn"
                    : info.tone === "critical"
                      ? "hg-badge hg-badge-critical"
                      : "hg-badge";

              return (
                <li key={entry.event_id} className="hg-timeline-item">
                  <div className="hg-timeline-top">
                    <strong>{info.title}</strong>
                    <span className={badgeClass}>{entry.outcome}</span>
                  </div>
                  <div className="hg-small" style={{ marginTop: "0.25rem" }}>
                    {formatLocalTime(entry.timestamp_utc)} · Initiated by{" "}
                    {entry.actor_role === "SYSTEM" ? "Homeguard system" : entry.actor_role.toLowerCase()}
                  </div>

                  <details className="hg-details">
                    <summary>Original audit record details</summary>
                    <dl className="hg-kv">
                      <dt>Event ID</dt>
                      <dd><code>{entry.event_id}</code></dd>
                      <dt>Action code</dt>
                      <dd><code>{entry.action}</code></dd>
                      <dt>Actor</dt>
                      <dd>{entry.actor_id} ({entry.actor_role})</dd>
                      <dt>Target</dt>
                      <dd><code>{entry.target_id}</code></dd>
                      <dt>Source IP</dt>
                      <dd>{entry.source_ip}</dd>
                    </dl>
                  </details>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {liveEvents.length > 0 ? (
        <section className="hg-card" aria-label="Recent real-time household updates">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Live Updates</p>
              <h2 className="hg-card-title">Real-time session feed</h2>
            </div>
          </div>
          <ul className="hg-timeline">
            {liveEvents.slice(0, 8).map((ev) => (
              <li key={ev.id} className="hg-timeline-item">
                <div className="hg-timeline-top">
                  <span>{ev.eventType}</span>
                  <span className="hg-small">{formatLocalTime(ev.receivedAtIso)}</span>
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}
