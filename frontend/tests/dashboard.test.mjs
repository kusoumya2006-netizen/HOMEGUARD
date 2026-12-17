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
import { HomeView } from "../node_modules/.tmp-test-dist/HomeView.js";
import { RoutineView } from "../node_modules/.tmp-test-dist/RoutineView.js";
import { WeeklyIntelligenceSection } from "../node_modules/.tmp-test-dist/WeeklyIntelligenceSection.js";
import { FamilyView } from "../node_modules/.tmp-test-dist/FamilyView.js";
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
        required_scope: "https://www.googleapis.com/auth/gmail.readonly",
        redirect_uri: "http://127.0.0.1:5173/gmail-callback",
        setup_requirements: ["HOMEGUARD_GMAIL__CLIENT_ID"],
        status: "CONNECTED",
        granted_scope: "https://www.googleapis.com/auth/gmail.readonly",
        token_expires_at_utc: "2026-12-16T11:00:00Z",
        account_hint: null,
        last_sync_at_utc: "2026-12-16T10:00:00Z",
        last_sync_status: "synced_3_messages_2_new",
        last_error_code: null,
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
  await client.syncGmailMessages();
  await client.editProposedTask("gtask-1", { weekday: "TUESDAY" });
  await client.approveProposedTask("gtask-1", "routine-demo-arrival", "CHILD_REPORTED");
  await client.rejectProposedTask("gtask-2");
  await client.disconnectGmail(true);
  assert.match(calls[0].url, /\/api\/v1\/gmail\/status$/);
  assert.equal(calls[1].method, "POST");
  assert.equal(calls[1].csrf, "csrf-gmail");
  assert.equal(calls[2].method, "PATCH");
  assert.match(calls[3].url, /\/api\/v1\/gmail\/tasks\/gtask-1\/approve$/);
  assert.match(calls[4].url, /\/api\/v1\/gmail\/tasks\/gtask-2\/reject$/);
  assert.match(calls[5].url, /\/api\/v1\/gmail\/disconnect$/);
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
