import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";

import { AuthLayout, ErrorText, OtpInput, Submit, useCountdown } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";

type Challenge = { challenge_id: string; phone: string; expires_in: number; resend_in: number; dev_code?: string };


export default function CompanyLogin() {
  const nav = useNavigate();
  const { reload } = useAuth();
  const [phone, setPhone] = useState("");
  const [ch, setCh] = useState<Challenge | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [round, setRound] = useState(0);
  const resendIn = useCountdown(ch?.resend_in ?? 0, round);

  const digits = phone.replace(/\D/g, "").slice(-10);

  async function requestCode(e?: FormEvent) {
    e?.preventDefault();
    setError(null);
    if (!/^[6-9]\d{9}$/.test(digits)) {
      setError("Enter a 10-digit Indian mobile number.");
      return;
    }
    setBusy(true);
    try {
      const r = await api<Challenge>("POST", "/api/v1/auth/otp/request", { phone: digits });
      setCh(r);
      setCode("");
      setRound((n) => n + 1);
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  async function verify(value = code) {
    if (!ch || value.length !== 6 || busy) return;
    setBusy(true);
    setError(null);
    try {
      await api("POST", "/api/v1/auth/otp/verify", { challenge_id: ch.challenge_id, code: value });
      await reload();
      nav("/home", { replace: true });
    } catch (err) {
      const e = err as ApiError;
      setError(e.message);
      setCode("");
      if (e.body.code === "otp_expired" || e.body.code === "otp_locked") setCh({ ...ch, resend_in: 0 });
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthLayout
      headline="Where steel changes hands."
      foot={
        <>
          <span>
            NBFC partner? <Link to="/nbfc/login">Sign in here</Link>
          </span>
          <Link to="/admin/login">Admin panel</Link>
        </>
      }
    >
      {!ch ? (
        <form onSubmit={requestCode} noValidate>
          <h2>Sign in</h2>
          <div className="field">
            <label htmlFor="phone">Mobile number</label>
            <div className={"input" + (error ? " invalid" : "")}>
              <span className="prefix">+91</span>
              <input
                id="phone"
                inputMode="numeric"
                autoComplete="tel-national"
                placeholder="98000 00000"
                value={phone}
                onChange={(e) => setPhone(e.target.value.replace(/[^\d\s]/g, "").slice(0, 12))}
                autoFocus
                aria-describedby="phone-hint"
              />
            </div>
            <ErrorText>{error}</ErrorText>
          </div>
          <Submit busy={busy}>Send code</Submit>
          <p className="hint" id="phone-hint">
            We'll text you a 6-digit code. New to Steel Exchange? <Link to="/signup">Register your company</Link>
          </p>
        </form>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void verify();
          }}
          noValidate
        >
          <h2>Enter code</h2>
          <p className="sub">
            Sent to <strong>{ch.phone}</strong>. It works for {Math.round(ch.expires_in / 60)} minutes.
          </p>
          {ch.dev_code && (
            <div className="testmode">
              <span>
                Test mode code <strong>{ch.dev_code}</strong>
              </span>
              <button type="button" className="link-btn" onClick={() => { setCode(ch.dev_code!); void verify(ch.dev_code); }}>
                Use it
              </button>
            </div>
          )}
          <div className="field">
            <OtpInput value={code} onChange={setCode} onComplete={(v) => void verify(v)} invalid={!!error} label="6-digit code" />
            <ErrorText>{error}</ErrorText>
          </div>
          <Submit busy={busy} disabled={code.length !== 6}>
            Sign in
          </Submit>
          <div className="row">
            <button type="button" className="link-btn" onClick={() => { setCh(null); setError(null); }}>
              Change number
            </button>
            <button type="button" className="link-btn" disabled={resendIn > 0 || busy} onClick={() => void requestCode()}>
              {resendIn > 0 ? `Resend in 0:${String(resendIn).padStart(2, "0")}` : "Resend code"}
            </button>
          </div>
        </form>
      )}
    </AuthLayout>
  );
}
