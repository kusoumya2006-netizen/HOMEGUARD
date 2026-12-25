import { useState } from "react";
import { formatLocalTime } from "./formatters.ts";
import type {
  GmailEventsOverviewResponse,
  GmailStatusResponse,
  ProposedWeeklyTask,
  RecurrencePattern,
  RoutineDefinition,
  TaskWeekday,
  WeeklyPlanResponse,
} from "./types.ts";

const WEEKDAY_ORDER: TaskWeekday[] = [
  "MONDAY",
  "TUESDAY",
  "WEDNESDAY",
  "THURSDAY",
  "FRIDAY",
  "SATURDAY",
  "SUNDAY",
  "UNSCHEDULED",
];

function formatWeekdayLabel(day: TaskWeekday): string {
  if (day === "UNSCHEDULED") {
    return "Unscheduled / Needs Date";
  }
  return day.charAt(0) + day.slice(1).toLowerCase();
}

export interface WeeklyIntelligenceSectionProps {
  gmailStatus: GmailStatusResponse | null;
  gmailEvents?: GmailEventsOverviewResponse | null;
  weeklyPlan: WeeklyPlanResponse | null;
  routines: RoutineDefinition[];
  stepUpValid: boolean;
  busy: boolean;
  onStartGmailOAuth: () => Promise<{ authorization_url: string; state: string } | void> | void;
  onCompleteGmailOAuth: (code: string, state: string) => Promise<boolean> | void;
  onDisconnectGmail: () => void;
  onSyncGmail: () => void;
  onAddTrustedSender?: (payload: {
    email_address: string;
    label?: string;
    can_send_incoming?: boolean;
    can_receive_notifications?: boolean;
  }) => Promise<boolean> | void;
  onRemoveTrustedSender?: (emailAddress: string) => Promise<boolean> | void;
  onSendGmailNotification?: (payload: {
    recipient_email: string;
    notification_type?: string;
    subject: string;
    body_text: string;
  }) => Promise<boolean> | void;
  onEditTask: (
    taskId: string,
    payload: {
      title?: string;
      weekday?: TaskWeekday;
      due_date_local?: string | null;
      clear_due_date?: boolean;
      scheduled_time_local?: string | null;
      clear_time?: boolean;
      recurrence?: RecurrencePattern;
    },
  ) => Promise<boolean> | void;
  onApproveTask: (
    taskId: string,
    routineId: string,
    verificationMode: "CHILD_REPORTED" | "PARENT_VERIFIED",
  ) => void;
  onRejectTask: (taskId: string) => void;
}

export function WeeklyIntelligenceSection({
  gmailStatus,
  gmailEvents = null,
  weeklyPlan,
  routines,
  stepUpValid,
  busy,
  onStartGmailOAuth,
  onCompleteGmailOAuth,
  onDisconnectGmail,
  onSyncGmail,
  onAddTrustedSender,
  onRemoveTrustedSender,
  onSendGmailNotification,
  onEditTask,
  onApproveTask,
  onRejectTask,
}: WeeklyIntelligenceSectionProps) {
  const activeRoutines = routines.filter((r) => r.active);
  const defaultApproveRoutineId =
    activeRoutines.find((r) => r.id === "routine-demo-arrival")?.id ??
    activeRoutines[0]?.id ??
    "routine-demo-arrival";

  const [targetRoutineId, setTargetRoutineId] = useState(defaultApproveRoutineId);
  const [editingTaskId, setEditingTaskId] = useState<string | null>(null);
  const [editTitle, setEditTitle] = useState("");
  const [editWeekday, setEditWeekday] = useState<TaskWeekday>("UNSCHEDULED");
  const [editDueDate, setEditDueDate] = useState("");
  const [editTime, setEditTime] = useState("");
  const [editRecurrence, setEditRecurrence] = useState<RecurrencePattern>("ONCE");
  const [oauthUrl, setOauthUrl] = useState<string | null>(null);
  const [manualCode, setManualCode] = useState("");
  const [manualState, setManualState] = useState("");
  const [trustedEmail, setTrustedEmail] = useState("");
  const [trustedLabel, setTrustedLabel] = useState("");
  const [notifyRecipient, setNotifyRecipient] = useState("");
  const [notifySubject, setNotifySubject] = useState("HOMEGUARD Parent Alert Check");
  const [notifyBody, setNotifyBody] = useState(
    "Verified parent notification pipeline active from HOMEGUARD.",
  );

  const pendingApprovals = weeklyPlan?.pending_approvals ?? [];
  const conflicts = weeklyPlan?.conflicts ?? [];
  const suggestionsMap = new Map(
    (weeklyPlan?.suggestions ?? []).map((s) => [s.task_id, s]),
  );

  const startEdit = (task: ProposedWeeklyTask) => {
    setEditingTaskId(task.id);
    setEditTitle(task.title);
    setEditWeekday(task.weekday);
    setEditDueDate(task.due_date_local ?? "");
    setEditTime(task.scheduled_time_local ?? "");
    setEditRecurrence(task.recurrence);
  };

  const connStatus = gmailStatus?.status ?? "DISCONNECTED";
  const oauthConfigured = Boolean(gmailStatus?.oauth_configured);
  const isConnected = connStatus === "CONNECTED";

  return (
    <section className="hg-card" aria-label="Gmail Weekly Routine Intelligence">
      <div className="hg-card-header">
        <div>
          <p className="hg-eyebrow">Gmail Integration &amp; Weekly Routine Intelligence</p>
          <h2 className="hg-card-title">Verified Gmail ingestion &amp; parent notifications</h2>
          <p className="hg-small" style={{ marginTop: "0.25rem" }}>
            Dedicated account: <code>{gmailStatus?.dedicated_account_email ?? "guardhome76@gmail.com"}</code>{" "}
            · Minimum scopes: <code>{gmailStatus?.required_scope ?? "gmail.readonly gmail.send"}</code>.
            Emails remain untrusted external input and never trigger physical devices or policies.
          </p>
        </div>
        <div className="hg-row-actions">
          <span
            className={`hg-badge ${
              isConnected
                ? "hg-badge-ok"
                : connStatus === "REVOKED" || connStatus === "TOKEN_EXPIRED"
                  ? "hg-badge-warn"
                  : ""
            }`}
          >
            Gmail: {connStatus.replaceAll("_", " ")}
          </span>
          <span className="hg-badge">Pending approvals: {pendingApprovals.length}</span>
          {conflicts.length > 0 ? (
            <span className="hg-badge hg-badge-warn">Conflicts: {conflicts.length}</span>
          ) : null}
        </div>
      </div>

      {/* Connection & Sync Controls */}
      <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }}>
        <dl className="hg-kv">
          <dt>Verified account</dt>
          <dd>
            {gmailStatus?.account_email
              ? `${gmailStatus.account_email}${gmailStatus.last_history_id ? ` (historyId ${gmailStatus.last_history_id})` : ""}`
              : `Awaiting OAuth for ${gmailStatus?.dedicated_account_email ?? "guardhome76@gmail.com"}`}
          </dd>
          <dt>OAuth configuration</dt>
          <dd>
            {oauthConfigured
              ? "Google OAuth 2.0 PKCE configured locally"
              : "Setup required (set HOMEGUARD_GMAIL__CLIENT_ID & optional CLIENT_SECRET)"}
          </dd>
          <dt>Last sync</dt>
          <dd>
            {gmailStatus?.last_sync_at_utc
              ? `${formatLocalTime(gmailStatus.last_sync_at_utc)} (${gmailStatus.last_sync_status ?? "ok"})`
              : "Not yet synchronized"}
          </dd>
          <dt>Privacy rule</dt>
          <dd>Metadata-only retrieval by default; trusted senders verified strictly by email address.</dd>
        </dl>

        {gmailStatus?.last_error_code ? (
          <p className="hg-small" style={{ color: "var(--hg-amber)", marginTop: "0.5rem" }}>
            Last Gmail status code: <code>{gmailStatus.last_error_code}</code>
          </p>
        ) : null}

        <div className="hg-actions">
          {!isConnected ? (
            <button
              type="button"
              className="hg-btn hg-btn-primary hg-btn-sm"
              disabled={busy || !oauthConfigured || !stepUpValid}
              onClick={async () => {
                const res = await onStartGmailOAuth();
                if (res && typeof res === "object" && "authorization_url" in res) {
                  setOauthUrl(res.authorization_url);
                  setManualState(res.state);
                }
              }}
            >
              Connect Gmail
            </button>
          ) : (
            <>
              <button
                type="button"
                className="hg-btn hg-btn-primary hg-btn-sm"
                disabled={busy}
                onClick={onSyncGmail}
              >
                Sync Gmail Now
              </button>
              <button
                type="button"
                className="hg-btn hg-btn-sm hg-btn-danger-outline"
                disabled={busy || !stepUpValid}
                onClick={onDisconnectGmail}
              >
                Disconnect &amp; Delete Gmail Data
              </button>
            </>
          )}
        </div>

        {!stepUpValid && oauthConfigured ? (
          <p className="hg-small" style={{ marginTop: "0.45rem" }}>
            Confirm your parent password under Settings → Session Security to connect or disconnect Gmail.
          </p>
        ) : null}

        {oauthUrl ? (
          <div className="hg-totp-setup-box" style={{ marginTop: "0.85rem" }}>
            <strong>Complete Google OAuth 2.0 Authorization</strong>
            <p className="hg-small" style={{ marginTop: "0.25rem" }}>
              Authorize <code>{gmailStatus?.dedicated_account_email ?? "guardhome76@gmail.com"}</code> on Google&apos;s official consent screen:
            </p>
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginTop: "0.35rem" }}>
              <a
                className="hg-btn hg-btn-primary hg-btn-sm"
                href={oauthUrl}
                target="_blank"
                rel="noreferrer"
              >
                Open Google Consent Screen
              </a>
            </div>
            <p className="hg-small" style={{ wordBreak: "break-all", marginTop: "0.35rem" }}>
              <a href={oauthUrl} target="_blank" rel="noreferrer">
                {oauthUrl}
              </a>
            </p>
            <form
              className="hg-form-grid"
              onSubmit={async (e) => {
                e.preventDefault();
                if (!manualCode.trim() || !manualState.trim()) {
                  return;
                }
                const ok = await onCompleteGmailOAuth(manualCode.trim(), manualState.trim());
                if (ok !== false) {
                  setOauthUrl(null);
                  setManualCode("");
                }
              }}
            >
              <input
                className="hg-input"
                placeholder="Authorization code"
                value={manualCode}
                onChange={(e) => setManualCode(e.target.value)}
                required
              />
              <input
                className="hg-input"
                placeholder="OAuth state"
                value={manualState}
                onChange={(e) => setManualState(e.target.value)}
                required
              />
              <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
                Verify &amp; Save Encrypted Token
              </button>
            </form>
          </div>
        ) : null}
      </div>

      {/* Trusted Senders & Notification Dispatch */}
      <div className="hg-grid-2" style={{ marginBottom: "1rem" }}>
        <div className="hg-exp-detail-box">
          <strong>Approved Trusted Senders &amp; Recipients</strong>
          <p className="hg-small" style={{ marginTop: "0.2rem" }}>
            Only explicitly approved addresses produce verified <code>GMAIL_INCOMING_EMAIL</code> events
            or receive parent alert notifications.
          </p>
          <ul className="hg-clean-list" style={{ marginTop: "0.5rem" }}>
            {(gmailEvents?.trusted_senders ?? gmailStatus?.trusted_senders ?? []).map((ts) => (
              <li key={ts.id} className="hg-small" style={{ display: "flex", justifyContent: "space-between", gap: "0.4rem" }}>
                <span>
                  <code>{ts.email_address}</code>
                  {ts.label ? ` (${ts.label})` : ""}
                </span>
                {onRemoveTrustedSender && stepUpValid ? (
                  <button
                    type="button"
                    className="hg-btn hg-btn-ghost hg-btn-sm"
                    disabled={busy}
                    onClick={() => void onRemoveTrustedSender(ts.email_address)}
                  >
                    Remove
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
          {onAddTrustedSender ? (
            <form
              className="hg-form-grid"
              style={{ marginTop: "0.6rem" }}
              onSubmit={async (e) => {
                e.preventDefault();
                if (!trustedEmail.trim()) {
                  return;
                }
                const ok = await onAddTrustedSender({
                  email_address: trustedEmail.trim(),
                  label: trustedLabel.trim(),
                  can_send_incoming: true,
                  can_receive_notifications: true,
                });
                if (ok !== false) {
                  setTrustedEmail("");
                  setTrustedLabel("");
                }
              }}
            >
              <input
                className="hg-input"
                type="email"
                placeholder="parent@example.com"
                value={trustedEmail}
                disabled={busy || !stepUpValid}
                onChange={(e) => setTrustedEmail(e.target.value)}
                required
              />
              <input
                className="hg-input"
                type="text"
                placeholder="Label (e.g. Mom)"
                value={trustedLabel}
                disabled={busy || !stepUpValid}
                onChange={(e) => setTrustedLabel(e.target.value)}
              />
              <button
                type="submit"
                className="hg-btn hg-btn-sm"
                disabled={busy || !stepUpValid}
              >
                Approve Address
              </button>
            </form>
          ) : null}
        </div>

        <div className="hg-exp-detail-box">
          <strong>Send Authorized Parent Notification</strong>
          <p className="hg-small" style={{ marginTop: "0.2rem" }}>
            Dispatches an RFC 2822 plain-text alert via{" "}
            <code>{gmailStatus?.dedicated_account_email ?? "guardhome76@gmail.com"}</code> with
            deduplication, rate limiting &amp; retry backoff.
          </p>
          {onSendGmailNotification ? (
            <form
              className="hg-stack"
              style={{ marginTop: "0.55rem", gap: "0.45rem" }}
              onSubmit={async (e) => {
                e.preventDefault();
                if (!notifyRecipient.trim() || !notifySubject.trim()) {
                  return;
                }
                await onSendGmailNotification({
                  recipient_email: notifyRecipient.trim(),
                  notification_type: "PARENT_APPROVED_ALERT",
                  subject: notifySubject.trim(),
                  body_text: notifyBody.trim(),
                });
              }}
            >
              <input
                className="hg-input"
                type="email"
                placeholder="Authorized parent recipient"
                value={notifyRecipient}
                disabled={busy || !isConnected || !stepUpValid}
                onChange={(e) => setNotifyRecipient(e.target.value)}
                required
              />
              <input
                className="hg-input"
                type="text"
                placeholder="Subject"
                value={notifySubject}
                disabled={busy || !isConnected || !stepUpValid}
                onChange={(e) => setNotifySubject(e.target.value)}
                required
              />
              <input
                className="hg-input"
                type="text"
                placeholder="Plain-text message"
                value={notifyBody}
                disabled={busy || !isConnected || !stepUpValid}
                onChange={(e) => setNotifyBody(e.target.value)}
                required
              />
              <button
                type="submit"
                className="hg-btn hg-btn-primary hg-btn-sm"
                disabled={busy || !isConnected || !stepUpValid}
              >
                Send Parent Email Alert
              </button>
            </form>
          ) : null}
        </div>
      </div>

      {/* Incoming Email Events & Delivery Log */}
      <div className="hg-grid-2" style={{ marginBottom: "1rem" }}>
        <div className="hg-exp-detail-box">
          <strong>GMAIL_INCOMING_EMAIL Events ({(gmailEvents?.processed_messages ?? []).length})</strong>
          {(gmailEvents?.processed_messages ?? []).length === 0 ? (
            <p className="hg-small" style={{ marginTop: "0.35rem" }}>
              No incoming email events recorded yet.
            </p>
          ) : (
            <ul className="hg-clean-list" style={{ marginTop: "0.45rem" }}>
              {(gmailEvents?.processed_messages ?? []).slice(0, 10).map((ev) => (
                <li key={ev.id} className="hg-small" style={{ marginBottom: "0.35rem" }}>
                  <strong>{ev.subject}</strong> · <code>{ev.sender}</code>{" "}
                  <span className={`hg-badge ${ev.sender_verified ? "hg-badge-ok" : "hg-badge-warn"}`}>
                    {ev.sender_verified ? "Verified Sender" : ev.processing_status}
                  </span>{" "}
                  <span className="hg-badge">{ev.urgency_level}</span>
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="hg-exp-detail-box">
          <strong>Notification Delivery Log ({(gmailEvents?.notification_logs ?? []).length})</strong>
          {(gmailEvents?.notification_logs ?? []).length === 0 ? (
            <p className="hg-small" style={{ marginTop: "0.35rem" }}>
              No outbound parent notifications sent yet.
            </p>
          ) : (
            <ul className="hg-clean-list" style={{ marginTop: "0.45rem" }}>
              {(gmailEvents?.notification_logs ?? []).slice(0, 10).map((n) => (
                <li key={n.id} className="hg-small" style={{ marginBottom: "0.35rem" }}>
                  <strong>{n.subject}</strong> → <code>{n.recipient}</code>{" "}
                  <span
                    className={`hg-badge ${
                      n.delivery_status === "SENT"
                        ? "hg-badge-ok"
                        : n.delivery_status === "FAILED"
                          ? "hg-badge-warn"
                          : ""
                    }`}
                  >
                    {n.delivery_status}
                  </span>{" "}
                  <span>({formatLocalTime(n.sent_at)})</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {/* Conflicts Alert */}
      {conflicts.length > 0 ? (
        <div className="hg-alert-banner hg-alert-banner-warn" role="alert" style={{ marginBottom: "1rem" }}>
          <div>
            <strong>Schedule conflicts detected ({conflicts.length})</strong>
            <ul className="hg-clean-list">
              {conflicts.map((c) => (
                <li key={`${c.weekday}-${c.task_a_id}-${c.task_b_id}`} className="hg-small" style={{ color: "inherit" }}>
                  {formatWeekdayLabel(c.weekday)} ({c.time_range}): {c.reason}
                </li>
              ))}
            </ul>
          </div>
        </div>
      ) : null}

      {/* Pending Parent Approvals */}
      <div style={{ marginBottom: "1.25rem" }}>
        <div className="hg-card-header">
          <h3 className="hg-card-title" style={{ fontSize: "1rem" }}>
            Pending Parent Approvals ({pendingApprovals.length})
          </h3>
          {activeRoutines.length > 0 ? (
            <label className="hg-row-actions">
              <span className="hg-small">Approve into routine:</span>
              <select
                className="hg-input"
                aria-label="Target routine for approved Gmail tasks"
                style={{ width: "auto", padding: "0.35rem 0.6rem" }}
                value={targetRoutineId}
                onChange={(e) => setTargetRoutineId(e.target.value)}
              >
                {activeRoutines.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>

        {pendingApprovals.length === 0 ? (
          <p className="hg-muted">
            No pending proposed tasks. Sync Gmail when configured to extract new school or activity responsibilities.
          </p>
        ) : (
          <div className="hg-task-stack">
            {pendingApprovals.map((task) => {
              const sugg = suggestionsMap.get(task.id);
              const isEditing = editingTaskId === task.id;
              return (
                <article key={task.id} className="hg-task-card hg-task-card-child">
                  <div className="hg-task-top">
                    <span className="hg-task-title">{task.title}</span>
                    <div className="hg-row-actions">
                      <span className="hg-badge hg-badge-warn">PROPOSED</span>
                      <span className="hg-badge">
                        {task.activity_kind === "DEADLINE" ? "Deadline" : "Scheduled"} ·{" "}
                        {task.category.replaceAll("_", " ")}
                      </span>
                      <span
                        className={`hg-badge ${
                          task.confidence === "HIGH"
                            ? "hg-badge-ok"
                            : task.confidence === "LOW"
                              ? "hg-badge-warn"
                              : ""
                        }`}
                      >
                        Confidence: {task.confidence}
                      </span>
                    </div>
                  </div>

                  <p className="hg-muted">{task.description}</p>

                  <div className="hg-small">
                    <strong>Schedule:</strong> {formatWeekdayLabel(task.weekday)}
                    {task.due_date_local ? ` · Due ${task.due_date_local}` : ""}
                    {task.scheduled_time_local ? ` · At ${task.scheduled_time_local}` : ""}
                    {` · Recurrence: ${task.recurrence}`}
                  </div>

                  {task.ambiguity_note ? (
                    <div className="hg-small" style={{ color: "var(--hg-amber)" }}>
                      Needs clarification: {task.ambiguity_note}
                    </div>
                  ) : null}

                  {sugg ? (
                    <div className="hg-small">
                      Suggested slot: {formatWeekdayLabel(sugg.suggested_weekday)} at{" "}
                      {sugg.suggested_time_local} — {sugg.reason}
                    </div>
                  ) : null}

                  <div className="hg-small">
                    <strong>Source email:</strong> {task.source_reference} · Extracted{" "}
                    {formatLocalTime(task.extracted_at_utc)}
                  </div>

                  {isEditing ? (
                    <form
                      className="hg-totp-setup-box"
                      style={{ marginTop: "0.5rem" }}
                      onSubmit={async (e) => {
                        e.preventDefault();
                        const ok = await onEditTask(task.id, {
                          title: editTitle.trim(),
                          weekday: editWeekday,
                          due_date_local: editDueDate.trim() || null,
                          clear_due_date: !editDueDate.trim(),
                          scheduled_time_local: editTime.trim() || null,
                          clear_time: !editTime.trim(),
                          recurrence: editRecurrence,
                        });
                        if (ok !== false) {
                          setEditingTaskId(null);
                        }
                      }}
                    >
                      <div className="hg-form-grid">
                        <input
                          className="hg-input"
                          value={editTitle}
                          onChange={(e) => setEditTitle(e.target.value)}
                          aria-label="Edit task title"
                          required
                        />
                        <select
                          className="hg-input"
                          value={editWeekday}
                          onChange={(e) => setEditWeekday(e.target.value as TaskWeekday)}
                          aria-label="Edit task weekday"
                        >
                          {WEEKDAY_ORDER.map((d) => (
                            <option key={d} value={d}>
                              {formatWeekdayLabel(d)}
                            </option>
                          ))}
                        </select>
                        <input
                          className="hg-input"
                          type="date"
                          value={editDueDate}
                          onChange={(e) => setEditDueDate(e.target.value)}
                          aria-label="Edit due date"
                        />
                        <input
                          className="hg-input"
                          type="time"
                          value={editTime}
                          onChange={(e) => setEditTime(e.target.value)}
                          aria-label="Edit scheduled time"
                        />
                        <select
                          className="hg-input"
                          value={editRecurrence}
                          onChange={(e) => setEditRecurrence(e.target.value as RecurrencePattern)}
                          aria-label="Edit recurrence"
                        >
                          <option value="ONCE">Once</option>
                          <option value="WEEKLY">Weekly</option>
                          <option value="WEEKDAYS">Weekdays</option>
                          <option value="DAILY">Daily</option>
                        </select>
                      </div>
                      <div className="hg-actions">
                        <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
                          Save changes
                        </button>
                        <button
                          type="button"
                          className="hg-btn hg-btn-sm hg-btn-ghost"
                          onClick={() => setEditingTaskId(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    </form>
                  ) : (
                    <div className="hg-actions">
                      <button
                        type="button"
                        className="hg-btn hg-btn-ok hg-btn-sm"
                        disabled={busy}
                        onClick={() => onApproveTask(task.id, targetRoutineId, "CHILD_REPORTED")}
                      >
                        Approve into routine
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm"
                        disabled={busy}
                        onClick={() => startEdit(task)}
                      >
                        Edit / Reschedule
                      </button>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm hg-btn-danger-outline"
                        disabled={busy}
                        onClick={() => onRejectTask(task.id)}
                      >
                        Reject
                      </button>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </div>

      {/* Weekly Routine Preview */}
      <div>
        <h3 className="hg-card-title" style={{ fontSize: "1rem", marginBottom: "0.75rem" }}>
          Weekly Routine Preview
        </h3>
        <div className="hg-grid-2">
          {WEEKDAY_ORDER.map((day) => {
            const items = weeklyPlan?.grouped_by_weekday?.[day] ?? [];
            return (
              <div key={day} className="hg-exp-detail-box">
                <div className="hg-task-top">
                  <strong>{formatWeekdayLabel(day)}</strong>
                  <span className="hg-badge">{items.length}</span>
                </div>
                {items.length === 0 ? (
                  <p className="hg-small" style={{ marginTop: "0.35rem" }}>
                    No Gmail tasks on {formatWeekdayLabel(day)}.
                  </p>
                ) : (
                  <ul className="hg-clean-list" style={{ marginTop: "0.45rem" }}>
                    {items.map((item) => (
                      <li key={`${day}-${item.id}`} className="hg-small">
                        <strong>{item.scheduled_time_local ?? "Flexible"}</strong> — {item.title}{" "}
                        <span className="hg-badge">
                          {item.status === "APPROVED" ? "Approved" : "Proposed"}
                          {item.recurrence !== "ONCE" ? ` · ${item.recurrence}` : ""}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
