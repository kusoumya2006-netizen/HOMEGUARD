import { useEffect, useMemo, useRef, useState } from "react";
import { buildQrSvgPath, encodeQrMatrix } from "./qrCode.ts";
import {
  ARCHITECTURE_PIPELINE,
  CAPABILITY_PILLARS,
  ECOSYSTEM_PILLARS,
  HARDWARE_GUIDES,
  SECURITY_PRIVACY_PILLARS,
  WALKTHROUGH_CHAPTERS,
  type ProductExperienceSectionId,
} from "./productExperienceData.ts";
import type { DashboardTab } from "./types.ts";

export interface ProductExperienceViewProps {
  isAuthenticated: boolean;
  busy?: boolean;
  onNavigateTab?: (tab: DashboardTab) => void;
  onStartDemo?: () => void;
  onReturnToSignIn?: () => void;
}

const SECTION_NAV: ReadonlyArray<{ id: ProductExperienceSectionId; label: string }> = [
  { id: "overview", label: "Product Overview" },
  { id: "walkthrough", label: "Watch Walkthrough" },
  { id: "hardware", label: "Hardware Integration" },
  { id: "capabilities", label: "Smart Home Capabilities" },
  { id: "architecture", label: "Architecture" },
  { id: "security", label: "Security & Privacy" },
];

const TOTAL_VIDEO_SECONDS = 90;

function formatMmSs(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(totalSeconds));
  const mm = String(Math.floor(safe / 60)).padStart(2, "0");
  const ss = String(safe % 60).padStart(2, "0");
  return `${mm}:${ss}`;
}

export function ProductExperienceView({
  isAuthenticated,
  busy = false,
  onNavigateTab,
  onStartDemo,
  onReturnToSignIn,
}: ProductExperienceViewProps) {
  const [activeSection, setActiveSection] = useState<ProductExperienceSectionId>("overview");
  const [activeChapterIdx, setActiveChapterIdx] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);
  const [videoTimeSec, setVideoTimeSec] = useState(0);
  const [playbackRate, setPlaybackRate] = useState<1 | 1.25 | 1.5>(1);
  const [voiceNarration, setVoiceNarration] = useState(false);
  const [showTranscript, setShowTranscript] = useState(true);

  const [selectedHardwareId, setSelectedHardwareId] = useState(HARDWARE_GUIDES[0].id);
  const [checkedVerificationSteps, setCheckedVerificationSteps] = useState<Record<string, boolean>>(
    {},
  );

  const [archStepIdx, setArchStepIdx] = useState(0);
  const [archAnimating, setArchAnimating] = useState(true);

  const videoRef = useRef<HTMLVideoElement | null>(null);

  const currentChapter = WALKTHROUGH_CHAPTERS[activeChapterIdx] ?? WALKTHROUGH_CHAPTERS[0];
  const selectedGuide =
    HARDWARE_GUIDES.find((g) => g.id === selectedHardwareId) ?? HARDWARE_GUIDES[0];
  const selectedArchNode = ARCHITECTURE_PIPELINE[archStepIdx] ?? ARCHITECTURE_PIPELINE[0];

  const qrSvg = useMemo(() => {
    if (!selectedGuide.supportsQrCommissioning || !selectedGuide.sampleQrPayload) {
      return null;
    }
    const matrix = encodeQrMatrix(selectedGuide.sampleQrPayload);
    return {
      size: matrix.size,
      pathData: buildQrSvgPath(matrix),
    };
  }, [selectedGuide]);

  useEffect(() => {
    if (!archAnimating) {
      return undefined;
    }
    const timer = globalThis.setInterval(() => {
      setArchStepIdx((prev) => (prev + 1) % ARCHITECTURE_PIPELINE.length);
    }, 2600);
    return () => globalThis.clearInterval(timer);
  }, [archAnimating]);

  useEffect(() => {
    if (!voiceNarration || typeof window === "undefined" || !("speechSynthesis" in window)) {
      return;
    }
    window.speechSynthesis.cancel();
    if (!isPlaying) {
      return;
    }
    const utter = new SpeechSynthesisUtterance(
      `${currentChapter.chapterNumber}: ${currentChapter.title}. ${currentChapter.narrationSummary}`,
    );
    utter.rate = playbackRate;
    window.speechSynthesis.speak(utter);
    return () => {
      window.speechSynthesis.cancel();
    };
  }, [currentChapter, isPlaying, playbackRate, voiceNarration]);

  function jumpToSection(sectionId: ProductExperienceSectionId) {
    setActiveSection(sectionId);
    if (typeof document !== "undefined") {
      const target = document.getElementById(`hg-pe-${sectionId}`);
      if (target && typeof target.scrollIntoView === "function") {
        target.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    }
  }

  function seekToChapter(idx: number, autoplay = true) {
    const clamped = Math.max(0, Math.min(WALKTHROUGH_CHAPTERS.length - 1, idx));
    const chapter = WALKTHROUGH_CHAPTERS[clamped];
    setActiveChapterIdx(clamped);
    setVideoTimeSec(chapter.startSec);
    const el = videoRef.current;
    if (el) {
      el.currentTime = chapter.startSec;
      el.playbackRate = playbackRate;
      if (autoplay) {
        void el.play().then(() => setIsPlaying(true)).catch(() => setIsPlaying(true));
      }
    } else if (autoplay) {
      setIsPlaying(true);
    }
  }

  function togglePlayPause() {
    const el = videoRef.current;
    if (el) {
      if (el.paused) {
        el.playbackRate = playbackRate;
        void el.play().then(() => setIsPlaying(true)).catch(() => setIsPlaying(true));
      } else {
        el.pause();
        setIsPlaying(false);
      }
    } else {
      setIsPlaying((prev) => !prev);
    }
  }

  function handleReplayChapter() {
    seekToChapter(activeChapterIdx, true);
  }

  function handleContinueChapter() {
    const nextIdx = (activeChapterIdx + 1) % WALKTHROUGH_CHAPTERS.length;
    seekToChapter(nextIdx, true);
  }

  function handleChangeRate(rate: 1 | 1.25 | 1.5) {
    setPlaybackRate(rate);
    if (videoRef.current) {
      videoRef.current.playbackRate = rate;
    }
  }

  function handleScrub(nextSec: number) {
    const clamped = Math.max(0, Math.min(TOTAL_VIDEO_SECONDS, nextSec));
    setVideoTimeSec(clamped);
    const matchedIdx = WALKTHROUGH_CHAPTERS.findIndex(
      (ch) => clamped >= ch.startSec && clamped < ch.endSec,
    );
    if (matchedIdx >= 0) {
      setActiveChapterIdx(matchedIdx);
    }
    if (videoRef.current) {
      videoRef.current.currentTime = clamped;
    }
  }

  return (
    <div className="hg-pe-shell" data-testid="product-experience-view">
      {/* Sub-navigation bar inside Product Experience */}
      <nav className="hg-pe-subnav" aria-label="Product Experience sections">
        <div className="hg-pe-subnav-links">
          {SECTION_NAV.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`hg-pe-nav-pill ${activeSection === item.id ? "hg-pe-nav-pill-active" : ""}`}
              onClick={() => jumpToSection(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div className="hg-pe-subnav-cta">
          {isAuthenticated && onNavigateTab ? (
            <button
              type="button"
              className="hg-btn hg-btn-primary"
              onClick={() => onNavigateTab("smart_home")}
            >
              Open Smart Home Control
            </button>
          ) : null}
          {!isAuthenticated && onStartDemo ? (
            <button
              type="button"
              className="hg-btn hg-btn-primary"
              disabled={busy}
              onClick={onStartDemo}
            >
              {busy ? "Launching Demo..." : "Try Live Interactive Demo"}
            </button>
          ) : null}
          {!isAuthenticated && onReturnToSignIn ? (
            <button type="button" className="hg-btn hg-btn-ghost" onClick={onReturnToSignIn}>
              Parent Sign In
            </button>
          ) : null}
        </div>
      </nav>

      {/* 1. WEBSITE PRODUCT INTRODUCTION — EXPLORE HOMEGUARD AI */}
      <section
        id="hg-pe-overview"
        className="hg-pe-hero"
        aria-label="EXPLORE HOMEGUARD AI"
      >
        <div className="hg-pe-hero-top">
          <div className="hg-pe-hero-copy">
            <p className="hg-pe-eyebrow">Embedded Interactive Showcase</p>
            <h1 className="hg-pe-hero-title">EXPLORE HOMEGUARD AI</h1>
            <p className="hg-pe-hero-subtitle">
              Discover how intelligent hardware, household intelligence and automation work together.
            </p>
            <div className="hg-pe-hero-actions">
              <button
                type="button"
                className="hg-btn hg-btn-primary"
                onClick={() => {
                  jumpToSection("walkthrough");
                  seekToChapter(0, true);
                }}
              >
                Watch Technical Walkthrough (01:30)
              </button>
              <button
                type="button"
                className="hg-btn hg-pe-btn-dark"
                onClick={() => jumpToSection("hardware")}
              >
                Hardware Setup Guide
              </button>
              <button
                type="button"
                className="hg-btn hg-pe-btn-dark"
                onClick={() => jumpToSection("architecture")}
              >
                Explore Live Architecture
              </button>
            </div>
          </div>

          <div className="hg-pe-hero-telemetry" aria-label="System highlights">
            <div className="hg-pe-stat-box">
              <span className="hg-pe-stat-num">15-State</span>
              <span className="hg-pe-stat-label">Deterministic Household FSM</span>
            </div>
            <div className="hg-pe-stat-box">
              <span className="hg-pe-stat-num">LAN-Only</span>
              <span className="hg-pe-stat-label">Matter WS + Home Assistant</span>
            </div>
            <div className="hg-pe-stat-box">
              <span className="hg-pe-stat-num">Argon2id</span>
              <span className="hg-pe-stat-label">Parent Step-Up + TOTP Guard</span>
            </div>
          </div>
        </div>

        <div className="hg-pe-pillar-grid">
          {ECOSYSTEM_PILLARS.map((pillar) => (
            <div key={pillar.id} className="hg-pe-pillar-card">
              <div className="hg-pe-pillar-title">{pillar.label}</div>
              <p className="hg-pe-pillar-desc">{pillar.summary}</p>
            </div>
          ))}
        </div>
      </section>

      {/* 2. EMBEDDED TECHNICAL VIDEO */}
      <section
        id="hg-pe-walkthrough"
        className="hg-pe-dark-section"
        aria-label="Embedded Technical Video"
      >
        <div className="hg-pe-section-head">
          <div>
            <p className="hg-pe-eyebrow">Six-Chapter Product Film</p>
            <h2 className="hg-pe-section-title">Technical Walkthrough &amp; Engineering Tour</h2>
            <p className="hg-pe-muted">
              Select any chapter to jump directly inside the embedded walkthrough video, replay
              specific segments, or continue seamlessly across all six engineering chapters.
            </p>
          </div>
          <div className="hg-pe-speed-bar" role="group" aria-label="Playback options">
            {([1, 1.25, 1.5] as const).map((rate) => (
              <button
                key={rate}
                type="button"
                className={`hg-pe-chip ${playbackRate === rate ? "hg-pe-chip-active" : ""}`}
                onClick={() => handleChangeRate(rate)}
              >
                {rate}x
              </button>
            ))}
            <button
              type="button"
              className={`hg-pe-chip ${voiceNarration ? "hg-pe-chip-active" : ""}`}
              onClick={() => setVoiceNarration((v) => !v)}
            >
              {voiceNarration ? "Narration: On" : "Narration: Off"}
            </button>
            <button
              type="button"
              className={`hg-pe-chip ${showTranscript ? "hg-pe-chip-active" : ""}`}
              onClick={() => setShowTranscript((t) => !t)}
            >
              {showTranscript ? "Captions: On" : "Captions: Off"}
            </button>
          </div>
        </div>

        <div className="hg-pe-theatre-grid">
          <div className="hg-pe-video-column">
            <div className="hg-pe-video-frame">
              <video
                ref={videoRef}
                className="hg-pe-video-el"
                src="/media/homeguard-walkthrough.mp4"
                playsInline
                preload="metadata"
                aria-label="HOMEGUARD AI Technical Walkthrough Video"
                onPlay={() => setIsPlaying(true)}
                onPause={() => setIsPlaying(false)}
                onEnded={() => setIsPlaying(false)}
                onTimeUpdate={(e) => {
                  const t = e.currentTarget.currentTime;
                  setVideoTimeSec(t);
                  const idx = WALKTHROUGH_CHAPTERS.findIndex(
                    (c) => t >= c.startSec && t < c.endSec,
                  );
                  if (idx >= 0 && idx !== activeChapterIdx) {
                    setActiveChapterIdx(idx);
                  }
                }}
              />
              {showTranscript ? (
                <div className="hg-pe-caption-overlay" aria-live="polite">
                  <span className="hg-pe-caption-badge">{currentChapter.chapterNumber}</span>
                  <span>{currentChapter.narrationSummary}</span>
                </div>
              ) : null}
            </div>

            <div className="hg-pe-player-controls">
              <div className="hg-pe-scrubber-row">
                <span className="hg-pe-time">{formatMmSs(videoTimeSec)}</span>
                <input
                  type="range"
                  aria-label="Video timeline scrubber"
                  className="hg-pe-scrubber"
                  min={0}
                  max={TOTAL_VIDEO_SECONDS}
                  step={0.5}
                  value={Math.min(TOTAL_VIDEO_SECONDS, videoTimeSec)}
                  onChange={(e) => handleScrub(Number(e.target.value))}
                />
                <span className="hg-pe-time">{formatMmSs(TOTAL_VIDEO_SECONDS)}</span>
              </div>

              <div className="hg-pe-control-buttons">
                <button
                  type="button"
                  className="hg-btn hg-btn-primary"
                  onClick={togglePlayPause}
                >
                  {isPlaying ? "Pause Walkthrough" : "Play Walkthrough"}
                </button>
                <button
                  type="button"
                  className="hg-btn hg-pe-btn-dark"
                  onClick={handleReplayChapter}
                >
                  Replay {currentChapter.chapterNumber}
                </button>
                <button
                  type="button"
                  className="hg-btn hg-pe-btn-dark"
                  onClick={handleContinueChapter}
                >
                  Continue to Next Chapter
                </button>
              </div>
            </div>
          </div>

          <aside className="hg-pe-chapters-column" aria-label="Walkthrough chapters">
            {WALKTHROUGH_CHAPTERS.map((chap, idx) => {
              const selected = idx === activeChapterIdx;
              return (
                <button
                  key={chap.id}
                  type="button"
                  className={`hg-pe-chapter-card ${selected ? "hg-pe-chapter-card-active" : ""}`}
                  aria-current={selected ? "step" : undefined}
                  onClick={() => seekToChapter(idx, true)}
                >
                  <div className="hg-pe-chapter-top">
                    <span className="hg-pe-chapter-num">{chap.chapterNumber}</span>
                    <span className="hg-pe-chapter-time">
                      {formatMmSs(chap.startSec)}–{formatMmSs(chap.endSec)}
                    </span>
                  </div>
                  <div className="hg-pe-chapter-title">{chap.title}</div>
                  <div className="hg-pe-chapter-sub">{chap.subtitle}</div>
                  <ul className="hg-pe-chapter-topics">
                    {chap.topics.map((topic) => (
                      <li key={topic}>{topic}</li>
                    ))}
                  </ul>
                </button>
              );
            })}
          </aside>
        </div>
      </section>

      {/* 3. INTERACTIVE HARDWARE INTEGRATION GUIDE */}
      <section
        id="hg-pe-hardware"
        className="hg-pe-light-section"
        aria-label="Interactive Hardware Integration Guide"
      >
        <div className="hg-pe-section-head">
          <div>
            <p className="hg-eyebrow">Step-by-Step Commissioning</p>
            <h2 className="hg-pe-section-title-dark">Interactive Hardware Integration Guide</h2>
            <p className="hg-small">
              Select a device category below for physical mounting, LAN networking, Matter QR
              pairing, HOMEGUARD configuration, live verification, and troubleshooting steps.
            </p>
          </div>
        </div>

        <div
          className="hg-pe-hw-tabs"
          role="tablist"
          aria-label="Hardware device categories"
        >
          {HARDWARE_GUIDES.map((guide) => (
            <button
              key={guide.id}
              type="button"
              role="tab"
              aria-selected={selectedHardwareId === guide.id}
              className={`hg-pe-hw-tab ${selectedHardwareId === guide.id ? "hg-pe-hw-tab-active" : ""}`}
              onClick={() => setSelectedHardwareId(guide.id)}
            >
              {guide.label}
            </button>
          ))}
        </div>

        <div className="hg-pe-hw-panel">
          <div className="hg-pe-hw-panel-header">
            <div>
              <h3 className="hg-card-title" style={{ fontSize: "1.25rem", margin: 0 }}>
                {selectedGuide.label}
              </h3>
              <p className="hg-small" style={{ marginTop: "0.25rem" }}>
                {selectedGuide.tagline}
              </p>
              <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", marginTop: "0.55rem" }}>
                {selectedGuide.supportedProtocols.map((proto) => (
                  <span key={proto} className="hg-badge hg-badge-neutral">
                    {proto}
                  </span>
                ))}
              </div>
            </div>

            {qrSvg ? (
              <div className="hg-pe-qr-box" aria-label="Sample Matter QR commissioning payload">
                <svg
                  viewBox={`0 0 ${qrSvg.size} ${qrSvg.size}`}
                  width="92"
                  height="92"
                  role="img"
                  aria-label={`Matter commissioning QR code for ${selectedGuide.label}`}
                >
                  <rect x="0" y="0" width={qrSvg.size} height={qrSvg.size} fill="#ffffff" />
                  <path d={qrSvg.pathData} fill="#1f2326" />
                </svg>
                <div className="hg-small" style={{ marginTop: "0.35rem", textAlign: "center" }}>
                  Sample Matter QR
                  <br />
                  <code>{selectedGuide.sampleQrPayload}</code>
                </div>
              </div>
            ) : null}
          </div>

          <div className="hg-pe-hw-steps-grid">
            <article className="hg-pe-step-box">
              <h4>1. Required hardware</h4>
              <ul>
                {selectedGuide.requiredHardware.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </article>

            <article className="hg-pe-step-box">
              <h4>2. Physical installation</h4>
              <ul>
                {selectedGuide.physicalInstallation.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </article>

            <article className="hg-pe-step-box">
              <h4>3. Network requirements</h4>
              <ul>
                {selectedGuide.networkRequirements.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </article>

            <article className="hg-pe-step-box">
              <h4>4. Pairing procedure</h4>
              <ul>
                {selectedGuide.pairingProcedure.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </article>

            <article className="hg-pe-step-box">
              <h4>5. HOMEGUARD configuration</h4>
              <ul>
                {selectedGuide.homeguardConfiguration.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </article>

            <article className="hg-pe-step-box hg-pe-step-box-verify">
              <h4>6. Connection verification checklist</h4>
              <ul className="hg-pe-checklist">
                {selectedGuide.connectionVerification.map((item, idx) => {
                  const key = `${selectedGuide.id}-ver-${idx}`;
                  const checked = Boolean(checkedVerificationSteps[key]);
                  return (
                    <li key={key}>
                      <label className="hg-sh-checkbox-label">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) =>
                            setCheckedVerificationSteps((prev) => ({
                              ...prev,
                              [key]: e.target.checked,
                            }))
                          }
                        />
                        <span>{item}</span>
                      </label>
                    </li>
                  );
                })}
              </ul>
            </article>

            <article className="hg-pe-step-box hg-pe-step-box-trouble">
              <h4>7. Troubleshooting</h4>
              <ul>
                {selectedGuide.troubleshooting.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </article>
          </div>
        </div>
      </section>

      {/* 4. SMART HOME CAPABILITIES */}
      <section
        id="hg-pe-capabilities"
        className="hg-pe-light-section"
        aria-label="Smart Home Capabilities"
      >
        <div className="hg-pe-section-head">
          <div>
            <p className="hg-eyebrow">Smart Home Capabilities</p>
            <h2 className="hg-pe-section-title-dark">
              Hardware capability validation meets household safety
            </h2>
          </div>
        </div>

        <div className="hg-pe-cap-grid">
          {CAPABILITY_PILLARS.map((cap) => (
            <article key={cap.id} className="hg-pe-cap-card">
              <div className="hg-eyebrow">{cap.category}</div>
              <h3 className="hg-card-title" style={{ marginTop: "0.25rem" }}>
                {cap.title}
              </h3>
              <p className="hg-small" style={{ marginTop: "0.45rem" }}>
                {cap.description}
              </p>
              <ul className="hg-pe-cap-list">
                {cap.technicalHighlights.map((pt) => (
                  <li key={pt}>{pt}</li>
                ))}
              </ul>
            </article>
          ))}
        </div>
      </section>

      {/* 5. INTERACTIVE ARCHITECTURE VISUALISATION */}
      <section
        id="hg-pe-architecture"
        className="hg-pe-dark-section"
        aria-label="Interactive Architecture Visualisation"
      >
        <div className="hg-pe-section-head">
          <div>
            <p className="hg-pe-eyebrow">Live Closed-Loop Signal Flow</p>
            <h2 className="hg-pe-section-title">Interactive Architecture Visualisation</h2>
            <p className="hg-pe-muted">
              Click any node in the animated loop to inspect its protocol, safety boundaries, and
              offline fault handling.
            </p>
          </div>
          <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
            <button
              type="button"
              className={`hg-btn ${archAnimating ? "hg-btn-primary" : "hg-pe-btn-dark"}`}
              onClick={() => setArchAnimating((a) => !a)}
            >
              {archAnimating ? "Pause Flow Animation" : "Animate Signal Flow"}
            </button>
            <button
              type="button"
              className="hg-btn hg-pe-btn-dark"
              onClick={() => {
                setArchAnimating(false);
                setArchStepIdx((prev) => (prev + 1) % ARCHITECTURE_PIPELINE.length);
              }}
            >
              Advance Signal Step
            </button>
          </div>
        </div>

        <div className="hg-pe-arch-track" role="list" aria-label="Architecture pipeline">
          {ARCHITECTURE_PIPELINE.map((node, idx) => {
            const active = idx === archStepIdx;
            return (
              <div key={node.id} className="hg-pe-arch-item" role="listitem">
                <button
                  type="button"
                  className={`hg-pe-arch-node ${active ? "hg-pe-arch-node-active" : ""}`}
                  aria-pressed={active}
                  onClick={() => {
                    setArchAnimating(false);
                    setArchStepIdx(idx);
                  }}
                >
                  <span className="hg-pe-arch-step">{node.step}</span>
                  <span className="hg-pe-arch-name">{node.title}</span>
                  <span className="hg-pe-arch-proto">{node.protocol}</span>
                </button>
                {idx < ARCHITECTURE_PIPELINE.length - 1 ? (
                  <span
                    className={`hg-pe-arch-arrow ${active ? "hg-pe-arch-arrow-pulse" : ""}`}
                    aria-hidden="true"
                  >
                    →
                  </span>
                ) : null}
              </div>
            );
          })}
        </div>

        <div className="hg-pe-arch-inspector" aria-live="polite">
          <div className="hg-pe-arch-inspector-head">
            <div>
              <span className="hg-pe-caption-badge">STAGE {selectedArchNode.step}</span>
              <h3 className="hg-pe-section-title" style={{ fontSize: "1.2rem", marginTop: "0.4rem" }}>
                {selectedArchNode.title}
              </h3>
              <div className="hg-pe-muted" style={{ fontSize: "0.82rem" }}>
                <code>{selectedArchNode.componentPath}</code>
              </div>
            </div>
          </div>

          <div className="hg-pe-arch-detail-grid">
            <div className="hg-pe-arch-detail-box">
              <strong>Role in Pipeline</strong>
              <p>{selectedArchNode.summary}</p>
            </div>
            <div className="hg-pe-arch-detail-box">
              <strong>Downstream Handoff</strong>
              <p>{selectedArchNode.communicatesWithNext}</p>
            </div>
            <div className="hg-pe-arch-detail-box">
              <strong>Enforced Safety Boundary</strong>
              <p>{selectedArchNode.safetyBoundary}</p>
            </div>
            <div className="hg-pe-arch-detail-box">
              <strong>Offline / Fault Response</strong>
              <p>{selectedArchNode.failureBehavior}</p>
            </div>
          </div>
        </div>
      </section>

      {/* 6. SECURITY & PRIVACY */}
      <section
        id="hg-pe-security"
        className="hg-pe-light-section"
        aria-label="Security and Privacy"
      >
        <div className="hg-pe-section-head">
          <div>
            <p className="hg-eyebrow">Security &amp; Privacy Foundations</p>
            <h2 className="hg-pe-section-title-dark">
              Zero cloud dependency for safety-critical household state
            </h2>
          </div>
        </div>

        <div className="hg-pe-sec-grid">
          {SECURITY_PRIVACY_PILLARS.map((item) => (
            <article key={item.title} className="hg-pe-step-box">
              <h4>{item.title}</h4>
              <p className="hg-small" style={{ marginTop: "0.35rem" }}>
                {item.detail}
              </p>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
}
