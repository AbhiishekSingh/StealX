/* eslint-disable @typescript-eslint/no-explicit-any */
import { CheckCircle2, FileText, Image as ImageIcon, PackageCheck, Upload } from "lucide-react";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";

import {
  Badge, Btn, Card, Drawer, Empty, Field, KV, Note, Page, State, Table, Tabs, act, day, hours, inr, label, num, toast, useDialog, useLoad,
  useOpenParam, useReason, when,
} from "../../admin/kit";
import { upload, ApiError } from "../../lib/api";
import { Breakup } from "../../stockist/pages/Trade";
import { useBuyer } from "../BuyerShell";
import { Group, useMasters } from "./common";
import { PayForm, PayState, PaymentCard } from "../../components/Payment";

// ================================================================ deal approvals

export function Deals() {
  const { ctx, reload: reloadCtx } = useBuyer();
  const [tab, setTab] = useState<"awaiting" | "decided">("awaiting");
  const d = useLoad<any[]>(`/api/v1/buyer/deals?tab=${tab}`);
  const m = useMasters();
  const { ask, node } = useReason();
  const can = !!ctx?.can.approve;
  return (
    <Page title="Deal approvals">
      <Tabs tabs={[["awaiting", "Waiting", ctx?.counts.deals], ["decided", "Decided"]]} value={tab} onChange={setTab} />
      {!can && tab === "awaiting" && <Note>Your Buyer owner approves deals. You can follow them here.</Note>}
      <State loading={d.loading && !d.data} error={d.error}>
        {d.data?.length ? (
          <div className="deal-grid">
            {d.data.map((x) => (
              <Card key={x.id} title={x.deal_no}
                actions={x.status === "awaiting_approval"
                  ? (x.buyer_decision === "pending" ? <span className="badge warn">{can ? "Your approval needed" : "Waiting for Buyer owner"}</span> : <span className="badge info">Waiting for stockist</span>)
                  : <Badge v={x.status} />}>
                <div className="card-pad">
                  <KV items={[
                    ["Stockist", x.stockist],
                    ["Item", <>{x.item}{x.brand ? ` · ${x.brand}` : ""}</>], ["From", x.warehouse ?? "—"], ["Quantity", `${num(x.qty_mt, 1)} MT at ${inr(x.rate)}/MT`],
                    ["Came from", x.source === "shown_price" ? "Bought at the shown price" : x.enquiry ?? "Negotiation"],
                    ["Payment", x.payment_mode === "self" ? <>Pay the stockist yourself<small className="muted"> · {x.pay_terms}</small></> : "NBFC credit"],
                    ["Delivery", <>{x.delivery}<small className="muted"> · {x.delivery_terms}</small></>],
                    ["Stockist owner", label(x.stockist_decision)],
                    ["Agreed", <>{when(x.agreed_at)}{x.status === "awaiting_approval" && <small className="muted"> ({hours(x.waiting_hours)} ago{x.escalated ? ", escalated to Steel Exchange" : ""})</small>}</>],
                  ]} />
                  {!!x.services_removed?.length && <p className="muted small">You removed: {x.services_removed.map(label).join(", ")}. Arrange these yourself.</p>}
                  <Breakup b={x.breakup} />
                  {can && x.status === "awaiting_approval" && x.buyer_decision === "pending" && (
                    <div className="row-actions" style={{ marginTop: 12 }}>
                      <Btn tone="primary" onClick={async () => {
                        const r = await act<{ order_no: string | null }>("POST", `/api/v1/buyer/deals/${x.id}/approve`, undefined, "");
                        if (r) { toast(r.order_no ? `Deal approved. Order ${r.order_no} created${x.payment_mode === "nbfc" ? " and sent to your NBFC" : ""}.` : "Deal approved. Waiting for the stockist owner now."); void d.reload(); reloadCtx(); }
                      }}>Approve deal</Btn>
                      <Btn tone="danger" onClick={async () => {
                        const reason = await ask(`Reject ${x.deal_no}`, { chips: m.data?.reasons.deal_rejection, confirm: "Reject deal", danger: true,
                          impact: "The held stock goes back to the stockist. If the enquiry is still open, you can negotiate again." });
                        if (reason && await act("POST", `/api/v1/buyer/deals/${x.id}/reject`, { reason }, "Deal rejected.")) { void d.reload(); reloadCtx(); }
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

// ================================================================ orders & delivery

const ORDER_TABS: [string, string][] = [["to_pay", "To pay"], ["with_nbfc", "With NBFC"], ["on_the_way", "On the way"], ["to_accept", "To accept"], ["done", "Done"], ["all", "All"]];
const STAGE: Record<string, string> = {
  awaiting_payment: "Waiting for your payment", to_dispatch: "To dispatch", waiting_nbfc: "Waiting for NBFC", on_hold: "NBFC on hold", confirmed: "Confirmed by NBFC", paid: "Paid, to dispatch", partly_dispatched: "Partly dispatched",
  dispatched: "Dispatched", delivered: "Delivered, to accept", accepted: "Accepted", disputed: "Disputed", cancelled: "Cancelled",
};

export function Orders() {
  const { ctx } = useBuyer();
  const [tab, setTab] = useState(() => new URLSearchParams(location.search).get("tab") ?? "all");
  const o = useLoad<any[]>(`/api/v1/buyer/orders?tab=${tab}`);
  const [open, setOpen] = useOpenParam();
  return (
    <Page title="Orders & delivery">
      <Tabs tabs={ORDER_TABS.map(([k, l]) => [k, l, k === "to_pay" ? ctx?.counts.to_pay : undefined] as [string, string, number?])} value={tab} onChange={setTab} />
      <State loading={o.loading && !o.data} error={o.error}>
        <Table rows={o.data ?? []} onRow={(r) => setOpen(r.id)} empty="No orders here" cols={[
          { key: "no", label: "Order", render: (r) => <><b>{r.order_no}</b><small>{day(r.created_at)}</small></> },
          { key: "st", label: "Stockist", render: (r) => <>{r.stockist}<small>{r.stockist_delivers ? "Delivers to you" : "You collect"}</small></> },
          { key: "item", label: "Item", render: (r) => <>{r.item}<small>{r.brand ?? ""}</small></> },
          { key: "qty", label: "Quantity", num: true, render: (r) => <>{num(r.qty_mt, 1)} MT{r.dispatched_mt > 0 && r.dispatched_mt < r.qty_mt && <small>{num(r.dispatched_mt, 1)} MT sent</small>}</> },
          { key: "value", label: "Value", num: true, render: (r) => inr(r.value) },
          { key: "s", label: "Status", render: (r) => <><Badge v={r.status} text={STAGE[r.status]} />{r.status === "delivered" && r.window_ends && <small>accept by {when(r.window_ends)}</small>}</> },
          { key: "p", label: "Payment", render: (r) => <><PayState pay={r.payment} />{r.payment?.due_at && !["received", "sent"].includes(r.payment.state) && <small>by {day(r.payment.due_at)}</small>}</> },
        ]} />
      </State>
      {open && <OrderDrawer id={open} onClose={() => setOpen(null)} onChange={() => void o.reload()} />}
    </Page>
  );
}

function OrderDrawer({ id, onClose, onChange }: { id: string; onClose: () => void; onChange: () => void }) {
  const { ctx, reload: reloadCtx } = useBuyer();
  const o = useLoad<any>(`/api/v1/buyer/orders/${id}`);
  const m = useMasters();
  const { ask, node } = useReason();
  const dlg = useDialog();
  const [disputing, setDisputing] = useState(false);
  const [paying, setPaying] = useState(false);
  const x = o.data;
  const after = () => { void o.reload(); onChange(); reloadCtx(); };
  const owner = !!ctx?.can.approve;
  const delivery = !!ctx?.can.delivery;
  const c = x?.cancellation;
  return (
    <Drawer open wide title={x?.order_no ?? "Order"} sub={x && `${x.stockist} · ${x.deal_no} · ${x.payment_mode === "self" ? "You pay the stockist" : `NBFC ${x.nbfc ?? "—"}`}`} onClose={onClose}
      foot={x && <>
        {owner && x.can_cancel && !(c?.status === "pending" && c.buyer_agreed) && (
          <Btn tone="danger" onClick={async () => {
            const reason = await ask(c?.stockist_agreed ? "Agree to cancel this order" : "Ask to cancel this order", {
              hint: c?.stockist_agreed ? `The stockist asked to cancel: ${c.reason}` : "The stockist owner must agree too. Possible only before any payment or dispatch.",
              chips: m.data?.reasons.cancellation, confirm: c?.stockist_agreed ? "Agree and cancel" : "Ask to cancel", danger: true });
            if (reason) {
              const r = await act<{ result: string }>("POST", `/api/v1/buyer/orders/${x.id}/cancel`, { reason }, "");
              if (r) { toast(r.result === "cancelled" ? "Order cancelled. The stock went back to the stockist." : "Asked the stockist owner to agree."); after(); }
            }
          }}>{c?.stockist_agreed ? "Agree to cancel" : "Ask to cancel"}</Btn>)}
        {owner && x.can_reduce && <Btn onClick={async () => {
          const v = await dlg.prompt("Reduce the quantity", "New quantity (MT)", String(Math.floor(x.qty_mt / 2)),
            { confirm: "Reduce", text: `Now ${num(x.qty_mt, 1)} MT. The NBFC is holding this order: ${x.hold_reason ?? "above the credit limit"}. The rest goes back to the stockist and the order returns to the NBFC.` });
          if (v) {
            const r = await act<{ qty_mt: number; value: number }>("POST", `/api/v1/buyer/orders/${x.id}/reduce`, { qty_mt: Number(v) }, "");
            if (r) { toast(`Reduced to ${num(r.qty_mt, 1)} MT (${inr(r.value)}). Sent back to the NBFC.`); after(); }
          }
        }}>Reduce quantity</Btn>}
        <span className="grow" />
        {owner && x.can_pay && <Btn tone={x.status === "awaiting_payment" || x.payment.state === "overdue" ? "primary" : undefined} onClick={() => setPaying(true)}>Mark as paid</Btn>}
        {delivery && ["dispatched", "delivered"].includes(x.status) && <Btn tone="danger" onClick={() => setDisputing(true)}>Raise a dispute</Btn>}
        {delivery && x.status === "dispatched" && <Btn tone="primary" icon={PackageCheck} onClick={async () => {
          if (await dlg.confirm("Confirm the goods reached you", `You'll then have ${m.data?.delivery_window_hours ?? 48} hours to accept the delivery or raise a dispute. After that it counts as accepted.`, { confirm: "Goods received" })) {
            const r = await act<{ window_ends: string }>("POST", `/api/v1/buyer/orders/${x.id}/received`, undefined, "");
            if (r) { toast(`Marked received. Accept or dispute by ${when(r.window_ends)}.`); after(); }
          }
        }}>Goods received</Btn>}
        {delivery && x.status === "delivered" && <Btn tone="primary" onClick={async () => {
          if (await dlg.confirm("Accept this delivery", "Accepting closes the order. You can't raise a dispute afterwards.", { confirm: "Accept delivery" })
            && await act("POST", `/api/v1/buyer/orders/${x.id}/accept`, undefined, "Delivery accepted.")) after();
        }}>Accept delivery</Btn>}
      </>}>
      <State loading={o.loading && !o.data} error={o.error}>
        {x && (
          <>
            {x.status === "awaiting_payment" && x.can_pay && <Note tone="warn">Pay {inr(x.payment.amount)} to {x.stockist} by {when(x.payment.due_at)}, then mark it paid. {owner ? "" : "Your Buyer owner marks payments."} Unpaid orders are cancelled after that and the stock is released.</Note>}
            {x.payment?.state === "sent" && <Note>Payment reported. The stockist will confirm once it reaches their bank{x.status === "awaiting_payment" ? ", then dispatch" : ""}.</Note>}
            {x.status === "on_hold" && <Note tone="warn">The NBFC is holding this order: {x.hold_reason}. {owner ? "Reduce the quantity or ask to cancel." : "Your Buyer owner can reduce the quantity."}</Note>}
            {c?.status === "pending" && <Note tone="warn">{c.requested_side === "buyer" ? "You asked to cancel" : "The stockist asked to cancel"}: {c.reason}. {c.buyer_agreed && !c.stockist_agreed ? "Waiting for the stockist owner." : ""}</Note>}
            {x.status === "delivered" && x.window_ends && <Note>Accept the delivery or raise a dispute by {when(x.window_ends)}. After that it's accepted automatically.</Note>}
            {x.status === "dispatched" && !delivery && <Note>Your Buyer owner confirms receipt and accepts the delivery.</Note>}
            <KV items={[
              ["Status", <Badge v={x.status} text={STAGE[x.status]} />], ["Item", <>{x.item}{x.brand ? ` · ${x.brand}` : ""}</>],
              ["Quantity", `${num(x.qty_mt, 1)} MT at ${inr(x.rate)}/MT · dispatched ${num(x.dispatched_mt, 1)} MT`],
              ["Delivery", <>{x.delivery} <small className="muted">· {x.stockist_delivers ? "Stockist delivers" : "Ex-warehouse: you collect"}</small></>],
              ...(x.payment_mode === "nbfc" ? [["Paid by NBFC", x.paid_at ? when(x.paid_at) : "Not yet"] as [string, any]] : []), ["Delivered", x.delivered_at ? when(x.delivered_at) : "—"],
              ["Accepted", x.accepted_at ? <>{when(x.accepted_at)}{x.auto_accepted && <small className="muted"> (automatically, window ended)</small>}</> : "—"],
            ]} />
            <Breakup b={x.breakup} />
            <PaymentCard pay={x.payment} proofBase={`/api/v1/buyer/orders/${x.id}`} />
            <h3 className="section-title">Dispatches</h3>
            {x.dispatches.length ? x.dispatches.map((s: any) => (
              <div key={s.seq} className="board-item approval">
                <div className="grow">
                  <span><b>Vehicle {s.seq}: {s.vehicle_no}</b> · {num(s.qty_mt, 1)} MT</span>
                  <small className="muted">{[s.lr_no && `LR ${s.lr_no}`, s.transporter, when(s.at)].filter(Boolean).join(" · ")}</small>
                  <span className="files">
                    {s.photos.map((p: any) => <a key={p.idx} target="_blank" rel="noreferrer" href={`/api/v1/buyer/orders/${x.id}/dispatches/${s.seq}/file?which=photo&idx=${p.idx}`}><ImageIcon size={14} /> {p.name}</a>)}
                    {s.weighbridge && <a target="_blank" rel="noreferrer" href={`/api/v1/buyer/orders/${x.id}/dispatches/${s.seq}/file?which=weighbridge`}><FileText size={14} /> {s.weighbridge}</a>}
                  </span>
                </div>
              </div>
            )) : <p className="muted">Nothing dispatched yet.</p>}
            {x.disputes.length > 0 && <Note tone="bad">Dispute {x.disputes.map((d: any) => `${d.dispute_no} (${d.decision ? `decided: ${label(d.decision)}` : label(d.status)})`).join(", ")}. <Link to="/buyer/disputes">Open disputes</Link></Note>}
            {x.emis.length > 0 && (<>
              <h3 className="section-title">EMIs <small>to {x.nbfc}</small></h3>
              <Table compact rows={x.emis} rowKey={(e) => String(e.seq)} cols={[
                { key: "s", label: "#", render: (e) => e.seq }, { key: "d", label: "Due", render: (e) => day(e.due) },
                { key: "a", label: "Amount", num: true, render: (e) => inr(e.amount) }, { key: "st", label: "Status", render: (e) => <Badge v={e.status === "paid" ? "approved" : e.status === "overdue" ? "failed" : "pending"} text={label(e.status)} /> }]} />
            </>)}
          </>
        )}
      </State>
      {paying && x && <PayForm order={x} onClose={() => setPaying(false)} onDone={() => { setPaying(false); toast("Payment reported. The stockist will confirm it."); after(); }} />}
      {disputing && x && m.data && <DisputeForm order={x} kinds={m.data.reasons.dispute_type} onClose={() => setDisputing(false)} onDone={() => { setDisputing(false); after(); }} />}
      {node}{dlg.node}
    </Drawer>
  );
}

const KINDS: [string, string][] = [["partial", "Short quantity"], ["damaged", "Damaged goods"], ["wrong_item", "Wrong item or grade"], ["other", "Something else"]];

function DisputeForm({ order, onClose, onDone }: { order: any; kinds?: string[]; onClose: () => void; onDone: () => void }) {
  const [kind, setKind] = useState("partial");
  const [desc, setDesc] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [busy, setBusy] = useState(false);
  const ref = useRef<HTMLInputElement>(null);
  return (
    <Drawer open title={`Dispute ${order.order_no}`} sub={`${order.stockist} · ${num(order.qty_mt, 1)} MT ${order.item}`} onClose={onClose}
      foot={<><Btn tone="ghost" onClick={onClose}>Cancel</Btn><span className="grow" /><Btn tone="danger" disabled={desc.trim().length < 10 || busy} onClick={async () => {
        const fd = new FormData();
        fd.append("kind", kind); fd.append("description", desc.trim());
        files.forEach((f) => fd.append("files", f));
        setBusy(true);
        try {
          const r = await upload<{ dispute_no: string }>(`/api/v1/buyer/orders/${order.id}/dispute`, fd);
          toast(`Dispute ${r.dispute_no} raised. The stockist and Steel Exchange have been told.`);
          onDone();
        } catch (e) { toast((e as ApiError).message, "bad"); } finally { setBusy(false); }
      }}>Raise dispute</Btn></>}>
      <Group label="What's wrong">
        <div className="choice-list">{KINDS.map(([k, l]) => (
          <label key={k} className={"choice" + (kind === k ? " on" : "")}><input type="radio" name="kind" checked={kind === k} onChange={() => setKind(k)} /> {l}</label>
        ))}</div>
      </Group>
      <Field label="Describe it" hint="At least 10 characters. Quantities, pieces, what you saw at unloading.">
        <textarea className="atext" rows={4} maxLength={4000} value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="Weighbridge showed 23.4 MT against 25 MT invoiced…" />
      </Field>
      <Group label="Evidence (photos, weighbridge slip)">
        <div className="dropzone" onClick={() => ref.current?.click()} role="button" tabIndex={0}>
          <Upload size={18} /><span>{files.length ? files.map((f) => f.name).join(", ") : "Choose files (PDF, JPG or PNG, up to 10)"}</span>
          <input ref={ref} hidden type="file" multiple accept="application/pdf,image/png,image/jpeg" onChange={(e) => setFiles(Array.from(e.target.files ?? []).slice(0, 10))} />
        </div>
      </Group>
      <Note>Steel Exchange reviews both sides and decides. Its decision is final.</Note>
    </Drawer>
  );
}

// ================================================================ disputes

export function Disputes() {
  const d = useLoad<any[]>("/api/v1/buyer/disputes");
  const [open, setOpen] = useOpenParam();
  return (
    <Page title="Disputes">
      <State loading={d.loading && !d.data} error={d.error}>
        <Table rows={d.data ?? []} onRow={(r) => setOpen(r.id)} empty="No disputes" emptyText="Raise one from an order that's been dispatched or delivered." cols={[
          { key: "no", label: "Dispute", render: (r) => <><b>{r.dispute_no}</b><small>{r.order_no}</small></> },
          { key: "st", label: "Stockist", render: (r) => r.stockist },
          { key: "kind", label: "Type", render: (r) => KINDS.find(([k]) => k === r.kind)?.[1] ?? label(r.kind) },
          { key: "at", label: "Raised", render: (r) => when(r.raised_at) },
          { key: "s", label: "Status", render: (r) => r.needs_reply ? <span className="badge bad">Reply needed</span> : <Badge v={r.status} text={r.decision ? `Decided: ${label(r.decision)}` : undefined} /> },
        ]} />
      </State>
      {open && <DisputeDrawer id={open} onClose={() => setOpen(null)} onChange={() => void d.reload()} />}
    </Page>
  );
}

function DisputeDrawer({ id, onClose, onChange }: { id: string; onClose: () => void; onChange: () => void }) {
  const { reload: reloadCtx } = useBuyer();
  const d = useLoad<any>(`/api/v1/buyer/disputes/${id}`);
  const [body, setBody] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const ref = useRef<HTMLInputElement>(null);
  const x = d.data;
  return (
    <Drawer open wide title={x?.dispute_no ?? "Dispute"} sub={x && `${x.order.order_no} · ${x.order.stockist} · ${KINDS.find(([k]) => k === x.kind)?.[1] ?? label(x.kind)}`} onClose={onClose}
      foot={x?.can_reply && <><span className="grow" /><Btn tone="primary" disabled={body.trim().length < 5} onClick={async () => {
        const fd = new FormData();
        fd.append("body", body.trim());
        files.forEach((f) => fd.append("files", f));
        try {
          await upload(`/api/v1/buyer/disputes/${id}/reply`, fd);
          toast("Reply sent to Steel Exchange.");
          setBody(""); setFiles([]); void d.reload(); onChange(); reloadCtx();
        } catch (e) { toast((e as ApiError).message, "bad"); }
      }}>Send reply</Btn></>}>
      <State loading={d.loading && !d.data} error={d.error}>
        {x && (
          <>
            {x.decision ? <Note>Steel Exchange decided: <b>{label(x.decision)}</b>. {x.decision_reason} This decision is final.</Note>
              : x.status === "info_requested" ? <Note tone="warn">Steel Exchange asked for more information. Reply below.</Note> : null}
            <div className="thread">
              {x.messages.map((mm: any, i: number) => (
                <div key={i} className={"msg " + (mm.side === "buyer" ? "stockist" : mm.side === "stockist" ? "buyer" : mm.side)}>
                  <small>{mm.side === "buyer" ? `Us (${mm.by ?? ""})` : mm.side === "stockist" ? x.order.stockist : "Steel Exchange"} · {when(mm.at)}</small>
                  {mm.body}
                  {!!mm.evidence.length && <small>{mm.evidence.map((e: any) => e.name).join(", ")}</small>}
                </div>
              ))}
            </div>
            {x.can_reply && (
              <div style={{ marginTop: 16 }}>
                <Field label="Your reply"><textarea className="atext" rows={4} maxLength={4000} value={body} onChange={(e) => setBody(e.target.value)} /></Field>
                <div className="dropzone" onClick={() => ref.current?.click()} role="button" tabIndex={0}>
                  <Upload size={18} /><span>{files.length ? files.map((f) => f.name).join(", ") : "Attach more evidence (optional)"}</span>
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
