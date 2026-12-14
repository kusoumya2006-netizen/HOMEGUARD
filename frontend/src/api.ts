import type {
  AccountSummary,
  ActiveParentSnapshot,
  AuditLogSummary,
  DashboardSnapshot,
  DoorStateResponse,
  ExperienceArchitectureResponse,
  ExperienceDemoState,
  GuideResponse,
  HouseholdCleanupResponse,
  ParentAuthSession,
  PendingTotpSetup,
  PrivacyOverviewResponse,
  ReadinessResponse,
  RemoveAccountResponse,
  Role,
  RoutineDefinition,
  SafetyStateResponse,
  SessionHistoryItem,
  SessionStatusResponse,
  VerificationStatus,
} from "./types.ts";

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export class ApiRequestError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export class HomeguardDemoApiClient {
  private readonly fetchImpl: FetchLike;
  private readonly baseUrl: string;

  constructor(fetchImpl?: FetchLike, baseUrl = "") {
    this.fetchImpl = fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
    this.baseUrl = baseUrl;
  }

  private async requestJson<T>(path: string, init?: RequestInit): Promise<T> {
    const controller =
      typeof AbortController !== "undefined" && !init?.signal ? new AbortController() : null;
    const timeoutId =
      controller !== null
        ? globalThis.setTimeout(() => controller.abort(), 15_000)
        : null;
    try {
      const response = await this.fetchImpl(`${this.baseUrl}${path}`, {
        headers: {
          "Content-Type": "application/json",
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
      if (err instanceof Error && err.name === "AbortError") {
        throw new ApiRequestError(504, "Request timed out waiting for local backend");
      }
      throw err;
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
  private csrfToken: string | null = null;

  constructor(fetchImpl?: FetchLike, baseUrl = "") {
    this.fetchImpl = fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
    this.baseUrl = baseUrl;
  }

  setCsrfToken(token: string | null): void {
    this.csrfToken = token;
  }

  getCsrfToken(): string | null {
    return this.csrfToken;
  }

  private async requestJson<T>(path: string, init?: RequestInit, mutate = false): Promise<T> {
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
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
      if (err instanceof Error && err.name === "AbortError") {
        throw new ApiRequestError(504, "Request timed out waiting for local backend");
      }
      throw err;
    } finally {
      if (timeoutId !== null) {
        globalThis.clearTimeout(timeoutId);
      }
    }
  }

  async fetchReadiness(): Promise<ReadinessResponse> {
    const response = await this.fetchImpl(`${this.baseUrl}/readyz`);
    if (!response.ok && response.status !== 503) {
      throw new ApiRequestError(response.status, `HTTP ${response.status}`);
    }
    return (await response.json()) as ReadinessResponse;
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
}
