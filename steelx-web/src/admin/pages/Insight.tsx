import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { useAuth } from "../../lib/auth";
import { Badge, Btn, Exports, inr, label, num, Page, qs, State, Table, Tabs, toast, useLoad, when, Ent } from "../kit";

type Row = Record<string, any>;

function cell(v: unknown, col: string) {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return col.includes("₹") ? inr(v) : num(v, 1);
  if (typeof v === "string" && /^\d{4}-\d\d-\d\dT/.test(v)) return when(v);
  return String(v);
}

export function Reports() {
  const list = useLoad<Row[]>("/api/v1/admin/reports");
  const [key, setKey] = useState<string | null>(null);
  const today = new Date().toISOString().slice(0, 10);
  const [frm, setFrm] = useState(new Date(Date.now() - 90 * 864e5).toISOString().slice(0, 10));
  const [to, setTo] = useState(today);
  const [group, setGroup] = useState("month");
  const params = qs({ frm, to, group });
  const r = useLoad<Row>(key ? `/api/v1/admin/reports/${key}${params}` : null, [key, params]);
  useEffect(() => {
    if (!key && list.data?.length) setKey(list.data[0].key);
  }, [key, list.data]);
  return (
    <Page title="Reports">
      <State loading={list.loading && !list.data} error={list.error}>
        <Tabs tabs={(list.data ?? []).map((x) => [x.key, x.name] as [string, string])} value={key ?? ""} onChange={setKey} />
        <div className="filters">
          <input className="ainput" type="date" value={frm} onChange={(e) => setFrm(e.target.value)} aria-label="From" />
          <input className="ainput" type="date" value={to} max={today} onChange={(e) => setTo(e.target.value)} aria-label="To" />
          <select className="aselect" value={group} onChange={(e) => setGroup(e.target.value)} aria-label="Group by"><option value="day">By day</option><option value="week">By week</option><option value="month">By month</option></select>
          {key && <Exports path={`/api/v1/admin/reports/${key}${params}`} />}
        </div>
        <State loading={r.loading && !r.data} error={r.error}>
          {r.data && (
            <>
              {!!Object.keys(r.data.summary ?? {}).length && <div className="figures" style={{ marginBottom: 14 }}>{Object.entries(r.data.summary).map(([kk, v]) => <div key={kk}><b>{v === null ? "—" : kk.includes("₹") ? inr(v as number) : num(v as number, 1)}</b><span>{kk.replace(" ₹", "")}</span></div>)}</div>}
              <Table rows={r.data.rows} empty="No data in this period." cols={r.data.columns.map((c: string, i: number) => ({ key: String(i), label: c, num: i > 0 && typeof r.data!.rows[0]?.[i] === "number", render: (row: unknown[]) => cell(row[i], c) }))} />
              {r.data.breakdowns && Object.entries(r.data.breakdowns).map(([name, rows]) => (
                <div key={name}>
                  <h3>{name}</h3>
                  <Table rows={rows as [string, number][]} cols={[{ key: "k", label: name.replace("By ", ""), render: (x: any) => label(x[0]) }, { key: "v", label: "Trade value", num: true, render: (x: any) => inr(x[1]) }]} />
                </div>
              ))}
            </>
          )}
        </State>
      </State>
    </Page>
  );
}

export function Audit() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "trail";
  const { can } = useAuth();
  const [f, setF] = useState({ action: "", outcome: "", q: "", frm: "", to: "", page: 1 });
  const t = useLoad<{ rows: Row[]; total: number; own_only: boolean }>(tab === "trail" ? `/api/v1/admin/audit${qs(f)}` : null, [tab, JSON.stringify(f)]);
  const alerts = useLoad<Row[]>(tab === "alerts" ? "/api/v1/admin/audit/alerts" : null, [tab]);
  const exportsLog = useLoad<Row[]>(tab === "exports" ? "/api/v1/admin/audit/exports" : null, [tab]);
  const [open, setOpen] = useState<Row | null>(null);
  const own = t.data?.own_only;
  return (
    <Page title="Audit & security">
      <Tabs tabs={[["trail", "Audit trail"], ...(own ? [] : [["alerts", "Security alerts"]] as [string, string][]), ["exports", "Export log"]]} value={tab} onChange={(v) => setParams({ tab: v })} />
      {tab === "trail" && (
        <>
          <div className="filters">
            <input className="ainput" placeholder="Search action or reason" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value, page: 1 })} aria-label="Search" />
            <select className="aselect" value={f.action} onChange={(e) => setF({ ...f, action: e.target.value, page: 1 })} aria-label="Action">
              <option value="">All actions</option>{["auth", "access", "signup", "document", "org", "user", "deal", "dispute", "commission", "settings", "master", "support", "privacy", "export", "notifications", "job"].map((a) => <option key={a} value={a}>{label(a)}</option>)}
            </select>
            <select className="aselect" value={f.outcome} onChange={(e) => setF({ ...f, outcome: e.target.value, page: 1 })} aria-label="Outcome"><option value="">Any outcome</option><option value="success">Success</option><option value="denied">Denied</option><option value="failed">Failed</option></select>
            <input className="ainput" type="date" value={f.frm} onChange={(e) => setF({ ...f, frm: e.target.value })} aria-label="From" />
            <input className="ainput" type="date" value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })} aria-label="To" />
            <Exports path={`/api/v1/admin/audit${qs({ ...f, page: undefined })}`} />
            {can("admin.audit.manage") && <Btn onClick={async () => { const r = await fetch("/api/v1/admin/audit/verify", { credentials: "same-origin" }).then((x) => x.json()); toast(r.ok ? `Chain verified: ${r.events} events, no tampering.` : `Chain broken at event #${r.first_bad_seq}`, r.ok ? "ok" : "bad"); }}>Verify chain</Btn>}
          </div>
          <State loading={t.loading && !t.data} error={t.error}>
            <Table rows={t.data?.rows ?? []} onRow={setOpen} cols={[
              { key: "seq", label: "#", num: true }, { key: "at", label: "When", render: (e) => when(e.at) }, { key: "who", label: "Who", render: (e) => e.who ? <Ent name={e.who} round sub={e.company} /> : <span className="muted">System</span> },
              { key: "action", label: "Action" }, { key: "record", label: "Record", render: (e) => <small>{e.record || "—"}</small> },
              { key: "outcome", label: "Outcome", render: (e) => <Badge v={e.outcome} /> }, { key: "reason", label: "Reason", render: (e) => e.reason ?? "—" },
            ]} />
            {t.data && <div className="row"><span className="muted small">{t.data.total} events</span><span>
              <button className="link-btn" disabled={f.page <= 1} onClick={() => setF({ ...f, page: f.page - 1 })}>Newer</button>{" "}
              <button className="link-btn" disabled={f.page * 100 >= t.data.total} onClick={() => setF({ ...f, page: f.page + 1 })}>Older</button></span></div>}
          </State>
          {open && <div className="scrim center-scrim" onMouseDown={(e) => e.target === e.currentTarget && setOpen(null)}><div className="modal wide"><h2>Event #{open.seq}</h2>
            <pre className="small" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(open, null, 2)}</pre>
            <div className="modal-actions"><button className="btn btn-quiet sm" onClick={() => setOpen(null)}>Close</button></div></div></div>}
        </>
      )}
      {tab === "alerts" && (
        <State loading={alerts.loading && !alerts.data} error={alerts.error}>
          <Table rows={alerts.data ?? []} empty="No security alerts in the last 7 days." cols={[
            { key: "kind", label: "Alert", render: (a) => <>{a.severity === "high" ? <Badge v="failed" text={a.kind} /> : <Badge v="pending" text={a.kind} />}</> },
            { key: "text", label: "What happened" }, { key: "at", label: "When", num: true, render: (a) => a.at ? when(a.at) : "Last 7 days" },
          ]} />
        </State>
      )}
      {tab === "exports" && (
        <State loading={exportsLog.loading && !exportsLog.data} error={exportsLog.error}>
          <Table rows={exportsLog.data ?? []} empty="Nothing has been exported yet." cols={[{ key: "at", label: "When", render: (e) => when(e.at) }, { key: "who", label: "Who" },
            { key: "what", label: "What" }, { key: "format", label: "Format", render: (e) => (e.format ?? "").toUpperCase() }, { key: "rows", label: "Rows", num: true }]} />
        </State>
      )}
    </Page>
  );
}
