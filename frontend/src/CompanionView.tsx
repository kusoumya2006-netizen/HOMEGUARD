import { useState } from "react";
import type {
  CompanionChatResponse,
  GatewayStatusResponse,
  HouseholdBriefingResponse,
  HouseholdMemoryEntry,
  Role,
} from "./types.ts";

export interface CompanionChatTurn {
  id: string;
  sender: "user" | "companion";
  text: string;
  meta?: CompanionChatResponse;
}

export type BriefingHorizonChoice = "auto" | "morning" | "afternoon" | "evening" | "weekly";

const PROACTIVE_STARTERS: ReadonlyArray<string> = [
  "I have an assignment due tomorrow.",
  "We are running out of groceries.",
  "We have guests coming this weekend.",
  "I have three things to finish tomorrow.",
];

export interface CompanionViewProps {
  role: Role;
  gatewayStatus: GatewayStatusResponse | null;
  briefing?: HouseholdBriefingResponse | null;
  briefingHorizon?: BriefingHorizonChoice;
  memories: HouseholdMemoryEntry[];
  turns: CompanionChatTurn[];
  busy: boolean;
  onChangeHorizon?: (horizon: BriefingHorizonChoice) => void;
  onApplyRecommendation?: (
    actionKind: string,
    actionPayload: Record<string, unknown>,
    label: string,
  ) => Promise<void> | void;
  onSendMessage: (message: string, audience: "parent" | "child") => Promise<void> | void;
  onSaveMemory: (payload: {
    category: HouseholdMemoryEntry["category"];
    title: string;
    content: string;
    visibility_scope: "HOUSEHOLD_SHARED" | "PARENT_PRIVATE";
  }) => Promise<boolean> | void;
  onDeleteMemory: (memoryId: string) => void;
}

export function CompanionView({
  role,
  gatewayStatus,
  briefing = null,
  briefingHorizon = "auto",
  memories,
  turns,
  busy,
  onChangeHorizon,
  onApplyRecommendation,
  onSendMessage,
  onSaveMemory,
  onDeleteMemory,
}: CompanionViewProps) {
  const isAdmin = role === "ADMIN_PARENT";
  const [message, setMessage] = useState("");
  const [audience, setAudience] = useState<"parent" | "child">("parent");
  const [memCategory, setMemCategory] = useState<HouseholdMemoryEntry["category"]>(
    "HOUSEHOLD_INSTRUCTION",
  );
  const [memTitle, setMemTitle] = useState("");
  const [memContent, setMemContent] = useState("");
  const [memScope, setMemScope] = useState<"HOUSEHOLD_SHARED" | "PARENT_PRIVATE">(
    "HOUSEHOLD_SHARED",
  );

  const aiHealth = gatewayStatus?.local_ai;

  return (
    <div className="hg-grid-2">
      <section className="hg-card" aria-label="HOMEGUARD local companion conversation">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">HOMEGUARD Companion · Local Only</p>
            <h2 className="hg-card-title">Household conversation &amp; coordination</h2>
            <p className="hg-small" style={{ marginTop: "0.25rem" }}>
              {aiHealth?.detail ??
                "Runs locally via Ollama + Qwen3 with deterministic offline fallback. Zero cloud AI."}
              {aiHealth?.acceleration_detail ? ` · ${aiHealth.acceleration_detail}` : ""}
            </p>
          </div>
          <span className={`hg-badge ${aiHealth?.available ? "hg-badge-ok" : "hg-badge-warn"}`}>
            {aiHealth?.available
              ? `Ollama: ${aiHealth.model_name}`
              : `Deterministic Fallback (${aiHealth?.model_name ?? "qwen3:8b"} offline)`}
          </span>
        </div>

        <div className="hg-row-actions" style={{ marginBottom: "0.75rem" }}>
          <button
            type="button"
            className={`hg-btn hg-btn-sm ${audience === "parent" ? "hg-btn-primary" : ""}`}
            onClick={() => setAudience("parent")}
          >
            Adult mode
          </button>
          <button
            type="button"
            className={`hg-btn hg-btn-sm ${audience === "child" ? "hg-btn-primary" : ""}`}
            onClick={() => setAudience("child")}
          >
            Child-safe mode (private memory isolated)
          </button>
        </div>

        <div className="hg-row-actions" style={{ marginBottom: "0.75rem" }}>
          {PROACTIVE_STARTERS.map((starter) => (
            <button
              key={starter}
              type="button"
              className="hg-btn hg-btn-sm hg-btn-subtle"
              disabled={busy}
              onClick={() => void onSendMessage(starter, audience)}
            >
              {starter}
            </button>
          ))}
        </div>

        <div className="hg-guide-messages" style={{ maxHeight: "340px", marginBottom: "0.85rem" }}>
          {turns.length === 0 ? (
            <p className="hg-muted">
              Try asking: &ldquo;I have an assignment due tomorrow.&rdquo; or &ldquo;We have guests coming this weekend.&rdquo;.
            </p>
          ) : (
            turns.map((turn) => {
              const pa = turn.meta?.proposed_action;
              const paKind = typeof pa?.action_kind === "string" ? pa.action_kind : null;
              const paPayload =
                pa?.action_payload && typeof pa.action_payload === "object"
                  ? (pa.action_payload as Record<string, unknown>)
                  : null;
              const paLabel =
                typeof pa?.label === "string" ? pa.label : "Confirm & Apply suggestion";
              return (
                <div
                  key={turn.id}
                  className={`hg-guide-msg ${
                    turn.sender === "user" ? "hg-guide-msg-user" : "hg-guide-msg-assistant"
                  }`}
                >
                  <p style={{ margin: 0 }}>{turn.text}</p>
                  {isAdmin && audience === "parent" && paKind && paPayload && onApplyRecommendation ? (
                    <div className="hg-actions" style={{ marginTop: "0.45rem" }}>
                      <button
                        type="button"
                        className="hg-btn hg-btn-sm hg-btn-ok"
                        disabled={busy}
                        onClick={() => void onApplyRecommendation(paKind, paPayload, paLabel)}
                      >
                        Confirm: {paLabel}
                      </button>
                    </div>
                  ) : null}
                  {turn.meta ? (
                    <p className="hg-small" style={{ marginTop: "0.3rem" }}>
                      Engine: <code>{turn.meta.engine_used}</code> · Cloud AI:{" "}
                      {turn.meta.cloud_ai_used ? "Yes" : "No"} · Memory hits: {turn.meta.memory_hits}
                    </p>
                  ) : null}
                </div>
              );
            })
          )}
        </div>

        <form
          className="hg-guide-form"
          onSubmit={async (e) => {
            e.preventDefault();
            const clean = message.trim();
            if (!clean) return;
            setMessage("");
            await onSendMessage(clean, audience);
          }}
        >
          <input
            className="hg-input"
            aria-label="Message HOMEGUARD Companion"
            placeholder="Ask about household routines, dates, groceries, or memories..."
            value={message}
            onChange={(e) => setMessage(e.target.value)}
            required
          />
          <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
            Send
          </button>
        </form>
      </section>

      <section className="hg-card" aria-label="Proactive Household Briefing and Memory">
        <div className="hg-card-header">
          <div>
            <p className="hg-eyebrow">Proactive Intelligence</p>
            <h2 className="hg-card-title">
              {briefing?.headline ?? "Daily & Weekly Household Briefing"}
            </h2>
          </div>
          {onChangeHorizon ? (
            <div className="hg-row-actions">
              {(["auto", "morning", "afternoon", "evening", "weekly"] as const).map((h) => (
                <button
                  key={h}
                  type="button"
                  className={`hg-btn hg-btn-sm ${briefingHorizon === h ? "hg-btn-primary" : ""}`}
                  onClick={() => onChangeHorizon(h)}
                >
                  {h.charAt(0).toUpperCase() + h.slice(1)}
                </button>
              ))}
            </div>
          ) : null}
        </div>

        {briefing ? (
          <div className="hg-stack" style={{ marginBottom: "1rem" }}>
            <p className="hg-small" style={{ margin: 0 }}>
              <strong>Summary:</strong> {briefing.summary}
            </p>
            <div className="hg-row-actions">
              {briefing.confirmed_facts.map((fact) => (
                <span key={fact} className="hg-badge">
                  Confirmed: {fact}
                </span>
              ))}
            </div>
            {briefing.recommendations.length === 0 ? (
              <p className="hg-small">No urgent deadlines, conflicts, or shortages flagged.</p>
            ) : (
              <div className="hg-task-stack">
                {briefing.recommendations.map((rec) => (
                  <div key={rec.id} className="hg-exp-detail-box">
                    <div className="hg-task-top">
                      <strong>{rec.title}</strong>
                      <div className="hg-row-actions">
                        <span
                          className={`hg-badge ${
                            rec.urgency === "high" ? "hg-badge-danger" : "hg-badge-warn"
                          }`}
                        >
                          {rec.urgency} · {rec.category}
                        </span>
                        {isAdmin &&
                        rec.action_kind &&
                        rec.action_payload &&
                        ["CREATE_CHORE", "ADD_GROCERY", "CREATE_MAINTENANCE"].includes(
                          rec.action_kind,
                        ) &&
                        onApplyRecommendation ? (
                          <button
                            type="button"
                            className="hg-btn hg-btn-sm hg-btn-ok"
                            disabled={busy}
                            onClick={() =>
                              void onApplyRecommendation(
                                rec.action_kind!,
                                rec.action_payload!,
                                rec.suggested_action_label,
                              )
                            }
                          >
                            Confirm: {rec.suggested_action_label}
                          </button>
                        ) : null}
                      </div>
                    </div>
                    <p className="hg-small" style={{ marginTop: "0.25rem" }}>
                      <strong>Why:</strong> {rec.why}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </div>
        ) : null}

        <div className="hg-card-header" style={{ marginTop: "0.5rem" }}>
          <div>
            <p className="hg-eyebrow">Household Memory</p>
            <h2 className="hg-card-title">Editable family notes &amp; preferences</h2>
          </div>
          <span className="hg-badge">{memories.length} saved</span>
        </div>

        <div className="hg-task-stack">
          {memories.map((m) => (
            <div key={m.id} className="hg-exp-detail-box">
              <div className="hg-task-top">
                <strong>{m.title}</strong>
                <div className="hg-row-actions">
                  <span className="hg-badge">{m.category.replaceAll("_", " ")}</span>
                  <span className={`hg-badge ${m.visibility_scope === "PARENT_PRIVATE" ? "hg-badge-warn" : ""}`}>
                    {m.visibility_scope === "PARENT_PRIVATE" ? "Parent Private" : "Shared"}
                  </span>
                  {isAdmin ? (
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm hg-btn-ghost"
                      disabled={busy}
                      onClick={() => onDeleteMemory(m.id)}
                    >
                      Delete
                    </button>
                  ) : null}
                </div>
              </div>
              <p className="hg-small" style={{ marginTop: "0.3rem" }}>
                {m.content}
              </p>
            </div>
          ))}
        </div>

        {isAdmin ? (
          <form
            style={{ marginTop: "1rem", borderTop: "1px solid var(--hg-border)", paddingTop: "0.9rem" }}
            onSubmit={async (e) => {
              e.preventDefault();
              if (!memTitle.trim() || !memContent.trim()) return;
              const ok = await onSaveMemory({
                category: memCategory,
                title: memTitle.trim(),
                content: memContent.trim(),
                visibility_scope: memScope,
              });
              if (ok !== false) {
                setMemTitle("");
                setMemContent("");
              }
            }}
          >
            <strong>Add household memory</strong>
            <div className="hg-form-grid">
              <input
                className="hg-input"
                placeholder="Memory title"
                value={memTitle}
                onChange={(e) => setMemTitle(e.target.value)}
                required
              />
              <select
                className="hg-input"
                value={memCategory}
                onChange={(e) =>
                  setMemCategory(e.target.value as HouseholdMemoryEntry["category"])
                }
              >
                <option value="HOUSEHOLD_INSTRUCTION">Household instruction</option>
                <option value="PREFERENCE">Preference</option>
                <option value="APPLIANCE_INFO">Appliance info</option>
                <option value="IMPORTANT_DATE">Important date</option>
                <option value="MAINTENANCE_NOTE">Maintenance note</option>
                <option value="ROUTINE_NOTE">Routine note</option>
              </select>
              <select
                className="hg-input"
                value={memScope}
                onChange={(e) =>
                  setMemScope(e.target.value as "HOUSEHOLD_SHARED" | "PARENT_PRIVATE")
                }
              >
                <option value="HOUSEHOLD_SHARED">Shared with household</option>
                <option value="PARENT_PRIVATE">Parent-private only</option>
              </select>
            </div>
            <input
              className="hg-input"
              style={{ marginTop: "0.65rem" }}
              placeholder="Memory details"
              value={memContent}
              onChange={(e) => setMemContent(e.target.value)}
              required
            />
            <div className="hg-actions">
              <button type="submit" className="hg-btn hg-btn-sm" disabled={busy}>
                Save memory
              </button>
            </div>
          </form>
        ) : null}
      </section>
    </div>
  );
}
