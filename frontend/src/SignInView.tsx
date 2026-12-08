import { useState } from "react";

export interface SignInViewProps {
  busy: boolean;
  error: string | null;
  devAvailable: boolean;
  totpRequired?: boolean;
  onLogin: (username: string, password: string, totpCode: string) => void;
  onResetTotpChallenge?: () => void;
  onOpenDiagnostics?: () => void;
}

export function SignInView({
  busy,
  error,
  devAvailable,
  totpRequired = false,
  onLogin,
  onResetTotpChallenge,
  onOpenDiagnostics,
}: SignInViewProps) {
  const [username, setUsername] = useState("parent");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");

  return (
    <div className="hg-signin-shell">
      <div className="hg-card">
        <div className="hg-brand-cluster" style={{ marginBottom: "1rem" }}>
          <span className="hg-logo-mark" aria-hidden="true">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9">
              <path d="M3 10.5L12 3l9 7.5V20a1 1 0 0 1-1 1h-5.5v-6h-5v6H4a1 1 0 0 1-1-1v-9.5z" />
            </svg>
          </span>
          <div>
            <div className="hg-brand-name">HOMEGUARD</div>
            <h1 className="hg-card-title">Household Parent Portal</h1>
          </div>
        </div>

        <p className="hg-muted" style={{ marginBottom: "1rem" }}>
          Sign in locally to check home arrivals, guide daily routines, and manage safety settings.
          All household data stays encrypted on your home device.
        </p>

        {error ? (
          <div className="hg-alert-banner hg-alert-banner-warn" role="alert" style={{ marginBottom: "1rem" }}>
            <span>{error}</span>
          </div>
        ) : null}

        <form
          className="hg-stack"
          onSubmit={(e) => {
            e.preventDefault();
            onLogin(username, password, totpRequired ? totpCode : "");
          }}
        >
          <label className="hg-field">
            <span className="hg-label">Username</span>
            <input
              className="hg-input"
              autoComplete="username"
              value={username}
              onChange={(e) => {
                setUsername(e.target.value);
                if (totpRequired) {
                  setTotpCode("");
                  onResetTotpChallenge?.();
                }
              }}
              required
            />
          </label>
          <label className="hg-field">
            <span className="hg-label">Password</span>
            <input
              className="hg-input"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </label>
          {totpRequired ? (
            <label className="hg-field">
              <span className="hg-label">Authenticator Code</span>
              <input
                className="hg-input"
                inputMode="numeric"
                autoComplete="one-time-code"
                pattern="[0-9]{6}"
                maxLength={6}
                placeholder="Enter 6-digit authenticator code"
                value={totpCode}
                onChange={(e) => setTotpCode(e.target.value.replace(/\D+/g, "").slice(0, 6))}
                autoFocus
                required
              />
            </label>
          ) : null}

          <button className="hg-btn hg-btn-primary" type="submit" disabled={busy}>
            {busy ? "Signing in..." : totpRequired ? "Verify & sign in" : "Sign in to Homeguard"}
          </button>
          {totpRequired ? (
            <button
              type="button"
              className="hg-btn hg-btn-ghost"
              disabled={busy}
              onClick={() => {
                setTotpCode("");
                onResetTotpChallenge?.();
              }}
            >
              Use a different account
            </button>
          ) : null}
        </form>

        {devAvailable && onOpenDiagnostics ? (
          <div style={{ marginTop: "1.25rem", paddingTop: "1rem", borderTop: "1px solid var(--hg-border)" }}>
            <button type="button" className="hg-btn hg-btn-ghost" onClick={onOpenDiagnostics}>
              Open Development Diagnostics — Simulator Only
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );
}
