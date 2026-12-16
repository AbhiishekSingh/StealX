/* eslint-disable @typescript-eslint/no-explicit-any */
import { CheckCircle2, FileText, Image as ImageIcon, Truck, Upload } from "lucide-react";
import { useRef, useState } from "react";

import {
  Badge, Btn, Card, Drawer, Empty, Field, KV, Note, Page, State, Table, Tabs, act, day, hours, inr, label, num, toast, useDialog, useLoad,
  useOpenParam, useReason, when,
} from "../../admin/kit";
import { upload, ApiError } from "../../lib/api";
import { PayState, PaymentCard, RecordPaymentForm } from "../../components/Payment";
import { useStockist } from "../StockistShell";
import type { Masters } from "./Stock";

export function Breakup({ b }: { b: any }) {
  if (!b) return null;
  return (
    <div className="breakup">
      <div><span>Metal</span><b>{inr(b.metal)}</b></div>
      {b.services.map((s: any) => <div key={s.service}><span>{s.label} {s.mode === "free" ? "(free)" : `₹${s.rate}/MT`}</span><b>{inr(s.amount)}</b></div>)}
      <div><span>Taxable value</span><b>{inr(b.taxable)}</b></div>
      <div><span>GST {b.gst_pct}%</span><b>{inr(b.gst)}</b></div>
      <div className="total"><span>Total</span><b>{inr(b.total)}</b></div>
    </div>
  );
}

// ================================================================ deal approvals

export function Deals() {
  const { ctx, reload: reloadCtx } = useStockist();
  const [tab, setTab] = useState<"awaiting" | "decided">("awaiting");
  const d = useLoad<any[]>(`/api/v1/stockist/deals?tab=${tab}`);
  const m = useLoad<Masters>("/api/v1/stockist/masters");
  const { ask, node } = useReason();
  const can = !!ctx?.can.deals;
  return (
    <Page title="Deal approvals">
      <Tabs tabs={[["awaiting", "Waiting", ctx?.counts.deals], ["decided", "Decided"]]} value={tab} onChange={setTab} />
      <State loading={d.loading && !d.data} error={d.error}>
        {d.data?.length ? (
          <div className="deal-grid">
            {d.data.map((x) => (
              <Card key={x.id} title={x.deal_no}
                actions={x.status === "awaiting_approval" ? (x.stockist_decision === "pending" ? <span className="badge warn">Your approval needed</span> : <span className="badge info">Waiting for buyer</span>) : <Badge v={x.status} />}>
                <div className="card-pad">
                  <KV items={[
                    ["Buyer", x.buyer],
                    ["Item", <>{x.item}{x.brand ? ` · ${x.brand}` : ""}</>], ["From", x.warehouse ?? "—"], ["Quantity", `${num(x.qty_mt, 1)} MT at ${inr(x.rate)}/MT`],
                    ["Came from", x.source === "shown_price" ? "Bought at your shown price" : x.enquiry ?? "Negotiation"],
                    ["Delivery", <>{x.delivery}<small className="muted"> · {x.delivery_terms}</small></>],
                    ["Payment", x.payment_mode === "self" ? <>Buyer pays you directly<small className="muted"> · {x.pay_terms}</small></> : "NBFC credit"],
                    ["Buyer owner", label(x.buyer_decision)], ["Agreed", <>{when(x.agreed_at)}{x.status === "awaiting_approval" && <small className="muted"> ({hours(x.waiting_hours)} ago{x.reminders_sent ? `, ${x.reminders_sent} reminders` : ""}{x.escalated ? ", escalated to Steel Exchange" : ""})</small>}</>],
                  ]} />
                  <Breakup b={x.breakup} />
                  {x.held_mt > 0 && <p className="muted small">{num(x.held_mt, 1)} MT is held for this deal and released if it's rejected.</p>}
                  {can && x.status === "awaiting_approval" && x.stockist_decision === "pending" && (
                    <div className="row-actions" style={{ marginTop: 12 }}>
                      <Btn tone="primary" onClick={async () => {
                        const r = await act<{ order_no: string | null }>("POST", `/api/v1/stockist/deals/${x.id}/approve`, undefined, "Deal approved.");
                        if (r) { if (r.order_no) toast(`Order ${r.order_no} created and sent to the NBFC.`); void d.reload(); reloadCtx(); }
                      }}>Approve deal</Btn>
                      <Btn tone="danger" onClick={async () => {
                        const reason = await ask(`Reject ${x.deal_no}`, { chips: m.data?.reasons.deal_rejection, confirm: "Reject deal", danger: true,
                          impact: "The held stock is released and the buyer can negotiate again while the enquiry is open." });
                        if (reason && await act("POST", `/api/v1/stockist/deals/${x.id}/reject`, { reason }, "Deal rejected.")) { void d.reload(); reloadCtx(); }
                      }}>Reject</Btn>
                    </div>
                  )}
                </div>
              </Card>
            ))}
          </div>
        ) : <Empty title={tab === "awaiting" ? "No deals waiting" : "No decided deals yet"} icon={CheckCircle2} />}
      </State>
      {node}
    </Page>
  );
}

// ================================================================ orders & dispatch

const ORDER_TABS: [string, string][] = [["to_confirm", "Confirm payment"], ["to_dispatch", "To dispatch"], ["buyer_to_pay", "Buyer to pay"],
  ["to_collect", "Money to collect"], ["with_nbfc", "With NBFC"], ["in_transit", "Dispatched"], ["done", "Done"], ["all", "All"]];
const STAGE: Record<string, string> = { awaiting_payment: "Waiting for buyer's payment", to_dispatch: "To dispatch", paid: "Paid", waiting_nbfc: "Waiting for NBFC" };

export function Orders() {
  const { ctx } = useStockist();
  const [tab, setTab] = useState(() => new URLSearchParams(location.search).get("tab") ?? "to_dispatch");
  const o = useLoad<any[]>(`/api/v1/stockist/orders?tab=${tab}`);
  const [open, setOpen] = useOpenParam();
  return (
    <Page title="Orders & dispatch">
      <Tabs tabs={ORDER_TABS.map(([k, l]) => [k, l, k === "to_dispatch" ? ctx?.counts.orders : undefined] as [string, string, number?])} value={tab} onChange={setTab} />
      <State loading={o.loading && !o.data} error={o.error}>
        <Table rows={o.data ?? []} onRow={(r) => setOpen(r.id)} empty="No orders here" cols={[
          { key: "no", label: "Order", render: (r) => <><b>{r.order_no}</b><small>{r.deal_no}</small></> },
          { key: "buyer", label: "Buyer", render: (r) => <>{r.buyer}<small>{r.delivery}</small></> },
          { key: "item", label: "Item", render: (r) => <>{r.item}<small>{[r.brand, r.warehouse].filter(Boolean).join(" · ")}</small></> },
          { key: "qty", label: "Quantity", num: true, render: (r) => <>{num(r.qty_mt, 1)} MT{r.dispatched_mt > 0 && r.remaining_mt > 0 && <small>{num(r.remaining_mt, 1)} MT left</small>}</> },
          { key: "value", label: "Value", num: true, render: (r) => inr(r.value) },
          { key: "pay", label: "Payment", render: (r) => r.payment_mode === "self"
            ? <><PayState pay={r.pay} side="stockist" /><small>{r.pay?.label}{r.pay?.due_at && !["received", "sent"].includes(r.pay.state) ? ` · by ${day(r.pay.due_at)}` : ""}</small></>
            : r.payment ? <>{inr(r.payment.amount)}<small className="mono">NBFC · {r.payment.reference}</small></> : <span className="muted">NBFC: not yet</span> },
          { key: "st", label: "Status", render: (r) => r.can_confirm_payment ? <span className="badge warn">Confirm payment</span> : r.can_dispatch ? <span className="badge info">Ready to dispatch</span> : <Badge v={r.status} text={STAGE[r.status]} /> },
        ]} />
      </State>
      {open && <OrderDrawer id={open} onClose={() => setOpen(null)} onChange={() => void o.reload()} />}
    </Page>
  );
}

function OrderDrawer({ id, onClose, onChange }: { id: string; onClose: () => void; onChange: () => void }) {
  const { ctx, reload: reloadCtx } = useStockist();
  const o = useLoad<any>(`/api/v1/stockist/orders/${id}`);
  const [dispatching, setDispatching] = useState(false);
  const [recording, setRecording] = useState(false);
  const { ask, node } = useReason();
  const dlg = useDialog();
  const x = o.data;
  const after = () => { void o.reload(); onChange(); reloadCtx(); };
  const cancellable = x && x.can_cancel;
  const self = x?.payment_mode === "self";
  const canMoney = !!(ctx?.can.dispatch || ctx?.can.deals);
  return (
    <Drawer open wide title={x?.order_no ?? "Order"} sub={x && `${x.buyer} · ${x.deal_no}`} onClose={onClose}
      foot={x && <>
        {ctx?.can.deals && cancellable && (x.cancellation?.status !== "pending" || !x.cancellation?.stockist_agreed) && (
          <Btn tone="danger" onClick={async () => {
            const reason = await ask(x.cancellation?.buyer_agreed ? "Agree to cancel this order" : "Ask to cancel this order", {
              hint: x.cancellation?.buyer_agreed ? `The buyer asked to cancel: ${x.cancellation.reason}` : "The buyer owner must agree too. Possible only before any payment or dispatch.",
              confirm: x.cancellation?.buyer_agreed ? "Agree and cancel" : "Ask to cancel", danger: true, chips: ["Agree with buyer", "Stock no longer available"] });
            if (reason && await act("POST", `/api/v1/stockist/orders/${x.id}/cancel`, { reason })) after();
          }}>{x.cancellation?.buyer_agreed ? "Agree to cancel" : "Ask to cancel"}</Btn>)}
        <span className="grow" />
        {canMoney && self && x.can_confirm_payment && <Btn tone="danger" onClick={async () => {
          const reason = await ask("Payment not received", { hint: `The buyer reported ${x.pay.sent.reference}. They'll be told to check with their bank and report it again.`,
            chips: ["Not in our bank account yet", "Amount doesn't match", "Reference not found"], confirm: "Tell the buyer", danger: true });
          if (reason && await act("POST", `/api/v1/stockist/orders/${x.id}/payment-not-received`, { reason }, "The buyer was told.")) after();
        }}>Not received</Btn>}
        {canMoney && self && x.can_confirm_payment && <Btn tone="primary" onClick={async () => {
          if (await dlg.confirm("Confirm payment received", `${inr(x.pay.sent.amount)}, reference ${x.pay.sent.reference}. Confirm only after checking your bank account.`, { confirm: "Payment received" })
            && await act("POST", `/api/v1/stockist/orders/${x.id}/confirm-payment`, undefined, x.status === "awaiting_payment" ? "Payment confirmed. You can dispatch now." : "Payment confirmed.")) after();
        }}>Confirm payment received</Btn>}
        {canMoney && self && x.can_record_payment && <Btn onClick={() => setRecording(true)}>Record payment received</Btn>}
        {ctx?.can.dispatch && !self && x.can_confirm_payment && <Btn tone="primary" onClick={async () => {
          if (await dlg.confirm("Confirm NBFC payment received", `${inr(x.payment.amount)}, reference ${x.payment.reference}. Confirm only after checking your bank account.`, { confirm: "Payment received" })
            && await act("POST", `/api/v1/stockist/orders/${x.id}/confirm-payment`, undefined, "Payment confirmed. You can dispatch now.")) after();
        }}>Confirm payment received</Btn>}
        {ctx?.can.dispatch && x.can_dispatch && <Btn tone="primary" icon={Truck} onClick={() => setDispatching(true)}>Record dispatch</Btn>}
      </>}>
      <State loading={o.loading && !o.data} error={o.error}>
        {x && (
          <>
            {x.cancellation?.status === "pending" && <Note tone="warn">{x.cancellation.requested_side === "buyer" ? "The buyer asked to cancel" : "You asked to cancel"}: {x.cancellation.reason}. {x.cancellation.stockist_agreed && !x.cancellation.buyer_agreed ? "Waiting for the buyer owner." : ""}</Note>}
            {x.status === "awaiting_payment" && <Note>{x.pay?.state === "sent" ? "The buyer reported paying. Check your bank account, then confirm." : `Waiting for the buyer to pay ${inr(x.value)} in advance${x.pay?.due_at ? ` by ${when(x.pay.due_at)}` : ""}. Don't dispatch before the money arrives.`}</Note>}
            {x.status === "to_dispatch" && x.remaining_mt > 0 && <Note>{x.pay?.label}: you can dispatch now. The buyer pays {x.pay?.terms === "on_delivery" ? "when the goods are received" : `within ${x.pay?.credit_days} days of dispatch`}.</Note>}
            {!self && x.status === "paid" && !x.payment_confirmed_at && <Note>The NBFC has paid. Check your bank account and confirm the payment before dispatching.</Note>}
            {x.status === "on_hold" && <Note tone="warn">The NBFC is holding this order: {x.hold_reason}</Note>}
            <KV items={[
              ["Status", <Badge v={x.status} />], ["Item", <>{x.item}{x.brand ? ` · ${x.brand}` : ""}</>], ["From", x.warehouse ?? "—"],
              ["Quantity", `${num(x.qty_mt, 1)} MT · dispatched ${num(x.dispatched_mt, 1)} · left ${num(x.remaining_mt, 1)}`],
              ["Delivery", <>{x.delivery} <small className="muted">· {x.stockist_delivers ? "You deliver" : "Ex-warehouse: buyer collects"}</small></>],
              ...(self ? [] : [["NBFC payment", x.payment ? <>{inr(x.payment.amount)} on {day(x.payment.at)} <span className="mono">{x.payment.reference}</span>{x.payment_confirmed_at && <small className="muted"> · confirmed {when(x.payment_confirmed_at)}</small>}</> : "Not paid yet"] as [string, any]]),
            ]} />
            <Breakup b={x.breakup} />
            <PaymentCard pay={x.pay} side="stockist" proofBase={`/api/v1/stockist/orders/${x.id}`} />
            <h3 className="section-title">Dispatches</h3>
            {x.dispatches.length ? x.dispatches.map((s: any) => (
              <div key={s.id} className="board-item approval">
                <div className="grow">
                  <b>Vehicle {s.seq}: {s.vehicle_no}</b> · {num(s.qty_mt, 1)} MT
                  <small className="muted">{[s.lr_no && `LR ${s.lr_no}`, s.transporter, s.by, when(s.at)].filter(Boolean).join(" · ")}</small>
                  <span className="files">
                    {s.photos.map((p: any) => <a key={p.idx} target="_blank" rel="noreferrer" href={`/api/v1/stockist/orders/${x.id}/dispatches/${s.seq}/file?which=photo&idx=${p.idx}`}><ImageIcon size={14} /> {p.name}</a>)}
                    {s.weighbridge && <a target="_blank" rel="noreferrer" href={`/api/v1/stockist/orders/${x.id}/dispatches/${s.seq}/file?which=weighbridge`}><FileText size={14} /> {s.weighbridge}</a>}
                  </span>
                </div>
              </div>
            )) : x.legacy_dispatch ? <p className="muted">Dispatched: vehicle {x.legacy_dispatch.vehicle}, LR {x.legacy_dispatch.lr_no}.</p> : <p className="muted">Nothing dispatched yet.</p>}
            {x.payments.length > 0 && (<>
              <h3 className="section-title">{self ? "Payment history" : "Payment attempts"}</h3>
              <Table compact rows={x.payments} rowKey={(p) => String(p.attempt)} cols={[
                { key: "a", label: "#", render: (p) => p.attempt }, { key: "s", label: "Status", render: (p) => <Badge v={p.status} /> },
                { key: "amt", label: "Amount", num: true, render: (p) => inr(p.amount) }, { key: "r", label: "Reference", render: (p) => p.reference ?? p.error ?? "—" },
                { key: "at", label: "When", num: true, render: (p) => when(p.at) }]} />
            </>)}
            {x.disputes.length > 0 && <Note tone="bad">Dispute {x.disputes.map((d: any) => `${d.dispute_no} (${label(d.status)})`).join(", ")}. Respond in Disputes.</Note>}
          </>
        )}
      </State>
      {recording && x && <RecordPaymentForm order={x} onClose={() => setRecording(false)} onDone={() => { setRecording(false); after(); }} />}
      {dispatching && x && <DispatchForm order={x} onClose={() => setDispatching(false)} onDone={() => { setDispatching(false); after(); }} />}
      {node}{dlg.node}
    </Drawer>
  );
}

function DispatchForm({ order, onClose, onDone }: { order: any; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ qty_mt: String(order.remaining_mt), vehicle_no: "", lr_no: "", transporter: "", note: "" });
  const [photos, setPhotos] = useState<File[]>([]);
  const [wb, setWb] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const pRef = useRef<HTMLInputElement>(null);
  const wRef = useRef<HTMLInputElement>(null);
  const qty = Number(f.qty_mt);
  const ok = qty > 0 && qty <= order.remaining_mt && f.vehicle_no.replace(/\W/g, "").length >= 6 && photos.length > 0 && wb;
  return (
    <Drawer open title={`Dispatch ${order.order_no}`} sub={`${num(order.remaining_mt, 1)} MT left to dispatch`} onClose={onClose}
      foot={<><Btn tone="ghost" onClick={onClose}>Cancel</Btn><Btn tone="primary" disabled={!ok || busy} onClick={async () => {
        const fd = new FormData();
        Object.entries(f).forEach(([k, v]) => v && fd.append(k, v));
        photos.forEach((p) => fd.append("photos", p));
        fd.append("weighbridge", wb!);
        setBusy(true);
        try {
          const r = await upload<{ full: boolean; remaining_mt: number }>(`/api/v1/stockist/orders/${order.id}/dispatch`, fd);
          toast(r.full ? "Dispatched in full. The buyer has been told." : `Dispatch recorded. ${num(r.remaining_mt, 1)} MT still to dispatch.`);
          onDone();
        } catch (e) { toast((e as ApiError).message, "bad"); } finally { setBusy(false); }
      }}>Record dispatch</Btn></>}>
      <div className="grid2">
        <Field label="Quantity on this vehicle (MT)"><input className="ainput" type="number" min={0.5} step="0.5" max={order.remaining_mt} value={f.qty_mt} onChange={(e) => setF({ ...f, qty_mt: e.target.value })} /></Field>
        <Field label={order.stockist_delivers ? "Vehicle number" : "Buyer's vehicle number"}><input className="ainput mono" placeholder="MH 46 AB 1234" value={f.vehicle_no} onChange={(e) => setF({ ...f, vehicle_no: e.target.value.toUpperCase() })} /></Field>
        <Field label="LR number (optional)"><input className="ainput" value={f.lr_no} onChange={(e) => setF({ ...f, lr_no: e.target.value })} /></Field>
        <Field label="Transporter (optional)"><input className="ainput" value={f.transporter} onChange={(e) => setF({ ...f, transporter: e.target.value })} /></Field>
      </div>
      <Field label="Loading photos (at least one)">
        <div className="dropzone" onClick={() => pRef.current?.click()} role="button" tabIndex={0}>
          <Upload size={18} /><span>{photos.length ? photos.map((p) => p.name).join(", ") : "Choose photos (JPG or PNG, up to 10 MB each)"}</span>
          <input ref={pRef} hidden type="file" multiple accept="image/png,image/jpeg" onChange={(e) => setPhotos(Array.from(e.target.files ?? []).slice(0, 10))} />
        </div>
      </Field>
      <Field label="Weighbridge slip">
        <div className="dropzone" onClick={() => wRef.current?.click()} role="button" tabIndex={0}>
          <Upload size={18} /><span>{wb ? wb.name : "Choose the slip (PDF, JPG or PNG)"}</span>
          <input ref={wRef} hidden type="file" accept="application/pdf,image/png,image/jpeg" onChange={(e) => setWb(e.target.files?.[0] ?? null)} />
        </div>
      </Field>
      <Field label="Note (optional)"><input className="ainput" maxLength={255} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
      <Note>Stock at the warehouse goes down by this quantity. Dispatch records can't be edited afterwards.</Note>
    </Drawer>
  );
}

// ================================================================ disputes

export function Disputes() {
  const d = useLoad<any[]>("/api/v1/stockist/disputes");
  const [open, setOpen] = useOpenParam();
  return (
    <Page title="Disputes">
      <State loading={d.loading && !d.data} error={d.error}>
        <Table rows={d.data ?? []} onRow={(r) => setOpen(r.id)} empty="No disputes" cols={[
          { key: "no", label: "Dispute", render: (r) => <><b>{r.dispute_no}</b><small>{r.order_no}</small></> },
          { key: "buyer", label: "Buyer", render: (r) => r.buyer },
          { key: "kind", label: "Type", render: (r) => label(r.kind) },
          { key: "at", label: "Raised", render: (r) => when(r.raised_at) },
          { key: "st", label: "Status", render: (r) => r.needs_reply ? <span className="badge bad">Reply needed</span> : <Badge v={r.status} text={r.decision ? `Decided: ${label(r.decision)}` : undefined} /> },
        ]} />
      </State>
      {open && <DisputeDrawer id={open} onClose={() => setOpen(null)} onChange={() => void d.reload()} />}
    </Page>
  );
}

function DisputeDrawer({ id, onClose, onChange }: { id: string; onClose: () => void; onChange: () => void }) {
  const { reload: reloadCtx } = useStockist();
  const d = useLoad<any>(`/api/v1/stockist/disputes/${id}`);
  const [body, setBody] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const ref = useRef<HTMLInputElement>(null);
  const x = d.data;
  return (
    <Drawer open wide title={x?.dispute_no ?? "Dispute"} sub={x && `${x.order.order_no} · ${x.order.buyer} · ${label(x.kind)}`} onClose={onClose}
      foot={x?.can_respond && <><span className="grow" /><Btn tone="primary" disabled={body.trim().length < 5} onClick={async () => {
        const fd = new FormData();
        fd.append("body", body.trim());
        files.forEach((f) => fd.append("files", f));
        try {
          await upload(`/api/v1/stockist/disputes/${id}/respond`, fd);
          toast("Reply sent. Steel Exchange will review it.");
          setBody(""); setFiles([]); void d.reload(); onChange(); reloadCtx();
        } catch (e) { toast((e as ApiError).message, "bad"); }
      }}>Send reply</Btn></>}>
      <State loading={d.loading && !d.data} error={d.error}>
        {x && (
          <>
            {x.decision && <Note>Steel Exchange decided: <b>{label(x.decision)}</b>. {x.decision_reason} This decision is final.</Note>}
            <div className="thread">
              {x.messages.map((m: any, i: number) => (
                <div key={i} className={"msg " + m.side}>
                  <small>{m.side === "stockist" ? `Us (${m.by ?? ""})` : m.side === "buyer" ? x.order.buyer : "Steel Exchange"} · {when(m.at)}</small>
                  {m.body}
                  {!!m.evidence.length && <small>{m.evidence.map((e: any) => e.name).join(", ")}</small>}
                </div>
              ))}
            </div>
            {x.can_respond && (
              <div style={{ marginTop: 16 }}>
                <Field label="Your reply"><textarea className="atext" rows={4} maxLength={4000} value={body} onChange={(e) => setBody(e.target.value)}
                  placeholder="Describe the dispatch: condition at loading, quantity on the weighbridge, anything the buyer should know." /></Field>
                <div className="dropzone" onClick={() => ref.current?.click()} role="button" tabIndex={0}>
                  <Upload size={18} /><span>{files.length ? files.map((f) => f.name).join(", ") : "Attach evidence: loading photos, weighbridge slip (optional)"}</span>
                  <input ref={ref} hidden type="file" multiple accept="application/pdf,image/png,image/jpeg" onChange={(e) => setFiles(Array.from(e.target.files ?? []).slice(0, 10))} />
                </div>
              </div>
            )}
          </>
        )}
      </State>
    </Drawer>
  );
}
