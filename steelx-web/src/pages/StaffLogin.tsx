import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";

import { AuthLayout, ErrorText, OtpInput, PasswordInput, Submit } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";

type Portal = "super_admin" | "verification_officer" | "nbfc";

// Test helpers need both a test build of the web app AND an API running with dev tools on.
const DEV = import.meta.env.VITE_TEST_MODE === "true";

export default function StaffLogin({ kind }: { kind: "admin" | "nbfc" }) {
  const nav = useNavigate();
  const { reload } = useAuth();
  const [portal, setPortal] = useState<Portal>(kind === "nbfc" ? "nbfc" : "super_admin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [mfaToken, setMfaToken] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [useBackup, setUseBackup] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function signIn(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const r = await api<{ mfa_token: string }>("POST", "/api/v1/auth/password/login", { email, password, portal });
      setMfaToken(r.mfa_token);
      setPassword("");
      setCode("");
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  async function verify(value = code) {
    if (!mfaToken || busy) return;
    if (!useBackup && value.length !== 6) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ backup_codes_left?: number }>("POST", "/api/v1/auth/mfa/verify", { mfa_token: mfaToken, code: value });
      await reload();
      nav("/home", { replace: true, state: r.backup_codes_left !== undefined ? { backupLeft: r.backup_codes_left } : undefined });
    } catch (err) {
      const e = err as ApiError;
      setError(e.message);
      setCode("");
      if (["mfa_locked", "link_expired"].includes(e.body.code)) setMfaToken(null);
    } finally {
      setBusy(false);
    }
  }

  async function fillDevCode() {
    try {
      const r = await api<{ code: string }>("GET", `/api/v1/dev/totp?email=${encodeURIComponent(email)}`);
      setCode(r.code);
      void verify(r.code);
    } catch {
      setNotice("Test helper isn't available for this account.");
    }
  }

  const copy =
    kind === "admin"
      ? {
          headline: "Control room.",
        }
      : {
          headline: "Credit for steel buyers.",
        };

  return (
    <AuthLayout
      {...copy}
      foot={
        <>
          <Link to="/forgot-password">Forgot password?</Link>
          <Link to="/login">Stockist or buyer sign-in</Link>
        </>
      }
    >
      {!mfaToken ? (
        <form onSubmit={signIn}>
          <h2>Sign in</h2>
          {kind === "admin" && (
            <div className="switch" role="group" aria-label="Sign in as">
              <button type="button" aria-pressed={portal === "super_admin"} onClick={() => setPortal("super_admin")}>
                Super admin
              </button>
              <button type="button" aria-pressed={portal === "verification_officer"} onClick={() => setPortal("verification_officer")}>
                Verification officer
              </button>
            </div>
          )}
          <div className="field">
            <label htmlFor="email">Work email</label>
            <div className={"input" + (error ? " invalid" : "")}>
              <input id="email" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus maxLength={254} />
            </div>
          </div>
          <div className="field">
            <label htmlFor="password">Password</label>
            <PasswordInput id="password" value={password} onChange={setPassword} autoComplete="current-password" invalid={!!error} />
            <ErrorText>{error}</ErrorText>
          </div>
          <Submit busy={busy}>Continue</Submit>
        </form>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void verify();
          }}
        >
          <h2>{useBackup ? "Backup code" : "Authenticator code"}</h2>
          <p className="sub">
            {useBackup
              ? "Enter one of the backup codes you saved when you set up your account. Each works once."
              : "Open your authenticator app and enter the 6-digit code for Steel Exchange."}
          </p>
          {DEV && !useBackup && (
            <div className="testmode">
              <span>Test mode</span>
              <button type="button" className="link-btn" onClick={() => void fillDevCode()}>
                Fill the current code
              </button>
            </div>
          )}
          <div className="field">
            {useBackup ? (
              <div className={"input" + (error ? " invalid" : "")}>
                <input aria-label="Backup code" placeholder="ABCD-EFGH" value={code} onChange={(e) => setCode(e.target.value.toUpperCase().slice(0, 9))} autoFocus autoComplete="off" />
              </div>
            ) : (
              <OtpInput value={code} onChange={setCode} onComplete={(v) => void verify(v)} invalid={!!error} label="Authenticator code" />
            )}
            <ErrorText>{error}</ErrorText>
            {notice && <p className="hint">{notice}</p>}
          </div>
          <Submit busy={busy} disabled={useBackup ? code.replace(/\W/g, "").length !== 8 : code.length !== 6}>
            Sign in
          </Submit>
          <div className="row">
            <button type="button" className="link-btn" onClick={() => { setMfaToken(null); setError(null); }}>
              Start again
            </button>
            <button type="button" className="link-btn" onClick={() => { setUseBackup(!useBackup); setCode(""); setError(null); }}>
              {useBackup ? "Use authenticator app" : "Use a backup code"}
            </button>
          </div>
        </form>
      )}
    </AuthLayout>
  );
}
