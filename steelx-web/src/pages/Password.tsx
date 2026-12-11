import { useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";

import { AuthLayout, ErrorText, PasswordInput, Submit } from "../components/ui";
import { api, ApiError } from "../lib/api";

const LAYOUT = {
  tag: "Admin and NBFC accounts",
  headline: "Reset your password.",
  lede: "Stockist and buyer accounts sign in with a code sent to their mobile, so they never need a password.",
};

export function ForgotPassword() {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<{ message: string; dev_reset_url?: string } | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setDone(await api("POST", "/api/v1/auth/password/forgot", { email }));
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthLayout {...LAYOUT} foot={<Link to="/admin/login">Back to sign in</Link>}>
      {done ? (
        <>
          <h2>Check your email</h2>
          <p className="sub">{done.message}</p>
          {done.dev_reset_url && (
            <div className="testmode">
              <span>Test mode: email isn't connected yet.</span>
              <a className="link-btn" href={done.dev_reset_url.replace(/^https?:\/\/[^/]+/, "")}>Open reset link</a>
            </div>
          )}
        </>
      ) : (
        <form onSubmit={submit}>
          <h2>Forgot password</h2>
          <p className="sub">Enter your work email and we'll send a link to choose a new password.</p>
          <div className="field">
            <label htmlFor="email">Work email</label>
            <div className="input">
              <input id="email" type="email" autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} required autoFocus />
            </div>
            <ErrorText>{error}</ErrorText>
          </div>
          <Submit busy={busy}>Send reset link</Submit>
        </form>
      )}
    </AuthLayout>
  );
}

export function ResetPassword() {
  const { token = "" } = useParams();
  const [masked, setMasked] = useState<string | null>(null);
  const [fatal, setFatal] = useState<string | null>(null);
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  useEffect(() => {
    api<{ email: string }>("GET", `/api/v1/auth/password/reset/${encodeURIComponent(token)}`)
      .then((r) => setMasked(r.email))
      .catch((e: ApiError) => setFatal(e.message));
  }, [token]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (pw !== pw2) return setError("The two passwords don't match.");
    setBusy(true);
    try {
      await api("POST", "/api/v1/auth/password/reset", { token, password: pw });
      setDone(true);
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthLayout {...LAYOUT} foot={<Link to="/admin/login">Back to sign in</Link>}>
      {fatal ? (
        <>
          <h2>Link expired</h2>
          <p className="sub">{fatal}</p>
          <Link className="btn btn-quiet" to="/forgot-password">Ask for a new link</Link>
        </>
      ) : done ? (
        <>
          <h2>Password changed</h2>
          <p className="sub">Password changed. Sign in again.</p>
          <div className="row" style={{ marginTop: 0 }}>
            <Link className="btn btn-primary" to="/admin/login">Admin sign-in</Link>
            <Link className="btn btn-quiet" to="/nbfc/login">NBFC sign-in</Link>
          </div>
        </>
      ) : (
        <form onSubmit={submit}>
          <h2>New password</h2>
          <p className="sub">{masked ? <>For <strong>{masked}</strong>.</> : "Checking your link…"}</p>
          <div className="field">
            <label htmlFor="pw">New password</label>
            <PasswordInput id="pw" value={pw} onChange={setPw} autoComplete="new-password" autoFocus />
            <p className="hint">At least 12 characters, with upper- and lower-case letters and a number.</p>
          </div>
          <div className="field">
            <label htmlFor="pw2">Type it again</label>
            <PasswordInput id="pw2" value={pw2} onChange={setPw2} autoComplete="new-password" invalid={!!error} />
            <ErrorText>{error}</ErrorText>
          </div>
          <Submit busy={busy} disabled={!masked}>Change password</Submit>
        </form>
      )}
    </AuthLayout>
  );
}
