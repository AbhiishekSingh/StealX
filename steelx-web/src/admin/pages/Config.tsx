import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";

import { Appearance } from "../../components/Appearance";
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
    <Modal open title={rec.id ? `Edit ${rec.name}` : `Add to ${kind.label.toLowerCase()}`} onClose={onClose}>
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
