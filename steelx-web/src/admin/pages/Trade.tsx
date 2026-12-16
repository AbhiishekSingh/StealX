import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { useAuth } from "../../lib/auth";
import { act, Badge, Btn, Drawer, Exports, Field, hours, inr, KV, label, Modal, num, Page, State, Table, Tabs, useLoad, useReason, when, useDialog, useOpenParam } from "../kit";

type Row = Record<string, any>;

function Snapshot({ s }: { s: Row }) {
  if (!s) return null;
  return <KV items={[["Item", s.item], ["Quantity", `${num(s.qty_mt)} MT`], ["Rate", `${inr(s.rate)}/MT`], ["Value", inr(s.value)],
    ["Stockist", s.stockist?.name], ["Buyer", s.buyer?.name], ["Delivery", s.delivery], ["Terms", s.terms], ["Taxes", s.taxes]]} />;
}

// ================================================================ deals & escalation

export function Deals() {
  const [params] = useSearchParams();
  const [tab, setTab] = useState(params.get("view") ?? "escalated");
  const list = useLoad<Row[]>(tab === "negotiations" ? null : `/api/v1/admin/deals?view=${tab}`, [tab]);
  const negs = useLoad<Row[]>(tab === "negotiations" ? "/api/v1/admin/negotiations" : null, [tab]);
  const [open, setOpen] = useOpenParam();
  const d = useLoad<Row>(open ? `/api/v1/admin/deals/${open}` : null, [open]);
  const { ask, node } = useReason();
  const { can } = useAuth();
  const after = () => { void list.reload(); void d.reload(); };
  const deal = d.data;
  const decide = async (side: string, decision: string) => {
    const reason = await ask(`${decision === "approved" ? "Approve" : "Reject"} for the ${side} on their behalf`, {
      hint: "The approval record will show this was done by escalation, with your name and reason.", danger: decision === "rejected",
      confirm: decision === "approved" ? "Approve by escalation" : "Reject by escalation" });
    if (reason && await act("POST", `/api/v1/admin/deals/${deal!.id}/escalation-decision`, { side, decision, reason })) after();
  };
  return (
    <Page title="Deals & escalation">
      <Tabs tabs={[["escalated", "Escalation queue"], ["waiting", "Waiting for approval"], ["all", "All deals"], ["negotiations", "Negotiations"]]} value={tab} onChange={setTab} />
      {tab !== "negotiations" ? (
        <State loading={list.loading && !list.data} error={list.error}>
          <Table rows={list.data ?? []} onRow={(r) => setOpen(r.id)} empty={tab === "escalated" ? "No escalated deals. Owners are answering in time." : "No deals here."} cols={[
            { key: "deal", label: "Deal", render: (r) => <>{r.deal_no}<small>{r.source === "shown_price" ? "Bought at shown price" : "Negotiated"}</small></> },
            { key: "parties", label: "Stockist / buyer", render: (r) => <>{r.stockist}<small>{r.buyer}</small></> },
            { key: "item", label: "Item", render: (r) => <>{r.item}<small>{num(r.qty_mt)} MT at {inr(r.rate)}</small></> },
            { key: "value", label: "Value", num: true, render: (r) => inr(r.value) },
            { key: "ap", label: "Approvals", render: (r) => <>Stockist <Badge v={r.stockist_decision} /><br />Buyer <Badge v={r.buyer_decision} /></> },
            { key: "status", label: "Status", render: (r) => r.escalated && r.status === "awaiting_approval" ? <Badge v="failed" text="Escalated" /> : <Badge v={r.status} /> },
            { key: "age", label: "Since agreed", num: true, render: (r) => <>{hours(r.age_hours)}<small>{r.reminders_sent} reminders</small></> },
          ]} />
        </State>
      ) : (
        <State loading={negs.loading && !negs.data} error={negs.error}>
          {(negs.data ?? []).map((n) => (
            <div key={n.ref} className="board-item" style={{ padding: "12px 16px" }}>
              <div className="row" style={{ margin: 0 }}><b>{n.ref} · {n.item} · {num(n.qty_mt)} MT to {n.city}</b><span>{n.buyer} <Badge v={n.status} /></span></div>
              {n.threads.map((t: Row) => (
                <div key={t.stockist} className="small" style={{ marginTop: 8 }}>
                  <span className="muted">{t.stockist}: </span>
                  {t.steps.map((s: Row, i: number) => <span key={i}>{i ? " → " : ""}{label(s.side)} {s.action} {s.rate ? inr(s.rate) : ""}</span>)}
                </div>
              ))}
            </div>
          ))}
        </State>
      )}
      <Drawer open={!!open} title={deal?.deal_no ?? "Deal"} sub={deal ? <><Badge v={deal.status} /> agreed {when(deal.agreed_at)}</> : null} onClose={() => setOpen(null)} wide>
        {deal && (
          <>
            {deal.status === "awaiting_approval" && (
              <div className="actionbar">
                {can("admin.deals.manage") && <Btn onClick={async () => { if (await act("POST", `/api/v1/admin/deals/${deal.id}/remind`, {}, "Reminder sent to the silent owner(s).")) after(); }}>Send another reminder</Btn>}
                {deal.can_escalate && deal.escalated && ["stockist", "buyer"].filter((s) => deal[`${s}_decision`] === "pending").map((s) => (
                  <span key={s} style={{ display: "inline-flex", gap: 6 }}>
                    <Btn tone="primary" onClick={() => decide(s, "approved")}>Approve for {s}</Btn>
                    <Btn tone="danger" onClick={() => decide(s, "rejected")}>Reject for {s}</Btn>
                  </span>
                ))}
                {!deal.escalated && <span className="muted small" style={{ alignSelf: "center" }}>Stepping in unlocks once the deal is escalated.</span>}
              </div>
            )}
            <h4 style={{ marginTop: 0 }}>What was agreed (snapshot)</h4>
            <Snapshot s={deal.snapshot} />
            <h4>Approvals</h4>
            <Table rows={deal.approvals} empty="No decisions yet." cols={[
              { key: "side", label: "Side", render: (a) => label(a.side) }, { key: "decision", label: "Decision", render: (a) => <Badge v={a.decision} /> },
              { key: "by", label: "By", render: (a) => <>{a.by ?? "—"}<small>{a.role}{a.by_escalation ? " · by escalation" : ""}</small></> },
              { key: "reason", label: "Reason", render: (a) => a.reason ?? "—" }, { key: "at", label: "When", num: true, render: (a) => when(a.at) },
            ]} />
            {!!deal.quotes.length && <><h4>Quote history</h4>
              <Table rows={deal.quotes} cols={[{ key: "step", label: "Step", render: (q) => `${label(q.side)} ${q.action}` }, { key: "rate", label: "Rate", num: true, render: (q) => inr(q.rate) }, { key: "at", label: "When", num: true, render: (q) => when(q.at) }]} /></>}
            {deal.order && <p>Order: <b>{deal.order.order_no}</b> <Badge v={deal.order.status} /></p>}
          </>
        )}
      </Drawer>
      {node}
    </Page>
  );
}

// ================================================================ orders & payments (read only)

export function Orders() {
  const [params] = useSearchParams();
  const [status, setStatus] = useState(params.get("status") ?? "");
  const [view, setView] = useState(params.get("view") ?? "");
  const o = useLoad<{ pipeline: { status: string; count: number }[]; rows: Row[] }>(`/api/v1/admin/orders?${status ? `status=${status}&` : ""}${view ? `view=${view}` : ""}`, [status, view]);
  const [open, setOpen] = useOpenParam();
  const d = useLoad<Row>(open ? `/api/v1/admin/orders/${open}` : null, [open]);
  const ord = d.data;
  return (
    <Page title="Orders & payments">
      <div className="pipeline">
        <button className={!status && !view ? "on" : ""} onClick={() => { setStatus(""); setView(""); }}><b>{o.data?.pipeline.reduce((a, p) => a + p.count, 0) ?? "…"}</b>All</button>
        {o.data?.pipeline.map((p) => <button key={p.status} className={status === p.status ? "on" : ""} onClick={() => { setStatus(p.status); setView(""); }}><b>{p.count}</b>{label(p.status)}</button>)}
        <button className={view === "payments" ? "on" : ""} onClick={() => { setView("payments"); setStatus(""); }}><b>!</b>Failed or late payments</button>
        <button className={view === "cancellations" ? "on" : ""} onClick={() => { setView("cancellations"); setStatus(""); }}><b>↺</b>Cancellations</button>
      </div>
      <State loading={o.loading && !o.data} error={o.error}>
        <Table rows={o.data?.rows ?? []} onRow={(r) => setOpen(r.id)} empty="No orders here." cols={[
          { key: "no", label: "Order", render: (r) => r.order_no }, { key: "parties", label: "Stockist / buyer", render: (r) => <>{r.stockist}<small>{r.buyer}</small></> },
          { key: "nbfc", label: "Paid by", render: (r) => r.payment_mode === "self" ? <>Buyer directly<small>{r.pay_terms}</small></> : r.nbfc ?? "—" }, { key: "value", label: "Value", num: true, render: (r) => inr(r.value) },
          { key: "status", label: "Status", render: (r) => <>{<Badge v={r.status} />}{r.hold_reason && <small>{r.hold_reason}</small>}</> },
          { key: "pay", label: "Payment", render: (r) => r.payment ? <>{r.payment.late ? <Badge v="failed" text="Late" /> : <Badge v={r.payment.status} />}<small>{r.payment.attempts} attempt(s)</small></> : <span className="muted">—</span> },
          { key: "at", label: "Created", num: true, render: (r) => when(r.created_at) },
        ]} />
      </State>
      <Drawer open={!!open} title={ord?.order_no ?? "Order"} sub={ord ? <><Badge v={ord.status} /> {ord.stockist} → {ord.buyer}</> : null} onClose={() => setOpen(null)} wide>
        {ord && (
          <>
            <KV items={[["Value", inr(ord.value)], ["Paid by", ord.payment_mode === "self" ? `Buyer directly · ${ord.pay_terms}` : `NBFC: ${ord.nbfc ?? "—"}`],
              ...(ord.payment_mode === "self" ? [["Payment due", ord.pay_due_at ? when(ord.pay_due_at) : "—"] as [string, any]] : []), ["Deal", ord.deal.deal_no], ["Item", `${ord.deal.item}, ${num(ord.deal.qty_mt)} MT`],
              ["Hold reason", ord.hold_reason], ["Delivery window ends", when(ord.delivery_window_ends)], ["Auto-accepted", ord.auto_accepted ? "Yes" : "No"]]} />
            <h4>Timeline</h4>
            <ul className="feed">{ord.timeline.map((t: Row) => <li key={t.label}><span>{t.label}</span><small>{when(t.at)}</small></li>)}</ul>
            {ord.dispatch && <><h4>Dispatch</h4><KV items={[["Vehicle", ord.dispatch.vehicle], ["LR number", ord.dispatch.lr_no], ["Quantity", `${num(ord.dispatch.qty_mt)} MT`], ["Loading photos", ord.dispatch.photos], ["Weighbridge slip", ord.dispatch.weighbridge_slip ? "Uploaded" : "—"]]} /></>}
            <h4>{ord.payment_mode === "self" ? "Payments (reported by buyer / confirmed by stockist)" : "NBFC payments and retries"}</h4>
            <Table rows={ord.payments} empty="No payment attempts yet." cols={[
              { key: "attempt", label: "Attempt", num: true }, { key: "amount", label: "Amount", num: true, render: (p) => inr(p.amount) },
              { key: "status", label: "Status", render: (p) => <Badge v={p.status} /> }, { key: "ref", label: "Reference / error", render: (p) => p.reference ?? p.error ?? "—" },
              { key: "due", label: "Due", num: true, render: (p) => when(p.due_at) }, { key: "at", label: "At", num: true, render: (p) => when(p.at) },
            ]} />
            <h4>Ledger</h4>
            <Table rows={ord.ledger} empty="No ledger entries." cols={[{ key: "entry", label: "Entry", render: (l) => label(l.entry) }, { key: "org", label: "Company" },
              { key: "dir", label: "Dr/Cr", render: (l) => l.direction.toUpperCase() }, { key: "amount", label: "Amount", num: true, render: (l) => inr(l.amount, 2) }, { key: "note", label: "Note" }]} />
            {!!ord.cancellations.length && <><h4>Cancellation</h4>
              <Table rows={ord.cancellations} cols={[{ key: "side", label: "Asked by", render: (c) => label(c.requested_side) }, { key: "reason", label: "Reason" },
                { key: "agree", label: "Both owners agreed", render: (c) => c.stockist_agreed && c.buyer_agreed ? "Yes" : "Not yet" }, { key: "status", label: "Status", render: (c) => <Badge v={c.status === "done" ? "cancelled" : c.status} /> }]} /></>}
            {!!ord.disputes.length && <p>Disputes: {ord.disputes.map((x: Row) => <span key={x.id}>{x.dispute_no} <Badge v={x.status} /> </span>)}</p>}
            <h4>What was agreed</h4>
            <Snapshot s={ord.deal.snapshot} />
          </>
        )}
      </Drawer>
    </Page>
  );
}

// ================================================================ disputes

export function Disputes() {
  const [status, setStatus] = useState(new URLSearchParams(window.location.search).get("open") ? "" : "open");
  const list = useLoad<{ rows: Row[]; deadline_hours: number | null }>(`/api/v1/admin/disputes?status=${status}`, [status]);
  const [open, setOpen] = useOpenParam();
  const d = useLoad<Row>(open ? `/api/v1/admin/disputes/${open}` : null, [open]);
  const [ask, setAsk] = useState<{ to: string; message: string } | null>(null);
  const [decide, setDecide] = useState<{ mode: "decide" | "correction"; decision: string; reason: string } | null>(null);
  const { can } = useAuth();
  const x = d.data;
  const after = () => { void list.reload(); void d.reload(); };
  const manage = can("admin.disputes.manage") && can("dispute.resolve");
  return (
    <Page title="Disputes">
      <Tabs tabs={[["open", "Open"], ["decided", "Decided"], ["", "All"]]} value={status} onChange={setStatus} />
      <State loading={list.loading && !list.data} error={list.error}>
        <Table rows={list.data?.rows ?? []} onRow={(r) => setOpen(r.id)} empty="No disputes here." cols={[
          { key: "no", label: "Dispute", render: (r) => <>{r.dispute_no}<small>{r.order_no}{r.is_correction ? " · correction" : ""}</small></> },
          { key: "kind", label: "Type", render: (r) => label(r.kind) }, { key: "parties", label: "Buyer / stockist", render: (r) => <>{r.buyer}<small>{r.stockist}</small></> },
          { key: "status", label: "Status", render: (r) => <>{<Badge v={r.status} />}{r.overdue && <> <Badge v="failed" text="Overdue" /></>}</> },
          { key: "dec", label: "Decision", render: (r) => r.decision ? label(r.decision) : "—" }, { key: "age", label: "Age", num: true, render: (r) => hours(r.age_hours) },
        ]} />
      </State>
      <Drawer open={!!open} title={x?.dispute_no ?? "Dispute"} sub={x ? <><Badge v={x.status} /> {label(x.kind)} · order {x.order.order_no}{x.overdue ? " · overdue" : ""}</> : null} onClose={() => setOpen(null)} wide>
        {x && (
          <>
            {manage && (
              <div className="actionbar">
                {x.status !== "decided" ? <>
                  <Btn onClick={() => setAsk({ to: "buyer", message: "" })}>Ask for more information</Btn>
                  <Btn tone="primary" onClick={() => setDecide({ mode: "decide", decision: "", reason: "" })}>Decide</Btn>
                </> : <Btn onClick={() => setDecide({ mode: "correction", decision: "", reason: "" })}>Record a correction</Btn>}
              </div>
            )}
            {x.decision && <div className="pending" style={{ marginBottom: 12 }}><b>Decided: {label(x.decision)}</b><p>{x.decision_reason}</p><p className="muted small">{x.decided_by}, {when(x.decided_at)}. Final: later changes are separate linked records.</p></div>}
            {!!x.corrections.length && <><h4>Corrections</h4><ul className="feed">{x.corrections.map((c: Row) => <li key={c.id}><span>{c.dispute_no}: {label(c.decision)} — {c.reason}</span><small>{when(c.at)}</small></li>)}</ul></>}
            <h4 style={{ marginTop: 0 }}>Case</h4>
            <p>{x.description}</p>
            <h4>Messages and evidence</h4>
            <div className="thread">
              {x.messages.map((m: Row, i: number) => (
                <div key={i} className={"msg " + m.side}>
                  <small>{label(m.side)}{m.by ? ` · ${m.by}` : ""} · {when(m.at)}</small>
                  {m.body}
                  {!!m.evidence.length && <div className="muted small">Evidence: {m.evidence.map((e: Row) => e.name).join(", ")}</div>}
                </div>
              ))}
            </div>
            <h4>What was agreed (snapshot)</h4>
            <Snapshot s={x.snapshot} />
            <h4>Dispatch record</h4>
            {x.order.dispatch ? <KV items={[["Vehicle", x.order.dispatch.vehicle], ["LR", x.order.dispatch.lr_no], ["Quantity dispatched", `${num(x.order.dispatch.qty_mt)} MT`], ["Delivered", when(x.order.delivered_at)]]} /> : <p className="muted">No dispatch record.</p>}
          </>
        )}
      </Drawer>
      <Modal open={!!ask} title="Ask for more information" onClose={() => setAsk(null)}>
        {ask && <>
          <Field label="Ask"><select className="aselect" value={ask.to} onChange={(e) => setAsk({ ...ask, to: e.target.value })}><option value="buyer">Buyer</option><option value="stockist">Stockist</option><option value="both">Both</option></select></Field>
          <Field label="Message"><textarea className="atext" rows={3} value={ask.message} onChange={(e) => setAsk({ ...ask, message: e.target.value })} /></Field>
          <div className="modal-actions"><button className="btn btn-quiet sm" onClick={() => setAsk(null)}>Cancel</button>
            <Btn tone="primary" disabled={ask.message.length < 3} onClick={async () => { if (await act("POST", `/api/v1/admin/disputes/${x!.id}/ask`, ask, "Request sent.")) { setAsk(null); after(); } }}>Send</Btn></div>
        </>}
      </Modal>
      <Modal open={!!decide} title={decide?.mode === "correction" ? "Record a correction" : "Decide the dispute"} onClose={() => setDecide(null)}>
        {decide && <>
          <p className="muted small">{decide.mode === "correction" ? "Adds a linked correction." : "This decision is final."}</p>
          <div className="pipeline">{["replace", "credit", "return"].map((o) => <button key={o} className={decide.decision === o ? "on" : ""} onClick={() => setDecide({ ...decide, decision: o })}><b>{label(o)}</b>{o === "replace" ? "Send the right goods" : o === "credit" ? "Credit the buyer" : "Goods go back"}</button>)}</div>
          <Field label="Reason"><textarea className="atext" rows={3} value={decide.reason} onChange={(e) => setDecide({ ...decide, reason: e.target.value })} /></Field>
          <div className="modal-actions"><button className="btn btn-quiet sm" onClick={() => setDecide(null)}>Cancel</button>
            <Btn tone="primary" disabled={!decide.decision || decide.reason.length < 3} onClick={async () => {
              if (await act("POST", `/api/v1/admin/disputes/${x!.id}/${decide.mode === "correction" ? "correction" : "decide"}`, { decision: decide.decision, reason: decide.reason }, "Saved. Both companies have been told.")) { setDecide(null); after(); }
            }}>{decide.mode === "correction" ? "Save correction" : "Save final decision"}</Btn></div>
        </>}
      </Modal>
    </Page>
  );
}

// ================================================================ commission

const C_LABELS = { payer: { stockist: "Stockist", buyer: "Buyer", both: "Both" }, rate_type: { percent: "% of deal value", fixed: "Fixed ₹ per deal" },
  trigger: { order_confirmed: "When the order is confirmed", delivery_accepted: "When delivery is accepted" },
  collection: { deduct_nbfc: "Deducted from the NBFC payment", invoice_monthly: "Invoiced monthly" } } as const;

export function Commission() {
  const { can } = useAuth();
  const [tab, setTab] = useState("rules");
  const rules = useLoad<{ rules: Row[]; current_id: string | null; open_decisions: string[] }>("/api/v1/admin/commission/rules");
  const summary = useLoad<{ rows: Row[]; totals: Row }>(tab === "summary" ? "/api/v1/admin/commission/summary" : null, [tab]);
  const entries = useLoad<Row[]>(tab === "deals" ? "/api/v1/admin/commission/entries" : null, [tab]);
  const invoices = useLoad<Row[]>(tab === "invoices" ? "/api/v1/admin/commission/invoices" : null, [tab]);
  const [rule, setRule] = useState<Row | null>(null);
  const [period, setPeriod] = useState(new Date().toISOString().slice(0, 7));
  const manage = can("admin.commission.manage");
  const { ask, node } = useReason();
  const dlg = useDialog();
  return (
    <Page title="Commission"
      actions={manage && <><Btn onClick={async () => { const r = await act<Row>("POST", "/api/v1/admin/commission/accrue", {}); if (r) toast2(r); }}>Run accrual now</Btn>
        <Btn tone="primary" onClick={() => setRule({ name: "", payer: "stockist", buyer_share_pct: 50, rate_type: "percent", rate: 0.25, trigger: "order_confirmed", collection: "invoice_monthly",
          refund_on_cancel: true, refund_on_return: true, gst_invoice: true, gst_rate: 18, effective_from: "", reason: "" })}>New rule</Btn></>}>
      <Tabs tabs={[["rules", "Rules"], ["deals", "Per deal"], ["invoices", "Invoices"], ["summary", "Earned, collected, outstanding"]]} value={tab} onChange={setTab} />
      {tab === "rules" && (
        <State loading={rules.loading && !rules.data} error={rules.error}>
          <Table rows={rules.data?.rules ?? []} cols={[
            { key: "name", label: "Rule", render: (r) => <>{r.name}{r.id === rules.data?.current_id && <> <Badge v="active" text="In force" /></>}<small>From {when(r.effective_from)} · {r.reason}</small></> },
            { key: "payer", label: "C1 Who pays", render: (r) => C_LABELS.payer[r.payer as "both"] + (r.payer === "both" ? ` (buyer ${r.buyer_share_pct}%)` : "") },
            { key: "rate", label: "C2 Rate", render: (r) => r.rate_type === "percent" ? `${r.rate}%` : inr(r.rate) },
            { key: "trigger", label: "C3 Earned", render: (r) => C_LABELS.trigger[r.trigger as "order_confirmed"] },
            { key: "coll", label: "C4 Collected", render: (r) => C_LABELS.collection[r.collection as "deduct_nbfc"] },
            { key: "ref", label: "C5 Refunds", render: (r) => [r.refund_on_cancel && "on cancel", r.refund_on_return && "on return"].filter(Boolean).join(", ") || "None" },
            { key: "gst", label: "C6 GST invoice", render: (r) => r.gst_invoice ? `Yes, ${r.gst_rate}%` : "No" },
            { key: "status", label: "", render: (r) => r.status === "active" ? (manage ? <Btn onClick={async () => { const reason = await ask(`Retire ${r.name}`); if (reason && await act("POST", `/api/v1/admin/commission/rules/${r.id}/retire`, { reason })) void rules.reload(); }}>Retire</Btn> : <Badge v="active" />) : <Badge v="retired" /> },
          ]} />
        </State>
      )}
      {tab === "deals" && <State loading={entries.loading && !entries.data} error={entries.error}>
        <Table rows={entries.data ?? []} cols={[{ key: "deal", label: "Deal / order", render: (e) => <>{e.deal_no}<small>{e.order_no}</small></> }, { key: "payer", label: "Paid by" },
          { key: "kind", label: "Kind", render: (e) => <Badge v={e.kind === "earned" ? "ok" : "quiet"} text={label(e.kind)} /> }, { key: "base", label: "Deal value", num: true, render: (e) => inr(e.base) },
          { key: "rate", label: "Rate", num: true, render: (e) => `${e.rate}` }, { key: "amount", label: "Commission", num: true, render: (e) => inr(e.amount, 2) },
          { key: "inv", label: "Invoice", render: (e) => e.invoice ?? "—" }, { key: "coll", label: "Collected", render: (e) => e.collected ? "Yes" : "No" }]} />
      </State>}
      {tab === "invoices" && <>
        {manage && <div className="filters"><input className="ainput" type="month" value={period} onChange={(e) => setPeriod(e.target.value)} aria-label="Month" />
          <Btn onClick={async () => { const r = await act<{ invoices: string[] }>("POST", "/api/v1/admin/commission/invoices/generate", { period }); if (r) { void invoices.reload(); } }}>Generate invoices for this month</Btn></div>}
        <State loading={invoices.loading && !invoices.data} error={invoices.error}>
          <Table rows={invoices.data ?? []} empty="No commission invoices yet." cols={[{ key: "no", label: "Invoice", render: (i) => i.invoice_no }, { key: "company", label: "Company" }, { key: "period", label: "Month" },
            { key: "amount", label: "Commission", num: true, render: (i) => inr(i.amount, 2) }, { key: "gst", label: "GST", num: true, render: (i) => inr(i.gst, 2) }, { key: "total", label: "Total", num: true, render: (i) => inr(i.total, 2) },
            { key: "status", label: "Status", render: (i) => <>{<Badge v={i.status} />}{i.reference && <small>{i.reference}</small>}</> },
            ...(manage ? [{ key: "a", label: "", render: (i: Row) => i.status === "issued" ? <Btn onClick={async () => { const reference = await dlg.prompt(`Mark ${i.number ?? "invoice"} collected`, "Payment reference (UTR or cheque number)", "", { confirm: "Mark collected", text: "The reference is stored with the invoice and recorded in the audit trail." }); if (reference && await act("POST", `/api/v1/admin/commission/invoices/${i.id}/collected`, { reference }, "Marked collected.")) void invoices.reload(); }}>Mark collected</Btn> : null }] : [])]} />
        </State>
      </>}
      {tab === "summary" && <State loading={summary.loading && !summary.data} error={summary.error}>
        {summary.data && <>
          <div className="figures">{Object.entries(summary.data.totals).map(([k, v]) => <div key={k}><b>{inr(v as number)}</b><span>{label(k)}</span></div>)}</div>
          <p><Exports path="/api/v1/admin/commission/summary" /></p>
          <Table rows={summary.data.rows} cols={[{ key: "company", label: "Company" }, { key: "period", label: "Month" }, { key: "earned", label: "Earned", num: true, render: (r) => inr(r.earned, 2) },
            { key: "invoiced", label: "Invoiced", num: true, render: (r) => inr(r.invoiced, 2) }, { key: "collected", label: "Collected", num: true, render: (r) => inr(r.collected, 2) },
            { key: "outstanding", label: "Outstanding", num: true, render: (r) => inr(r.outstanding, 2) }]} />
        </>}
      </State>}
      {rule && (
        <Modal open wide title="New commission rule" onClose={() => setRule(null)}>
          <div className="grid3">
            <Field label="Name"><input className="ainput" value={rule.name} onChange={(e) => setRule({ ...rule, name: e.target.value })} /></Field>
            <Field label="C1 Who pays"><select className="aselect" value={rule.payer} onChange={(e) => setRule({ ...rule, payer: e.target.value })}>{Object.entries(C_LABELS.payer).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
            {rule.payer === "both" && <Field label="Buyer's share %"><input className="ainput" inputMode="decimal" value={rule.buyer_share_pct} onChange={(e) => setRule({ ...rule, buyer_share_pct: Number(e.target.value) })} /></Field>}
            <Field label="C2 Rate type"><select className="aselect" value={rule.rate_type} onChange={(e) => setRule({ ...rule, rate_type: e.target.value })}>{Object.entries(C_LABELS.rate_type).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
            <Field label={rule.rate_type === "percent" ? "Rate (%)" : "Amount (₹ per deal)"}><input className="ainput" inputMode="decimal" value={rule.rate} onChange={(e) => setRule({ ...rule, rate: e.target.value })} /></Field>
            <Field label="C3 When earned"><select className="aselect" value={rule.trigger} onChange={(e) => setRule({ ...rule, trigger: e.target.value })}>{Object.entries(C_LABELS.trigger).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
            <Field label="C4 How collected"><select className="aselect" value={rule.collection} onChange={(e) => setRule({ ...rule, collection: e.target.value })}>{Object.entries(C_LABELS.collection).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
            <Field label="GST rate %"><input className="ainput" inputMode="decimal" value={rule.gst_rate} onChange={(e) => setRule({ ...rule, gst_rate: Number(e.target.value) })} /></Field>
            <Field label="Applies from"><input className="ainput" type="date" value={rule.effective_from} onChange={(e) => setRule({ ...rule, effective_from: e.target.value })} /></Field>
          </div>
          <div className="filters" style={{ marginTop: 12 }}>
            {[["refund_on_cancel", "C5 Refund if cancelled"], ["refund_on_return", "C5 Refund if goods returned"], ["gst_invoice", "C6 Issue GST invoice"]].map(([k, l]) => (
              <label key={k} className="row" style={{ margin: 0 }}><input type="checkbox" checked={rule[k]} onChange={(e) => setRule({ ...rule, [k]: e.target.checked })} /> {l}</label>
            ))}
          </div>
          <Field label="Reason"><input className="ainput" value={rule.reason} onChange={(e) => setRule({ ...rule, reason: e.target.value })} /></Field>
          <div className="modal-actions"><button className="btn btn-quiet sm" onClick={() => setRule(null)}>Cancel</button>
            <Btn tone="primary" disabled={!rule.name || rule.reason.length < 3} onClick={async () => {
              const body = { ...rule, rate: Number(rule.rate), effective_from: rule.effective_from ? `${rule.effective_from}T00:00:00+05:30` : null };
              if (await act("POST", "/api/v1/admin/commission/rules", body, "Rule saved.")) { setRule(null); void rules.reload(); }
            }}>Save rule</Btn></div>
        </Modal>
      )}
      {node}{dlg.node}
    </Page>
  );
}

function toast2(r: Row) {
  void import("../kit").then(({ toast }) => toast(r.status === "succeeded" ? `Accrual done: ${r.result?.earned ?? 0} earned, ${r.result?.reversed ?? 0} reversed.` : `Accrual failed: ${r.error}`, r.status === "succeeded" ? "ok" : "bad"));
}
