import { useEffect, useState } from "react";
import {
  describeVerificationMode,
  describeVerificationProvenance,
  formatLocalTime,
} from "./formatters.ts";
import { WeeklyIntelligenceSection } from "./WeeklyIntelligenceSection.tsx";
import type {
  ActiveParentSnapshot,
  ChoreRecurrencePattern,
  ContextEvaluationSummaryView,
  GmailEventsOverviewResponse,
  GmailStatusResponse,
  HouseholdChore,
  RecurrencePattern,
  Role,
  RoutineDefinition,
  RoutineStepSpec,
  StepConditionType,
  TaskWeekday,
  UpsertStepRulePayload,
  VerificationStatus,
  WeeklyPlanResponse,
} from "./types.ts";

export interface RoutineViewProps {
  role: Role;
  snapshot: ActiveParentSnapshot | null;
  routines: RoutineDefinition[];
  intelligenceContext?: ContextEvaluationSummaryView | null;
  busy: boolean;
  stale?: boolean;
  onPauseSession: (sessionId: string) => void;
  onResumeSession: (sessionId: string) => void;
  onOverrideStep: (
    sessionId: string,
    stepId: string,
    status: "PARENT_VERIFIED" | "UNVERIFIED",
  ) => void;
  onSaveStep: (payload: {
    routineId: string;
    step_id: string;
    step_order: number;
    title: string;
    prompt_template: string;
    verification_mode: VerificationStatus;
    sensor_id: string;
    expected_sensor_event: string;
    established_physical_fact: string;
  }) => Promise<boolean> | void;
  onDeleteStep?: (routineId: string, stepId: string) => void;
  onReorderSteps?: (routineId: string, stepIds: string[]) => void;
  stepUpValid?: boolean;
  gmailStatus?: GmailStatusResponse | null;
  gmailEvents?: GmailEventsOverviewResponse | null;
  weeklyPlan?: WeeklyPlanResponse | null;
  onAddTrustedSender?: (payload: {
    email_address: string;
    label?: string;
    can_send_incoming?: boolean;
    can_receive_notifications?: boolean;
  }) => Promise<boolean> | void;
  onRemoveTrustedSender?: (emailAddress: string) => Promise<boolean> | void;
  onSendGmailNotification?: (payload: {
    recipient_email: string;
    notification_type?: string;
    subject: string;
    body_text: string;
  }) => Promise<boolean> | void;
  onStartGmailOAuth?: () => Promise<{ authorization_url: string; state: string } | void> | void;
  onCompleteGmailOAuth?: (code: string, state: string) => Promise<boolean> | void;
  onDisconnectGmail?: () => void;
  onSyncGmail?: () => void;
  onEditProposedTask?: (
    taskId: string,
    payload: {
      title?: string;
      weekday?: TaskWeekday;
      due_date_local?: string | null;
      clear_due_date?: boolean;
      scheduled_time_local?: string | null;
      clear_time?: boolean;
      recurrence?: RecurrencePattern;
    },
  ) => Promise<boolean> | void;
  onApproveProposedTask?: (
    taskId: string,
    routineId: string,
    verificationMode: "CHILD_REPORTED" | "PARENT_VERIFIED",
  ) => void;
  onRejectProposedTask?: (taskId: string) => void;
  chores?: HouseholdChore[];
  onCreateChore?: (payload: {
    title: string;
    assigned_member_name: string;
    recurrence: ChoreRecurrencePattern;
    weekday?: string;
  }) => Promise<boolean> | void;
  onCompleteChore?: (choreId: string) => void;
  onSaveStepRule?: (stepId: string, payload: UpsertStepRulePayload) => Promise<boolean> | void;
}

function nextDefaultStepMeta(steps: RoutineStepSpec[]): { id: string; order: string } {
  const existingIds = new Set(steps.map((s) => s.id));
  const maxOrder = steps.reduce((acc, s) => Math.max(acc, s.step_order), 0);
  let idx = maxOrder + 1;
  while (existingIds.has(`step-custom-${idx}`)) {
    idx += 1;
  }
  return {
    id: `step-custom-${idx}`,
    order: String(maxOrder + 1),
  };
}

export function RoutineView({
  role,
  snapshot,
  routines,
  intelligenceContext = null,
  busy,
  stale = false,
  onPauseSession,
  onResumeSession,
  onOverrideStep,
  onSaveStep,
  onDeleteStep,
  onReorderSteps,
  stepUpValid = false,
  gmailStatus = null,
  gmailEvents = null,
  weeklyPlan = null,
  onAddTrustedSender,
  onRemoveTrustedSender,
  onSendGmailNotification,
  onStartGmailOAuth,
  onCompleteGmailOAuth,
  onDisconnectGmail,
  onSyncGmail,
  onEditProposedTask,
  onApproveProposedTask,
  onRejectProposedTask,
  chores = [],
  onCreateChore,
  onCompleteChore,
  onSaveStepRule,
}: RoutineViewProps) {
  const [selectedRoutineId, setSelectedRoutineId] = useState<string | null>(null);
  const routine =
    (selectedRoutineId ? routines.find((r) => r.id === selectedRoutineId) : undefined) ??
    (snapshot?.routine_id ? routines.find((r) => r.id === snapshot.routine_id) : undefined) ??
    routines.find((r) => r.id === "routine-demo-arrival") ??
    routines.find((r) => r.active) ??
    routines[0] ??
    null;
  const stepsList = routine?.steps ?? [];
  const defaultMeta = nextDefaultStepMeta(stepsList);
  const isAdmin = role === "ADMIN_PARENT";
  const sessionId = snapshot?.session_id ?? null;
  const sessionActive = Boolean(sessionId && !snapshot?.ended_at_utc);
  const isPaused = snapshot?.fsm_state === "PARENT_PAUSED";

  const [editingStepId, setEditingStepId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [stepId, setStepId] = useState(defaultMeta.id);
  const [stepOrder, setStepOrder] = useState(defaultMeta.order);
  const [title, setTitle] = useState("");
  const [promptTemplate, setPromptTemplate] = useState("");
  const [verificationMode, setVerificationMode] = useState<VerificationStatus>("CHILD_REPORTED");
  const [sensorId, setSensorId] = useState("");
  const [expectedSensorEvent, setExpectedSensorEvent] = useState("");
  const [establishedFact, setEstablishedFact] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [choreTitle, setChoreTitle] = useState("");
  const [choreAssignee, setChoreAssignee] = useState("");
  const [choreRecurrence, setChoreRecurrence] = useState<ChoreRecurrencePattern>("ONCE");
  const [ruleStepId, setRuleStepId] = useState<string | null>(null);
  const [ruleDependsOn, setRuleDependsOn] = useState<string>("");
  const [ruleRequiresParent, setRuleRequiresParent] = useState(false);
  const [ruleOverdueSec, setRuleOverdueSec] = useState("900");
  const [ruleConditionType, setRuleConditionType] = useState<StepConditionType>("ALWAYS");

  const stepsKey = stepsList.map((s) => `${s.id}:${s.step_order}`).join(",");
  useEffect(() => {
    if (editingStepId === null && !title && !promptTemplate) {
      const next = nextDefaultStepMeta(
        stepsKey
          ? stepsKey.split(",").map((pair) => {
              const [id, orderStr] = pair.split(":");
              return { id, step_order: Number(orderStr) || 0 } as RoutineStepSpec;
            })
          : [],
      );
      setStepId(next.id);
      setStepOrder(next.order);
    }
  }, [routine?.id, stepsKey, editingStepId, title, promptTemplate]);

  const liveStepMap = new Map(
    (snapshot?.steps ?? []).map((st) => [st.step_id, st]),
  );
  const depStepMap = new Map(
    (intelligenceContext?.step_statuses ?? []).map((st) => [st.step_id, st]),
  );

  const loadForEdit = (step: RoutineStepSpec) => {
    setValidationError(null);
    setConfirmDeleteId(null);
    setEditingStepId(step.id);
    setStepId(step.id);
    setStepOrder(String(step.step_order));
    setTitle(step.title);
    setPromptTemplate(step.prompt_template);
    setVerificationMode(step.verification_mode);
    setSensorId(step.sensor_id ?? "");
    setExpectedSensorEvent(step.expected_sensor_event ?? "");
    setEstablishedFact(step.established_physical_fact ?? "");
  };

  const resetForm = () => {
    const fresh = nextDefaultStepMeta(stepsList);
    setValidationError(null);
    setConfirmDeleteId(null);
    setEditingStepId(null);
    setStepId(fresh.id);
    setStepOrder(fresh.order);
    setTitle("");
    setPromptTemplate("");
    setVerificationMode("CHILD_REPORTED");
    setSensorId("");
    setExpectedSensorEvent("");
    setEstablishedFact("");
  };

  const moveStep = (index: number, direction: -1 | 1) => {
    if (!routine || !onReorderSteps) {
      return;
    }
    const targetIndex = index + direction;
    if (targetIndex < 0 || targetIndex >= stepsList.length) {
      return;
    }
    const nextIds = stepsList.map((s) => s.id);
    const [moved] = nextIds.splice(index, 1);
    nextIds.splice(targetIndex, 0, moved);
    onReorderSteps(routine.id, nextIds);
  };

  return (
    <div className="hg-stack">
      <section className="hg-card" aria-label="Routine management overview">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Daily Routine</p>
            <h2 className="hg-card-title">
              {routine?.name ?? "After-School Routine"}
              {routine && !routine.active ? " (Archived)" : ""}
            </h2>
            {routines.length > 1 && routine ? (
              <label className="hg-field" style={{ marginTop: "0.55rem", maxWidth: "320px" }}>
                <span className="hg-label">Select routine</span>
                <select
                  className="hg-input"
                  aria-label="Select household routine"
                  value={routine.id}
                  onChange={(e) => {
                    setSelectedRoutineId(e.target.value);
                    resetForm();
                  }}
                >
                  {routines.map((rt) => (
                    <option key={rt.id} value={rt.id}>
                      {rt.name}
                      {rt.active ? "" : " (Archived)"}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
            <p className="hg-muted">
              {stale
                ? "Showing cached routine snapshot while reconnecting — updates are paused."
                : routine
                  ? `Active window ${routine.window_start_local} – ${routine.window_end_local} (cutoff ${routine.cutoff_local})`
                  : "Guide your child step by step after school arrival."}
            </p>
          </div>
          {sessionActive && sessionId ? (
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              {isPaused ? (
                <button
                  type="button"
                  className="hg-btn hg-btn-primary"
                  disabled={busy}
                  onClick={() => onResumeSession(sessionId)}
                >
                  Resume monitoring
                </button>
              ) : (
                <button
                  type="button"
                  className="hg-btn"
                  disabled={busy || snapshot?.emergency_active}
                  onClick={() => onPauseSession(sessionId)}
                >
                  Pause monitoring
                </button>
              )}
            </div>
          ) : (
            <span className="hg-badge">
              {sessionId && snapshot?.ended_at_utc ? "Last session completed" : "No active session"}
            </span>
          )}
        </div>

        <p className="hg-small">
          Provenance distinguishes physical sensor confirmation from child self-reporting, timed steps,
          or parent verification — child voice never claims physical sensor proof.
        </p>

        <div className="hg-task-stack" style={{ marginTop: "1rem" }}>
          {stepsList.length === 0 ? (
            <p className="hg-muted">No routine steps configured yet.</p>
          ) : (
            stepsList.map((step, index) => {
              const live = liveStepMap.get(step.id);
              const dep = depStepMap.get(step.id);
              const provenance = describeVerificationProvenance({
                verification_mode: step.verification_mode,
                verification_status: live?.verification_status ?? null,
                established_physical_fact:
                  live?.established_physical_fact ?? step.established_physical_fact,
              });
              const badgeClass =
                provenance.tone === "sensor" || provenance.tone === "parent"
                  ? "hg-badge hg-badge-ok"
                  : provenance.tone === "child" ||
                      provenance.tone === "timer" ||
                      provenance.tone === "unverified"
                    ? "hg-badge hg-badge-warn"
                    : "hg-badge";

              return (
                <article key={step.id} className="hg-task-card">
                  <div className="hg-task-top">
                    <span className="hg-task-title">
                      {step.step_order}. {step.title}
                    </span>
                    <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }}>
                      {dep?.blocked ? (
                        <span className="hg-badge hg-badge-warn">Blocked</span>
                      ) : null}
                      {dep?.overdue ? (
                        <span className="hg-badge hg-badge-critical">Overdue</span>
                      ) : null}
                      <span className={badgeClass}>{provenance.label}</span>
                    </div>
                  </div>
                  <p className="hg-muted">{step.prompt_template}</p>
                  <div className="hg-small">
                    Expected verification: <strong>{describeVerificationMode(step.verification_mode)}</strong>
                    {" · "}
                    {provenance.description}
                    {live?.completed_at_utc ? ` · Recorded ${formatLocalTime(live.completed_at_utc)}` : ""}
                  </div>
                  {dep ? (
                    <div className="hg-small" style={{ marginTop: "0.2rem" }}>
                      Reminders: {dep.reminder_attempts}/{dep.max_reminders} · Overdue window{" "}
                      {dep.overdue_seconds}s
                      {dep.depends_on_step_id
                        ? ` · Prerequisite: ${stepsList.find((s) => s.id === dep.depends_on_step_id)?.title ?? dep.depends_on_step_id}`
                        : ""}
                      {dep.requires_parent_confirmation ? " · Requires parent confirmation" : ""}
                      {dep.blocked && dep.blocked_reason ? (
                        <span style={{ color: "var(--hg-amber)" }}> · {dep.blocked_reason}</span>
                      ) : null}
                    </div>
                  ) : null}
                  {step.verification_mode === "SENSOR_VERIFIED" && step.sensor_id ? (
                    <div className="hg-small">
                      Mapped sensor: <code>{step.sensor_id}</code> ({step.expected_sensor_event} →{" "}
                      {step.established_physical_fact})
                    </div>
                  ) : null}

                  <div className="hg-actions">
                    {sessionId && !snapshot?.ended_at_utc ? (
                      <>
                        <button
                          type="button"
                          className="hg-btn hg-btn-ok"
                          disabled={busy}
                          onClick={() => onOverrideStep(sessionId, step.id, "PARENT_VERIFIED")}
                        >
                          Verify as parent
                        </button>
                        <button
                          type="button"
                          className="hg-btn"
                          disabled={busy}
                          onClick={() => onOverrideStep(sessionId, step.id, "UNVERIFIED")}
                        >
                          Mark unverified
                        </button>
                      </>
                    ) : null}
                    {isAdmin ? (
                      <>
                        <button
                          type="button"
                          className="hg-btn hg-btn-ghost"
                          disabled={busy}
                          onClick={() => loadForEdit(step)}
                        >
                          Edit step
                        </button>
                        {onReorderSteps && stepsList.length > 1 ? (
                          <>
                            <button
                              type="button"
                              className="hg-btn hg-btn-ghost"
                              disabled={busy || index === 0}
                              onClick={() => moveStep(index, -1)}
                            >
                              Move up
                            </button>
                            <button
                              type="button"
                              className="hg-btn hg-btn-ghost"
                              disabled={busy || index === stepsList.length - 1}
                              onClick={() => moveStep(index, 1)}
                            >
                              Move down
                            </button>
                          </>
                        ) : null}
                        {isAdmin && onSaveStepRule ? (
                          <button
                            type="button"
                            className="hg-btn hg-btn-ghost"
                            disabled={busy}
                            onClick={() => {
                              setRuleStepId(ruleStepId === step.id ? null : step.id);
                              setRuleDependsOn(dep?.depends_on_step_id ?? "");
                              setRuleRequiresParent(Boolean(dep?.requires_parent_confirmation));
                              setRuleOverdueSec(String(dep?.overdue_seconds ?? 900));
                              setRuleConditionType(
                                dep?.depends_on_step_id
                                  ? "PREREQUISITE_COMPLETED"
                                  : dep?.requires_parent_confirmation
                                    ? "PARENT_CONFIRMED"
                                    : "ALWAYS",
                              );
                            }}
                          >
                            {ruleStepId === step.id ? "Close rule" : "Configure rule"}
                          </button>
                        ) : null}
                        {onDeleteStep && stepsList.length > 1 ? (
                          <button
                            type="button"
                            className="hg-btn hg-btn-ghost"
                            disabled={busy}
                            onClick={() => setConfirmDeleteId(step.id)}
                          >
                            Delete step
                          </button>
                        ) : null}
                      </>
                    ) : null}
                  </div>
                  {isAdmin && onSaveStepRule && ruleStepId === step.id ? (
                    <form
                      className="hg-confirm-box"
                      onSubmit={async (e) => {
                        e.preventDefault();
                        const ok = await onSaveStepRule(step.id, {
                          depends_on_step_id: ruleDependsOn ? ruleDependsOn : null,
                          requires_parent_confirmation: ruleRequiresParent,
                          overdue_after_sec: Math.max(30, Number(ruleOverdueSec) || 900),
                          condition_type: ruleConditionType,
                          condition_value: {},
                        });
                        if (ok !== false) {
                          setRuleStepId(null);
                        }
                      }}
                    >
                      <strong>Dependency &amp; Gate Rule — {step.title}</strong>
                      <div className="hg-form-grid" style={{ marginTop: "0.5rem" }}>
                        <label className="hg-field">
                          <span className="hg-label">Prerequisite step</span>
                          <select
                            className="hg-input"
                            value={ruleDependsOn}
                            onChange={(e) => {
                              setRuleDependsOn(e.target.value);
                              if (e.target.value) {
                                setRuleConditionType("PREREQUISITE_COMPLETED");
                              }
                            }}
                          >
                            <option value="">None</option>
                            {stepsList
                              .filter((other) => other.id !== step.id)
                              .map((other) => (
                                <option key={other.id} value={other.id}>
                                  {other.step_order}. {other.title}
                                </option>
                              ))}
                          </select>
                        </label>
                        <label className="hg-field">
                          <span className="hg-label">Condition type</span>
                          <select
                            className="hg-input"
                            value={ruleConditionType}
                            onChange={(e) =>
                              setRuleConditionType(e.target.value as StepConditionType)
                            }
                          >
                            <option value="ALWAYS">ALWAYS</option>
                            <option value="PARENT_CONFIRMED">PARENT_CONFIRMED</option>
                            <option value="PREREQUISITE_COMPLETED">PREREQUISITE_COMPLETED</option>
                          </select>
                        </label>
                        <label className="hg-field">
                          <span className="hg-label">Overdue threshold (sec)</span>
                          <input
                            className="hg-input"
                            type="number"
                            min={30}
                            max={14400}
                            value={ruleOverdueSec}
                            onChange={(e) => setRuleOverdueSec(e.target.value)}
                          />
                        </label>
                      </div>
                      <label style={{ display: "inline-flex", gap: "0.4rem", marginTop: "0.5rem" }}>
                        <input
                          type="checkbox"
                          checked={ruleRequiresParent}
                          onChange={(e) => setRuleRequiresParent(e.target.checked)}
                        />
                        <span className="hg-small">Require verified PARENT_CONFIRMED arrival</span>
                      </label>
                      <div className="hg-actions">
                        <button type="submit" className="hg-btn hg-btn-primary" disabled={busy}>
                          Save rule
                        </button>
                      </div>
                    </form>
                  ) : null}
                  {isAdmin && onDeleteStep && confirmDeleteId === step.id && routine ? (
                    <div className="hg-confirm-box" role="region" aria-label={`Confirm deleting ${step.title}`}>
                      <strong>Remove &ldquo;{step.title}&rdquo;?</strong>
                      <p className="hg-muted" style={{ marginTop: "0.25rem" }}>
                        Only steps without historical verification or session evidence can be deleted.
                      </p>
                      <div className="hg-actions">
                        <button
                          type="button"
                          className="hg-btn hg-btn-danger"
                          disabled={busy}
                          onClick={() => {
                            setConfirmDeleteId(null);
                            if (editingStepId === step.id) {
                              resetForm();
                            }
                            onDeleteStep(routine.id, step.id);
                          }}
                        >
                          Yes, remove step
                        </button>
                        <button
                          type="button"
                          className="hg-btn"
                          onClick={() => setConfirmDeleteId(null)}
                        >
                          Cancel
                        </button>
                      </div>
                    </div>
                  ) : null}
                </article>
              );
            })
          )}
        </div>
      </section>

      {isAdmin ? (
        <section className="hg-card" aria-label="Add or edit routine step">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Customize Routine</p>
              <h2 className="hg-card-title">
                {editingStepId ? `Edit routine step (${editingStepId})` : "Add a new routine step"}
              </h2>
            </div>
            <button type="button" className="hg-btn hg-btn-ghost" onClick={resetForm}>
              {editingStepId ? "Cancel edit" : "New step"}
            </button>
          </div>

          {validationError ? (
            <div className="hg-alert-banner hg-alert-banner-warn" role="alert">
              <span>{validationError}</span>
            </div>
          ) : null}

          <form
            onSubmit={async (e) => {
              e.preventDefault();
              const parsedOrder = Number(stepOrder);
              if (!stepId.trim()) {
                setValidationError("Please provide a valid Step ID.");
                return;
              }
              if (!Number.isInteger(parsedOrder) || parsedOrder < 1 || parsedOrder > 50) {
                setValidationError("Step Order must be a whole number between 1 and 50.");
                return;
              }
              if (!title.trim() || !promptTemplate.trim()) {
                setValidationError("Please enter both a step title and child guidance prompt.");
                return;
              }
              if (
                verificationMode === "SENSOR_VERIFIED" &&
                (!sensorId.trim() || !expectedSensorEvent.trim() || !establishedFact.trim())
              ) {
                setValidationError(
                  "Sensor-verified steps require a Sensor ID, Expected Sensor Event, and Established Physical Fact.",
                );
                return;
              }
              setValidationError(null);
              const ok = await onSaveStep({
                routineId: routine?.id ?? "routine-demo-arrival",
                step_id: stepId.trim(),
                step_order: parsedOrder,
                title: title.trim(),
                prompt_template: promptTemplate.trim(),
                verification_mode: verificationMode,
                sensor_id: sensorId.trim(),
                expected_sensor_event: expectedSensorEvent.trim(),
                established_physical_fact: establishedFact.trim(),
              });
              if (ok !== false) {
                resetForm();
              }
            }}
          >
            <div className="hg-form-grid">
              <label className="hg-field">
                <span className="hg-label">Step ID</span>
                <input
                  className="hg-input"
                  value={stepId}
                  onChange={(e) => setStepId(e.target.value)}
                  readOnly={editingStepId !== null}
                  required
                />
              </label>
              <label className="hg-field">
                <span className="hg-label">Step Order</span>
                <input
                  className="hg-input"
                  type="number"
                  min={1}
                  max={50}
                  value={stepOrder}
                  onChange={(e) => setStepOrder(e.target.value)}
                  required
                />
              </label>
              <label className="hg-field">
                <span className="hg-label">Step Title</span>
                <input
                  className="hg-input"
                  placeholder="e.g. Hang your coat on the hook"
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  required
                />
              </label>
              <label className="hg-field">
                <span className="hg-label">Verification Method</span>
                <select
                  className="hg-input"
                  value={verificationMode}
                  onChange={(e) => setVerificationMode(e.target.value as VerificationStatus)}
                >
                  <option value="CHILD_REPORTED">Child reported</option>
                  <option value="PARENT_VERIFIED">Parent verified</option>
                  <option value="SENSOR_VERIFIED">Sensor verified (requires hardware mapping)</option>
                  <option value="DURATION_ELAPSED">Duration elapsed (timer)</option>
                  <option value="UNVERIFIED">Unverified</option>
                </select>
              </label>
            </div>

            <label className="hg-field" style={{ marginTop: "0.85rem" }}>
              <span className="hg-label">Spoken Guidance Prompt</span>
              <input
                className="hg-input"
                placeholder="e.g. Please hang your coat on the hallway hook."
                value={promptTemplate}
                onChange={(e) => setPromptTemplate(e.target.value)}
                required
              />
            </label>

            {verificationMode === "SENSOR_VERIFIED" ? (
              <div className="hg-form-grid">
                <label className="hg-field">
                  <span className="hg-label">Sensor ID</span>
                  <input
                    className="hg-input"
                    placeholder="e.g. coat-hook-1"
                    value={sensorId}
                    onChange={(e) => setSensorId(e.target.value)}
                  />
                </label>
                <label className="hg-field">
                  <span className="hg-label">Expected Sensor Event</span>
                  <input
                    className="hg-input"
                    placeholder="e.g. HOOK_LOADED"
                    value={expectedSensorEvent}
                    onChange={(e) => setExpectedSensorEvent(e.target.value)}
                  />
                </label>
                <label className="hg-field">
                  <span className="hg-label">Established Physical Fact</span>
                  <input
                    className="hg-input"
                    placeholder="e.g. coat_hook_contact_closed"
                    value={establishedFact}
                    onChange={(e) => setEstablishedFact(e.target.value)}
                  />
                </label>
              </div>
            ) : null}

            <div className="hg-actions">
              <button type="submit" className="hg-btn hg-btn-primary" disabled={busy}>
                Save routine step
              </button>
            </div>
          </form>
        </section>
      ) : null}

      {isAdmin && onCreateChore ? (
        <section className="hg-card" aria-label="Household chores and shared responsibilities">
          <div className="hg-card-header">
            <div>
              <p className="hg-eyebrow">Household Responsibility Manager</p>
              <h2 className="hg-card-title">Family chores &amp; recurring cleaning</h2>
            </div>
            <span className="hg-badge">
              Pending: {chores.filter((c) => c.status === "PENDING").length}
            </span>
          </div>

          {chores.length === 0 ? (
            <p className="hg-muted">No household chores assigned yet.</p>
          ) : (
            <div className="hg-task-stack">
              {chores.map((chore) => (
                <div key={chore.id} className="hg-health-row">
                  <div>
                    <strong>{chore.title}</strong>{" "}
                    <span className="hg-badge">{chore.assigned_member_name}</span>
                    <span className="hg-badge" style={{ marginLeft: "0.35rem" }}>
                      {chore.recurrence}
                    </span>
                    <div className="hg-small" style={{ marginTop: "0.2rem" }}>
                      {chore.status === "COMPLETED" && chore.completed_at_utc
                        ? `Completed (${chore.verification_status ?? "PARENT_VERIFIED"}) by ${chore.completed_by ?? "member"} · ${formatLocalTime(chore.completed_at_utc)}`
                        : `Max reminders capped at ${chore.max_reminders}${chore.occurrence_date_local ? ` · ${chore.occurrence_date_local}` : ""}`}
                    </div>
                  </div>
                  <div className="hg-row-actions">
                    <span
                      className={`hg-badge ${chore.status === "COMPLETED" ? "hg-badge-ok" : "hg-badge-warn"}`}
                    >
                      {chore.status}
                    </span>
                    {chore.status === "PENDING" && onCompleteChore ? (
                      <button
                        type="button"
                        className="hg-btn hg-btn-ok hg-btn-sm"
                        disabled={busy}
                        onClick={() => onCompleteChore(chore.id)}
                      >
                        Mark done
                      </button>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          )}

          <form
            style={{ marginTop: "0.9rem", borderTop: "1px solid var(--hg-border)", paddingTop: "0.85rem" }}
            onSubmit={async (e) => {
              e.preventDefault();
              if (!choreTitle.trim() || !choreAssignee.trim()) return;
              const ok = await onCreateChore({
                title: choreTitle.trim(),
                assigned_member_name: choreAssignee.trim(),
                recurrence: choreRecurrence,
              });
              if (ok !== false) {
                setChoreTitle("");
                setChoreAssignee("");
              }
            }}
          >
            <strong>Assign household chore</strong>
            <div className="hg-form-grid">
              <input
                className="hg-input"
                placeholder="Chore (e.g. Empty dishwasher)"
                value={choreTitle}
                onChange={(e) => setChoreTitle(e.target.value)}
                required
              />
              <input
                className="hg-input"
                placeholder="Assigned member"
                value={choreAssignee}
                onChange={(e) => setChoreAssignee(e.target.value)}
                required
              />
              <select
                className="hg-input"
                value={choreRecurrence}
                onChange={(e) => setChoreRecurrence(e.target.value as ChoreRecurrencePattern)}
              >
                <option value="ONCE">Once</option>
                <option value="DAILY">Daily</option>
                <option value="WEEKDAYS">Weekdays</option>
                <option value="WEEKLY">Weekly</option>
                <option value="CUSTOM">Custom schedule</option>
              </select>
            </div>
            <div className="hg-actions">
              <button type="submit" className="hg-btn hg-btn-sm" disabled={busy}>
                Assign chore
              </button>
            </div>
          </form>
        </section>
      ) : null}

      {isAdmin && onSyncGmail && onApproveProposedTask && onRejectProposedTask ? (
        <WeeklyIntelligenceSection
          gmailStatus={gmailStatus}
          gmailEvents={gmailEvents}
          weeklyPlan={weeklyPlan}
          routines={routines}
          stepUpValid={stepUpValid}
          busy={busy}
          onStartGmailOAuth={onStartGmailOAuth ?? (() => {})}
          onCompleteGmailOAuth={onCompleteGmailOAuth ?? (async () => false)}
          onDisconnectGmail={onDisconnectGmail ?? (() => {})}
          onSyncGmail={onSyncGmail}
          onEditTask={onEditProposedTask ?? (async () => false)}
          onApproveTask={onApproveProposedTask}
          onRejectTask={onRejectProposedTask}
          onAddTrustedSender={onAddTrustedSender}
          onRemoveTrustedSender={onRemoveTrustedSender}
          onSendGmailNotification={onSendGmailNotification}
        />
      ) : null}
    </div>
  );
}
