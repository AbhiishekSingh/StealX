/* eslint-disable @typescript-eslint/no-explicit-any */
// Company self sign-up (stockists and buyers). Step 1 proves the mobile number in the sign-in layout;
// the company steps then run full width: company & GST, addresses, items, owner & review.
import { Building2, Check, Store, Truck } from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";

import { Btn, Card, Field, Note, Toasts } from "../admin/kit";
import { AuthLayout, Brand, ErrorText, OtpInput, Submit, useCountdown } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";

type Challenge = { challenge_id: string; phone: string; expires_in: number; resend_in: number; dev_code?: string };
type Place = { pick: boolean; name: string; address: string; city: string; state: string; gstin?: string };

export default function Signup() {
  const [token, setToken] = useState<string | null>(null);
  const [phone, setPhone] = useState("");
  return token ? <Wizard token={token} phone={phone} /> : <Verify onDone={(t, p) => { setToken(t); setPhone(p); }} />;
}

function Verify({ onDone }: { onDone: (token: string, phone: string) => void }) {
  const [phone, setPhone] = useState("");
  const [ch, setCh] = useState<Challenge | null>(null);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [round, setRound] = useState(0);
  const resendIn = useCountdown(ch?.resend_in ?? 0, round);
  const digits = phone.replace(/\D/g, "").slice(-10);

  async function request(e?: FormEvent) {
    e?.preventDefault();
    setError(null);
    if (!/^[6-9]\d{9}$/.test(digits)) { setError("Enter a 10-digit Indian mobile number."); return; }
    setBusy(true);
    try { setCh(await api<Challenge>("POST", "/api/v1/signup/otp/request", { phone: digits })); setCode(""); setRound((n) => n + 1); }
    catch (err) { setError((err as ApiError).message); } finally { setBusy(false); }
  }
  async function verify(value = code) {
    if (!ch || value.length !== 6 || busy) return;
    setBusy(true); setError(null);
    try {
      const r = await api<{ signup_token: string; phone: string }>("POST", "/api/v1/signup/otp/verify", { challenge_id: ch.challenge_id, code: value });
      onDone(r.signup_token, r.phone);
    } catch (err) {
      const e = err as ApiError;
      setError(e.message); setCode("");
      if (["otp_expired", "otp_locked"].includes(e.body.code)) setCh({ ...ch, resend_in: 0 });
    } finally { setBusy(false); }
  }
  return (
    <AuthLayout headline="Register your company." foot={<span>Already on Steel Exchange? <Link to="/login">Sign in</Link></span>}>
      {!ch ? (
        <form onSubmit={request} noValidate>
          <h2>Register</h2>
          <p className="sub">Stockists and buyers register here. You'll need your GSTIN; documents can be uploaded after you submit.</p>
          <div className="field">
            <label htmlFor="phone">Owner's mobile number</label>
            <div className={"input" + (error ? " invalid" : "")}>
              <span className="prefix">+91</span>
              <input id="phone" inputMode="numeric" autoComplete="tel-national" placeholder="98000 00000" value={phone}
                onChange={(e) => setPhone(e.target.value.replace(/[^\d\s]/g, "").slice(0, 12))} autoFocus />
            </div>
            <ErrorText>{error}</ErrorText>
          </div>
          <Submit busy={busy}>Send code</Submit>
          <p className="hint">This number becomes your sign-in. We'll text you a 6-digit code.</p>
        </form>
      ) : (
        <form onSubmit={(e) => { e.preventDefault(); void verify(); }} noValidate>
          <h2>Enter code</h2>
          <p className="sub">Sent to <strong>{ch.phone}</strong>.</p>
          {ch.dev_code && (
            <div className="testmode">
              <span>Test mode code <strong>{ch.dev_code}</strong></span>
              <button type="button" className="link-btn" onClick={() => { setCode(ch.dev_code!); void verify(ch.dev_code); }}>Use it</button>
            </div>
          )}
          <div className="field">
            <OtpInput value={code} onChange={setCode} onComplete={(v) => void verify(v)} invalid={!!error} label="6-digit code" />
            <ErrorText>{error}</ErrorText>
          </div>
          <Submit busy={busy} disabled={code.length !== 6}>Continue</Submit>
          <div className="row">
            <button type="button" className="link-btn" onClick={() => { setCh(null); setError(null); }}>Change number</button>
            <button type="button" className="link-btn" disabled={resendIn > 0 || busy} onClick={() => void request()}>
              {resendIn > 0 ? `Resend in 0:${String(resendIn).padStart(2, "0")}` : "Resend code"}</button>
          </div>
        </form>
      )}
    </AuthLayout>
  );
}

const STEPS = ["Company", "Addresses", "Items", "Owner & review"];
const cityOf = (address: string) => { const parts = address.split(",").map((x) => x.trim()).filter(Boolean); return parts.length >= 2 ? parts[parts.length - 2] : ""; };

function Wizard({ token, phone }: { token: string; phone: string }) {
  const nav = useNavigate();
  const { reload } = useAuth();
  const h = { "X-Signup-Token": token };
  const [opts, setOpts] = useState<any>(null);
  const [step, setStep] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [f, setF] = useState({ org_type: "", business_type: "", legal_name: "", trade_name: "", gstin: "", owner_name: "", owner_email: "",
    registered_address: "", city: "", state: "", pin: "", min_order_qty: "", accept_terms: false });
  const [gst, setGst] = useState<any>(null);
  const [places, setPlaces] = useState<Place[]>([]);
  const [items, setItems] = useState<string[]>([]);
  const [extra, setExtra] = useState("");
  const set = (k: string, v: string | boolean) => setF({ ...f, [k]: v });

  useEffect(() => { void call("GET", "/api/v1/signup/options").then((o) => o && setOpts(o)); }, []);  // eslint-disable-line react-hooks/exhaustive-deps

  async function call<T = any>(method: string, path: string, body?: unknown): Promise<T | null> {
    setErr(null);
    try {
      const r = await fetch(path, { method, credentials: "same-origin", headers: { ...h, ...(body ? { "Content-Type": "application/json" } : {}), "X-Client": "web" },
        body: body ? JSON.stringify(body) : undefined });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) { setErr(j.detail?.message ?? "Something went wrong. Try again."); return null; }
      return j as T;
    } catch { setErr("Can't reach Steel Exchange. Check your internet connection."); return null; }
  }

  async function fetchGst() {
    setBusy(true);
    const r = await call("POST", "/api/v1/signup/lookup", { gstin: f.gstin, legal_name: f.legal_name || undefined });
    setBusy(false);
    if (!r) return;
    setGst(r);
    setPlaces(r.places.map((p: any, i: number) => ({ pick: i === 0, name: i === 0 ? (f.org_type === "stockist" ? "Main warehouse" : "Main site") : "",
      address: p.address, city: cityOf(p.address), state: p.state, gstin: i === 0 ? f.gstin.toUpperCase() : undefined })));
    setF((x) => ({ ...x, registered_address: x.registered_address || r.places[0]?.address || "", city: x.city || cityOf(r.places[0]?.address ?? ""),
      state: x.state || r.state || "", trade_name: x.trade_name || "" }));
  }

  async function addState() {
    setBusy(true);
    const r = await call("POST", "/api/v1/signup/lookup", { gstin: extra, same_pan_as: f.gstin });
    setBusy(false);
    if (!r) return;
    setPlaces([...places, ...r.places.map((p: any) => ({ pick: true, name: "", address: p.address, city: cityOf(p.address), state: p.state, gstin: extra.toUpperCase() }))]);
    setExtra("");
  }

  async function submit() {
    setBusy(true);
    const r = await call("POST", "/api/v1/signup/submit", {
      ...f, min_order_qty: f.min_order_qty ? Number(f.min_order_qty) : null, owner_email: f.owner_email || null, trade_name: f.trade_name || null,
      places: places.filter((p) => p.pick).map(({ name, address, city, state, gstin }) => ({ name, address, city, state, gstin })), items,
    });
    setBusy(false);
    if (r) { await reload(); nav("/home", { replace: true }); }
  }

  const chosen = places.filter((p) => p.pick);
  const ok = [
    !!f.org_type && f.legal_name.trim().length >= 2 && !!gst,
    chosen.length > 0 && chosen.every((p) => p.name.trim().length >= 2 && p.city.trim().length >= 2),
    items.length > 0 && (f.org_type !== "stockist" || Number(f.min_order_qty) > 0),
    f.owner_name.trim().length >= 2 && /^[1-9]\d{5}$/.test(f.pin) && f.registered_address.length >= 5 && f.city.length >= 2 && f.state.length >= 2 && f.accept_terms,
  ];
  const cats = useMemo(() => {
    const m = new Map<string, any[]>();
    (opts?.items ?? []).forEach((i: any) => m.set(i.category, [...(m.get(i.category) ?? []), i]));
    return Array.from(m.entries());
  }, [opts]);
  const place = f.org_type === "stockist" ? "warehouse" : "delivery address";

  return (
    <>
      <header className="top"><Brand /><span className="grow" /><span className="muted small">Verified {phone}</span></header>
      <div className="work signup">
        <h1>Register your company</h1>
        <ol className="signup-steps" aria-label="Steps">
          {STEPS.map((s, i) => <li key={s} className={i === step ? "on" : i < step ? "done" : ""} aria-current={i === step ? "step" : undefined}>
            <span>{i < step ? <Check size={14} /> : i + 1}</span>{s}</li>)}
        </ol>
        {err && <Note tone="bad">{err}</Note>}

        {step === 0 && <Card title="Company and GST" pad>
          <div className="type-pick" role="radiogroup" aria-label="Company type">
            {[["stockist", "Stockist", "I sell steel from my warehouses", Store], ["buyer", "Buyer", "I buy steel for my business", Truck]].map(([k, l, d, I]: any) => (
              <button key={k} type="button" role="radio" aria-checked={f.org_type === k} className={f.org_type === k ? "on" : ""} onClick={() => set("org_type", k)}>
                <I size={22} /><b>{l}</b><small>{d}</small></button>))}
          </div>
          <div className="grid2">
            <Field label="Business type"><select className="aselect" value={f.business_type} onChange={(e) => set("business_type", e.target.value)}>
              <option value="">Choose</option>{opts?.business_types.map((b: string) => <option key={b}>{b}</option>)}</select></Field>
            <Field label="Legal name (as on GST)"><input className="ainput" value={f.legal_name} onChange={(e) => set("legal_name", e.target.value)} /></Field>
            <Field label="Trade name (optional)"><input className="ainput" value={f.trade_name} onChange={(e) => set("trade_name", e.target.value)} /></Field>
            <Field label="GSTIN" hint="Your PAN is read from it.">
              <span style={{ display: "flex", gap: 8 }}>
                <input className="ainput mono" maxLength={15} value={f.gstin} placeholder="24ABCDE1234F1Z5" onChange={(e) => { set("gstin", e.target.value.toUpperCase()); setGst(null); }} />
                <span style={{ whiteSpace: "nowrap" }}><Btn disabled={f.gstin.length !== 15 || busy} onClick={fetchGst}>Fetch details</Btn></span>
              </span>
            </Field>
          </div>
          {gst && <div className="gst-box">
            <b><Building2 size={16} /> {gst.gst.legal_name ?? f.legal_name}</b>
            <span>GST {gst.gst.status} · registered {gst.gst.registration_date} · {gst.gst.constitution} · {gst.gst.state}</span>
            <span>PAN {f.gstin.slice(2, 12)} {gst.pan_matches_gstin ? "matches the GSTIN" : "doesn't match"}{gst.provider === "test" ? " · test data" : ""}</span>
          </div>}
        </Card>}

        {step === 1 && <Card title={`${f.org_type === "stockist" ? "Warehouses" : "Delivery addresses"} from your GST registration`} pad>
          <p className="muted small">Tick the places to use and name them. Add places in other states by their GSTIN (same PAN).</p>
          {places.map((p, i) => (
            <div key={i} className={"place-row" + (p.pick ? " on" : "")}>
              <input type="checkbox" checked={p.pick} aria-label={`Use ${p.address}`} onChange={(e) => setPlaces(places.map((x, j) => (j === i ? { ...x, pick: e.target.checked } : x)))} />
              <div className="grow"><span>{p.address}</span><small>{p.state}{p.gstin ? ` · GSTIN ${p.gstin}` : ""}</small></div>
              {p.pick && <>
                <input className="ainput" placeholder={`Name this ${place}`} aria-label="Name" value={p.name} onChange={(e) => setPlaces(places.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} />
                <input className="ainput" style={{ width: 140 }} placeholder="City" aria-label="City" value={p.city} onChange={(e) => setPlaces(places.map((x, j) => (j === i ? { ...x, city: e.target.value } : x)))} />
              </>}
            </div>
          ))}
          <div style={{ display: "flex", gap: 8, marginTop: 12, maxWidth: 480 }}>
            <input className="ainput mono" maxLength={15} placeholder="GSTIN in another state" value={extra} onChange={(e) => setExtra(e.target.value.toUpperCase())} />
            <Btn disabled={extra.length !== 15 || busy} onClick={addState}>Add state</Btn>
          </div>
        </Card>}

        {step === 2 && <Card title={f.org_type === "stockist" ? "Items you deal in" : "Items you buy"} pad>
          <p className="muted small">{f.org_type === "stockist" ? "Buyers' enquiries for these items reach you, even on days you have no stock." : "Used to suggest stockists and for credit offers."}</p>
          {cats.map(([cat, list]) => (
            <div key={cat} className="afield" role="group" aria-label={cat}>
              <span>{cat}</span>
              <div className="brand-chips">{list.map((i: any) => <button key={i.id} type="button" aria-pressed={items.includes(i.id)} className={items.includes(i.id) ? "on" : ""}
                onClick={() => setItems(items.includes(i.id) ? items.filter((x) => x !== i.id) : [...items, i.id])}>{i.name}</button>)}</div>
            </div>
          ))}
          <div className="grid3">
            <Field label={`Minimum quantity per order (MT)${f.org_type === "stockist" ? "" : ", optional"}`}>
              <input className="ainput" type="number" min={0.1} step="0.5" value={f.min_order_qty} onChange={(e) => set("min_order_qty", e.target.value)} /></Field>
          </div>
        </Card>}

        {step === 3 && <Card title="Owner and review" pad>
          <div className="grid3">
            <Field label="Owner's name"><input className="ainput" value={f.owner_name} onChange={(e) => set("owner_name", e.target.value)} /></Field>
            <Field label="Owner's email (optional)"><input className="ainput" type="email" value={f.owner_email} onChange={(e) => set("owner_email", e.target.value)} /></Field>
            <Field label="Mobile (sign-in)"><input className="ainput" value={phone} disabled /></Field>
          </div>
          <Field label="Registered address"><input className="ainput" value={f.registered_address} onChange={(e) => set("registered_address", e.target.value)} /></Field>
          <div className="grid3">
            <Field label="City"><input className="ainput" value={f.city} onChange={(e) => set("city", e.target.value)} /></Field>
            <Field label="State"><select className="aselect" value={f.state} onChange={(e) => set("state", e.target.value)}><option value="">Choose</option>
              {opts?.states.map((s: string) => <option key={s}>{s}</option>)}</select></Field>
            <Field label="PIN code"><input className="ainput" inputMode="numeric" maxLength={6} value={f.pin} onChange={(e) => set("pin", e.target.value.replace(/\D/g, ""))} /></Field>
          </div>
          <div className="review">
            <div><small>Company</small>{f.legal_name}{f.trade_name ? ` (${f.trade_name})` : ""} · {f.org_type} · GSTIN {f.gstin}</div>
            <div><small>{f.org_type === "stockist" ? "Warehouses" : "Delivery addresses"}</small>{chosen.map((p) => `${p.name}, ${p.city}`).join(" · ")}</div>
            <div><small>Items</small>{items.length} chosen{f.min_order_qty ? ` · minimum ${f.min_order_qty} MT per order` : ""}</div>
            <div><small>Documents after submit</small>{(opts?.documents[f.org_type] ?? []).filter((d: any) => d.mandatory).map((d: any) => d.name).join(", ")}</div>
          </div>
          <label className="toggle-row"><input type="checkbox" checked={f.accept_terms} onChange={(e) => set("accept_terms", e.target.checked)} />
            I accept the Steel Exchange terms and privacy policy (version {opts?.terms_version}), and confirm these details are correct.</label>
        </Card>}

        <div className="savebar">
          {step > 0 && <Btn onClick={() => setStep(step - 1)}>Back</Btn>}
          <span className="grow" />
          {step < 3 ? <Btn tone="primary" disabled={!ok[step]} onClick={() => setStep(step + 1)}>Next: {STEPS[step + 1]}</Btn>
            : <Btn tone="primary" disabled={!ok.every(Boolean) || busy} onClick={submit}>Submit for verification</Btn>}
        </div>
      </div>
      <Toasts />
    </>
  );
}
