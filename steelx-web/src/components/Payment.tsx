/* eslint-disable @typescript-eslint/no-explicit-any */
// Pay-myself orders: payment terms, the payment status card, and the forms to report / record a payment.
import { FileText, Upload } from "lucide-react";
import { useRef, useState } from "react";

import { Btn, Card, Field, KV, Modal, Note, act, day, inr, useLoad, when } from "../admin/kit";
import { ApiError, upload } from "../lib/api";

export type PayTerms = "advance" | "on_delivery" | "credit";
export const TERM_OPTIONS: [PayTerms, string][] = [
  ["advance", "Full payment before dispatch"], ["on_delivery", "Pay on delivery"], ["credit", "Credit days"],
];

const STATE: Record<string, [string, string]> = {
  due: ["warn", "To pay"], overdue: ["bad", "Overdue"], sent: ["warn", "Paid, waiting for the stockist to confirm"],
  received: ["good", "Received by the stockist"], later: ["quiet", "Pay later"], cancelled: ["quiet", "Cancelled"],
};

export function PayState({ pay, side = "buyer" }: { pay: any; side?: "buyer" | "stockist" }) {
  if (!pay) return <span className="muted">NBFC credit</span>;
  const [tone, text] = STATE[pay.state] ?? ["quiet", pay.state];
  const t = side === "stockist" && pay.state === "sent" ? "Buyer says paid: confirm" : side === "stockist" && pay.state === "due" ? "Buyer to pay" : text;
  return <span className={"badge " + tone}>{t}</span>;
}

/** What's known about a pay-myself order's payment. `proofBase` is the order's API path (for the receipt link). */
export function PaymentCard({ pay, proofBase, side = "buyer" }: { pay: any; proofBase: string; side?: "buyer" | "stockist" }) {
  if (!pay) return null;
  const p = pay.received ?? pay.sent;
  return (
    <div className="pay-card">
      <div className="pay-head"><b>Payment</b><PayState pay={pay} side={side} /></div>
      <KV items={[
        ["Terms", pay.label],
        ["Amount", inr(pay.amount)],
        ["Due", pay.due_at ? when(pay.due_at) : pay.terms === "on_delivery" ? "When the goods are received" : pay.terms === "credit" ? `${pay.credit_days} days after dispatch` : "—"],
        ...(p ? [["Reference", <>{p.reference}<small className="muted"> · paid {p.paid_on ? day(p.paid_on) : when(p.at)}{p.source === "stockist" ? " · recorded by the stockist" : ""}</small></>] as [string, any]] : []),
        ...(p?.has_proof ? [["Receipt", <a target="_blank" rel="noreferrer" href={`${proofBase}/payment-proof?attempt=${p.attempt}`}><FileText size={14} /> Open receipt</a>] as [string, any]] : []),
      ]} />
      {pay.rejected && <Note tone="bad">The stockist didn't receive payment {pay.rejected.reference}: {pay.rejected.error}</Note>}
    </div>
  );
}

/** Buyer owner: report paying the stockist. */
export function PayForm({ order, onClose, onDone }: { order: any; onClose: () => void; onDone: () => void }) {
  const [ref, setRef] = useState("");
  const [on, setOn] = useState(new Date().toISOString().slice(0, 10));
  const [file, setFile] = useState<File | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  return (
    <Modal open title={`Mark ${order.order_no} as paid`} onClose={onClose}>
      <p className="muted">Pay <b>{inr(order.payment.amount)}</b> to {order.stockist} first, then enter the payment details here. The stockist confirms it reached them.</p>
      {err && <Note tone="bad">{err}</Note>}
      <div className="grid2">
        <Field label="UTR / cheque no. / reference"><input className="ainput mono" maxLength={80} value={ref} onChange={(e) => setRef(e.target.value)} autoFocus /></Field>
        <Field label="Paid on"><input className="ainput" type="date" max={new Date().toISOString().slice(0, 10)} value={on} onChange={(e) => setOn(e.target.value)} /></Field>
      </div>
      <Field label="Receipt (optional)" hint="Bank screenshot or PDF, up to 10 MB.">
        <span style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <Btn icon={Upload} onClick={() => input.current?.click()}>{file ? "Change file" : "Attach receipt"}</Btn>
          {file && <small className="muted">{file.name}</small>}
          <input ref={input} type="file" hidden accept="image/png,image/jpeg,application/pdf" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
        </span>
      </Field>
      <div className="modal-actions">
        <button className="btn btn-quiet sm" onClick={onClose}>Cancel</button>
        <Btn tone="primary" disabled={ref.trim().length < 4 || !on || busy} onClick={async () => {
          setErr(null); setBusy(true);
          const fd = new FormData();
          fd.append("reference", ref.trim()); fd.append("paid_on", on);
          if (file) fd.append("proof", file);
          try { await upload(`/api/v1/buyer/orders/${order.id}/paid`, fd); onDone(); } catch (e) { setErr((e as ApiError).message); } finally { setBusy(false); }
        }}>Mark as paid</Btn>
      </div>
    </Modal>
  );
}

/** Stockist: record money received that the buyer didn't report (cash, cheque, a transfer). */
export function RecordPaymentForm({ order, onClose, onDone }: { order: any; onClose: () => void; onDone: () => void }) {
  const [ref, setRef] = useState("");
  const [on, setOn] = useState(new Date().toISOString().slice(0, 10));
  return (
    <Modal open title={`Payment received for ${order.order_no}`} onClose={onClose}>
      <p className="muted">Record <b>{inr(order.value)}</b> received from {order.buyer}. Use this when the buyer paid but didn't mark it paid.</p>
      <div className="grid2">
        <Field label="UTR / cheque no." hint={'Type "Cash" for cash.'}><input className="ainput mono" maxLength={80} value={ref} onChange={(e) => setRef(e.target.value)} autoFocus /></Field>
        <Field label="Received on"><input className="ainput" type="date" max={new Date().toISOString().slice(0, 10)} value={on} onChange={(e) => setOn(e.target.value)} /></Field>
      </div>
      <div className="modal-actions">
        <button className="btn btn-quiet sm" onClick={onClose}>Cancel</button>
        <Btn tone="primary" disabled={ref.trim().length < 3} onClick={async () => {
          if (await act("POST", `/api/v1/stockist/orders/${order.id}/confirm-payment`, { reference: ref.trim(), paid_on: on }, "Payment recorded.")) onDone();
        }}>Record payment</Btn>
      </div>
    </Modal>
  );
}

/** Stockist: choose payment terms (company default, or on a quote). */
export function TermsPicker({ terms, days, onChange }: { terms: PayTerms; days: number | null; onChange: (t: PayTerms, d: number | null) => void }) {
  return (
    <div className="grid2">
      <Field label="Payment terms">
        <select className="aselect" value={terms} onChange={(e) => onChange(e.target.value as PayTerms, e.target.value === "credit" ? (days ?? 30) : null)}>
          {TERM_OPTIONS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
        </select>
      </Field>
      {terms === "credit" ? (
        <Field label="Credit days" hint="Counted from dispatch, 1–180.">
          <input className="ainput" type="number" min={1} max={180} value={days ?? ""} onChange={(e) => onChange("credit", e.target.value ? Number(e.target.value) : null)} />
        </Field>
      ) : <span />}
    </div>
  );
}

/** Buyer: how this purchase will be paid. NBFC credit shows only when the company has it. */
export function PayModePicker({ value, onChange, nbfc, terms }: { value: "self" | "nbfc"; onChange: (v: "self" | "nbfc") => void; nbfc: boolean; terms?: string | null }) {
  return (
    <Field label="How you'll pay" hint={value === "self" ? (terms ? `Stockist's terms: ${terms}.` : "You pay the stockist directly.") : "Your NBFC pays the stockist; you repay in EMIs."}>
      {nbfc ? (
        <select className="aselect" value={value} onChange={(e) => onChange(e.target.value as "self" | "nbfc")}>
          <option value="self">Pay the stockist myself</option>
          <option value="nbfc">NBFC credit</option>
        </select>
      ) : <input className="ainput" readOnly value="Pay the stockist myself" />}
    </Field>
  );
}

/** Stockist company profile: the usual payment terms (Buy at shown price, and the starting point on new quotes). */
export function PayTermsCard({ canEdit }: { canEdit: boolean }) {
  const c = useLoad<{ pay_terms: { terms: PayTerms; credit_days: number | null; label: string } }>("/api/v1/stockist/context");
  const [edit, setEdit] = useState<{ terms: PayTerms; days: number | null } | null>(null);
  const cur = c.data?.pay_terms;
  return (
    <Card title="Payment terms" pad actions={canEdit && cur && !edit && <Btn size="xs" onClick={() => setEdit({ terms: cur.terms, days: cur.credit_days })}>Change</Btn>}>
      {!edit ? (
        <p>{cur ? <><b>{cur.label}</b><br /><small className="muted">Used when a buyer pays you directly and buys at your shown price. New quotes start with these terms; you can change them on each quote.</small></> : "…"}</p>
      ) : (
        <>
          <TermsPicker terms={edit.terms} days={edit.days} onChange={(t, d) => setEdit({ terms: t, days: d })} />
          <p className="muted small">Deals already agreed keep their terms.</p>
          <div className="row-actions">
            <Btn tone="primary" disabled={edit.terms === "credit" && !(edit.days && edit.days >= 1 && edit.days <= 180)} onClick={async () => {
              if (await act("PUT", "/api/v1/stockist/payment-terms", { terms: edit.terms, credit_days: edit.terms === "credit" ? edit.days : null }, "Payment terms saved.")) {
                setEdit(null); void c.reload();
              }
            }}>Save</Btn>
            <Btn tone="ghost" onClick={() => setEdit(null)}>Cancel</Btn>
          </div>
        </>
      )}
    </Card>
  );
}
