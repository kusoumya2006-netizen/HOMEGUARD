import { useState } from "react";
import { formatLocalTime } from "./formatters.ts";
import type {
  ExtractedIntelligenceItemView,
  GmailStatusResponse,
  ImportantDateItem,
  IntelPriority,
  ReminderPreferenceView,
  Role,
  UnifiedIntelligenceHubOverviewResponse,
} from "./types.ts";

export interface IntelligenceHubViewProps {
  role: Role;
  overview: UnifiedIntelligenceHubOverviewResponse | null;
  gmailStatus: GmailStatusResponse | null;
  householdCalendar?: ImportantDateItem[];
  stepUpValid?: boolean;
  totpEnabled?: boolean;
  busy: boolean;
  onRefresh: () => void;
  onSyncGmail: (retrieveTrustedContent?: boolean) => void;
  onApproveCandidate: (
    itemId: string,
    convertTo: "CALENDAR" | "TASK" | "CONFIRM_ONLY",
  ) => void;
  onRejectCandidate: (itemId: string) => void;
  onEditItem: (
    itemId: string,
    payload: {
      title?: string;
      event_date_local?: string;
      event_time_local?: string;
      deadline_local?: string;
      priority?: IntelPriority;
      clear_uncertainty?: boolean;
    },
  ) => Promise<boolean>;
  onSaveReminderPreferences: (payload: Partial<ReminderPreferenceView>) => Promise<boolean>;
  onEvaluateReminders: () => void;
  onStepUp?: (password: string, totpCode: string) => void;
}

function priorityBadgeClass(priority: string): string {
  if (priority === "CRITICAL") return "hg-badge hg-badge-danger";
  if (priority === "HIGH") return "hg-badge hg-badge-warn";
  return "hg-badge";
}

function daysBadgeText(days: number): string {
  if (days < 0) return `${Math.abs(days)}d overdue`;
  if (days === 0) return "Today";
  if (days === 1) return "Tomorrow";
  return `In ${days}d`;
}

export function IntelligenceHubView({
  role,
  overview,
  gmailStatus,
  householdCalendar,
  stepUpValid = true,
  totpEnabled = false,
  busy,
  onRefresh,
  onSyncGmail,
  onApproveCandidate,
  onRejectCandidate,
  onEditItem,
  onSaveReminderPreferences,
  onEvaluateReminders,
  onStepUp,
}: IntelligenceHubViewProps) {
  const isAdmin = role === "ADMIN_PARENT";
  const calendarDates = householdCalendar ?? overview?.household_calendar ?? [];
  const [stepUpPassword, setStepUpPassword] = useState("");
  const [stepUpTotp, setStepUpTotp] = useState("");
  const [editingItem, setEditingItem] = useState<ExtractedIntelligenceItemView | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [draftDate, setDraftDate] = useState("");
  const [draftTime, setDraftTime] = useState("");
  const [draftPriority, setDraftPriority] = useState<IntelPriority>("NORMAL");

  const prefs = overview?.reminder_preferences;
  const [deadlineHours, setDeadlineHours] = useState<number>(prefs?.deadline_lead_hours ?? 24);
  const [birthdayDays, setBirthdayDays] = useState<number>(prefs?.birthday_lead_days ?? 7);
  const [apptHours, setApptHours] = useState<number>(prefs?.appointment_lead_hours ?? 12);
  const [overdueEnabled, setOverdueEnabled] = useState<boolean>(
    prefs?.overdue_alerts_enabled ?? true,
  );
  const [prepEnabled, setPrepEnabled] = useState<boolean>(
    prefs?.birthday_prep_suggestions_enabled ?? true,
  );

  const startEdit = (item: ExtractedIntelligenceItemView) => {
    setEditingItem(item);
    setDraftTitle(item.title);
    setDraftDate(item.event_date_local ?? item.deadline_local ?? "");
    setDraftTime(item.event_time_local ?? "");
    setDraftPriority(item.priority);
  };

  const counts = overview?.counts ?? {
    upcoming_birthdays: 0,
    upcoming_deadlines: 0,
    upcoming_appointments: 0,
    overdue_tasks: 0,
    pending_confirmations: 0,
    conflicts: 0,
    gmail_extractions: 0,
  };
  const briefing = overview?.briefing;
  const haCtx = overview?.household_context;

  return (
    <div className="hg-stack">
      {/* A. Intelligence Overview & Header */}
      <section className="hg-card" aria-label="Unified Intelligence Hub Overview">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Unified Intelligence Hub · Local-First Editorial Console</p>
            <h2 className="hg-card-title">Household &amp; Schedule Intelligence</h2>
            <p className="hg-small" style={{ marginTop: "0.2rem" }}>
              Aggregating Gmail extractions, birthdays, deadlines, appointments, tasks &amp; Home
              Assistant context ({overview?.timezone_name ?? "Local"} ·{" "}
              {overview?.local_date ?? "—"}).
            </p>
          </div>
          <div className="hg-row-actions">
            <button type="button" className="hg-btn hg-btn-sm" disabled={busy} onClick={onRefresh}>
              Refresh Intelligence
            </button>
            {isAdmin ? (
              <button
                type="button"
                className="hg-btn hg-btn-primary hg-btn-sm"
                disabled={busy || gmailStatus?.status !== "CONNECTED"}
                onClick={() => onSyncGmail(true)}
              >
                Sync Authorized Gmail
              </button>
            ) : null}
          </div>
        </div>

        <div className="hg-kpi-row" style={{ marginTop: "0.75rem" }}>
          <div className="hg-kpi-box">
            <span className="hg-small">Upcoming Birthdays</span>
            <strong className="hg-kpi-val">{counts.upcoming_birthdays}</strong>
          </div>
          <div className="hg-kpi-box">
            <span className="hg-small">Upcoming Deadlines</span>
            <strong className="hg-kpi-val">{counts.upcoming_deadlines}</strong>
          </div>
          <div className="hg-kpi-box">
            <span className="hg-small">Appointments</span>
            <strong className="hg-kpi-val">{counts.upcoming_appointments}</strong>
          </div>
          <div className="hg-kpi-box">
            <span className="hg-small">Overdue Tasks</span>
            <strong
              className="hg-kpi-val"
              style={counts.overdue_tasks > 0 ? { color: "var(--hg-crimson)" } : undefined}
            >
              {counts.overdue_tasks}
            </strong>
          </div>
          <div className="hg-kpi-box">
            <span className="hg-small">Pending Confirmations</span>
            <strong className="hg-kpi-val">{counts.pending_confirmations}</strong>
          </div>
        </div>
      </section>

      {/* F. Daily Briefing & Priority Insights */}
      <section className="hg-card" aria-label="Daily Intelligence Briefing">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">F · Daily Briefing</p>
            <h3 className="hg-card-title">{briefing?.greeting ?? "DAILY BRIEFING"}</h3>
          </div>
          <div className="hg-row-actions">
            <span className="hg-badge">
              HA Context: {haCtx?.connection_status ?? "DISCONNECTED"} (
              {haCtx?.available_device_count ?? 0} devices)
            </span>
            {isAdmin ? (
              <button
                type="button"
                className="hg-btn hg-btn-sm"
                disabled={busy}
                onClick={onEvaluateReminders}
              >
                Dispatch Due Reminders
              </button>
            ) : null}
          </div>
        </div>

        <div className="hg-grid-2">
          <div className="hg-exp-detail-box">
            <strong>Today&apos;s Verified Intelligence</strong>
            <ul className="hg-clean-list" style={{ marginTop: "0.45rem" }}>
              {(briefing?.highlights ?? ["Loading household intelligence..."]).map((line) => (
                <li key={line} className="hg-small" style={{ marginBottom: "0.25rem" }}>
                  • {line}
                </li>
              ))}
            </ul>
          </div>
          <div className="hg-exp-detail-box">
            <strong>Priority Insight</strong>
            <p className="hg-small" style={{ marginTop: "0.35rem", fontWeight: 600 }}>
              {briefing?.priority_insight ?? "No conflicts or urgent overdue commitments."}
            </p>
            {(briefing?.recommendations ?? []).slice(1).map((rec) => (
              <p key={rec} className="hg-small" style={{ marginTop: "0.25rem" }}>
                → {rec}
              </p>
            ))}
          </div>
        </div>
      </section>

      {/* G. Parent Review Centre */}
      {isAdmin ? (
        <section className="hg-card" aria-label="Parent Review Centre">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">G · Parent Review Centre</p>
              <h3 className="hg-card-title">
                Pending Confirmations &amp; Uncertain Dates ({overview?.pending_confirmations.length ?? 0})
              </h3>
              <p className="hg-small">
                Email-derived commitments never activate automatically. Approve, reject, or refine
                resolved dates before saving to calendar or tasks.
              </p>
            </div>
            <span className={`hg-badge ${stepUpValid ? "hg-badge-ok" : "hg-badge-warn"}`}>
              {stepUpValid ? "Step-Up Active" : "Step-Up Required"}
            </span>
          </div>

          {!stepUpValid && onStepUp ? (
            <div className="hg-alert-banner hg-alert-banner-warn" style={{ marginBottom: "0.85rem" }}>
              <div style={{ width: "100%" }}>
                <strong>Step-up verification required for calendar approval &amp; candidate edits</strong>
                <p className="hg-small" style={{ marginTop: "0.2rem" }}>
                  Confirm your parent credentials (5-minute authorization window) before approving
                  to Household Calendar, converting to tasks, editing, or rejecting items.
                </p>
                <form
                  style={{ marginTop: "0.5rem" }}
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
                      aria-label="Step-up password"
                      placeholder="Parent password"
                      value={stepUpPassword}
                      onChange={(e) => setStepUpPassword(e.target.value)}
                      required
                    />
                    {totpEnabled ? (
                      <input
                        className="hg-input"
                        aria-label="Step-up authenticator code"
                        placeholder="6-digit authenticator code"
                        value={stepUpTotp}
                        onChange={(e) => setStepUpTotp(e.target.value)}
                        required
                      />
                    ) : null}
                  </div>
                  <div className="hg-row-actions" style={{ marginTop: "0.5rem" }}>
                    <button
                      type="submit"
                      className="hg-btn hg-btn-primary hg-btn-sm"
                      disabled={busy || !stepUpPassword}
                    >
                      Verify Parent Identity
                    </button>
                  </div>
                </form>
              </div>
            </div>
          ) : null}

          {editingItem ? (
            <form
              className="hg-exp-detail-box"
              style={{ marginBottom: "1rem", borderColor: "var(--hg-terracotta)" }}
              onSubmit={async (e) => {
                e.preventDefault();
                const ok = await onEditItem(editingItem.id, {
                  title: draftTitle.trim(),
                  event_date_local: draftDate.trim() || undefined,
                  deadline_local: draftDate.trim() || undefined,
                  event_time_local: draftTime.trim() || undefined,
                  priority: draftPriority,
                  clear_uncertainty: true,
                });
                if (ok) {
                  setEditingItem(null);
                }
              }}
            >
              <strong>Refine Extracted Record: {editingItem.title}</strong>
              <div className="hg-form-grid" style={{ marginTop: "0.5rem" }}>
                <input
                  className="hg-input"
                  aria-label="Edit intelligence title"
                  value={draftTitle}
                  onChange={(e) => setDraftTitle(e.target.value)}
                  required
                />
                <input
                  className="hg-input"
                  type="date"
                  aria-label="Edit intelligence date"
                  value={draftDate}
                  onChange={(e) => setDraftDate(e.target.value)}
                />
                <input
                  className="hg-input"
                  type="time"
                  aria-label="Edit intelligence time"
                  value={draftTime}
                  onChange={(e) => setDraftTime(e.target.value)}
                />
                <select
                  className="hg-input"
                  aria-label="Edit intelligence priority"
                  value={draftPriority}
                  onChange={(e) => setDraftPriority(e.target.value as IntelPriority)}
                >
                  <option value="LOW">LOW</option>
                  <option value="NORMAL">NORMAL</option>
                  <option value="HIGH">HIGH</option>
                  <option value="CRITICAL">CRITICAL</option>
                </select>
              </div>
              <div className="hg-row-actions" style={{ marginTop: "0.6rem" }}>
                <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
                  Save Changes
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  onClick={() => setEditingItem(null)}
                >
                  Cancel
                </button>
              </div>
            </form>
          ) : null}

          {(overview?.pending_confirmations ?? []).length === 0 ? (
            <p className="hg-small">No pending items awaiting parent review.</p>
          ) : (
            <div className="hg-task-stack">
              {(overview?.pending_confirmations ?? []).map((item) => (
                <article key={item.id} className="hg-task-card">
                  <div className="hg-task-top">
                    <strong>{item.title}</strong>
                    <div className="hg-row-actions">
                      <span className="hg-badge">{item.record_type}</span>
                      <span className={priorityBadgeClass(item.priority)}>{item.priority}</span>
                      {item.date_uncertain ? (
                        <span className="hg-badge hg-badge-warn">Date Uncertain</span>
                      ) : null}
                    </div>
                  </div>
                  <p className="hg-small" style={{ marginTop: "0.2rem" }}>
                    {item.description}
                  </p>
                  <div className="hg-small">
                    <strong>Date:</strong> {item.event_date_local ?? item.deadline_local ?? "Needs confirmation"}
                    {item.event_time_local ? ` at ${item.event_time_local}` : ""} ·{" "}
                    <strong>Confidence:</strong> {Math.round(item.confidence * 100)}% ·{" "}
                    <strong>Ref:</strong> <code>{item.source_reference}</code>
                  </div>
                  {item.ambiguity_reason ? (
                    <div className="hg-small" style={{ color: "var(--hg-crimson)" }}>
                      {item.ambiguity_reason}
                    </div>
                  ) : null}
                  <div className="hg-row-actions" style={{ marginTop: "0.5rem", flexWrap: "wrap" }}>
                    <button
                      type="button"
                      className="hg-btn hg-btn-ok hg-btn-sm"
                      disabled={busy || !stepUpValid}
                      onClick={() => onApproveCandidate(item.id, "CALENDAR")}
                    >
                      Approve to Calendar
                    </button>
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm"
                      disabled={busy || !stepUpValid}
                      onClick={() => onApproveCandidate(item.id, "TASK")}
                    >
                      Convert to Task
                    </button>
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm"
                      disabled={busy || !stepUpValid}
                      onClick={() => startEdit(item)}
                    >
                      Edit Date
                    </button>
                    <button
                      type="button"
                      className="hg-btn hg-btn-danger-outline hg-btn-sm"
                      disabled={busy || !stepUpValid}
                      onClick={() => onRejectCandidate(item.id)}
                    >
                      Reject
                    </button>
                  </div>
                </article>
              ))}
            </div>
          )}
        </section>
      ) : null}

      {/* B & D. Coming Up & Deadline Intelligence */}
      <div className="hg-grid-2">
        <section className="hg-card" aria-label="Coming Up Timeline">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">B · Coming Up</p>
              <h3 className="hg-card-title">Chronological Timeline</h3>
            </div>
          </div>
          {(overview?.coming_up ?? []).length === 0 ? (
            <p className="hg-small">No upcoming scheduled items recorded yet.</p>
          ) : (
            <ul className="hg-clean-list">
              {(overview?.coming_up ?? []).slice(0, 14).map((ev) => (
                <li key={`${ev.source_type}-${ev.id}`} className="hg-health-row">
                  <div>
                    <strong>{ev.title}</strong>{" "}
                    <span className="hg-badge">{ev.record_type}</span>{" "}
                    <span className="hg-badge">{ev.source_type}</span>
                    <div className="hg-small">
                      {ev.event_date_local}
                      {ev.event_time_local ? ` · ${ev.event_time_local}` : ""} ·{" "}
                      {ev.confirmed ? "Parent Confirmed" : "Pending Confirmation"}
                    </div>
                  </div>
                  <span className={priorityBadgeClass(ev.priority)}>
                    {daysBadgeText(ev.days_remaining)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="hg-card" aria-label="Deadline Intelligence">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">D · Deadline Intelligence</p>
              <h3 className="hg-card-title">Deadlines &amp; Conflict Alerts</h3>
            </div>
          </div>
          {(overview?.conflicts ?? []).length > 0 ? (
            <div className="hg-alert-banner hg-alert-banner-warn" style={{ marginBottom: "0.75rem" }}>
              <div>
                <strong>Scheduling Conflicts Detected ({overview?.conflicts.length}):</strong>
                {(overview?.conflicts ?? []).map((c) => (
                  <div key={c.date_local} className="hg-small">
                    • {c.recommendation}
                  </div>
                ))}
              </div>
            </div>
          ) : null}
          {(overview?.deadlines ?? []).length === 0 ? (
            <p className="hg-small">No active deadlines tracked yet.</p>
          ) : (
            <ul className="hg-clean-list">
              {(overview?.deadlines ?? []).map((dl) => (
                <li key={dl.id} className="hg-health-row">
                  <div>
                    <strong>{dl.title}</strong> <span className="hg-badge">{dl.bucket}</span>
                    <div className="hg-small">
                      Due {dl.deadline_local} · {dl.verification_status}
                    </div>
                  </div>
                  <span className={priorityBadgeClass(dl.priority)}>
                    {daysBadgeText(dl.days_remaining)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {/* Household Calendar (Confirmed Dates) */}
      <section className="hg-card" aria-label="Household Calendar">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Confirmed Storage · Important Dates</p>
            <h3 className="hg-card-title">Household Calendar ({calendarDates.length})</h3>
          </div>
        </div>
        {calendarDates.length === 0 ? (
          <p className="hg-small">No confirmed household calendar dates saved yet.</p>
        ) : (
          <ul className="hg-clean-list">
            {calendarDates.map((d) => (
              <li key={d.id} className="hg-health-row">
                <div>
                  <strong>{d.title}</strong> <span className="hg-badge">{d.category}</span>
                  <div className="hg-small">
                    {d.full_date_local ?? d.date_mm_dd} ·{" "}
                    {d.visibility_scope === "PARENT_PRIVATE" ? "Adults only" : "Household shared"}
                  </div>
                </div>
                <span className="hg-badge hg-badge-ok">Confirmed</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* C & E. Gmail Intelligence & Birthday Intelligence */}
      <div className="hg-grid-2">
        <section className="hg-card" aria-label="Gmail Intelligence">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">C · Gmail Intelligence</p>
              <h3 className="hg-card-title">Extracted Email Intelligence</h3>
              <p className="hg-small">
                {gmailStatus?.content_retrieval_note ??
                  "Verified trusted senders only; raw email bodies are never stored or logged."}
              </p>
            </div>
          </div>
          {(overview?.gmail_extractions ?? []).length === 0 ? (
            <p className="hg-small">No Gmail-extracted intelligence records yet.</p>
          ) : (
            <ul className="hg-clean-list">
              {(overview?.gmail_extractions ?? []).slice(0, 12).map((item) => (
                <li key={item.id} className="hg-health-row">
                  <div>
                    <strong>{item.title}</strong>{" "}
                    <span className="hg-badge">{item.record_type}</span>{" "}
                    <span className="hg-badge hg-badge-ok">
                      {item.sender_verified ? "Verified Sender" : "Unverified"}
                    </span>
                    <div className="hg-small">
                      {item.sender ?? "unknown"} ·{" "}
                      <code>{item.gmail_message_id ?? item.source_reference}</code> ·{" "}
                      {item.verification_status}
                    </div>
                  </div>
                  <span className="hg-badge">{item.event_date_local ?? "Undated"}</span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="hg-card" aria-label="Birthday Intelligence">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">E · Birthday Intelligence</p>
              <h3 className="hg-card-title">Upcoming Birthdays &amp; Preparation</h3>
            </div>
          </div>
          {(overview?.birthdays ?? []).length === 0 ? (
            <p className="hg-small">No confirmed or suggested birthdays recorded yet.</p>
          ) : (
            <ul className="hg-clean-list">
              {(overview?.birthdays ?? []).map((b) => (
                <li key={b.id} className="hg-health-row">
                  <div>
                    <strong>{b.person_label}</strong>{" "}
                    <span className={`hg-badge ${b.confirmed ? "hg-badge-ok" : "hg-badge-warn"}`}>
                      {b.confirmed ? "Confirmed" : "Needs Confirmation"}
                    </span>
                    <div className="hg-small">
                      Next: {b.next_occurrence_local} ({b.date_mm_dd}) ·{" "}
                      {b.is_this_week ? "This week" : b.is_this_month ? "This month" : "Upcoming"}
                    </div>
                    {b.preparation_suggestion ? (
                      <div className="hg-small" style={{ color: "var(--hg-terracotta)" }}>
                        {b.preparation_suggestion}
                      </div>
                    ) : null}
                  </div>
                  <span className={b.days_remaining <= 7 ? "hg-badge hg-badge-warn" : "hg-badge"}>
                    {daysBadgeText(b.days_remaining)}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {/* Reminder Preferences & Active Deduplicated Queue */}
      <section className="hg-card" aria-label="Reminder Preferences and Deduplicated Alerts">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Notification &amp; Reminder Preferences</p>
            <h3 className="hg-card-title">Configurable Reminder Lead Times</h3>
            {prefs?.updated_at_utc ? (
              <p className="hg-small">Last updated: {formatLocalTime(prefs.updated_at_utc)}</p>
            ) : null}
          </div>
        </div>

        <div className="hg-grid-2">
          {isAdmin ? (
            <form
              className="hg-exp-detail-box"
              onSubmit={async (e) => {
                e.preventDefault();
                await onSaveReminderPreferences({
                  deadline_lead_hours: deadlineHours,
                  birthday_lead_days: birthdayDays,
                  appointment_lead_hours: apptHours,
                  overdue_alerts_enabled: overdueEnabled,
                  birthday_prep_suggestions_enabled: prepEnabled,
                });
              }}
            >
              <div className="hg-form-grid">
                <label className="hg-field">
                  <span>Deadline lead (hours)</span>
                  <input
                    className="hg-input"
                    type="number"
                    min={1}
                    max={336}
                    value={deadlineHours}
                    onChange={(e) => setDeadlineHours(Number(e.target.value))}
                  />
                </label>
                <label className="hg-field">
                  <span>Birthday lead (days)</span>
                  <input
                    className="hg-input"
                    type="number"
                    min={1}
                    max={60}
                    value={birthdayDays}
                    onChange={(e) => setBirthdayDays(Number(e.target.value))}
                  />
                </label>
                <label className="hg-field">
                  <span>Appointment lead (hours)</span>
                  <input
                    className="hg-input"
                    type="number"
                    min={1}
                    max={168}
                    value={apptHours}
                    onChange={(e) => setApptHours(Number(e.target.value))}
                  />
                </label>
              </div>
              <div style={{ display: "flex", gap: "1rem", marginTop: "0.6rem", flexWrap: "wrap" }}>
                <label className="hg-sh-checkbox-label">
                  <input
                    type="checkbox"
                    checked={overdueEnabled}
                    onChange={(e) => setOverdueEnabled(e.target.checked)}
                  />
                  <span>Overdue alerts</span>
                </label>
                <label className="hg-sh-checkbox-label">
                  <input
                    type="checkbox"
                    checked={prepEnabled}
                    onChange={(e) => setPrepEnabled(e.target.checked)}
                  />
                  <span>Birthday preparation reminders</span>
                </label>
              </div>
              <button
                type="submit"
                className="hg-btn hg-btn-sm"
                style={{ marginTop: "0.65rem" }}
                disabled={busy}
              >
                Save Reminder Preferences
              </button>
            </form>
          ) : (
            <div className="hg-exp-detail-box">
              <p className="hg-small">Only an Admin Parent can change reminder timing.</p>
            </div>
          )}

          <div className="hg-exp-detail-box">
            <strong>Active Reminder Queue ({overview?.active_reminders.length ?? 0})</strong>
            {(overview?.active_reminders ?? []).length === 0 ? (
              <p className="hg-small" style={{ marginTop: "0.35rem" }}>
                No pending reminders within configured lead windows.
              </p>
            ) : (
              <ul className="hg-clean-list" style={{ marginTop: "0.45rem" }}>
                {(overview?.active_reminders ?? []).map((r) => (
                  <li key={r.dedup_key} className="hg-small" style={{ marginBottom: "0.35rem" }}>
                    <strong>{r.title}</strong> — {r.message}{" "}
                    <span className="hg-badge">
                      {r.already_notified ? "Dispatched (Dedup)" : "Ready"}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
