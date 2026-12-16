import { useState } from "react";
import { describeArrivalStatus, formatLocalTime } from "./formatters.ts";
import type {
  ParentAuthSession,
  PrivacyOverviewResponse,
  RoutineDefinition,
  SessionHistoryItem,
} from "./types.ts";

export interface DataPrivacyCentreProps {
  authSession: ParentAuthSession;
  routines: RoutineDefinition[];
  sessionsHistory: SessionHistoryItem[];
  privacyOverview: PrivacyOverviewResponse | null;
  busy: boolean;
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
}

export function DataPrivacyCentre({
  authSession,
  routines,
  sessionsHistory,
  privacyOverview,
  busy,
  onCreateRoutine,
  onArchiveRoutine,
  onUnarchiveRoutine,
  onDeleteRoutine,
  onHouseholdCleanup,
  onNavigateTab,
}: DataPrivacyCentreProps) {
  const isAdmin = authSession.role === "ADMIN_PARENT";
  const [newRoutineName, setNewRoutineName] = useState("");
  const [confirmDeleteRoutine, setConfirmDeleteRoutine] = useState<RoutineDefinition | null>(null);
  const [showCleanupDialog, setShowCleanupDialog] = useState(false);
  const [deactivateCaregivers, setDeactivateCaregivers] = useState(false);
  const [archiveUnusedRoutines, setArchiveUnusedRoutines] = useState(false);
  const [scrubTranscripts, setScrubTranscripts] = useState(true);
  const [confirmPhrase, setConfirmPhrase] = useState("");
  const [cleanupError, setCleanupError] = useState<string | null>(null);

  return (
    <section className="hg-card" aria-label="Data and Privacy Centre">
      <div className="hg-card-header">
        <div>
          <p className="hg-eyebrow">Data &amp; Privacy Centre</p>
          <h2 className="hg-card-title">Lifecycle governance, history &amp; local privacy</h2>
        </div>
        <span className="hg-badge">SQLCipher · Local-Only</span>
      </div>

      {/* 1. Privacy Information & Guarantees */}
      <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }}>
        <div className="hg-card-header">
          <h3 className="hg-card-title" style={{ fontSize: "1rem" }}>
            What HOMEGUARD stores &amp; protects
          </h3>
          <span className="hg-badge hg-badge-ok">
            {privacyOverview?.zero_transcript_mode ?? true
              ? "Zero-Transcript Mode Active"
              : `Transcript TTL: ${privacyOverview?.transcript_ttl_days ?? 0}d`}
          </span>
        </div>

        <dl className="hg-kv">
          <dt>Encryption &amp; isolation</dt>
          <dd>
            {privacyOverview?.encryption ??
              "SQLCipher AES-256 encrypted local database (0700 directory)"}
          </dd>
          <dt>Demo vs household</dt>
          <dd>
            {privacyOverview?.demo_separation ??
              "Experience Centre demos use an isolated temporary sandbox and never alter household records."}
          </dd>
          <dt>Audit logs</dt>
          <dd>
            Append-only SQLCipher triggers enforce immutability (
            {privacyOverview?.counts.immutable_audit_events ?? "—"} preserved records). Audit logs
            cannot be edited or wiped from the dashboard.
          </dd>
        </dl>

        <div className="hg-grid-2" style={{ marginTop: "0.75rem" }}>
          <div>
            <p className="hg-small">
              <strong>Stored data categories:</strong>
            </p>
            <ul className="hg-clean-list">
              {(privacyOverview?.stored_categories ?? []).map((item) => (
                <li key={item.category} className="hg-small">
                  <strong>{item.category}:</strong> {item.purpose} ({item.deletable}).
                </li>
              ))}
            </ul>
          </div>
          <div>
            <p className="hg-small">
              <strong>Never logged or retained on disk:</strong>
            </p>
            <ul className="hg-clean-list">
              {(
                privacyOverview?.never_logged_or_retained ?? [
                  "Raw child audio recordings and PCM buffers",
                  "Voice transcripts in Zero-Transcript Privacy Mode",
                  "Passwords, hashes, TOTP secrets, tokens, and DB keys",
                ]
              ).map((item) => (
                <li key={item} className="hg-small">
                  {item}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </div>

      {/* 2. Routine Lifecycle Management */}
      <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }}>
        <div className="hg-card-header">
          <div>
            <h3 className="hg-card-title" style={{ fontSize: "1rem" }}>
              Routine lifecycle &amp; safeguarded deletion
            </h3>
            <p className="hg-small">
              Edit or reorder individual steps in Daily Routine. Deleting a routine with historical
              sessions is blocked automatically to preserve safety evidence — archive it instead.
            </p>
          </div>
          {onNavigateTab ? (
            <button
              type="button"
              className="hg-btn hg-btn-sm"
              onClick={() => onNavigateTab("routine")}
            >
              Manage steps
            </button>
          ) : null}
        </div>

        <div className="hg-task-stack">
          {routines.map((rt) => (
            <div key={rt.id} className="hg-health-row">
              <div>
                <strong>{rt.name}</strong>{" "}
                <span className="hg-small">
                  ({rt.steps.length} steps · {rt.active ? "Active" : "Archived"})
                </span>
              </div>
              {isAdmin ? (
                <div className="hg-row-actions">
                  {rt.active ? (
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm"
                      disabled={busy}
                      onClick={() => onArchiveRoutine?.(rt.id)}
                    >
                      Archive
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm"
                      disabled={busy}
                      onClick={() => onUnarchiveRoutine?.(rt.id)}
                    >
                      Restore
                    </button>
                  )}
                  <button
                    type="button"
                    className="hg-btn hg-btn-sm hg-btn-danger-outline"
                    disabled={busy}
                    onClick={() => setConfirmDeleteRoutine(rt)}
                  >
                    Delete routine
                  </button>
                </div>
              ) : null}
            </div>
          ))}
        </div>

        {isAdmin && onCreateRoutine ? (
          <form
            className="hg-exp-inline-form"
            style={{ marginTop: "0.75rem" }}
            onSubmit={async (e) => {
              e.preventDefault();
              const clean = newRoutineName.trim();
              if (clean.length < 2) {
                return;
              }
              const slug = clean
                .toLowerCase()
                .replace(/[^a-z0-9]+/g, "-")
                .replace(/^-|-$/g, "")
                .slice(0, 32);
              const ok = await onCreateRoutine({
                routine_id: `routine-${slug || "custom"}-${Date.now().toString(36)}`,
                name: clean,
              });
              if (ok !== false) {
                setNewRoutineName("");
              }
            }}
          >
            <input
              className="hg-input"
              aria-label="New household routine name"
              placeholder="New routine name (e.g. Weekend Morning)"
              value={newRoutineName}
              minLength={2}
              onChange={(e) => setNewRoutineName(e.target.value)}
            />
            <button type="submit" className="hg-btn hg-btn-sm" disabled={busy}>
              Create routine
            </button>
          </form>
        ) : null}
      </div>

      {/* 3. Session History (Read-Only Evidence Preservation) */}
      <div className="hg-exp-detail-box" style={{ marginBottom: "1rem" }}>
        <div className="hg-card-header">
          <div>
            <h3 className="hg-card-title" style={{ fontSize: "1rem" }}>
              Session history &amp; preserved safety evidence
            </h3>
            <p className="hg-small">
              Completed arrival and routine sessions stay read-only so safety audits remain intact.
            </p>
          </div>
          {onNavigateTab ? (
            <button
              type="button"
              className="hg-btn hg-btn-sm"
              onClick={() => onNavigateTab("activity")}
            >
              View audit timeline
            </button>
          ) : null}
        </div>

        {sessionsHistory.length === 0 ? (
          <p className="hg-muted">No recorded household sessions yet.</p>
        ) : (
          <div className="hg-task-stack">
            {sessionsHistory.slice(0, 8).map((sess) => (
              <div key={sess.session_id} className="hg-health-row">
                <div>
                  <strong>{sess.routine_name}</strong>{" "}
                  <span className="hg-small">
                    · {describeArrivalStatus(sess.arrival_status).headline} ·{" "}
                    {sess.completed_step_count}{" "}
                    recorded steps · {formatLocalTime(sess.started_at_utc)}
                  </span>
                </div>
                <span className="hg-badge">Preserved (Audit-linked)</span>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 4. Controlled Household Data Governance */}
      {isAdmin ? (
        <div className="hg-exp-detail-box">
          <div className="hg-card-header">
            <div>
              <h3 className="hg-card-title" style={{ fontSize: "1rem" }}>
                Controlled household data governance
              </h3>
              <p className="hg-small">
                Step-up verified cleanup for caregiver access, unused secondary routines, and
                expired optional transcripts. Immutable audit logs, completed sessions, and safety
                evidence are never erased.
              </p>
            </div>
            <button
              type="button"
              className="hg-btn hg-btn-sm hg-btn-danger-outline"
              disabled={busy || !authSession.step_up_valid}
              onClick={() => {
                setCleanupError(null);
                setShowCleanupDialog(true);
              }}
            >
              Review cleanup options
            </button>
          </div>
          {!authSession.step_up_valid ? (
            <p className="hg-small">
              Complete quick identity confirmation above before executing household governance
              actions.
            </p>
          ) : null}
        </div>
      ) : null}

      {confirmDeleteRoutine ? (
        <div
          className="hg-modal-backdrop"
          role="presentation"
          onClick={(e) => {
            if (e.target === e.currentTarget && !busy) {
              setConfirmDeleteRoutine(null);
            }
          }}
        >
          <div
            className="hg-modal-card"
            role="dialog"
            aria-modal="true"
            aria-labelledby="hg-del-routine-title"
          >
            <p className="hg-eyebrow">Safeguarded Routine Deletion</p>
            <h3 id="hg-del-routine-title" className="hg-card-title">
              Delete &ldquo;{confirmDeleteRoutine.name}&rdquo;?
            </h3>
            <p className="hg-small" style={{ marginTop: "0.6rem", lineHeight: 1.55 }}>
              Deletion removes unreferenced steps permanently. If any session or reminder record
              references this routine, deletion will be blocked cleanly to preserve historical safety
              evidence — use Archive instead.
            </p>
            <div className="hg-actions" style={{ justifyContent: "flex-end" }}>
              <button
                type="button"
                className="hg-btn"
                disabled={busy}
                onClick={() => setConfirmDeleteRoutine(null)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="hg-btn hg-btn-danger"
                disabled={busy}
                onClick={() => {
                  const targetId = confirmDeleteRoutine.id;
                  setConfirmDeleteRoutine(null);
                  onDeleteRoutine?.(targetId);
                }}
              >
                Confirm routine deletion
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {showCleanupDialog ? (
        <div
          className="hg-modal-backdrop"
          role="presentation"
          onClick={(e) => {
            if (e.target === e.currentTarget && !busy) {
              setShowCleanupDialog(false);
            }
          }}
        >
          <div
            className="hg-modal-card"
            role="dialog"
            aria-modal="true"
            aria-labelledby="hg-household-cleanup-title"
          >
            <p className="hg-eyebrow">Step-Up Protected Data Governance</p>
            <h3 id="hg-household-cleanup-title" className="hg-card-title">
              Household cleanup confirmation
            </h3>
            <p className="hg-small" style={{ marginTop: "0.55rem", lineHeight: 1.5 }}>
              Select the non-destructive cleanup tasks to run inside SQLCipher. Immutable{" "}
              <code>AUDIT_LOGS</code>, historical arrival sessions, safety evidence, and your
              Admin Parent account remain preserved.
            </p>

            <div className="hg-stack" style={{ gap: "0.55rem", marginTop: "0.85rem" }}>
              <label className="hg-checkbox-row">
                <input
                  type="checkbox"
                  checked={deactivateCaregivers}
                  onChange={(e) => setDeactivateCaregivers(e.target.checked)}
                />
                <span>Soft-deactivate active Caregiver accounts &amp; revoke their sessions</span>
              </label>
              <label className="hg-checkbox-row">
                <input
                  type="checkbox"
                  checked={archiveUnusedRoutines}
                  onChange={(e) => setArchiveUnusedRoutines(e.target.checked)}
                />
                <span>Archive unused secondary routines (keeps default &amp; open sessions)</span>
              </label>
              <label className="hg-checkbox-row">
                <input
                  type="checkbox"
                  checked={scrubTranscripts}
                  onChange={(e) => setScrubTranscripts(e.target.checked)}
                />
                <span>Scrub any expired optional transcript rows</span>
              </label>
            </div>

            <div style={{ marginTop: "0.85rem" }}>
              <label className="hg-small" htmlFor="hg-cleanup-phrase">
                Type <code>CONFIRM HOUSEHOLD CLEANUP</code> to proceed:
              </label>
              <input
                id="hg-cleanup-phrase"
                className="hg-input"
                style={{ marginTop: "0.35rem" }}
                value={confirmPhrase}
                onChange={(e) => setConfirmPhrase(e.target.value)}
                placeholder="CONFIRM HOUSEHOLD CLEANUP"
              />
            </div>

            {cleanupError ? (
              <p className="hg-small" role="alert" style={{ color: "var(--hg-crimson)", marginTop: "0.45rem" }}>
                {cleanupError}
              </p>
            ) : null}

            <div className="hg-actions" style={{ justifyContent: "flex-end" }}>
              <button
                type="button"
                className="hg-btn"
                disabled={busy}
                onClick={() => setShowCleanupDialog(false)}
              >
                Cancel
              </button>
              <button
                type="button"
                className="hg-btn hg-btn-danger"
                disabled={busy}
                onClick={async () => {
                  if (confirmPhrase.trim().toUpperCase() !== "CONFIRM HOUSEHOLD CLEANUP") {
                    setCleanupError("Please type CONFIRM HOUSEHOLD CLEANUP exactly.");
                    return;
                  }
                  if (!deactivateCaregivers && !archiveUnusedRoutines && !scrubTranscripts) {
                    setCleanupError("Select at least one cleanup action.");
                    return;
                  }
                  setCleanupError(null);
                  const ok = await onHouseholdCleanup?.({
                    confirm_phrase: confirmPhrase,
                    deactivate_caregivers: deactivateCaregivers,
                    archive_unused_routines: archiveUnusedRoutines,
                    scrub_expired_transcripts: scrubTranscripts,
                  });
                  if (ok !== false) {
                    setConfirmPhrase("");
                    setShowCleanupDialog(false);
                  }
                }}
              >
                Execute cleanup
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </section>
  );
}
