import { Check, MapPin, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { api, ApiError } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import {
  act, Badge, Btn, day, EntHead, Field, inr, KV, label, Modal, num, Page, qs, State, Table, Tabs, toast, useLoad, useReason, when, Ent } from "../kit";
import { LineChart, Spark } from "../LineChart";
import { CompanySummary, History } from "./Onboarding";

type Row = Record<string, any>;

export function Companies() {
  const { can } = useAuth();
  const nav = useNavigate();
  const [f, setF] = useState({ org_type: "", status: "", state: "", city: "", q: "" });
  const list = useLoad<{ rows: Row[]; facets: { states: string[]; cities: string[] } }>(`/api/v1/admin/orgs${qs(f)}`, [JSON.stringify(f)]);
  const [adding, setAdding] = useState<string | null>(null);
  const [bulk, setBulk] = useState(false);
  const set = (k: string, v: string) => setF({ ...f, [k]: v });

  return (
    <Page title="Companies"
      actions={can("admin.orgs.manage") && <>
        <Btn tone="primary" onClick={() => setAdding("stockist")}>Add stockist</Btn>
        <Btn onClick={() => setAdding("buyer")}>Add buyer</Btn>
        <Btn onClick={() => setAdding("nbfc")}>Add NBFC</Btn>
        <Btn onClick={() => setBulk(true)}>Bulk add</Btn>
      </>}>
      <div className="filters">
        <input className="ainput" placeholder="Search name, code or GSTIN" value={f.q} onChange={(e) => set("q", e.target.value)} aria-label="Search" />
        <select className="aselect" value={f.org_type} onChange={(e) => set("org_type", e.target.value)} aria-label="Type">
          <option value="">All types</option><option value="stockist">Stockists</option><option value="buyer">Buyers</option><option value="nbfc">NBFCs</option>
        </select>
        <select className="aselect" value={f.status} onChange={(e) => set("status", e.target.value)} aria-label="Status">
          <option value="">Any status</option>{["active", "pending_verification", "suspended", "rejected", "deactivated"].map((s) => <option key={s} value={s}>{label(s)}</option>)}
        </select>
        <select className="aselect" value={f.state} onChange={(e) => set("state", e.target.value)} aria-label="State">
          <option value="">All states</option>{list.data?.facets.states.map((s) => <option key={s}>{s}</option>)}
        </select>
        <select className="aselect" value={f.city} onChange={(e) => set("city", e.target.value)} aria-label="City">
          <option value="">All cities</option>{list.data?.facets.cities.map((s) => <option key={s}>{s}</option>)}
        </select>
      </div>
      <State loading={list.loading && !list.data} error={list.error}>
        <Table rows={list.data?.rows ?? []} onRow={(r) => nav(`/admin/orgs/${r.id}`)} empty="No companies match these filters."
          cols={[
            { key: "name", label: "Company", render: (r) => <Ent name={r.name} sub={`${r.code} · GSTIN ${r.gstin ?? "—"}`} /> },
            { key: "type", label: "Type", render: (r) => label(r.type) },
            { key: "city", label: "Location", render: (r) => `${r.city ?? "—"}, ${r.state ?? ""}` },
            { key: "status", label: "Status", render: (r) => <Badge v={r.status} /> },
            { key: "users", label: "Users", num: true },
            { key: "created", label: "Joined", num: true, render: (r) => day(r.created_at) },
          ]} />
      </State>
      {adding && <AddCompany type={adding} onClose={() => setAdding(null)} onDone={(id) => { setAdding(null); nav(`/admin/orgs/${id}`); }} />}
      {bulk && <BulkAdd onClose={() => { setBulk(false); void list.reload(); }} />}
    </Page>
  );
}

// ---------------------------------------------------------------- add company (same form as self sign-up)

function DropZone({ name, mandatory, file, onFile }: { name: string; mandatory: boolean; file?: File; onFile: (f: File) => void }) {
  const [over, setOver] = useState(false);
  const ref = useRef<HTMLInputElement>(null);
  return (
    <div className={"dropzone" + (over ? " over" : "") + (file ? " has" : "")} role="button" tabIndex={0} aria-label={`Upload ${name}`}
      onClick={() => ref.current?.click()} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); ref.current?.click(); } }}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); const fl = e.dataTransfer.files?.[0]; if (fl) onFile(fl); }}>
      <span className="dz-i">{file ? <Check size={18} /> : <Upload size={18} />}</span>
      <div style={{ minWidth: 0 }}>
        <b>{name}{mandatory && <span className="money-tag">mandatory</span>}</b>
        <small>{file ? `${file.name} · ${(file.size / 1024 / 1024).toFixed(2)} MB · select to replace` : "Drop a PDF, PNG or JPG here, or select to browse (up to 10 MB)"}</small>
      </div>
      <input ref={ref} type="file" hidden accept=".pdf,.png,.jpg,.jpeg" onChange={(e) => { const fl = e.target.files?.[0]; if (fl) onFile(fl); }} />
    </div>
  );
}

function AddCompany({ type, onClose, onDone }: { type: string; onClose: () => void; onDone: (id: string) => void }) {
  const [step, setStep] = useState(0);
  const [form, setForm] = useState<Row>({ org_type: type, business_type: "", legal_name: "", trade_name: "", gstin: "", pan: "", registered_address: "",
    city: "", state: "", pin: "", owner: { name: "", designation: "", mobile: "", email: "" }, warehouses: [], items: [], min_order_qty: "",
    linked_nbfc_id: "", rbi_reg_no: "", nbfc_category: "", criteria: {} });
  const [look, setLook] = useState<Row | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [files, setFiles] = useState<Record<string, File>>({});
  const items = useLoad<Row[]>("/api/v1/admin/masters?kind=item&include_inactive=false");
  const btypes = useLoad<Row[]>("/api/v1/admin/masters?kind=business_type&include_inactive=false");
  const docTypes = useLoad<Row[]>("/api/v1/admin/masters?kind=document_type&include_inactive=false");
  const nbfcs = useLoad<Row[]>("/api/v1/admin/nbfcs");
  const set = (k: string, v: unknown) => setForm({ ...form, [k]: v });
  const setOwner = (k: string, v: string) => setForm({ ...form, owner: { ...form.owner, [k]: v } });

  async function lookup() {
    setErr(null);
    try {
      const r = await api<Row>("POST", "/api/v1/admin/orgs/lookup", { gstin: form.gstin, pan: form.pan || null });
      setLook(r);
      const g = r.gst;
      setForm((f: Row) => ({ ...f, gstin: g.gstin, pan: f.pan || g.gstin.slice(2, 12), state: g.state, registered_address: f.registered_address || g.principal_place,
        business_type: f.business_type || g.constitution,
        warehouses: f.warehouses.length ? f.warehouses : [g.principal_place, ...(g.additional_places || [])].map((a: string, i: number) => ({
          name: i ? `Godown ${i}` : "Main warehouse", address: a, city: a.split(",").slice(-2, -1)[0]?.trim() || "", state: g.state, include: i === 0 })) }));
    } catch (e) { setErr((e as ApiError).message); }
  }

  async function create() {
    setErr(null);
    const body = { ...form, min_order_qty: form.min_order_qty ? Number(form.min_order_qty) : null, linked_nbfc_id: form.linked_nbfc_id || null,
      warehouses: form.org_type === "nbfc" ? [] : form.warehouses.filter((w: Row) => w.include).map(({ include: _i, ...w }: Row) => w),
      owner: { ...form.owner, email: form.owner.email || null, designation: form.owner.designation || null } };
    try {
      const r = await api<Row>("POST", "/api/v1/admin/orgs", body);
      for (const [t, file] of Object.entries(files)) {
        const fd = new FormData();
        fd.append("doc_type", t);
        fd.append("file", file);
        const res = await fetch(`/api/v1/admin/orgs/${r.id}/documents`, { method: "POST", body: fd, credentials: "same-origin",
          headers: { "X-CSRF-Token": document.cookie.match(/sx_csrf=([^;]+)/)?.[1] ?? "" } });
        if (!res.ok) toast(`${t}: ${(await res.json()).detail?.message ?? "upload failed"}`, "bad");
      }
      toast(type === "nbfc" ? "NBFC created and active. The contact has been invited." : "Company created. It's in Sign-up approvals, marked \"Added by admin\".");
      if (r.dev_invite_url) toast("Test mode: invite link → " + r.dev_invite_url);
      onDone(r.id);
    } catch (e) { setErr((e as ApiError).message); }
  }

  const steps = ["Company", "Owner", type === "nbfc" ? "Lending criteria" : "Warehouses & items", "Documents", "Review"];
  const relevantDocs = (docTypes.data ?? []).filter((d) => [type, "both"].includes(d.data.who));

  return (
    <Modal open wide title={`Add ${type === "nbfc" ? "NBFC" : type}`} onClose={onClose}>
      <div className="wizard">
      <ol className="stepper" aria-label="Steps">
        {steps.map((s, i) => (
          <li key={s} className={i === step ? "on" : i < step ? "done" : ""} aria-current={i === step ? "step" : undefined}>
            <span className="sn">{i < step ? <Check size={13} /> : i + 1}</span>{s}
          </li>
        ))}
      </ol>
      <div style={{ minWidth: 0 }}>
      <h3 style={{ marginTop: 0 }}>{steps[step]}</h3>
      {step === 0 && (
        <div className="grid2">
          <Field label="GSTIN"><input className="ainput" value={form.gstin} onChange={(e) => set("gstin", e.target.value.toUpperCase())} placeholder="27ABCDE1234F1Z5" /></Field>
          <Field label="PAN (from GSTIN if blank)"><input className="ainput" value={form.pan} onChange={(e) => set("pan", e.target.value.toUpperCase())} /></Field>
          <div style={{ gridColumn: "1 / -1" }}><Btn onClick={lookup}>Fetch GST and PAN details</Btn>
            {look && <span className="small" style={{ marginLeft: 10 }}><Badge v={look.gst.status === "Active" ? "active" : "failed"} text={`GST ${look.gst.status}`} />{" "}
              {look.pan_matches_gstin ? <Badge v="ok" text="PAN matches" /> : <Badge v="failed" text="PAN mismatch" />}{" "}
              {look.duplicates.length ? <Badge v="failed" text={`Duplicate: ${look.duplicates.map((d: Row) => d.name).join(", ")}`} /> : null}
              {look.provider === "test" && <span className="muted"> · test data</span>}</span>}
          </div>
          <Field label="Legal name"><input className="ainput" value={form.legal_name} onChange={(e) => set("legal_name", e.target.value)} /></Field>
          <Field label="Trade name"><input className="ainput" value={form.trade_name} onChange={(e) => set("trade_name", e.target.value)} /></Field>
          <Field label="Business type"><select className="aselect" value={form.business_type} onChange={(e) => set("business_type", e.target.value)}>
            <option value="">Choose…</option>{btypes.data?.map((b) => <option key={b.id}>{b.name}</option>)}</select></Field>
          <Field label="Registered address"><input className="ainput" value={form.registered_address} onChange={(e) => set("registered_address", e.target.value)} /></Field>
          <Field label="City"><input className="ainput" value={form.city} onChange={(e) => set("city", e.target.value)} /></Field>
          <Field label="State"><input className="ainput" value={form.state} onChange={(e) => set("state", e.target.value)} /></Field>
          <Field label="PIN"><input className="ainput" inputMode="numeric" maxLength={6} value={form.pin} onChange={(e) => set("pin", e.target.value.replace(/\D/g, ""))} /></Field>
          {type === "buyer" && <Field label="Linked NBFC"><select className="aselect" value={form.linked_nbfc_id} onChange={(e) => set("linked_nbfc_id", e.target.value)}>
            <option value="">Choose later</option>{nbfcs.data?.map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}</select></Field>}
          {type === "nbfc" && <>
            <Field label="RBI registration no."><input className="ainput" value={form.rbi_reg_no} onChange={(e) => set("rbi_reg_no", e.target.value)} /></Field>
            <Field label="NBFC category"><input className="ainput" value={form.nbfc_category} onChange={(e) => set("nbfc_category", e.target.value)} /></Field>
          </>}
        </div>
      )}
      {step === 1 && (
        <div className="grid2">
          <Field label="Owner / main contact name"><input className="ainput" value={form.owner.name} onChange={(e) => setOwner("name", e.target.value)} /></Field>
          <Field label="Designation"><input className="ainput" value={form.owner.designation} onChange={(e) => setOwner("designation", e.target.value)} /></Field>
          <Field label="Mobile (sign-in, OTP and WhatsApp)"><input className="ainput" inputMode="numeric" value={form.owner.mobile} onChange={(e) => setOwner("mobile", e.target.value)} /></Field>
          <Field label={type === "nbfc" ? "Work email (sign-in)" : "Email (optional)"}><input className="ainput" type="email" value={form.owner.email} onChange={(e) => setOwner("email", e.target.value)} /></Field>
        </div>
      )}
      {step === 2 && type !== "nbfc" && (
        <>
          {form.warehouses.map((w: Row, i: number) => (
            <div key={i} className="grid3" style={{ alignItems: "end", marginBottom: 8 }}>
              <label className="row" style={{ margin: 0, justifyContent: "flex-start" }}><input type="checkbox" checked={!!w.include}
                onChange={(e) => set("warehouses", form.warehouses.map((x: Row, j: number) => j === i ? { ...x, include: e.target.checked } : x))} /> <span className="small">{w.address}</span></label>
              <Field label="Name"><input className="ainput" value={w.name} onChange={(e) => set("warehouses", form.warehouses.map((x: Row, j: number) => j === i ? { ...x, name: e.target.value } : x))} /></Field>
              <Field label="City"><input className="ainput" value={w.city} onChange={(e) => set("warehouses", form.warehouses.map((x: Row, j: number) => j === i ? { ...x, city: e.target.value } : x))} /></Field>
            </div>
          ))}
          <div className="afield"><span>{type === "stockist" ? "Items dealt in" : "Items bought"} · {form.items.length} chosen</span>
            <div className="reason-chips" role="group" aria-label="Items">
              {items.data?.map((i) => {
                const on = form.items.includes(i.id);
                return <button key={i.id} type="button" className={"chip" + (on ? " on" : "")} aria-pressed={on}
                  onClick={() => set("items", on ? form.items.filter((x: string) => x !== i.id) : [...form.items, i.id])}>{on && <Check size={12} />}{i.name}</button>;
              })}
            </div>
          </div>
          <Field label="Minimum quantity per order (MT)"><input className="ainput" inputMode="decimal" value={form.min_order_qty} onChange={(e) => set("min_order_qty", e.target.value)} /></Field>
        </>
      )}
      {step === 2 && type === "nbfc" && (
        <div className="grid2">
          {[["states", "States (comma separated)"], ["business_types", "Business types (comma separated)"]].map(([k, l]) => (
            <Field key={k} label={l}><input className="ainput" value={(form.criteria[k] || []).join(", ")}
              onChange={(e) => set("criteria", { ...form.criteria, [k]: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })} /></Field>
          ))}
          {[["min_business_age", "Minimum business age (years)"], ["min_turnover", "Minimum turnover (₹ crore)"], ["min_cibil", "Minimum CIBIL"]].map(([k, l]) => (
            <Field key={k} label={l}><input className="ainput" inputMode="numeric" value={form.criteria[k] ?? ""} onChange={(e) => set("criteria", { ...form.criteria, [k]: e.target.value ? Number(e.target.value) : undefined })} /></Field>
          ))}
          <label className="row" style={{ justifyContent: "flex-start" }}><input type="checkbox" checked={!!form.criteria.gst_filing_regular}
            onChange={(e) => set("criteria", { ...form.criteria, gst_filing_regular: e.target.checked })} /> Regular GST filing required</label>
        </div>
      )}
      {step === 3 && (
        <>
          <div style={{ display: "grid", gap: 10 }}>
            {relevantDocs.map((d) => <DropZone key={d.id} name={d.name} mandatory={!!d.data.mandatory} file={files[d.code]}
              onFile={(fl) => setFiles({ ...files, [d.code]: fl })} />)}
          </div>
        </>
      )}
      {step === 4 && (
        <>
          <KV items={[["Company", <><b>{form.legal_name}</b>{form.trade_name ? ` (${form.trade_name})` : ""}</>], ["Type", label(form.org_type)], ["GSTIN", form.gstin],
            ["Address", [form.registered_address, form.city, form.state, form.pin].filter(Boolean).join(", ")],
            ["Owner", [form.owner.name, form.owner.mobile, form.owner.email].filter(Boolean).join(" · ")],
            ...(type !== "nbfc" ? [["Warehouses", String(form.warehouses.filter((w: Row) => w.include).length)], ["Items", String(form.items.length)]] as [string, string][] : []),
            ["Documents", `${Object.keys(files).length} to upload`]]} />
        </>
      )}
      {err && <p className="error">{err}</p>}
      </div>
      </div>
      <div className="modal-actions">
        <button className="btn btn-quiet sm" onClick={step ? () => setStep(step - 1) : onClose}>{step ? "Back" : "Cancel"}</button>
        {step < 4 ? <button className="btn btn-primary sm" onClick={() => setStep(step + 1)} disabled={step === 0 && (!form.legal_name || !form.gstin)}>Next</button>
          : <Btn tone="primary" onClick={create}>Create company</Btn>}
      </div>
    </Modal>
  );
}

function BulkAdd({ onClose }: { onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [res, setRes] = useState<{ created: number; results: { row: number; ok: boolean; message: string }[] } | null>(null);
  const run = async (dry: boolean) => {
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    fd.append("dry_run", String(dry));
    const r = await fetch("/api/v1/admin/orgs/bulk", { method: "POST", body: fd, credentials: "same-origin",
      headers: { "X-CSRF-Token": document.cookie.match(/sx_csrf=([^;]+)/)?.[1] ?? "" } });
    const j = await r.json();
    if (!r.ok) return toast(j.detail?.message ?? "Upload failed", "bad");
    setRes(j);
    if (!dry) toast(`${j.created} companies created. They're waiting in Sign-up approvals.`);
  };
  return (
    <Modal open title="Bulk add companies" onClose={onClose}>
      <p className="muted small">One row per company: GSTIN, owner name, mobile.</p>
      <p><a className="btn sm btn-quiet" href="/api/v1/admin/orgs/bulk/template">Download template</a></p>
      <input type="file" accept=".xlsx" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
      {res && <ul className="feed" style={{ marginTop: 12 }}>{res.results.map((r) => <li key={r.row}><span>Row {r.row}: {r.message}</span><Badge v={r.ok ? "ok" : "failed"} text={r.ok ? "OK" : "Problem"} /></li>)}</ul>}
      <div className="modal-actions">
        <button className="btn btn-quiet sm" onClick={onClose}>Close</button>
        <Btn disabled={!file} onClick={() => run(true)}>Check only</Btn>
        <Btn tone="primary" disabled={!file} onClick={() => run(false)}>Create companies</Btn>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------- company page with its 10 tabs

const TABS: [string, string][] = [["details", "Company details"], ["warehouses", "Warehouses & team"], ["stock", "Current stock"], ["prices", "Past products & prices"],
  ["requirements", "Requirements & requests"], ["negotiations", "Negotiations"], ["deals", "Deals & orders"], ["credit", "Credit & EMIs"], ["leads", "Leads & criteria"], ["activity", "Activity"]];

export function CompanyPage() {
  const { id } = useParams();
  const { can } = useAuth();
  const [tab, setTab] = useState("details");
  const c = useLoad<Row>(`/api/v1/admin/orgs/${id}`, [id]);
  const { ask, node } = useReason();
  const nbfcs = useLoad<Row[]>("/api/v1/admin/nbfcs");
  const [nb, setNb] = useState("");
  const [revealed, setRevealed] = useState<Record<string, string>>({});
  const o = c.data;
  const tabs = TABS.filter(([k]) => (k !== "stock" && k !== "prices") || o?.type === "stockist")
    .filter(([k]) => k !== "credit" || o?.type === "buyer").filter(([k]) => k !== "leads" || o?.type === "nbfc");
  const manage = can("admin.orgs.manage");

  const reveal = async (field: string) => {
    const purpose = await ask(`Show the full ${field.toUpperCase()}`, { hint: "Restricted data. Your purpose is logged (the number itself is not).", confirm: "Show" });
    if (!purpose) return;
    const r = await act<{ value: string }>("POST", `/api/v1/admin/orgs/${id}/reveal`, { field, purpose }, "Shown and logged.");
    if (r) setRevealed({ ...revealed, [field]: r.value });
  };

  return (
    <Page title={o?.name ?? "Company"} crumbs={[["Companies", "/admin/orgs"], [o?.name ?? "Company"]]}
      head={o ? <EntHead name={o.name}
        meta={<><Badge v={o.status} /><span className="chip">{label(o.type)}</span><span className="chip">{o.code}</span><span className="chip"><MapPin size={12} />{o.city}, {o.state}</span>
          {o.gstin && <span className="chip">GSTIN {revealed.gstin ?? o.gstin}</span>}{o.status_reason && <span className="muted small">{o.status_reason}</span>}</>}
        kpis={[["Owner", o.owner?.name ?? "—"], ["Documents", `${o.documents.filter((d: Row) => d.status === "approved").length}/${o.documents.length}`],
          [o.type === "buyer" ? "NBFC" : "Items", o.type === "buyer" ? (o.linked_nbfc?.name ?? "None") : String(o.items.length)], ["Approved", o.approved_at ? day(o.approved_at) : "—"]]}
        actions={manage ? <>
        {o.status === "active" && <Btn tone="danger" onClick={async () => { const reason = await ask(`Suspend ${o.name}`, { hint: "Blocks new activity. Orders already running continue.", danger: true, confirm: "Suspend" }); if (reason && await act("POST", `/api/v1/admin/orgs/${id}/suspend`, { reason }, "Company suspended.")) void c.reload(); }}>Suspend</Btn>}
        {["suspended", "deactivated"].includes(o.status) && <Btn onClick={async () => { const reason = await ask(`Reactivate ${o.name}`); if (reason && await act("POST", `/api/v1/admin/orgs/${id}/reactivate`, { reason }, "Company reactivated.")) void c.reload(); }}>Reactivate</Btn>}
        <Btn onClick={async () => { const note = await ask("Send back to the owner to fix", { hint: "Say which details are wrong. Admins never edit company data directly.", confirm: "Send" }); if (note) await act("POST", `/api/v1/admin/orgs/${id}/send-back`, { note }, "Sent to the owner."); void c.reload(); }}>Send back to fix</Btn>
        {o.status !== "deactivated" && <Btn onClick={async () => { const reason = await ask(`Deactivate ${o.name}`, { hint: "Soft deactivation: the company and its history are kept.", danger: true, confirm: "Deactivate" }); if (reason && await act("POST", `/api/v1/admin/orgs/${id}/deactivate`, { reason })) void c.reload(); }}>Deactivate</Btn>}
      </> : undefined} /> : undefined}>
      <State loading={c.loading && !o} error={c.error}>
        {o && (
          <>
            <Tabs tabs={tabs} value={tab} onChange={setTab} />
            {tab === "details" && (
              <>
                <CompanySummary c={{ ...o, gstin: revealed.gstin ?? o.gstin, pan: revealed.pan ?? o.pan }} />
                <p className="small">{!revealed.gstin && <button className="link-btn" onClick={() => reveal("gstin")}>Show full GSTIN</button>} {!revealed.pan && <button className="link-btn" onClick={() => reveal("pan")}>Show full PAN</button>}</p>
                {o.type === "buyer" && manage && (
                  <div className="actionbar">
                    <select className="aselect" value={nb} onChange={(e) => setNb(e.target.value)} aria-label="NBFC"><option value="">Link to NBFC…</option>{nbfcs.data?.map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}</select>
                    <Btn disabled={!nb} onClick={async () => { const reason = await ask("Link buyer to NBFC"); if (reason && await act("POST", `/api/v1/admin/orgs/${id}/link-nbfc`, { nbfc_id: nb, reason })) void c.reload(); }}>Link</Btn>
                  </div>
                )}
                <h4>Documents</h4>
                <Table rows={o.documents} empty="No documents yet." cols={[
                  { key: "type", label: "Document", render: (d: Row) => label(d.type) }, { key: "status", label: "Status", render: (d: Row) => <Badge v={d.status} /> },
                  { key: "exp", label: "Expires", render: (d: Row) => day(d.expiry_date) }, { key: "v", label: "Version", num: true, render: (d: Row) => d.version },
                ]} />
                <p className="small"><Link to={`/admin/documents?org=${o.id}`}>Open in Document verification</Link></p>
                <h4>Verification history</h4>
                <History rows={o.history} />
              </>
            )}
            {tab !== "details" && <CompanyTab key={tab} id={id!} tab={tab} type={o.type} />}
          </>
        )}
      </State>
      {node}
    </Page>
  );
}

function CompanyTab({ id, tab, type }: { id: string; tab: string; type: string }) {
  const path: Record<string, string> = { warehouses: "warehouses", stock: "stock", prices: "price-history", requirements: "requirements",
    negotiations: "negotiations", deals: "deals", credit: "credit", leads: "leads", activity: "activity" };
  const d = useLoad<any>(`/api/v1/admin/orgs/${id}/${path[tab]}`, [tab]);
  return (
    <State loading={d.loading} error={d.error}>
      {d.data && tab === "warehouses" && (
        <>
          <Table rows={d.data.warehouses} empty="No warehouses yet." cols={[
            { key: "name", label: "Warehouse", render: (w: Row) => <>{w.name}<small>{w.address}</small></> }, { key: "city", label: "City", render: (w: Row) => `${w.city}, ${w.state}` },
            { key: "gstin", label: "GSTIN" }, { key: "users", label: "People", render: (w: Row) => w.users.map((u: Row) => u.name).join(", ") || "—" },
          ]} />
          <h4>Team and sign-ins</h4>
          <Table rows={d.data.team} cols={[
            { key: "name", label: "Person", render: (u: Row) => <Ent name={u.name} round to={`/admin/users/${u.id}`} /> }, { key: "roles", label: "Role", render: (u: Row) => u.roles.join(", ") },
            { key: "status", label: "Status", render: (u: Row) => <Badge v={u.status} /> },
            { key: "last", label: "Recent sign-ins", render: (u: Row) => u.sign_ins.length ? u.sign_ins.map((s: Row) => when(s.at)).join(" · ") : <span className="muted">Never</span> },
          ]} />
        </>
      )}
      {d.data && tab === "stock" && (
        <Table rows={d.data} empty="No stock lines." cols={[
          { key: "item", label: "Item" }, { key: "wh", label: "Warehouse", render: (s: Row) => <>{s.warehouse}<small>{s.city}</small></> },
          { key: "qty", label: "Quantity", num: true, render: (s: Row) => `${num(s.qty_mt, 1)} MT` }, { key: "rate", label: "Rate ₹/MT", num: true, render: (s: Row) => inr(s.rate) },
          { key: "shown", label: "Shown to buyers", render: (s: Row) => s.show_price ? <Badge v="info" text="Shown" /> : <Badge v="quiet" text="Hidden" /> },
          { key: "status", label: "Status", render: (s: Row) => <Badge v={s.status} /> }, { key: "upd", label: "Updated", num: true, render: (s: Row) => <>{when(s.updated_at)}<small>{s.updated_by}</small></> },
        ]} />
      )}
      {d.data && tab === "prices" && (
        <>
          {d.data.series.slice(0, 4).map((s: Row) => (
            <div key={s.item + s.warehouse} style={{ marginBottom: 22 }}>
              <h4>{s.item}, {s.warehouse}</h4>
              <LineChart series={[{ name: s.warehouse, points: dailyAvg(s.points) }]} height={200} />
            </div>
          ))}
          <h4>Every item ever stocked</h4>
          <Table rows={d.data.past_products} cols={[{ key: "item", label: "Item" }, { key: "last", label: "Last updated", num: true, render: (r: Row) => when(r.last_seen) }]} />
        </>
      )}
      {d.data && tab === "requirements" && (
        <Table rows={d.data} empty="No requirements or requests." cols={[
          { key: "ref", label: "Ref", render: (r: Row) => <>{r.ref}<small>{r.kind === "direct" ? "Direct request" : "Posted to all"}</small></> }, { key: "item", label: "Item" },
          { key: "qty", label: "Qty", num: true, render: (r: Row) => `${num(r.qty_mt)} MT` }, { key: "city", label: "Delivery" },
          { key: "notified", label: type === "buyer" ? "Stockists notified" : "Notified", num: true }, { key: "quotes", label: "Quotes", num: true },
          { key: "resp", label: "Response time", num: true, render: (r: Row) => r.response_minutes === null ? "—" : `${r.response_minutes} min` },
          { key: "status", label: "Status", render: (r: Row) => <Badge v={r.status} /> },
        ]} />
      )}
      {d.data && tab === "negotiations" && (
        <Table rows={d.data} empty="No negotiations." cols={[
          { key: "req", label: "Requirement", render: (q: Row) => <>{q.requirement}<small>{q.item}</small></> }, { key: "who", label: "Between", render: (q: Row) => <>{q.stockist}<small>{q.buyer}</small></> },
          { key: "act", label: "Step", render: (q: Row) => `${label(q.side)} ${q.action}` }, { key: "rate", label: "Rate", num: true, render: (q: Row) => inr(q.rate) },
          { key: "qty", label: "Qty", num: true, render: (q: Row) => q.qty_mt ? `${num(q.qty_mt)} MT` : "—" }, { key: "at", label: "When", num: true, render: (q: Row) => when(q.at) },
        ]} />
      )}
      {d.data && tab === "deals" && (
        <Table rows={d.data} empty="No deals." cols={[
          { key: "deal", label: "Deal", render: (x: Row) => <>{x.deal_no}<small>{x.item}</small></> }, { key: "value", label: "Value", num: true, render: (x: Row) => inr(x.value) },
          { key: "ap", label: "Approvals", render: (x: Row) => <>Stockist <Badge v={x.stockist_decision} /> Buyer <Badge v={x.buyer_decision} /></> },
          { key: "status", label: "Deal", render: (x: Row) => <Badge v={x.status} /> }, { key: "order", label: "Order", render: (x: Row) => x.order_no ? <>{x.order_no}<small><Badge v={x.order_status} /></small></> : "—" },
          { key: "at", label: "Agreed", num: true, render: (x: Row) => when(x.agreed_at) },
        ]} />
      )}
      {d.data && tab === "credit" && (
        <Table rows={d.data} empty="No NBFC credit yet." cols={[
          { key: "nbfc", label: "NBFC" }, { key: "status", label: "Status", render: (x: Row) => <Badge v={x.status} /> },
          { key: "limit", label: "Limit", num: true, render: (x: Row) => inr(x.limit) }, { key: "used", label: "Used", num: true, render: (x: Row) => inr(x.used) },
          { key: "avail", label: "Available", num: true, render: (x: Row) => inr(x.available) }, { key: "emi", label: "EMI status", render: (x: Row) => x.emi_status ?? "—" },
        ]} />
      )}
      {d.data && tab === "leads" && (
        <>
          <h4 style={{ marginTop: 0 }}>Lending criteria</h4>
          <pre className="small" style={{ whiteSpace: "pre-wrap", background: "var(--slate)", padding: 12, borderRadius: 10, border: "1px solid var(--edge)" }}>{JSON.stringify(d.data.criteria, null, 2)}</pre>
          <h4>Matching buyers</h4>
          <Table rows={d.data.matches} empty="No verified buyers match these criteria yet." cols={[{ key: "name", label: "Buyer" }, { key: "city", label: "City", render: (b: Row) => `${b.city}, ${b.state}` }, { key: "why", label: "Why it matches" }]} />
        </>
      )}
      {d.data && tab === "activity" && (
        <Table rows={d.data} empty="No activity yet." cols={[
          { key: "at", label: "When", render: (e: Row) => when(e.at) }, { key: "who", label: "Who" }, { key: "action", label: "Action", render: (e: Row) => label(e.action) },
          { key: "outcome", label: "Outcome", render: (e: Row) => <Badge v={e.outcome} /> }, { key: "reason", label: "Reason", render: (e: Row) => e.reason ?? "—" },
        ]} />
      )}
    </State>
  );
}

function dailyAvg(points: { at: string; rate: number }[]) {
  const m: Record<string, number[]> = {};
  points.forEach((p) => (m[p.at.slice(0, 10)] ||= []).push(p.rate));
  return Object.entries(m).sort().map(([date, v]) => ({ date, avg: v.reduce((a, b) => a + b, 0) / v.length }));
}

export { Spark };
