import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";

import { Appearance } from "../../components/Appearance";
import { METHOD_TEXT, slug, toMt, type SpecField, type Weight } from "../../lib/itemSpec";
import { useAuth } from "../../lib/auth";
import { act, Badge, Btn, Field, label, Modal, Page, State, Table, Tabs, useLoad, when } from "../kit";

type Row = Record<string, any>;

// ================================================================ settings (versioned, reason required)

const TARGET_KEYS = new Set(["target_signup_hours", "target_document_hours", "target_product_hours", "target_quote_hours",
  "target_escalation_hours", "target_nbfc_hold_hours", "target_access_hours", "approver_escalate_hours", "dispute_decision_hours_admin"]);

/** Settings: Appearance is personal and open to everyone; platform rules need admin.settings.view. */
export function Settings() {
  const { can } = useAuth();
  const platform = can("admin.settings.view");
  const [tab, setTab] = useState<"appearance" | "platform" | "targets">(() => {
    const t = new URLSearchParams(window.location.search).get("tab");
    return t === "platform" || t === "targets" ? t : "appearance";
  });
  const loc = useLocation();
  useEffect(() => {
    const t = new URLSearchParams(loc.search).get("tab");
    if (t === "appearance" || (platform && (t === "platform" || t === "targets"))) setTab(t);
  }, [loc.search, platform]);
  const s = useLoad<Row[]>(platform ? "/api/v1/admin/settings" : null);
  const [edit, setEdit] = useState<Row | null>(null);
  const [hist, setHist] = useState<Row | null>(null);
  const histData = useLoad<Row[]>(hist ? `/api/v1/admin/settings/${hist.key}/history` : null, [hist]);
  const show = (r: Row) => {
    if (r.value === null || r.value === undefined) return <span className="muted">Not set (no deadline)</span>;
    if (r.kind === "bool") return r.value ? "On" : "Off";
    if (r.kind === "day_list") return r.value.join(", ") + " days before";
    return `${r.value}${r.unit && r.kind !== "time" ? " " + r.unit : ""}`;
  };
  return (
    <Page title="Settings">
      <Tabs value={tab} onChange={setTab} tabs={[["appearance", "Appearance"], ...(platform ? [["platform", "Platform rules"], ["targets", "Work queue targets"]] as ["platform" | "targets", string][] : [])]} />
      {tab === "appearance" && <div className="card" style={{ padding: 18, maxWidth: 880 }}><Appearance /></div>}
      {tab !== "appearance" && platform && <State loading={s.loading && !s.data} error={s.error}>
        <Table rows={(s.data ?? []).filter((r) => (tab === "targets") === TARGET_KEYS.has(r.key))} cols={[
          { key: "label", label: "Setting", render: (r) => <>{r.label}<small>{r.help}</small></> },
          { key: "value", label: "Current value", render: show },
          { key: "ver", label: "Last change", render: (r) => r.version ? <>{r.changed_by} · v{r.version}<small>{when(r.changed_at)} · {r.reason}</small></> : <span className="muted">Default</span> },
          { key: "a", label: "", render: (r) => (
            <span style={{ display: "flex", gap: 6, justifyContent: "flex-end" }}>
              {r.version > 0 && <Btn onClick={() => setHist(r)}>History</Btn>}
              {can("admin.settings.manage") && <Btn onClick={() => setEdit(r)}>Change</Btn>}
            </span>) },
        ]} />
      </State>}
      {edit && <SettingModal s={edit} onClose={() => setEdit(null)} onDone={() => { setEdit(null); void s.reload(); }} />}
      <Modal open={!!hist} title={hist ? `${hist.label}: history` : ""} onClose={() => setHist(null)}>
        <Table rows={histData.data ?? []} cols={[{ key: "version", label: "Version" }, { key: "value", label: "Value", render: (h) => h.value === null ? "Not set" : JSON.stringify(h.value) },
          { key: "by", label: "By" }, { key: "reason", label: "Why" }, { key: "at", label: "When", render: (h) => when(h.at) }]} />
      </Modal>
    </Page>
  );
}

function SettingModal({ s, onClose, onDone }: { s: Row; onClose: () => void; onDone: () => void }) {
  const [v, setV] = useState<any>(s.kind === "day_list" ? (s.value || []).join(", ") : s.value ?? "");
  const [reason, setReason] = useState("");
  const value = () => {
    if (s.kind === "bool") return !!v;
    if (s.kind === "day_list") return String(v).split(",").map((x) => Number(x.trim())).filter((x) => !isNaN(x) && x > 0);
    if (s.kind === "optional_number") return v === "" ? null : Number(v);
    if (s.kind === "time") return v;
    return Number(v);
  };
  return (
    <Modal open title={s.label} onClose={onClose}>
      <p className="muted">{s.help}</p>
      {s.kind === "bool" ? (
        <label className="row" style={{ justifyContent: "flex-start" }}><input type="checkbox" checked={!!v} onChange={(e) => setV(e.target.checked)} /> On</label>
      ) : (
        <Field label={`Value${s.unit ? ` (${s.unit})` : ""}`} hint={s.min !== null ? `Allowed: ${s.min}–${s.max}${s.kind === "optional_number" ? ", or blank for no deadline" : ""}` : undefined}>
          <input className="ainput" type={s.kind === "time" ? "time" : "text"} inputMode={s.kind.includes("number") ? "numeric" : undefined} value={v} onChange={(e) => setV(e.target.value)} />
        </Field>
      )}
      <Field label="Reason"><input className="ainput" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      <div className="modal-actions">
        <button className="btn btn-quiet sm" onClick={onClose}>Cancel</button>
        <Btn tone="primary" disabled={reason.trim().length < 3} onClick={async () => { if (await act("PUT", `/api/v1/admin/settings/${s.key}`, { value: value(), reason }, "Setting saved. It applies from now on.")) onDone(); }}>Save new version</Btn>
      </div>
    </Modal>
  );
}

// ================================================================ masters (versioned)

type Kind = { kind: string; label: string; fields: { key: string; label: string; type: string }[] };

export function Masters() {
  const { can } = useAuth();
  const kinds = useLoad<Kind[]>("/api/v1/admin/masters/kinds");
  const [kind, setKind] = useState("item");
  const list = useLoad<Row[]>(`/api/v1/admin/masters?kind=${kind}`, [kind]);
  const [edit, setEdit] = useState<Row | null>(null);
  const [vers, setVers] = useState<Row | null>(null);
  const versions = useLoad<Row[]>(vers ? `/api/v1/admin/masters/${vers.id}/versions` : null, [vers]);
  const k = kinds.data?.find((x) => x.kind === kind);
  return (
    <Page title="Masters"
      actions={can("admin.masters.manage") && <Btn tone="primary" onClick={() => setEdit({ name: "", data: {}, status: "active" })}>Add entry</Btn>}>
      {kinds.data && <Tabs tabs={kinds.data.map((x) => [x.kind, x.label] as [string, string])} value={kind} onChange={setKind} />}
      <State loading={list.loading} error={list.error}>
        <Table rows={list.data ?? []} cols={[
          { key: "name", label: "Name", render: (r) => <>{r.name}<small>{r.code}</small></> },
          ...(k?.fields ?? []).map((f) => ({ key: f.key, label: f.label, render: (r: Row) => {
            const v = r.data?.[f.key];
            return Array.isArray(v) ? v.join(", ") : typeof v === "boolean" ? (v ? "Yes" : "No") : v ?? "—";
          } })),
          { key: "status", label: "Status", render: (r) => <Badge v={r.status === "active" ? "active" : "deactivated"} text={label(r.status)} /> },
          { key: "v", label: "Version", num: true, render: (r) => <button className="link-btn" onClick={() => setVers(r)}>v{r.version}</button> },
          ...(can("admin.masters.manage") ? [{ key: "a", label: "", render: (r: Row) => <Btn onClick={() => setEdit(r)}>Edit</Btn> }] : []),
        ]} />
      </State>
      {edit && k && <MasterModal kind={k} rec={edit} onClose={() => setEdit(null)} onDone={() => { setEdit(null); void list.reload(); }} />}
      <Modal open={!!vers} title={vers ? `${vers.name}: versions` : ""} onClose={() => setVers(null)}>
        <Table rows={versions.data ?? []} cols={[{ key: "version", label: "v" }, { key: "name", label: "Name" }, { key: "status", label: "Status" },
          { key: "by", label: "By", render: (v) => v.by ?? "Seed" }, { key: "reason", label: "Why" }, { key: "at", label: "When", render: (v) => when(v.at) }]} />
      </Modal>
    </Page>
  );
}

function MasterModal({ kind, rec, onClose, onDone }: { kind: Kind; rec: Row; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState(rec.name);
  const [data, setData] = useState<Row>(rec.data ?? {});
  const [status, setStatus] = useState(rec.status ?? "active");
  const [reason, setReason] = useState("");
  const refs: Record<string, Row[] | null> = {
    category: useLoad<Row[]>("/api/v1/admin/masters?kind=category&include_inactive=false").data,
    form: useLoad<Row[]>("/api/v1/admin/masters?kind=form&include_inactive=false").data,
    unit: useLoad<Row[]>("/api/v1/admin/masters?kind=unit&include_inactive=false").data,
  };
  return (
    <Modal open wide={kind.kind === "item"} title={rec.id ? `Edit ${rec.name}` : `Add to ${kind.label.toLowerCase()}`} onClose={onClose}>
      <Field label="Name"><input className="ainput" value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <div className="grid2" style={{ marginTop: 12 }}>
        {kind.fields.map((f) => {
          const v = data[f.key];
          if (f.type === "bool") return <label key={f.key} className="row" style={{ justifyContent: "flex-start" }}><input type="checkbox" checked={!!v} onChange={(e) => setData({ ...data, [f.key]: e.target.checked })} /> {f.label}</label>;
          if (f.type.startsWith("choice:")) return <Field key={f.key} label={f.label}><select className="aselect" value={v ?? ""} onChange={(e) => setData({ ...data, [f.key]: e.target.value })}><option value="">Choose…</option>{f.type.slice(7).split(",").map((o) => <option key={o} value={o}>{label(o)}</option>)}</select></Field>;
          if (f.type.startsWith("master:")) return <Field key={f.key} label={f.label}><select className="aselect" value={v ?? ""} onChange={(e) => setData({ ...data, [f.key]: e.target.value })}><option value="">Choose…</option>{(refs[f.type.slice(7)] ?? []).map((o) => <option key={o.id} value={f.type === "master:category" ? o.code : o.name}>{o.name}</option>)}</select></Field>;
          if (f.type === "list") return <Field key={f.key} label={f.label} hint="Comma separated"><input className="ainput" value={(v ?? []).join(", ")} onChange={(e) => setData({ ...data, [f.key]: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) })} /></Field>;
          return <Field key={f.key} label={f.label}><input className="ainput" value={v ?? ""} onChange={(e) => setData({ ...data, [f.key]: e.target.value })} /></Field>;
        })}
        {rec.id && <Field label="Status"><select className="aselect" value={status} onChange={(e) => setStatus(e.target.value)}><option value="active">Active</option><option value="inactive">Inactive</option></select></Field>}
      </div>
      {kind.kind === "item" && <ItemSpecEditor data={data} setData={setData} isNew={!rec.id} />}
      <Field label="Reason"><input className="ainput" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      <div className="modal-actions">
        <button className="btn btn-quiet sm" onClick={onClose}>Cancel</button>
        <Btn tone="primary" disabled={!name || reason.trim().length < 3} onClick={async () => {
          const r = rec.id ? await act("PUT", `/api/v1/admin/masters/${rec.id}`, { name, data, status, reason }, "Saved as a new version.")
            : await act("POST", "/api/v1/admin/masters", { kind: kind.kind, name, data, reason }, "Added.");
          if (r) onDone();
        }}>Save</Btn>
      </div>
    </Modal>
  );
}

/** Specification template, grades and weight rule of an item, with a live preview of the enquiry line. */
function ItemSpecEditor({ data, setData, isNew }: { data: Row; setData: (d: Row) => void; isNew: boolean }) {
  const [pv, setPv] = useState<Record<string, string>>({});
  const [qty, setQty] = useState("10");
  const [unit, setUnit] = useState("PCS");
  if (isNew && !data.spec) {
    return <p className="muted small" style={{ marginTop: 12 }}>The specification template, grades and weight start from the category's defaults when you save. Edit them afterwards.</p>;
  }
  const spec: SpecField[] = data.spec ?? [];
  const w: Weight = data.weight ?? { method: "none" };
  const setSpec = (v: SpecField[]) => setData({ ...data, spec: v });
  const setField = (i: number, patch: Partial<SpecField>) => setSpec(spec.map((f, j) => (j === i ? { ...f, ...patch } : f)));
  const [t, why] = toMt({ spec, grades: data.grades ?? [], weight: w }, Number(qty), unit, pv);
  return (
    <div className="item-spec">
      <h3 className="section-title">Specification fields <small>what buyers fill on an enquiry line, in order; quantity is always last</small></h3>
      <div className="atable-wrap"><table className="atable compact">
        <thead><tr><th>Field</th><th>Unit</th><th>Type</th><th>Options / range</th><th>Required</th><th /></tr></thead>
        <tbody>
          {spec.map((f, i) => (
            <tr key={i}>
              <td><input className="ainput" value={f.label} aria-label="Field name" onChange={(e) => setField(i, { label: e.target.value, ...(f.key?.startsWith("x_") || !f.key ? { key: "x_" + slug(e.target.value) } : {}) })} /></td>
              <td><input className="ainput" style={{ width: 70 }} value={f.unit ?? ""} aria-label="Unit" onChange={(e) => setField(i, { unit: e.target.value || null })} /></td>
              <td><select className="aselect" value={f.type} aria-label="Type" onChange={(e) => setField(i, { type: e.target.value as SpecField["type"] })}>
                <option value="number">Number</option><option value="choice">Choice</option><option value="text">Text</option></select></td>
              <td>{f.type === "choice"
                ? <input className="ainput" value={(f.options ?? []).join(", ")} placeholder="12, 6" aria-label="Options" onChange={(e) => setField(i, { options: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) })} />
                : f.type === "number" ? <span style={{ display: "flex", gap: 6 }}>
                  <input className="ainput" style={{ width: 80 }} type="number" placeholder="min" value={f.min ?? ""} aria-label="Minimum" onChange={(e) => setField(i, { min: e.target.value === "" ? null : Number(e.target.value) })} />
                  <input className="ainput" style={{ width: 80 }} type="number" placeholder="max" value={f.max ?? ""} aria-label="Maximum" onChange={(e) => setField(i, { max: e.target.value === "" ? null : Number(e.target.value) })} /></span>
                : <span className="muted">—</span>}</td>
              <td><select className="aselect" value={f.required} aria-label="Required" onChange={(e) => setField(i, { required: e.target.value as SpecField["required"] })}>
                <option value="always">Always</option><option value="pcs">Only for pieces</option><option value="optional">Optional</option></select></td>
              <td><Btn size="xs" tone="ghost" onClick={() => setSpec(spec.filter((_, j) => j !== i))}>Remove</Btn></td>
            </tr>
          ))}
          <tr className="qty-row"><td><b>Quantity</b></td><td>MT / kg / pcs</td><td>Number</td><td>Tonnes shown beside it</td><td>Always</td><td /></tr>
        </tbody>
      </table></div>
      <p><Btn size="xs" onClick={() => setSpec([...spec, { key: "x_field_" + (spec.length + 1), label: "", type: "number", unit: null, required: "optional" }])}>Add field</Btn></p>
      <div className="grid3">
        <Field label="Grades buyers can ask for" hint="Comma separated"><input className="ainput" value={(data.grades ?? []).join(", ")}
          onChange={(e) => setData({ ...data, grades: e.target.value.split(",").map((x) => x.trim()).filter(Boolean) })} /></Field>
        <Field label="Weight rule"><select className="aselect" value={w.method} onChange={(e) => setData({ ...data, weight: { ...w, method: e.target.value } })}>
          {Object.entries(METHOD_TEXT).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
        {w.method === "per_m" && <Field label="Weight (kg per metre)" hint="IS 808 / IS 1786 value; verify before go-live"><input className="ainput" type="number" step="0.001" value={w.kg_per_m ?? ""}
          onChange={(e) => setData({ ...data, weight: { ...w, kg_per_m: Number(e.target.value) || undefined } })} /></Field>}
        {w.method === "per_m" && <Field label="Mill length (m)" hint="Used when the buyer leaves length empty"><input className="ainput" type="number" value={w.mill_length_m ?? ""}
          onChange={(e) => setData({ ...data, weight: { ...w, mill_length_m: Number(e.target.value) || undefined } })} /></Field>}
        {w.method === "plate" && <Field label="Thickness (mm)"><input className="ainput" type="number" value={w.thickness_mm ?? ""}
          onChange={(e) => setData({ ...data, weight: { ...w, thickness_mm: Number(e.target.value) || undefined } })} /></Field>}
      </div>
      <div className="spec-preview">
        <b>Preview of the enquiry line</b>
        <div className="spec-preview-row">
          {spec.map((f, i) => (
            <label key={i} className="afield"><span>{f.label || "…"}{f.unit ? ` (${f.unit})` : ""}{f.required === "always" ? " *" : f.required === "pcs" ? " (pcs)" : ""}</span>
              {f.type === "choice" ? <select className="aselect" value={pv[f.key] ?? ""} onChange={(e) => setPv({ ...pv, [f.key]: e.target.value })}><option value="" />{(f.options ?? []).map((o) => <option key={o}>{o}</option>)}</select>
                : <input className="ainput" value={pv[f.key] ?? ""} onChange={(e) => setPv({ ...pv, [f.key]: e.target.value })} />}</label>
          ))}
          <label className="afield qty"><span>Quantity</span><input className="ainput" value={qty} onChange={(e) => setQty(e.target.value)} /></label>
          <label className="afield"><span>Unit</span><select className="aselect" value={unit} onChange={(e) => setUnit(e.target.value)}><option>MT</option><option>KG</option><option value="PCS">Pcs</option></select></label>
          <span className="spec-ton">{t !== null ? `= ${t} MT` : <span className="badge warn">{why ?? "Weight pending"}</span>}</span>
        </div>
      </div>
    </div>
  );
}
