import { useEffect, useMemo, useState, type ReactNode } from "react";
import { DataPrivacyCentre } from "./DataPrivacyCentre.tsx";
import { describeDoorHealth, describeMicState, formatLocalTime } from "./formatters.ts";
import { buildQrSvgPath, encodeQrMatrix } from "./qrCode.ts";
import type {
  AccountSummary,
  ActiveParentSnapshot,
  GatewayStatusResponse,
  GmailStatusResponse,
  HouseholdPolicyView,
  NasStatusResponse,
  ParentAuthSession,
  PendingTotpSetup,
  PrivacyOverviewResponse,
  ReadinessResponse,
  Role,
  RoutineDefinition,
  SessionHistoryItem,
  UpdatePolicyPayload,
} from "./types.ts";

export interface SettingsViewProps {
  authSession: ParentAuthSession;
  snapshot: ActiveParentSnapshot | null;
  readiness: ReadinessResponse | null;
  accounts: AccountSummary[];
  routines?: RoutineDefinition[];
  sessionsHistory?: SessionHistoryItem[];
  privacyOverview?: PrivacyOverviewResponse | null;
  gmailStatus?: GmailStatusResponse | null;
  gatewayStatus?: GatewayStatusResponse | null;
  nasStatus?: NasStatusResponse | null;
  intelligencePolicy?: HouseholdPolicyView | null;
  provisionedUri?: string | null;
  pendingTotp?: PendingTotpSetup | null;
  lastBackupResult: { backup_id: string; scrubbed_rows: number } | null;
  busy: boolean;
  onUpdatePolicy?: (payload: UpdatePolicyPayload) => Promise<boolean | void> | void;
  onStepUp: (password: string, totpCode: string) => void;
  onExportBackup: () => void;
  onAuthorizeRecovery: () => void;
  onSetupTotp: () => void;
  onStepUpAndSetupTotp?: (password: string, totpCode: string) => void;
  onConfirmTotp?: (pendingId: string, totpCode: string, confirmReplace: boolean) => void;
  onCancelTotp?: () => void;
  onDisableTotp?: (password: string, totpCode: string) => void;
  onCreateAccount: (
    username: string,
    password: string,
    role: Role,
    enableTotp: boolean,
  ) => Promise<boolean> | void;
  onRemoveAccount?: (accountId: string, username: string) => Promise<boolean> | void;
  onCreateRoutine?: (payload: { routine_id: string; name: string }) => Promise<boolean> | void;
  onArchiveRoutine?: (routineId: string) => void;
  onUnarchiveRoutine?: (routineId: string) => void;
  onDeleteRoutine?: (routineId: string) => void;
  onHouseholdCleanup?: (payload: {
    confirm_phrase: string;
    deactivate_caregivers: boolean;
    archive_unused_routines: boolean;
    scrub_expired_transcripts: boolean;
  }) => Promise<boolean | void> | void;
  onNavigateTab?: (tab: "routine" | "activity" | "experience") => void;
  onDisconnectGmail?: () => void;
  onSyncGmail?: () => void;
  onToggleOfflineMode?: (offlineMode: boolean) => void;
  onSyncNasBackups?: () => void;
  haBackupState?: string | null;
  integrationsPanel?: ReactNode;
  onLogout: () => void;
}

export interface RemoveMemberConfirmDialogProps {
  member: AccountSummary;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}

export function RemoveMemberConfirmDialog({
  member,
  busy,
  onCancel,
  onConfirm,
}: RemoveMemberConfirmDialogProps) {
  const roleLabel = member.role === "ADMIN_PARENT" ? "Admin Parent" : "Caregiver";
  return (
    <div
      className="hg-modal-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget && !busy) {
          onCancel();
        }
      }}
    >
      <div
        className="hg-modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="hg-remove-member-title"
      >
        <p className="hg-eyebrow">Revoke Household Access</p>
        <h3 id="hg-remove-member-title" className="hg-card-title" style={{ marginTop: "0.2rem" }}>
          Remove {member.username}?
        </h3>
        <p className="hg-small" style={{ marginTop: "0.65rem", lineHeight: 1.55 }}>
          Access for <strong>{member.username}</strong> ({roleLabel}) will be revoked immediately.
          All active sessions and pending two-factor setup for this account will stop working, and
          they will no longer be able to sign in. Historical routines, activity logs, and safety
          records remain preserved.
        </p>
        <div className="hg-actions" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="hg-btn" disabled={busy} onClick={onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className="hg-btn hg-btn-danger"
            disabled={busy}
            onClick={onConfirm}
          >
            {busy ? "Removing..." : "Confirm removal"}
          </button>
        </div>
      </div>
    </div>
  );
}

function formatTotpStatusLabel(
  status: AccountSummary["totp_status"] | ParentAuthSession["totp_status"],
  enabled: boolean,
  required?: boolean,
  pendingLocal?: boolean,
): string {
  if (enabled || status === "TOTP_ENABLED") {
    return "TOTP enabled";
  }
  if (pendingLocal || status === "ENROLLMENT_PENDING") {
    return "Enrollment pending";
  }
  if (required || status === "ENROLLMENT_REQUIRED") {
    return "Enrollment required";
  }
  return "Not enrolled";
}

export function SettingsView({
  authSession,
  snapshot,
  readiness,
  accounts,
  routines = [],
  sessionsHistory = [],
  privacyOverview = null,
  gmailStatus = null,
  gatewayStatus = null,
  nasStatus = null,
  intelligencePolicy = null,
  pendingTotp = null,
  lastBackupResult,
  busy,
  onUpdatePolicy,
  onStepUp,
  onExportBackup,
  onAuthorizeRecovery,
  onSetupTotp,
  onStepUpAndSetupTotp,
  onConfirmTotp,
  onCancelTotp,
  onDisableTotp,
  onCreateAccount,
  onRemoveAccount,
  onCreateRoutine,
  onArchiveRoutine,
  onUnarchiveRoutine,
  onDeleteRoutine,
  onHouseholdCleanup,
  onNavigateTab,
  onDisconnectGmail,
  onSyncGmail,
  onToggleOfflineMode,
  onSyncNasBackups,
  haBackupState = null,
  integrationsPanel,
  onLogout,
}: SettingsViewProps) {
  const [stepUpPassword, setStepUpPassword] = useState("");
  const [stepUpTotp, setStepUpTotp] = useState("");
  const [totpConfirmCode, setTotpConfirmCode] = useState("");
  const [confirmReplaceTotp, setConfirmReplaceTotp] = useState(false);
  const [showManualSecret, setShowManualSecret] = useState(false);
  const [showDisableForm, setShowDisableForm] = useState(false);
  const [disablePassword, setDisablePassword] = useState("");
  const [disableTotpCode, setDisableTotpCode] = useState("");
  const [newUsername, setNewUsername] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<Role>("CAREGIVER");
  const [newEnableTotp, setNewEnableTotp] = useState(false);
  const [pendingRemoval, setPendingRemoval] = useState<AccountSummary | null>(null);
  const [accountFormError, setAccountFormError] = useState<string | null>(null);
  const [showTotpStepUpPrompt, setShowTotpStepUpPrompt] = useState(false);
  const [inlineStepUpPassword, setInlineStepUpPassword] = useState("");
  const [inlineStepUpTotp, setInlineStepUpTotp] = useState("");
  const [policyRequireConfirm, setPolicyRequireConfirm] = useState(false);
  const [policyAutoStart, setPolicyAutoStart] = useState(true);
  const [policyAutoEscalate, setPolicyAutoEscalate] = useState(true);
  const [policyAutoPause, setPolicyAutoPause] = useState(true);
  const [policyArrivalTimeout, setPolicyArrivalTimeout] = useState("300");
  const [policyOverdueThreshold, setPolicyOverdueThreshold] = useState("900");
  const [policyReminderInterval, setPolicyReminderInterval] = useState("180");
  const [policyMaxReminders, setPolicyMaxReminders] = useState("3");
  const [policyRetentionDays, setPolicyRetentionDays] = useState("30");

  useEffect(() => {
    if (!intelligencePolicy) {
      return;
    }
    setPolicyRequireConfirm(intelligencePolicy.require_parent_confirm_for_routine);
    setPolicyAutoStart(intelligencePolicy.auto_start_routine_on_confirmed_arrival);
    setPolicyAutoEscalate(intelligencePolicy.auto_escalate_unconfirmed_arrival);
    setPolicyAutoPause(intelligencePolicy.auto_pause_blocked_routine);
    setPolicyArrivalTimeout(String(intelligencePolicy.arrival_confirm_timeout_sec));
    setPolicyOverdueThreshold(String(intelligencePolicy.routine_overdue_threshold_sec));
    setPolicyReminderInterval(String(intelligencePolicy.reminder_interval_sec));
    setPolicyMaxReminders(String(intelligencePolicy.max_reminders));
    setPolicyRetentionDays(String(intelligencePolicy.session_retention_days));
  }, [intelligencePolicy]);

  const qrResult = useMemo<{
    qr: { size: number; path: string } | null;
    error: string | null;
  }>(() => {
    if (!pendingTotp) {
      return { qr: null, error: null };
    }
    try {
      const matrix = encodeQrMatrix(pendingTotp.totp_provisioning_uri);
      return {
        qr: {
          size: matrix.size,
          path: buildQrSvgPath(matrix),
        },
        error: null,
      };
    } catch (err) {
      return {
        qr: null,
        error:
          err instanceof Error
            ? `Could not render QR code locally: ${err.message}`
            : "Could not render QR code locally.",
      };
    }
  }, [pendingTotp]);
  const qrData = qrResult.qr;

  const isAdmin = authSession.role === "ADMIN_PARENT";
  const micInfo = describeMicState(snapshot?.mic_state);
  const ownTotpStatusLabel = formatTotpStatusLabel(
    authSession.totp_status,
    authSession.totp_enabled,
    authSession.totp_required,
    Boolean(pendingTotp),
  );

  return (
    <div className="hg-stack">
      {authSession.totp_enrollment_pending ? (
        <div className="hg-alert-banner hg-alert-banner-warn" role="alert">
          <div>
            <strong>Two-factor enrollment required</strong>
            <div className="hg-small" style={{ color: "inherit", marginTop: "0.2rem" }}>
              Your account requires authenticator setup before accessing household controls.
              Complete QR scanning and 6-digit verification below.
            </div>
          </div>
        </div>
      ) : null}

      <div className="hg-grid-2">
        {/* Account Profile */}
        <section className="hg-card" aria-label="Parent account information">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Account</p>
              <h2 className="hg-card-title">{authSession.username}</h2>
            </div>
            <span className="hg-badge">
              {isAdmin ? "Admin Parent" : "Caregiver"}
            </span>
          </div>

          <dl className="hg-kv">
            <dt>Two-factor (TOTP)</dt>
            <dd>
              <span
                className={`hg-badge ${
                  authSession.totp_enabled
                    ? "hg-badge-ok"
                    : pendingTotp || authSession.totp_required
                      ? "hg-badge-warn"
                      : ""
                }`}
              >
                {ownTotpStatusLabel}
              </span>
            </dd>
            <dt>Step-up confirmation</dt>
            <dd>{authSession.step_up_valid ? "Verified (5-minute window)" : "Confirmation required"}</dd>
            <dt>Caregiver access</dt>
            <dd>{authSession.caregiver_accounts_enabled ? "Enabled by policy" : "Disabled by default"}</dd>
          </dl>

          <div className="hg-actions">
            {!pendingTotp ? (
              <button
                type="button"
                className="hg-btn hg-btn-primary"
                disabled={busy}
                onClick={() => {
                  setTotpConfirmCode("");
                  setConfirmReplaceTotp(false);
                  setShowManualSecret(false);
                  setShowDisableForm(false);
                  if (!authSession.step_up_valid) {
                    setShowTotpStepUpPrompt(true);
                    return;
                  }
                  setShowTotpStepUpPrompt(false);
                  onSetupTotp();
                }}
              >
                {authSession.totp_enabled ? "Rotate authenticator key" : "Enable two-factor authentication"}
              </button>
            ) : null}
            {authSession.totp_enabled && !authSession.totp_required && !pendingTotp && onDisableTotp ? (
              <button
                type="button"
                className="hg-btn"
                disabled={busy || !authSession.step_up_valid}
                onClick={() => setShowDisableForm((prev) => !prev)}
              >
                {showDisableForm ? "Keep two-factor enabled" : "Disable two-factor (TOTP)"}
              </button>
            ) : null}
            <button type="button" className="hg-btn" disabled={busy} onClick={onLogout}>
              Sign out
            </button>
          </div>

          {!pendingTotp && !authSession.step_up_valid && showTotpStepUpPrompt ? (
            <form
              className="hg-totp-setup-box"
              style={{ marginTop: "0.9rem" }}
              onSubmit={(e) => {
                e.preventDefault();
                if (onStepUpAndSetupTotp) {
                  onStepUpAndSetupTotp(inlineStepUpPassword, inlineStepUpTotp);
                } else {
                  onStepUp(inlineStepUpPassword, inlineStepUpTotp);
                }
                setInlineStepUpPassword("");
                setInlineStepUpTotp("");
                setShowTotpStepUpPrompt(false);
              }}
            >
              <strong>Step-up verification required</strong>
              <p className="hg-small" style={{ marginTop: "0.25rem" }}>
                Confirm your password to reveal the two-factor enrollment QR code.
              </p>
              <div className="hg-form-grid">
                <input
                  className="hg-input"
                  type="password"
                  placeholder="Confirm password"
                  value={inlineStepUpPassword}
                  onChange={(e) => setInlineStepUpPassword(e.target.value)}
                  required
                />
                {authSession.totp_enabled ? (
                  <input
                    className="hg-input"
                    placeholder="Current 6-digit authenticator code"
                    value={inlineStepUpTotp}
                    onChange={(e) => setInlineStepUpTotp(e.target.value)}
                    required
                  />
                ) : null}
              </div>
              <div className="hg-actions">
                <button type="submit" className="hg-btn hg-btn-primary" disabled={busy}>
                  Verify &amp; show QR code
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-ghost"
                  onClick={() => {
                    setInlineStepUpPassword("");
                    setInlineStepUpTotp("");
                    setShowTotpStepUpPrompt(false);
                  }}
                >
                  Cancel
                </button>
              </div>
            </form>
          ) : !pendingTotp && !authSession.step_up_valid ? (
            <p className="hg-small" style={{ marginTop: "0.55rem" }}>
              Confirm your password under Session Security to enable, rotate, or disable two-factor authentication.
            </p>
          ) : null}

          {showDisableForm && authSession.totp_enabled && !authSession.totp_required && onDisableTotp ? (
            <form
              className="hg-totp-setup-box"
              style={{ marginTop: "0.9rem" }}
              onSubmit={(e) => {
                e.preventDefault();
                onDisableTotp(disablePassword, disableTotpCode);
                setDisablePassword("");
                setDisableTotpCode("");
                setShowDisableForm(false);
              }}
            >
              <strong>Disable two-factor authentication</strong>
              <p className="hg-small" style={{ marginTop: "0.25rem" }}>
                Enter your password and current 6-digit authenticator code to disable TOTP.
              </p>
              <div className="hg-form-grid">
                <input
                  className="hg-input"
                  type="password"
                  placeholder="Current password"
                  value={disablePassword}
                  onChange={(e) => setDisablePassword(e.target.value)}
                  required
                />
                <input
                  className="hg-input"
                  inputMode="numeric"
                  pattern="[0-9]{6}"
                  maxLength={6}
                  placeholder="Current 6-digit TOTP"
                  value={disableTotpCode}
                  onChange={(e) => setDisableTotpCode(e.target.value.replace(/\D+/g, "").slice(0, 6))}
                  required
                />
              </div>
              <div className="hg-actions">
                <button
                  type="submit"
                  className="hg-btn hg-btn-warn"
                  disabled={busy || !disablePassword || disableTotpCode.length !== 6}
                >
                  Confirm disable TOTP
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-ghost"
                  onClick={() => {
                    setDisablePassword("");
                    setDisableTotpCode("");
                    setShowDisableForm(false);
                  }}
                >
                  Cancel
                </button>
              </div>
            </form>
          ) : null}

          {pendingTotp ? (
            <div className="hg-totp-setup-box" aria-label="Pending two-factor authenticator setup">
              <div className="hg-totp-setup-header">
                <strong>
                  {pendingTotp.replacing_active
                    ? "Verify replacement authenticator key"
                    : "Scan QR code & confirm 6-digit code"}
                </strong>
                <span className="hg-badge hg-badge-warn">Pending verification</span>
              </div>
              <p className="hg-small" style={{ marginTop: "0.35rem" }}>
                {pendingTotp.replacing_active
                  ? "Your existing authenticator key stays active until you enter a valid code and confirm replacement."
                  : "Two-factor stays disabled until you verify a 6-digit code from your authenticator app."}
                {" "}
                Expires in{" "}
                {Math.max(
                  1,
                  Math.round(
                    (Number.isFinite(pendingTotp.expires_in_seconds)
                      ? pendingTotp.expires_in_seconds
                      : 600) / 60,
                  ),
                )}{" "}
                minutes if unused.
              </p>

              <div className="hg-totp-qr-row">
                {qrData ? (
                  <div className="hg-totp-qr-frame">
                    <svg
                      role="img"
                      aria-label="Authenticator setup QR code"
                      width={176}
                      height={176}
                      viewBox={`-4 -4 ${qrData.size + 8} ${qrData.size + 8}`}
                      shapeRendering="crispEdges"
                    >
                      <rect
                        x={-4}
                        y={-4}
                        width={qrData.size + 8}
                        height={qrData.size + 8}
                        fill="#ffffff"
                      />
                      <path d={qrData.path} fill="#22201d" />
                    </svg>
                  </div>
                ) : (
                  <div className="hg-alert-banner hg-alert-banner-warn" role="alert">
                    <span>{qrResult.error ?? "Unable to display QR code. Use the manual key."}</span>
                  </div>
                )}

                <div className="hg-totp-manual-col">
                  <span className="hg-label">Account &amp; Issuer</span>
                  <p className="hg-small" style={{ marginTop: "0.2rem", marginBottom: "0.55rem" }}>
                    <strong>HOMEGUARD AI</strong> · <code>{authSession.username}</code> · TOTP · 6 digits · 30s
                  </p>
                  <span className="hg-label">Manual setup key</span>
                  <div className="hg-totp-secret-row">
                    <code className="hg-totp-secret-code">
                      {showManualSecret ? pendingTotp.manual_secret : "•••• •••• •••• ••••"}
                    </code>
                    <button
                      type="button"
                      className="hg-btn hg-btn-subtle"
                      onClick={() => setShowManualSecret((prev) => !prev)}
                    >
                      {showManualSecret ? "Hide key" : "Reveal key"}
                    </button>
                  </div>
                </div>
              </div>

              <form
                className="hg-stack"
                style={{ marginTop: "0.9rem" }}
                onSubmit={(e) => {
                  e.preventDefault();
                  onConfirmTotp?.(
                    pendingTotp.pending_id,
                    totpConfirmCode,
                    pendingTotp.replacing_active ? confirmReplaceTotp : false,
                  );
                }}
              >
                {pendingTotp.replacing_active ? (
                  <label className="hg-checkbox-row">
                    <input
                      type="checkbox"
                      checked={confirmReplaceTotp}
                      onChange={(e) => setConfirmReplaceTotp(e.target.checked)}
                      required
                    />
                    <span>I confirm replacing my active authenticator key</span>
                  </label>
                ) : null}
                <label className="hg-field">
                  <span className="hg-label">6-digit verification code</span>
                  <input
                    className="hg-input"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    pattern="[0-9]{6}"
                    maxLength={6}
                    placeholder="Enter 6-digit code"
                    value={totpConfirmCode}
                    onChange={(e) => setTotpConfirmCode(e.target.value.replace(/\D+/g, "").slice(0, 6))}
                    required
                  />
                </label>
                <div className="hg-actions" style={{ marginTop: 0 }}>
                  <button
                    type="submit"
                    className="hg-btn hg-btn-primary"
                    disabled={
                      busy ||
                      totpConfirmCode.length !== 6 ||
                      (pendingTotp.replacing_active && !confirmReplaceTotp)
                    }
                  >
                    Verify & activate TOTP
                  </button>
                  <button
                    type="button"
                    className="hg-btn hg-btn-ghost"
                    disabled={busy}
                    onClick={() => {
                      setTotpConfirmCode("");
                      setConfirmReplaceTotp(false);
                      setShowManualSecret(false);
                      onCancelTotp?.();
                    }}
                  >
                    Cancel setup
                  </button>
                </div>
              </form>
            </div>
          ) : null}
        </section>

        {/* Session & Security */}
        <section className="hg-card" aria-label="Session security and step-up verification">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Session Security</p>
              <h2 className="hg-card-title">Local browser session</h2>
            </div>
            <span
              className={`hg-badge ${
                authSession.step_up_valid ? "hg-badge-ok" : "hg-badge-warn"
              }`}
            >
              {authSession.step_up_valid ? "Step-up active" : "Step-up expired"}
            </span>
          </div>

          <dl className="hg-kv">
            <dt>Idle expiration</dt>
            <dd>30 minutes of inactivity</dd>
            <dt>Maximum session</dt>
            <dd>12 hours before fresh sign-in</dd>
            <dt>Request protection</dt>
            <dd>HttpOnly session cookie + CSRF token</dd>
          </dl>

          <form
            style={{ marginTop: "1rem", borderTop: "1px solid var(--hg-border)", paddingTop: "0.85rem" }}
            onSubmit={(e) => {
              e.preventDefault();
              onStepUp(stepUpPassword, stepUpTotp);
              setStepUpPassword("");
              setStepUpTotp("");
            }}
          >
            <div className="hg-small" style={{ marginBottom: "0.45rem" }}>
              {isAdmin
                ? "Refresh 5-minute confirmation for backups, emergency clearance, and account edits:"
                : "Refresh 5-minute confirmation for two-factor authenticator setup:"}
            </div>
            <div className="hg-form-grid">
              <input
                className="hg-input"
                type="password"
                placeholder="Confirm password"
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
            </div>
            <div className="hg-actions">
              <button type="submit" className="hg-btn hg-btn-primary" disabled={busy}>
                Verify identity
              </button>
            </div>
          </form>
        </section>

        {/* Privacy & Microphone */}
        <section className="hg-card" aria-label="Privacy and microphone controls">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Privacy</p>
              <h2 className="hg-card-title">Audio &amp; local data rules</h2>
            </div>
            <span className="hg-badge">100% local</span>
          </div>
          <dl className="hg-kv">
            <dt>Microphone status</dt>
            <dd>{micInfo.label}</dd>
            <dt>Privacy guarantee</dt>
            <dd>{micInfo.detail}</dd>
            <dt>Cloud speech / AI</dt>
            <dd>Disabled — zero external speech or cloud AI calls</dd>
            <dt>Transcript mode</dt>
            <dd>Zero-Transcript default (discarded immediately after local intent)</dd>
          </dl>
        </section>

        {/* Connected Devices & Backups */}
        <section className="hg-card" aria-label="Connected devices, backups, and recovery">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Devices &amp; Data</p>
              <h2 className="hg-card-title">Backups &amp; connected hardware</h2>
            </div>
          </div>

          <dl className="hg-kv">
            <dt>Door sensor</dt>
            <dd>
              {describeDoorHealth(snapshot?.door_adapter_health)}
              {readiness?.checks.door_adapter === "disabled" ? " (hardware API pending)" : ""}
            </dd>
            <dt>Encrypted storage</dt>
            <dd>{snapshot?.storage_unavailable ? "Degraded — recovery needed" : "SQLCipher healthy"}</dd>
            <dt>LAN exposure</dt>
            <dd>{readiness?.lan_exposure_allowed ? "Authorized LAN" : "Local loopback only"}</dd>
            {isAdmin ? (
              <>
                <dt>Gmail integration</dt>
                <dd>
                  {gmailStatus?.status ?? "DISCONNECTED"}
                  {gmailStatus?.account_email
                    ? ` (${gmailStatus.account_email}${gmailStatus.last_history_id ? ` · history ${gmailStatus.last_history_id}` : ""})`
                    : !gmailStatus?.oauth_configured
                      ? ` (set HOMEGUARD_GMAIL__CLIENT_ID for ${gmailStatus?.dedicated_account_email ?? "guardhome76@gmail.com"})`
                      : ` (dedicated account: ${gmailStatus?.dedicated_account_email ?? "guardhome76@gmail.com"})`}
                </dd>
                <dt>Gateway offline switch</dt>
                <dd>
                  {gatewayStatus?.offline_mode
                    ? "Active — all external internet requests blocked"
                    : "Allowlisted Gmail OAuth permitted"}
                </dd>
                <dt>System · Backups (Home Assistant)</dt>
                <dd>{haBackupState ?? "Not reported"}</dd>
                <dt>QNAP NAS TS-231P vault</dt>
                <dd>
                  {nasStatus ? `${nasStatus.status} · ${nasStatus.detail}` : gatewayStatus?.nas_status ?? "NOT_CONFIGURED"}
                  {nasStatus?.connected
                    ? ` (Backups: ${nasStatus.category_counts.homeguard_backups ?? 0}, Docs: ${nasStatus.category_counts.household_documents ?? 0}, AI KB: ${nasStatus.category_counts.ai_knowledge_base ?? 0})`
                    : ""}
                </dd>
              </>
            ) : null}
          </dl>

          {isAdmin ? (
            <div className="hg-actions">
              <button
                type="button"
                className="hg-btn hg-btn-primary"
                disabled={busy || !authSession.step_up_valid}
                onClick={onExportBackup}
              >
                Export encrypted backup
              </button>
              <button
                type="button"
                className="hg-btn"
                disabled={busy || !authSession.step_up_valid || Boolean(snapshot?.emergency_active)}
                onClick={onAuthorizeRecovery}
              >
                Run recovery check
              </button>
              {onNavigateTab ? (
                <button
                  type="button"
                  className="hg-btn"
                  onClick={() => onNavigateTab("routine")}
                >
                  Open Automations
                </button>
              ) : null}
              {onToggleOfflineMode ? (
                <button
                  type="button"
                  className="hg-btn"
                  disabled={busy || !authSession.step_up_valid}
                  onClick={() => onToggleOfflineMode(!Boolean(gatewayStatus?.offline_mode))}
                >
                  {gatewayStatus?.offline_mode
                    ? "Disable Strict Offline Mode"
                    : "Enable Strict Offline Mode"}
                </button>
              ) : null}
              {gmailStatus?.status === "CONNECTED" && onSyncGmail ? (
                <button type="button" className="hg-btn" disabled={busy} onClick={onSyncGmail}>
                  Sync Gmail
                </button>
              ) : null}
              {gmailStatus?.status === "CONNECTED" && onDisconnectGmail ? (
                <button
                  type="button"
                  className="hg-btn hg-btn-danger-outline"
                  disabled={busy || !authSession.step_up_valid}
                  onClick={onDisconnectGmail}
                >
                  Disconnect Gmail
                </button>
              ) : null}
              {onSyncNasBackups ? (
                <button
                  type="button"
                  className="hg-btn"
                  disabled={busy || !authSession.step_up_valid || !nasStatus?.connected || !nasStatus?.writable}
                  onClick={onSyncNasBackups}
                >
                  Sync backups to QNAP NAS
                </button>
              ) : null}
            </div>
          ) : null}

          {lastBackupResult ? (
            <p className="hg-small" style={{ marginTop: "0.75rem" }}>
              Latest verified backup: <code>{lastBackupResult.backup_id}</code> (scrubbed rows:{" "}
              {lastBackupResult.scrubbed_rows})
            </p>
          ) : null}
        </section>
      </div>

      {/* Household Accounts (ADMIN_PARENT + Step-Up) */}
      {isAdmin ? (
        <section className="hg-card" aria-label="Household parent and caregiver accounts">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Household Access</p>
              <h2 className="hg-card-title">Parent &amp; caregiver accounts</h2>
            </div>
          </div>

          {!authSession.step_up_valid ? (
            <p className="hg-muted">
              Confirm your password above to view or add household accounts.
            </p>
          ) : (
            <>
              <div className="hg-task-stack">
                {accounts
                  .filter((acc) => acc.active)
                  .map((acc) => {
                  const statusText = !acc.active
                    ? "Removed"
                    : formatTotpStatusLabel(
                        acc.totp_status,
                        acc.totp_enabled,
                        acc.totp_required,
                      );
                  const canRemove =
                    acc.active &&
                    acc.role === "CAREGIVER" &&
                    acc.account_id !== authSession.account_id;
                  return (
                    <div key={acc.account_id} className="hg-health-row">
                      <div>
                        <strong>{acc.username}</strong>{" "}
                        <span className="hg-small">
                          · {acc.role === "ADMIN_PARENT" ? "Admin Parent" : "Caregiver"} · Created{" "}
                          {formatLocalTime(acc.created_at_utc)}
                        </span>
                      </div>
                      <div className="hg-row-actions">
                        <span
                          className={`hg-badge ${
                            !acc.active
                              ? "hg-badge-warn"
                              : acc.totp_enabled
                                ? "hg-badge-ok"
                                : acc.totp_required || acc.totp_status === "ENROLLMENT_PENDING"
                                  ? "hg-badge-warn"
                                  : ""
                          }`}
                        >
                          {statusText}
                        </span>
                        {canRemove ? (
                          <button
                            type="button"
                            className="hg-btn hg-btn-sm hg-btn-danger-outline"
                            disabled={busy}
                            aria-label={`Remove ${acc.username}`}
                            onClick={() => setPendingRemoval(acc)}
                          >
                            Remove
                          </button>
                        ) : null}
                      </div>
                    </div>
                  );
                })}
              </div>

              <form
                style={{ marginTop: "1rem", borderTop: "1px solid var(--hg-border)", paddingTop: "1rem" }}
                onSubmit={async (e) => {
                  e.preventDefault();
                  const cleanUsername = newUsername.trim();
                  if (cleanUsername.length < 2) {
                    setAccountFormError("Username must be at least 2 characters.");
                    return;
                  }
                  if (newPassword.length < 8) {
                    setAccountFormError("Password must be at least 8 characters.");
                    return;
                  }
                  setAccountFormError(null);
                  const ok = await onCreateAccount(
                    cleanUsername,
                    newPassword,
                    newRole,
                    newEnableTotp,
                  );
                  if (ok !== false) {
                    setNewUsername("");
                    setNewPassword("");
                    setNewEnableTotp(false);
                  }
                }}
              >
                <strong>Add household account</strong>
                {accountFormError ? (
                  <p className="hg-small" role="alert" style={{ color: "var(--hg-crimson)", marginTop: "0.35rem" }}>
                    {accountFormError}
                  </p>
                ) : null}
                <div className="hg-form-grid">
                  <input
                    className="hg-input"
                    minLength={2}
                    placeholder="Username"
                    value={newUsername}
                    onChange={(e) => {
                      setNewUsername(e.target.value);
                      if (accountFormError) setAccountFormError(null);
                    }}
                    required
                  />
                  <input
                    className="hg-input"
                    type="password"
                    minLength={8}
                    placeholder="Password (min 8 chars)"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    required
                  />
                  <select
                    className="hg-input"
                    value={newRole}
                    onChange={(e) => setNewRole(e.target.value as Role)}
                  >
                    <option value="CAREGIVER">Caregiver</option>
                    <option value="ADMIN_PARENT">Admin Parent</option>
                  </select>
                </div>
                <label style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", marginTop: "0.65rem" }}>
                  <input
                    type="checkbox"
                    checked={newEnableTotp}
                    onChange={(e) => setNewEnableTotp(e.target.checked)}
                  />
                  <span className="hg-small">Require TOTP two-factor authentication on new account</span>
                </label>
                <div className="hg-actions">
                  <button type="submit" className="hg-btn" disabled={busy}>
                    Create account
                  </button>
                </div>
              </form>
            </>
          )}
        </section>
      ) : null}

      {isAdmin && pendingRemoval ? (
        <RemoveMemberConfirmDialog
          member={pendingRemoval}
          busy={busy}
          onCancel={() => setPendingRemoval(null)}
          onConfirm={async () => {
            const target = pendingRemoval;
            await onRemoveAccount?.(target.account_id, target.username);
            setPendingRemoval(null);
          }}
        />
      ) : null}

      <DataPrivacyCentre
        authSession={authSession}
        routines={routines}
        sessionsHistory={sessionsHistory}
        privacyOverview={privacyOverview}
        busy={busy}
        onCreateRoutine={onCreateRoutine}
        onArchiveRoutine={onArchiveRoutine}
        onUnarchiveRoutine={onUnarchiveRoutine}
        onDeleteRoutine={onDeleteRoutine}
        onHouseholdCleanup={onHouseholdCleanup}
        onNavigateTab={onNavigateTab}
      />

      {integrationsPanel ? (
        <section className="hg-stack" aria-label="Settings Home Assistant Integrations">
          {integrationsPanel}
        </section>
      ) : null}

      {intelligencePolicy ? (
        <section className="hg-card" aria-label="Household intelligence policy controls">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Parent Policy Controls</p>
              <h2 className="hg-card-title">Household automation &amp; safety policy</h2>
            </div>
            <span className="hg-badge hg-badge-ok">Auto-unlock locked OFF</span>
          </div>
          <p className="hg-muted">
            Configure when routines activate, overdue detection windows, and escalation policies.
            Automatic physical lock unlocking is permanently prohibited.
          </p>
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              await onUpdatePolicy?.({
                require_parent_confirm_for_routine: policyRequireConfirm,
                auto_start_routine_on_confirmed_arrival: policyAutoStart,
                auto_escalate_unconfirmed_arrival: policyAutoEscalate,
                auto_pause_blocked_routine: policyAutoPause,
                arrival_confirm_timeout_sec: Math.max(30, Number(policyArrivalTimeout) || 300),
                routine_overdue_threshold_sec: Math.max(30, Number(policyOverdueThreshold) || 900),
                reminder_interval_sec: Math.max(60, Number(policyReminderInterval) || 180),
                max_reminders: Math.min(5, Math.max(1, Number(policyMaxReminders) || 3)),
                session_retention_days: Math.max(1, Number(policyRetentionDays) || 30),
                allow_automatic_unlock: false,
              });
            }}
          >
            <div className="hg-form-grid">
              <label className="hg-field">
                <span className="hg-label">Arrival timeout (sec)</span>
                <input
                  className="hg-input"
                  type="number"
                  min={30}
                  max={3600}
                  value={policyArrivalTimeout}
                  onChange={(e) => setPolicyArrivalTimeout(e.target.value)}
                  disabled={!isAdmin}
                />
              </label>
              <label className="hg-field">
                <span className="hg-label">Routine overdue window (sec)</span>
                <input
                  className="hg-input"
                  type="number"
                  min={30}
                  max={14400}
                  value={policyOverdueThreshold}
                  onChange={(e) => setPolicyOverdueThreshold(e.target.value)}
                  disabled={!isAdmin}
                />
              </label>
              <label className="hg-field">
                <span className="hg-label">Reminder interval (sec)</span>
                <input
                  className="hg-input"
                  type="number"
                  min={60}
                  max={3600}
                  value={policyReminderInterval}
                  onChange={(e) => setPolicyReminderInterval(e.target.value)}
                  disabled={!isAdmin}
                />
              </label>
              <label className="hg-field">
                <span className="hg-label">Max reminders per step</span>
                <input
                  className="hg-input"
                  type="number"
                  min={1}
                  max={5}
                  value={policyMaxReminders}
                  onChange={(e) => setPolicyMaxReminders(e.target.value)}
                  disabled={!isAdmin}
                />
              </label>
              <label className="hg-field">
                <span className="hg-label">Session retention (days)</span>
                <input
                  className="hg-input"
                  type="number"
                  min={1}
                  max={365}
                  value={policyRetentionDays}
                  onChange={(e) => setPolicyRetentionDays(e.target.value)}
                  disabled={!isAdmin}
                />
              </label>
            </div>
            <div style={{ display: "grid", gap: "0.45rem", marginTop: "0.75rem" }}>
              <label style={{ display: "inline-flex", gap: "0.45rem", alignItems: "center" }}>
                <input
                  type="checkbox"
                  checked={policyRequireConfirm}
                  onChange={(e) => setPolicyRequireConfirm(e.target.checked)}
                  disabled={!isAdmin}
                />
                <span className="hg-small">Require parent confirmation before routine activation</span>
              </label>
              <label style={{ display: "inline-flex", gap: "0.45rem", alignItems: "center" }}>
                <input
                  type="checkbox"
                  checked={policyAutoStart}
                  onChange={(e) => setPolicyAutoStart(e.target.checked)}
                  disabled={!isAdmin}
                />
                <span className="hg-small">Automatically start authorised routine after confirmation</span>
              </label>
              <label style={{ display: "inline-flex", gap: "0.45rem", alignItems: "center" }}>
                <input
                  type="checkbox"
                  checked={policyAutoEscalate}
                  onChange={(e) => setPolicyAutoEscalate(e.target.checked)}
                  disabled={!isAdmin}
                />
                <span className="hg-small">Escalate unconfirmed arrivals after timeout</span>
              </label>
              <label style={{ display: "inline-flex", gap: "0.45rem", alignItems: "center" }}>
                <input
                  type="checkbox"
                  checked={policyAutoPause}
                  onChange={(e) => setPolicyAutoPause(e.target.checked)}
                  disabled={!isAdmin}
                />
                <span className="hg-small">Pause blocked routines until resolved</span>
              </label>
            </div>
            {isAdmin && onUpdatePolicy ? (
              <div className="hg-actions">
                <button
                  type="submit"
                  className="hg-btn hg-btn-primary"
                  disabled={busy || !authSession.step_up_valid}
                >
                  {authSession.step_up_valid
                    ? "Save household policy"
                    : "Confirm identity above to save policy"}
                </button>
              </div>
            ) : null}
          </form>
        </section>
      ) : null}
    </div>
  );
}
