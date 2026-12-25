import { useState } from "react";
import type { DashboardTab, GuideResponse } from "./types.ts";

export interface GuideMessageItem {
  id: string;
  role: "user" | "assistant";
  text: string;
  meta?: GuideResponse;
}

export interface HomeguardGuideDrawerProps {
  activeTab: DashboardTab;
  open: boolean;
  minimized: boolean;
  presentationMode: boolean;
  busy: boolean;
  messages: GuideMessageItem[];
  onToggleOpen: () => void;
  onToggleMinimized: () => void;
  onClose: () => void;
  onAsk: (opts: {
    question: string;
    skillLevel: "beginner" | "technical";
    presentationMode: boolean;
  }) => Promise<void> | void;
  onRunGuidedDemoAction: (action: string) => void;
  onTogglePresentationMode: (next: boolean) => void;
}

const DEFAULT_SUGGESTIONS: Partial<Record<DashboardTab, string[]>> = {
  overview: [
    "What is happening in my home right now?",
    "Is the front door locked?",
    "Does anything need my attention?",
  ],
  security: [
    "Why does unlocking require explicit parent confirmation?",
    "What do door unclosed and Keypad Vision alerts mean?",
  ],
  environment: [
    "How do AC temperature limits and wake-up work?",
    "Which rooms are warm or using AC power right now?",
  ],
  safety: [
    "How is emergency acknowledgement different from clearance?",
    "Why are critical safety alerts never silently suppressed?",
  ],
  automations: [
    "How are Home Assistant automations verified against real hardware?",
    "Why are automated door unlocks permanently blocked?",
  ],
  devices: [
    "Why are unavailable devices retained cleanly instead of faked?",
    "How does entity allowlisting protect physical controls?",
  ],
  home: [
    "Explain this dashboard to a first-time user.",
    "Why does parent verification happen here?",
    "What happens if the door adapter disconnects?",
  ],
  smart_home: [
    "How do Home Assistant devices connect locally?",
    "How do parent overrides protect room controls?",
  ],
  routine: [
    "Show me how a completed routine is recorded.",
    "How does voice task completion work?",
    "How does this work?",
  ],
  family: [
    "How does HOMEGUARD keep private parent notes isolated?",
    "How does this work?",
  ],
  operations: [
    "What happens when Home Assistant or SwitchBot disconnects?",
    "How does this work?",
  ],
  companion: [
    "How does local Ollama + Qwen work without cloud AI?",
    "How does this work?",
  ],
  activity: [
    "Why are audit logs immutable?",
    "What data is never logged for privacy?",
  ],
  experience: [
    "Show me how HOMEGUARD handles a child arriving home.",
    "What happens if the door adapter disconnects?",
    "Show me how a completed routine is recorded.",
  ],
  settings: [
    "What does HOMEGUARD store in SQLCipher?",
    "Why are historical sessions protected from deletion?",
  ],
  diagnostics: [
    "What happens if the door adapter disconnects?",
    "How does this work?",
  ],
};

export function HomeguardGuideDrawer({
  activeTab,
  open,
  minimized,
  presentationMode,
  busy,
  messages,
  onToggleOpen,
  onToggleMinimized,
  onClose,
  onAsk,
  onRunGuidedDemoAction,
  onTogglePresentationMode,
}: HomeguardGuideDrawerProps) {
  const [skillLevel, setSkillLevel] = useState<"beginner" | "technical">("beginner");
  const [input, setInput] = useState("");
  const latestAssistant = [...messages].reverse().find((m) => m.role === "assistant")?.meta;
  const suggestions = latestAssistant?.suggested_questions?.length
    ? latestAssistant.suggested_questions
    : (DEFAULT_SUGGESTIONS[activeTab] ?? DEFAULT_SUGGESTIONS.overview ?? []);

  if (!open) {
    return (
      <button
        type="button"
        className="hg-guide-launcher"
        aria-label="Open HOMEGUARD Guide"
        onClick={() => {
          if (messages.length === 0) {
            void onAsk({
              question: "How does this work?",
              skillLevel,
              presentationMode,
            });
          }
          onToggleOpen();
        }}
      >
        <span aria-hidden="true">✦</span>
        <span>HOMEGUARD Guide</span>
      </button>
    );
  }

  return (
    <aside
      className={`hg-guide-panel ${minimized ? "hg-guide-panel-min" : ""}`}
      aria-label="HOMEGUARD Guide AI Product Assistant"
    >
      <header className="hg-guide-header">
        <div>
          <p className="hg-eyebrow" style={{ marginBottom: 0 }}>
            AI Product Assistant · Local &amp; Grounded
          </p>
          <strong style={{ fontSize: "0.98rem" }}>HOMEGUARD Guide</strong>
        </div>
        <div className="hg-row-actions">
          <button
            type="button"
            className="hg-btn hg-btn-sm hg-btn-ghost"
            aria-label={minimized ? "Expand HOMEGUARD Guide" : "Minimize HOMEGUARD Guide"}
            onClick={onToggleMinimized}
          >
            {minimized ? "Expand" : "Minimize"}
          </button>
          <button
            type="button"
            className="hg-btn hg-btn-sm hg-btn-ghost"
            aria-label="Close HOMEGUARD Guide"
            onClick={onClose}
          >
            Close
          </button>
        </div>
      </header>

      {!minimized ? (
        <div className="hg-guide-body">
          <div className="hg-guide-toolbar">
            <div className="hg-row-actions">
              <button
                type="button"
                className={`hg-btn hg-btn-sm ${skillLevel === "beginner" ? "hg-btn-primary" : ""}`}
                onClick={() => setSkillLevel("beginner")}
              >
                Beginner
              </button>
              <button
                type="button"
                className={`hg-btn hg-btn-sm ${skillLevel === "technical" ? "hg-btn-primary" : ""}`}
                onClick={() => setSkillLevel("technical")}
              >
                Technical
              </button>
            </div>
            <button
              type="button"
              className={`hg-btn hg-btn-sm ${presentationMode ? "hg-btn-primary" : ""}`}
              onClick={() => {
                const next = !presentationMode;
                onTogglePresentationMode(next);
                if (next) {
                  void onAsk({
                    question: "Client Presentation Mode",
                    skillLevel,
                    presentationMode: true,
                  });
                }
              }}
            >
              {presentationMode ? "Presentation: ON" : "Presentation Mode"}
            </button>
          </div>

          <div className="hg-guide-messages">
            {messages.map((msg) => (
              <div
                key={msg.id}
                className={`hg-guide-msg ${
                  msg.role === "user" ? "hg-guide-msg-user" : "hg-guide-msg-assistant"
                }`}
              >
                {msg.role === "assistant" && msg.meta ? (
                  <p className="hg-eyebrow" style={{ marginBottom: "0.25rem" }}>
                    {msg.meta.ai_generated_label}
                  </p>
                ) : null}
                <p style={{ margin: 0, whiteSpace: "pre-line" }}>{msg.text}</p>

                {msg.meta?.presentation_chapters && msg.meta.presentation_chapters.length > 0 ? (
                  <div className="hg-guide-chapters">
                    {msg.meta.presentation_chapters.map((ch) => (
                      <div key={ch.chapter} className="hg-guide-chapter">
                        <div className="hg-row-actions" style={{ justifyContent: "space-between", width: "100%" }}>
                          <strong>{ch.chapter}</strong>
                          <span className="hg-badge">{ch.status}</span>
                        </div>
                        <p className="hg-small" style={{ marginTop: "0.2rem" }}>
                          {ch.summary}
                        </p>
                      </div>
                    ))}
                  </div>
                ) : null}

                {msg.meta?.recommended_demo_action ? (
                  <div style={{ marginTop: "0.55rem" }}>
                    <button
                      type="button"
                      className="hg-btn hg-btn-sm hg-btn-primary"
                      disabled={busy}
                      onClick={() =>
                        onRunGuidedDemoAction(msg.meta!.recommended_demo_action!.action)
                      }
                    >
                      Run in Isolated Demo: {msg.meta.recommended_demo_action.label}
                    </button>
                  </div>
                ) : null}

                {msg.meta?.grounded_sources && msg.meta.grounded_sources.length > 0 ? (
                  <p className="hg-small" style={{ marginTop: "0.45rem" }}>
                    Sources: {msg.meta.grounded_sources.join(", ")}
                  </p>
                ) : null}
              </div>
            ))}
          </div>

          <div className="hg-guide-suggestions" aria-label="Suggested questions">
            {suggestions.map((q) => (
              <button
                key={q}
                type="button"
                className="hg-guide-chip"
                disabled={busy}
                onClick={() =>
                  void onAsk({
                    question: q,
                    skillLevel,
                    presentationMode,
                  })
                }
              >
                {q}
              </button>
            ))}
          </div>

          <form
            className="hg-guide-form"
            onSubmit={(e) => {
              e.preventDefault();
              const clean = input.trim();
              if (!clean) {
                return;
              }
              setInput("");
              void onAsk({
                question: clean,
                skillLevel,
                presentationMode,
              });
            }}
          >
            <input
              className="hg-input"
              aria-label="Ask HOMEGUARD Guide a question"
              placeholder="Ask how HOMEGUARD works..."
              value={input}
              onChange={(e) => setInput(e.target.value)}
            />
            <button type="submit" className="hg-btn hg-btn-primary hg-btn-sm" disabled={busy}>
              Ask
            </button>
          </form>

          <p className="hg-small" style={{ margin: "0.4rem 0 0", fontSize: "0.75rem" }}>
            Explanatory AI guidance only · Never modifies household records, identity proof, or
            physical hardware.
          </p>
        </div>
      ) : null}
    </aside>
  );
}
