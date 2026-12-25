import { useRef, useState } from "react";
import { HERO_SANCTUARY_IMAGE } from "./roomImagery.ts";

const PRODUCT_FILM_SRC = "/media/homeguard-product-film.mp4";
const PRODUCT_FILM_CAPTIONS_SRC = "/media/homeguard-product-film.vtt";
const PRODUCT_FILM_DURATION_FALLBACK = 30;

const FILM_TRANSCRIPT = [
  { time: "0:01", text: "HOMEGUARD." },
  { time: "0:05", text: "A home that thinks ahead." },
  { time: "0:11", text: "Real hardware. Parent-authorized control." },
  { time: "0:20", text: "Local intelligence. Daily calm." },
  { time: "0:25", text: "HOMEGUARD. Open on GitHub." },
] as const;

function formatFilmTime(seconds: number): string {
  const safe = Number.isFinite(seconds) && seconds > 0 ? Math.floor(seconds) : 0;
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export function ProductDemoFilm() {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  const [started, setStarted] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(PRODUCT_FILM_DURATION_FALLBACK);
  const [transcriptOpen, setTranscriptOpen] = useState(false);
  const [mediaError, setMediaError] = useState<string | null>(null);

  const togglePlayback = () => {
    const el = videoRef.current;
    if (!el) {
      return;
    }
    setMediaError(null);
    if (el.paused || el.ended) {
      setStarted(true);
      const promise = el.play();
      if (promise && typeof promise.catch === "function") {
        promise.catch(() => {
          setPlaying(false);
          setMediaError("Playback was blocked or the video could not start. Press Play to retry.");
        });
      }
    } else {
      el.pause();
    }
  };

  const toggleMute = () => {
    const el = videoRef.current;
    if (!el) {
      return;
    }
    el.muted = !el.muted;
    setMuted(el.muted);
  };

  const handleSeek = (value: number) => {
    const el = videoRef.current;
    const clamped = Math.max(0, Math.min(duration, value));
    setCurrentTime(clamped);
    if (el) {
      setStarted(true);
      el.currentTime = clamped;
    }
  };

  const handleFullscreen = () => {
    const container = stageRef.current;
    const el = videoRef.current;
    if (typeof document !== "undefined" && document.fullscreenElement) {
      void document.exitFullscreen?.();
      return;
    }
    if (container && typeof container.requestFullscreen === "function") {
      void container.requestFullscreen();
      return;
    }
    if (el && typeof el.requestFullscreen === "function") {
      void el.requestFullscreen();
    }
  };

  return (
    <section
      id="experience-homeguard"
      className="hg-ed-film-band"
      aria-labelledby="hg-film-heading"
    >
      <div className="hg-ed-container">
        <div className="hg-ed-film-header">
          <div>
            <div className="hg-ed-eyebrow">Product Film · 0:30</div>
            <h2 id="hg-film-heading" className="hg-ed-film-title">
              Experience HOMEGUARD.
            </h2>
          </div>
          <div className="hg-ed-film-copy">
            <p className="hg-ed-film-lead">
              Discover how HOMEGUARD brings your home, intelligence and everyday life
              together.
            </p>
            <p className="hg-ed-film-tagline">A home that thinks ahead.</p>
          </div>
        </div>

        <div className="hg-ed-film-frame" ref={stageRef}>
          <video
            ref={videoRef}
            className="hg-ed-film-video"
            src={PRODUCT_FILM_SRC}
            poster={HERO_SANCTUARY_IMAGE}
            preload="none"
            playsInline
            aria-label="HOMEGUARD product demonstration film"
            onClick={togglePlayback}
            onLoadedMetadata={(e) => {
              const nextDur = e.currentTarget.duration;
              if (Number.isFinite(nextDur) && nextDur > 0) {
                setDuration(nextDur);
              }
            }}
            onPlay={() => {
              setStarted(true);
              setPlaying(true);
              setMediaError(null);
            }}
            onPause={() => setPlaying(false)}
            onEnded={() => {
              setPlaying(false);
              setCurrentTime(duration);
            }}
            onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
            onVolumeChange={(e) => setMuted(e.currentTarget.muted)}
            onError={() => {
              setPlaying(false);
              setMediaError("Unable to load the product film right now.");
            }}
          >
            <track
              kind="captions"
              src={PRODUCT_FILM_CAPTIONS_SRC}
              srcLang="en"
              label="English captions"
              default
            />
          </video>

          {!playing ? (
            <button
              type="button"
              className={`hg-ed-film-overlay-btn ${started ? "is-paused" : ""}`}
              aria-label={started ? "Resume HOMEGUARD product film" : "Play HOMEGUARD product film"}
              onClick={togglePlayback}
            >
              <span className="hg-ed-film-play-disc" aria-hidden="true">
                <svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor">
                  <path d="M8 5.5v13l10.5-6.5L8 5.5Z" />
                </svg>
              </span>
              <span className="hg-ed-film-play-label">
                {started ? "Resume Film" : "Watch Film · 0:30"}
              </span>
            </button>
          ) : null}
        </div>

        <div className="hg-ed-film-controls" role="group" aria-label="Video playback controls">
          <button
            type="button"
            className="hg-ed-film-ctrl-btn"
            aria-label={playing ? "Pause video" : "Play video"}
            onClick={togglePlayback}
          >
            {playing ? "Pause" : "Play"}
          </button>

          <span className="hg-ed-film-time" aria-hidden="true">
            {formatFilmTime(currentTime)}
          </span>

          <input
            type="range"
            className="hg-ed-film-scrubber"
            aria-label="Seek video"
            min={0}
            max={duration}
            step={0.1}
            value={Math.min(currentTime, duration)}
            onChange={(e) => handleSeek(Number(e.target.value))}
          />

          <span className="hg-ed-film-time" aria-hidden="true">
            {formatFilmTime(duration)}
          </span>

          <button
            type="button"
            className="hg-ed-film-ctrl-btn"
            aria-label={muted ? "Unmute video" : "Mute video"}
            onClick={toggleMute}
          >
            {muted ? "Unmute" : "Mute"}
          </button>

          <button
            type="button"
            className="hg-ed-film-ctrl-btn"
            aria-label="Toggle fullscreen"
            onClick={handleFullscreen}
          >
            Fullscreen
          </button>
        </div>

        {mediaError ? (
          <div className="hg-ed-notice hg-ed-notice-crimson" role="alert" style={{ marginTop: "1rem" }}>
            <span>{mediaError}</span>
          </div>
        ) : null}

        <div className="hg-ed-film-footer">
          <span className="hg-ed-mono-label">
            1920 × 1080 · H.264 / AAC · Real HOMEGUARD UI &amp; architecture footage
          </span>
          <button
            type="button"
            className="hg-ed-text-link"
            aria-expanded={transcriptOpen}
            onClick={() => setTranscriptOpen((prev) => !prev)}
          >
            {transcriptOpen ? "Hide transcript" : "Read transcript"}
          </button>
        </div>

        {transcriptOpen ? (
          <div className="hg-ed-film-transcript" aria-label="Film transcript">
            {FILM_TRANSCRIPT.map((cue) => (
              <button
                key={cue.time}
                type="button"
                className="hg-ed-film-cue"
                onClick={() => {
                  const [m, s] = cue.time.split(":").map(Number);
                  handleSeek(m * 60 + s);
                }}
              >
                <span className="hg-ed-film-cue-time">{cue.time}</span>
                <span>{cue.text}</span>
              </button>
            ))}
          </div>
        ) : null}
      </div>
    </section>
  );
}
