import type {
  AccountSummary,
  ActiveParentSnapshot,
  AuditLogSummary,
  ChoreRecurrencePattern,
  CompanionChatResponse,
  DashboardSnapshot,
  DoorStateResponse,
  ExperienceArchitectureResponse,
  ExperienceDemoState,
  FamilyMemberRole,
  GatewayStatusResponse,
  GmailStatusResponse,
  GuideResponse,
  HouseholdBriefingResponse,
  HouseholdCleanupResponse,
  HouseholdOverviewResponse,
  NasStatusResponse,
  NasSyncResult,
  OperationsDevicesResponse,
  ParentAuthSession,
  PendingTotpSetup,
  PrivacyOverviewResponse,
  ProposedWeeklyTask,
  ReadinessResponse,
  RecurrencePattern,
  RemoveAccountResponse,
  Role,
  RoutineDefinition,
  SafetyStateResponse,
  SessionHistoryItem,
  SessionStatusResponse,
  TaskWeekday,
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

export interface PageOriginLike {
  protocol?: string;
  hostname?: string;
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
    if (this.configurationError) {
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
      if (!response.ok) {
        let detail = `HTTP ${response.status}`;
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
      return (await response.json()) as ReadinessResponse;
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
    const res = await this.requestJson<ParentAuthSession>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({
        username,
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
    return this.requestJson<GmailStatusResponse>("/api/v1/gmail/status");
  }

  async startGmailOAuth(): Promise<{
    authorization_url: string;
    state: string;
    scope: string;
    expires_in_seconds: number;
  }> {
    return this.requestJson("/api/v1/gmail/oauth/start", { method: "POST" }, true);
  }

  async completeGmailOAuthCallback(
    code: string,
    state: string,
  ): Promise<{ status: string; granted_scope: string | null; token_expires_at_utc: string | null }> {
    return this.requestJson(
      "/api/v1/gmail/oauth/callback",
      { method: "POST", body: JSON.stringify({ code, state }) },
      true,
    );
  }

  async disconnectGmail(
    deleteLocalData = true,
  ): Promise<{ status: string; deleted_tasks: number }> {
    return this.requestJson(
      "/api/v1/gmail/disconnect",
      { method: "POST", body: JSON.stringify({ delete_local_data: deleteLocalData }) },
      true,
    );
  }

  async syncGmailMessages(): Promise<{
    messages_inspected: number;
    relevant_emails: number;
    ignored_emails: number;
    proposed_inserted: number;
    duplicates_skipped: number;
  }> {
    return this.requestJson("/api/v1/gmail/sync", { method: "POST" }, true);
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
}
