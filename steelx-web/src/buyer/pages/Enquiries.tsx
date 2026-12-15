/* eslint-disable @typescript-eslint/no-explicit-any */
import { ArrowRight, ClipboardList, Plus, Send, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import {
  Badge, Btn, Card, Empty, Field, Note, Page, State, Tabs, act, day, hours, inr, label, num, toast, useDialog, useLoad, useReason, when,
} from "../../admin/kit";
import { api, ApiError } from "../../lib/api";
import { useBuyer } from "../BuyerShell";
import { Group, SERVICES, SVC_LABEL, plusDays, today, useMasters, type Masters } from "./common";

type ItemSummary = {
  id: string; label: string; line_no: number; item: string; spec: Record<string, any>; qty_mt: number; agreed_mt: number; status: string; kind: string;
  open_until: string; hours_left: number; notified: number; quotes: number; to_answer: number; lowest: number | null; agreed: number;
};
type Enq = {
  id: string | null; enquiry_no: string; kind: string; status: string; address: string | null; city: string | null; state?: string | null;
  delivery_warehouse_id?: string | null; required_by: string | null; open_hours?: number | null; services_wanted: string[]; note?: string | null;
  lines?: Line[]; version?: number; created_at?: string; submitted_at: string | null; closed_at?: string | null; close_reason?: string | null;
  stockist?: string | null; items?: ItemSummary[]; legacy?: boolean;
};
type Line = { item_id: string; qty: number | string; unit: string; grade: string | null; rule_mode: string; brand_ids: string[]; note: string | null };

const poss = (n: string) => (n.endsWith("s") ? `${n}'` : `${n}'s`);
const RULES: [string, string][] = [["any", "Any make"], ["preferred", "Preferred makes"], ["exclude", "Not these makes"], ["only", "Only these makes"]];

// ================================================================ list

export default function Enquiries() {
  const { ctx } = useBuyer();
  const [tab, setTab] = useState<"open" | "drafts" | "closed">("open");
  const e = useLoad<Enq[]>(`/api/v1/buyer/enquiries?tab=${tab}`);
  return (
    <Page title="Enquiries & quotes" actions={ctx?.can.post && ctx.verified && <Link className="btn btn-primary sm" to="/buyer/enquiries/new"><Plus size={15} /> New enquiry</Link>}>
      <Tabs tabs={[["open", "Open", ctx?.counts.enquiries], ["drafts", "Drafts"], ["closed", "Closed"]]} value={tab} onChange={setTab} />
      <State loading={e.loading && !e.data} error={e.error}>
        {e.data?.length ? (
          tab === "drafts" ? (
            <div className="card">
              <div className="item-rows">
                {e.data.map((x) => (
                  <Link key={x.id} to={`/buyer/enquiries/${x.id}`} className="item-row">
                    <span><b>{x.enquiry_no}</b><small>{x.lines?.length ?? 0} item{x.lines?.length === 1 ? "" : "s"} · {x.address ?? "No address yet"}</small></span>
                    <span className="num">{x.required_by ? <>{day(x.required_by)}<small>needed by</small></> : "—"}</span>
                    <span className="num">{when(x.created_at)}<small>started</small></span>
                    <span /><span /><ArrowRight size={16} />
                  </Link>
                ))}
              </div>
            </div>
          ) : e.data.map((x) => <EnquiryCard key={x.id ?? x.enquiry_no} e={x} />)
        ) : (
          <Empty icon={ClipboardList} title={tab === "open" ? "No open enquiries" : tab === "drafts" ? "No drafts" : "Nothing closed yet"}
            text={tab === "open" ? "Post an enquiry and every stockist dealing in the item can quote." : undefined}
            action={tab !== "closed" && ctx?.can.post && ctx.verified ? <Link className="btn btn-primary sm" to="/buyer/enquiries/new">New enquiry</Link> : undefined} />
        )}
      </State>
    </Page>
  );
}

function ItemRows({ items }: { items: ItemSummary[] }) {
  return (
    <div className="item-rows">
      {items.map((i) => (
        <Link key={i.id} to={`/buyer/items/${i.id}`} className="item-row">
          <span><b>{i.item}</b><small>Item {i.line_no} · {num(i.qty_mt, 1)} MT{i.agreed_mt > 0 ? ` · ${num(i.agreed_mt, 1)} MT agreed` : ""}</small></span>
          <span className="num">{i.quotes}<small>{i.kind === "direct" ? "reply" : `quotes from ${i.notified} asked`}</small></span>
          <span className="num keep">{i.to_answer ? <span className="badge warn">{i.to_answer} to answer</span> : <span className="muted">—</span>}</span>
          <span className="num">{i.lowest !== null ? <>{inr(i.lowest)}<small>lowest offer / MT</small></> : <span className="muted">—</span>}</span>
          <span className="num">{i.status === "open" ? <>{hours(Math.max(0, Math.round(i.hours_left)))}<small>left</small></> : <Badge v={i.status} />}</span>
          <ArrowRight size={16} />
        </Link>
      ))}
    </div>
  );
}

function EnquiryCard({ e }: { e: Enq }) {
  return (
    <div className="card enq-card" style={{ marginBottom: 14 }}>
      <header className="card-head">
        <div><h3>{e.id ? <Link to={`/buyer/enquiries/${e.id}`}>{e.enquiry_no}</Link> : e.enquiry_no}
          <small>{e.kind === "direct" ? `Asked ${e.stockist ?? "one stockist"}` : "Posted to all"} · {e.city ?? ""}{e.required_by ? ` · needed by ${day(e.required_by)}` : ""}</small></h3></div>
        {e.status === "closed" && <Badge v="closed" />}
      </header>
      <ItemRows items={e.items ?? []} />
    </div>
  );
}

// ================================================================ one enquiry: the cart (draft) or its items (submitted)

export function EnquiryPage() {
  const { id } = useParams();
  const isNew = id === "new" || !id;
  const e = useLoad<Enq>(isNew ? null : `/api/v1/buyer/enquiries/${id}`);
  if (isNew) return <Cart />;
  if (e.error) return <Page title="Enquiry"><State loading={false} error={e.error}><span /></State></Page>;
  if (!e.data) return <Page title="Enquiry"><State loading error={null}><span /></State></Page>;
  return e.data.status === "draft" ? <Cart key={e.data.id} draft={e.data} onSubmitted={() => void e.reload()} /> : <Submitted e={e.data} reload={() => void e.reload()} />;
}

function Submitted({ e, reload }: { e: Enq; reload: () => void }) {
  const { ctx, reload: reloadCtx } = useBuyer();
  const { ask, node } = useReason();
  const open = e.status === "submitted" && (e.items ?? []).some((i) => i.status === "open");
  return (
    <Page title={e.enquiry_no} crumbs={[["Enquiries & quotes", "/buyer/enquiries"], [e.enquiry_no]]}
      actions={ctx?.can.post && open && <Btn tone="danger" onClick={async () => {
        const reason = await ask(`Close ${e.enquiry_no}`, { chips: ["Bought elsewhere", "Requirement changed", "Rates too high"], confirm: "Close enquiry", danger: true,
          impact: "Every open item closes and stockists can't quote any more. Agreed items and deals stay as they are." });
        if (reason) {
          const r = await act<{ closed_items: number }>("POST", `/api/v1/buyer/enquiries/${e.id}/close`, { reason }, "");
          if (r) { toast(`${e.enquiry_no} closed (${r.closed_items} item${r.closed_items === 1 ? "" : "s"}).`); reload(); reloadCtx(); }
        }
      }}>Close enquiry</Btn>}>
      <div className="stat-strip slim">
        <div><span>Sent</span><b>{when(e.submitted_at)}</b></div>
        <div><span>Deliver to</span><b>{e.address ?? "—"}</b></div>
        <div><span>Needed by</span><b>{day(e.required_by)}</b></div>
        <div><span>Services wanted</span><b>{e.services_wanted.length ? e.services_wanted.map((s) => SVC_LABEL[s] ?? s).join(", ") : "None (ex-warehouse)"}</b></div>
      </div>
      {e.status === "closed" && <Note>Closed {when(e.closed_at)}{e.close_reason ? `: ${e.close_reason}` : ""}.</Note>}
      <Card title="Items"><ItemRows items={e.items ?? []} /></Card>
      {node}
    </Page>
  );
}

const blankLine = (): Line => ({ item_id: "", qty: "", unit: "MT", grade: null, rule_mode: "any", brand_ids: [], note: null });

function Cart({ draft, onSubmitted }: { draft?: Enq; onSubmitted?: () => void }) {
  const nav = useNavigate();
  const { reload: reloadCtx } = useBuyer();
  const m = useMasters();
  const dlg = useDialog();
  const [id, setId] = useState<string | null>(draft?.id ?? null);
  const [version, setVersion] = useState<number | undefined>(draft?.version);
  const [f, setF] = useState({
    delivery_warehouse_id: draft?.delivery_warehouse_id ?? "", required_by: draft?.required_by ?? plusDays(10), open_hours: draft?.open_hours ?? 72,
    services_wanted: draft?.services_wanted ?? ["transport"], note: draft?.note ?? "",
  });
  const [lines, setLines] = useState<Line[]>(draft?.lines?.length ? draft.lines.map((l) => ({ ...blankLine(), ...l })) : [blankLine()]);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!draft && m.data && !f.delivery_warehouse_id && m.data.addresses[0]) setF((x) => ({ ...x, delivery_warehouse_id: m.data!.addresses[0].id, open_hours: m.data!.open_days * 24 }));
  }, [m.data, draft, f.delivery_warehouse_id]);
  const no = draft?.enquiry_no ?? "New enquiry";

  const body = () => ({
    delivery_warehouse_id: f.delivery_warehouse_id || null, required_by: f.required_by || null, open_hours: Number(f.open_hours) || null,
    services_wanted: f.services_wanted, note: f.note || null, version,
    lines: lines.filter((l) => l.item_id).map((l) => ({ ...l, qty: Number(l.qty) || 0.0001, grade: l.grade || null, note: l.note || null,
      brand_ids: l.rule_mode === "any" ? [] : l.brand_ids })),
  });
  const save = async (go = true): Promise<string | null> => {
    setErr(null);
    try {
      const r = id ? await api<Enq>("PUT", `/api/v1/buyer/enquiries/${id}`, body()) : await api<Enq>("POST", "/api/v1/buyer/enquiries", body());
      setId(r.id); setVersion(r.version);
      if (!id && go) nav(`/buyer/enquiries/${r.id}`, { replace: true });
      return r.id;
    } catch (e) {
      const a = e as ApiError;
      setErr(a.body?.code === "changed" ? "Someone else changed this draft. Reload the page to see their version." : a.message);
      return null;
    }
  };
  const submit = async () => {
    setBusy(true);
    try {
      const eid = await save(false);
      if (!eid) return;
      const r = await api<{ enquiry_no: string; items: number; stockists_notified: number }>("POST", `/api/v1/buyer/enquiries/${eid}/submit`);
      toast(`${r.enquiry_no} sent: ${r.items} item${r.items === 1 ? "" : "s"}, ${r.stockists_notified} stockist notifications.`);
      reloadCtx();
      if (onSubmitted) onSubmitted(); else nav(`/buyer/enquiries/${eid}`, { replace: true });
    } catch (e) {
      setErr((e as ApiError).message);
    } finally { setBusy(false); }
  };
  const setLine = (i: number, patch: Partial<Line>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const required = f.required_by ? new Date(f.required_by + "T23:59:00") : null;
  const openEnds = new Date(Date.now() + Number(f.open_hours) * 3600e3);
  const tooLong = required && openEnds > required;

  return (
    <Page title={no} crumbs={[["Enquiries & quotes", "/buyer/enquiries"], [no]]}
      actions={<>
        {id && <Btn tone="danger" icon={Trash2} onClick={async () => {
          if (await dlg.confirm("Delete this draft", "It hasn't been sent to anyone. This can't be undone.", { confirm: "Delete draft", danger: true })
            && await act("DELETE", `/api/v1/buyer/enquiries/${id}`, undefined, "Draft deleted.")) nav("/buyer/enquiries");
        }}>Delete draft</Btn>}
        <Btn onClick={async () => { if (await save()) toast("Draft saved. Only your company can see it."); }}>Save draft</Btn>
        <Btn tone="primary" icon={Send} disabled={busy} onClick={submit}>Send to stockists</Btn>
      </>}>
      <State loading={m.loading && !m.data} error={m.error}>
        {m.data && <>
          {err && <Note tone="bad">{err}</Note>}
          <Card title="Delivery" pad>
            <div className="grid3">
              <Field label="Deliver to">
                <select className="aselect" value={f.delivery_warehouse_id} onChange={(e) => setF({ ...f, delivery_warehouse_id: e.target.value })}>
                  <option value="">Choose a delivery address</option>
                  {m.data.addresses.map((a) => <option key={a.id} value={a.id}>{a.name}, {a.city}</option>)}
                </select>
              </Field>
              <Field label="Needed by"><input className="ainput" type="date" min={today()} value={f.required_by} onChange={(e) => setF({ ...f, required_by: e.target.value })} /></Field>
              <Field label="Collect quotes for" hint={tooLong ? "Must end before the needed-by date." : `Until ${openEnds.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}`}>
                <select className="aselect" value={f.open_hours} onChange={(e) => setF({ ...f, open_hours: Number(e.target.value) })}>
                  {[12, 24, 48, 72, 96, 120, 168].map((h) => <option key={h} value={h}>{hours(h)}</option>)}
                </select>
              </Field>
            </div>
            <Group label="Services you'd like priced (per MT)">
              <div className="brand-chips">{SERVICES.map(([k, l]) => <button key={k} type="button" className={f.services_wanted.includes(k) ? "on" : ""} aria-pressed={f.services_wanted.includes(k)}
                onClick={() => setF({ ...f, services_wanted: f.services_wanted.includes(k) ? f.services_wanted.filter((x) => x !== k) : [...f.services_wanted, k] })}>{l}</button>)}</div>
            </Group>
            <Field label="Note for stockists (optional)"><input className="ainput" maxLength={1000} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })}
              placeholder="Site timings, unloading access, test certificates needed…" /></Field>
          </Card>

          <Card title={`Items (${lines.length})`} actions={lines.length < 20 && <Btn icon={Plus} onClick={() => setLines([...lines, blankLine()])}>Add item</Btn>}>
            {lines.map((l, i) => <CartLine key={i} n={i + 1} l={l} m={m.data!} onChange={(p) => setLine(i, p)} onRemove={lines.length > 1 ? () => setLines(lines.filter((_, j) => j !== i)) : undefined} />)}
          </Card>
          <Note>Each item goes to every verified stockist dealing in it whose minimum order fits. Stockists see your company name, city and quantity; prices they quote are per MT, ex-warehouse and before GST.</Note>
        </>}
      </State>
      {dlg.node}
    </Page>
  );
}

function CartLine({ n, l, m, onChange, onRemove }: { n: number; l: Line; m: Masters; onChange: (p: Partial<Line>) => void; onRemove?: () => void }) {
  const q = Number(l.qty);
  const mt = l.unit === "KG" ? q / 1000 : q;
  return (
    <div className="cart-line">
      <span className="line-no">Item {n}</span>
      <Field label="Product">
        <select className="aselect" value={l.item_id} onChange={(e) => onChange({ item_id: e.target.value })}>
          <option value="">Choose a product</option>
          {m.items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
        </select>
      </Field>
      <Field label="Quantity" hint={l.unit === "KG" && q > 0 ? `= ${num(mt, 3)} MT` : undefined}>
        <input className="ainput" type="number" min={0} step="any" value={l.qty} onChange={(e) => onChange({ qty: e.target.value })} />
      </Field>
      <Field label="Unit"><select className="aselect" value={l.unit} onChange={(e) => onChange({ unit: e.target.value })}><option>MT</option><option>KG</option></select></Field>
      <Field label="Make"><select className="aselect" value={l.rule_mode} onChange={(e) => onChange({ rule_mode: e.target.value })}>{RULES.map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
      {onRemove ? <Btn tone="ghost" icon={Trash2} title={`Remove item ${n}`} onClick={onRemove} /> : <span />}
      {l.rule_mode !== "any" && (
        <div className="brands">
          <Group label={l.rule_mode === "exclude" ? "Makes you don't want" : l.rule_mode === "only" ? "Only accept these makes" : "Makes you prefer"}>
            <div className="brand-chips">{m.brands.map((b) => <button key={b.id} type="button" className={l.brand_ids.includes(b.id) ? "on" : ""} aria-pressed={l.brand_ids.includes(b.id)}
              onClick={() => onChange({ brand_ids: l.brand_ids.includes(b.id) ? l.brand_ids.filter((x) => x !== b.id) : [...l.brand_ids, b.id] })}>{b.name}</button>)}</div>
          </Group>
        </div>
      )}
      {q > 0 && mt < 0.1 && <div className="brands"><Note tone="warn">The smallest quantity is 0.1 MT (100 kg).</Note></div>}
    </div>
  );
}

// ================================================================ one item: compare quotes, counter, accept, decline

type Thread = {
  stockist_id: string; stockist: string; city: string | null; state: "offer" | "waiting_stockist" | "expired" | "agreed" | "declined";
  offer: any; services: Record<string, any> | null; lowest: boolean; breakup: any; history: any[];
};

export function ItemPage() {
  const { rid } = useParams();
  const { ctx, reload: reloadCtx } = useBuyer();
  const p = useLoad<any>(`/api/v1/buyer/items/${rid}`);
  const { ask, node } = useReason();
  const dlg = useDialog();
  const [counter, setCounter] = useState<Thread | null>(null);
  const [accepting, setAccepting] = useState<Thread | null>(null);
  const x = p.data;
  const after = () => { void p.reload(); reloadCtx(); };
  const order = (t: Thread) => ({ offer: 0, waiting_stockist: 1, agreed: 2, expired: 3, declined: 4 }[t.state]);
  const threads: Thread[] = x ? [...x.threads].sort((a: Thread, b: Thread) => order(a) - order(b) || (a.offer?.rate ?? 9e9) - (b.offer?.rate ?? 9e9)) : [];
  // lowest live stockist price: offers waiting on us and offers we've countered
  const live = threads.filter((t) => ["offer", "waiting_stockist"].includes(t.state) && t.offer);
  const low = live.length > 1 ? Math.min(...live.map((t) => t.offer.rate)) : null;
  return (
    <Page title={x?.label ?? "Item"} crumbs={[["Enquiries & quotes", "/buyer/enquiries"], ...(x?.enquiry_id ? [[x.label.split(" · ")[0], `/buyer/enquiries/${x.enquiry_id}`] as [string, string]] : []), [x ? `Item ${x.label.split("item ")[1] ?? ""}` : "Item"]]}
      actions={x?.can.manage && <>
        {x.kind === "direct" && <Btn onClick={async () => {
          if (await dlg.confirm("Send to every stockist", `${x.stockist ?? "The stockist"} can still reply. Every verified stockist dealing in ${x.item} will also see it.`, { confirm: "Send to all" })) {
            const r = await act<{ stockists_notified: number }>("POST", `/api/v1/buyer/items/${x.id}/post-to-all`, undefined, "");
            if (r) { toast(`Sent to ${r.stockists_notified} stockists.`); after(); }
          }
        }}>Send to all stockists</Btn>}
        <Btn onClick={async () => {
          const h = await dlg.prompt("Keep collecting quotes longer", "Extra hours", "24", { confirm: "Extend", text: `Must still end before ${day(x.required_by)}.` });
          if (h && await act("POST", `/api/v1/buyer/items/${x.id}/extend`, { hours: Number(h) }, "Extended.")) after();
        }}>Extend</Btn>
        <Btn tone="danger" onClick={async () => {
          const reason = await ask(`Close ${x.label}`, { chips: ["Bought elsewhere", "Requirement changed", "Rates too high"], confirm: "Close item", danger: true,
            impact: "Stockists can't quote on this item any more. Deals already agreed stay." });
          if (reason && await act("POST", `/api/v1/buyer/items/${x.id}/close`, { reason }, "Item closed.")) after();
        }}>Close item</Btn>
      </>}>
      <State loading={p.loading && !p.data} error={p.error}>
        {x && <>
          {x.suggest_post_to_all && <Note tone="warn">{x.stockist ?? "The stockist"} hasn't replied yet. You can send this request to every stockist dealing in {x.item}.</Note>}
          <div className="stat-strip slim">
            <div><span>Item</span><b>{x.item}</b></div>
            <div><span>Quantity</span><b>{num(x.qty_mt, 1)} MT</b>{x.spec?.unit === "KG" && <small className="muted"> asked in kg</small>}</div>
            <div><span>Agreed so far</span><b>{num(x.agreed_mt, 1)} MT</b></div>
            <div><span>{x.status === "open" ? "Quotes close in" : "Status"}</span><b>{x.status === "open" ? hours(Math.max(0, Math.round(x.hours_left))) : label(x.status)}</b></div>
            <div><span>Needed by</span><b>{day(x.required_by)}</b></div>
            <div><span>Deliver to</span><b>{x.city}</b></div>
            <div><span>Make</span><b>{x.manufacturer_rule.mode === "any" ? "Any" : `${label(x.manufacturer_rule.mode)}: ${x.manufacturer_rule.brands.join(", ")}`}</b></div>
          </div>
          {!!x.deals.length && <Note>Deals from this item: {x.deals.map((d: any) => `${d.deal_no} (${num(d.qty_mt, 1)} MT at ${inr(d.rate)}, ${label(d.status)})`).join("; ")}. <Link to="/buyer/deals">Open deal approvals</Link></Note>}
          {!x.can.negotiate && x.status === "open" && x.remaining_mt > 0 && !ctx?.can.negotiate && <Note>You can see quotes but not answer them.</Note>}

          {threads.length ? (
            <div className="quote-grid">
              {threads.map((t) => <QuoteCard key={t.stockist_id} t={t} x={x} lowest={low !== null && ["offer", "waiting_stockist"].includes(t.state) && t.offer?.rate === low} onCounter={() => setCounter(t)} onAccept={() => setAccepting(t)} onDecline={async () => {
                const reason = await ask(`Decline ${poss(t.stockist)} offer`, { chips: ["Rate too high", "Make not acceptable", "Bought elsewhere"], confirm: "Decline offer", danger: true,
                  impact: "This ends the negotiation with this stockist for this item." });
                if (reason && await act("POST", `/api/v1/buyer/items/${x.id}/decline`, { quote_id: t.offer.id, reason }, "Offer declined.")) after();
              }} />)}
            </div>
          ) : <Empty title="No quotes yet" text={`${x.notified} stockist${x.notified === 1 ? " was" : "s were"} asked. You'll get a notification when one quotes.`} />}
        </>}
      </State>
      {counter && x && <CounterModal t={counter} x={x} onClose={() => setCounter(null)} onDone={() => { setCounter(null); after(); }} />}
      {accepting && x && <AcceptModal t={accepting} x={x} onClose={() => setAccepting(null)} onDone={() => { setAccepting(null); after(); }} />}
      {node}{dlg.node}
    </Page>
  );
}

const STATE_TEXT: Record<string, [string, string]> = {
  offer: ["Your turn", "warn"], waiting_stockist: ["Waiting for stockist", "info"], expired: ["Offer expired", "quiet"], agreed: ["Agreed", "good"], declined: ["Declined", "quiet"],
};

function QuoteCard({ t, x, lowest, onCounter, onAccept, onDecline }: { t: Thread; x: any; lowest: boolean; onCounter: () => void; onAccept: () => void; onDecline: () => void }) {
  const o = t.offer;
  const mine = t.history.length ? t.history[t.history.length - 1] : null;
  const [st, tone] = STATE_TEXT[t.state];
  const canAct = x.can.negotiate && t.state === "offer";
  return (
    <article className={"quote" + (lowest ? " best" : "")}>
      <div className="quote-head">
        <div className="grow"><h3>{t.stockist}</h3><small>{[o?.warehouse, o?.city ?? t.city].filter(Boolean).join(", ")}{o?.brand ? ` · ${o.brand}` : ""}</small></div>
        {lowest && <span className="badge good">Lowest</span>}
        <span className={"badge " + tone}>{st}</span>
      </div>
      {o && <div className="quote-rate"><b>{inr(o.rate)}</b><span>/MT · {num(o.qty_mt, 1)} MT</span></div>}
      {t.state === "waiting_stockist" && mine?.side === "buyer" && (
        <Note>You countered {inr(mine.rate)}/MT for {num(mine.qty_mt, 1)} MT{mine.credit_days ? `, ${mine.credit_days} credit days` : ""} on {when(mine.at)}. Waiting for their reply.</Note>
      )}
      {o && <div className="kv-inline">
        <span><small>Credit days</small>{o.credit_days ?? "—"}</span>
        <span><small>Valid until</small>{when(o.valid_until)}</span>
        {o.quoted_incl_gst !== null && <span><small>They said incl. GST</small>{inr(o.quoted_incl_gst)}</span>}
        {o.terms && <span><small>Terms</small>{o.terms}</span>}
      </div>}
      {t.breakup && <BreakupMini b={t.breakup} />}
      {t.history.length > 1 && (
        <details className="history">
          <summary>{t.history.length} steps in this negotiation</summary>
          {t.history.map((h: any) => (
            <div key={h.id} className={h.side}><span>{when(h.at)}</span><span>{h.side === "buyer" ? "You" : t.stockist}: {label(h.action)}</span><b>{inr(h.rate)}</b><span>{num(h.qty_mt, 1)} MT</span></div>
          ))}
        </details>
      )}
      {canAct && (
        <div className="quote-foot">
          <Btn tone="primary" onClick={onAccept}>Accept</Btn>
          <Btn onClick={onCounter}>Counter</Btn>
          <span className="grow" />
          <Btn tone="ghost" onClick={onDecline}>Decline</Btn>
        </div>
      )}
    </article>
  );
}

function BreakupMini({ b }: { b: any }) {
  return (
    <div className="breakup">
      <div><span>Metal</span><b>{inr(b.metal)}</b></div>
      {b.services.map((s: any) => <div key={s.service}><span>{s.label} {s.mode === "free" ? "(free)" : `₹${s.rate}/MT`}</span><b>{inr(s.amount)}</b></div>)}
      <div><span>GST {b.gst_pct}%</span><b>{inr(b.gst)}</b></div>
      <div className="total"><span>Total with all services</span><b>{inr(b.total)}</b></div>
    </div>
  );
}

function CounterModal({ t, x, onClose, onDone }: { t: Thread; x: any; onClose: () => void; onDone: () => void }) {
  const o = t.offer;
  const [f, setF] = useState({ rate: String(Math.round(o.rate * 0.99 / 50) * 50), qty_mt: String(o.qty_mt), credit_days: o.credit_days ? String(o.credit_days) : "", terms: "" });
  const rate = Number(f.rate);
  const qty = Number(f.qty_mt);
  const ok = rate > 0 && qty > 0 && qty <= x.remaining_mt;
  return (
    <div className="scrim center-scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal="true" aria-label={`Counter ${t.stockist}`}>
        <h2>Counter {t.stockist}</h2>
        <p className="lead">They offered {inr(o.rate)}/MT for {num(o.qty_mt, 1)} MT. A counter changes the metal rate, quantity and credit days; services stay as they priced them.</p>
        <div className="grid2">
          <Field label="Your rate per MT (₹)" hint={rate && o.rate ? `${((rate / o.rate - 1) * 100).toFixed(1)}% vs their offer` : undefined}>
            <input className="ainput" type="number" min={1} step="50" value={f.rate} onChange={(e) => setF({ ...f, rate: e.target.value })} autoFocus /></Field>
          <Field label="Quantity (MT)" hint={`Up to ${num(x.remaining_mt, 1)} MT not yet agreed`}>
            <input className="ainput" type="number" min={0.1} step="0.5" value={f.qty_mt} onChange={(e) => setF({ ...f, qty_mt: e.target.value })} /></Field>
          <Field label="Credit days (optional)"><input className="ainput" type="number" min={0} max={180} value={f.credit_days} onChange={(e) => setF({ ...f, credit_days: e.target.value })} /></Field>
          <Field label="Message (optional)"><input className="ainput" maxLength={255} value={f.terms} onChange={(e) => setF({ ...f, terms: e.target.value })} /></Field>
        </div>
        <div className="modal-actions">
          <button className="btn btn-quiet sm" onClick={onClose}>Cancel</button>
          <Btn tone="primary" disabled={!ok} onClick={async () => {
            if (await act("POST", `/api/v1/buyer/items/${x.id}/counter`, { quote_id: o.id, rate, qty_mt: qty, credit_days: f.credit_days ? Number(f.credit_days) : null, terms: f.terms || null },
              `Counter sent to ${t.stockist}.`)) onDone();
          }}>Send counter</Btn>
        </div>
      </div>
    </div>
  );
}

function AcceptModal({ t, x, onClose, onDone }: { t: Thread; x: any; onClose: () => void; onDone: () => void }) {
  const { ctx } = useBuyer();
  const o = t.offer;
  const offered = Object.entries(t.services ?? {}).filter(([, s]: any) => ["free", "per_mt"].includes(s.mode)).map(([k]) => k);
  const [keep, setKeep] = useState<string[]>(offered.filter((k) => x.services_wanted.includes(k) || t.services![k].mode === "free"));
  const qty = Math.min(o.qty_mt, x.remaining_mt);
  const metal = o.rate * qty;
  const svc = keep.map((k) => ({ k, amt: t.services![k].mode === "per_mt" ? t.services![k].rate * qty : 0 }));
  const taxable = metal + svc.reduce((a, s) => a + s.amt, 0);
  const gst = Math.round(taxable * x.gst_pct) / 100;
  return (
    <div className="scrim center-scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal wide" role="dialog" aria-modal="true" aria-label={`Accept the offer from ${t.stockist}`}>
        <h2>Accept {poss(t.stockist)} offer</h2>
        <p className="lead">{num(qty, 1)} MT of {x.item}{o.brand ? ` (${o.brand})` : ""} at {inr(o.rate)}/MT, from {o.warehouse ?? "their warehouse"}. Untick a service to arrange it yourself.</p>
        <div className="choice-list">
          {offered.length ? offered.map((k) => (
            <label key={k} className={"choice" + (keep.includes(k) ? " on" : "")}>
              <input type="checkbox" checked={keep.includes(k)} onChange={(e) => setKeep(e.target.checked ? [...keep, k] : keep.filter((z) => z !== k))} />
              <span>{SVC_LABEL[k] ?? k} <small className="muted">{t.services![k].mode === "free" ? "free" : `₹${t.services![k].rate}/MT`}</small></span>
            </label>
          )) : <p className="muted small">No services offered: ex-warehouse, you collect.</p>}
        </div>
        <div className="breakup">
          <div><span>Metal</span><b>{inr(metal)}</b></div>
          {svc.map((s) => <div key={s.k}><span>{SVC_LABEL[s.k] ?? s.k}</span><b>{inr(s.amt)}</b></div>)}
          <div><span>Taxable value</span><b>{inr(taxable)}</b></div>
          <div><span>GST {x.gst_pct}%</span><b>{inr(gst)}</b></div>
          <div className="total"><span>Total</span><b>{inr(taxable + gst)}</b></div>
        </div>
        <Note>{ctx?.can.approve ? "Accepting is your approval as Buyer owner. The stockist owner approves next; the stock is held for you meanwhile." : "Your Buyer owner must approve this deal next, then the stockist owner. The stock is held for you meanwhile."}</Note>
        <div className="modal-actions">
          <button className="btn btn-quiet sm" onClick={onClose}>Cancel</button>
          <Btn tone="primary" onClick={async () => {
            const r = await act<{ deal_no: string; buyer_approved: boolean }>("POST", `/api/v1/buyer/items/${x.id}/accept`, { quote_id: o.id, keep_services: keep }, "");
            if (r) { toast(`Deal ${r.deal_no} created.${r.buyer_approved ? " Waiting for the stockist owner." : " Waiting for your Buyer owner."}`); onDone(); }
          }}>Accept and create deal</Btn>
        </div>
      </div>
    </div>
  );
}
