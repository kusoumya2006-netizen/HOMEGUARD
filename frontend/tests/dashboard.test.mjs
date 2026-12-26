import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import {
  computeNextPollDelayMs,
  createSingleFlightRunner,
  isSnapshotStale,
} from "../node_modules/.tmp-test-dist/actionGuard.js";
import {
  clearAuthDiagnostics,
  evaluateApiBaseUrl,
  getRecentAuthDiagnostics,
  HomeguardDemoApiClient,
  HomeguardParentApiClient,
  resolveApiBaseUrl,
} from "../node_modules/.tmp-test-dist/api.js";
import { ClockPanel } from "../node_modules/.tmp-test-dist/ClockPanel.js";
import { formatClockParts } from "../node_modules/.tmp-test-dist/formatters.js";
import { buildQrSvgPath, encodeQrMatrix } from "../node_modules/.tmp-test-dist/qrCode.js";
import { DashboardView } from "../node_modules/.tmp-test-dist/DashboardView.js";
import {
  ParentPortalView,
  formatVerificationBadge,
} from "../node_modules/.tmp-test-dist/ParentPortalView.js";
import { PRIMARY_NAV_ITEMS } from "../node_modules/.tmp-test-dist/App.js";
import { HomeView } from "../node_modules/.tmp-test-dist/HomeView.js";
import { RoutineView } from "../node_modules/.tmp-test-dist/RoutineView.js";
import { WeeklyIntelligenceSection } from "../node_modules/.tmp-test-dist/WeeklyIntelligenceSection.js";
import { FamilyView } from "../node_modules/.tmp-test-dist/FamilyView.js";
import { HomeAssistantSection } from "../node_modules/.tmp-test-dist/HomeAssistantSection.js";
import { IntelligenceHubView } from "../node_modules/.tmp-test-dist/IntelligenceHubView.js";
import { LifePlannerView } from "../node_modules/.tmp-test-dist/LifePlannerView.js";
import { OperationsView } from "../node_modules/.tmp-test-dist/OperationsView.js";
import { ResourcesView } from "../node_modules/.tmp-test-dist/ResourcesView.js";
import { CompanionView } from "../node_modules/.tmp-test-dist/CompanionView.js";
import { SafetyView } from "../node_modules/.tmp-test-dist/SafetyView.js";
import { ActivityView } from "../node_modules/.tmp-test-dist/ActivityView.js";
import {
  RemoveMemberConfirmDialog,
  SettingsView,
} from "../node_modules/.tmp-test-dist/SettingsView.js";
import { DiagnosticsView } from "../node_modules/.tmp-test-dist/DiagnosticsView.js";
import { ExperienceCentreView } from "../node_modules/.tmp-test-dist/ExperienceCentreView.js";
import { HomeguardGuideDrawer } from "../node_modules/.tmp-test-dist/HomeguardGuideDrawer.js";
import { DataPrivacyCentre } from "../node_modules/.tmp-test-dist/DataPrivacyCentre.js";
import { SignInView } from "../node_modules/.tmp-test-dist/SignInView.js";
import { SmartHomeView } from "../node_modules/.tmp-test-dist/SmartHomeView.js";
import { ProductExperienceView } from "../node_modules/.tmp-test-dist/ProductExperienceView.js";
import {
  HARDWARE_GUIDES,
  WALKTHROUGH_CHAPTERS,
} from "../node_modules/.tmp-test-dist/productExperienceData.js";

const NOOP_ACTIONS = {
  onSimulateDoorOpen: () => {},
  onResetCooldown: () => {},
  onConfirmChild: () => {},
  onDismissArrival: () => {},
  onCompleteTask: () => {},
  onRequestHelp: () => {},
  onResolveHelp: () => {},
  onEscalateHelp: () => {},
  onTriggerEmergency: () => {},
  onAcknowledgeEmergency: () => {},
  onRefresh: () => {},
};

function makeSnapshot(overrides = {}) {
  return {
    fetchedAtIso: "2026-12-07T04:00:00.000Z",
    door: {
      adapter_id: "simulator-door-1",
      door_id: "front_door",
      door_state: "OPEN",
      health_state: "HEALTHY",
      connected: true,
      last_heartbeat_utc: "2026-12-07T04:00:00Z",
      active_session_cooldown: true,
      latest_door_event: {
        event_id: "evt-1",
        external_event_id: "demo-open-1",
        event_type: "DOOR_OPENED",
        occurred_at_utc: "2026-12-07T04:00:00Z",
        disposition: "EMITTED",
      },
    },
    session: {
      fsm_state: "SESSION_ACTIVE",
      arrival_status: "CHILD_SELF_CONFIRMED",
      identity_verified: false,
      degraded_mode: false,
      degraded_error_code: null,
      session_id: "sess-123",
      current_step_id: "step-demo-2",
      current_step_title: "Wash your hands",
      current_prompt: "Step 2: Please wash your hands.",
      completed_steps: [
        {
          step_id: "step-demo-1",
          verification_status: "CHILD_REPORTED",
          reason: "child_reported_via_simulator",
          completed_at_utc: "2026-12-07T04:01:00Z",
        },
      ],
      total_steps: 3,
      routine_state: "active",
      routine_steps: [
        {
          step_id: "step-demo-1",
          step_order: 1,
          title: "Put your backpack in its place",
          prompt_template: "Step 1: Please put your backpack in its place.",
          status: "completed",
          verification_status: "CHILD_REPORTED",
          completed_at_utc: "2026-12-07T04:01:00Z",
        },
        {
          step_id: "step-demo-2",
          step_order: 2,
          title: "Wash your hands",
          prompt_template: "Step 2: Please wash your hands.",
          status: "active",
          verification_status: null,
          completed_at_utc: null,
        },
        {
          step_id: "step-demo-3",
          step_order: 3,
          title: "Drink some water",
          prompt_template: "Step 3: Please drink some water.",
          status: "pending",
          verification_status: null,
          completed_at_utc: null,
        },
      ],
    },
    safety: {
      fsm_state: "SESSION_ACTIVE",
      help_active: false,
      help_escalated: false,
      degraded_mode: false,
      storage_unavailable: false,
      emergency: {
        active: false,
        fsm_state: "SESSION_ACTIVE",
        preempted_from_state: null,
        session_id: null,
        alarm_silenced: false,
        acknowledged_by: null,
        storage_unavailable: false,
        durable_persisted: false,
        alert_id: null,
        trigger_source: null,
        physical_hold_duration_ms: null,
        response_prompt: null,
      },
      last_prompt: {
        clip_id: "step-demo-2",
        message: "Step 2: Please wash your hands.",
        degraded: false,
        playback_mode: "STATIC_PRECACHED",
      },
      played_prompts: [
        {
          clip_id: "arrival_greeting_v1",
          message: "Hi! Welcome home.",
          degraded: false,
          playback_mode: "STATIC_PRECACHED",
        },
        {
          clip_id: "step-demo-2",
          message: "Step 2: Please wash your hands.",
          degraded: false,
          playback_mode: "STATIC_PRECACHED",
        },
      ],
      supported_emergency_preemption_states: ["IDLE", "SESSION_ACTIVE"],
      unsupported_mvp_states: ["TASK_PROMPTING"],
    },
    ...overrides,
  };
}

test("dashboard renders arrival UNVERIFIED ID, 3 tasks with CHILD_REPORTED, and simulated audio", () => {
  const html = renderToStaticMarkup(
    createElement(DashboardView, {
      snapshot: makeSnapshot(),
      connectionStatus: "connected",
      connectionError: null,
      actionBusy: false,
      actionFeedback: null,
      actionError: null,
      actions: NOOP_ACTIONS,
    }),
  );

  assert.match(html, /API: CONNECTED/);
  assert.match(html, /CHILD_SELF_CONFIRMED \(UNVERIFIED ID\)/);
  assert.match(html, /Put your backpack in its place/);
  assert.match(html, /Wash your hands/);
  assert.match(html, /Drink some water/);
  assert.match(html, /CHILD_REPORTED/);
  assert.match(html, /Self-reported only — NOT sensor verified/);
  assert.match(html, /SIMULATED \(No Speaker Hardware\)/);
  assert.match(html, /DOOR_OPENED/);
});

test("dashboard displays EMERGENCY_ACTIVE warning and keeps emergency active after acknowledgement", () => {
  const snapshot = makeSnapshot();
  snapshot.session.fsm_state = "EMERGENCY_ACTIVE";
  snapshot.session.routine_state = "halted";
  snapshot.safety.fsm_state = "EMERGENCY_ACTIVE";
  snapshot.safety.emergency = {
    active: true,
    fsm_state: "EMERGENCY_ACTIVE",
    preempted_from_state: "SESSION_ACTIVE",
    session_id: "sess-123",
    alarm_silenced: true,
    acknowledged_by: "parent-demo-1",
    storage_unavailable: false,
    durable_persisted: true,
    alert_id: "alert-1",
    trigger_source: "LONG_PRESS_EMERGENCY",
    physical_hold_duration_ms: 3100,
    response_prompt: {
      clip_id: "emergency_active_v1",
      message: "Stop tasks right now.",
      degraded: false,
      playback_mode: "STATIC_PRECACHED",
    },
  };

  const html = renderToStaticMarkup(
    createElement(DashboardView, {
      snapshot,
      connectionStatus: "connected",
      connectionError: null,
      actionBusy: false,
      actionFeedback: null,
      actionError: null,
      actions: NOOP_ACTIONS,
    }),
  );

  assert.match(html, /EMERGENCY_ACTIVE — Immediate Parent Attention Required/);
  assert.match(html, /Alarm Silenced \(RAM Only\) — Emergency Remains Active/);
  assert.doesNotMatch(html, /Clear \(Not Active\)/);
});

test("dashboard renders API disconnection and recovery without crashing", () => {
  const disconnectedHtml = renderToStaticMarkup(
    createElement(DashboardView, {
      snapshot: null,
      connectionStatus: "disconnected",
      connectionError: "fetch failed",
      actionBusy: false,
      actionFeedback: null,
      actionError: null,
      actions: NOOP_ACTIONS,
    }),
  );
  assert.match(disconnectedHtml, /API: DISCONNECTED/);
  assert.match(disconnectedHtml, /Backend Disconnected:/);

  const recoveredHtml = renderToStaticMarkup(
    createElement(DashboardView, {
      snapshot: makeSnapshot(),
      connectionStatus: "connected",
      connectionError: null,
      actionBusy: false,
      actionFeedback: null,
      actionError: null,
      actions: NOOP_ACTIONS,
    }),
  );
  assert.match(recoveredHtml, /API: CONNECTED/);
  assert.doesNotMatch(recoveredHtml, /Backend Disconnected:/);
});

test("simulator API client invokes exact backend dev endpoints", async () => {
  const calls = [];
  const client = new HomeguardDemoApiClient(async (input, init) => {
    calls.push({ url: input, method: init?.method ?? "GET" });
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });

  await client.simulateDoorOpen();
  await client.confirmArrivalChild();
  await client.dismissArrival();
  await client.completeCurrentTask();
  await client.requestHelp();
  await client.resolveHelp();
  await client.escalateHelp();
  await client.triggerEmergency();
  await client.acknowledgeEmergency();

  assert.deepEqual(calls, [
    { url: "/dev/simulator/door/event", method: "POST" },
    { url: "/dev/simulator/arrival/confirm-child", method: "POST" },
    { url: "/dev/simulator/arrival/dismiss", method: "POST" },
    { url: "/dev/simulator/session/complete-task", method: "POST" },
    { url: "/dev/simulator/safety/help", method: "POST" },
    { url: "/dev/simulator/safety/help/resolve", method: "POST" },
    { url: "/dev/simulator/safety/help/escalate", method: "POST" },
    { url: "/dev/simulator/safety/emergency", method: "POST" },
    { url: "/dev/simulator/safety/emergency/acknowledge", method: "POST" },
  ]);
});

test("parent portal renders 5-category badges, storage-fault lock, and 3-gate recovery", () => {
  assert.equal(
    formatVerificationBadge({
      step_id: "s1",
      step_order: 1,
      title: "Hang Backpack",
      verification_mode: "SENSOR_VERIFIED",
      verification_status: "SENSOR_VERIFIED",
      reason: null,
      sensor_id: "hook-1",
      expected_sensor_event: "HOOK_LOADED",
      established_physical_fact: "hook_contact_closed",
      completed_at_utc: null,
    }),
    "SENSOR_VERIFIED: hook_contact_closed",
  );
  assert.equal(
    formatVerificationBadge({
      step_id: "s2",
      step_order: 2,
      title: "Timer Step",
      verification_mode: "DURATION_ELAPSED",
      verification_status: "DURATION_ELAPSED",
      reason: null,
      sensor_id: null,
      expected_sensor_event: null,
      established_physical_fact: null,
      completed_at_utc: null,
    }),
    "Timer Elapsed (Unverified Physical Completion)",
  );

  const html = renderToStaticMarkup(
    createElement(ParentPortalView, {
      authSession: {
        account_id: "acc-1",
        username: "parent",
        role: "ADMIN_PARENT",
        csrf_token: "csrf-abc",
        step_up_valid: true,
        totp_enabled: true,
        caregiver_accounts_enabled: false,
      },
      snapshot: {
        session_id: "sess-99",
        fsm_state: "EMERGENCY_ACTIVE",
        arrival_status: "PARENT_CONFIRMED",
        identity_verified: true,
        degraded_mode: true,
        degraded_error_code: "COMMIT_OUTCOME_UNKNOWN",
        recovery_gate_state: "STORAGE_HEALTHY",
        current_step_id: "s1",
        routine_id: "r1",
        started_at_utc: "2026-12-07T15:00:00Z",
        ended_at_utc: null,
        emergency_active: true,
        preempted_from_state: "TASK_PROMPTING",
        alarm_silenced: false,
        storage_unavailable: true,
        durable_persisted: false,
        alert_id: "alert-9",
        help_active: false,
        help_escalated: false,
        mic_state: "CAPTURE_INACTIVE",
        door_adapter_health: "HEALTHY",
        latest_door_event: null,
        steps: [
          {
            step_id: "s1",
            step_order: 1,
            title: "Hang Coat",
            verification_mode: "SENSOR_VERIFIED",
            verification_status: "SENSOR_VERIFIED",
            reason: "sensor_event:HOOK_LOADED",
            sensor_id: "coat-hook-1",
            expected_sensor_event: "HOOK_LOADED",
            established_physical_fact: "coat_hook_contact_closed",
            completed_at_utc: "2026-12-07T15:02:00Z",
          },
          {
            step_id: "s2",
            step_order: 2,
            title: "Unload Lunchbox Timer",
            verification_mode: "DURATION_ELAPSED",
            verification_status: "DURATION_ELAPSED",
            reason: "duration_elapsed_timer",
            sensor_id: null,
            expected_sensor_event: null,
            established_physical_fact: null,
            completed_at_utc: "2026-12-07T15:04:00Z",
          },
        ],
      },
      routines: [],
      auditLogs: [],
      sseConnected: true,
      sseLastEvent: "EmergencyTriggered #4",
      busy: false,
      feedback: null,
      error: null,
      actions: {
        onLogin: () => {},
        onStepUp: () => {},
        onLogout: () => {},
        onRefresh: () => {},
        onConfirmArrival: () => {},
        onOverrideStep: () => {},
        onPauseSession: () => {},
        onResumeSession: () => {},
        onAckEmergency: () => {},
        onClearEmergency: () => {},
        onExportBackup: () => {},
        onAuthorizeRecovery: () => {},
        onAddStep: () => {},
      },
    }),
  );

  assert.match(html, /STORAGE UNAVAILABLE — EVENTS ARE NOT BEING DURABLY SAVED/);
  assert.match(html, /SENSOR_VERIFIED: coat_hook_contact_closed/);
  assert.match(html, /Timer Elapsed \(Unverified Physical Completion\)/);
  assert.match(html, /Authorize Recovery \(STORAGE_HEALTHY\)/);
  assert.match(html, /disabled=""[^>]*>Clear Emergency/);
});

test("parent API client enforces X-CSRF-Token header on authenticated mutations", async () => {
  const seen = [];
  const client = new HomeguardParentApiClient(async (input, init) => {
    seen.push({
      url: input,
      method: init?.method ?? "GET",
      csrf: init?.headers?.["X-CSRF-Token"] ?? null,
    });
    if (String(input).endsWith("/auth/login")) {
      return new Response(
        JSON.stringify({
          account_id: "acc-1",
          username: "parent",
          role: "ADMIN_PARENT",
          csrf_token: "csrf-xyz",
          step_up_valid: true,
          totp_enabled: false,
          caregiver_accounts_enabled: false,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });

  await client.login("parent", "secretpass99");
  await client.confirmArrival("sess-1");
  await client.authorizeRecovery();

  assert.deepEqual(seen, [
    { url: "/api/v1/auth/login", method: "POST", csrf: null },
    { url: "/api/v1/sessions/sess-1/confirm-arrival", method: "POST", csrf: "csrf-xyz" },
    { url: "/api/v1/recovery/authorize", method: "POST", csrf: "csrf-xyz" },
  ]);
});

test("redesigned Home, Routine, Safety, Activity, Settings, and Diagnostics views render accurately", () => {
  const parentSnapshot = {
    session_id: "sess-home-1",
    fsm_state: "SESSION_ACTIVE",
    arrival_status: "CHILD_SELF_CONFIRMED",
    identity_verified: false,
    degraded_mode: false,
    degraded_error_code: null,
    recovery_gate_state: "NORMAL_OPERATION",
    current_step_id: "step-2",
    routine_id: "routine-demo-arrival",
    started_at_utc: "2026-12-08T08:00:00Z",
    ended_at_utc: null,
    emergency_active: false,
    preempted_from_state: null,
    alarm_silenced: false,
    storage_unavailable: false,
    durable_persisted: false,
    alert_id: null,
    help_active: false,
    help_escalated: false,
    mic_state: "CAPTURE_INACTIVE",
    door_adapter_health: "HEALTHY",
    latest_door_event: {
      event_id: "evt-door-1",
      event_type: "DOOR_OPENED",
      disposition: "EMITTED",
      occurred_at_utc: "2026-12-08T08:00:00Z",
    },
    steps: [
      {
        step_id: "step-1",
        step_order: 1,
        title: "Put your backpack in its place",
        verification_mode: "SENSOR_VERIFIED",
        verification_status: "CHILD_REPORTED",
        reason: "child_reported",
        sensor_id: "hook-1",
        expected_sensor_event: "HOOK_LOADED",
        established_physical_fact: "backpack_on_hook",
        completed_at_utc: "2026-12-08T08:02:00Z",
      },
      {
        step_id: "step-2",
        step_order: 2,
        title: "Wash your hands",
        verification_mode: "PARENT_VERIFIED",
        verification_status: null,
        reason: null,
        sensor_id: null,
        expected_sensor_event: null,
        established_physical_fact: null,
        completed_at_utc: null,
      },
      {
        step_id: "step-3",
        step_order: 3,
        title: "Drink some water",
        verification_mode: "DURATION_ELAPSED",
        verification_status: "DURATION_ELAPSED",
        reason: "duration_elapsed_timer",
        sensor_id: null,
        expected_sensor_event: null,
        established_physical_fact: null,
        completed_at_utc: "2026-12-08T08:04:00Z",
      },
    ],
  };

  const routines = [
    {
      id: "routine-demo-arrival",
      child_id: "child-demo-1",
      name: "After-School Routine",
      window_start_local: "14:00",
      window_end_local: "19:00",
      cutoff_local: "20:30",
      active: true,
      steps: parentSnapshot.steps.map((s) => ({
        id: s.step_id,
        step_order: s.step_order,
        title: s.title,
        prompt_template: `Please ${s.title.toLowerCase()}.`,
        verification_mode: s.verification_mode,
        is_blocking: false,
        reminder_interval_sec: 180,
        max_reminders: 3,
        sensor_id: s.sensor_id,
        expected_sensor_event: s.expected_sensor_event,
        established_physical_fact: s.established_physical_fact,
      })),
    },
  ];

  const adminSession = {
    account_id: "acc-1",
    username: "parent",
    role: "ADMIN_PARENT",
    csrf_token: "csrf-1",
    step_up_valid: true,
    totp_enabled: false,
    caregiver_accounts_enabled: false,
  };

  const homeHtml = renderToStaticMarkup(
    createElement(HomeView, {
      snapshot: parentSnapshot,
      routines,
      door: makeSnapshot().door,
      readiness: null,
      busy: false,
      onConfirmArrival: () => {},
      onAckEmergency: () => {},
      onNavigate: () => {},
    }),
  );
  assert.match(homeHtml, /Child check-in received — identity not verified/);
  assert.match(homeHtml, /Confirm arrival as parent/);
  assert.match(homeHtml, /2 of 3 steps completed/);
  assert.match(homeHtml, /Self-reported by child — physical completion is not verified by a sensor/);
  assert.match(homeHtml, /Timer elapsed \(unverified physical completion\)/);
  assert.match(homeHtml, /0s disk retention/);

  const routineHtml = renderToStaticMarkup(
    createElement(RoutineView, {
      role: "ADMIN_PARENT",
      snapshot: parentSnapshot,
      routines,
      busy: false,
      onPauseSession: () => {},
      onResumeSession: () => {},
      onOverrideStep: () => {},
      onSaveStep: () => {},
    }),
  );
  assert.match(routineHtml, /Verify as parent/);
  assert.match(routineHtml, /Pause monitoring/);
  assert.match(routineHtml, /Mapped sensor:/);

  const emergencySnapshot = {
    ...parentSnapshot,
    fsm_state: "EMERGENCY_ACTIVE",
    emergency_active: true,
    alarm_silenced: false,
    storage_unavailable: true,
    alert_id: "alert-99",
  };
  const safetyHtml = renderToStaticMarkup(
    createElement(SafetyView, {
      authSession: adminSession,
      snapshot: emergencySnapshot,
      busy: false,
      onAckEmergency: () => {},
      onClearEmergency: () => {},
      onAuthorizeRecovery: () => {},
      onStepUp: () => {},
    }),
  );
  assert.match(safetyHtml, /Emergency alert active — parent action required/);
  assert.match(safetyHtml, /Emergency clearance is blocked until encrypted storage recovers/);
  assert.match(safetyHtml, /disabled=""[^>]*>Clear emergency/);

  const activityHtml = renderToStaticMarkup(
    createElement(ActivityView, {
      authSession: adminSession,
      auditLogs: [
        {
          event_id: "evt-900",
          timestamp_utc: "2026-12-08T08:20:34Z",
          actor_id: "parent",
          actor_role: "ADMIN_PARENT",
          source_ip: "127.0.0.1",
          action: "STEP_PARENT_OVERRIDE",
          target_id: "step-2",
          outcome: "OK",
        },
      ],
      liveEvents: [],
      busy: false,
      onRefresh: () => {},
      onStepUp: () => {},
    }),
  );
  assert.match(activityHtml, /Parent updated routine step verification/);
  assert.match(activityHtml, /Original audit record details/);

  const settingsHtml = renderToStaticMarkup(
    createElement(SettingsView, {
      authSession: adminSession,
      snapshot: parentSnapshot,
      readiness: null,
      accounts: [
        {
          account_id: "acc-1",
          username: "parent",
          role: "ADMIN_PARENT",
          active: true,
          totp_enabled: false,
          created_at_utc: "2026-12-07T11:31:41Z",
        },
      ],
      provisionedUri: null,
      lastBackupResult: null,
      busy: false,
      onStepUp: () => {},
      onExportBackup: () => {},
      onAuthorizeRecovery: () => {},
      onSetupTotp: () => {},
      onCreateAccount: () => {},
      onLogout: () => {},
    }),
  );
  assert.match(settingsHtml, /30 minutes of inactivity/);
  assert.match(settingsHtml, /Export encrypted backup/);
  assert.match(settingsHtml, /Zero-Transcript default/);

  const diagHtml = renderToStaticMarkup(
    createElement(DiagnosticsView, {
      devSnapshot: makeSnapshot(),
      parentSnapshot,
      readiness: null,
      connectionStatus: "connected",
      sseConnected: true,
      sseLastEvent: "ArrivalStateChanged #3",
      busy: false,
      actions: NOOP_ACTIONS,
    }),
  );
  assert.match(diagHtml, /Development Diagnostics — Simulator Only/);
  assert.match(diagHtml, /Simulate Door Opening/);
  assert.match(diagHtml, /LOCAL_APPLIANCE/);

  const signInApplianceHtml = renderToStaticMarkup(
    createElement(SignInView, {
      busy: false,
      error: null,
      devAvailable: false,
      onLogin: () => {},
    }),
  );
  assert.doesNotMatch(signInApplianceHtml, /Development Diagnostics/);
});

test("single-flight runner blocks duplicate concurrent triggers and allows sequential calls", async () => {
  const runner = createSingleFlightRunner();
  let calls = 0;
  let releaseFirst;
  const firstGate = new Promise((resolve) => {
    releaseFirst = resolve;
  });

  const p1 = runner.run(async () => {
    calls += 1;
    await firstGate;
    return "first";
  });
  const p2 = runner.run(async () => {
    calls += 1;
    return "second";
  });

  assert.equal(runner.isRunning(), true);
  assert.deepEqual(await p2, { executed: false });
  assert.equal(calls, 1);

  releaseFirst();
  assert.deepEqual(await p1, { executed: true, value: "first" });
  assert.equal(runner.isRunning(), false);

  const p3 = await runner.run(async () => {
    calls += 1;
    return "third";
  });
  assert.deepEqual(p3, { executed: true, value: "third" });
  assert.equal(calls, 2);
});

test("stale snapshot detector, unique door event IDs, and timeout normalization", async () => {
  assert.equal(isSnapshotStale("disconnected", true), true);
  assert.equal(isSnapshotStale("disconnected", false), false);
  assert.equal(isSnapshotStale("connected", true), false);

  assert.equal(
    computeNextPollDelayMs({
      configError: true,
      authenticated: false,
      sseConnected: false,
      consecutiveFailures: 0,
      viewingDiagnostics: false,
    }),
    null,
  );
  assert.equal(
    computeNextPollDelayMs({
      configError: false,
      authenticated: false,
      sseConnected: false,
      consecutiveFailures: 0,
      viewingDiagnostics: false,
    }),
    15000,
  );
  assert.equal(
    computeNextPollDelayMs({
      configError: false,
      authenticated: false,
      sseConnected: false,
      consecutiveFailures: 0,
      viewingDiagnostics: true,
    }),
    4000,
  );
  assert.equal(
    computeNextPollDelayMs({
      configError: false,
      authenticated: true,
      sseConnected: false,
      consecutiveFailures: 0,
      viewingDiagnostics: false,
    }),
    4000,
  );
  assert.equal(
    computeNextPollDelayMs({
      configError: false,
      authenticated: true,
      sseConnected: true,
      consecutiveFailures: 0,
      viewingDiagnostics: false,
    }),
    12000,
  );
  assert.deepEqual(
    [1, 2, 3, 4, 5, 6].map((consecutiveFailures) =>
      computeNextPollDelayMs({
        configError: false,
        authenticated: false,
        sseConnected: false,
        consecutiveFailures,
        viewingDiagnostics: false,
      }),
    ),
    [3000, 6000, 12000, 24000, 30000, 30000],
  );

  const externalIds = [];
  const demo = new HomeguardDemoApiClient(async (_input, init) => {
    const parsed = JSON.parse(String(init?.body ?? "{}"));
    externalIds.push(parsed.external_event_id);
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });

  await Promise.all([demo.simulateDoorOpen(), demo.simulateDoorOpen()]);
  assert.equal(externalIds.length, 2);
  assert.notEqual(externalIds[0], externalIds[1]);

  const parent = new HomeguardParentApiClient(async () => {
    const err = new Error("aborted");
    err.name = "AbortError";
    throw err;
  });
  await assert.rejects(() => parent.getActiveSession(), /Request timed out waiting for local backend/);
});

test("ClockPanel and formatClockParts dynamically format local time, full date, and timezone", () => {
  const sampleDate = new Date();
  const parts = formatClockParts(sampleDate);
  assert.match(parts.timeMain, /^\d{1,2}:\d{2}$/);
  assert.match(parts.seconds, /^\d{2}$/);
  assert.ok(parts.dayPeriod.length > 0);
  assert.ok(parts.dateLabel.includes(String(sampleDate.getFullYear())));
  assert.match(parts.timezoneLabel, /^Local time · .+/);

  const clockHtml = renderToStaticMarkup(createElement(ClockPanel, { initialNow: sampleDate }));
  assert.match(clockHtml, /class="hg-clock-panel"/);
  assert.match(clockHtml, /class="hg-clock-main"/);
  assert.match(clockHtml, /class="hg-clock-seconds"/);
  assert.match(clockHtml, /class="hg-clock-period"/);
  assert.match(clockHtml, /class="hg-clock-date"/);
  assert.match(clockHtml, /Local time · /);
});

test("HomeView, SafetyView, and RoutineView mark stale offline data instead of live clear status", () => {
  const staleSnapshot = {
    session_id: "sess-1",
    fsm_state: "SESSION_ACTIVE",
    arrival_status: "PARENT_CONFIRMED",
    identity_verified: true,
    degraded_mode: false,
    degraded_error_code: null,
    recovery_gate_state: "NORMAL_OPERATION",
    current_step_id: "step-1",
    routine_id: "routine-demo-arrival",
    started_at_utc: "2026-12-08T08:00:00Z",
    ended_at_utc: null,
    emergency_active: false,
    preempted_from_state: null,
    alarm_silenced: false,
    storage_unavailable: false,
    durable_persisted: false,
    alert_id: null,
    help_active: false,
    help_escalated: false,
    mic_state: "CAPTURE_INACTIVE",
    door_adapter_health: "HEALTHY",
    latest_door_event: null,
    steps: [],
  };
  const routines = [
    {
      id: "routine-demo-arrival",
      child_id: "child-demo-1",
      name: "After-School Routine",
      window_start_local: "14:00",
      window_end_local: "19:00",
      cutoff_local: "20:30",
      active: true,
      steps: [],
    },
  ];
  const adminSession = {
    account_id: "acc-1",
    username: "parent",
    role: "ADMIN_PARENT",
    csrf_token: "csrf-1",
    step_up_valid: true,
    totp_enabled: false,
    caregiver_accounts_enabled: false,
  };

  const staleHome = renderToStaticMarkup(
    createElement(HomeView, {
      snapshot: staleSnapshot,
      routines,
      door: null,
      readiness: null,
      busy: true,
      stale: true,
      onConfirmArrival: () => {},
      onAckEmergency: () => {},
      onNavigate: () => {},
    }),
  );
  assert.doesNotMatch(staleHome, /All safety checks clear/);
  assert.match(staleHome, /Last known status \(offline\)/);
  assert.match(staleHome, /Live status unverified/);

  const staleSafety = renderToStaticMarkup(
    createElement(SafetyView, {
      authSession: adminSession,
      snapshot: staleSnapshot,
      busy: true,
      stale: true,
      onAckEmergency: () => {},
      onClearEmergency: () => {},
      onAuthorizeRecovery: () => {},
      onStepUp: () => {},
    }),
  );
  assert.match(staleSafety, /Cached \(offline\)/);

  const staleRoutine = renderToStaticMarkup(
    createElement(RoutineView, {
      role: "ADMIN_PARENT",
      snapshot: staleSnapshot,
      routines,
      busy: true,
      stale: true,
      onPauseSession: () => {},
      onResumeSession: () => {},
      onOverrideStep: () => {},
      onSaveStep: () => {},
    }),
  );
  assert.match(staleRoutine, /Showing cached routine snapshot while reconnecting/);
});

test("QR encoder and SettingsView render pending 2-phase TOTP setup and replacement confirm", () => {
  const sampleUri =
    "otpauth://totp/HOMEGUARD%20AI%3Aparent?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=HOMEGUARD%20AI&digits=6&period=30";
  const matrix = encodeQrMatrix(sampleUri);
  assert.ok(matrix.size >= 29 && matrix.size % 2 === 1);
  // Top-left 7x7 finder corner border checks
  assert.equal(matrix.modules[0][0], true);
  assert.equal(matrix.modules[0][6], true);
  assert.equal(matrix.modules[6][0], true);
  assert.equal(matrix.modules[1][1], false);
  const path = buildQrSvgPath(matrix);
  assert.ok(path.length > 100);

  const pendingSettingsHtml = renderToStaticMarkup(
    createElement(SettingsView, {
      authSession: {
        account_id: "acc-1",
        username: "parent",
        role: "ADMIN_PARENT",
        csrf_token: "csrf-1",
        step_up_valid: true,
        totp_enabled: false,
        caregiver_accounts_enabled: false,
      },
      snapshot: null,
      readiness: null,
      accounts: [],
      provisionedUri: null,
      pendingTotp: {
        pending_id: "pend-12345678",
        totp_provisioning_uri: sampleUri,
        manual_secret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
        totp_enabled: false,
        replacing_active: false,
        expires_in_seconds: 600,
      },
      lastBackupResult: null,
      busy: false,
      onStepUp: () => {},
      onExportBackup: () => {},
      onAuthorizeRecovery: () => {},
      onSetupTotp: () => {},
      onConfirmTotp: () => {},
      onCancelTotp: () => {},
      onCreateAccount: () => {},
      onLogout: () => {},
    }),
  );
  assert.match(pendingSettingsHtml, /Enrollment pending/);
  assert.match(pendingSettingsHtml, /Authenticator setup QR code/);
  assert.match(pendingSettingsHtml, /Reveal key/);
  assert.match(pendingSettingsHtml, /Verify &amp; activate TOTP/);
  assert.doesNotMatch(pendingSettingsHtml, /JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP/);

  const replaceSettingsHtml = renderToStaticMarkup(
    createElement(SettingsView, {
      authSession: {
        account_id: "acc-1",
        username: "parent",
        role: "ADMIN_PARENT",
        csrf_token: "csrf-1",
        step_up_valid: true,
        totp_enabled: true,
        caregiver_accounts_enabled: false,
      },
      snapshot: null,
      readiness: null,
      accounts: [],
      provisionedUri: null,
      pendingTotp: {
        pending_id: "pend-rot-1234",
        totp_provisioning_uri: sampleUri,
        manual_secret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
        totp_enabled: true,
        replacing_active: true,
        expires_in_seconds: 600,
      },
      lastBackupResult: null,
      busy: false,
      onStepUp: () => {},
      onExportBackup: () => {},
      onAuthorizeRecovery: () => {},
      onSetupTotp: () => {},
      onConfirmTotp: () => {},
      onCancelTotp: () => {},
      onCreateAccount: () => {},
      onLogout: () => {},
    }),
  );
  assert.match(replaceSettingsHtml, /I confirm replacing my active authenticator key/);
});

test("setupOwnTotp rejects legacy single-step responses and Settings shows step-up unlock notice", async () => {
  const legacyClient = new HomeguardParentApiClient(async () => {
    return new Response(
      JSON.stringify({
        account_id: "acc-1",
        username: "parent",
        role: "ADMIN_PARENT",
        active: true,
        totp_enabled: true,
        created_at_utc: "2026-12-08T00:00:00Z",
        totp_provisioning_uri: "otpauth://totp/HOMEGUARD%20AI%3Aparent?secret=ABC",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  });
  await assert.rejects(
    () => legacyClient.setupOwnTotp(),
    /Two-phase TOTP setup requires restarting the local HOMEGUARD backend server/,
  );

  const expiredStepUpSettings = renderToStaticMarkup(
    createElement(SettingsView, {
      authSession: {
        account_id: "acc-1",
        username: "parent",
        role: "ADMIN_PARENT",
        csrf_token: "csrf-1",
        step_up_valid: false,
        totp_enabled: false,
        caregiver_accounts_enabled: false,
      },
      snapshot: null,
      readiness: null,
      accounts: [],
      provisionedUri: null,
      pendingTotp: null,
      lastBackupResult: null,
      busy: false,
      onStepUp: () => {},
      onExportBackup: () => {},
      onAuthorizeRecovery: () => {},
      onSetupTotp: () => {},
      onCreateAccount: () => {},
      onLogout: () => {},
    }),
  );
  assert.match(
    expiredStepUpSettings,
    /Confirm your password under Session Security to enable, rotate, or disable two-factor authentication/,
  );
  assert.doesNotMatch(
    expiredStepUpSettings,
    /disabled=""[^>]*>Enable two-factor authentication/,
  );

  // Two-phase response omitting separate manual_secret extracts secret from provisioning URI
  const compatClient = new HomeguardParentApiClient(async () => {
    return new Response(
      JSON.stringify({
        pending_id: "pend-compat-1",
        totp_provisioning_uri: "otpauth://totp/HOMEGUARD%20AI%3Aparent?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
        totp_enabled: false,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  });
  const compatPending = await compatClient.setupOwnTotp();
  assert.equal(compatPending.manual_secret, "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP");
});

test("SignInView hides TOTP until challenged and SettingsView renders full TOTP lifecycle statuses", async () => {
  const initialLoginHtml = renderToStaticMarkup(
    createElement(SignInView, {
      busy: false,
      error: null,
      devAvailable: false,
      totpRequired: false,
      onLogin: () => {},
    }),
  );
  assert.doesNotMatch(initialLoginHtml, /Authenticator Code/);
  assert.match(initialLoginHtml, /Sign in to Homeguard/);

  const challengedLoginHtml = renderToStaticMarkup(
    createElement(SignInView, {
      busy: false,
      error: "Enter the 6-digit authenticator code for this account.",
      devAvailable: false,
      totpRequired: true,
      onLogin: () => {},
      onResetTotpChallenge: () => {},
    }),
  );
  assert.match(challengedLoginHtml, /Authenticator Code/);
  assert.match(challengedLoginHtml, /Verify &amp; sign in/);
  assert.match(challengedLoginHtml, /Use a different account/);

  const requiredSettingsHtml = renderToStaticMarkup(
    createElement(SettingsView, {
      authSession: {
        account_id: "cg-1",
        username: "nanny-mfa",
        role: "CAREGIVER",
        csrf_token: "csrf-2",
        step_up_valid: true,
        totp_enabled: false,
        totp_required: true,
        totp_enrollment_pending: true,
        totp_status: "ENROLLMENT_REQUIRED",
        caregiver_accounts_enabled: true,
      },
      snapshot: null,
      readiness: null,
      accounts: [],
      pendingTotp: null,
      lastBackupResult: null,
      busy: false,
      onStepUp: () => {},
      onExportBackup: () => {},
      onAuthorizeRecovery: () => {},
      onSetupTotp: () => {},
      onCreateAccount: () => {},
      onLogout: () => {},
    }),
  );
  assert.match(requiredSettingsHtml, /Two-factor enrollment required/);
  assert.match(requiredSettingsHtml, /Enrollment required/);
  assert.match(requiredSettingsHtml, /Enable two-factor authentication/);

  const enabledAdminHtml = renderToStaticMarkup(
    createElement(SettingsView, {
      authSession: {
        account_id: "acc-1",
        username: "parent",
        role: "ADMIN_PARENT",
        csrf_token: "csrf-1",
        step_up_valid: true,
        totp_enabled: true,
        totp_required: false,
        totp_enrollment_pending: false,
        totp_status: "TOTP_ENABLED",
        caregiver_accounts_enabled: true,
      },
      snapshot: null,
      readiness: null,
      accounts: [
        {
          account_id: "cg-1",
          username: "nanny-mfa",
          role: "CAREGIVER",
          active: true,
          totp_enabled: false,
          totp_required: true,
          totp_status: "ENROLLMENT_REQUIRED",
          created_at_utc: "2026-12-08T00:00:00Z",
        },
      ],
      pendingTotp: null,
      lastBackupResult: null,
      busy: false,
      onStepUp: () => {},
      onExportBackup: () => {},
      onAuthorizeRecovery: () => {},
      onSetupTotp: () => {},
      onDisableTotp: () => {},
      onCreateAccount: () => {},
      onLogout: () => {},
    }),
  );
  assert.match(enabledAdminHtml, /TOTP enabled/);
  assert.match(enabledAdminHtml, /Disable two-factor \(TOTP\)/);
  assert.match(enabledAdminHtml, /Enrollment required/);

  // API client dispatches TOTP endpoints cleanly with CSRF token
  const requests = [];
  const client = new HomeguardParentApiClient(async (input, init) => {
    requests.push({
      url: input,
      method: init?.method,
      csrf: init?.headers?.["X-CSRF-Token"],
      body: init?.body ? JSON.parse(String(init.body)) : null,
    });
    if (String(input).endsWith("/totp/setup")) {
      return new Response(
        JSON.stringify({
          pending_id: "pend-abc12345",
          totp_provisioning_uri: "otpauth://totp/HOMEGUARD%20AI%3Aparent?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP&issuer=HOMEGUARD%20AI&digits=6&period=30",
          manual_secret: "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP",
          totp_enabled: false,
          replacing_active: false,
          expires_in_seconds: 600,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response(JSON.stringify({ ok: true, cancelled: true, totp_enabled: false }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  client.setCsrfToken("csrf-tok");
  const pending = await client.setupOwnTotp();
  assert.equal(pending.pending_id, "pend-abc12345");
  await client.confirmOwnTotp("pend-abc12345", "123456", false);
  await client.cancelOwnTotp();
  await client.disableOwnTotp("Passw0rd!", "123456");
  assert.deepEqual(
    requests.map((r) => ({ url: r.url, csrf: r.csrf })),
    [
      { url: "/api/v1/auth/totp/setup", csrf: "csrf-tok" },
      { url: "/api/v1/auth/totp/confirm", csrf: "csrf-tok" },
      { url: "/api/v1/auth/totp/cancel", csrf: "csrf-tok" },
      { url: "/api/v1/auth/totp/disable", csrf: "csrf-tok" },
    ],
  );
});

test("SettingsView shows Remove only on caregivers, renders removal dialog, and dispatches DELETE", async () => {
  const settingsHtml = renderToStaticMarkup(
    createElement(SettingsView, {
      authSession: {
        account_id: "admin-1",
        username: "parent",
        role: "ADMIN_PARENT",
        csrf_token: "csrf-1",
        step_up_valid: true,
        totp_enabled: false,
        totp_required: false,
        totp_enrollment_pending: false,
        totp_status: "NOT_ENROLLED",
        caregiver_accounts_enabled: true,
      },
      snapshot: null,
      readiness: null,
      accounts: [
        {
          account_id: "admin-1",
          username: "parent",
          role: "ADMIN_PARENT",
          active: true,
          totp_enabled: false,
          totp_required: false,
          totp_status: "NOT_ENROLLED",
          created_at_utc: "2026-12-08T00:00:00Z",
        },
        {
          account_id: "cg-1",
          username: "nanny-alice",
          role: "CAREGIVER",
          active: true,
          totp_enabled: true,
          totp_required: true,
          totp_status: "TOTP_ENABLED",
          created_at_utc: "2026-12-08T01:00:00Z",
        },
        {
          account_id: "cg-removed",
          username: "former-nanny",
          role: "CAREGIVER",
          active: false,
          totp_enabled: false,
          totp_required: false,
          totp_status: "NOT_ENROLLED",
          created_at_utc: "2026-12-08T00:30:00Z",
        },
      ],
      pendingTotp: null,
      lastBackupResult: null,
      busy: false,
      onStepUp: () => {},
      onExportBackup: () => {},
      onAuthorizeRecovery: () => {},
      onSetupTotp: () => {},
      onCreateAccount: () => {},
      onRemoveAccount: () => {},
      onLogout: () => {},
    }),
  );

  assert.match(settingsHtml, /aria-label="Remove nanny-alice"/);
  assert.doesNotMatch(settingsHtml, /aria-label="Remove parent"/);
  assert.doesNotMatch(settingsHtml, /former-nanny/);

  const dialogBusyHtml = renderToStaticMarkup(
    createElement(RemoveMemberConfirmDialog, {
      member: {
        account_id: "cg-1",
        username: "nanny-alice",
        role: "CAREGIVER",
        active: true,
        totp_enabled: true,
        totp_required: true,
        totp_status: "TOTP_ENABLED",
        created_at_utc: "2026-12-08T01:00:00Z",
      },
      busy: true,
      onCancel: () => {},
      onConfirm: () => {},
    }),
  );
  assert.match(dialogBusyHtml, /Removing\.\.\./);

  const dialogHtml = renderToStaticMarkup(
    createElement(RemoveMemberConfirmDialog, {
      member: {
        account_id: "cg-1",
        username: "nanny-alice",
        role: "CAREGIVER",
        active: true,
        totp_enabled: true,
        totp_required: true,
        totp_status: "TOTP_ENABLED",
        created_at_utc: "2026-12-08T01:00:00Z",
      },
      busy: false,
      onCancel: () => {},
      onConfirm: () => {},
    }),
  );
  assert.match(dialogHtml, /role="dialog"/);
  assert.match(dialogHtml, /Remove nanny-alice\?/);
  assert.match(dialogHtml, /revoked immediately/i);
  assert.match(dialogHtml, /Confirm removal/);

  const calls = [];
  const api = new HomeguardParentApiClient(async (input, init) => {
    calls.push({
      url: input,
      method: init?.method,
      csrf: init?.headers?.["X-CSRF-Token"],
    });
    return new Response(
      JSON.stringify({
        account_id: "cg-1",
        username: "nanny-alice",
        role: "CAREGIVER",
        active: false,
        revoked_sessions: 1,
        already_removed: false,
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  });
  api.setCsrfToken("csrf-admin");
  const removed = await api.removeAccount("cg-1");
  assert.equal(removed.active, false);
  assert.deepEqual(calls, [
    {
      url: "/api/v1/auth/accounts/cg-1",
      method: "DELETE",
      csrf: "csrf-admin",
    },
  ]);
});

test("Voice-only task completion API client, diagnostics simulator UI, and parent provenance distinction", async () => {
  const requests = [];
  const demoApi = new HomeguardDemoApiClient(async (input, init) => {
    requests.push({
      url: input,
      method: init?.method ?? "GET",
      body: init?.body ? JSON.parse(String(init.body)) : null,
    });
    if (String(input).startsWith("/dev/simulator/voice/prompt")) {
      return new Response(
        JSON.stringify({
          session_id: "sess-voice-1",
          fsm_state: "ROUTINE_STEP_ACTIVE",
          step_id: "step-2",
          step_title: "Wash your hands",
          question_prompt: "Have you washed your hands?",
          playback_degraded: false,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response(
      JSON.stringify({
        status: "recorded_child_reported",
        spoken_response: "Okay! Let's move to the next task. Have you washed your lunchbox?",
        verification_status: "CHILD_REPORTED",
        step_id: "step-2",
        next_question_prompt: "Have you washed your lunchbox?",
      }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  });

  const prompt = await demoApi.getVoicePrompt("sess-voice-1");
  assert.equal(prompt.question_prompt, "Have you washed your hands?");
  assert.equal(prompt.step_id, "step-2");

  const turn = await demoApi.simulateVoiceTurn({
    utterance: "Yes, I have.",
    session_id: "sess-voice-1",
  });
  assert.equal(turn.verification_status, "CHILD_REPORTED");
  assert.match(turn.next_question_prompt ?? "", /washed your lunchbox/i);
  assert.equal(requests[0].url, "/dev/simulator/voice/prompt?session_id=sess-voice-1");
  assert.equal(requests[1].url, "/dev/simulator/voice/turn");
  assert.equal(requests[1].method, "POST");
  assert.deepEqual(requests[1].body, {
    utterance: "Yes, I have.",
    session_id: "sess-voice-1",
  });

  const diagHtml = renderToStaticMarkup(
    createElement(DiagnosticsView, {
      devSnapshot: makeSnapshot(),
      parentSnapshot: null,
      readiness: null,
      actions: {
        ...NOOP_ACTIONS,
        onSimulateVoiceTurn: () => {},
      },
      busy: false,
      connectionStatus: "connected",
      sseConnected: true,
      sseLastEvent: null,
    }),
  );
  assert.match(diagHtml, /Voice-Only Child Turn \(RAM Speech Pipeline Simulator\)/);
  assert.match(diagHtml, /Send Voice Response/);
  assert.match(diagHtml, /Simulate Silence/);

  const fiveSteps = [
    {
      step_id: "step-1",
      step_order: 1,
      title: "Put your backpack in its place",
      verification_mode: "CHILD_REPORTED",
      verification_status: "CHILD_REPORTED",
      reason: "child_reported_via_voice",
      sensor_id: null,
      expected_sensor_event: null,
      established_physical_fact: null,
      completed_at_utc: "2026-12-07T04:01:00Z",
    },
    {
      step_id: "step-2",
      step_order: 2,
      title: "Wash your hands",
      verification_mode: "PARENT_VERIFIED",
      verification_status: "PARENT_VERIFIED",
      reason: "parent_verified_override",
      sensor_id: null,
      expected_sensor_event: null,
      established_physical_fact: null,
      completed_at_utc: "2026-12-07T04:02:00Z",
    },
    {
      step_id: "step-3",
      step_order: 3,
      title: "Wash your lunchbox",
      verification_mode: "CHILD_REPORTED",
      verification_status: null,
      reason: null,
      sensor_id: null,
      expected_sensor_event: null,
      established_physical_fact: null,
      completed_at_utc: null,
    },
    {
      step_id: "step-4",
      step_order: 4,
      title: "Take a bath",
      verification_mode: "CHILD_REPORTED",
      verification_status: null,
      reason: null,
      sensor_id: null,
      expected_sensor_event: null,
      established_physical_fact: null,
      completed_at_utc: null,
    },
    {
      step_id: "step-5",
      step_order: 5,
      title: "Drink some water",
      verification_mode: "CHILD_REPORTED",
      verification_status: null,
      reason: null,
      sensor_id: null,
      expected_sensor_event: null,
      established_physical_fact: null,
      completed_at_utc: null,
    },
  ];
  const fiveStepParentSnapshot = {
    session_id: "sess-voice-5",
    fsm_state: "SESSION_ACTIVE",
    arrival_status: "CHILD_SELF_CONFIRMED",
    identity_verified: false,
    door_state: "CLOSED",
    door_health_state: "HEALTHY",
    degraded_mode: false,
    degraded_error_code: null,
    storage_unavailable: false,
    emergency_active: false,
    alarm_silenced: false,
    alert_id: null,
    recovery_gate_state: "CLEAR",
    mic_state: "STANDBY_WAKEWORD",
    current_step_id: "step-3",
    current_step_title: "Wash your lunchbox",
    current_prompt: "Have you washed your lunchbox?",
    steps: fiveSteps,
  };
  const fiveStepRoutines = [
    {
      id: "routine-demo-arrival",
      child_id: "child-demo-1",
      name: "After-School Routine",
      window_start_local: "14:00",
      window_end_local: "19:00",
      cutoff_local: "20:30",
      active: true,
      steps: fiveSteps.map((s) => ({
        id: s.step_id,
        step_order: s.step_order,
        title: s.title,
        prompt_template: `Please ${s.title.toLowerCase()}.`,
        verification_mode: s.verification_mode,
        is_blocking: false,
        reminder_interval_sec: 180,
        max_reminders: 3,
        sensor_id: s.sensor_id,
        expected_sensor_event: s.expected_sensor_event,
        established_physical_fact: s.established_physical_fact,
      })),
    },
  ];

  const homeHtml = renderToStaticMarkup(
    createElement(HomeView, {
      snapshot: fiveStepParentSnapshot,
      routines: fiveStepRoutines,
      door: makeSnapshot().door,
      readiness: null,
      busy: false,
      onConfirmArrival: () => {},
      onAckEmergency: () => {},
      onNavigate: () => {},
    }),
  );
  assert.match(homeHtml, /2 of 5 steps completed/);
  assert.match(homeHtml, /Wash your lunchbox/);
  assert.match(homeHtml, /Take a bath/);
  assert.match(homeHtml, /Child reported/);
  assert.match(homeHtml, /Parent verified/);
  assert.match(homeHtml, /Door sensor \(Simulated\)/);
  assert.doesNotMatch(homeHtml, /Voice-Only Child Turn/);

  const disabledDoorHtml = renderToStaticMarkup(
    createElement(HomeView, {
      snapshot: fiveStepParentSnapshot,
      routines: fiveStepRoutines,
      door: null,
      readiness: {
        status: "ready",
        service: "homeguard-ai",
        version: "0.1.0",
        phase: "phase-8",
        checks: {
          process: "ok",
          configuration: "ok",
          database: "ok",
          door_adapter: "disabled",
          speech_pipeline: "ok",
          lan_security: "ok",
        },
        database_ready: true,
        recovery_ready: true,
        capacity_ok: true,
        lan_exposure_allowed: false,
      },
      busy: false,
      onConfirmArrival: () => {},
      onAckEmergency: () => {},
      onNavigate: () => {},
    }),
  );
  assert.match(disabledDoorHtml, /Hardware pending/);

  const activityArrivalHtml = renderToStaticMarkup(
    createElement(ActivityView, {
      authSession: {
        account_id: "acc-1",
        username: "parent",
        role: "ADMIN_PARENT",
        csrf_token: "csrf-1",
        step_up_valid: true,
        totp_enabled: false,
        caregiver_accounts_enabled: false,
      },
      auditLogs: [
        {
          event_id: "evt-arr-1",
          timestamp_utc: "2026-12-14T04:00:00Z",
          actor_id: "parent",
          actor_role: "ADMIN_PARENT",
          source_ip: "127.0.0.1",
          action: "CONFIRM_ARRIVAL",
          target_id: "sess-1",
          outcome: "OK",
        },
        {
          event_id: "evt-rem-1",
          timestamp_utc: "2026-12-14T04:01:00Z",
          actor_id: "parent",
          actor_role: "ADMIN_PARENT",
          source_ip: "127.0.0.1",
          action: "HOUSEHOLD_MEMBER_REMOVED",
          target_id: "cg-1",
          outcome: "OK",
        },
      ],
      liveEvents: [],
      busy: false,
    }),
  );
  assert.match(activityArrivalHtml, /Arrival confirmed by parent/);
  assert.match(activityArrivalHtml, /Household member removed by Admin Parent/);
});

test("DiagnosticsView renders Send Door Heartbeat control and completed session indicator, and API client posts /dev/simulator/door/heartbeat", async () => {
  const diagHtml = renderToStaticMarkup(
    createElement(DiagnosticsView, {
      devSnapshot: null,
      parentSnapshot: {
        session_id: "sess-completed-1",
        fsm_state: "IDLE",
        arrival_status: "PARENT_CONFIRMED",
        identity_verified: true,
        degraded_mode: false,
        degraded_error_code: null,
        recovery_gate_state: "SESSION_RECONCILIATION_COMPLETE",
        current_step_id: null,
        routine_id: "routine-demo-arrival",
        started_at_utc: "2026-12-14T04:00:00Z",
        ended_at_utc: "2026-12-14T04:05:00Z",
        emergency_active: false,
        preempted_from_state: null,
        alarm_silenced: false,
        storage_unavailable: false,
        durable_persisted: false,
        alert_id: null,
        help_active: false,
        help_escalated: false,
        mic_state: "CAPTURE_INACTIVE",
        door_adapter_health: "OFFLINE",
        latest_door_event: null,
        steps: [],
      },
      readiness: null,
      connectionStatus: "connected",
      sseConnected: true,
      sseLastEvent: null,
      busy: false,
      actions: {
        ...NOOP_ACTIONS,
        onSendDoorHeartbeat: () => {},
      },
    }),
  );
  assert.match(diagHtml, /Send Door Heartbeat/);
  assert.match(diagHtml, /sess-completed-1 \(completed\)/);

  const calls = [];
  const client = new HomeguardDemoApiClient(async (input, init) => {
    calls.push({ url: String(input), method: init?.method ?? "GET" });
    return new Response(JSON.stringify({ disposition: "EMITTED" }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  }, "http://127.0.0.1:8443");
  await client.sendDoorHeartbeat();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "http://127.0.0.1:8443/dev/simulator/door/heartbeat");
  assert.equal(calls[0].method, "POST");
});

test("RoutineView supports complete CRUD controls, non-active Pause hiding, and parent API delete/reorder", async () => {
  const completedRoutineHtml = renderToStaticMarkup(
    createElement(RoutineView, {
      role: "ADMIN_PARENT",
      snapshot: {
        session_id: "sess-ended-1",
        fsm_state: "IDLE",
        arrival_status: "PARENT_CONFIRMED",
        identity_verified: true,
        degraded_mode: false,
        degraded_error_code: null,
        recovery_gate_state: "SESSION_RECONCILIATION_COMPLETE",
        current_step_id: null,
        routine_id: "routine-demo-arrival",
        started_at_utc: "2026-12-14T04:00:00Z",
        ended_at_utc: "2026-12-14T04:10:00Z",
        emergency_active: false,
        preempted_from_state: null,
        alarm_silenced: false,
        storage_unavailable: false,
        durable_persisted: false,
        alert_id: null,
        help_active: false,
        help_escalated: false,
        mic_state: "CAPTURE_INACTIVE",
        door_adapter_health: "HEALTHY",
        latest_door_event: null,
        steps: [],
      },
      routines: [
        {
          id: "routine-demo-arrival",
          child_id: "child-demo-1",
          name: "After-School Routine",
          window_start_local: "15:00",
          window_end_local: "20:00",
          cutoff_local: "20:30",
          active: true,
          steps: [
            {
              id: "step-1",
              step_order: 1,
              title: "Put backpack away",
              prompt_template: "Put your backpack away.",
              verification_mode: "CHILD_REPORTED",
              is_blocking: false,
              reminder_interval_sec: 180,
              max_reminders: 3,
              sensor_id: null,
              expected_sensor_event: null,
              established_physical_fact: null,
            },
            {
              id: "step-custom-1",
              step_order: 2,
              title: "Hang coat",
              prompt_template: "Hang your coat.",
              verification_mode: "PARENT_VERIFIED",
              is_blocking: false,
              reminder_interval_sec: 180,
              max_reminders: 3,
              sensor_id: null,
              expected_sensor_event: null,
              established_physical_fact: null,
            },
          ],
        },
      ],
      busy: false,
      onPauseSession: () => {},
      onResumeSession: () => {},
      onOverrideStep: () => {},
      onSaveStep: () => {},
      onDeleteStep: () => {},
      onReorderSteps: () => {},
    }),
  );
  assert.doesNotMatch(completedRoutineHtml, /Pause monitoring/);
  assert.match(completedRoutineHtml, /Last session completed/);
  assert.match(completedRoutineHtml, /Move up/);
  assert.match(completedRoutineHtml, /Move down/);
  assert.match(completedRoutineHtml, /Delete step/);
  assert.match(completedRoutineHtml, /value="step-custom-3"/);

  const calls = [];
  const parentClient = new HomeguardParentApiClient(
    async (input, init) => {
      calls.push({
        url: String(input),
        method: init?.method ?? "GET",
        csrf: new Headers(init?.headers).get("X-CSRF-Token"),
      });
      return new Response(JSON.stringify({ steps: [] }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    },
    "http://127.0.0.1:8443",
  );
  parentClient.setCsrfToken("csrf-token-1");
  await parentClient.deleteRoutineStep("routine-demo-arrival", "step-custom-1");
  await parentClient.reorderRoutineSteps("routine-demo-arrival", ["step-custom-1", "step-1"]);
  assert.equal(calls[0].method, "DELETE");
  assert.equal(calls[0].csrf, "csrf-token-1");
  assert.equal(
    calls[0].url,
    "http://127.0.0.1:8443/api/v1/routines/routine-demo-arrival/steps/step-custom-1",
  );
  assert.equal(calls[1].method, "POST");
  assert.equal(calls[1].csrf, "csrf-token-1");
  assert.equal(
    calls[1].url,
    "http://127.0.0.1:8443/api/v1/routines/routine-demo-arrival/steps/reorder",
  );
});

test("ExperienceCentreView, HomeguardGuideDrawer, and DataPrivacyCentre render & wire APIs", async () => {
  const demoState = {
    isolated: true,
    data_boundary: "ephemeral_temp_sqlcipher_sandbox",
    paused_by_user: false,
    fsm_state: "ARRIVAL_CONFIRMATION",
    arrival_status: "DOOR_OPEN_DETECTED",
    identity_verified: false,
    session_id: "sess-exp-1",
    current_step_id: null,
    current_step_title: null,
    routine_steps: [
      {
        step_id: "step-demo-1",
        step_order: 1,
        title: "Put your backpack in its place",
        prompt_template: "Put your backpack in its place",
        verification_mode: "CHILD_REPORTED",
        status: "pending",
        verification_status: null,
        completed_at_utc: null,
      },
    ],
    help_active: false,
    emergency_active: false,
    alarm_silenced: false,
    emergency_alert_id: null,
    door_adapter: {
      adapter_id: "experience-sim-door-1",
      health_state: "HEALTHY",
      connected: true,
      door_state: "OPEN",
      error_code: null,
    },
    current_stage: {
      index: 2,
      stage_key: "door_open",
      title: "Front door opening detected",
      what_happened: "Simulated door sensor emitted DOOR_OPENED.",
      component: "SimulatorAdapter -> ArrivalController",
      state_change: "IDLE -> ARRIVAL_CONFIRMATION",
      why_decision: "Identity remains unverified until parent confirms.",
      next_step: "Simulate child check-in.",
      fsm_state: "ARRIVAL_CONFIRMATION",
      arrival_status: "DOOR_OPEN_DETECTED",
      timestamp_utc: "2026-12-14T09:00:00Z",
    },
    stage_history: [],
    fsm_transitions: [],
    audit_insights: [],
    hardware_lab: {
      simulated_only: true,
      notice: "SIMULATED HARDWARE LAB",
      aiphone: {
        device_label: "SIMULATED · Aiphone JQ-1ME Intercom",
        state: "IDLE",
        intercom_isolated: true,
        last_event_utc: null,
      },
      switchbot: {
        device_label: "SIMULATED · SwitchBot Lock & Door Sensor",
        adapter_id: "experience-sim-door-1",
        lock_state: "LOCKED",
        door_state: "CLOSED",
        connected: true,
        health_state: "HEALTHY",
        last_error_code: null,
        uses_door_adapter_port: true,
      },
      events: [],
    },
    recommended_next_action: {
      action: "child_checkin",
      label: "Simulate Child Check-In (Unverified)",
    },
  };

  const expHtml = renderToStaticMarkup(
    createElement(ExperienceCentreView, {
      demoState,
      architecture: {
        modules: [
          {
            id: "door_adapter",
            title: "Smart-Door Adapter Boundary",
            layer: "Hardware & Input",
            status: "Simulated (Hardware Deferred)",
            beginner_summary: "Detects door open cleanly.",
            technical_summary: "DoorAdapterPort isolates SwitchBot.",
            why_exists: "Isolates unreliable hardware.",
            interactions: "Emits DoorEvent.",
            real_example: "trigger_door_open()",
            safety_boundary: "Offline refuses events.",
            source_files: ["backend/homeguard/adapters/door/ports.py"],
          },
        ],
        verification_categories: [],
        grounded_docs: ["README.md"],
        physical_hardware_note: "Physical SwitchBot deferred.",
      },
      busy: false,
      onRunDemoAction: () => {},
      onOpenGuide: () => {},
    }),
  );
  assert.match(expHtml, /HOMEGUARD Experience Centre/);
  assert.match(expHtml, /isolated temporary SQLCipher sandbox/);
  assert.match(expHtml, /Pause Demo/);
  assert.match(expHtml, /Virtual Hardware Lab/);
  assert.match(expHtml, /Restart Workflow/);
  assert.match(expHtml, /Reset Sandbox DB/);
  assert.match(expHtml, /How HOMEGUARD Works/);
  assert.match(expHtml, /Learning Centre/);
  assert.match(expHtml, /System Insights/);

  const guideHtml = renderToStaticMarkup(
    createElement(HomeguardGuideDrawer, {
      activeTab: "experience",
      open: true,
      minimized: false,
      presentationMode: true,
      busy: false,
      messages: [
        {
          id: "m1",
          role: "assistant",
          text: "Client Presentation Walkthrough grounded summary.",
          meta: {
            ai_generated_label: "HOMEGUARD Guide · Local Documentation-Grounded Assistant",
            offline_fallback_used: true,
            cloud_ai_used: false,
            section: "experience",
            skill_level: "beginner",
            presentation_mode: true,
            refused_for_safety: false,
            answer: "Client Presentation Walkthrough grounded summary.",
            grounded_sources: ["README.md", "docs/ARCHITECTURE.md"],
            suggested_questions: ["What happens if the door adapter disconnects?"],
            recommended_demo_action: {
              action: "door_open",
              label: "Simulate Front Door Opening",
            },
            presentation_chapters: [
              {
                chapter: "1. Purpose",
                status: "Implemented",
                summary: "Safe local guidance.",
              },
            ],
            safety_boundary_note: "Explanatory guidance only.",
          },
        },
      ],
      onToggleOpen: () => {},
      onToggleMinimized: () => {},
      onClose: () => {},
      onAsk: async () => {},
      onRunGuidedDemoAction: () => {},
      onTogglePresentationMode: () => {},
    }),
  );
  assert.match(guideHtml, /HOMEGUARD Guide · Local Documentation-Grounded Assistant/);
  assert.match(guideHtml, /Run in Isolated Demo/);
  assert.match(guideHtml, /Presentation: ON/);
  assert.match(guideHtml, /Sources: README\.md, docs\/ARCHITECTURE\.md/);

  const privacyHtml = renderToStaticMarkup(
    createElement(DataPrivacyCentre, {
      authSession: {
        account_id: "acc-1",
        username: "parent",
        role: "ADMIN_PARENT",
        csrf_token: "csrf-1",
        step_up_valid: true,
        totp_enabled: false,
        caregiver_accounts_enabled: false,
      },
      routines: [
        {
          id: "routine-demo-arrival",
          child_id: "child-demo-1",
          name: "After-School Routine",
          window_start_local: "14:00",
          window_end_local: "19:00",
          cutoff_local: "20:30",
          active: true,
          steps: [],
        },
      ],
      sessionsHistory: [
        {
          session_id: "sess-hist-1",
          routine_id: "routine-demo-arrival",
          routine_name: "After-School Routine",
          arrival_status: "PARENT_CONFIRMED",
          fsm_state: "IDLE",
          started_at_utc: "2026-12-14T08:00:00Z",
          ended_at_utc: "2026-12-14T08:15:00Z",
          completed_step_count: 3,
          session_event_count: 4,
          protected_by_audit_history: true,
        },
      ],
      privacyOverview: {
        counts: {
          active_routines: 1,
          archived_routines: 0,
          sessions_preserved: 1,
          immutable_audit_events: 9,
          active_accounts: 1,
        },
        zero_transcript_mode: true,
        transcript_ttl_days: 0,
        encryption: "SQLCipher AES-256 encrypted local database (0700 directory)",
        demo_separation: "Experience Centre uses temporary sandbox.",
        never_logged_or_retained: ["Raw child audio recordings"],
        stored_categories: [
          {
            category: "Arrival & Routine State",
            purpose: "Track step provenance",
            deletable: "Sessions preserved",
          },
        ],
      },
      busy: false,
    }),
  );
  assert.match(privacyHtml, /Zero-Transcript Mode Active/);
  assert.match(privacyHtml, /Preserved \(Audit-linked\)/);
  assert.match(privacyHtml, /Delete routine/);
  assert.match(privacyHtml, /Review cleanup options/);

  const clientCalls = [];
  const parentClient = new HomeguardParentApiClient(
    async (input, init) => {
      clientCalls.push({
        url: String(input),
        method: init?.method ?? "GET",
        csrf: new Headers(init?.headers).get("X-CSRF-Token"),
      });
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    },
    "http://127.0.0.1:8443",
  );
  parentClient.setCsrfToken("csrf-exp");
  await parentClient.getExperienceDemo();
  await parentClient.runExperienceDemoAction("door_open");
  await parentClient.askHomeguardGuide({
    question: "How does this work?",
    section: "experience",
    skill_level: "beginner",
  });
  await parentClient.archiveRoutine("routine-custom");
  await parentClient.deleteRoutine("routine-custom");
  await parentClient.getPrivacyOverview();
  assert.equal(clientCalls[1].method, "POST");
  assert.equal(clientCalls[1].csrf, "csrf-exp");
  assert.match(clientCalls[2].url, /\/api\/v1\/guide\/ask$/);
  assert.match(clientCalls[3].url, /\/api\/v1\/routines\/routine-custom\/archive$/);
  assert.equal(clientCalls[4].method, "DELETE");
  assert.match(clientCalls[5].url, /\/api\/v1\/privacy\/overview$/);
});

test("stabilization regressions: fetchReadiness timeout, multi-routine selector, and offline simulator health", async () => {
  const timeoutClient = new HomeguardParentApiClient(async () => {
    const err = new Error("aborted");
    err.name = "AbortError";
    throw err;
  });
  await assert.rejects(
    () => timeoutClient.fetchReadiness(),
    /Request timed out waiting for local backend/,
  );

  const multiRoutineHtml = renderToStaticMarkup(
    createElement(RoutineView, {
      role: "ADMIN_PARENT",
      snapshot: null,
      routines: [
        {
          id: "routine-after-school-1",
          child_id: "child-demo-1",
          name: "Afternoon Secondary",
          window_start_local: "14:00",
          window_end_local: "18:00",
          cutoff_local: "20:00",
          active: false,
          steps: [
            {
              id: "step-sec-1",
              step_order: 1,
              title: "Secondary task",
              prompt_template: "Secondary prompt",
              verification_mode: "CHILD_REPORTED",
              is_blocking: false,
              reminder_interval_sec: 180,
              max_reminders: 3,
              sensor_id: null,
              expected_sensor_event: null,
              established_physical_fact: null,
            },
          ],
        },
        {
          id: "routine-demo-arrival",
          child_id: "child-demo-1",
          name: "After-School Routine",
          window_start_local: "15:00",
          window_end_local: "20:00",
          cutoff_local: "20:30",
          active: true,
          steps: [
            {
              id: "step-1",
              step_order: 1,
              title: "Put backpack away",
              prompt_template: "Put your backpack away.",
              verification_mode: "CHILD_REPORTED",
              is_blocking: false,
              reminder_interval_sec: 180,
              max_reminders: 3,
              sensor_id: null,
              expected_sensor_event: null,
              established_physical_fact: null,
            },
          ],
        },
      ],
      busy: false,
      onPauseSession: () => {},
      onResumeSession: () => {},
      onOverrideStep: () => {},
      onSaveStep: async () => true,
    }),
  );
  assert.match(multiRoutineHtml, /Select household routine/);
  assert.match(multiRoutineHtml, /Put backpack away/);
  assert.doesNotMatch(multiRoutineHtml, /Secondary task<\/span>/);
  assert.match(multiRoutineHtml, /Afternoon Secondary \(Archived\)/);

  const offlineDoorHomeHtml = renderToStaticMarkup(
    createElement(HomeView, {
      snapshot: null,
      routines: [
        {
          id: "routine-after-school-1",
          child_id: "child-demo-1",
          name: "Afternoon Secondary",
          window_start_local: "14:00",
          window_end_local: "18:00",
          cutoff_local: "20:00",
          active: false,
          steps: [
            {
              id: "step-sec-1",
              step_order: 1,
              title: "Wrong secondary step",
              prompt_template: "Secondary prompt",
              verification_mode: "CHILD_REPORTED",
              is_blocking: false,
              reminder_interval_sec: 180,
              max_reminders: 3,
              sensor_id: null,
              expected_sensor_event: null,
              established_physical_fact: null,
            },
          ],
        },
        {
          id: "routine-demo-arrival",
          child_id: "child-demo-1",
          name: "After-School Routine",
          window_start_local: "15:00",
          window_end_local: "20:00",
          cutoff_local: "20:30",
          active: true,
          steps: [
            {
              id: "step-1",
              step_order: 1,
              title: "Primary home step",
              prompt_template: "Primary prompt",
              verification_mode: "CHILD_REPORTED",
              is_blocking: false,
              reminder_interval_sec: 180,
              max_reminders: 3,
              sensor_id: null,
              expected_sensor_event: null,
              established_physical_fact: null,
            },
          ],
        },
      ],
      door: {
        adapter_id: "simulator-door-1",
        door_id: "front_door",
        door_state: "CLOSED",
        health_state: "OFFLINE",
        connected: false,
        last_heartbeat_utc: null,
        active_session_cooldown: false,
        latest_door_event: null,
      },
      readiness: null,
      busy: false,
      onConfirmArrival: () => {},
      onAckEmergency: () => {},
      onNavigate: () => {},
    }),
  );
  assert.match(offlineDoorHomeHtml, /Primary home step/);
  assert.doesNotMatch(offlineDoorHomeHtml, /Wrong secondary step/);
  assert.match(offlineDoorHomeHtml, /Offline \(Simulated\)/);
});

test("WeeklyIntelligenceSection and Gmail API client render proposals, conflicts, & CSRF calls", async () => {
  const weeklyHtml = renderToStaticMarkup(
    createElement(WeeklyIntelligenceSection, {
      gmailStatus: {
        oauth_configured: true,
        dedicated_account_email: "guardhome76@gmail.com",
        required_scope:
          "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.send",
        required_scopes: [
          "https://www.googleapis.com/auth/gmail.readonly",
          "https://www.googleapis.com/auth/gmail.send",
        ],
        redirect_uri: "http://127.0.0.1:5173/api/integrations/gmail/callback",
        setup_requirements: ["HOMEGUARD_GMAIL__CLIENT_ID"],
        status: "CONNECTED",
        account_email: "guardhome76@gmail.com",
        granted_scope:
          "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.send",
        token_expires_at_utc: "2026-12-16T11:00:00Z",
        account_hint: "guardhome76@gmail.com",
        last_history_id: "512",
        connected_at: "2026-12-16T09:00:00Z",
        last_sync_at_utc: "2026-12-16T10:00:00Z",
        last_sync_status: "history_incremental_1_processed",
        last_error_code: null,
        trusted_senders: [
          {
            id: "ts-1",
            email_address: "coach@club.org",
            label: "Soccer Coach",
            can_send_incoming: true,
            can_receive_notifications: false,
            created_at: "2026-12-16T09:00:00Z",
            updated_at: "2026-12-16T09:00:00Z",
          },
        ],
        authorized_recipients: ["parent-alert@example.com"],
      },
      gmailEvents: {
        connection: {
          status: "CONNECTED",
          account_email: "guardhome76@gmail.com",
          last_history_id: "512",
          last_sync_at_utc: "2026-12-16T10:00:00Z",
          last_sync_status: "history_incremental_1_processed",
        },
        processed_messages: [
          {
            id: "pm-1",
            gmail_message_id: "msg-1",
            rfc_message_id: "<msg-1@club.org>",
            sender: "coach@club.org",
            recipient: "guardhome76@gmail.com",
            subject: "Weekly Soccer Practice",
            received_at: "2026-12-16T10:00:00Z",
            sender_verified: true,
            processing_status: "ACCEPTED",
            urgency_level: "HIGH",
            event_id: "gmail-evt-1",
            processed_at: "2026-12-16T10:01:00Z",
          },
        ],
        notification_logs: [
          {
            id: "nl-1",
            notification_type: "SAFETY_EXCEPTION",
            dedup_key: "alert-1",
            recipient: "parent-alert@example.com",
            sender_email: "guardhome76@gmail.com",
            subject: "Critical Door Alert",
            rfc_message_id: "<out-1@homeguard.local>",
            gmail_message_id: "gmail-sent-1",
            delivery_status: "SENT",
            attempt_count: 1,
            error_code: null,
            error_detail: null,
            sent_at: "2026-12-16T10:02:00Z",
          },
        ],
        trusted_senders: [
          {
            id: "ts-1",
            email_address: "coach@club.org",
            label: "Soccer Coach",
            can_send_incoming: true,
            can_receive_notifications: false,
            created_at: "2026-12-16T09:00:00Z",
            updated_at: "2026-12-16T09:00:00Z",
          },
        ],
        authorized_recipients: ["parent-alert@example.com"],
      },
      weeklyPlan: {
        grouped_by_weekday: {
          MONDAY: [
            {
              id: "gtask-1",
              source_message_id: "msg-1",
              source_reference: "gmail:msg-1 | From: coach@club.org | Subject: Soccer",
              title: "Weekly Soccer Practice",
              description: "Soccer practice every Monday at 4:00 PM.",
              category: "EXTRACURRICULAR",
              activity_kind: "SCHEDULED_ACTIVITY",
              weekday: "MONDAY",
              due_date_local: null,
              scheduled_time_local: "16:00",
              duration_minutes: 45,
              recurrence: "WEEKLY",
              confidence: "HIGH",
              ambiguity_note: null,
              status: "PROPOSED",
              approved_routine_id: null,
              approved_step_id: null,
              extracted_at_utc: "2026-12-16T10:00:00Z",
              reviewed_at_utc: null,
            },
          ],
          TUESDAY: [],
          WEDNESDAY: [],
          THURSDAY: [],
          FRIDAY: [],
          SATURDAY: [],
          SUNDAY: [],
          UNSCHEDULED: [],
        },
        pending_approvals: [
          {
            id: "gtask-1",
            source_message_id: "msg-1",
            source_reference: "gmail:msg-1 | From: coach@club.org | Subject: Soccer",
            title: "Weekly Soccer Practice",
            description: "Soccer practice every Monday at 4:00 PM.",
            category: "EXTRACURRICULAR",
            activity_kind: "SCHEDULED_ACTIVITY",
            weekday: "MONDAY",
            due_date_local: null,
            scheduled_time_local: "16:00",
            duration_minutes: 45,
            recurrence: "WEEKLY",
            confidence: "HIGH",
            ambiguity_note: null,
            status: "PROPOSED",
            approved_routine_id: null,
            approved_step_id: null,
            extracted_at_utc: "2026-12-16T10:00:00Z",
            reviewed_at_utc: null,
          },
        ],
        approved_tasks: [],
        recurring_tasks: [],
        conflicts: [
          {
            weekday: "MONDAY",
            task_a_id: "gtask-1",
            task_a_title: "Weekly Soccer Practice",
            task_b_id: "gtask-2",
            task_b_title: "Piano Lesson",
            time_range: "16:15–16:45",
            reason: "'Weekly Soccer Practice' and 'Piano Lesson' overlap on Monday.",
          },
        ],
        suggestions: [],
      },
      routines: [
        {
          id: "routine-demo-arrival",
          child_id: "child-demo-1",
          name: "After-School Routine",
          window_start_local: "14:00",
          window_end_local: "19:00",
          cutoff_local: "20:30",
          active: true,
          steps: [],
        },
      ],
      stepUpValid: true,
      busy: false,
      onStartGmailOAuth: () => {},
      onCompleteGmailOAuth: async () => true,
      onDisconnectGmail: () => {},
      onSyncGmail: () => {},
      onEditTask: async () => true,
      onApproveTask: () => {},
      onRejectTask: () => {},
    }),
  );

  assert.match(weeklyHtml, /Gmail: CONNECTED/);
  assert.match(weeklyHtml, /guardhome76@gmail\.com/);
  assert.match(weeklyHtml, /GMAIL_INCOMING_EMAIL Events/);
  assert.match(weeklyHtml, /Notification Delivery Log/);
  assert.match(weeklyHtml, /Critical Door Alert/);
  assert.match(weeklyHtml, /Schedule conflicts detected \(1\)/);
  assert.match(weeklyHtml, /Pending Parent Approvals \(1\)/);
  assert.match(weeklyHtml, /Weekly Soccer Practice/);
  assert.match(weeklyHtml, /Confidence: HIGH/);
  assert.match(weeklyHtml, /Approve into routine/);
  assert.match(weeklyHtml, /Weekly Routine Preview/);

  const calls = [];
  const client = new HomeguardParentApiClient(
    async (input, init) => {
      calls.push({
        url: String(input),
        method: init?.method ?? "GET",
        csrf: new Headers(init?.headers).get("X-CSRF-Token"),
      });
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    },
    "http://127.0.0.1:8443",
  );
  client.setCsrfToken("csrf-gmail");
  await client.getGmailStatus();
  await client.startGmailOAuth();
  await client.syncGmailMessages();
  await client.editProposedTask("gtask-1", { weekday: "TUESDAY" });
  await client.approveProposedTask("gtask-1", "routine-demo-arrival", "CHILD_REPORTED");
  await client.rejectProposedTask("gtask-2");
  await client.getGmailEvents();
  await client.addGmailTrustedSender({ email_address: "parent-alert@example.com", label: "Mom" });
  await client.removeGmailTrustedSender("coach@club.org");
  await client.sendGmailNotification({
    recipient_email: "parent-alert@example.com",
    subject: "Alert",
    body_text: "Test notice",
  });
  await client.disconnectGmail(true);
  assert.match(calls[0].url, /\/api\/integrations\/gmail\/status$/);
  assert.match(calls[1].url, /\/api\/integrations\/gmail\/auth$/);
  assert.equal(calls[2].method, "POST");
  assert.equal(calls[2].csrf, "csrf-gmail");
  assert.match(calls[2].url, /\/api\/integrations\/gmail\/sync$/);
  assert.equal(calls[3].method, "PATCH");
  assert.match(calls[4].url, /\/api\/v1\/gmail\/tasks\/gtask-1\/approve$/);
  assert.match(calls[5].url, /\/api\/v1\/gmail\/tasks\/gtask-2\/reject$/);
  assert.match(calls[6].url, /\/api\/integrations\/gmail\/events$/);
  assert.match(calls[7].url, /\/api\/integrations\/gmail\/trusted-senders$/);
  assert.equal(calls[7].csrf, "csrf-gmail");
  assert.match(calls[8].url, /\/api\/integrations\/gmail\/trusted-senders\/coach%40club\.org$/);
  assert.equal(calls[8].method, "DELETE");
  assert.match(calls[9].url, /\/api\/integrations\/gmail\/notifications\/send$/);
  assert.match(calls[10].url, /\/api\/integrations\/gmail\/disconnect$/);
});

test("Architecture v1.0 household views (Family, Operations, Resources, Companion) render & wire APIs", async () => {
  const familyHtml = renderToStaticMarkup(
    createElement(FamilyView, {
      role: "ADMIN_PARENT",
      overview: {
        household: {
          id: "household-primary",
          name: "Oakwood Family",
          locale: "en-US",
          timezone_name: "JST",
          created_at_utc: "2026-12-16T00:00:00Z",
          updated_at_utc: "2026-12-16T00:00:00Z",
        },
        members: [
          {
            id: "m-1",
            household_id: "household-primary",
            display_name: "Leo",
            member_role: "CHILD",
            linked_account_id: null,
            birthday_mm_dd: "05-12",
            preferences: {},
            private_notes: null,
            visibility_scope: "HOUSEHOLD_SHARED",
            active: true,
            created_at_utc: "2026-12-16T00:00:00Z",
          },
        ],
        announcements: [],
        important_dates: [],
        chores: [],
        resources: [],
        memories: [],
        maintenance: [],
      },
      busy: false,
      onUpdateHousehold: () => {},
      onAddMember: () => {},
      onRemoveMember: () => {},
      onCreateAnnouncement: () => {},
      onAddDate: () => {},
    }),
  );
  assert.match(familyHtml, /Oakwood Family/);
  assert.match(familyHtml, /Leo/);

  const opsHtml = renderToStaticMarkup(
    createElement(OperationsView, {
      role: "ADMIN_PARENT",
      operations: {
        configured: false,
        connected: false,
        mode: "SIMULATOR_FALLBACK",
        detail: "Simulated mode",
        devices: [
          {
            entity_id: "light.hallway_entry",
            name: "Entryway Light (Simulated)",
            domain: "light",
            state: "off",
            source: "simulator",
            controllable: true,
            available: true,
            attributes: {},
            last_updated_utc: "2026-12-16T00:00:00Z",
          },
        ],
        maintenance: [],
      },
      busy: false,
      devAvailable: true,
      onControlDevice: () => {},
      onCreateMaintenance: () => {},
      onCompleteMaintenance: () => {},
    }),
  );
  assert.match(opsHtml, /SIMULATOR_FALLBACK/);
  assert.match(opsHtml, /Entryway Light \(Simulated\)/);

  const resourcesHtml = renderToStaticMarkup(
    createElement(ResourcesView, {
      role: "ADMIN_PARENT",
      resources: [
        {
          id: "res-1",
          household_id: "household-primary",
          name: "Whole Milk",
          category: "GROCERY",
          quantity: 1,
          unit: "carton",
          low_stock_threshold: 1,
          expires_on_local: null,
          is_recurring: true,
          in_shopping_list: true,
          low_stock: true,
          updated_at_utc: "2026-12-16T00:00:00Z",
        },
      ],
      busy: false,
      onAddResource: () => {},
      onAdjustQuantity: () => {},
      onDeleteResource: () => {},
    }),
  );
  assert.match(resourcesHtml, /Whole Milk/);
  assert.match(resourcesHtml, /Low Stock/);

  const companionHtml = renderToStaticMarkup(
    createElement(CompanionView, {
      role: "ADMIN_PARENT",
      gatewayStatus: {
        offline_mode: true,
        allow_outbound_integrations: true,
        allowed_external_hosts: ["gmail.googleapis.com"],
        local_ai: {
          available: false,
          provider: "ollama",
          model_name: "qwen2.5:7b",
          model_installed: false,
          detail: "Fallback active",
        },
        home_assistant: {
          configured: false,
          connected: false,
          mode: "SIMULATOR_FALLBACK",
          detail: "Simulated",
        },
        gmail_status: "DISCONNECTED",
        architecture_status: "LOCKED_v1.0_LOCAL_FIRST",
      },
      memories: [],
      turns: [],
      busy: false,
      onSendMessage: () => {},
      onSaveMemory: () => {},
      onDeleteMemory: () => {},
    }),
  );
  assert.match(companionHtml, /Deterministic Fallback/);
  assert.match(companionHtml, /Child-safe mode/);
});

test("Proactive Household Intelligence briefing, recommendation confirmation, Operations Lock Ultra 74, & NAS status render cleanly", async () => {
  const opsHtml = renderToStaticMarkup(
    createElement(OperationsView, {
      role: "ADMIN_PARENT",
      operations: {
        configured: false,
        connected: false,
        mode: "SIMULATOR_FALLBACK",
        detail: "Simulated devices active",
        devices: [
          {
            entity_id: "lock.front_door_ha",
            name: "SwitchBot Lock Ultra 74 (Hub 3 Deferred)",
            domain: "lock",
            state: "unavailable",
            source: "switchbot_deferred",
            controllable: false,
            available: false,
            attributes: {
              control_scope: "MATTER_OR_HA_LOCAL_PENDING_PAIRING",
              local_features: ["lock_state", "lock_unlock_via_matter_or_ha"],
              cloud_dependent_features: ["remote_pin_codes"],
            },
            last_updated_utc: "2026-12-16T00:00:00Z",
          },
          {
            entity_id: "scene.evening_arrival_prep",
            name: "Evening Arrival Scene (Simulated)",
            domain: "scene",
            state: "scening",
            source: "simulator",
            controllable: true,
            available: true,
            attributes: { control_scope: "LOCAL_SIMULATED" },
            last_updated_utc: "2026-12-16T00:00:00Z",
          },
        ],
        maintenance: [],
      },
      busy: false,
      devAvailable: true,
      onControlDevice: () => {},
      onCreateMaintenance: () => true,
      onCompleteMaintenance: () => {},
    }),
  );
  assert.match(opsHtml, /SwitchBot Lock Ultra 74/);
  assert.match(opsHtml, /Cloud-only:/);
  assert.match(opsHtml, /Activate Scene/);

  const companionProHtml = renderToStaticMarkup(
    createElement(CompanionView, {
      role: "ADMIN_PARENT",
      gatewayStatus: null,
      briefing: {
        horizon: "morning",
        headline: "Morning Household Briefing",
        summary: "Morning Household Briefing: 1 proactive item(s) to review.",
        confirmed_facts: ["2 pending chore(s)", "1 low-stock / shopping item(s)"],
        recommendations: [
          {
            id: "rec-1",
            category: "EXPIRY",
            urgency: "high",
            title: "Use or replace Fresh Yogurt",
            why: "Inventory expiry date is recorded as 2026-12-17.",
            suggested_action_label: "Add restock reminder",
            requires_confirmation: true,
            confirmed_fact: true,
            action_kind: "ADD_GROCERY",
            action_payload: { name: "Fresh Yogurt", category: "PANTRY", quantity: 1 },
          },
        ],
        schedule_conflicts: [],
        engine_used: "deterministic_fallback",
        model_name: "qwen3:8b",
        generated_at_utc: "2026-12-16T10:00:00Z",
      },
      briefingHorizon: "morning",
      memories: [],
      turns: [
        {
          id: "t-1",
          sender: "companion",
          text: "Would you like me to create a preparation checklist?",
          meta: {
            reply: "Would you like me to create a preparation checklist?",
            engine_used: "deterministic_fallback",
            model_name: "qwen3:8b",
            offline_fallback_used: true,
            cloud_ai_used: false,
            memory_hits: 0,
            proposed_action: {
              type: "CONFIRM_PREPARATION_PLAN",
              label: "Create guest preparation checklist",
              action_kind: "APPLY_PLAN",
              action_payload: { items: [] },
            },
            executed_action: null,
            safety_note: "Requires confirmation",
          },
        },
      ],
      busy: false,
      onChangeHorizon: () => {},
      onApplyRecommendation: () => {},
      onSendMessage: () => {},
      onSaveMemory: () => {},
      onDeleteMemory: () => {},
    }),
  );
  assert.match(companionProHtml, /Morning Household Briefing/);
  assert.match(companionProHtml, /Confirmed: 2 pending chore\(s\)/);
  assert.match(companionProHtml, /Confirm: Add restock reminder/);
  assert.match(companionProHtml, /Confirm: Create guest preparation checklist/);

  const settingsNasHtml = renderToStaticMarkup(
    createElement(SettingsView, {
      authSession: {
        authenticated: true,
        account_id: "acct-parent",
        username: "parent",
        role: "ADMIN_PARENT",
        totp_enabled: false,
        totp_required: false,
        totp_enrollment_pending: false,
        totp_status: "NOT_ENROLLED",
        step_up_valid: true,
      },
      snapshot: null,
      readiness: null,
      accounts: [],
      nasStatus: {
        configured: true,
        connected: true,
        writable: true,
        status: "CONNECTED",
        host: "192.168.1.50",
        share_name: "HomeguardVault",
        mount_path: "/Volumes/HomeguardVault",
        dedicated_account: "homeguard_backup",
        free_bytes: 1000000,
        total_bytes: 2000000,
        category_counts: { homeguard_backups: 2, household_documents: 3, ai_knowledge_base: 1 },
        detail: "Connected to mounted QNAP NAS vault.",
      },
      pendingTotp: null,
      lastBackupResult: null,
      busy: false,
      onStepUp: () => {},
      onExportBackup: () => {},
      onAuthorizeRecovery: () => {},
      onSetupTotp: () => {},
      onCreateAccount: () => {},
      onSyncNasBackups: () => {},
      onLogout: () => {},
    }),
  );
  assert.match(settingsNasHtml, /QNAP NAS TS-231P vault/);
  assert.match(settingsNasHtml, /Sync backups to QNAP NAS/);

  const reqs = [];
  const client = new HomeguardParentApiClient(async (input, init) => {
    reqs.push({ url: input, method: init?.method, csrf: init?.headers?.["X-CSRF-Token"] });
    return new Response(JSON.stringify({}), { status: 200 });
  });
  client.setCsrfToken("csrf-pro");
  await client.getCompanionBriefing("parent", "weekly");
  await client.applyCompanionRecommendation("ADD_GROCERY", { name: "Milk" });
  await client.getNasStatus();
  await client.syncBackupsToNas();
  assert.equal(reqs[0].url, "/api/v1/companion/briefing?member_audience=parent&horizon=weekly");
  assert.equal(reqs[1].url, "/api/v1/companion/recommendations/apply");
  assert.equal(reqs[1].csrf, "csrf-pro");
  assert.equal(reqs[2].url, "/api/v1/nas/status");
  assert.equal(reqs[3].url, "/api/v1/nas/sync-backups");
  assert.equal(reqs[3].csrf, "csrf-pro");
});

test("Vercel configurable backend origin resolution and cross-origin login client dispatch", async () => {
  assert.equal(resolveApiBaseUrl(""), "");
  assert.equal(
    resolveApiBaseUrl("https://homeguard-hub.tailnet.ts.net/"),
    "https://homeguard-hub.tailnet.ts.net",
  );
  assert.throws(() => resolveApiBaseUrl("not-a-valid-url"), /Invalid VITE_HOMEGUARD_API_BASE_URL/);

  // Unconfigured HTTPS Vercel deployment must NOT dispatch login POST to Vercel static origin
  let fetchCalledWhenUnconfigured = false;
  const unconfiguredClient = new HomeguardParentApiClient(
    async () => {
      fetchCalledWhenUnconfigured = true;
      return new Response("", { status: 405 });
    },
    "",
    { protocol: "https:", hostname: "homeguard-roan.vercel.app" },
  );
  assert.match(unconfiguredClient.configurationError ?? "", /VITE_HOMEGUARD_API_BASE_URL/);
  await assert.rejects(
    () => unconfiguredClient.login("parent", "example-pass"),
    (err) => err?.status === 503 && /VITE_HOMEGUARD_API_BASE_URL/.test(err?.message ?? ""),
  );
  assert.equal(fetchCalledWhenUnconfigured, false);

  // Configured HTTPS Vercel deployment sends POST directly to real backend origin
  const seen = [];
  const remoteClient = new HomeguardParentApiClient(
    async (input, init) => {
      seen.push({ url: input, method: init?.method, credentials: init?.credentials });
      return new Response(
        JSON.stringify({
          account_id: "acct-parent",
          username: "parent",
          role: "ADMIN_PARENT",
          csrf_token: "csrf-remote",
          step_up_valid: true,
          totp_enabled: false,
          totp_required: false,
          totp_enrollment_pending: false,
          totp_status: "NOT_ENROLLED",
          caregiver_accounts_enabled: true,
        }),
        { status: 200 },
      );
    },
    "https://homeguard-hub.tailnet.ts.net/",
    { protocol: "https:", hostname: "homeguard-roan.vercel.app" },
  );
  assert.equal(remoteClient.configurationError, null);
  assert.equal(remoteClient.getBaseUrl(), "https://homeguard-hub.tailnet.ts.net");
  await remoteClient.login("parent", "example-pass");
  assert.equal(seen[0].url, "https://homeguard-hub.tailnet.ts.net/api/v1/auth/login");
  assert.equal(seen[0].method, "POST");
  assert.equal(seen[0].credentials, "include");

  // Verify Vercel SPA rewrite excludes /api/, /dev/, /readyz, /healthz, /assets/
  const vercelCfg = JSON.parse(readFileSync(new URL("../vercel.json", import.meta.url), "utf8"));
  const rewritePattern = new RegExp(`^${vercelCfg.rewrites[0].source}$`);
  assert.equal(rewritePattern.test("/"), true);
  assert.equal(rewritePattern.test("/home"), true);
  assert.equal(rewritePattern.test("/settings"), true);
  assert.equal(rewritePattern.test("/api/v1/auth/login"), false);
  assert.equal(rewritePattern.test("/dev/simulator/door/state/front_door"), false);
  assert.equal(rewritePattern.test("/readyz"), false);
  assert.equal(rewritePattern.test("/healthz"), false);
  assert.equal(rewritePattern.test("/assets/index.js"), false);
});

test("RoutineView renders daily chore occurrence dates, CUSTOM recurrence, and verification provenance", () => {
  const html = renderToStaticMarkup(
    createElement(RoutineView, {
      role: "ADMIN_PARENT",
      snapshot: null,
      routines: [
        {
          id: "routine-demo-arrival",
          child_id: "child-1",
          name: "After-School Routine",
          weekday_mask: 127,
          window_start_local: "15:00",
          window_end_local: "18:30",
          cutoff_local: "20:00",
          active: true,
          steps: [],
        },
      ],
      busy: false,
      onPauseSession: () => {},
      onResumeSession: () => {},
      onOverrideStep: () => {},
      onSaveStep: async () => true,
      onDeleteStep: async () => {},
      onReorderSteps: async () => {},
      onCreateRoutine: async () => true,
      onToggleRoutineArchive: async () => {},
      onDeleteRoutine: async () => {},
      chores: [
        {
          id: "chore-today-1",
          household_id: "household-primary",
          title: "Unpack lunchbox",
          assigned_member_id: null,
          assigned_member_name: "Alex",
          recurrence: "DAILY",
          weekday: "UNSCHEDULED",
          age_appropriate_note: null,
          due_date_local: null,
          status: "PENDING",
          reminder_count: 0,
          max_reminders: 3,
          completed_at_utc: null,
          completed_by: null,
          created_at_utc: "2026-12-17T01:00:00Z",
          occurrence_date_local: "2026-12-17",
          verification_status: "UNVERIFIED",
          scheduled_today: true,
        },
        {
          id: "chore-done-1",
          household_id: "household-primary",
          title: "Feed cat",
          assigned_member_id: null,
          assigned_member_name: "Alex",
          recurrence: "CUSTOM",
          weekday: "UNSCHEDULED",
          age_appropriate_note: null,
          due_date_local: null,
          status: "COMPLETED",
          reminder_count: 0,
          max_reminders: 3,
          completed_at_utc: "2026-12-17T02:00:00Z",
          completed_by: "parent",
          created_at_utc: "2026-12-17T01:00:00Z",
          occurrence_date_local: "2026-12-17",
          verification_status: "PARENT_VERIFIED",
          scheduled_today: true,
        },
      ],
      onCreateChore: async () => true,
      onCompleteChore: () => {},
    }),
  );

  assert.match(html, /2026-12-17/);
  assert.match(html, /Completed \(PARENT_VERIFIED\) by parent/);
  assert.match(html, /<option value="CUSTOM">Custom schedule<\/option>/);
});

test("HomeView and OperationsView distinguish connected, disconnected, unavailable, reconnecting, stale, unknown, SIMULATED vs PHYSICAL", () => {
  const baseTelemetry = {
    adapter_id: "home-assistant-door-1",
    adapter_type: "home_assistant",
    entity_id: "lock.front_door_switchbot_lock_ultra_simulated",
    door_entity_id: "binary_sensor.front_door_contact_simulated",
    device_name: "Front Door SwitchBot Lock Ultra (Simulated)",
    connection_status: "connected",
    health_state: "HEALTHY",
    lock_state: "UNLOCKED",
    door_state: "CLOSED",
    battery_level: 88,
    source: "SIMULATED",
    raw_source: "SIMULATED_SWITCHBOT",
    last_event_utc: "2026-12-23T05:10:00Z",
    last_heartbeat_utc: "2026-12-23T05:10:05Z",
    last_error_code: null,
    last_error_detail: null,
    reconnect_attempts: 0,
    stale: false,
    monitoring_only: true,
  };

  const connectedSimHome = renderToStaticMarkup(
    createElement(HomeView, {
      snapshot: {
        session_id: null,
        fsm_state: "IDLE",
        arrival_status: null,
        identity_verified: false,
        degraded_mode: false,
        degraded_error_code: null,
        recovery_gate_state: "NORMAL_OPERATION",
        current_step_id: null,
        routine_id: "routine-demo-arrival",
        started_at_utc: null,
        ended_at_utc: null,
        emergency_active: false,
        preempted_from_state: null,
        alarm_silenced: false,
        storage_unavailable: false,
        durable_persisted: false,
        alert_id: null,
        help_active: false,
        help_escalated: false,
        mic_state: "CAPTURE_INACTIVE",
        door_adapter_health: "HEALTHY",
        latest_door_event: null,
        door_device: baseTelemetry,
        steps: [],
      },
      routines: [],
      door: null,
      readiness: null,
      busy: false,
      onConfirmArrival: () => {},
      onAckEmergency: () => {},
      onNavigate: () => {},
    }),
  );

  assert.match(connectedSimHome, /Front Door SwitchBot Lock Ultra \(Simulated\)/);
  assert.match(connectedSimHome, /UNLOCKED/);
  assert.match(connectedSimHome, /Battery 88%/);
  assert.match(connectedSimHome, /SIMULATED/);
  assert.match(connectedSimHome, /Connected · Simulated/);
  assert.match(connectedSimHome, /Monitoring-only/);
  assert.match(connectedSimHome, /No active arrival/);

  const physicalOps = renderToStaticMarkup(
    createElement(OperationsView, {
      role: "ADMIN_PARENT",
      operations: {
        configured: true,
        connected: true,
        mode: "HOME_ASSISTANT_LIVE",
        detail: "Connected to local Home Assistant over private LAN.",
        devices: [],
        maintenance: [],
        door_device: {
          ...baseTelemetry,
          device_name: "Front Door SwitchBot Lock Ultra",
          lock_state: "LOCKED",
          source: "PHYSICAL",
          raw_source: "SWITCHBOT_BLE",
        },
      },
      busy: false,
      devAvailable: true,
      onControlDevice: () => {},
      onCreateMaintenance: async () => true,
      onCompleteMaintenance: () => {},
    }),
  );
  assert.match(physicalOps, /Connected · Physical/);
  assert.match(physicalOps, /LOCKED/);
  assert.match(physicalOps, /monitoring-only/);

  const unavailableHtml = renderToStaticMarkup(
    createElement(OperationsView, {
      role: "ADMIN_PARENT",
      operations: {
        configured: true,
        connected: false,
        mode: "DEGRADED_DISCONNECTED",
        detail: "Disconnected",
        devices: [],
        maintenance: [],
        door_device: {
          ...baseTelemetry,
          connection_status: "unavailable",
          health_state: "DEGRADED",
          lock_state: "UNAVAILABLE",
          last_error_code: "HA_ENTITY_UNAVAILABLE",
          last_error_detail: "Lock entity unavailable",
        },
      },
      busy: false,
      devAvailable: false,
      onControlDevice: () => {},
      onCreateMaintenance: async () => true,
      onCompleteMaintenance: () => {},
    }),
  );
  assert.match(unavailableHtml, /Unavailable/);
  assert.match(unavailableHtml, /Lock entity unavailable/);
  assert.doesNotMatch(unavailableHtml, /Connected · Physical/);
  assert.doesNotMatch(unavailableHtml, /Ready/);

  const reconnectingHtml = renderToStaticMarkup(
    createElement(OperationsView, {
      role: "ADMIN_PARENT",
      operations: {
        configured: true,
        connected: false,
        mode: "DEGRADED_DISCONNECTED",
        detail: "Reconnecting",
        devices: [],
        maintenance: [],
        door_device: {
          ...baseTelemetry,
          connection_status: "reconnecting",
          health_state: "OFFLINE",
          lock_state: "RECONNECTING",
          reconnect_attempts: 3,
          last_error_detail: "Home Assistant WebSocket disconnected",
        },
      },
      busy: false,
      devAvailable: false,
      onControlDevice: () => {},
      onCreateMaintenance: async () => true,
      onCompleteMaintenance: () => {},
    }),
  );
  assert.match(reconnectingHtml, /Reconnecting \(attempt 3\)/);
  assert.match(reconnectingHtml, /Home Assistant WebSocket disconnected/);

  const staleHtml = renderToStaticMarkup(
    createElement(OperationsView, {
      role: "ADMIN_PARENT",
      operations: {
        configured: true,
        connected: true,
        mode: "HOME_ASSISTANT_LIVE",
        detail: "Live",
        devices: [],
        maintenance: [],
        door_device: {
          ...baseTelemetry,
          connection_status: "stale",
          health_state: "DEGRADED",
          stale: true,
          last_error_code: "STALE_EVENT",
        },
      },
      busy: false,
      devAvailable: false,
      onControlDevice: () => {},
      onCreateMaintenance: async () => true,
      onCompleteMaintenance: () => {},
    }),
  );
  assert.match(staleHtml, /Stale state/);

  const unknownHtml = renderToStaticMarkup(
    createElement(OperationsView, {
      role: "ADMIN_PARENT",
      operations: {
        configured: false,
        connected: false,
        mode: "SIMULATOR_FALLBACK",
        detail: "Fallback",
        devices: [],
        maintenance: [],
        door_device: {
          ...baseTelemetry,
          connection_status: "unknown",
          health_state: "DEGRADED",
          lock_state: "UNKNOWN",
          source: "UNKNOWN",
        },
      },
      busy: false,
      devAvailable: false,
      onControlDevice: () => {},
      onCreateMaintenance: async () => true,
      onCompleteMaintenance: () => {},
    }),
  );
  assert.match(unknownHtml, /Unknown/);
});


test("Contextual intelligence UI renders correlation, blocked/overdue steps, exceptions, decisions, & policy controls", async () => {
  const sampleContext = {
    evaluated_at_utc: "2026-12-23T12:00:00Z",
    correlation: {
      correlation_key: "sess-1|OPEN|CHILD_SELF_CONFIRMED",
      active_session_id: "sess-1",
      summary: "Child checked in; awaiting parent arrival confirmation",
      explanation: "Front door opened and child confirmed check-in; parent confirmation required before routine activation.",
      conflicts: [
        {
          code: "ROUTINE_PENDING_PARENT_CONFIRMATION",
          severity: "WARNING",
          summary: "Routine gated pending parent arrival confirmation",
          explanation: "Policy requires explicit PARENT_CONFIRMED verification before routine steps advance.",
          evidence: { session_id: "sess-1" },
        },
      ],
      associated_signals: { door_state: "OPEN", lock_state: "UNLOCKED" },
      duplicate_or_replay_count: 0,
      offline_event_detected: false,
      late_confirmation_detected: false,
    },
    step_statuses: [
      {
        step_id: "step-1",
        step_order: 1,
        title: "Put backpack away",
        verification_mode: "CHILD_REPORTED",
        completed: false,
        verification_status: null,
        blocked: true,
        blocked_reason: "Waiting for parent arrival confirmation before activating or advancing task.",
        depends_on_step_id: null,
        requires_parent_confirmation: true,
        overdue: true,
        overdue_seconds: 600,
        reminder_attempts: 2,
        max_reminders: 3,
      },
    ],
    open_exceptions: [
      {
        id: "exc-1",
        dedup_key: "arrival:unconfirmed:sess-1",
        category: "ARRIVAL",
        code: "UNCONFIRMED_ARRIVAL",
        severity: "WARNING",
        session_id: "sess-1",
        entity_id: "lock.front_door",
        step_id: null,
        reason: "Child checked in; awaiting parent arrival confirmation.",
        evidence: { identity_verified: false },
        recommended_action: "Confirm arrival as parent to verify child identity.",
        status: "OPEN",
        parent_notified: true,
        detected_at_utc: "2026-12-23T12:00:00Z",
        updated_at_utc: "2026-12-23T12:00:00Z",
        resolved_at_utc: null,
        resolved_by: null,
        resolution_note: null,
      },
    ],
    recent_actions: [
      {
        id: "act-1",
        idempotency_key: "req-parent-confirm:sess-1",
        action_type: "REQUEST_PARENT_CONFIRMATION",
        trigger_condition: "arrival_status=CHILD_SELF_CONFIRMED",
        supporting_evidence: { session_id: "sess-1" },
        authorization_policy: "policy.notification_preferences.in_app_alerts",
        session_id: "sess-1",
        step_id: null,
        exception_id: "exc-1",
        status: "PENDING_APPROVAL",
        failure_reason: null,
        created_at_utc: "2026-12-23T12:00:00Z",
        executed_at_utc: null,
        decided_by: null,
      },
    ],
    recent_decisions: [
      {
        id: "dec-1",
        session_id: "sess-1",
        correlation_key: "sess-1|OPEN|CHILD_SELF_CONFIRMED",
        decision_kind: "CONFLICT_DETECTED",
        summary: "Child checked in; awaiting parent arrival confirmation",
        explanation: "Correlated front door event with unconfirmed check-in.",
        evidence: {},
        signals: {},
        outcome: "CONFLICT",
        created_at_utc: "2026-12-23T12:00:00Z",
      },
    ],
    policy: {
      policy_id: "default",
      require_parent_confirm_for_routine: true,
      arrival_confirm_timeout_sec: 300,
      routine_overdue_threshold_sec: 600,
      reminder_interval_sec: 180,
      max_reminders: 3,
      auto_start_routine_on_confirmed_arrival: true,
      auto_escalate_unconfirmed_arrival: true,
      auto_pause_blocked_routine: true,
      allow_automatic_unlock: false,
      notification_preferences: { in_app_alerts: true },
      device_permissions: { allow_automatic_unlock: false },
      emergency_rules: {},
      privacy_mode: "ZERO_TRANSCRIPT",
      session_retention_days: 30,
      updated_at_utc: "2026-12-23T12:00:00Z",
      updated_by: "SYSTEM",
    },
  };

  const homeHtml = renderToStaticMarkup(
    createElement(HomeView, {
      snapshot: null,
      routines: [],
      door: null,
      readiness: null,
      intelligenceContext: sampleContext,
      busy: false,
      onConfirmArrival: () => {},
      onAckEmergency: () => {},
      onDecideAction: () => {},
      onDecideException: () => {},
      onNavigate: () => {},
    }),
  );
  assert.match(homeHtml, /Contextual Intelligence/);
  assert.match(homeHtml, /ROUTINE_PENDING_PARENT_CONFIRMATION|Routine gated pending parent arrival confirmation/);
  assert.match(homeHtml, /REQUEST_PARENT_CONFIRMATION/);
  assert.match(homeHtml, /UNCONFIRMED_ARRIVAL/);

  const routineHtml = renderToStaticMarkup(
    createElement(RoutineView, {
      role: "ADMIN_PARENT",
      snapshot: null,
      routines: [
        {
          id: "routine-demo-arrival",
          name: "Afternoon Arrival",
          active: true,
          steps: [
            {
              id: "step-1",
              routine_id: "routine-demo-arrival",
              step_order: 1,
              title: "Put backpack away",
              prompt_template: "Put your backpack away",
              verification_mode: "CHILD_REPORTED",
              is_blocking: false,
              reminder_interval_sec: 180,
              max_reminders: 3,
            },
          ],
        },
      ],
      intelligenceContext: sampleContext,
      busy: false,
      onPauseSession: () => {},
      onResumeSession: () => {},
      onOverrideStep: () => {},
      onSaveStep: async () => true,
      onSaveStepRule: async () => true,
    }),
  );
  assert.match(routineHtml, /Blocked/);
  assert.match(routineHtml, /Overdue/);
  assert.match(routineHtml, /Reminders: 2\/3/);
  assert.match(routineHtml, /Configure rule/);

  const safetyHtml = renderToStaticMarkup(
    createElement(SafetyView, {
      authSession: {
        authenticated: true,
        account_id: "parent-1",
        username: "parent",
        role: "ADMIN_PARENT",
        totp_enabled: false,
        step_up_valid: true,
        csrf_token: "csrf-123",
      },
      snapshot: null,
      intelligenceContext: sampleContext,
      busy: false,
      onAckEmergency: () => {},
      onClearEmergency: () => {},
      onAuthorizeRecovery: () => {},
      onDecideAction: () => {},
      onDecideException: () => {},
      onStepUp: () => {},
    }),
  );
  assert.match(safetyHtml, /Proactive Exception Engine/);
  assert.match(safetyHtml, /Pending Parent Interventions/);

  const activityHtml = renderToStaticMarkup(
    createElement(ActivityView, {
      authSession: {
        authenticated: true,
        account_id: "parent-1",
        username: "parent",
        role: "ADMIN_PARENT",
        totp_enabled: false,
        step_up_valid: true,
        csrf_token: "csrf-123",
      },
      auditLogs: [],
      liveEvents: [],
      intelligenceContext: sampleContext,
      busy: false,
      onRefresh: () => {},
      onEvaluateIntelligence: () => {},
      onStepUp: () => {},
    }),
  );
  assert.match(activityHtml, /Explainable Intelligence/);
  assert.match(activityHtml, /Evaluate context now/);

  const settingsHtml = renderToStaticMarkup(
    createElement(SettingsView, {
      authSession: {
        authenticated: true,
        account_id: "parent-1",
        username: "parent",
        role: "ADMIN_PARENT",
        totp_enabled: false,
        step_up_valid: true,
        csrf_token: "csrf-123",
      },
      snapshot: null,
      readiness: null,
      accounts: [],
      intelligencePolicy: sampleContext.policy,
      lastBackupResult: null,
      busy: false,
      onStepUp: () => {},
      onExportBackup: () => {},
      onAuthorizeRecovery: () => {},
      onSetupTotp: () => {},
      onCreateAccount: async () => true,
      onUpdatePolicy: async () => true,
      onLogout: () => {},
    }),
  );
  assert.match(settingsHtml, /Auto-unlock locked OFF/);
  assert.match(settingsHtml, /Save household policy/);

  // Verify HomeguardParentApiClient sends CSRF on policy/rule/action/exception mutations
  const requests = [];
  const fakeFetch = async (url, init = {}) => {
    requests.push({ url, method: init.method ?? "GET", headers: init.headers ?? {} });
    if (url.endsWith("/api/v1/auth/login")) {
      return new Response(
        JSON.stringify({
          authenticated: true,
          account_id: "p1",
          username: "parent",
          role: "ADMIN_PARENT",
          totp_enabled: false,
          step_up_valid: true,
          csrf_token: "csrf-intel-xyz",
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response(JSON.stringify(sampleContext), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  };
  const client = new HomeguardParentApiClient(fakeFetch, "");
  await client.login("parent", "pw");
  await client.getIntelligenceContext();
  await client.updateHouseholdPolicy({ require_parent_confirm_for_routine: true });
  await client.upsertStepRule("step-2", {
    depends_on_step_id: "step-1",
    requires_parent_confirmation: false,
    overdue_after_sec: 600,
    condition_type: "PREREQUISITE_COMPLETED",
  });
  await client.decideOrchestratedAction("act-1", "APPROVE");
  await client.decideHouseholdException("exc-1", "RESOLVED");

  const putPolicy = requests.find((r) => r.url.endsWith("/api/v1/intelligence/policies") && r.method === "PUT");
  const putRule = requests.find((r) => r.url.endsWith("/api/v1/intelligence/steps/step-2/rule"));
  const postAction = requests.find((r) => r.url.endsWith("/api/v1/intelligence/actions/act-1/decide"));
  const postExc = requests.find((r) => r.url.endsWith("/api/v1/intelligence/exceptions/exc-1/decide"));
  assert.equal(putPolicy?.headers?.["X-CSRF-Token"], "csrf-intel-xyz");
  assert.equal(putRule?.headers?.["X-CSRF-Token"], "csrf-intel-xyz");
  assert.equal(postAction?.headers?.["X-CSRF-Token"], "csrf-intel-xyz");
  assert.equal(postExc?.headers?.["X-CSRF-Token"], "csrf-intel-xyz");
});


test("SignInView renders Try Demo button without credentials and HomeguardParentApiClient dispatches demo endpoints", async () => {
  let demoClicked = false;
  const html = renderToStaticMarkup(
    createElement(SignInView, {
      busy: false,
      error: null,
      devAvailable: false,
      onLogin: () => {},
      onStartDemo: () => {
        demoClicked = true;
      },
    }),
  );
  assert.match(html, /Try Demo/);
  assert.match(html, /Explore how intelligent household management works/);
  assert.equal(demoClicked, false);

  const calls = [];
  const sampleCtx = {
    evaluated_at_utc: "2026-12-23T12:00:00Z",
    correlation: {
      correlation_key: "demo",
      active_session_id: "sess-demo-1",
      summary: "Simulated door opened",
      explanation: "Demo explanation",
      conflicts: [],
      associated_signals: {},
      duplicate_or_replay_count: 0,
      offline_event_detected: false,
      late_confirmation_detected: false,
    },
    step_statuses: [],
    open_exceptions: [],
    recent_actions: [],
    recent_decisions: [],
    policy: {
      policy_id: "default",
      require_parent_confirm_for_routine: false,
      arrival_confirm_timeout_sec: 300,
      routine_overdue_threshold_sec: 120,
      reminder_interval_sec: 180,
      max_reminders: 3,
      auto_start_routine_on_confirmed_arrival: true,
      auto_escalate_unconfirmed_arrival: true,
      auto_pause_blocked_routine: true,
      allow_automatic_unlock: false,
      notification_preferences: {},
      device_permissions: {},
      emergency_rules: {},
      privacy_mode: "ZERO_TRANSCRIPT",
      session_retention_days: 30,
      updated_at_utc: "2026-12-23T12:00:00Z",
      updated_by: "SYSTEM",
    },
  };
  const fakeFetch = async (url, init = {}) => {
    calls.push({ url, method: init.method ?? "GET", headers: init.headers ?? {}, body: init.body });
    if (url.endsWith("/api/v1/auth/demo") || url.endsWith("/api/v1/auth/demo/reset")) {
      return new Response(
        JSON.stringify({
          authenticated: true,
          account_id: "demo-acct-1",
          username: "demo-parent",
          role: "ADMIN_PARENT",
          csrf_token: "csrf-demo-99",
          step_up_valid: true,
          totp_enabled: false,
          totp_required: false,
          totp_enrollment_pending: false,
          caregiver_accounts_enabled: true,
          is_demo: true,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    }
    return new Response(
      JSON.stringify({ action: "simulate_door_open", message: "ok", context: sampleCtx }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    );
  };

  const client = new HomeguardParentApiClient(fakeFetch, "");
  const sess = await client.startDemoSession();
  assert.equal(sess.is_demo, true);
  assert.equal(client.getCsrfToken(), "csrf-demo-99");
  await client.runPublicDemoAction("simulate_door_open");
  await client.resetDemoSession();

  assert.equal(calls[0].url, "/api/v1/auth/demo");
  assert.equal(calls[0].method, "POST");
  assert.equal(calls[1].url, "/api/v1/demo/actions");
  assert.equal(calls[1].headers["X-CSRF-Token"], "csrf-demo-99");
  assert.equal(calls[2].url, "/api/v1/auth/demo/reset");
  assert.equal(calls[2].headers["X-CSRF-Token"], "csrf-demo-99");
});

test("SmartHomeView renders room groups, lighting controls, offline alert, & SmartHome API client enforces CSRF", async () => {
  const sampleOverview = {
    providers: [
      {
        provider: "HOME_ASSISTANT",
        configured: true,
        connected: true,
        mode: "HOME_ASSISTANT_LIVE",
        detail: "Connected locally; discovered 2 entities.",
      },
      {
        provider: "MATTER",
        configured: false,
        connected: false,
        mode: "UNCONFIGURED",
        detail: "Local Matter WebSocket server URL not configured.",
      },
    ],
    devices: [
      {
        id: "dev-hallway",
        external_entity_id: "light.hallway_ceiling",
        name: "Hallway Ceiling Light",
        room: "Hallway",
        device_type: "LIGHT",
        provider: "SIMULATOR",
        capabilities: ["on_off", "brightness", "color_temp"],
        online: true,
        power_state: "on",
        brightness_pct: 85,
        color_temp_kelvin: 3500,
        attributes: {},
        parent_controllable: true,
        caregiver_controllable: false,
        automation_allowed: true,
        manual_override_active: true,
        manual_override_until_utc: null,
        consecutive_failures: 0,
        last_error_code: null,
        last_error_detail: null,
        last_communicated_utc: "2026-12-23T08:00:00Z",
        updated_at_utc: "2026-12-23T08:00:00Z",
      },
      {
        id: "dev-bedroom-plug",
        external_entity_id: "plug.bedroom_lamp",
        name: "Bedroom Night Plug",
        room: "Bedroom",
        device_type: "PLUG",
        provider: "MATTER",
        capabilities: ["on_off"],
        online: false,
        power_state: "unavailable",
        brightness_pct: null,
        color_temp_kelvin: null,
        attributes: {},
        parent_controllable: true,
        caregiver_controllable: false,
        automation_allowed: true,
        manual_override_active: false,
        manual_override_until_utc: null,
        consecutive_failures: 3,
        last_error_code: "MATTER_UNREACHABLE",
        last_error_detail: "WebSocket connection refused",
        last_communicated_utc: "2026-12-23T07:50:00Z",
        updated_at_utc: "2026-12-23T07:50:00Z",
      },
    ],
    rooms: [
      {
        room: "Hallway",
        devices: [],
        lights_total: 1,
        lights_on: 1,
        online_count: 1,
        permission: {
          room: "Hallway",
          automation_enabled: true,
          caregiver_control_allowed: false,
          max_brightness_pct: 90,
          emergency_override_allowed: true,
          updated_at_utc: "2026-12-23T08:00:00Z",
          updated_by: "parent-1",
        },
      },
      {
        room: "Bedroom",
        devices: [],
        lights_total: 0,
        lights_on: 0,
        online_count: 0,
        permission: {
          room: "Bedroom",
          automation_enabled: true,
          caregiver_control_allowed: false,
          max_brightness_pct: 60,
          emergency_override_allowed: true,
          updated_at_utc: "2026-12-23T08:00:00Z",
          updated_by: "parent-1",
        },
      },
    ],
    automations: [
      {
        id: "auto-child-arrival-hallway",
        name: "Child arrival hallway lighting",
        trigger_type: "CHILD_ARRIVAL",
        target_room: "Hallway",
        target_device_id: null,
        action_payload: { action: "turn_on", brightness_pct: 85 },
        enabled: true,
        respect_manual_override: true,
        updated_at_utc: "2026-12-23T08:00:00Z",
        updated_by: "parent-1",
      },
    ],
    recent_events: [
      {
        id: "sdev-1",
        device_id: "dev-hallway",
        event_type: "COMMAND_EXECUTED",
        source: "PARENT",
        summary: "Hallway Ceiling Light set to 85%.",
        details: {},
        outcome: "OK",
        created_at_utc: "2026-12-23T08:00:00Z",
      },
    ],
    offline_devices: [],
  };
  sampleOverview.rooms[0].devices = [sampleOverview.devices[0]];
  sampleOverview.rooms[1].devices = [sampleOverview.devices[1]];
  sampleOverview.offline_devices = [sampleOverview.devices[1]];

  const html = renderToStaticMarkup(
    createElement(SmartHomeView, {
      role: "ADMIN_PARENT",
      overview: sampleOverview,
      busy: false,
      onSyncDevices: async () => true,
      onCommandDevice: async () => true,
      onControlRoomLighting: async () => true,
      onClearManualOverride: async () => true,
      onUpdateDevicePermissions: async () => true,
      onUpdateRoomPermissions: async () => true,
      onToggleAutomationRule: async () => true,
      onTriggerAutomation: async () => true,
      onRegisterDevice: async () => true,
    }),
  );

  assert.match(html, /Smart Home Control Centre/);
  assert.match(html, /Hallway Ceiling Light/);
  assert.match(html, /Turn off/);
  assert.match(html, /Manual parent override active/);
  assert.match(html, /Resume scheduled automation/);
  assert.match(html, /Bedroom Night Plug/);
  assert.match(html, /Device unreachable\./);
  assert.match(html, /Command backoff active/);
  assert.match(html, /Child arrival hallway lighting/);
  assert.match(html, /Hallway Ceiling Light set to 85%\./);

  const htmlWithHa = renderToStaticMarkup(
    createElement(SmartHomeView, {
      role: "ADMIN_PARENT",
      overview: sampleOverview,
      haIntegration: {
        configured: true,
        connection_status: "CONNECTED",
        connected: true,
        ws_active: true,
        instance_url: "http://192.168.64.3:80",
        ha_version: "2026.12.3",
        location_name: "Home",
        available_device_count: 3,
        total_entity_count: 3,
        discovered_entities: [],
        relevant_sensors: [],
        climates: [
          {
            entity_id: "climate.living_room_ac",
            friendly_name: "PIANO_ROOM",
            state: "heat",
            hvac_action: "heating",
            current_temperature: 22,
            target_temperature: 21,
            min_temp: 7,
            max_temp: 35,
            target_temp_step: 1,
            temperature_unit: "°C",
            hvac_modes: ["cool", "heat", "off"],
            fan_mode: "Auto",
            fan_modes: ["Auto", "Quiet"],
            swing_mode: "3D",
            swing_modes: ["Off", "3D"],
            humidity_pct: 45,
            outside_temperature: 9,
            power_kw: 0.21,
            energy_kwh_today: 1.6,
            paired_power_switch_id: "switch.living_room_ac_power",
            online: true,
            allowlisted: true,
            last_updated_utc: "2026-12-25T03:00:00Z",
            room: "Piano Room",
            source: "HOME_ASSISTANT",
          },
        ],
        switches: [
          {
            entity_id: "switch.living_room_ac_power",
            friendly_name: "PIANO_ROOM Power",
            state: "on",
            online: true,
            device_class: null,
            is_meross_candidate: false,
            allowlisted: true,
            power_kw: 0.21,
            energy_kwh_today: 1.6,
            last_updated_utc: "2026-12-25T03:00:00Z",
            room: "Piano Room",
            source: "HOME_ASSISTANT",
          },
        ],
        rooms: [
          {
            room: "Piano Room",
            climate_ids: ["climate.living_room_ac"],
            switch_ids: ["switch.living_room_ac_power"],
            light_ids: [],
            sensor_ids: [],
            temperature_c: 22,
            humidity_pct: 45,
            power_kw: 0.21,
            energy_kwh_today: 1.6,
          },
        ],
        environment: {
          total_power_kw: 0.21,
          total_energy_kwh_today: 1.6,
          meross_signal_strength_pct: null,
          weather_state: "rainy",
          weather_temperature_c: 7.4,
          weather_humidity_pct: 73,
          backup_manager_state: "idle",
        },
        recent_events: [],
        last_event_received: null,
        last_successful_connection_utc: "2026-12-25T03:00:00Z",
        last_sync_at_utc: "2026-12-25T03:00:00Z",
        last_error_code: null,
        last_error_detail: null,
        reconnect_attempts: 0,
        lock_monitoring_only: true,
      },
      busy: false,
      onSyncDevices: async () => true,
      onCommandDevice: async () => true,
      onControlRoomLighting: async () => true,
      onClearManualOverride: async () => true,
      onUpdateDevicePermissions: async () => true,
      onUpdateRoomPermissions: async () => true,
      onToggleAutomationRule: async () => true,
      onTriggerAutomation: async () => true,
      onRegisterDevice: async () => true,
      onAllowlistHaSwitch: async () => {},
      onControlHaSwitch: async () => {},
      onAllowlistHaEntity: async () => {},
      onControlHaClimate: async () => {},
      onControlHaLight: async () => {},
      onControlHaCamera: async () => {},
    }),
  );
  assert.match(htmlWithHa, /AC Units/);
  assert.match(htmlWithHa, /Room: Piano Room/);
  assert.match(htmlWithHa, /Set °C/);
  assert.match(htmlWithHa, /Turn OFF/);
  assert.match(htmlWithHa, /Details/);
  assert.match(htmlWithHa, /0\.21 kW/);

  const calls = [];
  const fakeFetch = async (url, init = {}) => {
    calls.push({ url, method: init.method ?? "GET", headers: init.headers ?? {}, body: init.body });
    if (url.endsWith("/api/v1/auth/demo")) {
      return new Response(
        JSON.stringify({
          authenticated: true,
          account_id: "demo-acct-1",
          username: "demo-parent",
          role: "ADMIN_PARENT",
          csrf_token: "csrf-sh-1",
          step_up_valid: true,
          totp_enabled: false,
          totp_required: false,
          totp_enrollment_pending: false,
          caregiver_accounts_enabled: true,
          is_demo: true,
        }),
        { status: 200 },
      );
    }
    if (url.endsWith("/api/v1/smart-home/overview?sync=false")) {
      return new Response(JSON.stringify(sampleOverview), { status: 200 });
    }
    return new Response(
      JSON.stringify({
        device: sampleOverview.devices[0],
        room: "Hallway",
        updated: [sampleOverview.devices[0]],
        errors: [],
        overview: sampleOverview,
      }),
      { status: 200 },
    );
  };

  const client = new HomeguardParentApiClient(fakeFetch, "");
  await client.startDemoSession();
  await client.getSmartHomeOverview(false);
  await client.commandSmartDevice("dev-hallway", { action: "set_brightness", brightness_pct: 60 });
  await client.controlRoomLighting("Hallway", { action: "turn_off" });
  await client.updateSmartAutomationRule("auto-child-arrival-hallway", { enabled: false });

  assert.equal(calls[1].url, "/api/v1/smart-home/overview?sync=false");
  assert.equal(calls[2].url, "/api/v1/smart-home/devices/dev-hallway/command");
  assert.equal(calls[2].headers["X-CSRF-Token"], "csrf-sh-1");
  assert.equal(calls[3].url, "/api/v1/smart-home/rooms/Hallway/lighting");
  assert.equal(calls[3].headers["X-CSRF-Token"], "csrf-sh-1");
  assert.equal(calls[4].method, "PUT");
  assert.equal(calls[4].headers["X-CSRF-Token"], "csrf-sh-1");
});

test("ProductExperienceView renders embedded video walkthrough, 6 chapters, 7 hardware guides, & architecture loop", () => {
  const html = renderToStaticMarkup(
    createElement(ProductExperienceView, {
      isAuthenticated: true,
      busy: false,
      onNavigateTab: () => {},
    }),
  );

  assert.match(html, /EXPLORE HOMEGUARD AI/);
  assert.match(
    html,
    /Discover how intelligent hardware, household intelligence and automation work together\./,
  );
  assert.match(html, /src="\/media\/homeguard-walkthrough\.mp4"/);
  assert.match(html, /Play Walkthrough/);
  assert.match(html, /Replay CHAPTER 01/);
  assert.match(html, /Continue to Next Chapter/);

  // All 6 chapters present
  assert.equal(WALKTHROUGH_CHAPTERS.length, 6);
  for (const ch of WALKTHROUGH_CHAPTERS) {
    assert.ok(html.includes(ch.chapterNumber), `missing ${ch.chapterNumber}`);
    assert.ok(html.includes(ch.title.replaceAll("&", "&amp;")), `missing ${ch.title}`);
  }

  // All 7 hardware categories present & 7 guide subsections rendered
  assert.equal(HARDWARE_GUIDES.length, 7);
  for (const hw of HARDWARE_GUIDES) {
    assert.ok(html.includes(hw.label), `missing hardware tab ${hw.label}`);
  }
  assert.match(html, /1\. Required hardware/);
  assert.match(html, /2\. Physical installation/);
  assert.match(html, /3\. Network requirements/);
  assert.match(html, /4\. Pairing procedure/);
  assert.match(html, /5\. HOMEGUARD configuration/);
  assert.match(html, /6\. Connection verification checklist/);
  assert.match(html, /7\. Troubleshooting/);

  // Architecture pipeline nodes present
  assert.match(html, /Physical Devices/);
  assert.match(html, /Home Assistant \/ Integration Gateway/);
  assert.match(html, /HOMEGUARD Backend/);
  assert.match(html, /Intelligence Engine/);
  assert.match(html, /Automation Execution/);
  assert.match(html, /Physical Devices \(Closed Loop\)/);

  // Sub-navigation entries
  for (const label of [
    "Product Overview",
    "Watch Walkthrough",
    "Hardware Integration",
    "Smart Home Capabilities",
    "Architecture",
    "Security &amp; Privacy",
  ]) {
    assert.ok(html.includes(label), `missing subnav ${label}`);
  }

  // Pre-login SignInView entry point exposes Product Experience alongside Try Demo
  const signInHtml = renderToStaticMarkup(
    createElement(SignInView, {
      busy: false,
      error: null,
      devAvailable: true,
      onLogin: () => {},
      onStartDemo: () => {},
      onOpenProductExperience: () => {},
    }),
  );
  assert.match(signInHtml, /Product Experience/);
});

test("Browserslist resolves project-local .browserslistrc and vite config sets BROWSERSLIST_ROOT_PATH", async () => {
  const { createRequire } = await import("node:module");
  const { existsSync } = await import("node:fs");
  const { dirname, resolve } = await import("node:path");
  const { fileURLToPath } = await import("node:url");

  const here = dirname(fileURLToPath(import.meta.url));
  const frontendRoot = resolve(here, "..");
  const rcPath = resolve(frontendRoot, ".browserslistrc");
  assert.equal(existsSync(rcPath), true);

  const viteCfg = readFileSync(resolve(frontendRoot, "vite.config.ts"), "utf8");
  assert.match(viteCfg, /BROWSERSLIST_ROOT_PATH/);

  const req = createRequire(resolve(frontendRoot, "package.json"));
  const browserslist = req("browserslist");
  assert.equal(browserslist.findConfigFile(resolve(frontendRoot, "src")), rcPath);
  const targets = browserslist(undefined, { path: resolve(frontendRoot, "src") });
  assert.ok(Array.isArray(targets) && targets.length > 0);
});

test("HomeAssistantSection renders VM status, entities, sensors, & lifecycle controls", async () => {
  const html = renderToStaticMarkup(
    createElement(HomeAssistantSection, {
      role: "ADMIN_PARENT",
      haIntegration: {
        configured: true,
        connection_status: "CONNECTED",
        connected: true,
        ws_active: true,
        instance_url: "http://192.168.64.3:80",
        ha_version: "2026.12.3",
        location_name: "Home VM",
        available_device_count: 3,
        total_entity_count: 4,
        discovered_entities: [
          {
            entity_id: "binary_sensor.front_door_contact",
            domain: "binary_sensor",
            category: "DOOR",
            friendly_name: "Front Door",
            state: "off",
            available: true,
            device_class: "door",
            unit_of_measurement: null,
            last_updated_utc: "2026-12-24T02:10:00Z",
          },
          {
            entity_id: "binary_sensor.hallway_motion",
            domain: "binary_sensor",
            category: "MOTION",
            friendly_name: "Hallway Motion",
            state: "on",
            available: true,
            device_class: "motion",
            unit_of_measurement: null,
            last_updated_utc: "2026-12-24T02:10:05Z",
          },
        ],
        relevant_sensors: [
          {
            entity_id: "binary_sensor.front_door_contact",
            domain: "binary_sensor",
            category: "DOOR",
            friendly_name: "Front Door",
            state: "off",
            available: true,
            device_class: "door",
            unit_of_measurement: null,
            last_updated_utc: "2026-12-24T02:10:00Z",
          },
          {
            entity_id: "binary_sensor.hallway_motion",
            domain: "binary_sensor",
            category: "MOTION",
            friendly_name: "Hallway Motion",
            state: "on",
            available: true,
            device_class: "motion",
            unit_of_measurement: null,
            last_updated_utc: "2026-12-24T02:10:05Z",
          },
        ],
        switches: [
          {
            entity_id: "switch.living_room_living_room_lamp_0",
            friendly_name: "Living room lamp 0",
            state: "on",
            online: true,
            device_class: "outlet",
            is_meross_candidate: true,
            allowlisted: true,
            last_updated_utc: "2026-12-24T02:10:00Z",
          },
        ],
        climates: [
          {
            entity_id: "climate.living_room_ac",
            friendly_name: "PIANO_ROOM",
            state: "heat",
            hvac_action: "heating",
            current_temperature: 21,
            target_temperature: 20,
            min_temp: 7,
            max_temp: 35,
            target_temp_step: 1,
            temperature_unit: "°C",
            hvac_modes: ["fan_only", "dry", "cool", "heat", "heat_cool", "off"],
            fan_mode: "1",
            fan_modes: ["Auto", "Quiet", "1", "2"],
            swing_mode: "3D",
            swing_modes: ["Off", "3D"],
            humidity_pct: 30,
            outside_temperature: 9.5,
            power_kw: 0.21,
            energy_kwh_today: 2.2,
            paired_power_switch_id: "switch.living_room_ac_power",
            online: true,
            allowlisted: true,
            last_updated_utc: "2026-12-24T02:10:00Z",
            source: "HOME_ASSISTANT",
          },
        ],
        lights: [
          {
            entity_id: "light.living_room_living_room_lamp_dnd",
            friendly_name: "Living room lamp Dnd",
            state: "on",
            online: true,
            brightness_pct: null,
            color_mode: "onoff",
            supported_color_modes: ["onoff"],
            allowlisted: false,
            last_updated_utc: "2026-12-24T02:10:00Z",
            room: "Living Room",
            supports_brightness: false,
            supports_color_temp: false,
            supports_color: false,
            source: "HOME_ASSISTANT",
          },
          {
            entity_id: "light.hall_ceiling_rgb",
            friendly_name: "Hallway Ceiling Light",
            state: "on",
            online: true,
            brightness_pct: 75,
            color_mode: "rgb",
            supported_color_modes: ["color_temp", "rgb"],
            allowlisted: true,
            last_updated_utc: "2026-12-24T02:10:00Z",
            room: "Hallway",
            supports_brightness: true,
            supports_color_temp: true,
            supports_color: true,
            min_color_temp_kelvin: 2200,
            max_color_temp_kelvin: 6000,
            color_temp_kelvin: 3500,
            rgb_color: [255, 200, 120],
            source: "HOME_ASSISTANT",
          },
        ],
        weather: {
          entity_id: "weather.home",
          friendly_name: "Home",
          state: "partlycloudy",
          temperature: 7.4,
          temperature_unit: "°C",
          humidity_pct: 73,
          pressure: 1024,
          pressure_unit: "hPa",
          wind_speed: 9,
          wind_speed_unit: "km/h",
          wind_bearing: 76,
          uv_index: 0,
          cloud_coverage: 25,
          dew_point: 2.8,
          attribution: "met.no",
          supported_features: 3,
          supports_daily_forecast: true,
          supports_hourly_forecast: true,
          daily_forecast: [
            { datetime: "2026-12-25T03:00:00+00:00", condition: "rainy", templow: 4, temperature: 7.1 },
          ],
          hourly_forecast: [],
          online: true,
          last_updated_utc: "2026-12-24T02:10:00Z",
        },
        rooms: [
          {
            room: "Living Room",
            climate_ids: [],
            switch_ids: ["switch.living_room_living_room_lamp_0"],
            light_ids: ["light.living_room_living_room_lamp_dnd"],
            sensor_ids: [],
            temperature_c: null,
            humidity_pct: null,
            power_kw: null,
            energy_kwh_today: null,
          },
          {
            room: "Piano Room",
            climate_ids: ["climate.living_room_ac"],
            switch_ids: [],
            light_ids: [],
            sensor_ids: [],
            temperature_c: 21,
            humidity_pct: 30,
            power_kw: 0.21,
            energy_kwh_today: 2.2,
          },
          {
            room: "Hallway",
            climate_ids: [],
            switch_ids: [],
            light_ids: ["light.hall_ceiling_rgb"],
            sensor_ids: [],
            temperature_c: null,
            humidity_pct: null,
            power_kw: null,
            energy_kwh_today: null,
          },
        ],
        environment: {
          total_power_kw: 0.56,
          total_energy_kwh_today: 6.3,
          meross_signal_strength_pct: 100,
          weather_state: "partlycloudy",
          weather_temperature_c: 7.4,
          weather_humidity_pct: 73,
          backup_manager_state: "idle",
        },
        meross_entity_id: "switch.living_room_living_room_lamp_0",
        allowed_switch_entity_ids: ["switch.living_room_living_room_lamp_0"],
        allowed_entity_ids: [
          "switch.living_room_living_room_lamp_0",
          "climate.living_room_ac",
          "light.hall_ceiling_rgb",
        ],
        recent_events: [
          {
            id: "ctx-1",
            dedup_key: "k-1",
            event_type: "HA_MOTION_DETECTED",
            entity_id: "binary_sensor.hallway_motion",
            domain: "binary_sensor",
            category: "MOTION",
            friendly_name: "Hallway Motion",
            previous_state: "off",
            current_state: "on",
            available: true,
            occurred_at_utc: "2026-12-24T02:10:05Z",
            source: "HOME_ASSISTANT_WS",
            monitoring_only: true,
          },
        ],
        last_event_received: {
          id: "ctx-1",
          dedup_key: "k-1",
          event_type: "HA_MOTION_DETECTED",
          entity_id: "binary_sensor.hallway_motion",
          domain: "binary_sensor",
          category: "MOTION",
          friendly_name: "Hallway Motion",
          previous_state: "off",
          current_state: "on",
          available: true,
          occurred_at_utc: "2026-12-24T02:10:05Z",
          source: "HOME_ASSISTANT_WS",
          monitoring_only: true,
        },
        last_successful_connection_utc: "2026-12-24T02:10:00Z",
        last_sync_at_utc: "2026-12-24T02:10:00Z",
        last_error_code: null,
        last_error_detail: null,
        reconnect_attempts: 0,
        lock_monitoring_only: true,
      },
      busy: false,
      onConnect: () => {},
      onTestConnection: () => {},
      onSyncEntities: () => {},
      onDisconnect: () => {},
      onAllowlistSwitch: () => {},
      onControlSwitch: () => {},
      onAllowlistEntity: () => {},
      onControlClimate: () => {},
      onControlLight: () => {},
    }),
  );

  assert.match(html, /http:\/\/192\.168\.64\.3:80/);
  assert.match(html, /WebSocket Live/);
  assert.match(html, /3 of 4 discovered entities/);
  assert.match(html, /HA_MOTION_DETECTED/);
  assert.match(html, /Test connection/);
  assert.match(html, /Synchronize entities/);
  assert.match(html, /Physical Smart Switches/);
  assert.match(html, /Living room lamp 0/);
  assert.match(html, /Meross Outlet/);
  assert.match(html, /Turn OFF/);
  assert.match(html, /Room: Piano Room/);
  assert.match(html, /PIANO_ROOM/);
  assert.match(html, /Set °C/);
  assert.match(html, /All Categories/);
  assert.match(html, /0\.56 kW/);
  assert.match(html, /6\.30 kWh/);
  assert.match(html, /12-25: rainy/);
  assert.match(html, /Living room lamp Dnd/);
  assert.match(html, /Set Color/);
  assert.doesNotMatch(html, /Entry Porch Camera|RoboVac|camera\.entry_porch_cam/i);

  const calls = [];
  const client = new HomeguardParentApiClient(
    async (input, init) => {
      calls.push({
        url: String(input),
        method: init?.method ?? "GET",
        csrf: new Headers(init?.headers).get("X-CSRF-Token"),
      });
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    },
    "http://127.0.0.1:8443",
  );
  client.setCsrfToken("csrf-ha");
  await client.getHomeAssistantStatus();
  await client.getHomeAssistantEvents();
  await client.testHomeAssistantConnection();
  await client.connectHomeAssistant();
  await client.syncHomeAssistantEntities();
  await client.disconnectHomeAssistant();
  await client.listHomeAssistantSwitches(true);
  await client.allowlistHomeAssistantSwitch("switch.living_room_living_room_lamp_0", true);
  await client.controlHomeAssistantSwitch("switch.living_room_living_room_lamp_0", "toggle");
  await client.allowlistHomeAssistantEntity("climate.living_room_ac", true);
  await client.controlHomeAssistantClimate("climate.living_room_ac", {
    action: "set_temperature",
    temperature: 22,
  });
  await client.controlHomeAssistantLight("light.hall_ceiling_rgb", {
    action: "turn_on",
    brightness_pct: 60,
    color_temp_kelvin: 3000,
    rgb_color: [100, 150, 255],
  });

  assert.match(calls[0].url, /\/api\/integrations\/home-assistant\/status$/);
  assert.match(calls[1].url, /\/api\/integrations\/home-assistant\/events$/);
  assert.equal(calls[2].csrf, "csrf-ha");
  assert.match(calls[2].url, /\/api\/integrations\/home-assistant\/test$/);
  assert.match(calls[3].url, /\/api\/integrations\/home-assistant\/connect$/);
  assert.match(calls[4].url, /\/api\/integrations\/home-assistant\/sync$/);
  assert.match(calls[5].url, /\/api\/integrations\/home-assistant\/disconnect$/);
  assert.match(calls[6].url, /\/api\/integrations\/home-assistant\/switches\?sync=true$/);
  assert.equal(calls[7].csrf, "csrf-ha");
  assert.equal(calls[8].csrf, "csrf-ha");
  assert.match(calls[8].url, /\/switches\/switch\.living_room_living_room_lamp_0\/control$/);
  assert.equal(calls[9].csrf, "csrf-ha");
  assert.match(calls[9].url, /\/entities\/climate\.living_room_ac\/allowlist$/);
  assert.equal(calls[10].csrf, "csrf-ha");
  assert.match(calls[10].url, /\/climate\/climate\.living_room_ac\/control$/);
  assert.equal(calls[11].csrf, "csrf-ha");
  assert.match(calls[11].url, /\/lights\/light\.hall_ceiling_rgb\/control$/);
});

test("IntelligenceHubView renders all sections and API client sends CSRF hub requests", async () => {
  const html = renderToStaticMarkup(
    createElement(IntelligenceHubView, {
      role: "ADMIN_PARENT",
      gmailStatus: {
        oauth_configured: true,
        required_scope: "https://www.googleapis.com/auth/gmail.readonly",
        redirect_uri: "http://127.0.0.1:5173/api/integrations/gmail/callback",
        setup_requirements: [],
        status: "CONNECTED",
        granted_scope: "https://www.googleapis.com/auth/gmail.readonly",
        token_expires_at_utc: "2026-12-24T12:00:00Z",
        account_hint: "guardhome76@gmail.com",
        last_sync_at_utc: "2026-12-24T04:00:00Z",
        last_sync_status: "history_incremental_1_processed",
        last_error_code: null,
        authorize_trusted_content_retrieval: true,
        content_retrieval_note: "Trusted-sender in-memory body extraction authorized",
      },
      overview: {
        generated_at_utc: "2026-12-24T04:00:00Z",
        timezone_name: "Asia/Tokyo",
        local_date: "2026-12-24",
        counts: {
          upcoming_birthdays: 1,
          upcoming_deadlines: 2,
          upcoming_appointments: 1,
          overdue_tasks: 1,
          pending_confirmations: 1,
          conflicts: 1,
          gmail_extractions: 1,
        },
        briefing: {
          greeting: "GOOD MORNING!",
          generated_at_utc: "2026-12-24T04:00:00Z",
          local_date: "2026-12-24",
          timezone_name: "Asia/Tokyo",
          upcoming_deadlines_count: 2,
          appointments_tomorrow_count: 1,
          birthdays_soon_count: 1,
          pending_confirmations_count: 1,
          overdue_tasks_count: 1,
          highlights: ["2 upcoming deadline(s).", "1 birthday(s) soon."],
          priority_insight: "Two deadlines share 2026-12-27; complete the earlier one today.",
          recommendations: ["Two deadlines share 2026-12-27; complete the earlier one today."],
        },
        coming_up: [
          {
            id: "ext-1",
            source_type: "GMAIL",
            source_reference: "gmail:m-1",
            record_type: "DEADLINE",
            title: "Science Project Due",
            description: "Submit solar system project",
            event_date_local: "2026-12-27",
            event_time_local: "16:00",
            days_remaining: 3,
            priority: "HIGH",
            verification_status: "CONFIRMED",
            confirmed: true,
          },
        ],
        deadlines: [
          {
            id: "ext-1",
            source_type: "GMAIL",
            source_reference: "gmail:m-1",
            record_type: "DEADLINE",
            title: "Science Project Due",
            description: "Submit solar system project",
            deadline_local: "2026-12-27",
            event_time_local: "16:00",
            days_remaining: 3,
            bucket: "DUE_THIS_WEEK",
            priority: "HIGH",
            verification_status: "CONFIRMED",
            confirmed: true,
          },
        ],
        conflicts: [
          {
            date_local: "2026-12-27",
            severity: "WARN",
            item_ids: ["ext-1", "ext-2"],
            item_titles: ["Science Project Due", "Tuition Payment"],
            reason: "2 deadlines share 2026-12-27.",
            recommendation: "Complete Science Project Due earlier.",
          },
        ],
        birthdays: [
          {
            id: "b-1",
            title: "Mother's Birthday",
            person_label: "Mother",
            date_mm_dd: "12-28",
            next_occurrence_local: "2026-12-28",
            days_remaining: 4,
            is_today: false,
            is_this_week: true,
            is_this_month: true,
            recurring_annual: true,
            confirmed: true,
            source_type: "HOUSEHOLD",
            source_reference: "household:b-1",
            preparation_suggestion:
              "Mother's birthday is in 4 days. Would you like to create a preparation reminder?",
          },
        ],
        pending_confirmations: [
          {
            id: "ext-2",
            dedup_fingerprint: "fp-2",
            source_type: "GMAIL",
            source_reference: "gmail:m-2",
            gmail_message_id: "m-2",
            sender: "school@oakwood.edu",
            sender_verified: true,
            title: "Field Trip Form",
            description: "Due next Friday",
            record_type: "DEADLINE",
            event_category: "DEADLINE",
            event_date_local: "2027-01-01",
            event_time_local: null,
            deadline_local: "2027-01-01",
            date_uncertain: true,
            ambiguity_reason: "Relative weekday 'next Friday' resolved using message timestamp.",
            priority: "HIGH",
            confidence: 0.85,
            verification_status: "PENDING_CONFIRMATION",
            converted_target_type: null,
            converted_target_id: null,
            created_at_utc: "2026-12-24T04:00:00Z",
            updated_at_utc: "2026-12-24T04:00:00Z",
            reviewed_at_utc: null,
          },
        ],
        gmail_extractions: [],
        confirmed_items: [],
        household_context: { connected: true, connection_status: "CONNECTED", available_device_count: 3 },
        reminder_preferences: {
          account_id: "acct-1",
          deadline_lead_hours: 24,
          birthday_lead_days: 7,
          appointment_lead_hours: 12,
          overdue_alerts_enabled: true,
          birthday_prep_suggestions_enabled: true,
          email_notifications_enabled: false,
          quiet_hours_start_hhmm: "21:30",
          quiet_hours_end_hhmm: "07:00",
          updated_at_utc: "2026-12-24T04:00:00Z",
        },
        active_reminders: [],
      },
      busy: false,
      onRefresh: () => {},
      onSyncGmail: () => {},
      onApproveCandidate: () => {},
      onRejectCandidate: () => {},
      onEditItem: async () => true,
      onSaveReminderPreferences: async () => true,
      onEvaluateReminders: () => {},
    }),
  );

  assert.match(html, /Unified Intelligence Hub/);
  assert.match(html, /GOOD MORNING!/);
  assert.match(html, /Science Project Due/);
  assert.match(html, /Mother/);
  assert.match(html, /Field Trip Form/);
  assert.match(html, /Approve to Calendar/);
  assert.match(html, /Convert to Task/);

  const calls = [];
  const client = new HomeguardParentApiClient(
    async (input, init) => {
      calls.push({
        url: String(input),
        method: init?.method ?? "GET",
        csrf: new Headers(init?.headers).get("X-CSRF-Token"),
      });
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    },
    "http://127.0.0.1:8443",
  );
  client.setCsrfToken("csrf-hub");
  await client.getIntelligenceHubOverview();
  await client.approveIntelligenceCandidate("ext-2", "TASK");
  await client.rejectIntelligenceCandidate("ext-3");
  await client.editIntelligenceItem("ext-2", { deadline_local: "2027-01-02" });
  await client.updateHubReminderPreferences({ birthday_lead_days: 10 });
  await client.evaluateHubReminders({ dispatch_email: false });
  await client.syncGmailMessages(true);

  assert.match(calls[0].url, /\/api\/v1\/intelligence-hub\/overview$/);
  assert.equal(calls[1].csrf, "csrf-hub");
  assert.match(calls[1].url, /\/api\/v1\/intelligence-hub\/candidates\/ext-2\/approve$/);
  assert.match(calls[2].url, /\/api\/v1\/intelligence-hub\/candidates\/ext-3\/reject$/);
  assert.equal(calls[3].method, "PATCH");
  assert.equal(calls[4].method, "PUT");
  assert.match(calls[5].url, /\/api\/v1\/intelligence-hub\/reminders\/evaluate$/);
  assert.match(calls[6].url, /\/api\/integrations\/gmail\/sync\?retrieve_trusted_content=true$/);
});

test("IntelligenceHubView displays step-up guard, confirmed Household Calendar, and full date in FamilyView", () => {
  const stepUpLockedHtml = renderToStaticMarkup(
    createElement(IntelligenceHubView, {
      role: "ADMIN_PARENT",
      stepUpValid: false,
      totpEnabled: true,
      gmailStatus: null,
      householdCalendar: [
        {
          id: "date-test-003",
          household_id: "household-primary",
          title: "HOMEGUARD TEST 003 — Deadline",
          date_mm_dd: "12-28",
          full_date_local: "2026-12-28",
          category: "FAMILY_EVENT",
          member_id: null,
          visibility_scope: "HOUSEHOLD_SHARED",
          created_at_utc: "2026-12-24T04:00:00Z",
        },
      ],
      overview: {
        generated_at_utc: "2026-12-24T04:00:00Z",
        timezone_name: "Asia/Tokyo",
        local_date: "2026-12-24",
        counts: {
          upcoming_birthdays: 0,
          upcoming_deadlines: 1,
          upcoming_appointments: 0,
          overdue_tasks: 0,
          pending_confirmations: 1,
          conflicts: 0,
          gmail_extractions: 1,
        },
        briefing: {
          greeting: "GOOD MORNING!",
          generated_at_utc: "2026-12-24T04:00:00Z",
          local_date: "2026-12-24",
          timezone_name: "Asia/Tokyo",
          upcoming_deadlines_count: 1,
          appointments_tomorrow_count: 0,
          birthdays_soon_count: 0,
          pending_confirmations_count: 1,
          overdue_tasks_count: 0,
          highlights: ["1 upcoming deadline(s)."],
          priority_insight: "Review pending deadline.",
          recommendations: [],
        },
        coming_up: [],
        deadlines: [],
        conflicts: [],
        birthdays: [],
        pending_confirmations: [
          {
            id: "intel-dd29d0846bf4",
            dedup_fingerprint: "fp-test-003",
            source_type: "GMAIL",
            source_reference: "gmail:test-003",
            gmail_message_id: "test-003",
            sender: "kusoumya2006@gmail.com",
            sender_verified: true,
            title: "HOMEGUARD TEST 003 — Deadline",
            description: "Deadline candidate",
            record_type: "DEADLINE",
            event_category: "DEADLINE",
            event_date_local: "2026-12-28",
            event_time_local: null,
            deadline_local: "2026-12-28",
            date_uncertain: false,
            ambiguity_reason: null,
            priority: "HIGH",
            confidence: 0.9,
            verification_status: "PENDING_CONFIRMATION",
            converted_target_type: null,
            converted_target_id: null,
            created_at_utc: "2026-12-24T04:00:00Z",
            updated_at_utc: "2026-12-24T04:00:00Z",
            reviewed_at_utc: null,
          },
        ],
        gmail_extractions: [],
        confirmed_items: [],
        household_context: {},
        reminder_preferences: null,
        active_reminders: [],
      },
      busy: false,
      onRefresh: () => {},
      onSyncGmail: () => {},
      onApproveCandidate: () => {},
      onRejectCandidate: () => {},
      onEditItem: async () => true,
      onSaveReminderPreferences: async () => true,
      onEvaluateReminders: () => {},
      onStepUp: () => {},
    }),
  );

  assert.match(stepUpLockedHtml, /Step-Up Required/);
  assert.match(stepUpLockedHtml, /Verify Parent Identity/);
  assert.match(stepUpLockedHtml, /disabled=""[^>]*>Approve to Calendar/);
  assert.match(stepUpLockedHtml, /Household Calendar \(1\)/);
  assert.match(stepUpLockedHtml, /HOMEGUARD TEST 003 — Deadline/);
  assert.match(stepUpLockedHtml, /2026-12-28/);

  const familyHtml = renderToStaticMarkup(
    createElement(FamilyView, {
      role: "ADMIN_PARENT",
      busy: false,
      overview: {
        household: {
          id: "household-primary",
          name: "Primary Household",
          locale: "en-US",
          timezone_name: "Asia/Tokyo",
          created_at_utc: "2026-12-24T00:00:00Z",
          updated_at_utc: "2026-12-24T00:00:00Z",
        },
        members: [],
        announcements: [],
        important_dates: [
          {
            id: "date-test-003",
            household_id: "household-primary",
            title: "HOMEGUARD TEST 003 — Deadline",
            date_mm_dd: "12-28",
            full_date_local: "2026-12-28",
            category: "FAMILY_EVENT",
            member_id: null,
            visibility_scope: "HOUSEHOLD_SHARED",
            created_at_utc: "2026-12-24T04:00:00Z",
          },
        ],
        chores: [],
        chore_history: [],
        resources: [],
        memories: [],
        maintenance: [],
      },
      onAddMember: () => {},
      onUpdateMember: () => {},
      onCreateAnnouncement: () => {},
      onCreateImportantDate: () => {},
      onCreateChore: () => {},
      onUpdateChore: () => {},
      onDeleteChore: () => {},
      onVerifyChore: () => {},
      onDeleteImportantDate: undefined,
    }),
  );
  assert.match(familyHtml, /HOMEGUARD TEST 003 — Deadline/);
  assert.match(familyHtml, /2026-12-28 \(12-28\)/);
});

test("LifePlannerView renders YOUR UPCOMING, timeline groups, Kids Tasks colour space, and CSRF API methods", async () => {
  const html = renderToStaticMarkup(
    createElement(LifePlannerView, {
      role: "ADMIN_PARENT",
      stepUpValid: true,
      totpEnabled: false,
      gmailStatus: null,
      overview: {
        generated_at_utc: "2026-12-24T04:00:00Z",
        timezone_name: "Asia/Tokyo",
        local_date: "2026-12-24",
        counts: {
          pending_tasks: 2,
          upcoming_deadlines: 1,
          birthdays: 1,
          appointments: 1,
          overdue_items: 1,
          upcoming_events: 1,
          kids_pending_tasks: 1,
          kids_completed_tasks: 1,
          parent_pending_review: 1,
          completed_items: 1,
        },
        timeline_groups: {
          OVERDUE: [
            {
              id: "task:t-over",
              entity_kind: "CHORE",
              entity_id: "t-over",
              title: "Pay electric bill",
              description: "Due yesterday",
              event_date_local: "2026-12-23",
              event_time_local: null,
              location: null,
              category: "TASK",
              sub_category: "FINANCE",
              task_audience: "ADULT",
              assigned_member_name: "Parent",
              days_remaining: -1,
              horizon_group: "OVERDUE",
              priority: "HIGH",
              source_type: "MANUAL",
              source_reference: "chore:t-over",
              approval_status: "CONFIRMED",
              completion_status: "PENDING",
              verification_status: "UNVERIFIED",
              date_uncertain: false,
              ambiguity_reason: null,
            },
          ],
          TODAY: [],
          TOMORROW: [
            {
              id: "date:d-1",
              entity_kind: "IMPORTANT_DATE",
              entity_id: "d-1",
              title: "Submit final project report",
              description: "Deadline from school",
              event_date_local: "2026-12-25",
              event_time_local: "17:00",
              location: null,
              category: "DEADLINE",
              sub_category: "FAMILY_EVENT",
              task_audience: null,
              assigned_member_name: null,
              days_remaining: 1,
              horizon_group: "TOMORROW",
              priority: "HIGH",
              source_type: "GMAIL",
              source_reference: "gmail:m1",
              approval_status: "CONFIRMED",
              completion_status: "PENDING",
              verification_status: "CONFIRMED",
              date_uncertain: false,
              ambiguity_reason: null,
            },
          ],
          THIS_WEEK: [],
          NEXT_WEEK: [],
          LATER: [],
          UNCERTAIN: [],
        },
        timeline: [],
        tasks: [],
        kids_tasks: [
          {
            id: "k-1",
            household_id: "household-primary",
            title: "Read chapter 3",
            assigned_member_id: null,
            assigned_member_name: "Mia",
            recurrence: "DAILY",
            weekday: "UNSCHEDULED",
            age_appropriate_note: "Fun book!",
            due_date_local: "2026-12-24",
            status: "PENDING",
            reminder_count: 0,
            max_reminders: 3,
            completed_at_utc: null,
            completed_by: null,
            created_at_utc: "2026-12-24T00:00:00Z",
            category: "READING",
            task_audience: "KID",
          },
        ],
        completed_tasks: [],
        deadlines: [],
        deadline_conflicts: [],
        appointments: [],
        appointment_conflicts: [],
        birthdays: [],
        events: [],
        parent_review: [],
        gmail_extractions: [],
        active_reminders: [],
        reminder_preferences: null,
      },
      busy: false,
      onRefresh: () => {},
      onSyncGmail: () => {},
      onCreateTask: async () => true,
      onUpdateTask: async () => true,
      onDeleteTask: () => {},
      onCompleteTask: () => {},
      onReopenTask: () => {},
      onCreateDate: async () => true,
      onUpdateDate: async () => true,
      onDeleteDate: () => {},
      onApproveCandidate: () => {},
      onRejectCandidate: () => {},
      onEditCandidate: async () => true,
      onSaveReminderPreferences: async () => true,
      onEvaluateReminders: () => {},
      onStepUp: () => {},
    }),
  );

  assert.match(html, /YOUR UPCOMING/);
  assert.match(html, /Everything important, organised in one place/);
  assert.match(html, /Pending Tasks/);
  assert.match(html, /Upcoming Deadlines/);
  assert.match(html, /Overdue Items/);
  assert.match(html, /DECEMBER 25/);
  assert.match(html, /Submit final project report/);
  assert.match(html, /Kids Tasks \(1\)/);

  const kidsHtml = renderToStaticMarkup(
    createElement(LifePlannerView, {
      role: "CAREGIVER",
      initialSection: "kids",
      gmailStatus: null,
      overview: {
        generated_at_utc: "2026-12-24T04:00:00Z",
        timezone_name: "Asia/Tokyo",
        local_date: "2026-12-24",
        counts: {
          pending_tasks: 1,
          upcoming_deadlines: 0,
          birthdays: 0,
          appointments: 0,
          overdue_items: 0,
          upcoming_events: 0,
          kids_pending_tasks: 1,
          kids_completed_tasks: 1,
          parent_pending_review: 0,
          completed_items: 1,
        },
        timeline_groups: {
          OVERDUE: [],
          TODAY: [],
          TOMORROW: [],
          THIS_WEEK: [],
          NEXT_WEEK: [],
          LATER: [],
          UNCERTAIN: [],
        },
        timeline: [],
        tasks: [],
        kids_tasks: [
          {
            id: "k-read",
            household_id: "household-primary",
            title: "Read chapter 3",
            assigned_member_id: null,
            assigned_member_name: "Mia",
            recurrence: "DAILY",
            weekday: "UNSCHEDULED",
            age_appropriate_note: "Fun book!",
            due_date_local: "2026-12-24",
            status: "PENDING",
            reminder_count: 0,
            max_reminders: 3,
            completed_at_utc: null,
            completed_by: null,
            created_at_utc: "2026-12-24T00:00:00Z",
            category: "READING",
            task_audience: "KID",
          },
          {
            id: "k-hw",
            household_id: "household-primary",
            title: "Finish math worksheet",
            assigned_member_id: null,
            assigned_member_name: "Mia",
            recurrence: "DAILY",
            weekday: "UNSCHEDULED",
            age_appropriate_note: null,
            due_date_local: "2026-12-24",
            status: "COMPLETED",
            reminder_count: 0,
            max_reminders: 3,
            completed_at_utc: "2026-12-24T03:00:00Z",
            completed_by: "cg-1",
            created_at_utc: "2026-12-24T00:00:00Z",
            category: "HOMEWORK",
            task_audience: "KID",
            verification_status: "CHILD_REPORTED",
          },
        ],
        completed_tasks: [],
        deadlines: [],
        deadline_conflicts: [],
        appointments: [],
        appointment_conflicts: [],
        birthdays: [],
        events: [],
        parent_review: [],
        gmail_extractions: [],
        active_reminders: [],
        reminder_preferences: null,
      },
      busy: false,
      onRefresh: () => {},
      onSyncGmail: () => {},
      onCreateTask: async () => true,
      onUpdateTask: async () => true,
      onDeleteTask: () => {},
      onCompleteTask: () => {},
      onReopenTask: () => {},
      onCreateDate: async () => true,
      onUpdateDate: async () => true,
      onDeleteDate: () => {},
      onApproveCandidate: () => {},
      onRejectCandidate: () => {},
      onEditCandidate: async () => true,
      onSaveReminderPreferences: async () => true,
      onEvaluateReminders: () => {},
    }),
  );

  assert.match(kidsHtml, /hg-kids-zone/);
  assert.match(kidsHtml, /My Fun Tasks Today/);
  assert.match(kidsHtml, /hg-kid-card-blue/);
  assert.match(kidsHtml, /hg-kid-card-yellow/);
  assert.match(kidsHtml, /Progress: 1 of 2 missions checked!/);
  assert.doesNotMatch(kidsHtml, /Parent Verify/);

  const calls = [];
  const client = new HomeguardParentApiClient(
    async (input, init) => {
      calls.push({
        url: String(input),
        method: init?.method ?? "GET",
        csrf: new Headers(init?.headers).get("X-CSRF-Token"),
      });
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    },
    "http://127.0.0.1:8443",
  );
  client.setCsrfToken("csrf-lp");
  await client.getLifePlannerOverview();
  await client.createPlannerTask({ title: "Homework", task_audience: "KID", category: "HOMEWORK" });
  await client.updatePlannerTask("c-1", { priority: "HIGH" });
  await client.completePlannerTask("c-1", "CHILD_REPORTED");
  await client.reopenPlannerTask("c-1");
  await client.deletePlannerTask("c-1");
  await client.createPlannerDate({ title: "Maya Birthday", date_mm_dd: "02-29", category: "BIRTHDAY" });
  await client.updatePlannerDate("d-1", { title: "Maya Bday" });
  await client.deletePlannerDate("d-1");
  await client.approvePlannerCandidate("i-1", "PLANNER");

  assert.match(calls[0].url, /\/api\/v1\/life-planner\/overview$/);
  for (let i = 1; i < calls.length; i += 1) {
    assert.equal(calls[i].csrf, "csrf-lp");
  }
  assert.equal(calls[2].method, "PATCH");
  assert.equal(calls[5].method, "DELETE");
  assert.match(calls[9].url, /\/api\/v1\/life-planner\/candidates\/i-1\/approve$/);
});

test("HomeAssistantSection renders Lock Ultra, Keypad Vision, Safety Monitoring, Automations & API enforces CSRF", async () => {
  const html = renderToStaticMarkup(
    createElement(HomeAssistantSection, {
      role: "ADMIN_PARENT",
      stepUpValid: true,
      totpEnabled: false,
      busy: false,
      onConnect: () => {},
      onTestConnection: () => {},
      onSyncEntities: () => {},
      onDisconnect: () => {},
      onAllowlistEntity: () => {},
      onControlLock: async () => ({}),
      onAcknowledgeSafetyAlert: async () => ({}),
      onSaveHaAutomation: async () => ({}),
      onDeleteHaAutomation: async () => ({}),
      onRunHaAutomation: async () => ({}),
      onTriggerHaWorkflow: async () => ({
        all_locks_secured: true,
        unlocked_locks: [],
        open_doors: [],
        active_lights: [],
        active_climates: [],
        unavailable_devices: [],
        pending_routine_tasks: [],
        weather_advisory: null,
        active_safety_alerts: 0,
      }),
      haIntegration: {
        configured: true,
        connection_status: "CONNECTED",
        connected: true,
        ws_active: true,
        instance_url: "http://192.168.64.3:80",
        ha_version: "2026.12.3",
        location_name: "Home",
        available_device_count: 10,
        total_entity_count: 12,
        discovered_entities: [
          {
            entity_id: "lock.lock_ultra_1b74",
            domain: "lock",
            category: "LOCK",
            friendly_name: "Lock Ultra 1B74",
            state: "locked",
            available: true,
            device_class: null,
            unit_of_measurement: null,
            last_updated_utc: "2026-12-25T05:33:25Z",
          },
          {
            entity_id: "switch.living_room_living_room_lamp_0",
            domain: "switch",
            category: "SWITCH",
            friendly_name: "Living room lamp 0",
            state: "unavailable",
            available: false,
            device_class: "outlet",
            unit_of_measurement: null,
            last_updated_utc: "2026-12-25T05:00:00Z",
          },
        ],
        relevant_sensors: [],
        locks: [
          {
            entity_id: "lock.lock_ultra_1b74",
            friendly_name: "Lock Ultra 1B74",
            state: "locked",
            online: true,
            room: "Front Door",
            door_entity_id: "binary_sensor.lock_ultra_1b74",
            door_state: "closed",
            door_last_changed_utc: "2026-12-25T05:33:20Z",
            battery_pct: 66,
            half_locked: false,
            unclosed_alarm: false,
            unlocked_alarm: false,
            auto_lock_paused: false,
            calibrated: true,
            keypad_entity_prefix: "keypad_vision_bf45",
            keypad_battery_pct: 88,
            keypad_duress_alarm: false,
            keypad_tamper: false,
            keypad_lockout_alarm: false,
            keypad_high_temp_alarm: false,
            keypad_low_temp_alarm: false,
            keypad_pir_level: 0,
            keypad_doorbell_utc: null,
            bt_proxy_entities: ["button.esp32_s3_bluetooth_proxy_safe_mode_boot"],
            bt_proxy_status_note: "ESPHome proxy bridge inferred from Lock Ultra/Keypad updates.",
            allowlisted: true,
            monitoring_only: true,
            availability_status: "OPERATIONAL",
            supported_actions: ["lock", "unlock"],
            last_error_code: null,
            last_error_detail: null,
            last_updated_utc: "2026-12-25T05:33:25Z",
            source: "HOME_ASSISTANT",
          },
        ],
        safety_alerts: [
          {
            alert_key: "ha:duress:binary_sensor.keypad_vision_bf45_duress_alarm",
            entity_id: "binary_sensor.keypad_vision_bf45_duress_alarm",
            friendly_name: "Keypad Vision BF45 Duress alarm",
            room: "Front Door",
            alert_code: "DURESS_ALARM",
            severity: "CRITICAL",
            state_label: "triggered",
            detail: "SwitchBot Keypad Vision reported a duress PIN entry.",
            recommended_action: "Verify household safety immediately.",
            bypass_dedup: true,
            status: "ACTIVE",
            acknowledged_by: null,
            acknowledged_at_utc: null,
            last_updated_utc: "2026-12-25T06:00:00Z",
          },
        ],
        automation_rules: [
          {
            id: "ha-auto-1",
            name: "Arrival Piano Comfort",
            purpose: "CHILD_ARRIVAL",
            trigger_type: "ARRIVAL_CONFIRMED",
            target_entity_id: "climate.living_room_ac",
            target_room: "Piano Room",
            action_domain: "climate",
            action_name: "set_temperature",
            action_params: { temperature: 23 },
            conditions: {},
            enabled: true,
            require_parent_auth: true,
            cooldown_seconds: 300,
            notify_on_execution: true,
            notify_on_failure: true,
            verification_method: "HA_STATE_READBACK",
            last_executed_at_utc: "2026-12-25T06:01:00Z",
            last_outcome: "STATE_VERIFIED",
            last_error_detail: null,
            updated_at_utc: "2026-12-25T06:01:00Z",
            updated_by: "parent-1",
          },
        ],
        automation_executions: [
          {
            id: "haexec-1",
            rule_id: "ha-auto-1",
            trigger_source: "ARRIVAL_CONFIRMED",
            target_entity_id: "climate.living_room_ac",
            action_domain: "climate",
            action_name: "set_temperature",
            params: { temperature: 23 },
            verification_stage: "STATE_VERIFIED",
            verified: true,
            detail: "PIANO_ROOM verified (state=heat, target=23.0°C).",
            actor_id: "parent-1",
            executed_at_utc: "2026-12-25T06:01:00Z",
          },
        ],
        climates: [],
        lights: [],
        switches: [],
        sensors: [],
        rooms: [],
        recent_events: [],
        last_event_received: null,
        last_successful_connection_utc: "2026-12-25T05:33:25Z",
        last_sync_at_utc: "2026-12-25T05:33:25Z",
        last_error_code: null,
        last_error_detail: null,
        reconnect_attempts: 0,
        lock_monitoring_only: true,
      },
    }),
  );

  assert.match(html, /Household Overview/);
  assert.match(html, /Lock Ultra 1B74/);
  assert.match(html, /Door: CLOSED/);
  assert.match(html, /Lock Battery: 66%/);
  assert.match(html, /Keypad Battery: 88%/);
  assert.match(html, /Unlock Door/);
  assert.match(html, /DURESS_ALARM/);
  assert.match(html, /Acknowledge/);
  assert.match(html, /Arrival Piano Comfort/);
  assert.match(html, /STATE_VERIFIED/);

  const calls = [];
  const client = new HomeguardParentApiClient(
    async (input, init) => {
      calls.push({
        url: String(input),
        method: init?.method ?? "GET",
        csrf: new Headers(init?.headers).get("X-CSRF-Token"),
      });
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    },
    "http://127.0.0.1:8443",
  );
  client.setCsrfToken("csrf-ha-exp");
  await client.controlHomeAssistantLock("lock.lock_ultra_1b74", {
    action: "unlock",
    confirm_sensitive: true,
  });
  await client.acknowledgeHomeAssistantSafetyAlert("ha:duress:test", "Checked");
  await client.getHomeAssistantAutomations();
  await client.saveHomeAssistantAutomation({
    name: "Test Rule",
    purpose: "ROOM_COMFORT",
    trigger_type: "BEDTIME",
    target_entity_id: "climate.living_room_ac",
    target_room: "Piano Room",
    action_domain: "climate",
    action_name: "turn_off",
  });
  await client.runHomeAssistantAutomation("r-1");
  await client.deleteHomeAssistantAutomation("r-1");
  await client.triggerHomeAssistantWorkflow("DEPARTURE");

  assert.equal(calls[0].csrf, "csrf-ha-exp");
  assert.equal(calls[1].csrf, "csrf-ha-exp");
  assert.equal(calls[3].csrf, "csrf-ha-exp");
  assert.equal(calls[4].csrf, "csrf-ha-exp");
  assert.equal(calls[5].method, "DELETE");
  assert.equal(calls[5].csrf, "csrf-ha-exp");
  assert.match(calls[6].url, /\/api\/integrations\/home-assistant\/workflows\/DEPARTURE\/run$/);

  // Remodeled SmartHomeView surface renders AI quick-ask, FSM posture, collapsible diagnostics, & hides duplicate cards
  const remodeledHtml = renderToStaticMarkup(
    createElement(SmartHomeView, {
      role: "ADMIN_PARENT",
      overview: {
        providers: [],
        rooms: [],
        devices: [],
        automations: [],
        recent_events: [],
        offline_devices: [],
      },
      parentSnapshot: {
        fsm_state: "SESSION_ACTIVE",
        arrival_status: "PARENT_CONFIRMED",
        identity_verified: true,
        emergency_active: false,
        degraded_mode: false,
        degraded_error_code: null,
        session_id: "sess-1",
        recovery_gate_state: "OK",
        current_step_id: null,
        routine_id: "routine-demo-arrival",
        started_at_utc: "2026-12-25T05:30:00Z",
        ended_at_utc: null,
        preempted_from_state: null,
        alarm_silenced: false,
        storage_unavailable: false,
        durable_persisted: true,
        alert_id: null,
        help_active: false,
        help_escalated: false,
        help_reason: null,
        child_id: "child-demo-1",
        routine_steps: [],
        step_states: [],
        reminders: [],
        audit_events: [],
        door_device: null,
      },
      onAskCompanion: async () => "Verified locked",
      haIntegration: {
        configured: true,
        connection_status: "CONNECTED",
        connected: true,
        ws_active: true,
        instance_url: "http://192.168.64.3:80",
        ha_version: "2026.12.3",
        location_name: "Home",
        available_device_count: 5,
        total_entity_count: 6,
        discovered_entities: [],
        relevant_sensors: [],
        locks: [
          {
            entity_id: "lock.lock_ultra_1b74",
            friendly_name: "Lock Ultra 1B74",
            state: "locked",
            online: true,
            room: "Front Door",
            door_entity_id: "binary_sensor.lock_ultra_1b74",
            door_state: "closed",
            door_last_changed_utc: null,
            battery_pct: 66,
            half_locked: false,
            unclosed_alarm: false,
            unlocked_alarm: false,
            auto_lock_paused: false,
            calibrated: true,
            keypad_entity_prefix: "keypad_vision_bf45",
            keypad_battery_pct: 88,
            keypad_duress_alarm: false,
            keypad_tamper: false,
            keypad_lockout_alarm: false,
            keypad_high_temp_alarm: false,
            keypad_low_temp_alarm: false,
            keypad_pir_level: 0,
            keypad_doorbell_utc: null,
            bt_proxy_entities: [],
            bt_proxy_status_note: null,
            allowlisted: true,
            monitoring_only: true,
            availability_status: "OPERATIONAL",
            supported_actions: ["lock", "unlock"],
            last_error_code: null,
            last_error_detail: null,
            last_updated_utc: null,
            source: "HOME_ASSISTANT",
          },
        ],
        climates: [],
        lights: [],
        switches: [],
        sensors: [],
        safety_alerts: [],
        rooms: [],
        recent_events: [],
        last_event_received: null,
        last_successful_connection_utc: null,
        last_sync_at_utc: null,
        last_error_code: null,
        last_error_detail: null,
        reconnect_attempts: 0,
        lock_monitoring_only: true,
      },
      busy: false,
      onSyncDevices: async () => true,
      onCommandDevice: async () => true,
      onControlRoomLighting: async () => true,
      onClearManualOverride: async () => true,
      onUpdateDevicePermissions: async () => true,
      onUpdateRoomPermissions: async () => true,
      onToggleAutomationRule: async () => true,
      onTriggerAutomation: async () => true,
      onRegisterDevice: async () => true,
    }),
  );

  assert.match(remodeledHtml, /Smart Home &amp; Entry Intelligence/);
  assert.match(remodeledHtml, /Household FSM: SESSION_ACTIVE/);
  assert.match(remodeledHtml, /Ask HOMEGUARD Companion about live household state/);
  assert.match(remodeledHtml, /Technical Diagnostics &amp; Home Assistant Bridge/);
  assert.doesNotMatch(remodeledHtml, /Register smart-home device manually/);

  assert.deepEqual(
    PRIMARY_NAV_ITEMS.map((item) => item.label),
    [
      "Overview",
      "Security & Entry",
      "Environment",
      "Safety",
      "Automations",
      "Devices",
      "AI Companion",
      "Settings",
    ],
  );

  const integrationsHtml = renderToStaticMarkup(
    createElement(HomeAssistantSection, {
      role: "ADMIN_PARENT",
      surfaceMode: "integrations",
      haIntegration: null,
      busy: false,
      onConnect: () => {},
      onTestConnection: () => {},
      onSyncEntities: () => {},
      onDisconnect: () => {},
    }),
  );
  assert.match(integrationsHtml, /Home Assistant instance &amp; live sensor telemetry/);
  assert.match(integrationsHtml, /Relevant Sensor States/);
  assert.doesNotMatch(integrationsHtml, /Cameras/i);

  const securityEmptyHtml = renderToStaticMarkup(
    createElement(HomeAssistantSection, {
      role: "ADMIN_PARENT",
      surfaceMode: "security",
      haIntegration: null,
      busy: false,
      onConnect: () => {},
      onTestConnection: () => {},
      onSyncEntities: () => {},
      onDisconnect: () => {},
    }),
  );
  assert.match(securityEmptyHtml, /No physical lock or entry sensor has been synchronized/);
});

test("Devices dashboard hides raw entity IDs, deduplicates paired AC switches, shows unavailable banners & Overview room summary", () => {
  const haSnap = {
    configured: true,
    connection_status: "CONNECTED",
    connected: true,
    ws_active: true,
    instance_url: "http://192.168.64.3",
    ha_version: "2026.12.3",
    location_name: "Home",
    available_device_count: 71,
    total_entity_count: 73,
    discovered_entities: [
      {
        entity_id: "switch.living_room_living_room_lamp_0",
        domain: "switch",
        category: "SWITCH",
        friendly_name: "Living room lamp 0",
        state: "unavailable",
        available: false,
        device_class: "outlet",
        unit_of_measurement: null,
        last_updated_utc: "2026-12-24T14:48:35Z",
      },
      {
        entity_id: "light.living_room_living_room_lamp_dnd",
        domain: "light",
        category: "LIGHT",
        friendly_name: "Living room lamp Dnd",
        state: "unavailable",
        available: false,
        device_class: null,
        unit_of_measurement: null,
        last_updated_utc: "2026-12-24T14:48:35Z",
      },
    ],
    relevant_sensors: [],
    locks: [
      {
        entity_id: "lock.lock_ultra_1b74",
        friendly_name: "Lock Ultra 1B74",
        state: "locked",
        online: true,
        room: "Front Door",
        door_entity_id: "binary_sensor.lock_ultra_1b74",
        door_state: "closed",
        door_last_changed_utc: null,
        battery_pct: 66,
        half_locked: false,
        unclosed_alarm: false,
        unlocked_alarm: false,
        auto_lock_paused: false,
        calibrated: true,
        keypad_entity_prefix: "keypad_vision_bf45",
        keypad_battery_pct: 88,
        keypad_duress_alarm: false,
        keypad_tamper: false,
        keypad_lockout_alarm: false,
        keypad_high_temp_alarm: false,
        keypad_low_temp_alarm: false,
        keypad_pir_level: 0,
        keypad_doorbell_utc: null,
        bt_proxy_entities: ["button.esp32_s3_bluetooth_proxy_safe_mode_boot"],
        bt_proxy_status_note: "Proxy active",
        allowlisted: true,
        monitoring_only: true,
        availability_status: "OPERATIONAL",
        supported_actions: ["lock", "unlock"],
        last_error_code: null,
        last_error_detail: null,
        last_updated_utc: "2026-12-25T05:44:13Z",
        source: "HOME_ASSISTANT",
      },
    ],
    climates: [
      {
        entity_id: "climate.living_room_ac",
        friendly_name: "PIANO_ROOM",
        room: "Piano Room",
        state: "off",
        hvac_action: "off",
        current_temperature: 21,
        target_temperature: null,
        min_temp: 16,
        max_temp: 30,
        target_temp_step: 1,
        temperature_unit: "°C",
        hvac_modes: ["off", "cool", "heat"],
        fan_mode: "Auto",
        fan_modes: ["Auto", "Quiet"],
        swing_mode: "Off",
        swing_modes: ["Off", "Vertical"],
        humidity_pct: 55,
        outside_temperature: 7.5,
        power_kw: 0,
        energy_kwh_today: 1.6,
        paired_power_switch_id: "switch.living_room_ac_power",
        online: true,
        allowlisted: true,
        last_updated_utc: "2026-12-25T06:15:03Z",
        source: "HOME_ASSISTANT",
      },
    ],
    switches: [
      {
        entity_id: "switch.living_room_ac_power",
        friendly_name: "PIANO_ROOM Power",
        room: "Piano Room",
        state: "off",
        online: true,
        is_meross_candidate: false,
        allowlisted: false,
        last_updated_utc: "2026-12-25T06:15:03Z",
        source: "HOME_ASSISTANT",
      },
      {
        entity_id: "switch.living_room_living_room_lamp_0",
        friendly_name: "Living room lamp 0",
        room: "Living Room",
        state: "unavailable",
        online: false,
        is_meross_candidate: true,
        allowlisted: true,
        last_updated_utc: "2026-12-24T14:48:35Z",
        source: "HOME_ASSISTANT",
      },
    ],
    lights: [
      {
        entity_id: "light.living_room_living_room_lamp_dnd",
        friendly_name: "Living room lamp Dnd",
        room: "Living Room",
        state: "unavailable",
        online: false,
        brightness_pct: null,
        color_mode: null,
        supported_color_modes: ["onoff"],
        allowlisted: true,
        last_updated_utc: "2026-12-24T14:48:35Z",
        source: "HOME_ASSISTANT",
      },
    ],
    sensors: [
      {
        entity_id: "sensor.living_room_ac_inside_temperature",
        friendly_name: "PIANO_ROOM Inside temperature",
        room: "Piano Room",
        sensor_kind: "temperature",
        value: "21.0",
        numeric_value: 21,
        unit_of_measurement: "°C",
        device_class: "temperature",
        state_class: "measurement",
        online: true,
        last_updated_utc: "2026-12-25T04:59:57Z",
      },
    ],
    safety_alerts: [],
    rooms: [
      {
        room: "Piano Room",
        climate_ids: ["climate.living_room_ac"],
        switch_ids: ["switch.living_room_ac_power"],
        light_ids: [],
        sensor_ids: ["sensor.living_room_ac_inside_temperature"],
        temperature_c: 21,
        humidity_pct: 55,
        power_kw: 0,
        energy_kwh_today: 1.6,
      },
      {
        room: "Living Room",
        climate_ids: [],
        switch_ids: ["switch.living_room_living_room_lamp_0"],
        light_ids: ["light.living_room_living_room_lamp_dnd"],
        sensor_ids: [],
        temperature_c: null,
        humidity_pct: null,
        power_kw: null,
        energy_kwh_today: null,
      },
    ],
    environment: {
      total_power_kw: 0.38,
      total_energy_kwh_today: 5.4,
      meross_signal_strength_pct: null,
      weather_state: "rainy",
      weather_temperature_c: 7.5,
      weather_humidity_pct: 80,
      backup_manager_state: "idle",
    },
    recent_events: [],
    last_event_received: null,
    last_successful_connection_utc: "2026-12-25T06:33:57Z",
    last_sync_at_utc: "2026-12-25T06:33:57Z",
    last_error_code: null,
    last_error_detail: null,
    reconnect_attempts: 0,
    lock_monitoring_only: true,
  };

  const devicesHtml = renderToStaticMarkup(
    createElement(HomeAssistantSection, {
      role: "ADMIN_PARENT",
      surfaceMode: "devices",
      haIntegration: haSnap,
      stepUpValid: true,
      busy: false,
      onConnect: () => {},
      onTestConnection: () => {},
      onSyncEntities: () => {},
      onDisconnect: () => {},
    }),
  );

  const userFacingDevicesHtml = devicesHtml.split("hg-sh-tech-drawer")[0];
  assert.match(userFacingDevicesHtml, /Search devices or rooms/);
  assert.match(userFacingDevicesHtml, /Front Door/);
  assert.match(userFacingDevicesHtml, /Door Contact Sensor/);
  assert.match(userFacingDevicesHtml, /Keypad Vision/);
  assert.match(userFacingDevicesHtml, /ESP32 Bluetooth Proxy/);
  assert.match(userFacingDevicesHtml, /Unavailable \(2\)/);
  assert.match(userFacingDevicesHtml, /Details/);
  assert.match(userFacingDevicesHtml, /Monitoring-only arrival/);
  assert.match(userFacingDevicesHtml, /hg-ha-unavailable-banner/);
  assert.match(userFacingDevicesHtml, /hg-sensor-tile/);
  assert.doesNotMatch(userFacingDevicesHtml, /PIANO_ROOM Power/);
  assert.doesNotMatch(userFacingDevicesHtml, /HA Backup:/);
  assert.doesNotMatch(userFacingDevicesHtml, /Backup Manager|Sun Next rising/i);
  assert.doesNotMatch(userFacingDevicesHtml, /<code>climate\.living_room_ac<\/code>/);
  assert.doesNotMatch(userFacingDevicesHtml, /<code>switch\.living_room_living_room_lamp_0<\/code>/);
  assert.doesNotMatch(devicesHtml, /RoboVac|camera\./i);

  // Simulator devices (e.g. Bedroom Smart Light) must NOT render when HA is configured even if disconnected
  const haOfflineSmartHome = renderToStaticMarkup(
    createElement(SmartHomeView, {
      role: "ADMIN_PARENT",
      overview: {
        devices: [
          {
            device_id: "light.bedroom_lamp",
            external_entity_id: "light.bedroom_lamp",
            name: "Bedroom Smart Light",
            room: "Bedroom",
            device_type: "LIGHT",
            provider: "SIMULATOR",
            capabilities: ["on_off"],
            online: true,
            power_state: "off",
            brightness_pct: 0,
            color_temp_kelvin: 3200,
            attributes: {},
            manual_override: false,
            last_communicated_utc: "2026-12-25T05:00:00Z",
            permission: {
              caregiver_control_allowed: true,
              automation_allowed: true,
              child_voice_allowed: false,
              max_brightness_pct: 100,
            },
          },
        ],
        rooms: [],
        providers: [],
        offline_devices: [],
        automations: [],
        activity: [],
      },
      haIntegration: {
        ...haSnap,
        connected: false,
        connection_status: "RECONNECTING",
      },
      busy: false,
      onSyncDevices: async () => true,
      onCommandDevice: async () => true,
      onControlRoomLighting: async () => true,
      onClearManualOverride: async () => true,
      onUpdateDevicePermissions: async () => true,
      onUpdateRoomPermissions: async () => true,
      onToggleAutomationRule: async () => true,
      onTriggerAutomation: async () => true,
      onRegisterDevice: async () => true,
    }),
  );
  assert.doesNotMatch(haOfflineSmartHome, /Bedroom Smart Light/);
  assert.doesNotMatch(haOfflineSmartHome, /Software Simulator/);

  const overviewHtml = renderToStaticMarkup(
    createElement(HomeView, {
      snapshot: null,
      routines: [],
      door: null,
      readiness: null,
      haIntegration: haSnap,
      busy: false,
      onConfirmArrival: () => {},
      onAckEmergency: () => {},
      onNavigate: () => {},
    }),
  );

  assert.match(overviewHtml, /Manage Devices/);
  assert.match(overviewHtml, /Piano Room/);
  assert.match(overviewHtml, /66% battery/);
  assert.match(overviewHtml, /Unavailable devices:/);
  assert.match(overviewHtml, /Living room lamp 0/);
  assert.match(overviewHtml, /Favorites/);
  assert.match(overviewHtml, /Spaces &amp; Rooms/);
  assert.match(overviewHtml, /Home Security/);
  assert.match(overviewHtml, /Maintenance/);
});

test("auth reliability, API base URL validation, SPA HTML detection, and vercel.json rewrites", async () => {
  // 1. Strict API base URL validation
  const prodPage = {
    protocol: "https:",
    hostname: "homeguard-roan.vercel.app",
    origin: "https://homeguard-roan.vercel.app",
  };
  assert.ok(evaluateApiBaseUrl("", prodPage).error?.includes("VITE_HOMEGUARD_API_BASE_URL"));
  assert.ok(evaluateApiBaseUrl("http://backend.example.com", prodPage).error?.includes("Insecure HTTP"));
  assert.ok(evaluateApiBaseUrl("https://127.0.0.1:8443", prodPage).error?.includes("Loopback"));
  assert.ok(
    evaluateApiBaseUrl("https://homeguard-roan.vercel.app", prodPage).error?.includes(
      "static frontend origin",
    ),
  );
  assert.ok(
    evaluateApiBaseUrl("https://host.ts.net/api", prodPage).error?.includes("no path"),
  );
  assert.ok(
    evaluateApiBaseUrl("https://user:pass@host.ts.net", prodPage).error?.includes("credentials"),
  );
  assert.deepEqual(evaluateApiBaseUrl("https://host.ts.net", prodPage), {
    baseUrl: "https://host.ts.net",
    error: null,
  });
  assert.deepEqual(
    evaluateApiBaseUrl("", { protocol: "http:", hostname: "127.0.0.1", origin: "http://127.0.0.1:5173" }),
    { baseUrl: "", error: null },
  );

  // 2. Vercel SPA rewrite rules must NEVER intercept /api/*, /dev/*, /readyz, /healthz, or /assets/*
  const vercelCfg = JSON.parse(readFileSync(new URL("../vercel.json", import.meta.url), "utf8"));
  assert.ok(Array.isArray(vercelCfg.rewrites) && vercelCfg.rewrites.length > 0);
  const spaSource = vercelCfg.rewrites[0].source;
  const spaRegex = new RegExp(`^${spaSource}$`);
  for (const apiPath of [
    "/api/v1/auth/login",
    "/api/v1/auth/me",
    "/api/v1/events/stream",
    "/dev/simulator/session/status",
    "/readyz",
    "/healthz",
    "/assets/index-abc.js",
  ]) {
    assert.equal(spaRegex.test(apiPath), false, `SPA rewrite must NOT match ${apiPath}`);
  }
  for (const uiPath of ["/", "/overview", "/security", "/settings"]) {
    assert.equal(spaRegex.test(uiPath), true, `SPA rewrite should match UI path ${uiPath}`);
  }

  // 3. Login error categorization & safe diagnostics (never leaks passwords/tokens)
  clearAuthDiagnostics();
  const makeResp = (status, body, contentType = "application/json") => ({
    ok: status >= 200 && status < 300,
    status,
    headers: { get: (k) => (k.toLowerCase() === "content-type" ? contentType : null) },
    json: async () => (typeof body === "string" ? JSON.parse(body) : body),
  });

  // Valid login -> refresh -> logout clears CSRF
  let mode = "ok";
  const client = new HomeguardParentApiClient(
    async (url, init) => {
      if (mode === "network") throw new TypeError("Failed to fetch");
      if (mode === "401") return makeResp(401, { detail: "Invalid username or password." });
      if (mode === "405") return makeResp(405, "Method Not Allowed", "text/html");
      if (mode === "429") return makeResp(429, { detail: "Too many attempts" });
      if (mode === "503") return makeResp(503, { detail: "Backend unavailable" });
      if (mode === "html200") return makeResp(200, "<!doctype html>", "text/html; charset=utf-8");
      if (String(url).endsWith("/login")) {
        return makeResp(200, {
          account_id: "acc-1",
          username: "parent",
          role: "ADMIN_PARENT",
          csrf_token: "csrf-secret-xyz",
          step_up_valid: true,
          totp_enabled: false,
        });
      }
      if (String(url).endsWith("/me")) {
        return makeResp(200, {
          account_id: "acc-1",
          username: "parent",
          role: "ADMIN_PARENT",
          csrf_token: "csrf-secret-xyz",
          step_up_valid: true,
          totp_enabled: false,
        });
      }
      if (String(url).endsWith("/logout")) {
        assert.equal(init?.headers?.["X-CSRF-Token"], "csrf-secret-xyz");
        return makeResp(200, { status: "logged_out" });
      }
      return makeResp(404, { detail: "not found" });
    },
    "https://backend.ts.net",
    prodPage,
  );

  // Empty/whitespace credentials rejected client-side without calling fetch
  await assert.rejects(() => client.login("   ", "secret"), /Enter both your username and password/);
  await assert.rejects(() => client.login("parent", "   "), /Enter both your username and password/);

  const session = await client.login("  parent  ", "SuperSecretPass99!");
  assert.equal(session.username, "parent");
  assert.equal(client.getCsrfToken(), "csrf-secret-xyz");

  const refreshed = await client.getMe();
  assert.equal(refreshed.account_id, "acc-1");

  await client.logout();
  assert.equal(client.getCsrfToken(), null);

  mode = "401";
  await assert.rejects(() => client.login("parent", "bad-pass"), (err) => err.status === 401);

  mode = "405";
  await assert.rejects(
    () => client.login("parent", "pass"),
    (err) => err.status === 405 && /static frontend/i.test(err.message),
  );

  mode = "429";
  await assert.rejects(() => client.login("parent", "pass"), (err) => err.status === 429);

  mode = "503";
  await assert.rejects(() => client.login("parent", "pass"), (err) => err.status === 503);

  mode = "html200";
  await assert.rejects(
    () => client.login("parent", "pass"),
    (err) => err.status === 502 && /Unexpected HTML response/i.test(err.message),
  );

  mode = "network";
  await assert.rejects(
    () => client.login("parent", "pass"),
    (err) => err.status === 0 && /Unable to reach/i.test(err.message),
  );

  const diagText = JSON.stringify(getRecentAuthDiagnostics());
  assert.doesNotMatch(diagText, /SuperSecretPass99!|bad-pass|csrf-secret-xyz/);
  assert.match(diagText, /"invalid_credentials"/);
  assert.match(diagText, /"spa_html_response"/);
  assert.match(diagText, /"network_or_cors"/);
});

test("HomeAssistantSection surfaces inline Allow Control and batch enable for non-lock devices", () => {
  const lockedHaSnap = {
    configured: true,
    connected: true,
    connection_status: "CONNECTED",
    ws_active: true,
    instance_url: "http://192.168.64.3",
    ha_version: "2026.12.3",
    location_name: "Home",
    available_device_count: 3,
    total_entity_count: 3,
    discovered_entities: [],
    relevant_sensors: [],
    locks: [
      {
        entity_id: "lock.lock_ultra_1b74",
        friendly_name: "main door lock",
        room: "Front Door",
        state: "locked",
        online: true,
        allowlisted: false,
        monitoring_only: true,
        door_state: "closed",
        battery_pct: 66,
        keypad_battery_pct: 88,
        bt_proxy_count: 2,
        bt_proxy_entities: [],
        keypad_alarms: [],
        lock_alarms: [],
        last_updated_utc: "2026-12-25T10:00:00Z",
        last_error_code: null,
        last_error_detail: null,
      },
    ],
    climates: [
      {
        entity_id: "climate.living_room_ac1",
        friendly_name: "Office room AC",
        room: "Office Room",
        state: "off",
        hvac_action: "off",
        hvac_modes: ["off", "cool", "heat"],
        fan_mode: "Auto",
        fan_modes: ["Auto", "Quiet"],
        swing_mode: "Off",
        swing_modes: ["Off", "Vertical"],
        current_temperature: 20,
        target_temperature: null,
        temperature_unit: "°C",
        min_temp: 7,
        max_temp: 35,
        target_temp_step: 1,
        humidity_pct: null,
        power_kw: null,
        energy_kwh_today: null,
        online: true,
        allowlisted: false,
        last_updated_utc: "2026-12-25T10:00:00Z",
      },
    ],
    lights: [
      {
        entity_id: "light.living_room_living_room_lamp_dnd",
        friendly_name: "Living room lamp Dnd",
        room: "Living Room",
        state: "on",
        supported_color_modes: ["onoff"],
        online: true,
        allowlisted: false,
        last_updated_utc: "2026-12-25T10:00:00Z",
      },
    ],
    switches: [],
    sensors: [],
    rooms: [
      {
        room: "Office Room",
        climate_ids: ["climate.living_room_ac1"],
        switch_ids: [],
        light_ids: [],
        sensor_ids: [],
        temperature_c: 20,
        humidity_pct: null,
        power_kw: null,
        energy_kwh_today: null,
      },
      {
        room: "Living Room",
        climate_ids: [],
        switch_ids: [],
        light_ids: ["light.living_room_living_room_lamp_dnd"],
        sensor_ids: [],
        temperature_c: null,
        humidity_pct: null,
        power_kw: null,
        energy_kwh_today: null,
      },
    ],
    safety_alerts: [],
    automation_rules: [],
    automation_executions: [],
    recent_events: [],
    last_event_received: null,
    last_successful_connection_utc: "2026-12-25T10:00:00Z",
    last_sync_at_utc: "2026-12-25T10:00:00Z",
    last_error_code: null,
    last_error_detail: null,
    reconnect_attempts: 0,
    lock_monitoring_only: true,
  };

  const html = renderToStaticMarkup(
    createElement(HomeAssistantSection, {
      role: "ADMIN_PARENT",
      haIntegration: lockedHaSnap,
      surfaceMode: "smart_home",
      stepUpValid: true,
      busy: false,
      onConnect: () => {},
      onTestConnection: () => {},
      onSyncEntities: () => {},
      onDisconnect: () => {},
      onAllowlistEntity: () => {},
      onAllowlistEntitiesBatch: () => {},
      onControlClimate: () => {},
      onControlLight: () => {},
      onControlLock: () => {},
    }),
  );

  assert.doesNotMatch(html, /Control locked — open Details to allow/);
  assert.match(html, /Enable all climate, light &amp; plug controls \(2\)/);
  assert.match(html, /Allow Control/);
  assert.match(html, /Allow Lock/);
  assert.match(html, /Individual approval required/);
});

test("SignInView embeds Experience HOMEGUARD product film and vercel.json excludes media/images from SPA fallback", () => {
  const html = renderToStaticMarkup(
    createElement(SignInView, {
      busy: false,
      error: null,
      devAvailable: false,
      onLogin: () => {},
      onStartDemo: () => {},
    }),
  );

  assert.match(html, /Experience HOMEGUARD\./);
  assert.match(
    html,
    /Discover how HOMEGUARD brings your home, intelligence and everyday life together\./,
  );
  assert.match(html, /A home that thinks ahead\./);
  assert.match(html, /src="\/media\/homeguard-product-film\.mp4"/);
  assert.match(html, /poster="\/images\/hero-sanctuary\.jpg"/);
  assert.match(html, /preload="none"/);
  assert.match(html, /playsInline=""/);
  assert.match(html, /kind="captions"/);
  assert.match(html, /src="\/media\/homeguard-product-film\.vtt"/);
  assert.match(html, /aria-label="Play HOMEGUARD product film"/);
  assert.match(html, /aria-label="Seek video"/);
  assert.match(html, /aria-label="Mute video"/);
  assert.match(html, /aria-label="Toggle fullscreen"/);
  assert.match(html, /Read transcript/);

  const vercelConfig = JSON.parse(
    readFileSync(new URL("../vercel.json", import.meta.url), "utf8"),
  );
  const rewriteSource = vercelConfig.rewrites?.[0]?.source ?? "";
  assert.match(rewriteSource, /media\//);
  assert.match(rewriteSource, /images\//);
});

test("Restored orange HomeView eliminates oversized decorative images and exposes live HA quick controls", () => {
  const html = renderToStaticMarkup(
    createElement(HomeView, {
      snapshot: null,
      routines: [],
      door: null,
      readiness: null,
      haIntegration: {
        enabled: true,
        base_url: "http://192.168.64.3:80",
        status: "CONNECTED",
        ws_status: "CONNECTED",
        version: "2026.12.0",
        location_name: "Home",
        total_entity_count: 4,
        available_device_count: 4,
        allowlisted_switch_count: 1,
        locks: [
          {
            entity_id: "lock.lock_ultra_1b74",
            friendly_name: "Lock Ultra",
            state: "locked",
            online: true,
            room: "Front Door",
            door_entity_id: "binary_sensor.lock_ultra_1b74",
            door_state: "closed",
            door_last_changed_utc: null,
            battery_pct: 92,
            half_locked: false,
            unclosed_alarm: false,
            unlocked_alarm: false,
            auto_lock_paused: false,
            calibrated: true,
            keypad_entity_prefix: null,
            keypad_battery_pct: null,
            keypad_duress_alarm: false,
            keypad_tamper: false,
            allowlisted: false,
            last_updated_utc: null,
            source: "HOME_ASSISTANT",
          },
        ],
        lights: [
          {
            entity_id: "light.living_room_lamp",
            friendly_name: "Living Room Lamp",
            state: "off",
            online: true,
            brightness_pct: null,
            color_mode: "onoff",
            supported_color_modes: ["onoff"],
            allowlisted: true,
            last_updated_utc: null,
            room: "Living Room",
            source: "HOME_ASSISTANT",
          },
        ],
        switches: [
          {
            entity_id: "switch.meross_plug",
            friendly_name: "Meross Plug",
            state: "on",
            online: true,
            device_class: "outlet",
            is_meross_candidate: true,
            allowlisted: true,
            last_updated_utc: null,
            room: "Office Room",
            power_kw: 0.14,
            source: "HOME_ASSISTANT",
          },
          {
            entity_id: "switch.piano_ac_power",
            friendly_name: "Piano AC Power",
            state: "on",
            online: true,
            device_class: "switch",
            is_meross_candidate: false,
            allowlisted: true,
            last_updated_utc: null,
            room: "Piano Room",
            source: "HOME_ASSISTANT",
          },
        ],
        climates: [
          {
            entity_id: "climate.living_room_ac",
            friendly_name: "Piano Room AC",
            state: "cool",
            hvac_action: "cooling",
            current_temperature: 23,
            target_temperature: 21,
            min_temp: 16,
            max_temp: 30,
            target_temp_step: 1,
            temperature_unit: "°C",
            hvac_modes: ["off", "cool", "heat"],
            fan_mode: "auto",
            fan_modes: ["auto"],
            swing_mode: null,
            swing_modes: [],
            humidity_pct: 52,
            outside_temperature: 14,
            power_kw: 0.45,
            energy_kwh_today: 2.1,
            paired_power_switch_id: "switch.piano_ac_power",
            online: true,
            allowlisted: true,
            last_updated_utc: null,
            room: "Piano Room",
            source: "HOME_ASSISTANT",
          },
        ],
        sensors: [],
        rooms: [
          {
            room: "Piano Room",
            climate_ids: ["climate.living_room_ac"],
            switch_ids: [],
            light_ids: [],
            sensor_ids: [],
            temperature_c: 23,
            humidity_pct: 52,
            power_kw: 0.45,
            energy_kwh_today: 2.1,
          },
        ],
        safety_alerts: [],
        automation_rules: [],
        automation_executions: [],
        recent_events: [],
        last_event_received: null,
        last_successful_connection_utc: null,
        last_sync_at_utc: null,
        last_error_code: null,
        last_error_detail: null,
        reconnect_attempts: 0,
        lock_monitoring_only: true,
      },
      busy: false,
      onConfirmArrival: () => {},
      onAckEmergency: () => {},
      onControlHaSwitch: () => {},
      onControlHaLight: () => {},
      onControlHaClimate: () => {},
      onNavigate: () => {},
    }),
  );

  // Scoped terracotta orange dashboard restored, ZERO decorative photos
  assert.match(html, /hg-home-terracotta/);
  assert.doesNotMatch(html, /<img\b/i);
  assert.match(html, /Quick Controls · Live Home Assistant/);
  assert.match(html, /Room-by-room summary/);
  // Monitoring-only lock safety preserved (no Unlock button)
  assert.match(html, /Lock Ultra/);
  assert.match(html, /Monitoring-only/);
  assert.doesNotMatch(html, />Unlock</);
  // Real direct ON/OFF controls + deduplicated paired AC power switch
  assert.match(html, /Living Room Lamp/);
  assert.match(html, /Turn ON/);
  assert.match(html, /Meross Plug/);
  assert.match(html, /Turn OFF/);
  assert.doesNotMatch(html, /Piano AC Power/);
  assert.match(html, /Piano Room AC/);
  assert.match(html, /Now 23°C → Set 21°C/);
});
