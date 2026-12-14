import { useEffect, useState } from "react";
import {
  describeVerificationMode,
  describeVerificationProvenance,
  formatLocalTime,
} from "./formatters.ts";
import type {
  ActiveParentSnapshot,
  Role,
  RoutineDefinition,
  RoutineStepSpec,
  VerificationStatus,
} from "./types.ts";

export interface RoutineViewProps {
  role: Role;
  snapshot: ActiveParentSnapshot | null;
  routines: RoutineDefinition[];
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
  }) => void;
  onDeleteStep?: (routineId: string, stepId: string) => void;
  onReorderSteps?: (routineId: string, stepIds: string[]) => void;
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
  busy,
  stale = false,
  onPauseSession,
  onResumeSession,
  onOverrideStep,
  onSaveStep,
  onDeleteStep,
  onReorderSteps,
}: RoutineViewProps) {
  const routine = routines[0] ?? null;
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

  const stepsKey = stepsList.map((s) => `${s.id}:${s.step_order}`).join(",");
  useEffect(() => {
    if (editingStepId === null && !title && !promptTemplate) {
      const next = nextDefaultStepMeta(stepsList);
      setStepId(next.id);
      setStepOrder(next.order);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stepsKey, editingStepId]);

  const liveStepMap = new Map(
    (snapshot?.steps ?? []).map((st) => [st.step_id, st]),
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
            <h2 className="hg-card-title">{routine?.name ?? "After-School Routine"}</h2>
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
                    <span className={badgeClass}>{provenance.label}</span>
                  </div>
                  <p className="hg-muted">{step.prompt_template}</p>
                  <div className="hg-small">
                    Expected verification: <strong>{describeVerificationMode(step.verification_mode)}</strong>
                    {" · "}
                    {provenance.description}
                    {live?.completed_at_utc ? ` · Recorded ${formatLocalTime(live.completed_at_utc)}` : ""}
                  </div>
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
            onSubmit={(e) => {
              e.preventDefault();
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
              onSaveStep({
                routineId: routine?.id ?? "routine-demo-arrival",
                step_id: stepId.trim(),
                step_order: Number(stepOrder) || 1,
                title: title.trim(),
                prompt_template: promptTemplate.trim(),
                verification_mode: verificationMode,
                sensor_id: sensorId.trim(),
                expected_sensor_event: expectedSensorEvent.trim(),
                established_physical_fact: establishedFact.trim(),
              });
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
    </div>
  );
}
