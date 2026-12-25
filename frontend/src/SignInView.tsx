import { useEffect, useRef, useState } from "react";
import { ProductDemoFilm } from "./ProductDemoFilm.tsx";
import { HERO_SANCTUARY_IMAGE } from "./roomImagery.ts";

export interface SignInViewProps {
  busy: boolean;
  error: string | null;
  devAvailable: boolean;
  totpRequired?: boolean;
  onLogin: (username: string, password: string, totpCode: string) => void;
  onStartDemo?: () => void;
  onOpenProductExperience?: () => void;
  onResetTotpChallenge?: () => void;
  onOpenDiagnostics?: () => void;
}

export function SignInView({
  busy,
  error,
  devAvailable,
  totpRequired = false,
  onLogin,
  onStartDemo,
  onOpenProductExperience,
  onResetTotpChallenge,
  onOpenDiagnostics,
}: SignInViewProps) {
  const [username, setUsername] = useState("parent");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [localError, setLocalError] = useState<string | null>(null);
  const submittingRef = useRef(false);

  useEffect(() => {
    if (!busy) {
      submittingRef.current = false;
    }
  }, [busy]);

  const displayedError = localError ?? error;

  return (
    <div className="hg-ed-public-page">
      <div className="hg-ed-signin">
      <section className="hg-ed-signin-visual" aria-label="HOMEGUARD editorial introduction">
        <div className="hg-ed-signin-topbar">
          <span className="hg-ed-wordmark-dark">HOMEGUARD</span>
          <span className="hg-ed-mono-label">LOCAL-FIRST · ENCRYPTED</span>
        </div>

        <div className="hg-ed-signin-statement">
          <h1 className="hg-ed-display-dark">
            A home that{" "}
            <span className="hg-ed-display-muted">thinks ahead.</span>
          </h1>
          <p className="hg-ed-lead-light">
            Privacy-first household intelligence for arrival safety, climate,
            lighting, and daily rhythm. Everything stays encrypted on your home device.
          </p>
        </div>

        <figure className="hg-ed-signin-figure">
          <img
            src={HERO_SANCTUARY_IMAGE}
            alt="Minimalist architectural living room sanctuary at dusk"
            className="hg-ed-signin-img"
          />
          <figcaption className="hg-ed-signin-caption">
            <span>The Intelligent Sanctuary</span>
            <span>0s audio retention · On-device SQLCipher</span>
          </figcaption>
        </figure>
      </section>

      <section className="hg-ed-signin-panel" aria-label="Parent authentication">
        <div className="hg-ed-signin-form-wrap">
          <div className="hg-ed-eyebrow">Parent Portal</div>
          <h2 className="hg-ed-panel-title">Enter your home</h2>
          <p className="hg-ed-muted-copy">
            Authenticate locally with your parent credentials to manage entry,
            climate, lighting, routines, and safety policies.
          </p>

          {displayedError ? (
            <div className="hg-ed-notice hg-ed-notice-crimson" role="alert">
              <span>{displayedError}</span>
            </div>
          ) : null}

          <form
            className="hg-ed-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (busy || submittingRef.current) {
                return;
              }
              const cleanUsername = username.trim();
              if (!cleanUsername || !password || !password.trim()) {
                setLocalError("Enter both your username and password.");
                return;
              }
              if (totpRequired && totpCode.trim().length !== 6) {
                setLocalError("Enter the 6-digit code from your authenticator app.");
                return;
              }
              setLocalError(null);
              submittingRef.current = true;
              onLogin(cleanUsername, password, totpRequired ? totpCode.trim() : "");
            }}
          >
            <label className="hg-ed-field">
              <span className="hg-ed-label">Username</span>
              <input
                className="hg-ed-input"
                autoComplete="username"
                value={username}
                onChange={(e) => {
                  setUsername(e.target.value);
                  if (localError) {
                    setLocalError(null);
                  }
                  if (totpRequired) {
                    setTotpCode("");
                    onResetTotpChallenge?.();
                  }
                }}
                required
              />
            </label>
            <label className="hg-ed-field">
              <span className="hg-ed-label">Password</span>
              <input
                className="hg-ed-input"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (localError) {
                    setLocalError(null);
                  }
                }}
                required
              />
            </label>
            {totpRequired ? (
              <label className="hg-ed-field">
                <span className="hg-ed-label">Authenticator Code</span>
                <input
                  className="hg-ed-input"
                  inputMode="numeric"
                  autoComplete="one-time-code"
                  pattern="[0-9]{6}"
                  maxLength={6}
                  placeholder="6-digit code"
                  value={totpCode}
                  onChange={(e) => {
                    setTotpCode(e.target.value.replace(/\D+/g, "").slice(0, 6));
                    if (localError) {
                      setLocalError(null);
                    }
                  }}
                  autoFocus
                  required
                />
              </label>
            ) : null}

            <div className="hg-ed-form-actions">
              <button className="hg-ed-btn-primary" type="submit" disabled={busy}>
                {busy ? "Signing in…" : totpRequired ? "Verify & sign in" : "Sign in to Homeguard"}
              </button>
              {totpRequired ? (
                <button
                  type="button"
                  className="hg-ed-text-link"
                  disabled={busy}
                  onClick={() => {
                    setTotpCode("");
                    setLocalError(null);
                    onResetTotpChallenge?.();
                  }}
                >
                  Use a different account
                </button>
              ) : null}
            </div>
          </form>

          {onStartDemo ? (
            <div className="hg-ed-signin-divider">
              <div className="hg-ed-eyebrow">Interactive Preview</div>
              <p className="hg-ed-muted-copy" style={{ marginTop: "0.35rem" }}>
                Explore how intelligent household management works — arrival simulation,
                routines, safety policies, and rooms in an isolated sample household.
              </p>
              <div className="hg-ed-inline-links">
                <button
                  type="button"
                  className="hg-ed-btn-outline"
                  disabled={busy}
                  onClick={onStartDemo}
                >
                  {busy ? "Preparing demo…" : "Try Demo"}
                </button>
                {onOpenProductExperience ? (
                  <button
                    type="button"
                    className="hg-ed-text-link"
                    disabled={busy}
                    onClick={onOpenProductExperience}
                  >
                    Product Experience →
                  </button>
                ) : null}
              </div>
            </div>
          ) : null}

          {devAvailable && onOpenDiagnostics ? (
            <div className="hg-ed-signin-footer">
              <button
                type="button"
                className="hg-ed-text-link"
                onClick={onOpenDiagnostics}
              >
                Open Development Diagnostics — Simulator Only
              </button>
            </div>
          ) : null}
        </div>
      </section>
      </div>

      <ProductDemoFilm />
    </div>
  );
}
