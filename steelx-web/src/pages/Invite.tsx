import QRCode from "qrcode";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { AuthLayout, ErrorText, OtpInput, PasswordInput, Submit } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";

type InviteInfo = { full_name: string; email: string; org: { name: string }; roles: { name: string }[] };
type Enrol = { enroll_token: string; otpauth_uri: string; secret: string; account: string };

// Setting up a staff account is a real sequence: password → authenticator → backup codes.
export default function Invite() {
  const { token = "" } = useParams();
  const nav = useNavigate();
  const { reload } = useAuth();
  const [info, setInfo] = useState<InviteInfo | null>(null);
  const [fatal, setFatal] = useState<string | null>(null);
  const [step, setStep] = useState(0);
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [enrol, setEnrol] = useState<Enrol | null>(null);
  const [qr, setQr] = useState("");
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[]>([]);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<InviteInfo>("GET", `/api/v1/auth/invite/${encodeURIComponent(token)}`)
      .then(setInfo)
      .catch((e: ApiError) => setFatal(e.message));
  }, [token]);

  useEffect(() => {
    if (enrol) void QRCode.toDataURL(enrol.otpauth_uri, { margin: 0, width: 320, color: { dark: "#17181c", light: "#ece8e0" } }).then(setQr);
  }, [enrol]);

  async function setPassword(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (pw !== pw2) return setError("The two passwords don't match.");
    setBusy(true);
    try {
      setEnrol(await api<Enrol>("POST", "/api/v1/auth/invite/accept", { token, password: pw }));
      setStep(1);
    } catch (err) {
      setError((err as ApiError).message);
    } finally {
      setBusy(false);
    }
  }

  async function confirm(value = code) {
    if (!enrol || value.length !== 6 || busy) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api<{ backup_codes: string[] }>("POST", "/api/v1/auth/mfa/enroll/confirm", { enroll_token: enrol.enroll_token, code: value });
      setCodes(r.backup_codes);
      setStep(2);
    } catch (err) {
      setError((err as ApiError).message);
      setCode("");
    } finally {
      setBusy(false);
    }
  }

  function download() {
    const text = `Steel Exchange backup codes for ${info?.email}\nEach code works once.\n\n${codes.join("\n")}\n`;
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: "steel-exchange-backup-codes.txt" });
    a.click();
    URL.revokeObjectURL(url);
    setSaved(true);
  }

  const dots = (
    <div className="steps-dots" aria-label={`Step ${step + 1} of 3`}>
      {[0, 1, 2].map((i) => (
        <span key={i} className={i <= step ? "on" : ""} />
      ))}
    </div>
  );

  return (
    <AuthLayout
      tag="Account set-up"
      headline="Set up your account."
      lede="Choose a password, connect an authenticator app, and save your backup codes. It takes about two minutes."
      foot={<Link to="/admin/login">Back to sign in</Link>}
    >
      {fatal ? (
        <>
          <h2>Link expired</h2>
          <p className="sub">{fatal}</p>
        </>
      ) : !info ? (
        <p className="sub">Checking your invite…</p>
      ) : step === 0 ? (
        <form onSubmit={setPassword}>
          {dots}
          <h2>Welcome, {info.full_name.split(" ")[0]}</h2>
          <p className="sub">
            You're joining <strong>{info.org.name}</strong> as {info.roles.map((r) => r.name).join(", ")}. Your sign-in email is{" "}
            <strong>{info.email}</strong>.
          </p>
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
          <Submit busy={busy}>Save password</Submit>
        </form>
      ) : step === 1 && enrol ? (
        <form onSubmit={(e) => { e.preventDefault(); void confirm(); }}>
          {dots}
          <h2>Connect authenticator</h2>
          <p className="sub">Scan with an authenticator app, then enter the code.</p>
          <div className="qr">{qr && <img src={qr} alt="QR code for your authenticator app" />}</div>
          <p className="hint">
            Can't scan? Enter this key: <span className="secret">{enrol.secret}</span>
          </p>
          <div className="field" style={{ marginTop: 18 }}>
            <OtpInput value={code} onChange={setCode} onComplete={(v) => void confirm(v)} invalid={!!error} label="Code from your authenticator" />
            <ErrorText>{error}</ErrorText>
          </div>
          <Submit busy={busy} disabled={code.length !== 6}>Confirm code</Submit>
        </form>
      ) : (
        <div>
          {dots}
          <h2>Save backup codes</h2>
          <p className="sub">Each code works once. Save them now: they won't be shown again.</p>
          <div className="codes">
            {codes.map((c) => (
              <span key={c}>{c}</span>
            ))}
          </div>
          <button type="button" className="btn btn-quiet" onClick={download} style={{ marginBottom: 12 }}>
            Download codes
          </button>
          <label className="row" style={{ justifyContent: "flex-start", marginTop: 4, marginBottom: 18 }}>
            <input type="checkbox" checked={saved} onChange={(e) => setSaved(e.target.checked)} /> I've saved these codes somewhere safe
          </label>
          <button type="button" className="btn btn-primary" disabled={!saved} onClick={async () => { await reload(); nav("/home", { replace: true }); }}>
            Go to the admin panel
          </button>
        </div>
      )}
    </AuthLayout>
  );
}
