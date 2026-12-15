/* eslint-disable @typescript-eslint/no-explicit-any */
// Help & support tickets from companies. Rights: Companies module (view reads, full replies and applies changes).
import { useState } from "react";
import { Link } from "react-router-dom";

import { Badge, Btn, Drawer, Field, Note, Page, Segmented, State, Table, act, label, useLoad, useOpenParam, useReason, when } from "../kit";

const STATUS: Record<string, [string, string]> = {
  open: ["warn", "Needs reply"], waiting_company: ["info", "Waiting for company"], resolved: ["good", "Resolved"], closed: ["quiet", "Closed"],
};

export default function SupportTickets() {
  const [status, setStatus] = useState("open");
  const t = useLoad<any[]>(`/api/v1/admin/support/tickets?status=${status}`);
  const [open, setOpen] = useOpenParam();
  return (
    <Page title="Support tickets" actions={<Segmented label="Status" value={status} onChange={setStatus}
      options={[["open", "Needs reply"], ["waiting_company", "Waiting"], ["resolved", "Resolved"], ["closed", "Closed"], ["all", "All"]]} />}>
      <State loading={t.loading && !t.data} error={t.error}>
        <Table rows={t.data ?? []} onRow={(r) => setOpen(r.id)} empty="No tickets here" cols={[
          { key: "no", label: "Ticket", render: (r) => <><b>{r.ticket_no}</b><small>{r.kind_text}</small></> },
          { key: "c", label: "Company", render: (r) => <>{r.company}<small>{label(r.company_type)} · {r.raised_by}</small></> },
          { key: "s", label: "Subject", render: (r) => <>{r.subject}{r.change_status === "requested" && <small className="warn-text">Profile change waiting</small>}</> },
          { key: "u", label: "Updated", num: true, render: (r) => when(r.updated_at) },
          { key: "st", label: "Status", render: (r) => { const [tn, tx] = STATUS[r.status] ?? ["quiet", r.status]; return <span className={"badge " + tn}>{tx}</span>; } },
        ]} />
      </State>
      {open && <TicketDrawer id={open} onClose={() => setOpen(null)} onChange={() => void t.reload()} />}
    </Page>
  );
}

function TicketDrawer({ id, onClose, onChange }: { id: string; onClose: () => void; onChange: () => void }) {
  const t = useLoad<any>(`/api/v1/admin/support/tickets/${id}`);
  const [body, setBody] = useState("");
  const [after, setAfter] = useState<"waiting_company" | "resolved">("waiting_company");
  const { ask, node } = useReason();
  const x = t.data;
  const done = () => { void t.reload(); onChange(); };
  return (
    <Drawer open wide title={x ? `${x.ticket_no}: ${x.subject}` : "Ticket"} onClose={onClose}
      sub={x && <><Link to={`/admin/orgs/${x.company.id}`}>{x.company.name}</Link> · {x.kind_text} · {x.raised_by} · {when(x.created_at)}</>}
      foot={x?.can_manage && x.status !== "closed" && <>
        <Btn tone="ghost" onClick={async () => { if (await act("POST", `/api/v1/admin/support/tickets/${id}/close`, {}, "Ticket closed.")) done(); }}>Close</Btn>
        <span className="grow" />
        <Segmented label="After replying" value={after} onChange={setAfter} options={[["waiting_company", "Ask the company"], ["resolved", "Resolved"]]} />
        <Btn tone="primary" disabled={body.trim().length < 2} onClick={async () => {
          if (await act("POST", `/api/v1/admin/support/tickets/${id}/reply`, { body, status: after }, "Reply sent to the company.")) { setBody(""); done(); }
        }}>Send reply</Btn></>}>
      <State loading={t.loading && !t.data} error={t.error}>
        {x && <>
          <p><Badge v={x.company.status} /> <span className="muted">{label(x.company.type)}{x.company.city ? ` · ${x.company.city}` : ""}</span></p>
          {x.change_text && (
            <div className="change-box">
              <b>Requested change</b> <span className={"badge " + (x.change_status === "requested" ? "warn" : x.change_status === "applied" ? "good" : "quiet")}>{label(x.change_status)}</span>
              <div className="grid2" style={{ marginTop: 10 }}>
                <div><small className="muted">Now</small>{(x.current_text ?? []).map((l: string) => <div key={l}>{l}</div>)}</div>
                <div><small className="muted">Asked for</small>{x.change_text.map((l: string) => <div key={l}>{l}</div>)}</div>
              </div>
              {x.change?.other && <Note>"Other" changes (name, address, GST) aren't applied here: send the company back to fix them from its company page, then verify again.</Note>}
              {x.can_manage && x.change_status === "requested" && (
                <div className="row-actions" style={{ marginTop: 10, justifyContent: "flex-start" }}>
                  <Btn tone="primary" onClick={async () => {
                    const reason = await ask("Apply this change", { confirm: "Apply change", chips: ["Checked with the owner", "Matches the GST record"],
                      impact: "Items change who receives enquiries. The company and its owner are told." });
                    if (reason && await act("POST", `/api/v1/admin/support/tickets/${id}/change`, { apply: true, reason }, "Change applied.")) done();
                  }}>Apply change</Btn>
                  <Btn tone="danger" onClick={async () => {
                    const reason = await ask("Decline this change", { confirm: "Decline", danger: true, chips: ["Needs supporting documents", "Not a steel item"] });
                    if (reason && await act("POST", `/api/v1/admin/support/tickets/${id}/change`, { apply: false, reason }, "Change declined.")) done();
                  }}>Decline</Btn>
                </div>
              )}
            </div>
          )}
          <div className="thread">
            {x.messages.map((m: any, i: number) => (
              <div key={i} className={"msg " + (m.side === "support" ? "stockist" : "buyer")}>
                <small>{m.by ?? ""} · {when(m.at)}</small>{m.body}
              </div>
            ))}
          </div>
          {x.can_manage && x.status !== "closed" && <Field label="Reply to the company"><textarea className="atext" rows={4} maxLength={4000} value={body} onChange={(e) => setBody(e.target.value)} /></Field>}
        </>}
      </State>
      {node}
    </Drawer>
  );
}
