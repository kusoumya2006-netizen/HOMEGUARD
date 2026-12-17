import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  computeNextPollDelayMs,
  createSingleFlightRunner,
  isSnapshotStale,
} from "./actionGuard.ts";
import { ActivityView } from "./ActivityView.tsx";
import { ApiRequestError, HomeguardDemoApiClient, HomeguardParentApiClient } from "./api.ts";
import {
  CompanionView,
  type BriefingHorizonChoice,
  type CompanionChatTurn,
} from "./CompanionView.tsx";
import { DiagnosticsView } from "./DiagnosticsView.tsx";
import { ExperienceCentreView } from "./ExperienceCentreView.tsx";
import { FamilyView } from "./FamilyView.tsx";
import { formatGreeting } from "./formatters.ts";
import { HomeguardGuideDrawer, type GuideMessageItem } from "./HomeguardGuideDrawer.tsx";
import { HomeView } from "./HomeView.tsx";
import { OperationsView } from "./OperationsView.tsx";
import { ResourcesView } from "./ResourcesView.tsx";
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
  ExperienceArchitectureResponse,
  ExperienceDemoState,
  GatewayStatusResponse,
  GmailStatusResponse,
  HouseholdBriefingResponse,
  HouseholdOverviewResponse,
  LiveStreamEventItem,
  NasStatusResponse,
  OperationsDevicesResponse,
  ParentAuthSession,
  PendingTotpSetup,
  PrivacyOverviewResponse,
  ReadinessResponse,
  Role,
  RoutineDefinition,
  SessionHistoryItem,
  WeeklyPlanResponse,
} from "./types.ts";

const VALID_TABS: ReadonlySet<DashboardTab> = new Set([
  "home",
  "family",
  "routine",
  "operations",
  "resources",
  "companion",
  "safety",
  "activity",
  "experience",
  "settings",
  "diagnostics",
]);

function readTabFromHash(): DashboardTab {
  if (typeof window === "undefined") {
    return "home";
  }
  const hashRaw = window.location.hash.replace(/^#\/?/, "").trim() as DashboardTab;
  if (VALID_TABS.has(hashRaw)) {
    return hashRaw;
  }
  const pathRaw = window.location.pathname.replace(/^\/+|\/+$/g, "").trim() as DashboardTab;
  if (VALID_TABS.has(pathRaw)) {
    return pathRaw;
  }
  return "home";
}

export function App() {
  const devClient = useMemo(() => new HomeguardDemoApiClient(), []);
  const parentClient = useMemo(() => new HomeguardParentApiClient(), []);
  const configError = parentClient.configurationError;

  const [activeTab, setActiveTab] = useState<DashboardTab>(() => readTabFromHash());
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
  const [sessionsHistory, setSessionsHistory] = useState<SessionHistoryItem[]>([]);
  const [privacyOverview, setPrivacyOverview] = useState<PrivacyOverviewResponse | null>(null);
  const [gmailStatus, setGmailStatus] = useState<GmailStatusResponse | null>(null);
  const [weeklyPlan, setWeeklyPlan] = useState<WeeklyPlanResponse | null>(null);
  const [householdOverview, setHouseholdOverview] = useState<HouseholdOverviewResponse | null>(null);
  const [operationsDevices, setOperationsDevices] = useState<OperationsDevicesResponse | null>(null);
  const [gatewayStatus, setGatewayStatus] = useState<GatewayStatusResponse | null>(null);
  const [nasStatus, setNasStatus] = useState<NasStatusResponse | null>(null);
  const [companionBriefing, setCompanionBriefing] = useState<HouseholdBriefingResponse | null>(null);
  const [briefingHorizon, setBriefingHorizon] = useState<BriefingHorizonChoice>("auto");
  const [companionTurns, setCompanionTurns] = useState<CompanionChatTurn[]>([]);
  const [companionBusy, setCompanionBusy] = useState(false);
  const [experienceDemo, setExperienceDemo] = useState<ExperienceDemoState | null>(null);
  const [experienceArch, setExperienceArch] = useState<ExperienceArchitectureResponse | null>(null);
  const [guideOpen, setGuideOpen] = useState(false);
  const [guideMinimized, setGuideMinimized] = useState(false);
  const [guidePresentationMode, setGuidePresentationMode] = useState(false);
  const [guideBusy, setGuideBusy] = useState(false);
  const [guideMessages, setGuideMessages] = useState<GuideMessageItem[]>([]);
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
  const pendingRefreshRef = useRef(false);
  const pollCycleCountRef = useRef(0);
  const pollGenRef = useRef(0);
  const wasAuthenticatedRef = useRef(false);
  const initialAuthProbeDoneRef = useRef(false);
  const devProbeDoneRef = useRef(false);
  const consecutiveFailuresRef = useRef(0);
  const viewingDiagnosticsRef = useRef(activeTab === "diagnostics");
  viewingDiagnosticsRef.current = activeTab === "diagnostics";

  const clearAuthenticatedState = useCallback((expiryNotice?: string) => {
    pollGenRef.current += 1;
    setAuthSession(null);
    setParentSnapshot(null);
    setRoutines([]);
    setAuditLogs([]);
    setAccounts([]);
    setPendingTotp(null);
    setTotpChallengeRequired(false);
    setSessionsHistory([]);
    setPrivacyOverview(null);
    setGmailStatus(null);
    setWeeklyPlan(null);
    setHouseholdOverview(null);
    setOperationsDevices(null);
    setGatewayStatus(null);
    setNasStatus(null);
    setCompanionBriefing(null);
    setCompanionTurns([]);
    setExperienceDemo(null);
    setExperienceArch(null);
    setGuideMessages([]);
    setGuideOpen(false);
    setLastBackupResult(null);
    setLiveEvents([]);
    setSseConnected(false);
    setSseLastEvent(null);
    setFeedback(null);
    if (expiryNotice) {
      setError(expiryNotice);
    }
  }, []);

  const refreshSystemAndDev = useCallback(async (): Promise<boolean> => {
    const startGen = pollGenRef.current;
    if (configError) {
      setConnectionStatus("disconnected");
      setDevAvailable(false);
      return false;
    }
    try {
      const ready = await parentClient.fetchReadiness();
      if (pollGenRef.current !== startGen) {
        return false;
      }
      consecutiveFailuresRef.current = 0;
      setReadiness(ready);
      setConnectionStatus("connected");
    } catch (err) {
      if (pollGenRef.current !== startGen) {
        return false;
      }
      consecutiveFailuresRef.current += 1;
      setConnectionStatus("disconnected");
      if (
        err instanceof ApiRequestError &&
        err.status === 404 &&
        typeof window !== "undefined" &&
        window.location.protocol === "https:" &&
        !parentClient.getBaseUrl()
      ) {
        setError(
          "No HOMEGUARD backend origin configured (VITE_HOMEGUARD_API_BASE_URL). Configure a secured HTTPS origin for your HOMEGUARD hub.",
        );
      }
      return false;
    }

    const shouldFetchDev =
      wasAuthenticatedRef.current || viewingDiagnosticsRef.current || !devProbeDoneRef.current;
    if (!shouldFetchDev) {
      return true;
    }

    try {
      const next = await devClient.fetchSnapshot("front_door");
      if (pollGenRef.current !== startGen) {
        return true;
      }
      devProbeDoneRef.current = true;
      setDevSnapshot(next);
      setDevAvailable(true);
    } catch (err) {
      if (pollGenRef.current !== startGen) {
        return true;
      }
      if (err instanceof ApiRequestError && (err.status === 404 || err.status === 405)) {
        devProbeDoneRef.current = true;
        setDevAvailable(false);
        setActiveTab((prev) => (prev === "diagnostics" ? "home" : prev));
      }
    }
    return true;
  }, [configError, devClient, parentClient]);

  const refreshParent = useCallback(
    async (includeSecondary = true) => {
      if (configError) {
        setConnectionStatus("disconnected");
        return;
      }
      if (!wasAuthenticatedRef.current && initialAuthProbeDoneRef.current) {
        return;
      }
      const startGen = pollGenRef.current;
      try {
        const me = await parentClient.getMe();
        if (pollGenRef.current !== startGen) {
          return;
        }
        initialAuthProbeDoneRef.current = true;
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

        if (!includeSecondary) {
          return;
        }

        const secondaryRequests: [
          Promise<SessionHistoryItem[]>,
          Promise<PrivacyOverviewResponse>,
          Promise<AuditLogSummary[]>?,
          Promise<AccountSummary[]>?,
        ] = [
          parentClient.getSessionsHistory(30),
          parentClient.getPrivacyOverview(),
        ];
        const canFetchAdmin = me.role === "ADMIN_PARENT" && me.step_up_valid;
        if (canFetchAdmin) {
          secondaryRequests.push(parentClient.getAuditLogs(50), parentClient.listAccounts());
        }

        const [histRes, privRes, logsRes, acctsRes] = await Promise.allSettled(secondaryRequests);
        if (pollGenRef.current !== startGen) {
          return;
        }
        if (histRes.status === "fulfilled") {
          setSessionsHistory(histRes.value);
        }
        if (privRes.status === "fulfilled") {
          setPrivacyOverview(privRes.value);
        }
        if (logsRes && logsRes.status === "fulfilled") {
          setAuditLogs(logsRes.value as AuditLogSummary[]);
        }
        if (acctsRes && acctsRes.status === "fulfilled") {
          setAccounts(acctsRes.value as AccountSummary[]);
        }
        const [hhRes, opsRes, gwRes, brRes] = await Promise.allSettled([
          parentClient.getHouseholdOverview(),
          parentClient.getOperationsDevices(),
          parentClient.getGatewayStatus(),
          parentClient.getCompanionBriefing("parent", briefingHorizon),
        ]);
        if (pollGenRef.current !== startGen) {
          return;
        }
        if (hhRes.status === "fulfilled") {
          setHouseholdOverview(hhRes.value);
        }
        if (opsRes.status === "fulfilled") {
          setOperationsDevices(opsRes.value);
        }
        if (gwRes.status === "fulfilled") {
          setGatewayStatus(gwRes.value);
        }
        if (brRes.status === "fulfilled") {
          setCompanionBriefing(brRes.value);
        }
        if (me.role === "ADMIN_PARENT") {
          const [gStatusRes, gPlanRes, nasRes] = await Promise.allSettled([
            parentClient.getGmailStatus(),
            parentClient.getWeeklyPlan(),
            parentClient.getNasStatus(),
          ]);
          if (pollGenRef.current !== startGen) {
            return;
          }
          if (gStatusRes.status === "fulfilled") {
            setGmailStatus(gStatusRes.value);
          }
          if (gPlanRes.status === "fulfilled") {
            setWeeklyPlan(gPlanRes.value);
          }
          if (nasRes.status === "fulfilled") {
            setNasStatus(nasRes.value);
          }
        }
      } catch (err) {
        if (pollGenRef.current !== startGen) {
          return;
        }
        if (err instanceof ApiRequestError && err.status === 401) {
          initialAuthProbeDoneRef.current = true;
          const expired = wasAuthenticatedRef.current;
          wasAuthenticatedRef.current = false;
          clearAuthenticatedState(
            expired ? "Your parent session expired. Please sign in again." : undefined,
          );
        } else {
          consecutiveFailuresRef.current += 1;
          setConnectionStatus("disconnected");
        }
      }
    },
    [briefingHorizon, clearAuthenticatedState, configError, parentClient],
  );

  const runCoalescedRefresh = useCallback(
    async (includeSecondary = false) => {
      if (pollInFlightRef.current) {
        pendingRefreshRef.current = true;
        return;
      }
      pollInFlightRef.current = true;
      try {
        const readyOk = await refreshSystemAndDev();
        if (readyOk) {
          await refreshParent(includeSecondary);
        }
      } finally {
        pollInFlightRef.current = false;
        if (pendingRefreshRef.current) {
          pendingRefreshRef.current = false;
          void runCoalescedRefresh(true);
        }
      }
    },
    [refreshParent, refreshSystemAndDev],
  );

  useEffect(() => {
    if (typeof window === "undefined") {
      return undefined;
    }
    const targetHash = `#/${activeTab}`;
    if (window.location.hash !== targetHash) {
      window.history.replaceState(null, "", targetHash);
    }
    const onHashChange = () => {
      const next = readTabFromHash();
      setActiveTab(next === "diagnostics" && !devAvailable ? "home" : next);
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, [activeTab, devAvailable]);

  const isAuthenticated = authSession !== null;
  const isViewingDiagnostics = activeTab === "diagnostics";

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof globalThis.setTimeout> | null = null;

    const scheduleNext = () => {
      if (!active) {
        return;
      }
      const delayMs = computeNextPollDelayMs({
        configError: Boolean(configError),
        authenticated: isAuthenticated,
        sseConnected,
        consecutiveFailures: consecutiveFailuresRef.current,
        viewingDiagnostics: isViewingDiagnostics,
      });
      if (delayMs === null) {
        return;
      }
      timer = globalThis.setTimeout(() => {
        void runCycle();
      }, delayMs);
    };

    const runCycle = async () => {
      if (!active) {
        return;
      }
      if (isAuthenticated) {
        pollCycleCountRef.current += 1;
      }
      const includeSecondary =
        isAuthenticated &&
        (pollCycleCountRef.current <= 1 || pollCycleCountRef.current % 4 === 0);
      await runCoalescedRefresh(includeSecondary);
      scheduleNext();
    };

    void runCycle();
    return () => {
      active = false;
      if (timer !== null) {
        globalThis.clearTimeout(timer);
      }
    };
  }, [configError, isAuthenticated, isViewingDiagnostics, runCoalescedRefresh, sseConnected]);

  const accountId = authSession?.account_id ?? null;
  const enrollmentPending = Boolean(authSession?.totp_enrollment_pending);

  useEffect(() => {
    if (!accountId || enrollmentPending || typeof EventSource === "undefined") {
      setSseConnected(false);
      return;
    }
    const streamUrl = `${parentClient.getBaseUrl()}/api/v1/events/stream`;
    const source = new EventSource(streamUrl, { withCredentials: true });
    source.onopen = () => {
      setSseConnected(true);
      void runCoalescedRefresh(true);
    };
    source.onerror = () => {
      setSseConnected(false);
      if (source.readyState === EventSource.CLOSED) {
        void runCoalescedRefresh(false);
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
      void runCoalescedRefresh(true);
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
  }, [accountId, enrollmentPending, parentClient, runCoalescedRefresh]);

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
          const postActions: Array<Promise<unknown>> = [refreshSystemAndDev()];
          if (wasAuthenticatedRef.current) {
            postActions.unshift(refreshParent(true));
          }
          await Promise.allSettled(postActions);
          setBusy(false);
        }
      });
      return succeeded;
    },
    [refreshParent, refreshSystemAndDev],
  );

  const loadExperienceData = useCallback(async () => {
    try {
      const [demoState, arch] = await Promise.all([
        parentClient.getExperienceDemo(),
        experienceArch ? Promise.resolve(experienceArch) : parentClient.getExperienceArchitecture(),
      ]);
      setExperienceDemo(demoState);
      setExperienceArch(arch);
    } catch {
      // Handled by connection / action feedback banners.
    }
  }, [experienceArch, parentClient]);

  useEffect(() => {
    if (activeTab === "experience" && accountId && !enrollmentPending) {
      void loadExperienceData();
    }
  }, [activeTab, accountId, enrollmentPending, loadExperienceData]);

  const askGuide = async (opts: {
    question: string;
    skillLevel: "beginner" | "technical";
    presentationMode: boolean;
  }) => {
    setGuideBusy(true);
    setGuideMessages((prev) => [
      ...prev,
      { id: `u-${Date.now()}`, role: "user", text: opts.question },
    ]);
    try {
      const resp = await parentClient.askHomeguardGuide({
        question: opts.question,
        section: activeTab,
        skill_level: opts.skillLevel,
        presentation_mode: opts.presentationMode,
      });
      setGuideMessages((prev) => [
        ...prev,
        { id: `a-${Date.now()}`, role: "assistant", text: resp.answer, meta: resp },
      ]);
    } catch (err) {
      setGuideMessages((prev) => [
        ...prev,
        {
          id: `err-${Date.now()}`,
          role: "assistant",
          text:
            err instanceof Error
              ? err.message
              : "Unable to query HOMEGUARD Guide right now.",
        },
      ]);
    } finally {
      setGuideBusy(false);
    }
  };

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
                onSendDoorHeartbeat: () => void runAction("Send door heartbeat", () => devClient.sendDoorHeartbeat()),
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
        error={error ?? configError}
        devAvailable={devAvailable && !configError}
        totpRequired={totpChallengeRequired}
        onLogin={(u, p, t) =>
          void runAction("Sign in", async () => {
            const session = await parentClient.login(u, p, t);
            initialAuthProbeDoneRef.current = true;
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
        { id: "home", label: "Household Overview" },
        { id: "family", label: "Family" },
        { id: "routine", label: "Routines & Calendar" },
        { id: "operations", label: "Home Operations" },
        { id: "resources", label: "Resources" },
        { id: "companion", label: "Companion" },
        { id: "safety", label: "Safety" },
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
                    initialAuthProbeDoneRef.current = true;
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

        {error ?? configError ? (
          <div className="hg-alert-banner hg-alert-banner-warn" role="alert" style={{ marginBottom: "1rem" }}>
            <span>{error ?? configError}</span>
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
            householdOverview={householdOverview}
            gatewayStatus={gatewayStatus}
            briefing={companionBriefing}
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
        ) : activeTab === "family" ? (
          <FamilyView
            role={authSession.role}
            overview={householdOverview}
            busy={actionsDisabled}
            onUpdateHousehold={(payload) =>
              runAction("Update household profile", () =>
                parentClient.updateHouseholdProfile(payload),
              )
            }
            onAddMember={(payload) =>
              runAction(`Add family member ${payload.display_name}`, () =>
                parentClient.addFamilyMember(payload),
              )
            }
            onRemoveMember={(memberId) =>
              void runAction("Remove family member", () =>
                parentClient.removeFamilyMember(memberId),
              )
            }
            onCreateAnnouncement={(payload) =>
              runAction("Post household announcement", () =>
                parentClient.createAnnouncement(payload),
              )
            }
            onAddDate={(payload) =>
              runAction("Add important date", () => parentClient.addImportantDate(payload))
            }
          />
        ) : activeTab === "operations" ? (
          <OperationsView
            role={authSession.role}
            operations={operationsDevices}
            busy={actionsDisabled}
            devAvailable={devAvailable}
            onControlDevice={(entityId, action, value) =>
              void runAction(`Control ${entityId}`, () =>
                parentClient.controlOperationDevice(entityId, action, value),
              )
            }
            onCreateMaintenance={(payload) =>
              runAction("Add maintenance reminder", () =>
                parentClient.createMaintenanceReminder(payload),
              )
            }
            onCompleteMaintenance={(id) =>
              void runAction("Complete maintenance reminder", () =>
                parentClient.completeMaintenanceReminder(id),
              )
            }
            onOpenDiagnostics={() => setActiveTab("diagnostics")}
          />
        ) : activeTab === "resources" ? (
          <ResourcesView
            role={authSession.role}
            resources={householdOverview?.resources ?? []}
            busy={actionsDisabled}
            onAddResource={(payload) =>
              runAction(`Save resource ${payload.name}`, () => parentClient.upsertResource(payload))
            }
            onAdjustQuantity={(id, delta) =>
              void runAction("Adjust resource quantity", () =>
                parentClient.adjustResource(id, delta),
              )
            }
            onDeleteResource={(id) =>
              void runAction("Remove resource item", () => parentClient.deleteResource(id))
            }
          />
        ) : activeTab === "companion" ? (
          <CompanionView
            role={authSession.role}
            gatewayStatus={gatewayStatus}
            briefing={companionBriefing}
            briefingHorizon={briefingHorizon}
            memories={householdOverview?.memories ?? []}
            turns={companionTurns}
            busy={companionBusy || actionsDisabled}
            onChangeHorizon={(nextH) => {
              setBriefingHorizon(nextH);
              void parentClient
                .getCompanionBriefing("parent", nextH)
                .then(setCompanionBriefing)
                .catch(() => undefined);
            }}
            onApplyRecommendation={async (kind, payload, label) => {
              await runAction(`Confirm recommendation: ${label}`, () =>
                parentClient.applyCompanionRecommendation(kind, payload),
              );
            }}
            onSendMessage={async (message, audience) => {
              setCompanionBusy(true);
              setCompanionTurns((prev) => [
                ...prev,
                { id: `cu-${Date.now()}`, sender: "user", text: message },
              ]);
              try {
                const res = await parentClient.companionChat(message, audience);
                setCompanionTurns((prev) => [
                  ...prev,
                  { id: `ca-${Date.now()}`, sender: "companion", text: res.reply, meta: res },
                ]);
                await runCoalescedRefresh(true);
              } catch (err) {
                setCompanionTurns((prev) => [
                  ...prev,
                  {
                    id: `ce-${Date.now()}`,
                    sender: "companion",
                    text:
                      err instanceof Error
                        ? err.message
                        : "Local companion unavailable right now.",
                  },
                ]);
              } finally {
                setCompanionBusy(false);
              }
            }}
            onSaveMemory={(payload) =>
              runAction(`Save memory ${payload.title}`, () => parentClient.upsertMemory(payload))
            }
            onDeleteMemory={(id) =>
              void runAction("Delete memory", () => parentClient.deleteMemory(id))
            }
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
              runAction("Save routine step", () =>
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
            onDeleteStep={(routineId, stepId) =>
              void runAction("Delete routine step", () =>
                parentClient.deleteRoutineStep(routineId, stepId),
              )
            }
            onReorderSteps={(routineId, stepIds) =>
              void runAction("Reorder routine steps", () =>
                parentClient.reorderRoutineSteps(routineId, stepIds),
              )
            }
            stepUpValid={authSession.step_up_valid}
            gmailStatus={gmailStatus}
            weeklyPlan={weeklyPlan}
            onStartGmailOAuth={async () => {
              let result: { authorization_url: string; state: string } | undefined;
              await runAction("Prepare Gmail read-only authorization", async () => {
                const res = await parentClient.startGmailOAuth();
                result = { authorization_url: res.authorization_url, state: res.state };
              });
              return result;
            }}
            onCompleteGmailOAuth={(code, state) =>
              runAction("Complete Gmail authorization", () =>
                parentClient.completeGmailOAuthCallback(code, state),
              )
            }
            onDisconnectGmail={() =>
              void runAction("Disconnect Gmail & delete local Gmail data", () =>
                parentClient.disconnectGmail(true),
              )
            }
            onSyncGmail={() =>
              void runAction("Sync Gmail messages", () => parentClient.syncGmailMessages())
            }
            onEditProposedTask={(taskId, payload) =>
              runAction("Update proposed Gmail task", () =>
                parentClient.editProposedTask(taskId, payload),
              )
            }
            onApproveProposedTask={(taskId, routineId, mode) =>
              void runAction("Approve proposed Gmail task", () =>
                parentClient.approveProposedTask(taskId, routineId, mode),
              )
            }
            onRejectProposedTask={(taskId) =>
              void runAction("Reject proposed Gmail task", () =>
                parentClient.rejectProposedTask(taskId),
              )
            }
            chores={householdOverview?.chores ?? []}
            onCreateChore={(payload) =>
              runAction(`Assign chore ${payload.title}`, () => parentClient.createChore(payload))
            }
            onCompleteChore={(choreId) =>
              void runAction("Complete chore", () => parentClient.completeChore(choreId))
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
            onOpenActivity={() => setActiveTab("activity")}
          />
        ) : activeTab === "activity" ? (
          <ActivityView
            authSession={authSession}
            auditLogs={auditLogs}
            liveEvents={liveEvents}
            busy={actionsDisabled}
            onRefresh={() => void runCoalescedRefresh(true)}
            onStepUp={(pw, totp) =>
              void runAction("Identity confirmation", () => parentClient.stepUp(pw, totp))
            }
          />
        ) : activeTab === "experience" ? (
          <ExperienceCentreView
            demoState={experienceDemo}
            architecture={experienceArch}
            busy={actionsDisabled}
            onRunDemoAction={(action, utterance) =>
              void runAction(`Experience demo: ${action}`, async () => {
                try {
                  const next = await parentClient.runExperienceDemoAction(action, utterance);
                  setExperienceDemo(next);
                } catch (err) {
                  await loadExperienceData();
                  throw err;
                }
              })
            }
            onOpenGuide={(opts) => {
              setGuideOpen(true);
              setGuideMinimized(false);
              if (opts?.presentationMode !== undefined) {
                setGuidePresentationMode(opts.presentationMode);
              }
              if (opts?.initialQuestion) {
                void askGuide({
                  question: opts.initialQuestion,
                  skillLevel: "beginner",
                  presentationMode: Boolean(opts.presentationMode),
                });
              } else if (opts?.presentationMode) {
                void askGuide({
                  question: "Client Presentation Mode",
                  skillLevel: "beginner",
                  presentationMode: true,
                });
              }
            }}
          />
        ) : activeTab === "settings" || enrollmentLocked ? (
          <SettingsView
            authSession={authSession}
            snapshot={parentSnapshot}
            readiness={readiness}
            accounts={accounts}
            routines={routines}
            sessionsHistory={sessionsHistory}
            privacyOverview={privacyOverview}
            gmailStatus={gmailStatus}
            gatewayStatus={gatewayStatus}
            nasStatus={nasStatus}
            pendingTotp={pendingTotp}
            lastBackupResult={lastBackupResult}
            busy={actionsDisabled}
            onCreateRoutine={(payload) =>
              runAction(`Create routine ${payload.name}`, () =>
                parentClient.createRoutine(payload),
              )
            }
            onArchiveRoutine={(rid) =>
              void runAction("Archive routine", () => parentClient.archiveRoutine(rid))
            }
            onUnarchiveRoutine={(rid) =>
              void runAction("Restore routine", () => parentClient.unarchiveRoutine(rid))
            }
            onDeleteRoutine={(rid) =>
              void runAction("Delete routine", () => parentClient.deleteRoutine(rid))
            }
            onHouseholdCleanup={(payload) =>
              runAction("Household data governance", () =>
                parentClient.executeHouseholdCleanup(payload),
              )
            }
            onNavigateTab={(tab) => setActiveTab(tab)}
            onDisconnectGmail={() =>
              void runAction("Disconnect Gmail & delete local Gmail data", () =>
                parentClient.disconnectGmail(true),
              )
            }
            onSyncGmail={() =>
              void runAction("Sync Gmail messages", () => parentClient.syncGmailMessages())
            }
            onToggleOfflineMode={(nextOffline) =>
              void runAction(
                nextOffline ? "Enable Strict Offline Mode" : "Disable Strict Offline Mode",
                () => parentClient.setGatewayOfflineMode(nextOffline),
              )
            }
            onSyncNasBackups={() =>
              void runAction("Sync encrypted backups to QNAP NAS", () =>
                parentClient.syncBackupsToNas(),
              )
            }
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
                initialAuthProbeDoneRef.current = true;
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
              onSendDoorHeartbeat: () => void runAction("Send door heartbeat", () => devClient.sendDoorHeartbeat()),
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

      {!enrollmentLocked ? (
        <HomeguardGuideDrawer
          activeTab={activeTab}
          open={guideOpen}
          minimized={guideMinimized}
          presentationMode={guidePresentationMode}
          busy={guideBusy || actionsDisabled}
          messages={guideMessages}
          onToggleOpen={() => {
            setGuideOpen(true);
            setGuideMinimized(false);
          }}
          onToggleMinimized={() => setGuideMinimized((prev) => !prev)}
          onClose={() => setGuideOpen(false)}
          onAsk={askGuide}
          onTogglePresentationMode={setGuidePresentationMode}
          onRunGuidedDemoAction={(action) => {
            setActiveTab("experience");
            void runAction(`Guided Experience demo: ${action}`, async () => {
              const next = await parentClient.runExperienceDemoAction(action);
              setExperienceDemo(next);
            });
          }}
        />
      ) : null}
    </div>
  );
}
