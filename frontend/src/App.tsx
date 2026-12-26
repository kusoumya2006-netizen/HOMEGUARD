import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  computeNextPollDelayMs,
  createSingleFlightRunner,
  isSnapshotStale,
} from "./actionGuard.ts";
import { ApiRequestError, HomeguardDemoApiClient, HomeguardParentApiClient } from "./api.ts";
import {
  CompanionView,
  type BriefingHorizonChoice,
  type CompanionChatTurn,
} from "./CompanionView.tsx";
import { DiagnosticsView } from "./DiagnosticsView.tsx";
import { formatGreeting } from "./formatters.ts";
import { HomeAssistantSection, type HaSurfaceMode } from "./HomeAssistantSection.tsx";
import { HomeguardGuideDrawer, type GuideMessageItem } from "./HomeguardGuideDrawer.tsx";
import { HomeView } from "./HomeView.tsx";
import { ProductExperienceView } from "./ProductExperienceView.tsx";
import { RoutineView } from "./RoutineView.tsx";
import { SafetyView } from "./SafetyView.tsx";
import { SettingsView } from "./SettingsView.tsx";
import { SignInView } from "./SignInView.tsx";
import { SmartHomeView } from "./SmartHomeView.tsx";
import type {
  AccountSummary,
  ActiveParentSnapshot,
  ConnectionStatus,
  ContextEvaluationSummaryView,
  DashboardSnapshot,
  DashboardTab,
  GatewayStatusResponse,
  GmailEventsOverviewResponse,
  GmailStatusResponse,
  HomeAssistantIntegrationSnapshotView,
  HouseholdBriefingResponse,
  HouseholdOverviewResponse,
  NasStatusResponse,
  ParentAuthSession,
  PendingTotpSetup,
  PrivacyOverviewResponse,
  ReadinessResponse,
  Role,
  RoutineDefinition,
  SessionHistoryItem,
  SmartHomeOverviewResponse,
  WeeklyPlanResponse,
} from "./types.ts";

export const PRIMARY_NAV_ITEMS: ReadonlyArray<{ id: DashboardTab; label: string }> = [
  { id: "overview", label: "Overview" },
  { id: "security", label: "Security & Entry" },
  { id: "environment", label: "Environment" },
  { id: "safety", label: "Safety" },
  { id: "automations", label: "Automations" },
  { id: "devices", label: "Devices" },
  { id: "companion", label: "AI Companion" },
  { id: "settings", label: "Settings" },
];

const CANONICAL_TAB_MAP: Readonly<Record<string, DashboardTab>> = {
  overview: "overview",
  home: "overview",
  security: "security",
  environment: "environment",
  safety: "safety",
  activity: "safety",
  automations: "automations",
  routine: "automations",
  "life-planner": "automations",
  life_planner: "automations",
  intelligence_hub: "automations",
  family: "automations",
  devices: "devices",
  smart_home: "devices",
  resources: "devices",
  companion: "companion",
  settings: "settings",
  operations: "settings",
  diagnostics: "settings",
  experience: "settings",
  product_experience: "settings",
};

function readTabFromHash(): DashboardTab {
  if (typeof window === "undefined") {
    return "overview";
  }
  const hashRaw = window.location.hash.replace(/^#\/?/, "").trim();
  if (hashRaw in CANONICAL_TAB_MAP) {
    return CANONICAL_TAB_MAP[hashRaw];
  }
  const pathRaw = window.location.pathname.replace(/^\/+|\/+$/g, "").trim();
  if (pathRaw in CANONICAL_TAB_MAP) {
    return CANONICAL_TAB_MAP[pathRaw];
  }
  return "overview";
}

export function App() {
  const devClient = useMemo(() => new HomeguardDemoApiClient(), []);
  const parentClient = useMemo(() => new HomeguardParentApiClient(), []);
  const configError = parentClient.configurationError;

  const [activeTab, setActiveTab] = useState<DashboardTab>(() => readTabFromHash());
  const [preAuthScreen, setPreAuthScreen] = useState<"signin" | "diagnostics" | "experience">("signin");
  const [devAvailable, setDevAvailable] = useState(true);
  const [devSnapshot, setDevSnapshot] = useState<DashboardSnapshot | null>(null);
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>("connecting");

  const [authSession, setAuthSession] = useState<ParentAuthSession | null>(null);
  const [parentSnapshot, setParentSnapshot] = useState<ActiveParentSnapshot | null>(null);
  const [routines, setRoutines] = useState<RoutineDefinition[]>([]);
  const [accounts, setAccounts] = useState<AccountSummary[]>([]);
  const [pendingTotp, setPendingTotp] = useState<PendingTotpSetup | null>(null);
  const [totpChallengeRequired, setTotpChallengeRequired] = useState(false);
  const [sessionsHistory, setSessionsHistory] = useState<SessionHistoryItem[]>([]);
  const [privacyOverview, setPrivacyOverview] = useState<PrivacyOverviewResponse | null>(null);
  const [gmailStatus, setGmailStatus] = useState<GmailStatusResponse | null>(null);
  const [gmailEvents, setGmailEvents] = useState<GmailEventsOverviewResponse | null>(null);
  const [weeklyPlan, setWeeklyPlan] = useState<WeeklyPlanResponse | null>(null);
  const [householdOverview, setHouseholdOverview] = useState<HouseholdOverviewResponse | null>(null);
  const [haIntegration, setHaIntegration] = useState<HomeAssistantIntegrationSnapshotView | null>(
    null,
  );
  const [smartHomeOverview, setSmartHomeOverview] = useState<SmartHomeOverviewResponse | null>(null);
  const [gatewayStatus, setGatewayStatus] = useState<GatewayStatusResponse | null>(null);
  const [nasStatus, setNasStatus] = useState<NasStatusResponse | null>(null);
  const [companionBriefing, setCompanionBriefing] = useState<HouseholdBriefingResponse | null>(null);
  const [intelligenceContext, setIntelligenceContext] = useState<ContextEvaluationSummaryView | null>(
    null,
  );
  const [briefingHorizon, setBriefingHorizon] = useState<BriefingHorizonChoice>("auto");
  const [companionTurns, setCompanionTurns] = useState<CompanionChatTurn[]>([]);
  const [companionBusy, setCompanionBusy] = useState(false);
  const [guideOpen, setGuideOpen] = useState(false);
  const [guideMinimized, setGuideMinimized] = useState(false);
  const [guidePresentationMode, setGuidePresentationMode] = useState(false);
  const [guideBusy, setGuideBusy] = useState(false);
  const [guideMessages, setGuideMessages] = useState<GuideMessageItem[]>([]);
  const [menuOpen, setMenuOpen] = useState(false);
  const [lastBackupResult, setLastBackupResult] = useState<{
    backup_id: string;
    scrubbed_rows: number;
  } | null>(null);

  const [sseConnected, setSseConnected] = useState(false);
  const [sseLastEvent, setSseLastEvent] = useState<string | null>(null);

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
  const viewingDiagnosticsRef = useRef(
    activeTab === "settings" || preAuthScreen === "diagnostics",
  );
  viewingDiagnosticsRef.current = activeTab === "settings" || preAuthScreen === "diagnostics";
  const authBroadcastRef = useRef<BroadcastChannel | null>(null);

  const publishAuthSync = useCallback((type: "login" | "logout") => {
    const payload = { type, ts: Date.now() };
    try {
      authBroadcastRef.current?.postMessage(payload);
    } catch {
      // Ignore closed channel errors.
    }
    try {
      if (typeof window !== "undefined" && window.localStorage) {
        window.localStorage.setItem("homeguard:auth-sync", JSON.stringify(payload));
      }
    } catch {
      // Ignore storage quota/privacy mode errors.
    }
  }, []);

  const clearAuthenticatedState = useCallback((expiryNotice?: string) => {
    pollGenRef.current += 1;
    setAuthSession(null);
    setParentSnapshot(null);
    setRoutines([]);
    setAccounts([]);
    setPendingTotp(null);
    setTotpChallengeRequired(false);
    setSessionsHistory([]);
    setPrivacyOverview(null);
    setGmailStatus(null);
    setGmailEvents(null);
    setWeeklyPlan(null);
    setHouseholdOverview(null);
    setHaIntegration(null);
    setSmartHomeOverview(null);
    setGatewayStatus(null);
    setNasStatus(null);
    setCompanionBriefing(null);
    setIntelligenceContext(null);
    setCompanionTurns([]);
    setGuideMessages([]);
    setGuideOpen(false);
    setLastBackupResult(null);
    setSseConnected(false);
    setSseLastEvent(null);
    setPreAuthScreen("signin");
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
        setPreAuthScreen((prev) => (prev === "diagnostics" ? "signin" : prev));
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
        void parentClient
          .getIntelligenceContext()
          .then((ctx) => {
            if (pollGenRef.current === startGen) {
              setIntelligenceContext(ctx);
            }
          })
          .catch(() => {
            // Optional secondary context gracefully falls back when offline or mocked.
          });

        if (!includeSecondary) {
          return;
        }

        const secondaryRequests: [
          Promise<SessionHistoryItem[]>,
          Promise<PrivacyOverviewResponse>,
          Promise<AccountSummary[]>?,
        ] = [
          parentClient.getSessionsHistory(30),
          parentClient.getPrivacyOverview(),
        ];
        const canFetchAdmin = me.role === "ADMIN_PARENT" && me.step_up_valid;
        if (canFetchAdmin) {
          secondaryRequests.push(parentClient.listAccounts());
        }

        const [histRes, privRes, acctsRes] = await Promise.allSettled(secondaryRequests);
        if (pollGenRef.current !== startGen) {
          return;
        }
        if (histRes.status === "fulfilled") {
          setSessionsHistory(histRes.value);
        }
        if (privRes.status === "fulfilled") {
          setPrivacyOverview(privRes.value);
        }
        if (acctsRes && acctsRes.status === "fulfilled") {
          setAccounts(acctsRes.value as AccountSummary[]);
        }
        const [hhRes, haRes, shRes, gwRes, brRes] = await Promise.allSettled([
          parentClient.getHouseholdOverview(),
          parentClient.getHomeAssistantStatus(),
          parentClient.getSmartHomeOverview(),
          parentClient.getGatewayStatus(),
          parentClient.getCompanionBriefing("parent", briefingHorizon),
        ]);
        if (pollGenRef.current !== startGen) {
          return;
        }
        if (hhRes.status === "fulfilled") {
          setHouseholdOverview(hhRes.value);
        }
        if (haRes.status === "fulfilled") {
          setHaIntegration(haRes.value);
        }
        if (shRes.status === "fulfilled") {
          setSmartHomeOverview(shRes.value);
        }
        if (gwRes.status === "fulfilled") {
          setGatewayStatus(gwRes.value);
        }
        if (brRes.status === "fulfilled") {
          setCompanionBriefing(brRes.value);
        }
        if (me.role === "ADMIN_PARENT") {
          const [gStatusRes, gEventsRes, gPlanRes, nasRes] = await Promise.allSettled([
            parentClient.getGmailStatus(),
            parentClient.getGmailEvents(),
            parentClient.getWeeklyPlan(),
            parentClient.getNasStatus(),
          ]);
          if (pollGenRef.current !== startGen) {
            return;
          }
          if (gStatusRes.status === "fulfilled") {
            setGmailStatus(gStatusRes.value);
          }
          if (gEventsRes.status === "fulfilled") {
            setGmailEvents(gEventsRes.value);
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
    const handleSyncEvent = (type: string | undefined) => {
      if (type === "logout" && wasAuthenticatedRef.current) {
        wasAuthenticatedRef.current = false;
        initialAuthProbeDoneRef.current = true;
        parentClient.setCsrfToken(null);
        clearAuthenticatedState("Signed out in another tab.");
      } else if (type === "login" && !wasAuthenticatedRef.current) {
        initialAuthProbeDoneRef.current = false;
        wasAuthenticatedRef.current = true;
        void runCoalescedRefresh(true);
      }
    };

    let channel: BroadcastChannel | null = null;
    if (typeof BroadcastChannel !== "undefined") {
      channel = new BroadcastChannel("homeguard-auth");
      authBroadcastRef.current = channel;
      channel.onmessage = (ev: MessageEvent<{ type?: string }>) => {
        handleSyncEvent(ev.data?.type);
      };
    }

    const onStorage = (ev: StorageEvent) => {
      if (ev.key !== "homeguard:auth-sync" || !ev.newValue) {
        return;
      }
      try {
        const parsed = JSON.parse(ev.newValue) as { type?: string };
        handleSyncEvent(parsed.type);
      } catch {
        // Ignore malformed cross-tab messages.
      }
    };
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("storage", onStorage);
      if (channel !== null) {
        channel.close();
        authBroadcastRef.current = null;
      }
    };
  }, [clearAuthenticatedState, parentClient, runCoalescedRefresh]);

  useEffect(() => {
    if (typeof window === "undefined") {
      return undefined;
    }
    const targetHash = `#/${activeTab}`;
    if (window.location.hash !== targetHash) {
      window.history.replaceState(null, "", targetHash);
    }
    window.scrollTo({ top: 0, behavior: "auto" });
    const onHashChange = () => {
      setActiveTab(readTabFromHash());
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, [activeTab]);

  const isAuthenticated = authSession !== null;
  const isViewingDiagnostics = activeTab === "settings" || preAuthScreen === "diagnostics";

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
      "IntelligenceContextUpdated",
      "IntelligenceHubUpdated",
      "SmartHomeUpdated",
      "HomeAssistantStatusUpdated",
      "HomeAssistantStateChanged",
      "GmailIncomingEmail",
      "GmailNotificationUpdated",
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
    if (devAvailable && preAuthScreen === "diagnostics") {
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
                  onClick={() => setPreAuthScreen("signin")}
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

    if (preAuthScreen === "experience") {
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
                    <div className="hg-brand-name">HOMEGUARD AI</div>
                    <h1 className="hg-greeting">Product Experience &amp; Hardware Walkthrough</h1>
                  </div>
                </div>
                <div className="hg-header-meta">
                  {!configError ? (
                    <button
                      type="button"
                      className="hg-btn hg-btn-primary"
                      disabled={busy}
                      onClick={() =>
                        void runAction("Start interactive demo", async () => {
                          const demoSession = await parentClient.startDemoSession();
                          initialAuthProbeDoneRef.current = true;
                          wasAuthenticatedRef.current = true;
                          setTotpChallengeRequired(false);
                          setAuthSession(demoSession);
                          setPreAuthScreen("signin");
                          setActiveTab("overview");
                        })
                      }
                    >
                      {busy ? "Preparing demo..." : "Try Demo"}
                    </button>
                  ) : null}
                  <button
                    type="button"
                    className="hg-btn hg-btn-ghost"
                    onClick={() => setPreAuthScreen("signin")}
                  >
                    Back to Sign In
                  </button>
                </div>
              </div>
            </div>
          </header>
          <main className="hg-main">
            <ProductExperienceView
              isAuthenticated={false}
              busy={busy}
              onStartDemo={
                configError
                  ? undefined
                  : () =>
                      void runAction("Start interactive demo", async () => {
                        const demoSession = await parentClient.startDemoSession();
                        initialAuthProbeDoneRef.current = true;
                        wasAuthenticatedRef.current = true;
                        setTotpChallengeRequired(false);
                        setAuthSession(demoSession);
                        setPreAuthScreen("signin");
                        setActiveTab("overview");
                      })
              }
              onReturnToSignIn={() => setPreAuthScreen("signin")}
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
            setPreAuthScreen("signin");
            setActiveTab(session.totp_enrollment_pending ? "settings" : "overview");
            publishAuthSync("login");
          })
        }
        onStartDemo={
          configError
            ? undefined
            : () =>
                void runAction("Start interactive demo", async () => {
                  const demoSession = await parentClient.startDemoSession();
                  initialAuthProbeDoneRef.current = true;
                  wasAuthenticatedRef.current = true;
                  setTotpChallengeRequired(false);
                  setAuthSession(demoSession);
                  setPreAuthScreen("signin");
                  setActiveTab("overview");
                })
        }
        onOpenProductExperience={() => setPreAuthScreen("experience")}
        onResetTotpChallenge={() => {
          setTotpChallengeRequired(false);
          setError(null);
        }}
        onOpenDiagnostics={devAvailable ? () => setPreAuthScreen("diagnostics") : undefined}
      />
    );
  }

  const enrollmentLocked = Boolean(authSession.totp_enrollment_pending);
  const navItems: ReadonlyArray<{ id: DashboardTab; label: string }> = enrollmentLocked
    ? [{ id: "settings", label: "Settings" }]
    : PRIMARY_NAV_ITEMS;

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

  const assertHaExecutionVerified = (
    snapshot: HomeAssistantIntegrationSnapshotView,
    entityId: string,
    label: string,
    explicitStage?: string,
  ) => {
    const latest = (snapshot.automation_executions ?? []).find(
      (ev) => ev.target_entity_id === entityId,
    );
    const stage = explicitStage ?? latest?.verification_stage;
    if (stage && stage !== "STATE_VERIFIED") {
      throw new Error(
        latest?.detail ||
          `${label}: command sent, but state could not be verified (${stage}).`,
      );
    }
  };

  const renderHaSection = (surfaceMode: HaSurfaceMode) => (
    <HomeAssistantSection
      role={authSession.role}
      haIntegration={haIntegration}
      surfaceMode={surfaceMode}
      stepUpValid={authSession.step_up_valid}
      totpEnabled={authSession.totp_enabled}
      busy={actionsDisabled}
      onConnect={() =>
        runAction("Connect Home Assistant", async () => {
          const snap = await parentClient.connectHomeAssistant();
          setHaIntegration(snap);
        })
      }
      onTestConnection={() =>
        runAction("Test Home Assistant connection", async () => {
          const res = await parentClient.testHomeAssistantConnection();
          setHaIntegration(res.snapshot);
          if (!res.ok) {
            throw new Error(res.detail);
          }
        })
      }
      onSyncEntities={() =>
        runAction("Synchronize Home Assistant entities", async () => {
          const snap = await parentClient.syncHomeAssistantEntities();
          setHaIntegration(snap);
        })
      }
      onDisconnect={() =>
        runAction("Disconnect Home Assistant", async () => {
          const snap = await parentClient.disconnectHomeAssistant();
          setHaIntegration(snap);
        })
      }
      onAllowlistSwitch={(entityId, allowed) =>
        runAction("Update Home Assistant switch allowlist", async () => {
          const snap = await parentClient.allowlistHomeAssistantSwitch(entityId, allowed);
          setHaIntegration(snap);
        })
      }
      onControlSwitch={(entityId, action) =>
        runAction(`Switch ${entityId} (${action})`, async () => {
          const res = await parentClient.controlHomeAssistantSwitch(entityId, action);
          setHaIntegration(res.snapshot);
          assertHaExecutionVerified(res.snapshot, entityId, `Switch ${entityId}`);
        })
      }
      onAllowlistEntity={(entityId, allowed) =>
        runAction("Update Home Assistant entity allowlist", async () => {
          const snap = await parentClient.allowlistHomeAssistantEntity(entityId, allowed);
          setHaIntegration(snap);
        })
      }
      onAllowlistEntitiesBatch={(entityIds, allowed) =>
        runAction("Enable Home Assistant household device controls", async () => {
          const snap = await parentClient.allowlistHomeAssistantEntitiesBatch(entityIds, allowed);
          setHaIntegration(snap);
        })
      }
      onControlClimate={(entityId, payload) =>
        runAction(`Climate ${entityId} (${payload.action})`, async () => {
          const res = await parentClient.controlHomeAssistantClimate(entityId, payload);
          setHaIntegration(res.snapshot);
          assertHaExecutionVerified(res.snapshot, entityId, `Climate ${entityId}`);
        })
      }
      onControlLight={(entityId, payload) =>
        runAction(`Light ${entityId} (${payload.action})`, async () => {
          const res = await parentClient.controlHomeAssistantLight(entityId, payload);
          setHaIntegration(res.snapshot);
          assertHaExecutionVerified(res.snapshot, entityId, `Light ${entityId}`);
        })
      }
      onControlLock={(entityId, payload) =>
        runAction(`Lock ${entityId} (${payload.action})`, async () => {
          const res = await parentClient.controlHomeAssistantLock(entityId, payload);
          setHaIntegration(res.snapshot);
          assertHaExecutionVerified(
            res.snapshot,
            entityId,
            `Lock ${entityId}`,
            res.verification_stage,
          );
        })
      }
      onAcknowledgeSafetyAlert={(alertKey, note) =>
        runAction("Acknowledge safety alert", async () => {
          const res = await parentClient.acknowledgeHomeAssistantSafetyAlert(alertKey, note);
          setHaIntegration(res.snapshot);
        })
      }
      onSaveHaAutomation={(payload) =>
        runAction(`Save HA automation ${payload.name}`, async () => {
          const res = await parentClient.saveHomeAssistantAutomation(payload);
          setHaIntegration(res.snapshot);
        })
      }
      onDeleteHaAutomation={(ruleId) =>
        runAction("Delete HA automation", async () => {
          const res = await parentClient.deleteHomeAssistantAutomation(ruleId);
          setHaIntegration(res.snapshot);
        })
      }
      onRunHaAutomation={(ruleId) =>
        runAction("Run HA automation", async () => {
          const res = await parentClient.runHomeAssistantAutomation(ruleId);
          setHaIntegration(res.snapshot);
        })
      }
      onTriggerHaWorkflow={async (triggerType) => {
        let workflowSummary = null;
        await runAction(`Run HA workflow ${triggerType}`, async () => {
          const res = await parentClient.triggerHomeAssistantWorkflow(triggerType);
          setHaIntegration(res.snapshot);
          workflowSummary = res.summary;
        });
        return workflowSummary ?? undefined;
      }}
      onStepUp={(pw, totp) =>
        runAction("Identity confirmation", () => parentClient.stepUp(pw, totp))
      }
    />
  );

  const isOverview = activeTab === "overview";
  const activeNavMeta = navItems.find((item) => item.id === activeTab) ?? navItems[0];

  return (
    <div
      className={`hg-app-frame ${
        isOverview ? "hg-ed-frame-overview hg-home-shell-light" : "hg-ed-frame-workspace"
      }`}
    >
      <header className={`hg-ed-header ${isOverview ? "hg-ed-header-light" : "hg-ed-header-dark"}`}>
        <div className="hg-ed-header-inner">
          <div className="hg-ed-header-left">
            <button
              type="button"
              className="hg-ed-brand-btn"
              onClick={() => {
                setMenuOpen(false);
                setActiveTab(enrollmentLocked ? "settings" : "overview");
              }}
            >
              <span className="hg-ed-wordmark">HOMEGUARD</span>
            </button>
            <span
              className={`hg-ed-live-pill ${
                connectionStatus === "connected" ? "is-connected" : "is-warn"
              }`}
              title={`Hub status: ${connectionLabel}`}
            >
              <span className="hg-ed-live-dot" aria-hidden="true" />
              <span>{connectionLabel}</span>
            </span>
            {authSession.is_demo ? (
              <span className="hg-ed-demo-tag">Simulated Demo</span>
            ) : null}
          </div>

          <nav className="hg-ed-quick-nav" aria-label="Quick navigation">
            {navItems.map((item) => {
              const shortLabel =
                item.id === "security"
                  ? "Security"
                  : item.id === "companion"
                    ? "Companion"
                    : item.label;
              return (
                <button
                  key={item.id}
                  type="button"
                  className={`hg-ed-quick-link ${activeTab === item.id ? "is-active" : ""}`}
                  aria-current={activeTab === item.id ? "page" : undefined}
                  onClick={() => {
                    setMenuOpen(false);
                    setActiveTab(item.id);
                  }}
                >
                  {shortLabel}
                </button>
              );
            })}
          </nav>

          <div className="hg-ed-header-right">
            {!enrollmentLocked &&
            (parentSnapshot?.emergency_active ||
              parentSnapshot?.help_active ||
              (haIntegration?.safety_alerts ?? []).some((a) => a.status === "ACTIVE")) ? (
              <button
                type="button"
                className="hg-ed-header-alert"
                onClick={() => setActiveTab("safety")}
              >
                Alert
              </button>
            ) : null}
            <button
              type="button"
              className="hg-ed-header-link"
              disabled={busy}
              onClick={() =>
                void runAction("Sign out", async () => {
                  setMenuOpen(false);
                  wasAuthenticatedRef.current = false;
                  initialAuthProbeDoneRef.current = true;
                  await parentClient.logout();
                  clearAuthenticatedState();
                  publishAuthSync("logout");
                })
              }
            >
              Sign out
            </button>
            <button
              type="button"
              className={`hg-ed-menu-toggle ${menuOpen ? "is-open" : ""}`}
              aria-label={menuOpen ? "Close navigation menu" : "Open navigation menu"}
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((prev) => !prev)}
            >
              <span />
              <span />
            </button>
          </div>
        </div>
      </header>

      {menuOpen ? (
        <div
          className="hg-ed-menu-overlay"
          role="dialog"
          aria-modal="true"
          aria-label="Primary household navigation"
        >
          <div className="hg-ed-menu-inner">
            <div className="hg-ed-menu-meta">
              <span className="hg-ed-eyebrow">
                {formatGreeting()}, {authSession.username} ·{" "}
                {authSession.role === "ADMIN_PARENT" ? "Admin Parent" : "Caregiver"}
              </span>
              <button
                type="button"
                className="hg-ed-text-link"
                onClick={() => setMenuOpen(false)}
              >
                Close ×
              </button>
            </div>
            <nav className="hg-ed-menu-nav" aria-label="Full navigation">
              {navItems.map((item, idx) => (
                <button
                  key={item.id}
                  type="button"
                  className={`hg-ed-menu-item ${activeTab === item.id ? "is-active" : ""}`}
                  aria-current={activeTab === item.id ? "page" : undefined}
                  onClick={() => {
                    setActiveTab(item.id);
                    setMenuOpen(false);
                  }}
                >
                  <span className="hg-ed-menu-num">0{idx + 1}</span>
                  <span className="hg-ed-menu-label">{item.label}</span>
                  <span className="hg-ed-menu-arrow" aria-hidden="true">→</span>
                </button>
              ))}
            </nav>
            <div className="hg-ed-menu-footer">
              <span>HOMEGUARD AI — The Intelligent Sanctuary</span>
              <span>Local-first · 0s audio retention · Encrypted on-device</span>
            </div>
          </div>
        </div>
      ) : null}

      <main className={isOverview ? "hg-ed-main-overview" : "hg-main"}>
        {!isOverview ? (
          <div className="hg-ed-workspace-intro">
            <button
              type="button"
              className="hg-ed-text-link"
              onClick={() => setActiveTab("overview")}
            >
              ← Overview
            </button>
            <h1 className="hg-ed-workspace-title">{activeNavMeta.label}</h1>
          </div>
        ) : null}
        {authSession.is_demo ? (
          <section
            className={`hg-ed-demo-strip ${isOverview ? "is-light" : ""}`}
            aria-label="Interactive demo controls"
          >
            <div className="hg-ed-demo-inner">
              <div>
                <p className="hg-ed-eyebrow" style={{ marginBottom: "0.15rem" }}>
                  Interactive Demo Mode · Isolated Sample Household
                </p>
                <span className="hg-small">
                  Simulated data only — no real hardware or credentials connected.
                </span>
              </div>
              <div style={{ display: "flex", gap: "0.55rem", flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy}
                  onClick={() =>
                    void runAction("Reset demo data", async () => {
                      const resetSession = await parentClient.resetDemoSession();
                      setAuthSession(resetSession);
                    })
                  }
                >
                  Reset Demo
                </button>
                <button
                  type="button"
                  className="hg-btn hg-btn-sm"
                  disabled={busy}
                  onClick={() =>
                    void runAction("Exit demo", async () => {
                      wasAuthenticatedRef.current = false;
                      initialAuthProbeDoneRef.current = true;
                      await parentClient.logout();
                      clearAuthenticatedState();
                    })
                  }
                >
                  Exit Demo
                </button>
              </div>
            </div>
            <p className="hg-small" style={{ marginBottom: "0.75rem" }}>
              Sample household data only — no real accounts, physical SwitchBot hardware, or
              external notifications are connected. Every trigger flows through HOMEGUARD&apos;s
              real deterministic FSM and Contextual Intelligence Engine.
            </p>
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              <button
                type="button"
                className="hg-btn hg-btn-primary"
                disabled={busy}
                onClick={() =>
                  void runAction("Simulate door opening", async () => {
                    const res = await parentClient.runPublicDemoAction("simulate_door_open");
                    setIntelligenceContext(res.context);
                  })
                }
              >
                Simulate Door Opening
              </button>
              <button
                type="button"
                className="hg-btn"
                disabled={busy}
                onClick={() =>
                  void runAction("Child confirmed arrival", async () => {
                    const res = await parentClient.runPublicDemoAction("confirm_child");
                    setIntelligenceContext(res.context);
                  })
                }
              >
                Child Confirmed Arrival
              </button>
              <button
                type="button"
                className="hg-btn hg-btn-ok"
                disabled={busy}
                onClick={() =>
                  void runAction("Parent confirm arrival", async () => {
                    const res = await parentClient.runPublicDemoAction("confirm_parent");
                    setIntelligenceContext(res.context);
                  })
                }
              >
                Parent Confirm
              </button>
              <button
                type="button"
                className="hg-btn"
                disabled={busy}
                onClick={() =>
                  void runAction("Simulate voice task completion", async () => {
                    const res = await parentClient.runPublicDemoAction("complete_task_voice");
                    setIntelligenceContext(res.context);
                  })
                }
              >
                Complete Task (Voice)
              </button>
              <button
                type="button"
                className="hg-btn"
                disabled={busy}
                onClick={() =>
                  void runAction("Trigger device disconnection", async () => {
                    const res = await parentClient.runPublicDemoAction("disconnect_device");
                    setIntelligenceContext(res.context);
                  })
                }
              >
                Trigger Device Disconnection
              </button>
              <button
                type="button"
                className="hg-btn"
                disabled={busy}
                onClick={() =>
                  void runAction("Reconnect simulated device", async () => {
                    const res = await parentClient.runPublicDemoAction("reconnect_device");
                    setIntelligenceContext(res.context);
                  })
                }
              >
                Reconnect Device
              </button>
              <button
                type="button"
                className="hg-btn"
                disabled={busy}
                onClick={() =>
                  void runAction("Trigger night routine lighting", async () => {
                    const res = await parentClient.runPublicDemoAction("trigger_night_routine");
                    setIntelligenceContext(res.context);
                  })
                }
              >
                Night Routine Dimming
              </button>
              <button
                type="button"
                className="hg-btn"
                disabled={busy}
                onClick={() =>
                  void runAction("Disconnect hallway smart light", async () => {
                    const res = await parentClient.runPublicDemoAction("smart_home_disconnect");
                    setIntelligenceContext(res.context);
                  })
                }
              >
                Disconnect Smart Light
              </button>
              <button
                type="button"
                className="hg-btn"
                disabled={busy}
                onClick={() =>
                  void runAction("Reconnect hallway smart light", async () => {
                    const res = await parentClient.runPublicDemoAction("smart_home_reconnect");
                    setIntelligenceContext(res.context);
                  })
                }
              >
                Reconnect Smart Light
              </button>
            </div>
          </section>
        ) : null}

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

        {activeTab === "overview" ? (
          <HomeView
            snapshot={parentSnapshot}
            routines={routines}
            door={devSnapshot?.door ?? null}
            readiness={readiness}
            householdOverview={householdOverview}
            gatewayStatus={gatewayStatus}
            briefing={companionBriefing}
            haIntegration={haIntegration}
            intelligenceContext={intelligenceContext}
            busy={actionsDisabled}
            stale={snapshotStale}
            onConfirmArrival={(sid) =>
              void runAction("Confirm arrival", () => parentClient.confirmArrival(sid))
            }
            onAckEmergency={(aid) =>
              void runAction("Silence alarm", () => parentClient.ackEmergency(aid))
            }
            onControlHaSwitch={(entityId, action) =>
              void runAction(`Switch ${entityId} (${action})`, async () => {
                const res = await parentClient.controlHomeAssistantSwitch(entityId, action);
                setHaIntegration(res.snapshot);
                assertHaExecutionVerified(res.snapshot, entityId, `Switch ${entityId}`);
              })
            }
            onControlHaLight={(entityId, payload) =>
              void runAction(`Light ${entityId} (${payload.action})`, async () => {
                const res = await parentClient.controlHomeAssistantLight(entityId, payload);
                setHaIntegration(res.snapshot);
                assertHaExecutionVerified(res.snapshot, entityId, `Light ${entityId}`);
              })
            }
            onControlHaClimate={(entityId, payload) =>
              void runAction(`Climate ${entityId} (${payload.action})`, async () => {
                const res = await parentClient.controlHomeAssistantClimate(entityId, payload);
                setHaIntegration(res.snapshot);
                assertHaExecutionVerified(res.snapshot, entityId, `Climate ${entityId}`);
              })
            }
            onDecideAction={(actionId, decision) =>
              void runAction(
                decision === "APPROVE" ? "Approve parent intervention" : "Reject intervention",
                async () => {
                  const res = await parentClient.decideOrchestratedAction(actionId, decision);
                  setIntelligenceContext(res.context);
                },
              )
            }
            onDecideException={(exceptionId, decision) =>
              void runAction("Update household exception", async () => {
                const res = await parentClient.decideHouseholdException(exceptionId, decision);
                setIntelligenceContext(res.context);
              })
            }
            onNavigate={setActiveTab}
          />
        ) : activeTab === "security" ? (
          <div className="hg-stack">
            {renderHaSection("security")}
          </div>
        ) : activeTab === "environment" ? (
          renderHaSection("environment")
        ) : activeTab === "devices" ? (
          <SmartHomeView
            role={authSession.role}
            overview={smartHomeOverview}
            haIntegration={haIntegration}
            parentSnapshot={parentSnapshot}
            onAskCompanion={async (message) => {
              const res = await parentClient.companionChat(message, "parent");
              return res.reply;
            }}
            stepUpValid={authSession.step_up_valid}
            totpEnabled={authSession.totp_enabled}
            busy={actionsDisabled}
            onSyncDevices={() =>
              runAction("Sync smart-home devices", async () => {
                const [nextSh, nextHa] = await Promise.all([
                  parentClient.syncSmartHomeDevices(),
                  parentClient.getHomeAssistantStatus().catch(() => null),
                ]);
                setSmartHomeOverview(nextSh);
                if (nextHa !== null) {
                  setHaIntegration(nextHa);
                }
              })
            }
            onConnectHomeAssistant={() =>
              runAction("Connect Home Assistant", async () => {
                const snap = await parentClient.connectHomeAssistant();
                setHaIntegration(snap);
              })
            }
            onTestHomeAssistant={() =>
              runAction("Test Home Assistant connection", async () => {
                const res = await parentClient.testHomeAssistantConnection();
                setHaIntegration(res.snapshot);
                if (!res.ok) {
                  throw new Error(res.detail);
                }
              })
            }
            onSyncHomeAssistant={() =>
              runAction("Synchronize Home Assistant entities", async () => {
                const snap = await parentClient.syncHomeAssistantEntities();
                setHaIntegration(snap);
              })
            }
            onDisconnectHomeAssistant={() =>
              runAction("Disconnect Home Assistant", async () => {
                const snap = await parentClient.disconnectHomeAssistant();
                setHaIntegration(snap);
              })
            }
            onAllowlistHaSwitch={(entityId, allowed) =>
              runAction("Update Home Assistant switch allowlist", async () => {
                const snap = await parentClient.allowlistHomeAssistantSwitch(entityId, allowed);
                setHaIntegration(snap);
              })
            }
            onControlHaSwitch={(entityId, action) =>
              runAction(`Switch ${entityId} (${action})`, async () => {
                const res = await parentClient.controlHomeAssistantSwitch(entityId, action);
                setHaIntegration(res.snapshot);
                assertHaExecutionVerified(res.snapshot, entityId, `Switch ${entityId}`);
              })
            }
            onAllowlistHaEntity={(entityId, allowed) =>
              runAction("Update Home Assistant entity allowlist", async () => {
                const snap = await parentClient.allowlistHomeAssistantEntity(entityId, allowed);
                setHaIntegration(snap);
              })
            }
            onAllowlistHaEntitiesBatch={(entityIds, allowed) =>
              runAction("Enable Home Assistant household device controls", async () => {
                const snap = await parentClient.allowlistHomeAssistantEntitiesBatch(entityIds, allowed);
                setHaIntegration(snap);
              })
            }
            onControlHaClimate={(entityId, payload) =>
              runAction(`Climate ${entityId} (${payload.action})`, async () => {
                const res = await parentClient.controlHomeAssistantClimate(entityId, payload);
                setHaIntegration(res.snapshot);
                assertHaExecutionVerified(res.snapshot, entityId, `Climate ${entityId}`);
              })
            }
            onControlHaLight={(entityId, payload) =>
              runAction(`Light ${entityId} (${payload.action})`, async () => {
                const res = await parentClient.controlHomeAssistantLight(entityId, payload);
                setHaIntegration(res.snapshot);
                assertHaExecutionVerified(res.snapshot, entityId, `Light ${entityId}`);
              })
            }
            onControlHaLock={(entityId, payload) =>
              runAction(`Lock ${entityId} (${payload.action})`, async () => {
                const res = await parentClient.controlHomeAssistantLock(entityId, payload);
                setHaIntegration(res.snapshot);
                assertHaExecutionVerified(
                  res.snapshot,
                  entityId,
                  `Lock ${entityId}`,
                  res.verification_stage,
                );
              })
            }
            onAcknowledgeHaSafetyAlert={(alertKey, note) =>
              runAction("Acknowledge safety alert", async () => {
                const res = await parentClient.acknowledgeHomeAssistantSafetyAlert(alertKey, note);
                setHaIntegration(res.snapshot);
              })
            }
            onSaveHaAutomation={(payload) =>
              runAction(`Save HA automation ${payload.name}`, async () => {
                const res = await parentClient.saveHomeAssistantAutomation(payload);
                setHaIntegration(res.snapshot);
              })
            }
            onDeleteHaAutomation={(ruleId) =>
              runAction("Delete HA automation", async () => {
                const res = await parentClient.deleteHomeAssistantAutomation(ruleId);
                setHaIntegration(res.snapshot);
              })
            }
            onRunHaAutomation={(ruleId) =>
              runAction("Run HA automation", async () => {
                const res = await parentClient.runHomeAssistantAutomation(ruleId);
                setHaIntegration(res.snapshot);
              })
            }
            onTriggerHaWorkflow={async (triggerType) => {
              let workflowSummary = null;
              await runAction(`Run HA workflow ${triggerType}`, async () => {
                const res = await parentClient.triggerHomeAssistantWorkflow(triggerType);
                setHaIntegration(res.snapshot);
                workflowSummary = res.summary;
              });
              return workflowSummary ?? undefined;
            }}
            onStepUp={(pw, totp) =>
              runAction("Identity confirmation", () => parentClient.stepUp(pw, totp))
            }
            onCommandDevice={(deviceId, payload) =>
              runAction("Update smart-home device", async () => {
                const res = await parentClient.commandSmartDevice(deviceId, payload);
                setSmartHomeOverview(res.overview);
              })
            }
            onControlRoomLighting={(room, payload) =>
              runAction(`Control lighting in ${room}`, async () => {
                const res = await parentClient.controlRoomLighting(room, payload);
                setSmartHomeOverview(res.overview);
              })
            }
            onClearManualOverride={(deviceId) =>
              runAction("Resume scheduled automation", async () => {
                const res = await parentClient.clearSmartDeviceOverride(deviceId);
                setSmartHomeOverview(res.overview);
              })
            }
            onUpdateDevicePermissions={(deviceId, payload) =>
              runAction("Update smart device permissions", async () => {
                const res = await parentClient.updateSmartDevicePermissions(deviceId, payload);
                setSmartHomeOverview(res.overview);
              })
            }
            onUpdateRoomPermissions={(room, payload) =>
              runAction(`Update permissions for ${room}`, async () => {
                const res = await parentClient.updateSmartRoomPermissions(room, payload);
                setSmartHomeOverview(res.overview);
              })
            }
            onToggleAutomationRule={(ruleId, enabled) =>
              runAction(enabled ? "Enable smart automation" : "Disable smart automation", async () => {
                const res = await parentClient.updateSmartAutomationRule(ruleId, { enabled });
                setSmartHomeOverview(res.overview);
              })
            }
            onTriggerAutomation={(triggerType) =>
              runAction(`Run ${triggerType} automation`, async () => {
                const res = await parentClient.triggerSmartAutomation(triggerType);
                setSmartHomeOverview(res.overview);
              })
            }
            onRegisterDevice={(payload) =>
              runAction(`Register ${payload.name}`, async () => {
                await parentClient.registerSmartDevice(payload);
              })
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
              await runAction(`Confirm recommendation: ${label}`, async () => {
                await parentClient.applyCompanionRecommendation(kind, payload);
                if (kind === "HA_DEVICE_CONTROL") {
                  const snap = await parentClient.getHomeAssistantStatus();
                  setHaIntegration(snap);
                }
              });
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
        ) : activeTab === "automations" ? (
          <div className="hg-stack">
            <RoutineView
            role={authSession.role}
            snapshot={parentSnapshot}
            routines={routines}
            intelligenceContext={intelligenceContext}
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
            gmailEvents={gmailEvents}
            weeklyPlan={weeklyPlan}
            onStartGmailOAuth={async () => {
              let result: { authorization_url: string; state: string } | undefined;
              await runAction("Prepare Gmail authorization", async () => {
                const res = await parentClient.startGmailOAuth();
                result = { authorization_url: res.authorization_url, state: res.state };
              });
              return result;
            }}
            onAddTrustedSender={(payload) =>
              runAction(`Approve trusted email ${payload.email_address}`, async () => {
                const res = await parentClient.addGmailTrustedSender(payload);
                setGmailEvents(res.events);
              })
            }
            onRemoveTrustedSender={(email) =>
              runAction(`Remove trusted email ${email}`, async () => {
                const res = await parentClient.removeGmailTrustedSender(email);
                setGmailEvents(res.events);
              })
            }
            onSendGmailNotification={(payload) =>
              runAction(`Send alert to ${payload.recipient_email}`, async () => {
                const res = await parentClient.sendGmailNotification(payload);
                setGmailEvents(res.events);
              })
            }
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
            onSaveStepRule={(stepId, payload) =>
              runAction("Update step dependency rule", async () => {
                const res = await parentClient.upsertStepRule(stepId, payload);
                setIntelligenceContext(res.context);
              })
            }
          />
          {renderHaSection("automations")}
        </div>
        ) : activeTab === "safety" ? (
          <div className="hg-stack">
            <SafetyView
              authSession={authSession}
              snapshot={parentSnapshot}
              intelligenceContext={intelligenceContext}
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
              onDecideAction={(actionId, decision) =>
                void runAction("Process parent intervention", async () => {
                  const res = await parentClient.decideOrchestratedAction(actionId, decision);
                  setIntelligenceContext(res.context);
                })
              }
              onDecideException={(exceptionId, decision, note) =>
                void runAction("Update household exception", async () => {
                  const res = await parentClient.decideHouseholdException(exceptionId, decision, note);
                  setIntelligenceContext(res.context);
                })
              }
              onStepUp={(pw, totp) =>
                void runAction("Identity confirmation", () => parentClient.stepUp(pw, totp))
              }
              onOpenActivity={() => setActiveTab("safety")}
            />
            {renderHaSection("safety")}
          </div>
        ) : (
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
            haBackupState={haIntegration?.environment?.backup_manager_state ?? null}
            intelligencePolicy={intelligenceContext?.policy ?? null}
            pendingTotp={pendingTotp}
            lastBackupResult={lastBackupResult}
            busy={actionsDisabled}
            onUpdatePolicy={(payload) =>
              runAction("Update household policy", async () => {
                const res = await parentClient.updateHouseholdPolicy(payload);
                setIntelligenceContext(res.context);
              })
            }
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
            onNavigateTab={(tab) => setActiveTab(CANONICAL_TAB_MAP[tab] ?? "overview")}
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
                publishAuthSync("logout");
              })
            }
            integrationsPanel={
              !enrollmentLocked ? (
                <div className="hg-stack">
                  {renderHaSection("integrations")}
                  {devAvailable ? (
                    <details className="hg-sh-tech-drawer">
                      <summary>
                        <span>
                          <strong>Development Simulator &amp; Hub Diagnostics</strong>
                        </span>
                      </summary>
                      <div style={{ marginTop: "0.85rem" }}>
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
                      </div>
                    </details>
                  ) : null}
                </div>
              ) : undefined
            }
          />
        )}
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
          onRunGuidedDemoAction={() => setActiveTab("overview")}
        />
      ) : null}
    </div>
  );
}
