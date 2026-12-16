import { ClockPanel } from "./ClockPanel.tsx";
import {
  describeArrivalStatus,
  describeDoorHealth,
  describeFsmState,
  describeMicState,
  describeVerificationProvenance,
  formatLocalTime,
} from "./formatters.ts";
import type {
  ActiveParentSnapshot,
  ActiveParentStepView,
  DashboardTab,
  DoorStateResponse,
  GatewayStatusResponse,
  HouseholdBriefingResponse,
  HouseholdOverviewResponse,
  ReadinessResponse,
  RoutineDefinition,
} from "./types.ts";

const DEFAULT_HOME_STEPS: ReadonlyArray<{
  step_id: string;
  step_order: number;
  title: string;
}> = [
  { step_id: "default-1", step_order: 1, title: "Put your backpack in its place" },
  { step_id: "default-2", step_order: 2, title: "Wash your hands" },
  { step_id: "default-3", step_order: 3, title: "Drink some water" },
];

export interface HomeViewProps {
  snapshot: ActiveParentSnapshot | null;
  routines: RoutineDefinition[];
  door: DoorStateResponse | null;
  readiness: ReadinessResponse | null;
  householdOverview?: HouseholdOverviewResponse | null;
  gatewayStatus?: GatewayStatusResponse | null;
  briefing?: HouseholdBriefingResponse | null;
  busy: boolean;
  stale?: boolean;
  onConfirmArrival: (sessionId: string) => void;
  onAckEmergency: (alertId: string) => void;
  onNavigate: (tab: DashboardTab) => void;
}

export function HomeView({
  snapshot,
  routines,
  door,
  readiness,
  householdOverview = null,
  gatewayStatus = null,
  briefing = null,
  busy,
  stale = false,
  onConfirmArrival,
  onAckEmergency,
  onNavigate,
}: HomeViewProps) {
  const arrivalInfo = describeArrivalStatus(snapshot?.arrival_status);
  const micInfo = describeMicState(snapshot?.mic_state);
  const doorSummary = describeDoorHealth(snapshot?.door_adapter_health ?? door?.health_state);

  const primaryRoutine =
    (snapshot?.routine_id ? routines.find((r) => r.id === snapshot.routine_id) : undefined) ??
    routines.find((r) => r.id === "routine-demo-arrival") ??
    routines.find((r) => r.active) ??
    routines[0] ??
    null;

  const stepsToShow: ActiveParentStepView[] =
    snapshot && snapshot.steps.length > 0
      ? snapshot.steps
      : primaryRoutine?.steps.length
        ? primaryRoutine.steps.map((st) => ({
            step_id: st.id,
            step_order: st.step_order,
            title: st.title,
            verification_mode: st.verification_mode,
            verification_status: null,
            reason: null,
            sensor_id: st.sensor_id,
            expected_sensor_event: st.expected_sensor_event,
            established_physical_fact: st.established_physical_fact,
            completed_at_utc: null,
          }))
        : DEFAULT_HOME_STEPS.map((st) => ({
            step_id: st.step_id,
            step_order: st.step_order,
            title: st.title,
            verification_mode: "CHILD_REPORTED",
            verification_status: null,
            reason: null,
            sensor_id: null,
            expected_sensor_event: null,
            established_physical_fact: null,
            completed_at_utc: null,
          }));

  const completedCount = stepsToShow.filter((st) => st.verification_status !== null).length;
  const progressPct =
    stepsToShow.length > 0 ? Math.round((completedCount / stepsToShow.length) * 100) : 0;

  const canConfirmArrival =
    snapshot?.session_id != null &&
    !snapshot?.ended_at_utc &&
    (snapshot.arrival_status === "DOOR_OPEN_DETECTED" ||
      snapshot.arrival_status === "CHILD_SELF_CONFIRMED");

  const safetyNeedsAttention = Boolean(
    snapshot?.emergency_active ||
      snapshot?.help_active ||
      snapshot?.help_escalated ||
      snapshot?.storage_unavailable ||
      snapshot?.degraded_mode,
  );

  const isSimulatedDoor = Boolean(door?.adapter_id?.startsWith("simulator"));
  const rawDoorHealth = (snapshot?.door_adapter_health ?? door?.health_state ?? "").toLowerCase();
  const doorBadge = (() => {
    if (readiness?.checks.door_adapter === "disabled") {
      return { className: "hg-badge", label: "Hardware pending" };
    }
    if (rawDoorHealth === "offline" || rawDoorHealth === "stopped") {
      return {
        className: "hg-badge hg-badge-warn",
        label: isSimulatedDoor ? "Offline (Simulated)" : "Offline",
      };
    }
    if (rawDoorHealth === "degraded") {
      return {
        className: "hg-badge hg-badge-warn",
        label: isSimulatedDoor ? "Intermittent (Simulated)" : "Intermittent",
      };
    }
    if (rawDoorHealth === "healthy" || rawDoorHealth === "ok") {
      return {
        className: isSimulatedDoor ? "hg-badge hg-badge-warn" : "hg-badge hg-badge-ok",
        label: isSimulatedDoor ? "Simulated" : "Ready",
      };
    }
    if (readiness?.checks.door_adapter === "unavailable") {
      return { className: "hg-badge hg-badge-warn", label: "Unavailable" };
    }
    if (isSimulatedDoor) {
      return { className: "hg-badge hg-badge-warn", label: "Simulated" };
    }
    return { className: "hg-badge", label: "Standby" };
  })();

  const doorPhysicalLabel =
    door?.door_state === "OPEN"
      ? "Open"
      : door?.door_state === "CLOSED"
        ? "Closed"
        : snapshot?.latest_door_event?.event_type === "DOOR_OPENED"
          ? "Recently opened"
          : "Standby";

  return (
    <div className="hg-stack">
      {snapshot?.emergency_active ? (
        <div className="hg-alert-banner hg-alert-banner-critical" role="alert">
          <div>
            <strong>Emergency Alert Active</strong>
            <div className="hg-small" style={{ color: "inherit", marginTop: "0.2rem" }}>
              {snapshot.alarm_silenced
                ? "Alarm has been silenced locally. Emergency stays active until cleared in Safety."
                : "Routine paused immediately. Please check Safety Center right away."}
            </div>
          </div>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            {!snapshot.alarm_silenced ? (
              <button
                type="button"
                className="hg-btn hg-btn-danger"
                disabled={busy}
                onClick={() => onAckEmergency(snapshot.alert_id ?? "ram-alert")}
              >
                Silence alarm
              </button>
            ) : null}
            <button
              type="button"
              className="hg-btn"
              onClick={() => onNavigate("safety")}
            >
              Open Safety Center
            </button>
          </div>
        </div>
      ) : snapshot?.storage_unavailable || snapshot?.degraded_mode ? (
        <div className="hg-alert-banner hg-alert-banner-warn" role="alert">
          <div>
            <strong>Storage recovery needed</strong>
            <div className="hg-small" style={{ color: "inherit", marginTop: "0.2rem" }}>
              Encrypted storage is currently paused for safety. New events cannot be saved until recovered.
            </div>
          </div>
          <button type="button" className="hg-btn" onClick={() => onNavigate("safety")}>
            Review recovery
          </button>
        </div>
      ) : snapshot?.help_active || snapshot?.help_escalated ? (
        <div className="hg-alert-banner hg-alert-banner-warn" role="status">
          <div>
            <strong>
              {snapshot.help_escalated
                ? "Help request needs parent attention"
                : "Child asked for help — routine paused"}
            </strong>
            <div className="hg-small" style={{ color: "inherit", marginTop: "0.2rem" }}>
              Prompts are paused until the help check is resolved.
            </div>
          </div>
          <button type="button" className="hg-btn" onClick={() => onNavigate("safety")}>
            View in Safety
          </button>
        </div>
      ) : null}

      <div
        className={
          snapshot?.emergency_active ||
          snapshot?.storage_unavailable ||
          snapshot?.degraded_mode ||
          snapshot?.help_active ||
          snapshot?.help_escalated
            ? "hg-clock-solo"
            : "hg-home-hero"
        }
      >
        <ClockPanel />

        {!(
          snapshot?.emergency_active ||
          snapshot?.storage_unavailable ||
          snapshot?.degraded_mode ||
          snapshot?.help_active ||
          snapshot?.help_escalated
        ) ? (
          <section className="hg-card hg-card-soft hg-household-card" aria-label="Household status">
            <div className="hg-card-header" style={{ marginBottom: "0.75rem" }}>
              <div>
                <p className="hg-eyebrow">Household status</p>
                <h2 className="hg-card-title">
                  {stale ? "Last known status (offline)" : "Household calm"}
                </h2>
              </div>
              <span className={`hg-badge ${stale ? "hg-badge-warn" : "hg-badge-ok"}`}>
                {stale ? "Live status unverified" : "All safety checks clear"}
              </span>
            </div>
            <p className="hg-lead">{describeFsmState(snapshot?.fsm_state)}</p>
            <p className="hg-muted" style={{ marginTop: "0.45rem" }}>
              {stale
                ? "Showing cached household state while reconnecting to the local hub."
                : completedCount > 0
                  ? `${completedCount} of ${stepsToShow.length} routine steps completed today.`
                  : "Ready to guide your child gently through today's arrival steps."}
            </p>
          </section>
        ) : null}
      </div>

      <div className="hg-grid-2">
        {/* Arrival Card */}
        <section className="hg-card" aria-label="Home arrival summary">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Arrival</p>
              <h2 className="hg-card-title">{arrivalInfo.headline}</h2>
            </div>
            <span
              className={`hg-badge ${
                arrivalInfo.tone === "ok"
                  ? "hg-badge-ok"
                  : arrivalInfo.tone === "warn"
                    ? "hg-badge-warn"
                    : ""
              }`}
            >
              {arrivalInfo.identityVerifiedLabel}
            </span>
          </div>

          <p className="hg-muted">{arrivalInfo.detail}</p>

          <dl className="hg-kv">
            <dt>Front door</dt>
            <dd>{doorPhysicalLabel}</dd>
            <dt>Latest arrival event</dt>
            <dd>
              {snapshot?.latest_door_event
                ? formatLocalTime(snapshot.latest_door_event.occurred_at_utc)
                : formatLocalTime(snapshot?.started_at_utc)}
            </dd>
          </dl>

          {canConfirmArrival && snapshot?.session_id ? (
            <div className="hg-actions">
              <button
                type="button"
                className="hg-btn hg-btn-primary"
                disabled={busy}
                onClick={() => onConfirmArrival(snapshot.session_id!)}
              >
                Confirm arrival as parent
              </button>
            </div>
          ) : null}
        </section>

        {/* Safety Overview Card */}
        <section
          className={`hg-card ${
            snapshot?.emergency_active
              ? "hg-card-critical"
              : safetyNeedsAttention
                ? "hg-card-attention"
                : ""
          }`}
          aria-label="Safety overview"
        >
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Safety</p>
              <h2 className="hg-card-title">
                {snapshot?.emergency_active
                  ? "Immediate attention needed"
                  : safetyNeedsAttention
                    ? "Parent check recommended"
                    : "Home safety is clear"}
              </h2>
            </div>
            <span
              className={`hg-badge ${
                snapshot?.emergency_active
                  ? "hg-badge-critical"
                  : safetyNeedsAttention
                    ? "hg-badge-warn"
                    : "hg-badge-ok"
              }`}
            >
              {snapshot?.emergency_active
                ? "Emergency"
                : safetyNeedsAttention
                  ? "Attention"
                  : "Normal"}
            </span>
          </div>

          <dl className="hg-kv">
            <dt>Help requests</dt>
            <dd>
              {snapshot?.help_escalated
                ? "Escalated — unresolved help request"
                : snapshot?.help_active
                  ? "Active — child asked for help"
                  : "None active"}
            </dd>
            <dt>Emergency status</dt>
            <dd>
              {snapshot?.emergency_active
                ? snapshot.alarm_silenced
                  ? "Active (alarm silenced locally)"
                  : "Active — alarm sounding"
                : "No active emergency"}
            </dd>
            <dt>Parent action</dt>
            <dd>{safetyNeedsAttention ? "Review in Safety Center" : "No action required"}</dd>
          </dl>

          <div className="hg-actions">
            <button type="button" className="hg-btn" onClick={() => onNavigate("safety")}>
              Open Safety Center
            </button>
          </div>
        </section>

        {/* Routine Overview Card */}
        <section className="hg-card" aria-label="Daily routine overview">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Daily Routine</p>
              <h2 className="hg-card-title">
                {completedCount} of {stepsToShow.length} steps completed
              </h2>
            </div>
            <button type="button" className="hg-btn" onClick={() => onNavigate("routine")}>
              Manage routine
            </button>
          </div>

          <div
            className="hg-progress-track"
            role="progressbar"
            aria-valuemin={0}
            aria-valuemax={stepsToShow.length}
            aria-valuenow={completedCount}
          >
            <div className="hg-progress-fill" style={{ width: `${progressPct}%` }} />
          </div>

          <div className="hg-task-stack">
            {stepsToShow.map((step) => {
              const prov = describeVerificationProvenance(step);
              const isCurrent = snapshot?.current_step_id === step.step_id;
              const badgeClass =
                prov.tone === "sensor" || prov.tone === "parent"
                  ? "hg-badge hg-badge-ok"
                  : prov.tone === "child" || prov.tone === "timer" || prov.tone === "unverified"
                    ? "hg-badge hg-badge-warn"
                    : isCurrent
                      ? "hg-badge hg-badge-accent"
                      : "hg-badge";
              const cardClass =
                prov.tone === "sensor" || prov.tone === "parent"
                  ? "hg-task-card hg-task-card-completed"
                  : prov.tone === "child" || prov.tone === "timer"
                    ? "hg-task-card hg-task-card-child"
                    : isCurrent
                      ? "hg-task-card hg-task-card-active"
                      : "hg-task-card";
              return (
                <div key={step.step_id} className={cardClass}>
                  <div className="hg-task-top">
                    <span className="hg-task-title">
                      {step.step_order}. {step.title}
                    </span>
                    <span className={badgeClass}>{prov.label}</span>
                  </div>
                  <div className="hg-small">{prov.description}</div>
                </div>
              );
            })}
          </div>
        </section>

        {/* Device Health Card */}
        <section className="hg-card" aria-label="Household device health">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Device Health</p>
              <h2 className="hg-card-title">Local privacy &amp; sensors</h2>
            </div>
          </div>

          <div className="hg-health-list">
            <div className="hg-health-row">
              <div>
                <strong>Door sensor{isSimulatedDoor ? " (Simulated)" : ""}</strong>
                <div className="hg-small">{doorSummary}</div>
              </div>
              <span className={doorBadge.className}>{doorBadge.label}</span>
            </div>

            <div className="hg-health-row">
              <div>
                <strong>Local encrypted storage</strong>
                <div className="hg-small">
                  {snapshot?.storage_unavailable
                    ? "Storage unavailable — events not saved"
                    : "Encrypted storage healthy"}
                </div>
              </div>
              <span
                className={`hg-badge ${
                  snapshot?.storage_unavailable ? "hg-badge-warn" : "hg-badge-ok"
                }`}
              >
                {snapshot?.storage_unavailable ? "Attention" : "Healthy"}
              </span>
            </div>

            <div className="hg-health-row">
              <div>
                <strong>Microphone privacy</strong>
                <div className="hg-small">{micInfo.label}</div>
              </div>
              <span className="hg-badge">0s disk retention</span>
            </div>
          </div>

          <details className="hg-details">
            <summary>Technical details</summary>
            <dl className="hg-kv">
              <dt>Adapter status</dt>
              <dd>{snapshot?.door_adapter_health ?? door?.health_state ?? "unknown"}</dd>
              <dt>Database check</dt>
              <dd>{readiness?.checks.database ?? (snapshot?.storage_unavailable ? "degraded" : "ok")}</dd>
              <dt>Microphone state</dt>
              <dd>{snapshot?.mic_state ?? "CAPTURE_INACTIVE"}</dd>
              <dt>Recovery gate</dt>
              <dd>{snapshot?.recovery_gate_state ?? "NORMAL_OPERATION"}</dd>
            </dl>
          </details>
        </section>
      </div>

      {householdOverview || gatewayStatus ? (
        <div className="hg-grid-2">
          <section className="hg-card" aria-label="Household coordinator highlights">
            <div className="hg-card-header">
              <div>
                <p className="hg-eyebrow">Household Pulse</p>
                <h2 className="hg-card-title">
                  {householdOverview?.household.name ?? "Primary Household"} highlights
                </h2>
              </div>
              <button type="button" className="hg-btn hg-btn-ghost" onClick={() => onNavigate("family")}>
                Open Family
              </button>
            </div>
            <dl className="hg-kv">
              <dt>{briefing?.headline ?? "Proactive briefing"}</dt>
              <dd>{briefing?.summary ?? "Evaluating household schedules & inventory"}</dd>
              <dt>Pending chores</dt>
              <dd>
                {(householdOverview?.chores ?? []).filter((c) => c.status === "PENDING").length}
              </dd>
              <dt>Low-stock alerts</dt>
              <dd>
                {(householdOverview?.resources ?? []).filter((r) => r.low_stock).length}
              </dd>
              <dt>Upcoming dates</dt>
              <dd>
                {(householdOverview?.important_dates ?? [])
                  .slice(0, 2)
                  .map((d) => `${d.title} (${d.date_mm_dd})`)
                  .join(" · ") || "None scheduled"}
              </dd>
              <dt>Announcements</dt>
              <dd>
                {householdOverview?.announcements[0]?.title ?? "No active announcements"}
              </dd>
            </dl>
          </section>

          <section className="hg-card" aria-label="Integration gateway status">
            <div className="hg-card-header">
              <div>
                <p className="hg-eyebrow">Local-First Gateway</p>
                <h2 className="hg-card-title">Connected services &amp; offline mode</h2>
              </div>
              <button type="button" className="hg-btn hg-btn-ghost" onClick={() => onNavigate("operations")}>
                Operations
              </button>
            </div>
            <dl className="hg-kv">
              <dt>Connectivity policy</dt>
              <dd>
                {gatewayStatus?.offline_mode
                  ? "Strict Offline Mode (external egress paused)"
                  : "Local-first with allowlisted Gmail gateway"}
              </dd>
              <dt>Local AI (Ollama)</dt>
              <dd>{gatewayStatus?.local_ai.detail ?? "Deterministic offline companion ready"}</dd>
              <dt>Home Assistant</dt>
              <dd>{gatewayStatus?.home_assistant.mode ?? "SIMULATOR_FALLBACK"}</dd>
              <dt>Gmail sync</dt>
              <dd>{gatewayStatus?.gmail_status ?? "DISCONNECTED"}</dd>
            </dl>
          </section>
        </div>
      ) : null}
    </div>
  );
}
