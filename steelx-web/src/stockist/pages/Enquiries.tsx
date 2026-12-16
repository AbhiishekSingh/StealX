/* eslint-disable @typescript-eslint/no-explicit-any */
import { ArrowLeft, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";

import { Badge, Btn, Card, Empty, Field, KV, Note, Page, State, Table, Tabs, Toggle, act, ago, day, hours, inr, label, num, useLoad, when } from "../../admin/kit";
import { useStockist } from "../StockistShell";
import { svcText } from "./Warehouses";
import { PayTerms, TermsPicker } from "../../components/Payment";

type Req = {
  id: string; label: string; kind: string; buyer: string; item: string; spec: Record<string, string>; qty_mt: number; city: string; state: string;
  address: string | null; required_by: string | null; open_until: string; hours_left: number | null; status: string; services_wanted: string[];
  note: string | null; manufacturer_rule: { mode: string; brands: string[] }; my_state: string; last: any; in_stock_mt: number; had_recently: boolean;
};
const STATE_TEXT: Record<string, [string, string]> = {
  none: ["info", "No quote yet"], my_turn: ["bad", "Buyer countered: your turn"], waiting_buyer: ["warn", "With the buyer"],
  expired: ["quiet", "Your quote expired"], agreed: ["good", "Agreed"], declined: ["quiet", "Declined"],
};
const SVC_LABEL: Record<string, string> = { loading: "Loading", transport: "Transport", unloading: "Unloading" };

export function ruleText(r: Req["manufacturer_rule"]) {
  if (!r || r.mode === "any" || !r.brands.length) return "Any manufacturer";
  return { preferred: "Preferred: ", exclude: "Not: ", only: "Only: " }[r.mode as "preferred"] + r.brands.join(", ");
}

export default function Enquiries() {
  const loc = useLocation();
  const nav = useNavigate();
  const [tab, setTab] = useState(() => new URLSearchParams(loc.search).get("tab") ?? "open");
  const [q, setQ] = useState("");
  const e = useLoad<{ rows: Req[]; counts: Record<string, number> }>(`/api/v1/stockist/enquiries?tab=${tab}`);
  const rows = useMemo(() => (e.data?.rows ?? []).filter((r) => !q || `${r.label} ${r.buyer} ${r.item}`.toLowerCase().includes(q.toLowerCase())), [e.data, q]);
  const c = e.data?.counts ?? {};
  return (
    <Page title="Enquiries & quotes">
      <Tabs tabs={[["open", "Open", c.open], ["direct", "Asked to us", c.direct], ["negotiating", "Negotiating", c.negotiating], ["agreed", "Agreed"], ["closed", "Closed"]]}
        value={tab} onChange={setTab} />
      <div className="filters"><span className="searchbox"><Search size={15} /><input className="ainput" placeholder="Search enquiry, buyer or item" value={q} onChange={(x) => setQ(x.target.value)} /></span></div>
      <State loading={e.loading && !e.data} error={e.error}>
        <Table rows={rows} onRow={(r) => nav(`/stockist/enquiries/${r.id}`)} empty={tab === "open" ? "No open enquiries for your items" : "Nothing here"} cols={[
          { key: "label", label: "Enquiry", render: (r) => <><b>{r.label}</b><small>{r.kind === "direct" ? "Asked only to you" : "Sent to all stockists of this item"}</small></> },
          { key: "buyer", label: "Buyer", render: (r) => <>{r.buyer}<small>{r.city}, {r.state}</small></> },
          { key: "item", label: "Item", render: (r) => <>{r.item}<small>{ruleText(r.manufacturer_rule)}</small></> },
          { key: "qty", label: "Quantity", num: true, render: (r) => `${num(r.qty_mt, 1)} MT` },
          { key: "stock", label: "We have", num: true, render: (r) => r.in_stock_mt ? `${num(r.in_stock_mt, 1)} MT` : <span className="muted">{r.had_recently ? "Had in 6 months" : "None"}</span> },
          { key: "svc", label: "Services asked", render: (r) => r.services_wanted.length ? r.services_wanted.map((s: string) => SVC_LABEL[s]).join(", ") : <span className="muted">Ex-warehouse</span> },
          { key: "left", label: "Time left", num: true, render: (r) => r.status === "open" ? <span className={(r.hours_left ?? 0) < 12 ? "down" : undefined}>{hours(r.hours_left)}</span> : <Badge v={r.status} /> },
          { key: "st", label: "", render: (r) => { const [t, s] = STATE_TEXT[r.my_state]; return <span className={"badge " + t}>{s}</span>; } },
        ]} />
      </State>
    </Page>
  );
}

type Detail = Req & {
  thread: any[]; offer_from: { stock_line_id: string; warehouse_id: string; warehouse: string; city: string; brand_id: string; brand: string; available_mt: number; rate: number;
    rate_updated_at: string | null; status: string; brand_allowed: boolean }[];
  warehouses: { id: string; name: string; city: string; services: Record<string, { mode: string; rate: number | null }> }[];
  can_quote: boolean; gst_pct: number; quote_validity_hours: number; breakup?: any;
};

export function EnquiryPage() {
  const { id } = useParams();
  const { ctx } = useStockist();
  const d = useLoad<Detail>(`/api/v1/stockist/enquiries/${id}`);
  const m = useLoad<{ brands: { id: string; name: string; short: string }[] }>("/api/v1/stockist/masters");
  const x = d.data;
  return (
    <Page title={x?.label ?? "Enquiry"} crumbs={[["Enquiries & quotes", "/stockist/enquiries"], [x?.label ?? "Enquiry"]]}
      actions={<Link to="/stockist/enquiries" className="btn sm btn-quiet"><ArrowLeft size={15} /> All enquiries</Link>}>
      <State loading={d.loading && !d.data} error={d.error}>
        {x && (
          <>
            <Card title={<>{x.item} <span className="muted">· {num(x.qty_mt, 1)} MT</span></>} actions={(() => { const [t, s] = STATE_TEXT[x.my_state]; return <span className={"badge " + t}>{s}</span>; })()}>
              <div className="card-pad">
                <KV items={[
                  ["Buyer", x.buyer], ["Delivery", x.address ?? `${x.city}, ${x.state}`], ["Required by", day(x.required_by)],
                  ["Open until", <>{when(x.open_until)} {x.status === "open" && <small className="muted">({hours(x.hours_left)} left)</small>}</>],
                  ["Specification", [x.spec.product, x.spec.grade, x.spec.size, x.spec.form].filter(Boolean).join(" · ")],
                  ...(((x.spec as any).fields ?? []).length ? [["Buyer's sizes", ((x.spec as any).fields as { key: string; label: string; unit?: string }[])
                    .map((f) => `${f.label} ${(x.spec as any).values?.[f.key]}${f.unit ? ` ${f.unit}` : ""}`).join(" · ")] as [string, string]] : []),
                  ...((x.spec as any).unit && (x.spec as any).unit !== "MT" ? [["Asked as", `${(x.spec as any).qty} ${(x.spec as any).unit === "PCS" ? "pieces" : "kg"} (= ${num(x.qty_mt, 3)} MT)`] as [string, string]] : []),
                  ["Manufacturer", ruleText(x.manufacturer_rule)],
                  ["Services asked", x.services_wanted.length ? x.services_wanted.map((s) => SVC_LABEL[s]).join(", ") : "None: ex-warehouse, buyer collects"],
                  ...(x.note ? [["Buyer's note", x.note] as [string, string]] : []),
                ]} />
              </div>
            </Card>

            <div className="dash">
              <div className="dash-main">
                <Card title="Negotiation">
                  {x.thread.length ? (
                    <div className="thread card-pad">
                      {x.thread.map((t) => (
                        <div key={t.id} className={"msg " + t.side}>
                          <small>{t.side === "stockist" ? "Us" : x.buyer} · {label(t.action)} · {when(t.at)}</small>
                          {t.action === "accept" ? "Accepted" : t.action === "decline" ? "Declined" : (
                            <>
                              <b>{inr(t.rate)}/MT</b> + GST · {num(t.qty_mt, 1)} MT{t.brand ? ` · ${t.brand}` : ""}
                              {t.quoted_incl_gst && <small>Quoted {inr(t.quoted_incl_gst)} incl. GST</small>}
                              {t.services && Object.keys(t.services).length > 0 && <small>{Object.entries(t.services).map(([k, v]: any) => `${SVC_LABEL[k]}: ${svcText(v)}`).join(" · ")}</small>}
                              {(t.pay_label || t.credit_days) && <small>Payment: {t.pay_label ?? `${t.credit_days} credit days`}</small>}
                              {t.valid_until && <small>Valid until {when(t.valid_until)}</small>}
                            </>
                          )}
                        </div>
                      ))}
                    </div>
                  ) : <Empty title="No quotes from you yet" text="Only your own quotes are shown here. Other stockists' quotes are never visible." />}
                </Card>
              </div>
              <aside className="rail">
                {x.can_quote && ctx?.can.quote ? <QuoteForm x={x} brands={m.data?.brands ?? []} onDone={() => void d.reload()} />
                  : <Card title="Quote"><div className="pad muted">{x.status !== "open" ? "This enquiry is closed." : x.my_state === "waiting_buyer" ? "Your offer is with the buyer. You can send another after they reply or it expires." : "You can't quote on this enquiry."}</div></Card>}
              </aside>
            </div>
          </>
        )}
      </State>
    </Page>
  );
}

function QuoteForm({ x, brands, onDone }: { x: Detail; brands: { id: string; name: string; short: string }[]; onDone: () => void }) {
  const counter = x.my_state === "my_turn";
  const last = x.thread[x.thread.length - 1];
  const firstOwn = x.thread.find((t) => t.side === "stockist");
  const lastOwn = [...x.thread].reverse().find((t) => t.side === "stockist");
  const keep = counter && lastOwn && x.warehouses.some((w) => w.id === lastOwn.warehouse_id);
  const [f, setF] = useState({ warehouse_id: keep ? lastOwn.warehouse_id : x.warehouses[0]?.id ?? "", brand_id: keep ? lastOwn.brand_id ?? "" : "", rate: counter ? String(last?.rate ?? "") : "", incl: false,
    qty_mt: String(counter ? last?.qty_mt ?? x.qty_mt : x.qty_mt), valid_hours: String(x.quote_validity_hours), terms: "" });
  const [svc, setSvc] = useState<Record<string, { mode: string; rate: number | null }>>({});
  const { ctx } = useStockist();
  const lastTerms = counter && lastOwn?.pay_terms ? { t: lastOwn.pay_terms as PayTerms, d: lastOwn.credit_days ?? null } : null;
  const [pt, setPt] = useState<{ t: PayTerms; d: number | null }>(lastTerms ?? { t: ctx?.pay_terms?.terms ?? "advance", d: ctx?.pay_terms?.credit_days ?? null });
  const whObj = x.warehouses.find((w) => w.id === f.warehouse_id);
  useEffect(() => { // pre-fill services the buyer asked for from the warehouse's defaults
    if (!whObj) return;
    const next: Record<string, { mode: string; rate: number | null }> = {};
    for (const k of x.services_wanted) {
      const s = whObj.services[k];
      next[k] = s && (s.mode === "free" || s.mode === "per_mt") ? { mode: s.mode, rate: s.rate } : { mode: "not_offered", rate: null };
    }
    setSvc(next);
  }, [f.warehouse_id]); // eslint-disable-line react-hooks/exhaustive-deps
  const allowed = (bid: string) => {
    const r = x.manufacturer_rule;
    const b = brands.find((y) => y.id === bid);
    if (!b || r.mode === "any" || r.mode === "preferred") return true;
    const listed = r.brands.includes(b.short) || r.brands.includes(b.name);
    return r.mode === "only" ? listed : !listed;
  };
  const base = f.incl ? Number(f.rate) / (1 + x.gst_pct / 100) : Number(f.rate);
  const qty = Number(f.qty_mt);
  const svcAmt = Object.values(counter && firstOwn?.services ? firstOwn.services : svc).reduce((a: number, s: any) => a + (s.mode === "per_mt" ? (s.rate ?? 0) * qty : 0), 0);
  const taxable = base * qty + svcAmt;
  const ok = f.warehouse_id && f.brand_id && allowed(f.brand_id) && base > 0 && qty > 0 && qty <= x.qty_mt
    && (pt.t !== "credit" || (!!pt.d && pt.d >= 1 && pt.d <= 180));
  const linesHere = x.offer_from.filter((l) => l.status !== "sold_out");
  return (
    <Card title={counter ? "Counter-offer" : "Send quote"}>
      <div className="card-pad">
        {counter && <Note>Buyer asked {inr(last.rate)}/MT for {num(last.qty_mt, 1)} MT. In a counter only the metal rate and quantity change; services stay as first priced.</Note>}
        {!!linesHere.length && (
          <div className="offer-from">
            <small className="muted">Offer from your stock</small>
            {linesHere.map((l) => (
              <button key={l.stock_line_id} disabled={!l.brand_allowed} className={"offer" + (f.brand_id === l.brand_id && f.warehouse_id === l.warehouse_id ? " on" : "")}
                title={l.brand_allowed ? undefined : "The buyer's manufacturer rule doesn't allow this brand"}
                onClick={() => setF({ ...f, warehouse_id: l.warehouse_id, brand_id: l.brand_id, rate: counter ? f.rate : String(l.rate), incl: false })}>
                <b>Offer {l.brand}</b><span>{l.warehouse} · {num(l.available_mt, 1)} MT · {inr(l.rate)}</span>
                <small>{l.rate_updated_at ? `Rate updated ${ago(l.rate_updated_at)}` : ""}</small>
              </button>
            ))}
          </div>
        )}
        <div className="grid2">
          <Field label="Warehouse"><select className="aselect" value={f.warehouse_id} disabled={counter} onChange={(e) => setF({ ...f, warehouse_id: e.target.value })}>
            {x.warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></Field>
          <Field label="Brand"><select className="aselect" value={f.brand_id} onChange={(e) => setF({ ...f, brand_id: e.target.value })}>
            <option value="">Choose</option>{brands.map((b) => <option key={b.id} value={b.id} disabled={!allowed(b.id)}>{b.name}{allowed(b.id) ? "" : " (not allowed)"}</option>)}</select></Field>
          <Field label={f.incl ? "Rate ₹/MT incl. GST" : "Metal rate ₹/MT"}><input className="ainput" type="number" min={1} value={f.rate} onChange={(e) => setF({ ...f, rate: e.target.value })} /></Field>
          <Field label={`Quantity MT (max ${num(x.qty_mt, 1)})`}><input className="ainput" type="number" min={0.5} step="0.5" max={x.qty_mt} value={f.qty_mt} onChange={(e) => setF({ ...f, qty_mt: e.target.value })} /></Field>
        </div>
        <label className="toggle-row"><Toggle label="Rate includes GST" checked={f.incl} onChange={(v) => setF({ ...f, incl: v })} /><span>My rate includes GST {x.gst_pct}%</span></label>
        {!counter && x.services_wanted.length > 0 && (
          <>
            <h3 className="section-title">Services the buyer asked for</h3>
            {x.services_wanted.map((k) => (
              <div key={k} className="svc-row">
                <span className="grow">{SVC_LABEL[k]}</span>
                <select className="aselect" aria-label={`${SVC_LABEL[k]} pricing`} value={svc[k]?.mode ?? "not_offered"} onChange={(e) => setSvc({ ...svc, [k]: { mode: e.target.value, rate: e.target.value === "per_mt" ? svc[k]?.rate ?? 0 : null } })}>
                  <option value="free">Free</option><option value="per_mt">₹ per MT</option><option value="not_offered">Not offered</option>
                </select>
                {svc[k]?.mode === "per_mt" && <input className="ainput" style={{ width: 100 }} type="number" min={1} aria-label={`${SVC_LABEL[k]} ₹ per MT`} value={svc[k]?.rate ?? ""}
                  onChange={(e) => setSvc({ ...svc, [k]: { mode: "per_mt", rate: Number(e.target.value) } })} />}
              </div>
            ))}
          </>
        )}
        <TermsPicker terms={pt.t} days={pt.d} onChange={(t, d) => setPt({ t, d })} />
        <div className="grid2">
          <Field label="Valid for (hours)"><input className="ainput" type="number" min={1} max={720} value={f.valid_hours} onChange={(e) => setF({ ...f, valid_hours: e.target.value })} /></Field>
          <Field label="Terms (optional)"><input className="ainput" maxLength={255} value={f.terms} placeholder="e.g. Dispatch in 2 days" onChange={(e) => setF({ ...f, terms: e.target.value })} /></Field>
        </div>
        {base > 0 && qty > 0 && (
          <div className="breakup">
            <div><span>Metal {num(qty, 1)} MT × {inr(base)}</span><b>{inr(base * qty)}</b></div>
            {svcAmt > 0 && <div><span>Services</span><b>{inr(svcAmt)}</b></div>}
            <div><span>GST {x.gst_pct}%</span><b>{inr(taxable * x.gst_pct / 100)}</b></div>
            <div className="total"><span>Total</span><b>{inr(taxable * (1 + x.gst_pct / 100))}</b></div>
          </div>
        )}
        <Btn tone="primary" disabled={!ok} onClick={async () => {
          const r = await act("POST", `/api/v1/stockist/enquiries/${x.id}/quote`, {
            warehouse_id: f.warehouse_id, brand_id: f.brand_id, rate: Number(f.rate), rate_incl_gst: f.incl, qty_mt: qty,
            services: svc, valid_hours: Number(f.valid_hours) || null, terms: f.terms || null,
            pay_terms: pt.t, credit_days: pt.t === "credit" ? pt.d : null,
          }, counter ? "Counter-offer sent to the buyer." : "Quote sent to the buyer.");
          if (r) onDone();
        }}>{counter ? "Send counter-offer" : "Send quote"}</Btn>
      </div>
    </Card>
  );
}
