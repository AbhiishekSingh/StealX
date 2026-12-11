import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { useAuth } from "../../lib/auth";
import {
  act, Badge, Btn, Check, day, Drawer, hours, KV, label, Page, qs, State, Table, Tabs, useLoad, useReason, when, Ent } from "../kit";

type Company = Record<string, any>;
type Checks = Record<string, { ok: boolean; detail?: string; matches?: { name: string; status: string }[] }>;

const CHECK_LABELS: [string, string][] = [
  ["gst_active", "GST active on the GST portal"], ["pan_matches_gstin", "PAN matches the GSTIN"],
  ["name_matches_gst", "Entered name matches the GST name"], ["duplicate_gstin", "No other company with this GSTIN"],
  ["duplicate_pan", "No other company with this PAN"], ["duplicate_phone", "Owner's mobile not used elsewhere"],
  ["mandatory_documents", "Mandatory documents approved"],
];

export function useReasons(list: string) {
  const r = useLoad<{ name: string; data: { list: string }; status: string }[]>("/api/v1/admin/masters?kind=reason&include_inactive=false");
  return (r.data ?? []).filter((x) => x.data.list === list).map((x) => x.name);
}

export function CompanySummary({ c }: { c: Company }) {
  return (
    <>
      <KV items={[
        ["Legal name", c.legal_name], ["Trade name", c.name], ["Type", label(c.type)], ["Business type", c.business_type],
        ["GSTIN", c.gstin], ["PAN", c.pan], ["Registered address", c.registered_address], ["City / PIN", `${c.city ?? "—"} ${c.pin ?? ""}`],
        ["State", c.state], ["Source", c.source === "admin" ? "Added by admin" : c.source === "bulk" ? "Bulk add" : "Self sign-up"],
        ["Owner", c.owner ? `${c.owner.name} · ${c.owner.phone ?? c.owner.email ?? ""}` : "—"],
        ["Linked NBFC", c.linked_nbfc?.name], ["Minimum order", c.min_order_qty ? `${c.min_order_qty} MT` : "—"],
        ...(c.type === "nbfc" ? [["RBI registration", c.rbi_reg_no], ["NBFC category", c.nbfc_category]] as [string, string][] : []),
      ]} />
      {!!c.items?.length && <p className="small"><span className="muted">Items dealt in:</span> {c.items.map((i: any) => i.name).join(", ")}</p>}
      {c.gst_data && (
        <>
          <h4>GST details {c.gst_data.source === "test" && <span className="badge warn">Test data</span>}</h4>
          <KV items={[["GST status", <Badge v={c.gst_data.status === "Active" ? "active" : "failed"} text={c.gst_data.status} />],
            ["GST legal name", c.gst_data.legal_name], ["Registered on", c.gst_data.registration_date], ["Constitution", c.gst_data.constitution],
            ["Principal place", c.gst_data.principal_place], ["Additional places", (c.gst_data.additional_places || []).join("; ")]]} />
        </>
      )}
      {c.pan_data && (
        <>
          <h4>PAN details</h4>
          <KV items={[["PAN type", c.pan_data.type], ["Name", c.pan_data.name],
            ["People", (c.pan_data.people || []).map((p: any) => `${p.name} (${p.role})`).join(", ") || "—"]]} />
        </>
      )}
    </>
  );
}

export function History({ rows }: { rows: { action: string; reason?: string; note?: string; by?: string; at: string }[] }) {
  if (!rows?.length) return <p className="muted">No history yet.</p>;
  return (
    <ul className="feed">
      {rows.map((h, i) => (
        <li key={i}><span><Badge v={h.action === "approved" ? "approved" : h.action === "rejected" ? "rejected" : h.action === "submitted" ? "new" : "pending"} text={label(h.action)} /> {h.reason || h.note || ""}{h.by ? ` — ${h.by}` : ""}</span><small>{when(h.at)}</small></li>
      ))}
    </ul>
  );
}

// ================================================================ sign-up approvals

export function Signups() {
  const { can } = useAuth();
  const [state, setState] = useState("waiting");
  const [src, setSrc] = useState("");
  const list = useLoad<Company[]>(`/api/v1/admin/signups${qs({ state, source: src })}`, [state, src]);
  const [open, setOpen] = useState<string | null>(null);
  const detail = useLoad<Company & { checks: Checks }>(open ? `/api/v1/admin/signups/${open}` : null, [open]);
  const { ask, node } = useReason();
  const rejectReasons = useReasons("signup_rejection");
  const manage = can("admin.signups.manage");

  const after = () => { void list.reload(); void detail.reload(); };
  const c = detail.data;
  const failing = c ? CHECK_LABELS.filter(([k]) => !c.checks[k]?.ok).map(([k]) => k) : [];
  const blocking = failing.filter((k) => k !== "name_matches_gst");

  return (
    <Page title="Sign-up approvals">
      <div className="filters">
        <Tabs tabs={[["waiting", "Waiting"], ["approved", "Approved"], ["rejected", "Rejected"], ["all", "All"]]} value={state} onChange={setState} />
        <select className="aselect" value={src} onChange={(e) => setSrc(e.target.value)} aria-label="Source">
          <option value="">Any source</option><option value="self">Self sign-up</option><option value="admin">Added by admin</option><option value="bulk">Bulk add</option>
        </select>
      </div>
      <State loading={list.loading} error={list.error}>
        <Table rows={list.data ?? []} onRow={(r) => setOpen(r.id)} empty="No sign-ups waiting. New ones appear here as companies register."
          cols={[
            { key: "name", label: "Company", render: (r) => <Ent name={r.name} sub={`${r.code}${r.source === "admin" ? " · Added by admin" : r.source === "bulk" ? " · Bulk add" : ""}`} /> },
            { key: "type", label: "Type", render: (r) => label(r.type) },
            { key: "city", label: "City", render: (r) => `${r.city ?? "—"}, ${r.state ?? ""}` },
            { key: "status", label: "Status", render: (r) => <Badge v={r.status} /> },
            { key: "last", label: "Last step", render: (r) => r.last_action === "more_info" ? <span>Asked for more<small>{r.last_note}</small></span> : label(r.last_action) },
            { key: "checks", label: "Checks", render: (r) => r.failing_checks.length ? <Badge v="failed" text={`${r.failing_checks.length} failing`} /> : <Badge v="ok" text="All pass" /> },
            { key: "age", label: "Waiting", num: true, render: (r) => hours(r.age_hours) },
          ]} />
      </State>

      <Drawer open={!!open} title={c?.name ?? "Sign-up"} sub={c ? <><Badge v={c.status} /> {c.code} · submitted {day(c.submitted_at)}</> : null} onClose={() => setOpen(null)} wide>
        <State loading={detail.loading && !c} error={detail.error}>
          {c && (
            <>
              <h4 style={{ marginTop: 0 }}>Automatic checks</h4>
              <div className="checks">
                {CHECK_LABELS.map(([k, t]) => {
                  const ck = c.checks[k];
                  return <Check key={k} ok={!!ck?.ok} title={t}
                    detail={ck?.matches?.length ? ck.matches.map((m) => `${m.name} (${label(m.status)})`).join(", ") : ck?.detail} />;
                })}
              </div>
              {manage && c.status === "pending_verification" && (
                <div className="actionbar">
                  <Btn tone="primary" disabled={blocking.length > 0} title={blocking.length ? "Fix the failing checks first" : undefined}
                    onClick={async () => { if (await act("POST", `/api/v1/admin/signups/${c.id}/approve`, {}, "Approved. The company has been told.")) after(); }}>
                    Approve
                  </Btn>
                  <Btn onClick={async () => {
                    const note = await ask("Ask for more", { hint: "Say exactly which document or correction you need. The company is told by SMS and WhatsApp.", confirm: "Send request" });
                    if (note && await act("POST", `/api/v1/admin/signups/${c.id}/more-info`, { note }, "Request sent.")) after();
                  }}>Ask for more</Btn>
                  <Btn tone="danger" onClick={async () => {
                    const reason = await ask("Reject sign-up", { options: rejectReasons, confirm: "Reject", danger: true });
                    if (reason && await act("POST", `/api/v1/admin/signups/${c.id}/reject`, { reason }, "Rejected. The company can correct and resubmit.")) after();
                  }}>Reject</Btn>
                  {blocking.length > 0 && <span className="muted small" style={{ alignSelf: "center" }}>Approve unlocks when every check passes.</span>}
                </div>
              )}
              <h4>Submitted details</h4>
              <CompanySummary c={c} />
              <h4>Documents</h4>
              <Table rows={c.documents} empty="No documents uploaded yet." cols={[
                { key: "type", label: "Document", render: (d) => label(d.type) }, { key: "status", label: "Status", render: (d) => <Badge v={d.status} /> },
                { key: "v", label: "Version", num: true, render: (d) => d.version },
                { key: "go", label: "", render: () => <Link to={`/admin/documents?org=${c.id}`}>Review</Link> },
              ]} />
              <h4>History</h4>
              <History rows={c.history} />
            </>
          )}
        </State>
      </Drawer>
      {node}
    </Page>
  );
}

// ================================================================ documents

type DocRow = { id: string; org: { id: string; name: string; type: string }; type: string; type_name: string; mandatory: boolean; status: string;
  queue: string; expiry_date: string | null; days_left: number | null; version: number; uploaded_at: string; requested_by_nbfc: boolean; reason: string | null };

export function Documents() {
  const { can } = useAuth();
  const [params] = useSearchParams();
  const [queue, setQueue] = useState(params.get("queue") ?? (params.get("org") ? "all" : "new"));
  const orgFilter = params.get("org");
  const list = useLoad<{ rows: DocRow[] }>(`/api/v1/admin/documents${qs({ queue, org_id: orgFilter })}`, [queue, orgFilter]);
  const [open, setOpen] = useState<string | null>(null);
  const [ver, setVer] = useState<number | null>(null);
  const detail = useLoad<DocRow & Record<string, any>>(open ? `/api/v1/admin/documents/${open}` : null, [open]);
  const { ask, node } = useReason();
  const reasons = useReasons("document_rejection");
  const [expiry, setExpiry] = useState("");
  const manage = can("admin.documents.manage");
  const d = detail.data;
  const after = () => { void list.reload(); void detail.reload(); };
  const shownVer = ver ?? d?.version;
  const fileUrl = d ? `/api/v1/admin/documents/${d.id}/file?version=${shownVer}` : "";
  const mime = d?.versions?.find((v: any) => v.version === shownVer)?.mime;

  return (
    <Page title="Document verification">
      <Tabs tabs={[["new", "New"], ["reuploaded", "Re-uploaded"], ["expiring", "Expiring in 30 days"], ["expired", "Expired"], ["nbfc", "Requested by NBFC"], ["all", "All"]]}
        value={queue} onChange={setQueue} />
      {orgFilter && <p className="muted small">Showing one company's documents. <Link to="/admin/documents">Show all</Link></p>}
      <State loading={list.loading} error={list.error}>
        <Table rows={list.data?.rows ?? []} onRow={(r) => { setOpen(r.id); setVer(null); setExpiry(""); }} empty="Nothing in this queue."
          cols={[
            { key: "org", label: "Company", render: (r) => <Ent name={r.org.name} sub={label(r.org.type)} /> },
            { key: "type", label: "Document", render: (r) => <>{r.type_name}{r.mandatory && <small>Mandatory</small>}</> },
            { key: "status", label: "Status", render: (r) => <Badge v={r.status} /> },
            { key: "queue", label: "Queue", render: (r) => r.requested_by_nbfc ? <Badge v="info" text="NBFC request" /> : <Badge v={r.queue} /> },
            { key: "exp", label: "Expires", render: (r) => r.expiry_date ? <>{day(r.expiry_date)}<small>{r.days_left! < 0 ? `${-r.days_left!} days ago` : `in ${r.days_left} days`}</small></> : <span className="muted">—</span> },
            { key: "v", label: "Version", num: true, render: (r) => r.version },
            { key: "up", label: "Uploaded", num: true, render: (r) => when(r.uploaded_at) },
          ]} />
      </State>

      <Drawer open={!!open} title={d?.type_name ?? "Document"} sub={d ? <>{d.org.name} · <Badge v={d.status} /></> : null} onClose={() => setOpen(null)} wide>
        <State loading={detail.loading && !d} error={detail.error}>
          {d && (
            <>
              {mime === "application/pdf" ? <iframe className="doc-frame" src={fileUrl} title="Document preview" />
                : <img className="doc-frame" style={{ objectFit: "contain", height: "auto", maxHeight: 420 }} src={fileUrl} alt={`${d.type_name} preview`} />}
              <p className="small"><a href={`${fileUrl}&download=true`}>Download this version</a> <span className="muted">(logged)</span></p>
              {manage && (
                <div className="actionbar">
                  <input className="ainput" type="date" aria-label="Expiry date" value={expiry} onChange={(e) => setExpiry(e.target.value)} title="Expiry date (needed for documents that expire)" />
                  <Btn tone="primary" onClick={async () => { if (await act("POST", `/api/v1/admin/documents/${d.id}/approve`, { expiry_date: expiry || null }, "Document approved.")) after(); }}>Approve</Btn>
                  <Btn onClick={async () => {
                    const note = await ask("Ask to upload again", { hint: "Tell the company what's wrong with this copy.", confirm: "Send" });
                    if (note && await act("POST", `/api/v1/admin/documents/${d.id}/reupload`, { note }, "The company was asked to upload again.")) after();
                  }}>Ask to re-upload</Btn>
                  <Btn tone="danger" onClick={async () => {
                    const reason = await ask("Reject document", { options: reasons, confirm: "Reject", danger: true });
                    if (reason && await act("POST", `/api/v1/admin/documents/${d.id}/reject`, { reason }, "Document rejected.")) after();
                  }}>Reject</Btn>
                  <Btn disabled={!expiry} onClick={async () => {
                    const reason = await ask("Set or correct the expiry date", { hint: `New expiry: ${expiry}` });
                    if (reason && await act("POST", `/api/v1/admin/documents/${d.id}/expiry`, { expiry_date: expiry, reason }, "Expiry date saved.")) after();
                  }}>Save expiry only</Btn>
                </div>
              )}
              <KV items={[["Company", <Link to={`/admin/orgs/${d.org.id}`}>{d.org.name}</Link>], ["Expiry", day(d.expiry_date)],
                ["Reviewed", d.reviewed_by ? `${d.reviewed_by}, ${when(d.reviewed_at)}` : "—"], ["Reason", d.reason],
                ["Requested by NBFC", d.requested_by_nbfc_name ?? "—"], ["Reminders sent", (d.reminders_sent || []).map((x: number) => `${x} days`).join(", ") || "—"]]} />
              <h4>Versions</h4>
              <Table rows={d.versions} onRow={(v: any) => setVer(v.version)} cols={[
                { key: "version", label: "Version", render: (v: any) => <>{v.version}{v.version === shownVer && <small>Showing</small>}</> },
                { key: "filename", label: "File" }, { key: "size", label: "Size", num: true, render: (v: any) => `${Math.round(v.size / 1024)} KB` },
                { key: "sha", label: "Fingerprint (SHA-256)", render: (v: any) => <code className="small" title={v.sha256}>{v.sha256.slice(0, 16)}…</code> },
                { key: "scan", label: "Scan", render: (v: any) => <Badge v={v.scan === "clean" ? "ok" : "failed"} text={label(v.scan)} /> },
                { key: "at", label: "Uploaded", num: true, render: (v: any) => when(v.uploaded_at) },
              ]} />
              <h4>History</h4>
              {d.history.length ? <ul className="feed">{d.history.map((h: any, i: number) => <li key={i}><span>{h.by ?? "System"}: {label(h.action.replace("document.", ""))}{h.reason ? ` — ${h.reason}` : ""}</span><small>{when(h.at)}</small></li>)}</ul> : <p className="muted">No reviews yet.</p>}
            </>
          )}
        </State>
      </Drawer>
      {node}
    </Page>
  );
}
