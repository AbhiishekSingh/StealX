/* eslint-disable @typescript-eslint/no-explicit-any */
import { MessageSquarePlus, Search, Send, ShoppingCart } from "lucide-react";
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";

import { Btn, Drawer, Field, Note, Page, Segmented, State, Table, Toggle, act, ago, day, inr, num, qs, toast, useLoad } from "../../admin/kit";
import { Breakup } from "../../stockist/pages/Trade";
import { useBuyer } from "../BuyerShell";
import { DeliverTo } from "./Addresses";
import { PayModePicker } from "../../components/Payment";
import { Group, SERVICES, SvcPills, calcBreakup, plusDays, svcText, today, useMasters, type Masters, type Svc } from "./common";

type Row = {
  stock_line_id: string; stockist_id: string; stockist: string; warehouse: string; city: string; state: string; item_id: string; item: string;
  category: string; size: string | null; grade: string | null; brand_id: string | null; brand: string | null; available_mt: number;
  min_order_mt: number | null; rate: number | null; rate_updated_at: string | null; price_shown: boolean; services: Record<string, Svc>;
  pay_terms?: string; pay_label?: string;
};
type FindData = { rows: Row[]; total: number; facets: { states: string[]; cities: string[]; categories: string[] } };

export default function Find() {
  const { ctx } = useBuyer();
  const nav = useNavigate();
  const m = useMasters();
  const [view, setView] = useState<"lines" | "stockists">("lines");
  const [f, setF] = useState({ q: "", item_id: "", category: "", state: "", city: "", brand_id: "", shown_only: false });
  const d = useLoad<FindData>(view === "lines" ? "/api/v1/buyer/find" + qs(f) : null);
  const s = useLoad<{ available: Row[]; had_recently: any[] }>(view === "stockists" && f.item_id ? `/api/v1/buyer/find/stockists?item_id=${f.item_id}` : null);
  const [buying, setBuying] = useState<Row | null>(null);
  const [asking, setAsking] = useState<{ stockist_id: string; stockist: string; item_id?: string } | null>(null);
  const set = (k: string, v: string | boolean) => setF({ ...f, [k]: v });

  const cols = [
    { key: "item", label: "Item", render: (r: Row) => <><b>{r.item}</b><small>{[r.brand, r.grade].filter(Boolean).join(" · ") || "Any make"}</small></> },
    { key: "st", label: "Stockist", render: (r: Row) => <>{r.stockist}<small>{r.warehouse}, {r.city}</small></> },
    { key: "qty", label: "Available", num: true, render: (r: Row) => <>{num(r.available_mt, 1)} MT{r.min_order_mt ? <small>min {num(r.min_order_mt, 1)} MT</small> : null}</> },
    { key: "rate", label: "Rate per MT", num: true, render: (r: Row) => r.price_shown
      ? <span className="rate-cell"><b>{inr(r.rate)}</b><small>ex-warehouse, before GST · {ago(r.rate_updated_at)}</small></span>
      : <span className="price-hidden">Price on request</span> },
    { key: "svc", label: "Services", render: (r: Row) => <SvcPills services={r.services} /> },
    { key: "a", label: "", render: (r: Row) => (
      <span className="row-actions">
        {r.price_shown && ctx?.can.buy && <Btn size="xs" tone="primary" icon={ShoppingCart} onClick={() => setBuying(r)}>Buy</Btn>}
        {ctx?.can.post && <Btn size="xs" icon={MessageSquarePlus} onClick={() => setAsking({ stockist_id: r.stockist_id, stockist: r.stockist, item_id: r.item_id })}>Ask price</Btn>}
        {ctx?.can.post && <Btn size="xs" tone="ghost" icon={Send} title={`Post ${r.item} to all stockists`} onClick={() => nav(`/buyer/enquiries/new?item=${r.item_id}`)}>Post to all</Btn>}
      </span>) },
  ];

  return (
    <Page title="Find steel" actions={<Segmented label="View" options={[["lines", "Stock on offer"], ["stockists", "Stockists for a product"]]} value={view} onChange={setView} />}>
      <div className="filter-bar">
        {view === "lines" && <input className="ainput grow" placeholder="Search item, stockist, make or city" value={f.q} onChange={(e) => set("q", e.target.value)} aria-label="Search" />}
        <select className="aselect" value={f.item_id} onChange={(e) => set("item_id", e.target.value)} aria-label="Product">
          <option value="">{view === "stockists" ? "Choose a product" : "All products"}</option>
          {m.data?.items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
        </select>
        {view === "lines" && <>
          <select className="aselect" value={f.category} onChange={(e) => set("category", e.target.value)} aria-label="Category">
            <option value="">All categories</option>{d.data?.facets.categories.map((c) => <option key={c}>{c}</option>)}
          </select>
          <select className="aselect" value={f.state} onChange={(e) => setF({ ...f, state: e.target.value, city: "" })} aria-label="State">
            <option value="">All states</option>{d.data?.facets.states.map((c) => <option key={c}>{c}</option>)}
          </select>
          <select className="aselect" value={f.city} onChange={(e) => set("city", e.target.value)} aria-label="City">
            <option value="">All cities</option>{d.data?.facets.cities.map((c) => <option key={c}>{c}</option>)}
          </select>
          <select className="aselect" value={f.brand_id} onChange={(e) => set("brand_id", e.target.value)} aria-label="Make">
            <option value="">Any make</option>{m.data?.brands.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </select>
          <label className="toggle-row" style={{ margin: 0 }}><Toggle checked={f.shown_only} onChange={(v) => set("shown_only", v)} label="Only lines with a price" /> Price shown</label>
        </>}
      </div>

      {view === "lines" ? (
        <State loading={d.loading && !d.data} error={d.error}>
          <Table rows={d.data?.rows ?? []} rowKey={(r) => r.stock_line_id} cols={cols} empty="No stock matches"
            emptyText="Try fewer filters, or post an enquiry and let stockists quote." />
          {!!d.data && d.data.total > d.data.rows.length && <p className="muted small">Showing {d.data.rows.length} of {d.data.total}. Narrow the filters to see the rest.</p>}
        </State>
      ) : !f.item_id ? (
        <Note>Choose a product to see which stockists have it now and who had it in the last 6 months.</Note>
      ) : (
        <State loading={s.loading && !s.data} error={s.error}>
          {s.data && <>
            <h3 className="section-title">Available now <small>{s.data.available.length} stock lines</small></h3>
            <Table rows={s.data.available} rowKey={(r) => r.stock_line_id} cols={cols} empty="Nobody has it in stock today" />
            <h3 className="section-title">Had it in the last 6 months <small>ask them for a price</small></h3>
            <Table rows={s.data.had_recently} rowKey={(r) => r.stockist_id} empty="No one else" cols={[
              { key: "st", label: "Stockist", render: (r) => <>{r.stockist}<small>{r.cities.join(", ")}</small></> },
              { key: "last", label: "Last had it", render: (r) => day(r.last_available) },
              { key: "typ", label: "Typical stock", num: true, render: (r) => `${num(r.typical_mt)} MT` },
              { key: "a", label: "", render: (r) => ctx?.can.post && <Btn size="xs" icon={MessageSquarePlus} onClick={() => setAsking({ stockist_id: r.stockist_id, stockist: r.stockist, item_id: f.item_id })}>Ask price</Btn> },
            ]} />
          </>}
        </State>
      )}
      {buying && m.data && <BuyDrawer row={buying} m={m.data} reloadM={() => void m.reload()} onClose={() => setBuying(null)} onDone={() => { setBuying(null); void d.reload(); void s.reload(); }} />}
      {asking && m.data && <AskDrawer target={asking} m={m.data} reloadM={() => void m.reload()} onClose={() => setAsking(null)} />}
    </Page>
  );
}

function BuyDrawer({ row, m, reloadM, onClose, onDone }: { row: Row; m: Masters; reloadM: () => void; onClose: () => void; onDone: () => void }) {
  const { ctx, reload } = useBuyer();
  const min = row.min_order_mt ?? 0;
  const [qty, setQty] = useState(String(min && min <= row.available_mt ? min : Math.min(10, row.available_mt)));
  const [addr, setAddr] = useState(m.addresses[0]?.id ?? "");
  const [keep, setKeep] = useState<string[]>([]);
  const [mode, setMode] = useState<"self" | "nbfc">("self");
  const q = Number(qty);
  const b = useMemo(() => calcBreakup(row.rate ?? 0, q || 0, row.services, keep, m.gst_pct), [row, q, keep, m.gst_pct]);
  const belowMin = !!min && q < min && q !== row.available_mt;
  const ok = q > 0 && q <= row.available_mt && !belowMin && !!addr;
  return (
    <Drawer open title={`Buy ${row.item}`} sub={`${row.stockist} · ${row.warehouse}, ${row.city}`} onClose={onClose}
      foot={<><Btn tone="ghost" onClick={onClose}>Cancel</Btn><span className="grow" /><Btn tone="primary" disabled={!ok} onClick={async () => {
        const r = await act<{ deal_no: string; buyer_approved: boolean }>("POST", "/api/v1/buyer/buy", { stock_line_id: row.stock_line_id, qty_mt: q, delivery_warehouse_id: addr, services: keep, payment_mode: mode }, "");
        if (r) {
          toast(r.buyer_approved ? `Deal ${r.deal_no} created and approved by you. Waiting for the stockist owner.` : `Deal ${r.deal_no} created. Your Buyer owner needs to approve it.`);
          reload(); onDone();
        }
      }}>Buy at {inr(row.rate)}/MT</Btn></>}>
      <div className="grid2">
        <Field label="Quantity (MT)" hint={`${num(row.available_mt, 1)} MT available${min ? ` · minimum ${num(min, 1)} MT unless you take all` : ""}`}>
          <input className="ainput" type="number" min={0.1} step="0.5" max={row.available_mt} value={qty} onChange={(e) => setQty(e.target.value)} />
        </Field>
        <DeliverTo addresses={m.addresses} value={addr} onChange={setAddr} onAdded={reloadM} />
      </div>
      <Group label="Services from the stockist">
        <div className="choice-list">
          {SERVICES.filter(([k]) => row.services[k] && row.services[k].mode !== "not_offered").map(([k, l]) => {
            const s = row.services[k];
            const onReq = s.mode === "on_request";
            return (
              <label key={k} className={"choice" + (keep.includes(k) ? " on" : "")} style={onReq ? { opacity: .6, cursor: "not-allowed" } : undefined}>
                <input type="checkbox" disabled={onReq} checked={keep.includes(k)} onChange={(e) => setKeep(e.target.checked ? [...keep, k] : keep.filter((x) => x !== k))} />
                <span>{l} <small className="muted">{svcText(s)}{onReq ? ": ask for a quote instead" : ""}</small></span>
              </label>
            );
          })}
          {!SERVICES.some(([k]) => row.services[k] && row.services[k].mode !== "not_offered") && <p className="muted small">Ex-warehouse only: you arrange collection.</p>}
        </div>
      </Group>
      {belowMin && <Note tone="warn">The stockist's minimum order here is {num(min, 1)} MT.</Note>}
      {q > row.available_mt && <Note tone="bad">Only {num(row.available_mt, 1)} MT is available.</Note>}
      <Breakup b={b} />
      <PayModePicker value={mode} onChange={setMode} nbfc={!!ctx?.nbfc_credit} terms={row.pay_label} />
      <Note>{ctx?.can.approve ? `Buying is your approval as Buyer owner. The stockist owner approves next, then ${mode === "nbfc" ? "the order goes to your NBFC" : row.pay_terms === "advance" ? "you pay the stockist and they dispatch" : "the stockist dispatches"}.` : "Your Buyer owner approves this deal, then the stockist owner. The quantity is held for you meanwhile."}</Note>
    </Drawer>
  );
}

export function AskDrawer({ target, m, reloadM, onClose }: { target: { stockist_id: string; stockist: string; item_id?: string }; m: Masters; reloadM: () => void; onClose: () => void }) {
  const nav = useNavigate();
  const [f, setF] = useState({ item_id: target.item_id ?? "", qty: "10", unit: "MT", addr: m.addresses[0]?.id ?? "", required_by: plusDays(7), services: [] as string[], note: "" });
  const ok = f.item_id && Number(f.qty) > 0 && f.addr && f.required_by >= today();
  return (
    <Drawer open title={`Ask ${target.stockist} for a price`} sub={`Only ${target.stockist} sees this request. They have ${m.direct_reply_hours} hours to reply before you can send it to everyone.`} onClose={onClose}
      foot={<><Btn tone="ghost" onClick={onClose}>Cancel</Btn><span className="grow" /><Btn tone="primary" disabled={!ok} onClick={async () => {
        const r = await act<{ id: string; label: string }>("POST", "/api/v1/buyer/ask", {
          stockist_id: target.stockist_id, delivery_warehouse_id: f.addr, required_by: f.required_by, services_wanted: f.services,
          line: { item_id: f.item_id, qty: Number(f.qty), unit: f.unit, note: f.note || null } }, "");
        if (r) { toast(`Request ${r.label} sent to ${target.stockist}.`); onClose(); nav(`/buyer/items/${r.id}`); }
      }}>Send request</Btn></>}>
      <Field label="Product">
        <select className="aselect" value={f.item_id} onChange={(e) => setF({ ...f, item_id: e.target.value })}>
          <option value="">Choose a product</option>{m.items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
        </select>
      </Field>
      <div className="grid2">
        <Field label="Quantity"><input className="ainput" type="number" min={0.1} step="0.5" value={f.qty} onChange={(e) => setF({ ...f, qty: e.target.value })} /></Field>
        <Field label="Unit"><select className="aselect" value={f.unit} onChange={(e) => setF({ ...f, unit: e.target.value })}><option value="MT">MT</option><option value="KG">KG</option></select></Field>
        <DeliverTo addresses={m.addresses} value={f.addr} onChange={(v) => setF({ ...f, addr: v })} onAdded={reloadM} />
        <Field label="Needed by"><input className="ainput" type="date" min={today()} value={f.required_by} onChange={(e) => setF({ ...f, required_by: e.target.value })} /></Field>
      </div>
      <Group label="Services you'd like priced">
        <div className="brand-chips">{SERVICES.map(([k, l]) => <button key={k} type="button" className={f.services.includes(k) ? "on" : ""}
          onClick={() => setF({ ...f, services: f.services.includes(k) ? f.services.filter((x) => x !== k) : [...f.services, k] })}>{l}</button>)}</div>
      </Group>
      <Field label="Note for the stockist (optional)"><input className="ainput" maxLength={500} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></Field>
      <p className="muted small"><Search size={13} /> Prices are per MT, ex-warehouse and before GST.</p>
    </Drawer>
  );
}
