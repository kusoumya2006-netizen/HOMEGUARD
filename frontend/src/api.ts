import type {
  AccountSummary,
  ActiveParentSnapshot,
  AuditLogSummary,
  ChoreRecurrencePattern,
  CompanionChatResponse,
  ContextEvaluationSummaryView,
  CreatePlannerDatePayload,
  CreatePlannerTaskPayload,
  DashboardSnapshot,
  DoorStateResponse,
  ExperienceArchitectureResponse,
  ExperienceDemoState,
  ExtractedIntelligenceItemView,
  FamilyMemberRole,
  GatewayStatusResponse,
  GmailEventsOverviewResponse,
  GmailNotificationLogView,
  GmailStatusResponse,
  GmailTrustedSenderView,
  GuideResponse,
  HaClimateControlPayload,
  HaLightControlPayload,
  HomeAssistantClimateDeviceView,
  HomeAssistantIntegrationSnapshotView,
  HomeAssistantLightDeviceView,
  HomeAssistantNormalizedEventView,
  HomeAssistantSwitchDeviceView,
  HomeAssistantTestResponse,
  HouseholdBriefingResponse,
  HouseholdChore,
  HouseholdCleanupResponse,
  HouseholdExceptionView,
  HouseholdOverviewResponse,
  HouseholdPolicyView,
  ImportantDateItem,
  IntelPriority,
  LifePlannerOverviewResponse,
  ReminderPreferenceView,
  UnifiedIntelligenceHubOverviewResponse,
  NasStatusResponse,
  NasSyncResult,
  OperationsDevicesResponse,
  OrchestratedActionView,
  ParentAuthSession,
  PendingTotpSetup,
  PrivacyOverviewResponse,
  ProposedWeeklyTask,
  PublicDemoActionName,
  ReadinessResponse,
  RecurrencePattern,
  RegisterSmartDevicePayload,
  RemoveAccountResponse,
  Role,
  RoutineDefinition,
  SafetyStateResponse,
  SessionHistoryItem,
  SessionStatusResponse,
  SmartAutomationTrigger,
  SmartDeviceCommandPayload,
  SmartDeviceView,
  SmartHomeOverviewResponse,
  TaskWeekday,
  UpdatePolicyPayload,
  UpdatePlannerDatePayload,
  UpdatePlannerTaskPayload,
  UpsertStepRulePayload,
  VerificationStatus,
  WeeklyPlanResponse,
} from "./types.ts";

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export class ApiRequestError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

const LOCAL_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

export interface AuthDiagnosticEntry {
  timestampIso: string;
  method: string;
  path: string;
  status: number;
  apiOrigin: string;
  category:
    | "ok"
    | "invalid_credentials"
    | "session_expired"
    | "rate_limited"
    | "misconfigured_origin"
    | "spa_html_response"
    | "backend_unavailable"
    | "network_or_cors"
    | "http_error";
}

const MAX_AUTH_DIAGNOSTICS = 30;
const authDiagnosticsRing: AuthDiagnosticEntry[] = [];

function recordAuthDiagnostic(entry: Omit<AuthDiagnosticEntry, "timestampIso">): void {
  authDiagnosticsRing.push({ ...entry, timestampIso: new Date().toISOString() });
  if (authDiagnosticsRing.length > MAX_AUTH_DIAGNOSTICS) {
    authDiagnosticsRing.splice(0, authDiagnosticsRing.length - MAX_AUTH_DIAGNOSTICS);
  }
}

/** Return recent safe auth diagnostic events (never contains credentials, tokens, or cookies). */
export function getRecentAuthDiagnostics(): readonly AuthDiagnosticEntry[] {
  return [...authDiagnosticsRing];
}

export function clearAuthDiagnostics(): void {
  authDiagnosticsRing.length = 0;
}

export interface PageOriginLike {
  protocol?: string;
  hostname?: string;
  origin?: string;
}

export function evaluateApiBaseUrl(
  explicitBaseUrl?: string,
  pageOrigin?: PageOriginLike,
): { baseUrl: string; error: string | null } {
  const envUrl =
    (import.meta as { env?: Record<string, string | undefined> }).env
      ?.VITE_HOMEGUARD_API_BASE_URL ?? "";
  const candidate = (explicitBaseUrl ?? envUrl).trim();
  const resolvedPage =
    pageOrigin ?? (typeof window !== "undefined" ? window.location : undefined);
  const pageIsHttps = resolvedPage?.protocol === "https:";
  const pageHost = (resolvedPage?.hostname ?? "").toLowerCase();
  const pageIsLocalHost = !pageHost || LOCAL_HOSTS.has(pageHost);
  const resolvedPageOrigin =
    resolvedPage?.origin ??
    (resolvedPage?.protocol && pageHost ? `${resolvedPage.protocol}//${pageHost}` : "");

  if (!candidate) {
    if (pageIsHttps && !pageIsLocalHost) {
      return {
        baseUrl: "",
        error:
          "HOMEGUARD backend URL is not configured (VITE_HOMEGUARD_API_BASE_URL). Set VITE_HOMEGUARD_API_BASE_URL in Vercel to your secured HTTPS HOMEGUARD backend origin.",
      };
    }
    return { baseUrl: "", error: null };
  }
  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    return {
      baseUrl: "",
      error: "Invalid VITE_HOMEGUARD_API_BASE_URL: expected an http(s) origin.",
    };
  }
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    return {
      baseUrl: "",
      error: "Invalid VITE_HOMEGUARD_API_BASE_URL: protocol must be http: or https:.",
    };
  }
  if (parsed.username || parsed.password) {
    return {
      baseUrl: "",
      error: "Invalid VITE_HOMEGUARD_API_BASE_URL: credentials in URL are not allowed.",
    };
  }
  if ((parsed.pathname !== "" && parsed.pathname !== "/") || parsed.search || parsed.hash) {
    return {
      baseUrl: "",
      error:
        "Invalid VITE_HOMEGUARD_API_BASE_URL: specify the backend origin only (no path, query, or hash).",
    };
  }
  if (pageIsHttps && parsed.protocol !== "https:") {
    return {
      baseUrl: "",
      error: "Insecure HTTP backend origin rejected when running on HTTPS.",
    };
  }
  if (pageIsHttps && LOCAL_HOSTS.has(parsed.hostname.toLowerCase())) {
    return {
      baseUrl: "",
      error: "Loopback backend origin cannot be used directly from an HTTPS deployment.",
    };
  }
  if (
    pageIsHttps &&
    !pageIsLocalHost &&
    resolvedPageOrigin &&
    parsed.origin.toLowerCase() === resolvedPageOrigin.toLowerCase()
  ) {
    return {
      baseUrl: "",
      error:
        "VITE_HOMEGUARD_API_BASE_URL must point to the FastAPI backend origin, not the static frontend origin.",
    };
  }
  return { baseUrl: parsed.origin, error: null };
}

export function resolveApiBaseUrl(
  explicitBaseUrl?: string,
  pageOrigin?: PageOriginLike,
): string {
  const { baseUrl, error } = evaluateApiBaseUrl(explicitBaseUrl, pageOrigin);
  if (error) {
    throw new Error(error);
  }
  return baseUrl;
}

export class HomeguardDemoApiClient {
  private readonly fetchImpl: FetchLike;
  private readonly baseUrl: string;
  readonly configurationError: string | null;

  constructor(fetchImpl?: FetchLike, baseUrl?: string, pageOrigin?: PageOriginLike) {
    this.fetchImpl = fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
    const evaluated = evaluateApiBaseUrl(baseUrl, pageOrigin);
    this.baseUrl = evaluated.baseUrl;
    this.configurationError = evaluated.error;
  }

  getBaseUrl(): string {
    return this.baseUrl;
  }

  private async requestJson<T>(path: string, init?: RequestInit): Promise<T> {
    if (this.configurationError) {
      throw new ApiRequestError(503, this.configurationError);
    }
    const controller =
      typeof AbortController !== "undefined" && !init?.signal ? new AbortController() : null;
    const timeoutId =
      controller !== null
        ? globalThis.setTimeout(() => controller.abort(), 15_000)
        : null;
    try {
      const response = await this.fetchImpl(`${this.baseUrl}${path}`, {
        headers: {
          ...(init?.body !== undefined ? { "Content-Type": "application/json" } : {}),
          ...(init?.headers ?? {}),
        },
        ...(controller ? { signal: controller.signal } : {}),
        ...init,
      });
      if (!response.ok) {
        let detail = `HTTP ${response.status}`;
        try {
          const body = (await response.json()) as { detail?: string };
          if (body.detail) {
            detail = `${detail}: ${body.detail}`;
          }
        } catch {
          // Ignore non-JSON error payloads safely.
        }
        throw new ApiRequestError(response.status, detail);
      }
      return (await response.json()) as T;
    } catch (err) {
      if (err instanceof ApiRequestError) {
        throw err;
      }
      if (err instanceof Error && err.name === "AbortError") {
        throw new ApiRequestError(504, "Request timed out waiting for local backend");
      }
      const target = this.baseUrl || "the local HOMEGUARD backend";
      throw new ApiRequestError(
        0,
        `Unable to reach ${target}. Verify Tailscale connectivity and backend CORS configuration.`,
      );
    } finally {
      if (timeoutId !== null) {
        globalThis.clearTimeout(timeoutId);
      }
    }
  }

  async fetchSnapshot(doorId = "front_door"): Promise<DashboardSnapshot> {
    const [session, safety, door] = await Promise.all([
      this.requestJson<SessionStatusResponse>("/dev/simulator/session/status"),
      this.requestJson<SafetyStateResponse>("/dev/simulator/safety/state"),
      this.requestJson<DoorStateResponse>(`/dev/simulator/door/state/${encodeURIComponent(doorId)}`),
    ]);
    return {
      session,
      safety,
      door,
      fetchedAtIso: new Date().toISOString(),
    };
  }

  async simulateDoorOpen(doorId = "front_door"): Promise<unknown> {
    const externalId =
      typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
        ? `demo-open-${crypto.randomUUID()}`
        : `demo-open-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
    return this.requestJson("/dev/simulator/door/event", {
      method: "POST",
      body: JSON.stringify({
        door_id: doorId,
        event_type: "DOOR_OPENED",
        external_event_id: externalId,
      }),
    });
  }

  async resetDemoCooldown(doorId = "front_door"): Promise<DoorStateResponse> {
    return this.requestJson<DoorStateResponse>("/dev/simulator/door/cooldown", {
      method: "POST",
      body: JSON.stringify({
        door_id: doorId,
        active_session: false,
        reset_cooldown: true,
      }),
    });
  }

  async sendDoorHeartbeat(): Promise<unknown> {
    return this.requestJson("/dev/simulator/door/heartbeat", {
      method: "POST",
      body: JSON.stringify({}),
    });
  }

  async confirmArrivalChild(): Promise<unknown> {
    return this.requestJson("/dev/simulator/arrival/confirm-child", {
      method: "POST",
      body: JSON.stringify({
        confirmation_source: "PARENT_DEMO_CHILD_SIM",
      }),
    });
  }

  async dismissArrival(): Promise<unknown> {
    return this.requestJson("/dev/simulator/arrival/dismiss", {
      method: "POST",
      body: JSON.stringify({
        reason: "adult_dismissal",
      }),
    });
  }

  async completeCurrentTask(): Promise<unknown> {
    return this.requestJson("/dev/simulator/session/complete-task", {
      method: "POST",
      body: JSON.stringify({}),
    });
  }

  async requestHelp(): Promise<unknown> {
    return this.requestJson("/dev/simulator/safety/help", {
      method: "POST",
      body: JSON.stringify({
        reason: "child_help_request",
      }),
    });
  }

  async resolveHelp(): Promise<unknown> {
    return this.requestJson("/dev/simulator/safety/help/resolve", {
      method: "POST",
    });
  }

  async escalateHelp(): Promise<unknown> {
    return this.requestJson("/dev/simulator/safety/help/escalate", {
      method: "POST",
    });
  }

  async triggerEmergency(holdDurationMs = 3100): Promise<unknown> {
    return this.requestJson("/dev/simulator/safety/emergency", {
      method: "POST",
      body: JSON.stringify({
        hold_duration_ms: holdDurationMs,
      }),
    });
  }

  async acknowledgeEmergency(actorId = "parent-demo-1"): Promise<unknown> {
    return this.requestJson("/dev/simulator/safety/emergency/acknowledge", {
      method: "POST",
      body: JSON.stringify({
        actor_id: actorId,
      }),
    });
  }

  async getVoicePrompt(sessionId?: string): Promise<{
    session_id: string | null;
    fsm_state: string;
    step_id: string | null;
    step_title: string | null;
    question_prompt: string;
    playback_degraded: boolean;
  }> {
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
    return this.requestJson(`/dev/simulator/voice/prompt${query}`);
  }

  async simulateVoiceTurn(options: {
    utterance?: string;
    simulate_silence?: boolean;
    simulate_stt_failure?: boolean;
    simulate_mic_muted?: boolean;
    session_id?: string;
  }): Promise<{
    status: string;
    spoken_response: string;
    verification_status: VerificationStatus | null;
    step_id: string | null;
    next_question_prompt: string | null;
  }> {
    return this.requestJson("/dev/simulator/voice/turn", {
      method: "POST",
      body: JSON.stringify(options),
    });
  }
}

export interface UpsertStepPayload {
  step_id: string;
  step_order: number;
  title: string;
  prompt_template: string;
  verification_mode: VerificationStatus;
  sensor_id?: string | null;
  expected_sensor_event?: string | null;
  established_physical_fact?: string | null;
}

export class HomeguardParentApiClient {
  private readonly fetchImpl: FetchLike;
  private readonly baseUrl: string;
  readonly configurationError: string | null;
  private csrfToken: string | null = null;

  constructor(fetchImpl?: FetchLike, baseUrl?: string, pageOrigin?: PageOriginLike) {
    this.fetchImpl = fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
    const evaluated = evaluateApiBaseUrl(baseUrl, pageOrigin);
    this.baseUrl = evaluated.baseUrl;
    this.configurationError = evaluated.error;
  }

  getBaseUrl(): string {
    return this.baseUrl;
  }

  setCsrfToken(token: string | null): void {
    this.csrfToken = token;
  }

  getCsrfToken(): string | null {
    return this.csrfToken;
  }

  private async requestJson<T>(path: string, init?: RequestInit, mutate = false): Promise<T> {
    const method = (init?.method ?? "GET").toUpperCase();
    const isAuthPath = path.startsWith("/api/v1/auth/");
    const apiOrigin = this.baseUrl || "same-origin";

    if (this.configurationError) {
      if (isAuthPath) {
        recordAuthDiagnostic({
          method,
          path,
          status: 503,
          apiOrigin,
          category: "misconfigured_origin",
        });
      }
      throw new ApiRequestError(503, this.configurationError);
    }
    const headers: Record<string, string> = {
      ...(init?.body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...((init?.headers as Record<string, string> | undefined) ?? {}),
    };
    if (mutate && this.csrfToken) {
      headers["X-CSRF-Token"] = this.csrfToken;
    }
    const controller =
      typeof AbortController !== "undefined" && !init?.signal ? new AbortController() : null;
    const timeoutId =
      controller !== null
        ? globalThis.setTimeout(() => controller.abort(), 15_000)
        : null;
    try {
      const response = await this.fetchImpl(`${this.baseUrl}${path}`, {
        credentials: "include",
        ...(controller ? { signal: controller.signal } : {}),
        ...init,
        headers,
      });
      const contentType = (response.headers?.get?.("content-type") ?? "").toLowerCase();
      const isHtml = contentType.includes("text/html");

      if (!response.ok) {
        if (response.status === 405) {
          if (isAuthPath) {
            recordAuthDiagnostic({
              method,
              path,
              status: 405,
              apiOrigin,
              category: "misconfigured_origin",
            });
          }
          throw new ApiRequestError(
            405,
            `HTTP 405: Method not allowed for ${path}. The request may be hitting the static frontend instead of the FastAPI backend (check VITE_HOMEGUARD_API_BASE_URL and Vercel rewrite rules).`,
          );
        }
        let detail = `HTTP ${response.status}`;
        if (isHtml) {
          detail = `${detail}: Unexpected HTML response from API endpoint (check backend URL or Vercel rewrite rules).`;
        } else {
          try {
            const body = (await response.json()) as {
              detail?:
                | string
                | { error_code?: string; message?: string }
                | Array<{ msg?: string }>;
            };
            if (typeof body.detail === "string") {
              detail = `${detail}: ${body.detail}`;
            } else if (Array.isArray(body.detail)) {
              const joined = body.detail
                .map((entry) => entry.msg ?? "")
                .filter(Boolean)
                .join("; ");
              if (joined) {
                detail = `${detail}: ${joined}`;
              }
            } else if (body.detail && typeof body.detail === "object") {
              detail = `${detail}: ${body.detail.error_code ?? ""} ${body.detail.message ?? ""}`.trim();
            }
          } catch {
            // Ignore non-JSON error payloads safely.
          }
        }
        if (isAuthPath) {
          const category: AuthDiagnosticEntry["category"] =
            response.status === 401
              ? path.endsWith("/login")
                ? "invalid_credentials"
                : "session_expired"
              : response.status === 429
                ? "rate_limited"
                : response.status === 503 || response.status === 504
                  ? "backend_unavailable"
                  : isHtml
                    ? "spa_html_response"
                    : "http_error";
          recordAuthDiagnostic({ method, path, status: response.status, apiOrigin, category });
        }
        throw new ApiRequestError(response.status, detail);
      }

      if (isHtml) {
        if (isAuthPath) {
          recordAuthDiagnostic({
            method,
            path,
            status: response.status,
            apiOrigin,
            category: "spa_html_response",
          });
        }
        throw new ApiRequestError(
          502,
          `Unexpected HTML response from ${path} (HTTP ${response.status}). Check VITE_HOMEGUARD_API_BASE_URL and ensure Vercel rewrites never intercept /api/*.`,
        );
      }

      let parsed: T;
      try {
        parsed = (await response.json()) as T;
      } catch {
        if (isAuthPath) {
          recordAuthDiagnostic({
            method,
            path,
            status: response.status,
            apiOrigin,
            category: "spa_html_response",
          });
        }
        throw new ApiRequestError(
          502,
          `Invalid JSON response from ${path} (HTTP ${response.status}). Verify the backend endpoint URL.`,
        );
      }

      if (isAuthPath) {
        recordAuthDiagnostic({
          method,
          path,
          status: response.status,
          apiOrigin,
          category: "ok",
        });
      }
      return parsed;
    } catch (err) {
      if (err instanceof ApiRequestError) {
        throw err;
      }
      if (err instanceof Error && err.name === "AbortError") {
        if (isAuthPath) {
          recordAuthDiagnostic({
            method,
            path,
            status: 504,
            apiOrigin,
            category: "backend_unavailable",
          });
        }
        throw new ApiRequestError(504, "Request timed out waiting for local backend");
      }
      if (isAuthPath) {
        recordAuthDiagnostic({
          method,
          path,
          status: 0,
          apiOrigin,
          category: "network_or_cors",
        });
      }
      const target = this.baseUrl || "the local HOMEGUARD backend";
      throw new ApiRequestError(
        0,
        `Unable to reach ${target}. Verify Tailscale connectivity and backend CORS configuration.`,
      );
    } finally {
      if (timeoutId !== null) {
        globalThis.clearTimeout(timeoutId);
      }
    }
  }

  async fetchReadiness(): Promise<ReadinessResponse> {
    if (this.configurationError) {
      throw new ApiRequestError(503, this.configurationError);
    }
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timeoutId =
      controller !== null
        ? globalThis.setTimeout(() => controller.abort(), 8_000)
        : null;
    try {
      const response = await this.fetchImpl(
        `${this.baseUrl}/readyz`,
        controller ? { signal: controller.signal } : undefined,
      );
      if (!response.ok && response.status !== 503) {
        throw new ApiRequestError(response.status, `HTTP ${response.status}`);
      }
      const contentType = (response.headers?.get?.("content-type") ?? "").toLowerCase();
      if (contentType.includes("text/html")) {
        throw new ApiRequestError(
          502,
          "Readiness endpoint returned HTML instead of JSON — check VITE_HOMEGUARD_API_BASE_URL and Vercel rewrite rules.",
        );
      }
      try {
        return (await response.json()) as ReadinessResponse;
      } catch {
        throw new ApiRequestError(
          502,
          `Readiness endpoint returned invalid JSON (HTTP ${response.status}).`,
        );
      }
    } catch (err) {
      if (err instanceof ApiRequestError) {
        throw err;
      }
      if (err instanceof Error && err.name === "AbortError") {
        throw new ApiRequestError(504, "Request timed out waiting for local backend");
      }
      const target = this.baseUrl || "the local HOMEGUARD backend";
      throw new ApiRequestError(
        0,
        `Unable to reach ${target}. Verify Tailscale connectivity and backend CORS configuration.`,
      );
    } finally {
      if (timeoutId !== null) {
        globalThis.clearTimeout(timeoutId);
      }
    }
  }

  async login(username: string, password: string, totpCode?: string): Promise<ParentAuthSession> {
    const cleanUsername = username.trim();
    if (!cleanUsername || !password || !password.trim()) {
      recordAuthDiagnostic({
        method: "POST",
        path: "/api/v1/auth/login",
        status: 400,
        apiOrigin: this.baseUrl || "same-origin",
        category: "invalid_credentials",
      });
      throw new ApiRequestError(400, "Enter both your username and password.");
    }
    const res = await this.requestJson<ParentAuthSession>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({
        username: cleanUsername,
        password,
        totp_code: totpCode && totpCode.trim() ? totpCode.trim() : null,
      }),
    });
    this.csrfToken = res.csrf_token;
    return res;
  }

  async stepUp(password: string, totpCode?: string): Promise<ParentAuthSession> {
    const res = await this.requestJson<ParentAuthSession>(
      "/api/v1/auth/step-up",
      {
        method: "POST",
        body: JSON.stringify({
          password,
          totp_code: totpCode && totpCode.trim() ? totpCode.trim() : null,
        }),
      },
      true,
    );
    this.csrfToken = res.csrf_token;
    return res;
  }

  async logout(): Promise<void> {
    await this.requestJson("/api/v1/auth/logout", { method: "POST" }, true);
    this.csrfToken = null;
  }

  async getMe(): Promise<ParentAuthSession> {
    const res = await this.requestJson<ParentAuthSession>("/api/v1/auth/me");
    this.csrfToken = res.csrf_token;
    return res;
  }

  async getActiveSession(): Promise<ActiveParentSnapshot> {
    return this.requestJson<ActiveParentSnapshot>("/api/v1/sessions/active");
  }

  async confirmArrival(sessionId: string): Promise<unknown> {
    return this.requestJson(
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/confirm-arrival`,
      { method: "POST", body: JSON.stringify({}) },
      true,
    );
  }

  async overrideStep(
    sessionId: string,
    stepId: string,
    verificationStatus: "PARENT_VERIFIED" | "UNVERIFIED",
    reason = "parent_dashboard_override",
  ): Promise<unknown> {
    return this.requestJson(
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/steps/${encodeURIComponent(stepId)}/override`,
      {
        method: "POST",
        body: JSON.stringify({ verification_status: verificationStatus, reason }),
      },
      true,
    );
  }

  async pauseSession(sessionId: string): Promise<unknown> {
    return this.requestJson(
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/pause`,
      { method: "POST" },
      true,
    );
  }

  async resumeSession(sessionId: string): Promise<unknown> {
    return this.requestJson(
      `/api/v1/sessions/${encodeURIComponent(sessionId)}/resume`,
      { method: "POST" },
      true,
    );
  }

  async ackEmergency(alertId: string): Promise<unknown> {
    return this.requestJson(
      `/api/v1/alerts/${encodeURIComponent(alertId)}/ack-emergency`,
      { method: "POST" },
      true,
    );
  }

  async clearEmergency(alertId: string): Promise<unknown> {
    return this.requestJson(
      `/api/v1/alerts/${encodeURIComponent(alertId)}/clear-emergency`,
      { method: "POST", body: JSON.stringify({}) },
      true,
    );
  }

  async getRoutines(): Promise<RoutineDefinition[]> {
    return this.requestJson<RoutineDefinition[]>("/api/v1/routines");
  }

  async upsertRoutineStep(routineId: string, step: UpsertStepPayload): Promise<unknown> {
    return this.requestJson(
      `/api/v1/routines/${encodeURIComponent(routineId)}/steps`,
      { method: "POST", body: JSON.stringify(step) },
      true,
    );
  }

  async deleteRoutineStep(routineId: string, stepId: string): Promise<unknown> {
    return this.requestJson(
      `/api/v1/routines/${encodeURIComponent(routineId)}/steps/${encodeURIComponent(stepId)}`,
      { method: "DELETE" },
      true,
    );
  }

  async reorderRoutineSteps(routineId: string, stepIds: string[]): Promise<unknown> {
    return this.requestJson(
      `/api/v1/routines/${encodeURIComponent(routineId)}/steps/reorder`,
      { method: "POST", body: JSON.stringify({ step_ids: stepIds }) },
      true,
    );
  }

  async exportBackup(): Promise<{ backup_id: string; scrubbed_rows: number }> {
    return this.requestJson("/api/v1/backups/export", { method: "POST" }, true);
  }

  async getAuditLogs(limit = 50): Promise<AuditLogSummary[]> {
    return this.requestJson<AuditLogSummary[]>(`/api/v1/audit-logs?limit=${limit}`);
  }

  async listAccounts(): Promise<AccountSummary[]> {
    return this.requestJson<AccountSummary[]>("/api/v1/auth/accounts");
  }

  async createAccount(
    username: string,
    password: string,
    role: Role,
    enableTotp = false,
  ): Promise<AccountSummary> {
    return this.requestJson<AccountSummary>(
      "/api/v1/auth/accounts",
      {
        method: "POST",
        body: JSON.stringify({
          username,
          password,
          role,
          enable_totp: enableTotp,
        }),
      },
      true,
    );
  }

  async removeAccount(accountId: string): Promise<RemoveAccountResponse> {
    return this.requestJson<RemoveAccountResponse>(
      `/api/v1/auth/accounts/${encodeURIComponent(accountId)}`,
      { method: "DELETE" },
      true,
    );
  }

  async setupOwnTotp(): Promise<PendingTotpSetup> {
    const res = await this.requestJson<Partial<PendingTotpSetup>>(
      "/api/v1/auth/totp/setup",
      { method: "POST" },
      true,
    );
    if (
      typeof res.pending_id !== "string" ||
      !res.pending_id ||
      typeof res.totp_provisioning_uri !== "string" ||
      !res.totp_provisioning_uri
    ) {
      throw new ApiRequestError(
        502,
        "Two-phase TOTP setup requires restarting the local HOMEGUARD backend server.",
      );
    }
    let resolvedSecret =
      typeof res.manual_secret === "string" ? res.manual_secret.trim() : "";
    if (!resolvedSecret) {
      try {
        resolvedSecret =
          new URL(res.totp_provisioning_uri).searchParams.get("secret")?.trim() ?? "";
      } catch {
        resolvedSecret = "";
      }
    }
    if (!resolvedSecret) {
      throw new ApiRequestError(
        502,
        "Two-phase TOTP setup requires restarting the local HOMEGUARD backend server.",
      );
    }
    return {
      pending_id: res.pending_id,
      totp_provisioning_uri: res.totp_provisioning_uri,
      manual_secret: resolvedSecret,
      totp_enabled: Boolean(res.totp_enabled),
      replacing_active: Boolean(res.replacing_active),
      expires_in_seconds:
        typeof res.expires_in_seconds === "number" && Number.isFinite(res.expires_in_seconds)
          ? res.expires_in_seconds
          : 600,
    };
  }

  async confirmOwnTotp(
    pendingId: string,
    totpCode: string,
    confirmReplace = false,
  ): Promise<AccountSummary> {
    return this.requestJson<AccountSummary>(
      "/api/v1/auth/totp/confirm",
      {
        method: "POST",
        body: JSON.stringify({
          pending_id: pendingId,
          totp_code: totpCode.trim(),
          confirm_replace: confirmReplace,
        }),
      },
      true,
    );
  }

  async cancelOwnTotp(): Promise<{ cancelled: boolean; totp_enabled: boolean }> {
    return this.requestJson<{ cancelled: boolean; totp_enabled: boolean }>(
      "/api/v1/auth/totp/cancel",
      { method: "POST" },
      true,
    );
  }

  async disableOwnTotp(password: string, totpCode: string): Promise<AccountSummary> {
    return this.requestJson<AccountSummary>(
      "/api/v1/auth/totp/disable",
      {
        method: "POST",
        body: JSON.stringify({
          password,
          totp_code: totpCode.trim(),
        }),
      },
      true,
    );
  }

  async authorizeRecovery(): Promise<{
    recovery_gate_state: string;
    closed_sessions: number;
    cancelled_reminders: number;
  }> {
    return this.requestJson("/api/v1/recovery/authorize", { method: "POST" }, true);
  }

  async createRoutine(payload: {
    routine_id: string;
    name: string;
    initial_step_title?: string;
    initial_step_prompt?: string;
  }): Promise<RoutineDefinition> {
    return this.requestJson<RoutineDefinition>(
      "/api/v1/routines",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async archiveRoutine(routineId: string): Promise<{ id: string; name: string; active: boolean }> {
    return this.requestJson(
      `/api/v1/routines/${encodeURIComponent(routineId)}/archive`,
      { method: "POST" },
      true,
    );
  }

  async unarchiveRoutine(routineId: string): Promise<{ id: string; name: string; active: boolean }> {
    return this.requestJson(
      `/api/v1/routines/${encodeURIComponent(routineId)}/unarchive`,
      { method: "POST" },
      true,
    );
  }

  async deleteRoutine(routineId: string): Promise<{ deleted_routine_id: string; deleted: boolean }> {
    return this.requestJson(
      `/api/v1/routines/${encodeURIComponent(routineId)}`,
      { method: "DELETE" },
      true,
    );
  }

  async getSessionsHistory(limit = 50): Promise<SessionHistoryItem[]> {
    return this.requestJson<SessionHistoryItem[]>(`/api/v1/sessions?limit=${limit}`);
  }

  async getPrivacyOverview(): Promise<PrivacyOverviewResponse> {
    return this.requestJson<PrivacyOverviewResponse>("/api/v1/privacy/overview");
  }

  async executeHouseholdCleanup(payload: {
    confirm_phrase: string;
    deactivate_caregivers: boolean;
    archive_unused_routines: boolean;
    scrub_expired_transcripts: boolean;
  }): Promise<HouseholdCleanupResponse> {
    return this.requestJson<HouseholdCleanupResponse>(
      "/api/v1/privacy/household-cleanup",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async getExperienceDemo(): Promise<ExperienceDemoState> {
    return this.requestJson<ExperienceDemoState>("/api/v1/experience/demo");
  }

  async runExperienceDemoAction(action: string, utterance?: string): Promise<ExperienceDemoState> {
    return this.requestJson<ExperienceDemoState>(
      "/api/v1/experience/demo/action",
      {
        method: "POST",
        body: JSON.stringify(utterance ? { action, utterance } : { action }),
      },
      true,
    );
  }

  async getExperienceArchitecture(): Promise<ExperienceArchitectureResponse> {
    return this.requestJson<ExperienceArchitectureResponse>("/api/v1/experience/architecture");
  }

  async askHomeguardGuide(payload: {
    question: string;
    section: string;
    skill_level: "beginner" | "technical";
    presentation_mode?: boolean;
  }): Promise<GuideResponse> {
    return this.requestJson<GuideResponse>(
      "/api/v1/guide/ask",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async getGmailStatus(): Promise<GmailStatusResponse> {
    return this.requestJson<GmailStatusResponse>("/api/integrations/gmail/status");
  }

  async startGmailOAuth(): Promise<{
    authorization_url: string;
    state: string;
    scope: string;
    scopes?: string[];
    dedicated_account_email?: string;
    expires_in_seconds: number;
  }> {
    return this.requestJson("/api/integrations/gmail/auth");
  }

  async completeGmailOAuthCallback(
    code: string,
    state: string,
  ): Promise<{
    status: string;
    account_email?: string | null;
    granted_scope: string | null;
    token_expires_at_utc: string | null;
    last_history_id?: string | null;
  }> {
    return this.requestJson(
      "/api/integrations/gmail/callback",
      { method: "POST", body: JSON.stringify({ code, state }) },
      true,
    );
  }

  async disconnectGmail(
    deleteLocalData = true,
  ): Promise<{ status: string; deleted_tasks: number }> {
    return this.requestJson(
      "/api/integrations/gmail/disconnect",
      { method: "POST", body: JSON.stringify({ delete_local_data: deleteLocalData }) },
      true,
    );
  }

  async syncGmailMessages(retrieveTrustedContent?: boolean): Promise<{
    messages_inspected: number;
    relevant_emails: number;
    ignored_emails: number;
    proposed_inserted: number;
    duplicates_skipped: number;
    sync_mode?: string;
    history_id?: string | null;
    incoming_events_recorded?: number;
    trusted_events?: number;
    untrusted_ignored?: number;
    hub_extractions_inserted?: number;
    content_retrieval_mode?: string;
  }> {
    const qs =
      retrieveTrustedContent !== undefined
        ? `?retrieve_trusted_content=${String(retrieveTrustedContent)}`
        : "";
    return this.requestJson(`/api/integrations/gmail/sync${qs}`, { method: "POST" }, true);
  }

  async getGmailEvents(): Promise<GmailEventsOverviewResponse> {
    return this.requestJson<GmailEventsOverviewResponse>("/api/integrations/gmail/events");
  }

  async addGmailTrustedSender(payload: {
    email_address: string;
    label?: string;
    can_send_incoming?: boolean;
    can_receive_notifications?: boolean;
  }): Promise<{ trusted_sender: GmailTrustedSenderView; events: GmailEventsOverviewResponse }> {
    return this.requestJson(
      "/api/integrations/gmail/trusted-senders",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async removeGmailTrustedSender(
    emailAddress: string,
  ): Promise<{ removed: boolean; events: GmailEventsOverviewResponse }> {
    return this.requestJson(
      `/api/integrations/gmail/trusted-senders/${encodeURIComponent(emailAddress)}`,
      { method: "DELETE" },
      true,
    );
  }

  async sendGmailNotification(payload: {
    recipient_email: string;
    notification_type?: string;
    subject: string;
    body_text: string;
    dedup_key?: string;
  }): Promise<{ notification: GmailNotificationLogView; events: GmailEventsOverviewResponse }> {
    return this.requestJson(
      "/api/integrations/gmail/notifications/send",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async getWeeklyPlan(): Promise<WeeklyPlanResponse> {
    return this.requestJson<WeeklyPlanResponse>("/api/v1/gmail/weekly-plan");
  }

  async editProposedTask(
    taskId: string,
    payload: {
      title?: string;
      description?: string;
      weekday?: TaskWeekday;
      due_date_local?: string | null;
      clear_due_date?: boolean;
      scheduled_time_local?: string | null;
      clear_time?: boolean;
      recurrence?: RecurrencePattern;
    },
  ): Promise<ProposedWeeklyTask> {
    return this.requestJson<ProposedWeeklyTask>(
      `/api/v1/gmail/tasks/${encodeURIComponent(taskId)}`,
      { method: "PATCH", body: JSON.stringify(payload) },
      true,
    );
  }

  async approveProposedTask(
    taskId: string,
    routineId: string,
    verificationMode: "CHILD_REPORTED" | "PARENT_VERIFIED" = "CHILD_REPORTED",
  ): Promise<ProposedWeeklyTask> {
    return this.requestJson<ProposedWeeklyTask>(
      `/api/v1/gmail/tasks/${encodeURIComponent(taskId)}/approve`,
      {
        method: "POST",
        body: JSON.stringify({ routine_id: routineId, verification_mode: verificationMode }),
      },
      true,
    );
  }

  async rejectProposedTask(taskId: string): Promise<ProposedWeeklyTask> {
    return this.requestJson<ProposedWeeklyTask>(
      `/api/v1/gmail/tasks/${encodeURIComponent(taskId)}/reject`,
      { method: "POST" },
      true,
    );
  }

  async getHouseholdOverview(): Promise<HouseholdOverviewResponse> {
    return this.requestJson<HouseholdOverviewResponse>("/api/v1/household/overview");
  }

  async updateHouseholdProfile(payload: {
    name: string;
    locale?: string;
    timezone_name?: string;
  }): Promise<unknown> {
    return this.requestJson(
      "/api/v1/household/profile",
      { method: "PUT", body: JSON.stringify(payload) },
      true,
    );
  }

  async addFamilyMember(payload: {
    display_name: string;
    member_role: FamilyMemberRole;
    birthday_mm_dd?: string | null;
    private_notes?: string | null;
    visibility_scope?: "HOUSEHOLD_SHARED" | "PARENT_PRIVATE";
  }): Promise<unknown> {
    return this.requestJson(
      "/api/v1/household/members",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async removeFamilyMember(memberId: string): Promise<unknown> {
    return this.requestJson(
      `/api/v1/household/members/${encodeURIComponent(memberId)}`,
      { method: "DELETE" },
      true,
    );
  }

  async createAnnouncement(payload: {
    title: string;
    body: string;
    audience?: "ALL_MEMBERS" | "ADULTS_ONLY" | "CHILDREN";
    pinned?: boolean;
  }): Promise<unknown> {
    return this.requestJson(
      "/api/v1/household/announcements",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async addImportantDate(payload: {
    title: string;
    date_mm_dd: string;
    category: "BIRTHDAY" | "SCHOOL_HOLIDAY" | "APPOINTMENT" | "FAMILY_EVENT";
    visibility_scope?: "HOUSEHOLD_SHARED" | "PARENT_PRIVATE";
  }): Promise<unknown> {
    return this.requestJson(
      "/api/v1/household/dates",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async createChore(payload: {
    title: string;
    assigned_member_name: string;
    recurrence: ChoreRecurrencePattern;
    weekday?: string;
    age_appropriate_note?: string | null;
    recurrence_days?: string | null;
    interval_days?: number;
  }): Promise<unknown> {
    return this.requestJson(
      "/api/v1/household/chores",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async completeChore(choreId: string): Promise<unknown> {
    return this.requestJson(
      `/api/v1/household/chores/${encodeURIComponent(choreId)}/complete`,
      { method: "POST" },
      true,
    );
  }

  async upsertResource(payload: {
    name: string;
    category: "GROCERY" | "PANTRY" | "ESSENTIAL";
    quantity: number;
    unit: string;
    low_stock_threshold: number;
    expires_on_local?: string | null;
    is_recurring?: boolean;
  }): Promise<unknown> {
    return this.requestJson(
      "/api/v1/household/resources",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async adjustResource(resourceId: string, delta: number): Promise<unknown> {
    return this.requestJson(
      `/api/v1/household/resources/${encodeURIComponent(resourceId)}/adjust`,
      { method: "POST", body: JSON.stringify({ delta }) },
      true,
    );
  }

  async deleteResource(resourceId: string): Promise<unknown> {
    return this.requestJson(
      `/api/v1/household/resources/${encodeURIComponent(resourceId)}`,
      { method: "DELETE" },
      true,
    );
  }

  async upsertMemory(payload: {
    category:
      | "PREFERENCE"
      | "HOUSEHOLD_INSTRUCTION"
      | "APPLIANCE_INFO"
      | "IMPORTANT_DATE"
      | "MAINTENANCE_NOTE"
      | "ROUTINE_NOTE";
    title: string;
    content: string;
    visibility_scope: "HOUSEHOLD_SHARED" | "PARENT_PRIVATE";
  }): Promise<unknown> {
    return this.requestJson(
      "/api/v1/household/memories",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async deleteMemory(memoryId: string): Promise<unknown> {
    return this.requestJson(
      `/api/v1/household/memories/${encodeURIComponent(memoryId)}`,
      { method: "DELETE" },
      true,
    );
  }

  async getOperationsDevices(): Promise<OperationsDevicesResponse> {
    return this.requestJson<OperationsDevicesResponse>("/api/v1/operations/devices");
  }

  async controlOperationDevice(
    entityId: string,
    action: string,
    value?: number | string,
  ): Promise<unknown> {
    return this.requestJson(
      `/api/v1/operations/devices/${encodeURIComponent(entityId)}/control`,
      { method: "POST", body: JSON.stringify({ action, value }) },
      true,
    );
  }

  async createMaintenanceReminder(payload: {
    title: string;
    area: string;
    interval_days: number;
    next_due_local: string;
  }): Promise<unknown> {
    return this.requestJson(
      "/api/v1/operations/maintenance",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async completeMaintenanceReminder(maintenanceId: string): Promise<unknown> {
    return this.requestJson(
      `/api/v1/operations/maintenance/${encodeURIComponent(maintenanceId)}/complete`,
      { method: "POST" },
      true,
    );
  }

  async companionChat(
    message: string,
    memberAudience: "parent" | "child" = "parent",
  ): Promise<CompanionChatResponse> {
    return this.requestJson<CompanionChatResponse>(
      "/api/v1/companion/chat",
      { method: "POST", body: JSON.stringify({ message, member_audience: memberAudience }) },
      true,
    );
  }

  async getCompanionBriefing(
    memberAudience: "parent" | "child" = "parent",
    horizon: "auto" | "morning" | "afternoon" | "evening" | "weekly" = "auto",
  ): Promise<HouseholdBriefingResponse> {
    return this.requestJson<HouseholdBriefingResponse>(
      `/api/v1/companion/briefing?member_audience=${encodeURIComponent(memberAudience)}&horizon=${encodeURIComponent(horizon)}`,
    );
  }

  async applyCompanionRecommendation(
    actionKind: string,
    actionPayload: Record<string, unknown>,
  ): Promise<unknown> {
    return this.requestJson(
      "/api/v1/companion/recommendations/apply",
      {
        method: "POST",
        body: JSON.stringify({ action_kind: actionKind, action_payload: actionPayload }),
      },
      true,
    );
  }

  async getGatewayStatus(): Promise<GatewayStatusResponse> {
    return this.requestJson<GatewayStatusResponse>("/api/v1/gateway/status");
  }

  async setGatewayOfflineMode(offlineMode: boolean): Promise<{ offline_mode: boolean }> {
    return this.requestJson(
      "/api/v1/gateway/offline-mode",
      { method: "POST", body: JSON.stringify({ offline_mode: offlineMode }) },
      true,
    );
  }

  async getNasStatus(): Promise<NasStatusResponse> {
    return this.requestJson<NasStatusResponse>("/api/v1/nas/status");
  }

  async syncBackupsToNas(): Promise<NasSyncResult> {
    return this.requestJson<NasSyncResult>(
      "/api/v1/nas/sync-backups",
      { method: "POST" },
      true,
    );
  }

  async getIntelligenceContext(): Promise<ContextEvaluationSummaryView> {
    return this.requestJson<ContextEvaluationSummaryView>("/api/v1/intelligence/context");
  }

  async evaluateIntelligenceContext(): Promise<ContextEvaluationSummaryView> {
    return this.requestJson<ContextEvaluationSummaryView>(
      "/api/v1/intelligence/evaluate",
      { method: "POST" },
      true,
    );
  }

  async getHouseholdPolicy(): Promise<HouseholdPolicyView> {
    return this.requestJson<HouseholdPolicyView>("/api/v1/intelligence/policies");
  }

  async updateHouseholdPolicy(
    payload: UpdatePolicyPayload,
  ): Promise<{ policy: HouseholdPolicyView; context: ContextEvaluationSummaryView }> {
    return this.requestJson<{ policy: HouseholdPolicyView; context: ContextEvaluationSummaryView }>(
      "/api/v1/intelligence/policies",
      { method: "PUT", body: JSON.stringify(payload) },
      true,
    );
  }

  async upsertStepRule(
    stepId: string,
    payload: UpsertStepRulePayload,
  ): Promise<{ rule: unknown; context: ContextEvaluationSummaryView }> {
    return this.requestJson<{ rule: unknown; context: ContextEvaluationSummaryView }>(
      `/api/v1/intelligence/steps/${encodeURIComponent(stepId)}/rule`,
      { method: "PUT", body: JSON.stringify(payload) },
      true,
    );
  }

  async decideOrchestratedAction(
    actionId: string,
    decision: "APPROVE" | "REJECT",
  ): Promise<{ action: OrchestratedActionView; context: ContextEvaluationSummaryView }> {
    return this.requestJson<{ action: OrchestratedActionView; context: ContextEvaluationSummaryView }>(
      `/api/v1/intelligence/actions/${encodeURIComponent(actionId)}/decide`,
      { method: "POST", body: JSON.stringify({ decision }) },
      true,
    );
  }

  async decideHouseholdException(
    exceptionId: string,
    decision: "ACKNOWLEDGED" | "RESOLVED" | "DISMISSED",
    note?: string,
  ): Promise<{ exception: HouseholdExceptionView; context: ContextEvaluationSummaryView }> {
    return this.requestJson<{
      exception: HouseholdExceptionView;
      context: ContextEvaluationSummaryView;
    }>(
      `/api/v1/intelligence/exceptions/${encodeURIComponent(exceptionId)}/decide`,
      { method: "POST", body: JSON.stringify({ decision, note: note ?? null }) },
      true,
    );
  }

  async startDemoSession(): Promise<ParentAuthSession> {
    const res = await this.requestJson<ParentAuthSession>("/api/v1/auth/demo", {
      method: "POST",
    });
    this.csrfToken = res.csrf_token;
    return res;
  }

  async resetDemoSession(): Promise<ParentAuthSession> {
    const res = await this.requestJson<ParentAuthSession>(
      "/api/v1/auth/demo/reset",
      { method: "POST" },
      true,
    );
    this.csrfToken = res.csrf_token;
    return res;
  }

  async runPublicDemoAction(action: PublicDemoActionName): Promise<{
    action: string;
    message: string;
    context: ContextEvaluationSummaryView;
  }> {
    return this.requestJson<{
      action: string;
      message: string;
      context: ContextEvaluationSummaryView;
    }>(
      "/api/v1/demo/actions",
      { method: "POST", body: JSON.stringify({ action }) },
      true,
    );
  }

  async getSmartHomeOverview(sync = false): Promise<SmartHomeOverviewResponse> {
    return this.requestJson<SmartHomeOverviewResponse>(
      `/api/v1/smart-home/overview?sync=${sync ? "true" : "false"}`,
    );
  }

  async syncSmartHomeDevices(): Promise<SmartHomeOverviewResponse> {
    return this.requestJson<SmartHomeOverviewResponse>(
      "/api/v1/smart-home/sync",
      { method: "POST" },
      true,
    );
  }

  async registerSmartDevice(payload: RegisterSmartDevicePayload): Promise<SmartDeviceView> {
    return this.requestJson<SmartDeviceView>(
      "/api/v1/smart-home/devices/register",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async commandSmartDevice(
    deviceId: string,
    payload: SmartDeviceCommandPayload,
  ): Promise<{ device: SmartDeviceView; overview: SmartHomeOverviewResponse }> {
    return this.requestJson<{ device: SmartDeviceView; overview: SmartHomeOverviewResponse }>(
      `/api/v1/smart-home/devices/${encodeURIComponent(deviceId)}/command`,
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async controlRoomLighting(
    room: string,
    payload: Omit<SmartDeviceCommandPayload, "mark_manual_override">,
  ): Promise<{
    room: string;
    updated: SmartDeviceView[];
    errors: string[];
    overview: SmartHomeOverviewResponse;
  }> {
    return this.requestJson<{
      room: string;
      updated: SmartDeviceView[];
      errors: string[];
      overview: SmartHomeOverviewResponse;
    }>(
      `/api/v1/smart-home/rooms/${encodeURIComponent(room)}/lighting`,
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async clearSmartDeviceOverride(
    deviceId: string,
  ): Promise<{ device: SmartDeviceView; overview: SmartHomeOverviewResponse }> {
    return this.requestJson<{ device: SmartDeviceView; overview: SmartHomeOverviewResponse }>(
      `/api/v1/smart-home/devices/${encodeURIComponent(deviceId)}/override/clear`,
      { method: "POST" },
      true,
    );
  }

  async updateSmartDevicePermissions(
    deviceId: string,
    payload: { caregiver_controllable?: boolean; automation_allowed?: boolean },
  ): Promise<{ device: SmartDeviceView; overview: SmartHomeOverviewResponse }> {
    return this.requestJson<{ device: SmartDeviceView; overview: SmartHomeOverviewResponse }>(
      `/api/v1/smart-home/devices/${encodeURIComponent(deviceId)}/permissions`,
      { method: "PUT", body: JSON.stringify(payload) },
      true,
    );
  }

  async updateSmartRoomPermissions(
    room: string,
    payload: {
      automation_enabled?: boolean;
      caregiver_control_allowed?: boolean;
      max_brightness_pct?: number;
      emergency_override_allowed?: boolean;
    },
  ): Promise<{ overview: SmartHomeOverviewResponse }> {
    return this.requestJson<{ overview: SmartHomeOverviewResponse }>(
      `/api/v1/smart-home/rooms/${encodeURIComponent(room)}/permissions`,
      { method: "PUT", body: JSON.stringify(payload) },
      true,
    );
  }

  async updateSmartAutomationRule(
    ruleId: string,
    payload: {
      enabled?: boolean;
      target_room?: string | null;
      respect_manual_override?: boolean;
    },
  ): Promise<{ overview: SmartHomeOverviewResponse }> {
    return this.requestJson<{ overview: SmartHomeOverviewResponse }>(
      `/api/v1/smart-home/automations/${encodeURIComponent(ruleId)}`,
      { method: "PUT", body: JSON.stringify(payload) },
      true,
    );
  }

  async triggerSmartAutomation(triggerType: SmartAutomationTrigger): Promise<{
    trigger_type: SmartAutomationTrigger;
    outcomes: Array<Record<string, unknown>>;
    overview: SmartHomeOverviewResponse;
  }> {
    return this.requestJson<{
      trigger_type: SmartAutomationTrigger;
      outcomes: Array<Record<string, unknown>>;
      overview: SmartHomeOverviewResponse;
    }>(
      `/api/v1/smart-home/automations/${encodeURIComponent(triggerType)}/trigger`,
      { method: "POST" },
      true,
    );
  }

  async getHomeAssistantStatus(): Promise<HomeAssistantIntegrationSnapshotView> {
    return this.requestJson<HomeAssistantIntegrationSnapshotView>(
      "/api/integrations/home-assistant/status",
    );
  }

  async getHomeAssistantEvents(): Promise<{
    connection_status: string;
    connected: boolean;
    ws_active: boolean;
    instance_url: string | null;
    last_event_received: HomeAssistantNormalizedEventView | null;
    events: HomeAssistantNormalizedEventView[];
  }> {
    return this.requestJson("/api/integrations/home-assistant/events");
  }

  async testHomeAssistantConnection(): Promise<HomeAssistantTestResponse> {
    return this.requestJson<HomeAssistantTestResponse>(
      "/api/integrations/home-assistant/test",
      { method: "POST" },
      true,
    );
  }

  async connectHomeAssistant(): Promise<HomeAssistantIntegrationSnapshotView> {
    return this.requestJson<HomeAssistantIntegrationSnapshotView>(
      "/api/integrations/home-assistant/connect",
      { method: "POST" },
      true,
    );
  }

  async syncHomeAssistantEntities(): Promise<HomeAssistantIntegrationSnapshotView> {
    return this.requestJson<HomeAssistantIntegrationSnapshotView>(
      "/api/integrations/home-assistant/sync",
      { method: "POST" },
      true,
    );
  }

  async disconnectHomeAssistant(): Promise<HomeAssistantIntegrationSnapshotView> {
    return this.requestJson<HomeAssistantIntegrationSnapshotView>(
      "/api/integrations/home-assistant/disconnect",
      { method: "POST" },
      true,
    );
  }

  async listHomeAssistantSwitches(sync = false): Promise<{
    connection_status: string;
    connected: boolean;
    configured: boolean;
    meross_entity_id: string | null;
    allowed_switch_entity_ids: string[];
    switches: HomeAssistantSwitchDeviceView[];
    last_error_code: string | null;
    last_error_detail: string | null;
  }> {
    return this.requestJson(
      `/api/integrations/home-assistant/switches?sync=${sync ? "true" : "false"}`,
    );
  }

  async allowlistHomeAssistantSwitch(
    entityId: string,
    allowed: boolean,
  ): Promise<HomeAssistantIntegrationSnapshotView> {
    return this.requestJson<HomeAssistantIntegrationSnapshotView>(
      `/api/integrations/home-assistant/switches/${encodeURIComponent(entityId)}/allowlist`,
      { method: "POST", body: JSON.stringify({ allowed }) },
      true,
    );
  }

  async controlHomeAssistantSwitch(
    entityId: string,
    action: "turn_on" | "turn_off" | "toggle",
  ): Promise<{
    switch: HomeAssistantSwitchDeviceView;
    snapshot: HomeAssistantIntegrationSnapshotView;
  }> {
    return this.requestJson(
      `/api/integrations/home-assistant/switches/${encodeURIComponent(entityId)}/control`,
      { method: "POST", body: JSON.stringify({ action }) },
      true,
    );
  }

  async allowlistHomeAssistantEntity(
    entityId: string,
    allowed: boolean,
  ): Promise<HomeAssistantIntegrationSnapshotView> {
    return this.requestJson<HomeAssistantIntegrationSnapshotView>(
      `/api/integrations/home-assistant/entities/${encodeURIComponent(entityId)}/allowlist`,
      { method: "POST", body: JSON.stringify({ allowed }) },
      true,
    );
  }

  async allowlistHomeAssistantEntitiesBatch(
    entityIds: string[],
    allowed = true,
  ): Promise<HomeAssistantIntegrationSnapshotView> {
    return this.requestJson<HomeAssistantIntegrationSnapshotView>(
      "/api/integrations/home-assistant/entities/allowlist-batch",
      { method: "POST", body: JSON.stringify({ entity_ids: entityIds, allowed }) },
      true,
    );
  }

  async controlHomeAssistantClimate(
    entityId: string,
    payload: HaClimateControlPayload,
  ): Promise<{
    climate: HomeAssistantClimateDeviceView;
    snapshot: HomeAssistantIntegrationSnapshotView;
  }> {
    return this.requestJson(
      `/api/integrations/home-assistant/climate/${encodeURIComponent(entityId)}/control`,
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async controlHomeAssistantLight(
    entityId: string,
    payload: HaLightControlPayload,
  ): Promise<{
    light: HomeAssistantLightDeviceView;
    snapshot: HomeAssistantIntegrationSnapshotView;
  }> {
    return this.requestJson(
      `/api/integrations/home-assistant/lights/${encodeURIComponent(entityId)}/control`,
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async controlHomeAssistantLock(
    entityId: string,
    payload: { action: "lock" | "unlock"; confirm_sensitive: boolean },
  ): Promise<{
    lock: import("./types.ts").HomeAssistantLockDeviceView;
    verification_stage: string;
    snapshot: HomeAssistantIntegrationSnapshotView;
  }> {
    return this.requestJson(
      `/api/integrations/home-assistant/locks/${encodeURIComponent(entityId)}/control`,
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async acknowledgeHomeAssistantSafetyAlert(
    alertKey: string,
    note?: string,
  ): Promise<{
    alert: import("./types.ts").HomeAssistantSafetyAlertView;
    snapshot: HomeAssistantIntegrationSnapshotView;
  }> {
    return this.requestJson(
      `/api/integrations/home-assistant/safety-alerts/${encodeURIComponent(alertKey)}/acknowledge`,
      { method: "POST", body: JSON.stringify({ note: note ?? null }) },
      true,
    );
  }

  async getHomeAssistantAutomations(): Promise<{
    rules: import("./types.ts").HaAutomationRuleView[];
    executions: import("./types.ts").HaAutomationExecutionView[];
    workflow_summary: import("./types.ts").HaWorkflowSummaryView;
  }> {
    return this.requestJson("/api/integrations/home-assistant/automations");
  }

  async saveHomeAssistantAutomation(payload: {
    rule_id?: string | null;
    name: string;
    purpose: string;
    trigger_type: import("./types.ts").HaAutomationTriggerType;
    target_entity_id: string;
    target_room: string;
    action_domain: "climate" | "light" | "switch" | "lock" | "notification";
    action_name: string;
    action_params?: Record<string, unknown>;
    conditions?: Record<string, unknown>;
    enabled?: boolean;
    cooldown_seconds?: number;
  }): Promise<{
    rule: import("./types.ts").HaAutomationRuleView;
    snapshot: HomeAssistantIntegrationSnapshotView;
  }> {
    return this.requestJson(
      "/api/integrations/home-assistant/automations",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async deleteHomeAssistantAutomation(ruleId: string): Promise<{
    deleted: boolean;
    rule_id: string;
    snapshot: HomeAssistantIntegrationSnapshotView;
  }> {
    return this.requestJson(
      `/api/integrations/home-assistant/automations/${encodeURIComponent(ruleId)}`,
      { method: "DELETE" },
      true,
    );
  }

  async runHomeAssistantAutomation(ruleId: string): Promise<{
    execution: import("./types.ts").HaAutomationExecutionView;
    snapshot: HomeAssistantIntegrationSnapshotView;
  }> {
    return this.requestJson(
      `/api/integrations/home-assistant/automations/${encodeURIComponent(ruleId)}/run`,
      { method: "POST", body: JSON.stringify({}) },
      true,
    );
  }

  async triggerHomeAssistantWorkflow(
    triggerType: import("./types.ts").HaAutomationTriggerType,
  ): Promise<{
    trigger_type: string;
    executions: import("./types.ts").HaAutomationExecutionView[];
    summary: import("./types.ts").HaWorkflowSummaryView;
    snapshot: HomeAssistantIntegrationSnapshotView;
  }> {
    return this.requestJson(
      `/api/integrations/home-assistant/workflows/${encodeURIComponent(triggerType)}/run`,
      { method: "POST", body: JSON.stringify({}) },
      true,
    );
  }

  async getIntelligenceHubOverview(): Promise<UnifiedIntelligenceHubOverviewResponse> {
    return this.requestJson<UnifiedIntelligenceHubOverviewResponse>(
      "/api/v1/intelligence-hub/overview",
    );
  }

  async approveIntelligenceCandidate(
    itemId: string,
    convertTo: "CALENDAR" | "TASK" | "CONFIRM_ONLY" = "CALENDAR",
  ): Promise<ExtractedIntelligenceItemView> {
    return this.requestJson<ExtractedIntelligenceItemView>(
      `/api/v1/intelligence-hub/candidates/${encodeURIComponent(itemId)}/approve`,
      { method: "POST", body: JSON.stringify({ convert_to: convertTo }) },
      true,
    );
  }

  async rejectIntelligenceCandidate(itemId: string): Promise<ExtractedIntelligenceItemView> {
    return this.requestJson<ExtractedIntelligenceItemView>(
      `/api/v1/intelligence-hub/candidates/${encodeURIComponent(itemId)}/reject`,
      { method: "POST" },
      true,
    );
  }

  async editIntelligenceItem(
    itemId: string,
    payload: {
      title?: string;
      description?: string;
      event_date_local?: string;
      event_time_local?: string;
      deadline_local?: string;
      priority?: IntelPriority;
      clear_uncertainty?: boolean;
    },
  ): Promise<ExtractedIntelligenceItemView> {
    return this.requestJson<ExtractedIntelligenceItemView>(
      `/api/v1/intelligence-hub/items/${encodeURIComponent(itemId)}`,
      { method: "PATCH", body: JSON.stringify(payload) },
      true,
    );
  }

  async updateHubReminderPreferences(
    payload: Partial<ReminderPreferenceView>,
  ): Promise<ReminderPreferenceView> {
    return this.requestJson<ReminderPreferenceView>(
      "/api/v1/intelligence-hub/reminder-preferences",
      { method: "PUT", body: JSON.stringify(payload) },
      true,
    );
  }

  async evaluateHubReminders(payload?: {
    dispatch_email?: boolean;
    recipient_email?: string;
  }): Promise<{ dispatched_count: number; dispatched: Array<Record<string, unknown>> }> {
    return this.requestJson(
      "/api/v1/intelligence-hub/reminders/evaluate",
      { method: "POST", body: JSON.stringify(payload ?? { dispatch_email: false }) },
      true,
    );
  }

  async getLifePlannerOverview(): Promise<LifePlannerOverviewResponse> {
    return this.requestJson<LifePlannerOverviewResponse>("/api/v1/life-planner/overview");
  }

  async createPlannerTask(payload: CreatePlannerTaskPayload): Promise<HouseholdChore> {
    return this.requestJson<HouseholdChore>(
      "/api/v1/life-planner/tasks",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async updatePlannerTask(
    taskId: string,
    payload: UpdatePlannerTaskPayload,
  ): Promise<HouseholdChore> {
    return this.requestJson<HouseholdChore>(
      `/api/v1/life-planner/tasks/${encodeURIComponent(taskId)}`,
      { method: "PATCH", body: JSON.stringify(payload) },
      true,
    );
  }

  async deletePlannerTask(taskId: string): Promise<{ deleted_task_id: string }> {
    return this.requestJson<{ deleted_task_id: string }>(
      `/api/v1/life-planner/tasks/${encodeURIComponent(taskId)}`,
      { method: "DELETE" },
      true,
    );
  }

  async completePlannerTask(
    taskId: string,
    verificationStatus?: VerificationStatus,
  ): Promise<HouseholdChore> {
    return this.requestJson<HouseholdChore>(
      `/api/v1/life-planner/tasks/${encodeURIComponent(taskId)}/complete`,
      {
        method: "POST",
        body: verificationStatus
          ? JSON.stringify({ verification_status: verificationStatus })
          : undefined,
      },
      true,
    );
  }

  async reopenPlannerTask(taskId: string): Promise<HouseholdChore> {
    return this.requestJson<HouseholdChore>(
      `/api/v1/life-planner/tasks/${encodeURIComponent(taskId)}/reopen`,
      { method: "POST" },
      true,
    );
  }

  async createPlannerDate(payload: CreatePlannerDatePayload): Promise<ImportantDateItem> {
    return this.requestJson<ImportantDateItem>(
      "/api/v1/life-planner/dates",
      { method: "POST", body: JSON.stringify(payload) },
      true,
    );
  }

  async updatePlannerDate(
    dateId: string,
    payload: UpdatePlannerDatePayload,
  ): Promise<ImportantDateItem> {
    return this.requestJson<ImportantDateItem>(
      `/api/v1/life-planner/dates/${encodeURIComponent(dateId)}`,
      { method: "PATCH", body: JSON.stringify(payload) },
      true,
    );
  }

  async deletePlannerDate(dateId: string): Promise<{ deleted_date_id: string }> {
    return this.requestJson<{ deleted_date_id: string }>(
      `/api/v1/life-planner/dates/${encodeURIComponent(dateId)}`,
      { method: "DELETE" },
      true,
    );
  }

  async approvePlannerCandidate(
    itemId: string,
    convertTo: "PLANNER" | "CALENDAR" | "TASK" | "CONFIRM_ONLY" = "PLANNER",
  ): Promise<ExtractedIntelligenceItemView> {
    return this.requestJson<ExtractedIntelligenceItemView>(
      `/api/v1/life-planner/candidates/${encodeURIComponent(itemId)}/approve`,
      { method: "POST", body: JSON.stringify({ convert_to: convertTo }) },
      true,
    );
  }
}
