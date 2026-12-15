/* eslint-disable @typescript-eslint/no-explicit-any */
// Status page for a company waiting for verification (or rejected): what's happening, what Steel Exchange asked,
// documents to upload, reply or correct-and-resubmit, help & support.
import { useState } from "react";

import { Btn, Card, Field, Note, State, Table, Toasts, act, day, label, useLoad, when } from "../admin/kit";
import { DocRow, NewTicket, TicketDrawer, addressLine } from "./company/CompanyPages";

const ACTION: Record<string, string> = {
  submitted: "Submitted", approved: "Approved", rejected: "Rejected", more_info: "Steel Exchange asked for more", company_reply: "You replied",
  resubmitted: "You corrected and resubmitted",
};

export default function SignupStatus() {
  const st = useLoad<any>("/api/v1/signup/status");
  const prof = useLoad<any>("/api/v1/company/profile");
  const tickets = useLoad<any[]>("/api/v1/company/tickets");
  const [note, setNote] = useState("");
  const [fix, setFix] = useState<any>(null);
  const [asking, setAsking] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const x = st.data;
  const docs = prof.data?.documents ?? [];
  const todo = docs.filter((d: any) => d.mandatory && !["approved", "pending"].includes(d.status));
  const reload = () => { void st.reload(); void prof.reload(); };
  return (
    <State loading={st.loading && !st.data} error={st.error}>
      {x && <div className="signup-status">
        <div className={"pending" + (x.status === "rejected" ? " rejected" : "")}>
          <b>{x.status === "rejected" ? "Your sign-up needs changes" : x.asked ? "Steel Exchange needs a little more" : todo.length ? "Upload your documents" : "Waiting for verification"}</b>
          <p>{x.status === "rejected" ? "Correct the details below and submit again. Every round is kept."
            : x.asked ? "Answer below or upload what was asked for." : todo.length ? `${todo.length} required document${todo.length === 1 ? "" : "s"} still to upload.`
            : `Submitted ${day(x.submitted_at)}. You'll get a message once your GST, PAN and documents are verified.`}</p>
        </div>

        {x.asked && <Card title={x.asked.action === "rejected" ? "Why it was rejected" : "What Steel Exchange asked"} pad>
          <p><b>{x.asked.reason ?? ""}</b> {x.asked.note}</p>
          <small className="muted">{when(x.asked.at)}</small>
          {x.status !== "rejected" && <>
            <Field label="Your answer"><textarea className="atext" rows={3} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
            <Btn tone="primary" disabled={note.trim().length < 5} onClick={async () => { if (await act("POST", "/api/v1/signup/reply", { note }, "Sent to Steel Exchange.")) { setNote(""); reload(); } }}>Send answer</Btn>
          </>}
        </Card>}

        {x.status === "rejected" && <Card title="Correct and resubmit" pad>
          {(() => {
            const v = fix ?? { legal_name: x.legal_name, trade_name: x.trade_name ?? "", registered_address: x.registered_address ?? "", pin: x.pin ?? "", note: "" };
            const set = (k: string, val: string) => setFix({ ...v, [k]: val });
            return <>
              <div className="grid2">
                <Field label="Legal name (as on GST)"><input className="ainput" value={v.legal_name} onChange={(e) => set("legal_name", e.target.value)} /></Field>
                <Field label="Trade name"><input className="ainput" value={v.trade_name} onChange={(e) => set("trade_name", e.target.value)} /></Field>
                <Field label="Registered address"><input className="ainput" value={v.registered_address} onChange={(e) => set("registered_address", e.target.value)} /></Field>
                <Field label="PIN code"><input className="ainput" maxLength={6} value={v.pin} onChange={(e) => set("pin", e.target.value.replace(/\D/g, ""))} /></Field>
              </div>
              <Field label="What you changed"><textarea className="atext" rows={2} value={v.note} onChange={(e) => set("note", e.target.value)} /></Field>
              <p className="muted small">GSTIN and PAN can't change: a different registration is a different company. Upload corrected documents below.</p>
              <Btn tone="primary" disabled={v.note.trim().length < 5} onClick={async () => {
                if (await act("POST", "/api/v1/signup/resubmit", { ...v, trade_name: v.trade_name || null }, "Submitted again for verification.")) { setFix(null); reload(); }
              }}>Resubmit</Btn>
            </>;
          })()}
        </Card>}

        <Card title="Documents">
          {docs.map((d: any) => <DocRow key={d.type} d={d} canUpload onDone={reload} />)}
        </Card>

        <Card title="What you submitted" pad>
          <div className="review">
            <div><small>Company</small>{x.legal_name}{x.trade_name ? ` (${x.trade_name})` : ""} · {label(x.type)} · {label(x.business_type)}</div>
            <div><small>Registered address</small>{addressLine(x)}</div>
            <div><small>{x.type === "stockist" ? "Warehouses" : "Delivery addresses"}</small>{x.places.map((p: any) => `${p.name}, ${p.city}`).join(" · ")}</div>
            <div><small>Items</small>{x.items.map((i: any) => i.name).join(", ")}{x.min_order_qty ? ` · minimum ${x.min_order_qty} MT` : ""}</div>
          </div>
        </Card>

        <Card title="History">
          <ol className="timeline">{[...x.history].reverse().map((r: any, i: number) => (
            <li key={i}><span className="when">{when(r.at)}</span><span><b>{ACTION[r.action] ?? label(r.action)}</b>{(r.reason || r.note) && <small>{[r.reason, r.note].filter(Boolean).join(": ")}</small>}</span></li>
          ))}</ol>
        </Card>

        <Card title="Help & support" actions={<Btn onClick={() => setAsking(true)}>Ask a question</Btn>}>
          <Table rows={tickets.data ?? []} onRow={(r) => setOpen(r.id)} empty="No questions yet" cols={[
            { key: "n", label: "Ticket", render: (r) => <b>{r.ticket_no}</b> }, { key: "s", label: "Subject", render: (r) => r.subject },
            { key: "st", label: "Status", render: (r) => label(r.status) }, { key: "u", label: "Updated", num: true, render: (r) => when(r.updated_at) }]} />
        </Card>
        {asking && <NewTicket base="" onClose={() => setAsking(false)} onDone={() => { setAsking(false); void tickets.reload(); }} />}
        {open && <TicketDrawer id={open} onClose={() => setOpen(null)} onChange={() => void tickets.reload()} />}
        {!prof.data && prof.error && <Note tone="bad">{prof.error}</Note>}
        <Toasts />
      </div>}
    </State>
  );
}
