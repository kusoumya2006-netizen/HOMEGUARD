import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createSingleFlightRunner, isSnapshotStale } from "./actionGuard.ts";
import { ActivityView } from "./ActivityView.tsx";
import { ApiRequestError, HomeguardDemoApiClient, HomeguardParentApiClient } from "./api.ts";
import { DiagnosticsView } from "./DiagnosticsView.tsx";
import { formatGreeting } from "./formatters.ts";
import { HomeView } from "./HomeView.tsx";
import { RoutineView } from "./RoutineView.tsx";
import { SafetyView } from "./SafetyView.tsx";
import { SettingsView } from "./SettingsView.tsx";
import { SignInView } from "./SignInView.tsx";
import type {
  AccountSummary,
  ActiveParentSnapshot,
  AuditLogSummary,
  ConnectionStatus,
  DashboardSnapshot,
  DashboardTab,
  LiveStreamEventItem,
  ParentAuthSession,
  PendingTotpSetup,
  ReadinessResponse,
  Role,
  RoutineDefinition,
} from "./types.ts";

const POLL_INTERVAL_MS = 1500;

export function App() {
  const devClient = useMemo(() => new HomeguardDemoApiClient(), []);
  const parentClient = useMemo(() => new HomeguardParentApiClient(), []);

  const [activeTab, setActiveTab] = useState<DashboardTab>("home");
  const [devAvailable, setDevAvailable] = useState(true);
  const [devSnapshot, setDevSnapshot] = useState<DashboardSnapshot | null>(null);
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>("connecting");

  const [authSession, setAuthSession] = useState<ParentAuthSession | null>(null);
  const [parentSnapshot, setParentSnapshot] = useState<ActiveParentSnapshot | null>(null);
  const [routines, setRoutines] = useState<RoutineDefinition[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLogSummary[]>([]);
  const [accounts, setAccounts] = useState<AccountSummary[]>([]);
  const [pendingTotp, setPendingTotp] = useState<PendingTotpSetup | null>(null);
  const [totpChallengeRequired, setTotpChallengeRequired] = useState(false);
  const [lastBackupResult, setLastBackupResult] = useState<{
    backup_id: string;
    scrubbed_rows: number;
  } | null>(null);

  const [sseConnected, setSseConnected] = useState(false);
  const [sseLastEvent, setSseLastEvent] = useState<string | null>(null);
  const [liveEvents, setLiveEvents] = useState<LiveStreamEventItem[]>([]);

  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const singleFlightRef = useRef(createSingleFlightRunner());
  const pollInFlightRef = useRef(false);
  const pollGenRef = useRef(0);
  const wasAuthenticatedRef = useRef(false);

  const clearAuthenticatedState = useCallback((expiryNotice?: string) => {
    pollGenRef.current += 1;
    setAuthSession(null);
    setParentSnapshot(null);
    setRoutines([]);
    setAuditLogs([]);
    setAccounts([]);
    setPendingTotp(null);
    setTotpChallengeRequired(false);
    setLastBackupResult(null);
    setLiveEvents([]);
    setSseConnected(false);
    setSseLastEvent(null);
    setFeedback(null);
    if (expiryNotice) {
      setError(expiryNotice);
    }
  }, []);

  const refreshSystemAndDev = useCallback(async () => {
    const startGen = pollGenRef.current;
    try {
      const ready = await parentClient.fetchReadiness();
      if (pollGenRef.current !== startGen) {
        return;
      }
      setReadiness(ready);
      setConnectionStatus("connected");
    } catch {
      if (pollGenRef.current !== startGen) {
        return;
      }
      setConnectionStatus("disconnected");
    }

    try {
      const next = await devClient.fetchSnapshot("front_door");
      if (pollGenRef.current !== startGen) {
        return;
      }
      setDevSnapshot(next);
      setDevAvailable(true);
    } catch (err) {
      if (pollGenRef.current !== startGen) {
        return;
      }
      if (err instanceof ApiRequestError && err.status === 404) {
        setDevAvailable(false);
        setActiveTab((prev) => (prev === "diagnostics" ? "home" : prev));
      }
    }
  }, [devClient, parentClient]);

  const refreshParent = useCallback(async () => {
    const startGen = pollGenRef.current;
    try {
      const me = await parentClient.getMe();
      if (pollGenRef.current !== startGen) {
        return;
      }
      wasAuthenticatedRef.current = true;
      setAuthSession(me);
      if (me.totp_enrollment_pending) {
        setActiveTab("settings");
        setConnectionStatus("connected");
        return;
      }
      const [activeSnap, routineList] = await Promise.all([
        parentClient.getActiveSession(),
        parentClient.getRoutines(),
      ]);
      if (pollGenRef.current !== startGen) {
        return;
      }
      setParentSnapshot(activeSnap);
      setRoutines(routineList);
      setConnectionStatus("connected");

      if (me.role === "ADMIN_PARENT" && me.step_up_valid) {
        const [logsRes, acctsRes] = await Promise.allSettled([
          parentClient.getAuditLogs(50),
          parentClient.listAccounts(),
        ]);
        if (pollGenRef.current !== startGen) {
          return;
        }
        if (logsRes.status === "fulfilled") {
          setAuditLogs(logsRes.value);
        }
        if (acctsRes.status === "fulfilled") {
          setAccounts(acctsRes.value);
        }
      }
    } catch (err) {
      if (pollGenRef.current !== startGen) {
        return;
      }
      if (err instanceof ApiRequestError && err.status === 401) {
        const expired = wasAuthenticatedRef.current;
        wasAuthenticatedRef.current = false;
        clearAuthenticatedState(
          expired ? "Your parent session expired. Please sign in again." : undefined,
        );
      } else {
        setConnectionStatus("disconnected");
      }
    }
  }, [clearAuthenticatedState, parentClient]);

  useEffect(() => {
    let active = true;
    const runCycle = async () => {
      if (!active || pollInFlightRef.current) {
        return;
      }
      pollInFlightRef.current = true;
      try {
        await Promise.all([refreshSystemAndDev(), refreshParent()]);
      } finally {
        pollInFlightRef.current = false;
      }
    };
    void runCycle();
    const timer = globalThis.setInterval(() => {
      void runCycle();
    }, POLL_INTERVAL_MS);
    return () => {
      active = false;
      globalThis.clearInterval(timer);
    };
  }, [refreshSystemAndDev, refreshParent]);

  useEffect(() => {
    if (!authSession || authSession.totp_enrollment_pending || typeof EventSource === "undefined") {
      setSseConnected(false);
      return;
    }
    const source = new EventSource("/api/v1/events/stream", { withCredentials: true });
    source.onopen = () => {
      setSseConnected(true);
      void refreshParent();
      void refreshSystemAndDev();
    };
    source.onerror = () => {
      setSseConnected(false);
      if (source.readyState === EventSource.CLOSED) {
        void refreshParent();
      }
    };

    const handleEvent = (ev: Event) => {
      const msg = ev as MessageEvent<string>;
      setSseLastEvent(`${msg.type} #${msg.lastEventId || "?"}`);
      setLiveEvents((prev) => [
        {
          id: `${msg.type}-${msg.lastEventId || Date.now()}-${Math.random()}`,
          eventType: msg.type,
          receivedAtIso: new Date().toISOString(),
        },
        ...prev.slice(0, 24),
      ]);
      void refreshParent();
      void refreshSystemAndDev();
    };

    const eventNames = [
      "ArrivalStateChanged",
      "StepStatusChanged",
      "HelpRequested",
      "EmergencyTriggered",
      "StorageFaultChanged",
      "RecoveryGateChanged",
      "MicStateChanged",
      "DoorStateChanged",
    ];
    for (const name of eventNames) {
      source.addEventListener(name, handleEvent);
    }
    return () => {
      source.close();
      setSseConnected(false);
    };
  }, [authSession?.account_id, refreshParent, refreshSystemAndDev]);

  const runAction = useCallback(
    async (label: string, fn: () => Promise<unknown>): Promise<boolean> => {
      let succeeded = false;
      await singleFlightRef.current.run(async () => {
        pollGenRef.current += 1;
        setBusy(true);
        setError(null);
        setFeedback(null);
        try {
          await fn();
          setFeedback(`${label} completed.`);
          succeeded = true;
        } catch (err) {
          if (
            err instanceof ApiRequestError &&
            err.status === 401 &&
            err.message.includes("Valid TOTP code is required")
          ) {
            setTotpChallengeRequired(true);
            setError("Enter the 6-digit authenticator code for this account.");
          } else {
            setError(err instanceof Error ? err.message : `${label} could not be completed.`);
          }
        } finally {
          await refreshParent();
          await refreshSystemAndDev();
          setBusy(false);
        }
      });
      return succeeded;
    },
    [refreshParent, refreshSystemAndDev],
  );

  // Allow Diagnostics view explicitly when unauthenticated in DEVELOPMENT mode
  if (authSession === null) {
    if (devAvailable && activeTab === "diagnostics") {
      return (
        <div className="hg-app-frame">
          <header className="hg-topbar">
            <div className="hg-topbar-inner">
              <div className="hg-brand-row">
                <div className="hg-brand-cluster">
                  <span className="hg-logo-mark" aria-hidden="true">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9">
                      <path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5.5v-6h-5v6H4a1 1 0 0 1-1-1v-9.5z" />
                    </svg>
                  </span>
                  <div>
                    <div className="hg-brand-name">HOMEGUARD</div>
                    <h1 className="hg-greeting">Development Diagnostics — Simulator Only</h1>
                  </div>
                </div>
                <button
                  type="button"
                  className="hg-btn"
                  onClick={() => setActiveTab("home")}
                >
                  Back to parent sign-in
                </button>
              </div>
            </div>
          </header>
          <main className="hg-main">
            {error ? (
              <div className="hg-alert-banner hg-alert-banner-warn" role="alert" style={{ marginBottom: "1rem" }}>
                <span>{error}</span>
              </div>
            ) : null}
            {feedback ? (
              <div className="hg-alert-banner hg-alert-banner-ok" role="status" style={{ marginBottom: "1rem" }}>
                <span>{feedback}</span>
              </div>
            ) : null}
            <DiagnosticsView
              devSnapshot={devSnapshot}
              parentSnapshot={parentSnapshot}
              readiness={readiness}
              connectionStatus={connectionStatus}
              sseConnected={sseConnected}
              sseLastEvent={sseLastEvent}
              busy={busy || connectionStatus === "disconnected"}
              actions={{
                onSimulateDoorOpen: () => void runAction("Simulate door opening", () => devClient.simulateDoorOpen()),
                onResetCooldown: () => void runAction("Reset cooldown", () => devClient.resetDemoCooldown()),
                onConfirmChild: () => void runAction("Child confirmation", () => devClient.confirmArrivalChild()),
                onDismissArrival: () => void runAction("Adult dismissal", () => devClient.dismissArrival()),
                onCompleteTask: () => void runAction("Complete current task", () => devClient.completeCurrentTask()),
                onSimulateVoiceTurn: (utterance, opts) =>
                  void runAction("Voice task turn", () =>
                    devClient.simulateVoiceTurn({
                      utterance,
                      simulate_silence: opts?.simulate_silence,
                    }),
                  ),
                onRequestHelp: () => void runAction("Help request", () => devClient.requestHelp()),
                onResolveHelp: () => void runAction("Resolve Help", () => devClient.resolveHelp()),
                onEscalateHelp: () => void runAction("Help escalation", () => devClient.escalateHelp()),
                onTriggerEmergency: () => void runAction("Emergency trigger", () => devClient.triggerEmergency()),
                onAcknowledgeEmergency: () =>
                  void runAction("Silence emergency alarm", () => devClient.acknowledgeEmergency()),
                onRefresh: () => void refreshSystemAndDev(),
              }}
            />
          </main>
        </div>
      );
    }

    return (
      <SignInView
        busy={busy}
        error={error}
        devAvailable={devAvailable}
        totpRequired={totpChallengeRequired}
        onLogin={(u, p, t) =>
          void runAction("Sign in", async () => {
            const session = await parentClient.login(u, p, t);
            wasAuthenticatedRef.current = true;
            setTotpChallengeRequired(false);
            setActiveTab(session.totp_enrollment_pending ? "settings" : "home");
          })
        }
        onResetTotpChallenge={() => {
          setTotpChallengeRequired(false);
          setError(null);
        }}
        onOpenDiagnostics={devAvailable ? () => setActiveTab("diagnostics") : undefined}
      />
    );
  }

  const enrollmentLocked = Boolean(authSession.totp_enrollment_pending);
  const navItems: Array<{ id: DashboardTab; label: string }> = enrollmentLocked
    ? [{ id: "settings", label: "Settings" }]
    : [
        { id: "home", label: "Home" },
        { id: "routine", label: "Daily Routine" },
        { id: "safety", label: "Safety" },
        { id: "activity", label: "Activity" },
        { id: "settings", label: "Settings" },
      ];

  const connectionLabel =
    connectionStatus === "connected"
      ? sseConnected
        ? "Connected"
        : "Connected (polling)"
      : connectionStatus === "connecting"
        ? "Connecting"
        : "Offline";

  const snapshotStale = isSnapshotStale(
    connectionStatus,
    parentSnapshot !== null || devSnapshot !== null,
  );
  const actionsDisabled = busy || connectionStatus === "disconnected";

  return (
    <div className="hg-app-frame">
      <header className="hg-topbar">
        <div className="hg-topbar-inner">
          <div className="hg-brand-row">
            <div className="hg-brand-cluster">
              <span className="hg-logo-mark" aria-hidden="true">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9">
                  <path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5.5v-6h-5v6H4a1 1 0 0 1-1-1v-9.5z" />
                </svg>
              </span>
              <div>
                <div className="hg-brand-name">HOMEGUARD</div>
                <h1 className="hg-greeting">{formatGreeting()}, {authSession.username}</h1>
              </div>
            </div>

            <div className="hg-header-meta">
              <span
                className={`hg-status-chip ${
                  connectionStatus === "connected" ? "hg-status-chip-ok" : "hg-status-chip-warn"
                }`}
              >
                <span className="hg-status-dot" aria-hidden="true" />
                <span>{connectionLabel}</span>
              </span>
              <span className="hg-status-chip">
                {authSession.role === "ADMIN_PARENT" ? "Admin Parent" : "Caregiver"}
              </span>
              <button
                type="button"
                className="hg-btn hg-btn-ghost"
                disabled={busy}
                onClick={() =>
                  void runAction("Sign out", async () => {
                    wasAuthenticatedRef.current = false;
                    await parentClient.logout();
                    clearAuthenticatedState();
                  })
                }
              >
                Sign out
              </button>
            </div>
          </div>

          <nav className="hg-nav" aria-label="Primary household navigation">
            {navItems.map((item) => (
              <button
                key={item.id}
                type="button"
                className={`hg-nav-btn ${activeTab === item.id ? "hg-nav-btn-active" : ""}`}
                aria-current={activeTab === item.id ? "page" : undefined}
                onClick={() => setActiveTab(item.id)}
              >
                {item.label}
              </button>
            ))}

            {!enrollmentLocked && devAvailable ? (
              <button
                type="button"
                className={`hg-nav-btn hg-nav-btn-diag ${
                  activeTab === "diagnostics" ? "hg-nav-btn-active" : ""
                }`}
                aria-current={activeTab === "diagnostics" ? "page" : undefined}
                onClick={() => setActiveTab("diagnostics")}
              >
                Diagnostics
              </button>
            ) : null}
          </nav>
        </div>
      </header>

      <main className="hg-main">
        {connectionStatus === "disconnected" ? (
          <div className="hg-alert-banner hg-alert-banner-warn" role="alert" style={{ marginBottom: "1rem" }}>
            <span>
              Unable to reach the local HOMEGUARD hub right now. Reconnecting automatically.
              {snapshotStale
                ? " Showing last received status (may be stale); household actions are paused until connection returns."
                : ""}
            </span>
          </div>
        ) : null}

        {error ? (
          <div className="hg-alert-banner hg-alert-banner-warn" role="alert" style={{ marginBottom: "1rem" }}>
            <span>{error}</span>
            <button type="button" className="hg-btn hg-btn-ghost" onClick={() => setError(null)}>
              Dismiss notice
            </button>
          </div>
        ) : null}

        {feedback ? (
          <div className="hg-alert-banner hg-alert-banner-ok" role="status" style={{ marginBottom: "1rem" }}>
            <span>{feedback}</span>
            <button type="button" className="hg-btn hg-btn-ghost" onClick={() => setFeedback(null)}>
              Dismiss notice
            </button>
          </div>
        ) : null}

        {activeTab === "home" ? (
          <HomeView
            snapshot={parentSnapshot}
            routines={routines}
            door={devSnapshot?.door ?? null}
            readiness={readiness}
            busy={actionsDisabled}
            stale={snapshotStale}
            onConfirmArrival={(sid) =>
              void runAction("Confirm arrival", () => parentClient.confirmArrival(sid))
            }
            onAckEmergency={(aid) =>
              void runAction("Silence alarm", () => parentClient.ackEmergency(aid))
            }
            onNavigate={setActiveTab}
          />
        ) : activeTab === "routine" ? (
          <RoutineView
            role={authSession.role}
            snapshot={parentSnapshot}
            routines={routines}
            busy={actionsDisabled}
            stale={snapshotStale}
            onPauseSession={(sid) =>
              void runAction("Pause monitoring", () => parentClient.pauseSession(sid))
            }
            onResumeSession={(sid) =>
              void runAction("Resume monitoring", () => parentClient.resumeSession(sid))
            }
            onOverrideStep={(sid, stId, st) =>
              void runAction("Update step verification", () =>
                parentClient.overrideStep(sid, stId, st),
              )
            }
            onSaveStep={(payload) =>
              void runAction("Save routine step", () =>
                parentClient.upsertRoutineStep(payload.routineId, {
                  step_id: payload.step_id,
                  step_order: payload.step_order,
                  title: payload.title,
                  prompt_template: payload.prompt_template,
                  verification_mode: payload.verification_mode,
                  sensor_id: payload.verification_mode === "SENSOR_VERIFIED" ? payload.sensor_id : null,
                  expected_sensor_event:
                    payload.verification_mode === "SENSOR_VERIFIED"
                      ? payload.expected_sensor_event
                      : null,
                  established_physical_fact:
                    payload.verification_mode === "SENSOR_VERIFIED"
                      ? payload.established_physical_fact
                      : null,
                }),
              )
            }
          />
        ) : activeTab === "safety" ? (
          <SafetyView
            authSession={authSession}
            snapshot={parentSnapshot}
            busy={actionsDisabled}
            stale={snapshotStale}
            onAckEmergency={(aid) =>
              void runAction("Silence alarm", () => parentClient.ackEmergency(aid))
            }
            onClearEmergency={(aid) =>
              void runAction("Clear emergency", () => parentClient.clearEmergency(aid))
            }
            onAuthorizeRecovery={() =>
              void runAction("Authorize storage recovery", () => parentClient.authorizeRecovery())
            }
            onStepUp={(pw, totp) =>
              void runAction("Identity confirmation", () => parentClient.stepUp(pw, totp))
            }
          />
        ) : activeTab === "activity" ? (
          <ActivityView
            authSession={authSession}
            auditLogs={auditLogs}
            liveEvents={liveEvents}
            busy={busy}
            onRefresh={() => void refreshParent()}
            onStepUp={(pw, totp) =>
              void runAction("Identity confirmation", () => parentClient.stepUp(pw, totp))
            }
          />
        ) : activeTab === "settings" || enrollmentLocked ? (
          <SettingsView
            authSession={authSession}
            snapshot={parentSnapshot}
            readiness={readiness}
            accounts={accounts}
            pendingTotp={pendingTotp}
            lastBackupResult={lastBackupResult}
            busy={actionsDisabled}
            onStepUp={(pw, totp) =>
              void runAction("Identity confirmation", () => parentClient.stepUp(pw, totp))
            }
            onExportBackup={() =>
              void runAction("Encrypted backup export", async () => {
                const res = await parentClient.exportBackup();
                setLastBackupResult(res);
              })
            }
            onAuthorizeRecovery={() =>
              void runAction("Operational recovery check", () => parentClient.authorizeRecovery())
            }
            onSetupTotp={() =>
              void runAction("Prepare two-factor setup", async () => {
                const pending = await parentClient.setupOwnTotp();
                setPendingTotp(pending);
              })
            }
            onStepUpAndSetupTotp={(pw, totp) =>
              void runAction("Verify identity & prepare two-factor setup", async () => {
                await parentClient.stepUp(pw, totp);
                const pending = await parentClient.setupOwnTotp();
                setPendingTotp(pending);
              })
            }
            onConfirmTotp={(pendingId, totpCode, confirmReplace) =>
              void runAction("Activate two-factor authentication", async () => {
                await parentClient.confirmOwnTotp(pendingId, totpCode, confirmReplace);
                setPendingTotp(null);
              })
            }
            onCancelTotp={() =>
              void runAction("Cancel two-factor setup", async () => {
                await parentClient.cancelOwnTotp();
                setPendingTotp(null);
              })
            }
            onDisableTotp={(pw, totpCode) =>
              void runAction("Disable two-factor authentication", async () => {
                await parentClient.disableOwnTotp(pw, totpCode);
                setPendingTotp(null);
              })
            }
            onCreateAccount={(u, p, r: Role, totp) =>
              runAction(`Create household account ${u.trim()}`, async () => {
                const created = await parentClient.createAccount(u.trim(), p, r, totp);
                setAccounts((prev) => [
                  ...prev.filter((item) => item.account_id !== created.account_id),
                  created,
                ]);
              })
            }
            onRemoveAccount={(accountId, username) =>
              runAction(`Remove household member ${username}`, async () => {
                const removed = await parentClient.removeAccount(accountId);
                setAccounts((prev) =>
                  prev.filter((item) => item.account_id !== removed.account_id),
                );
              })
            }
            onLogout={() =>
              void runAction("Sign out", async () => {
                wasAuthenticatedRef.current = false;
                await parentClient.logout();
                clearAuthenticatedState();
              })
            }
          />
        ) : devAvailable ? (
          <DiagnosticsView
            devSnapshot={devSnapshot}
            parentSnapshot={parentSnapshot}
            readiness={readiness}
            connectionStatus={connectionStatus}
            sseConnected={sseConnected}
            sseLastEvent={sseLastEvent}
            busy={actionsDisabled}
            actions={{
              onSimulateDoorOpen: () => void runAction("Simulate door opening", () => devClient.simulateDoorOpen()),
              onResetCooldown: () => void runAction("Reset cooldown", () => devClient.resetDemoCooldown()),
              onConfirmChild: () => void runAction("Child confirmation", () => devClient.confirmArrivalChild()),
              onDismissArrival: () => void runAction("Adult dismissal", () => devClient.dismissArrival()),
              onCompleteTask: () => void runAction("Complete current task", () => devClient.completeCurrentTask()),
              onSimulateVoiceTurn: (utterance, opts) =>
                void runAction("Voice task turn", () =>
                  devClient.simulateVoiceTurn({
                    utterance,
                    simulate_silence: opts?.simulate_silence,
                  }),
                ),
              onRequestHelp: () => void runAction("Help request", () => devClient.requestHelp()),
              onResolveHelp: () => void runAction("Resolve Help", () => devClient.resolveHelp()),
              onEscalateHelp: () => void runAction("Help escalation", () => devClient.escalateHelp()),
              onTriggerEmergency: () => void runAction("Emergency trigger", () => devClient.triggerEmergency()),
              onAcknowledgeEmergency: () =>
                void runAction("Silence emergency alarm", () => devClient.acknowledgeEmergency()),
              onRefresh: () => void refreshSystemAndDev(),
            }}
          />
        ) : null}
      </main>
    </div>
  );
}
