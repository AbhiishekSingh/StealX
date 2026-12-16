/* eslint-disable @typescript-eslint/no-explicit-any */
// Pages every company user has (FINAL_MODULES_FEATURES §1), shared by the stockist and buyer workspaces:
// company profile with documents, my activity, help & support. Details can't be edited here: changes go
// through Steel Exchange support and are re-verified.
import { PayTermsCard } from "../../components/Payment";
import { FileText, LifeBuoy, Upload } from "lucide-react";
import { useRef, useState } from "react";

import {
  Badge, Btn, Card, Drawer, Empty, Field, KV, Note, Page, State, Table, Tabs, act, day, label, toast, useLoad, useOpenParam, when,
} from "../../admin/kit";
import { api, upload, ApiError } from "../../lib/api";

/** Registered address with city, state and PIN added only where the address doesn't already include them. */
export const addressLine = (x: { registered_address?: string | null; city?: string | null; state?: string | null; pin?: string | null }) => {
  const base = x.registered_address ?? "";
  const extra = [x.city, x.state, x.pin].filter((v) => v && !base.toLowerCase().includes(String(v).toLowerCase()));
  return [base, ...extra].filter(Boolean).join(", ") || "—";
};

const DOC_TONE: Record<string, [string, string]> = {
  approved: ["good", "Verified"], pending: ["warn", "Being checked"], reupload: ["warn", "Upload again"], rejected: ["bad", "Rejected"],
  expired: ["bad", "Expired"], missing: ["quiet", "Not uploaded"],
};

// ================================================================ profile

export function Profile({ base }: { base: string }) {
  const p = useLoad<any>("/api/v1/company/profile");
  const [asking, setAsking] = useState(false);
  const x = p.data;
  const c = x?.company;
  const missing = x?.documents.filter((d: any) => d.mandatory && ["missing", "rejected", "reupload", "expired"].includes(d.status)) ?? [];
  return (
    <Page title="Company profile" actions={x?.can.manage && !x.pending_change && <Btn icon={LifeBuoy} onClick={() => setAsking(true)}>Ask to change details</Btn>}>
      <State loading={p.loading && !p.data} error={p.error}>
        {x && <>
          {x.pending_change && <Note>Your change request {x.pending_change.ticket_no} is with Steel Exchange support. <a href={`${base}/support?open=${x.pending_change.id}`}>Open it</a></Note>}
          {missing.length > 0 && <Note tone="bad">{missing.length} required document{missing.length === 1 ? "" : "s"} need{missing.length === 1 ? "s" : ""} uploading: {missing.map((d: any) => d.name).join(", ")}. Trading pauses while a required document is expired.</Note>}
          <div className="profile-grid">
            <Card title="Company" pad>
              <KV items={[
                ["Legal name", c.legal_name], ["Trade name", c.trade_name ?? "—"], ["Type", label(c.type)], ["Business type", label(c.business_type)],
                ["Status", <Badge v={c.status} />], ["GSTIN", <span className="mono">{c.gstin ?? "—"}</span>], ["PAN", <span className="mono">{c.pan ?? "—"}</span>],
                ["Registered address", addressLine(c)],
                ["Minimum order", c.min_order_qty !== null ? `${c.min_order_qty} MT` : "Not set"],
                ["On Steel Exchange since", day(c.approved_at)], ["People", c.people],
              ]} />
            </Card>
            <Card title="From the GST and PAN registers" pad>
              <KV items={[
                ["GST legal name", x.gst.legal_name ?? "—"], ["GST status", x.gst.status ? <Badge v={x.gst.status === "Active" ? "active" : "failed"} text={x.gst.status} /> : "—"],
                ["Registered on", day(x.gst.registration_date)], ["Constitution", x.gst.constitution ?? "—"], ["Principal place", x.gst.principal_place ?? "—"],
                ["Other places", (x.gst.additional_places ?? []).join("; ") || "—"], ["Files returns regularly", x.gst.filing_regular === undefined || x.gst.filing_regular === null ? "—" : x.gst.filing_regular ? "Yes" : "No"],
                ["PAN name", x.pan.name ?? "—"], ["PAN type", x.pan.type ?? "—"],
                ["Proprietor / partners / directors", (x.pan.people ?? []).map((pp: any) => (typeof pp === "string" ? pp : pp.name)).join(", ") || "—"],
              ]} />
            </Card>
          </div>
          <Card title={x.addresses_label}>
            <Table rows={x.addresses} empty="None yet" cols={[
              { key: "n", label: "Name", render: (a) => <><b>{a.name}</b><small>{a.address}</small></> },
              { key: "c", label: "City", render: (a) => `${a.city}, ${a.state}` },
              { key: "g", label: "GSTIN", render: (a) => <span className="mono">{a.gstin ?? "—"}</span> },
              { key: "s", label: "Status", render: (a) => <Badge v={a.status} /> },
            ]} />
          </Card>
          {base === "/stockist" && <PayTermsCard canEdit={!!x.can.manage} />}
          <Card title={x.items_label}>
            {x.items.length ? <div className="chips-wrap">{x.items.map((i: any) => <span key={i.id} className="chip">{i.name}</span>)}</div> : <Empty title="No items yet" />}
          </Card>
          <Card title="Documents">
            <div>{x.documents.map((d: any) => <DocRow key={d.type} d={d} canUpload={x.can.manage} onDone={() => void p.reload()} />)}</div>
          </Card>
        </>}
      </State>
      {asking && x && <NewTicket base={base} kind="profile_change" profile={x} onClose={() => setAsking(false)} onDone={() => { setAsking(false); void p.reload(); }} />}
    </Page>
  );
}

export function DocRow({ d, canUpload, onDone }: { d: any; canUpload: boolean; onDone: () => void }) {
  const ref = useRef<HTMLInputElement>(null);
  const [expiry, setExpiry] = useState("");
  const [busy, setBusy] = useState(false);
  const [tone, text] = DOC_TONE[d.status] ?? ["quiet", label(d.status)];
  return (
    <div className="doc-row">
      <div className="grow">
        <b>{d.name}</b>{d.mandatory && <span className="muted"> · required</span>}
        <small>{d.status === "missing" ? "Not uploaded yet" : `Version ${d.version} · updated ${when(d.updated_at)}`}{d.expiry_date ? ` · expires ${day(d.expiry_date)}` : ""}</small>
        {(d.reason || d.note) && <small className="warn-text">{[d.reason, d.note].filter(Boolean).join(": ")}</small>}
      </div>
      <span className={"badge " + tone}>{text}</span>
      {d.id && <a className="btn btn-ghost xs" href={`/api/v1/company/documents/${d.id}/file`} target="_blank" rel="noreferrer"><FileText size={14} /> View</a>}
      {canUpload && <>
        {d.expires && <input className="ainput" style={{ width: 150 }} type="date" aria-label={`${d.name} expiry date`} value={expiry} onChange={(e) => setExpiry(e.target.value)} />}
        <Btn icon={Upload} disabled={busy || (d.expires && !expiry)} title={d.expires && !expiry ? "Enter the expiry date first" : undefined} onClick={() => ref.current?.click()}>
          {d.status === "missing" ? "Upload" : "Upload new"}</Btn>
        <input ref={ref} hidden type="file" accept="application/pdf,image/png,image/jpeg" aria-label={`Upload ${d.name}`} onChange={async (e) => {
          const f = e.target.files?.[0];
          if (!f) return;
          const fd = new FormData();
          fd.append("doc_type", d.type); fd.append("file", f);
          if (expiry) fd.append("expiry_date", expiry);
          setBusy(true);
          try { await upload("/api/v1/company/documents", fd); toast(`${d.name} uploaded. Steel Exchange will verify it.`); onDone(); }
          catch (err) { toast((err as ApiError).message, "bad"); } finally { setBusy(false); e.target.value = ""; }
        }} />
      </>}
    </div>
  );
}

// ================================================================ my activity

export function Activity() {
  const [pages, setPages] = useState<any[][]>([]);
  const [next, setNext] = useState<number | null>(null);
  const first = useLoad<{ rows: any[]; next: number | null }>("/api/v1/company/activity");
  const rows = [...(first.data?.rows ?? []), ...pages.flat()];
  const more = pages.length ? next : first.data?.next ?? null;
  return (
    <Page title="My activity">
      <State loading={first.loading && !first.data} error={first.error}>
        <Table rows={rows} rowKey={(r) => String(r.seq)} empty="Nothing yet" cols={[
          { key: "at", label: "When", render: (r) => when(r.at) },
          { key: "t", label: "What I did", render: (r) => <>{r.text}{r.reason && <small>{r.reason}</small>}</> },
          { key: "o", label: "Result", render: (r) => r.outcome === "success" ? <span className="muted">Done</span> : <Badge v="failed" text={label(r.outcome)} /> },
          { key: "ip", label: "Network", render: (r) => <span className="muted mono">{r.ip ?? "—"}</span> },
        ]} />
        {more && <p><Btn onClick={async () => {
          const r = await api<{ rows: any[]; next: number | null }>("GET", `/api/v1/company/activity?before=${more}`);
          setPages([...pages, r.rows]); setNext(r.next);
        }}>Show older</Btn></p>}
      </State>
    </Page>
  );
}

// ================================================================ help & support

const STATUS: Record<string, [string, string]> = {
  open: ["warn", "With support"], waiting_company: ["info", "Reply needed"], resolved: ["good", "Resolved"], closed: ["quiet", "Closed"],
};

export function Support({ base }: { base: string }) {
  const [tab, setTab] = useState<"active" | "closed">("active");
  const t = useLoad<any[]>("/api/v1/company/tickets");
  const [open, setOpen] = useOpenParam();
  const [creating, setCreating] = useState(false);
  const rows = (t.data ?? []).filter((x) => (tab === "closed" ? x.status === "closed" : x.status !== "closed"));
  return (
    <Page title="Help & support" actions={<Btn tone="primary" icon={LifeBuoy} onClick={() => setCreating(true)}>New ticket</Btn>}>
      <Tabs tabs={[["active", "Active", (t.data ?? []).filter((x) => x.status === "waiting_company").length || undefined], ["closed", "Closed"]]} value={tab} onChange={setTab} />
      <State loading={t.loading && !t.data} error={t.error}>
        <Table rows={rows} onRow={(r) => setOpen(r.id)} empty={tab === "active" ? "No open tickets" : "Nothing closed yet"}
          emptyText={tab === "active" ? "Ask a question, report a problem or ask to change your company details." : undefined} cols={[
            { key: "no", label: "Ticket", render: (r) => <><b>{r.ticket_no}</b><small>{r.kind_text}</small></> },
            { key: "s", label: "Subject", render: (r) => <>{r.subject}<small>by {r.raised_by}</small></> },
            { key: "u", label: "Updated", render: (r) => when(r.updated_at) },
            { key: "st", label: "Status", render: (r) => { const [tn, tx] = STATUS[r.status] ?? ["quiet", r.status]; return <span className={"badge " + tn}>{tx}</span>; } },
          ]} />
      </State>
      {creating && <NewTicket base={base} onClose={() => setCreating(false)} onDone={(id) => { setCreating(false); void t.reload(); setOpen(id); }} />}
      {open && <TicketDrawer id={open} onClose={() => setOpen(null)} onChange={() => void t.reload()} />}
    </Page>
  );
}

export function NewTicket({ kind: k0 = "question", profile, onClose, onDone }: { base: string; kind?: string; profile?: any; onClose: () => void; onDone: (id: string) => void }) {
  const pr = useLoad<any>(profile ? null : "/api/v1/company/profile");
  const p = profile ?? pr.data;
  const [kind, setKind] = useState(k0);
  const [subject, setSubject] = useState(k0 === "profile_change" ? "Change our company details" : "");
  const [body, setBody] = useState("");
  const [sel, setSel] = useState<string[] | null>(null);
  const [minQty, setMinQty] = useState("");
  const [other, setOther] = useState("");
  const chosen = sel ?? (p?.items ?? []).map((i: any) => i.id);
  const allItems: any[] = p?.catalogue ?? [];
  return (
    <Drawer open wide={kind === "profile_change"} title={kind === "profile_change" ? "Ask to change company details" : "New support ticket"}
      sub="Steel Exchange support replies here and in your notifications." onClose={onClose}
      foot={<><Btn tone="ghost" onClick={onClose}>Cancel</Btn><span className="grow" /><Btn tone="primary" disabled={subject.trim().length < 4 || body.trim().length < 5} onClick={async () => {
        const change = kind === "profile_change" ? {
          items: sel ?? undefined, min_order_qty: minQty ? Number(minQty) : undefined, other: other || undefined,
        } : undefined;
        const r = await act<{ id: string; ticket_no: string }>("POST", "/api/v1/company/tickets", { kind, subject, body, change }, "");
        if (r) { toast(`${r.ticket_no} sent to Steel Exchange support.`); onDone(r.id); }
      }}>Send</Btn></>}>
      <Field label="What is it about">
        <select className="aselect" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="question">A question</option><option value="problem">Something isn't working</option>
          {p?.can.manage && <option value="profile_change">Change my company details</option>}
        </select>
      </Field>
      <Field label="Subject"><input className="ainput" maxLength={160} value={subject} onChange={(e) => setSubject(e.target.value)} /></Field>
      <Field label="Tell us more"><textarea className="atext" rows={4} maxLength={4000} value={body} onChange={(e) => setBody(e.target.value)} /></Field>
      {kind === "profile_change" && <>
        <Note>Verified details change only after Steel Exchange checks them. Items and minimum order are applied by support; a new name, address or GST registration is checked again like a sign-up.</Note>
        <div className="afield" role="group" aria-label="Items">
          <span>{p?.items_label ?? "Items"} <small className="muted">(tick the full list you want)</small></span>
          <div className="brand-chips">{allItems.map((i) => <button key={i.id} type="button" className={chosen.includes(i.id) ? "on" : ""} aria-pressed={chosen.includes(i.id)}
            onClick={() => setSel(chosen.includes(i.id) ? chosen.filter((x: string) => x !== i.id) : [...chosen, i.id])}>{i.name}</button>)}</div>
        </div>
        <div className="grid2">
          <Field label="Minimum order (MT)" hint={p?.company.min_order_qty !== null && p?.company.min_order_qty !== undefined ? `Now ${p.company.min_order_qty} MT` : "Not set now"}>
            <input className="ainput" type="number" min={0.1} step="0.5" value={minQty} onChange={(e) => setMinQty(e.target.value)} /></Field>
          <Field label="Anything else (name, address, GST…)"><input className="ainput" maxLength={1000} value={other} onChange={(e) => setOther(e.target.value)} /></Field>
        </div>
      </>}
    </Drawer>
  );
}

export function TicketDrawer({ id, onClose, onChange }: { id: string; onClose: () => void; onChange: () => void }) {
  const t = useLoad<any>(`/api/v1/company/tickets/${id}`);
  const [body, setBody] = useState("");
  const x = t.data;
  return (
    <Drawer open wide title={x ? `${x.ticket_no}: ${x.subject}` : "Ticket"} sub={x && `${x.kind_text} · raised by ${x.raised_by} · ${when(x.created_at)}`} onClose={onClose}
      foot={x && x.status !== "closed" && <>
        <Btn tone="ghost" onClick={async () => { if (await act("POST", `/api/v1/company/tickets/${id}/close`, undefined, "Ticket closed.")) { void t.reload(); onChange(); } }}>Close ticket</Btn>
        <span className="grow" />
        <Btn tone="primary" disabled={body.trim().length < 2} onClick={async () => {
          if (await act("POST", `/api/v1/company/tickets/${id}/reply`, { body }, "Reply sent.")) { setBody(""); void t.reload(); onChange(); }
        }}>Send reply</Btn></>}>
      <State loading={t.loading && !t.data} error={t.error}>
        {x && <>
          {x.change_text && <Note tone={x.change_status === "declined" ? "warn" : undefined}>Requested change ({label(x.change_status)}): {x.change_text.join(" · ")}</Note>}
          <div className="thread">
            {x.messages.map((m: any, i: number) => (
              <div key={i} className={"msg " + (m.side === "company" ? "stockist" : "admin")}>
                <small>{m.by ?? ""} · {when(m.at)}</small>{m.body}
              </div>
            ))}
          </div>
          {x.status !== "closed" && <Field label="Reply"><textarea className="atext" rows={3} maxLength={4000} value={body} onChange={(e) => setBody(e.target.value)} /></Field>}
        </>}
      </State>
    </Drawer>
  );
}
