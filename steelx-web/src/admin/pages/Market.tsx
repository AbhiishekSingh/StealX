import { Fragment, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { useAuth } from "../../lib/auth";
import { act, Badge, Btn, Exports, hours, inr, label, num, Page, qs, State, Table, Tabs, useLoad, when, Segmented, day } from "../kit";
import { LineChart, Spark } from "../LineChart";

type Row = Record<string, any>;

export function Stock() {
  const [params] = useSearchParams();
  const [tab, setTab] = useState(params.get("fresh") === "not_updated" ? "board" : "board");
  const [f, setF] = useState({ item_id: "", city: "", state: "", stockist_id: "", fresh: params.get("fresh") ?? "", shown: "" });
  const b = useLoad<{ board: Row[]; facets: Row; cutoff: string }>(`/api/v1/admin/stock/board${qs(f)}`, [JSON.stringify(f)]);
  const [open, setOpen] = useState<string | null>(null);
  const set = (k: string, v: string) => setF({ ...f, [k]: v });
  const fac = b.data?.facets;
  return (
    <Page title="Stock & price history">
      <Tabs tabs={[["board", "Market board"], ["history", "Price history"]]} value={tab} onChange={setTab} />
      {tab === "board" && (
        <>
          <div className="filters">
            <select className="aselect" value={f.item_id} onChange={(e) => set("item_id", e.target.value)} aria-label="Item"><option value="">All items</option>{fac?.items.map((i: Row) => <option key={i.id} value={i.id}>{i.name}</option>)}</select>
            <select className="aselect" value={f.state} onChange={(e) => set("state", e.target.value)} aria-label="State"><option value="">All states</option>{fac?.states.map((s: string) => <option key={s}>{s}</option>)}</select>
            <select className="aselect" value={f.city} onChange={(e) => set("city", e.target.value)} aria-label="City"><option value="">All cities</option>{fac?.cities.map((s: string) => <option key={s}>{s}</option>)}</select>
            <select className="aselect" value={f.stockist_id} onChange={(e) => set("stockist_id", e.target.value)} aria-label="Stockist"><option value="">All stockists</option>{fac?.stockists.map((s: Row) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
            <select className="aselect" value={f.fresh} onChange={(e) => set("fresh", e.target.value)} aria-label="Freshness"><option value="">Updated any time</option><option value="updated_today">Updated today</option><option value="not_updated">Not updated today</option></select>
            <select className="aselect" value={f.shown} onChange={(e) => set("shown", e.target.value)} aria-label="Shown"><option value="">Shown and hidden</option><option value="shown">Shown to buyers</option><option value="hidden">Hidden from buyers</option></select>
          </div>
          <State loading={b.loading && !b.data} error={b.error} empty={b.data && !b.data.board.length ? "No stock lines match these filters." : false}>
            <div className="board-item">
              <div className="board-row board-head"><span>Item</span><span className="num">Lowest ₹/MT</span><span className="num">Range</span><span className="num">Avg change</span><span className="num">Available</span><span className="num">Locations</span><span className="num">Fresh today</span></div>
            </div>
            {b.data?.board.map((it) => (
              <div className="board-item" key={it.item_id}>
                <div className="board-row" role="button" tabIndex={0} aria-expanded={open === it.item_id}
                  onClick={() => setOpen(open === it.item_id ? null : it.item_id)} onKeyDown={(e) => e.key === "Enter" && setOpen(open === it.item_id ? null : it.item_id)}>
                  <b>{it.item}</b>
                  <span className="num">{num(it.lowest)}</span>
                  <span className="num">{num(it.lowest)}–{num(it.highest)}</span>
                  <span className={"num " + (it.avg_change > 0 ? "up" : it.avg_change < 0 ? "down" : "")}>{it.avg_change === null ? "—" : `${it.avg_change > 0 ? "▲" : it.avg_change < 0 ? "▼" : ""} ${num(Math.abs(it.avg_change))}`}</span>
                  <span className="num">{num(it.total_mt, 1)} MT</span>
                  <span className="num">{it.live_locations}</span>
                  <span className="num">{it.freshness}%</span>
                </div>
                {open === it.item_id && (
                  <Table rows={it.lines} cols={[
                    { key: "st", label: "Stockist", render: (l) => <>{l.stockist}<small>{l.warehouse}</small></> }, { key: "city", label: "City", render: (l) => `${l.city}, ${l.state}` },
                    { key: "qty", label: "Quantity", num: true, render: (l) => `${num(l.qty_mt, 1)} MT` }, { key: "rate", label: "Rate ₹/MT", num: true, render: (l) => num(l.rate) },
                    { key: "shown", label: "Buyers see", render: (l) => l.show_price ? <Badge v="info" text="Shown" /> : <Badge v="quiet" text="Hidden" /> },
                    { key: "chg", label: "Change", num: true, render: (l) => l.change === null ? "—" : <span className={l.change >= 0 ? "up" : "down"}>{l.change >= 0 ? "▲" : "▼"} {num(Math.abs(l.change))}</span> },
                    { key: "trend", label: "7 days", render: (l) => <Spark values={l.trend} /> }, { key: "status", label: "Status", render: (l) => <Badge v={l.status} /> },
                    { key: "upd", label: "Updated", num: true, render: (l) => <>{when(l.updated_at)}<small>{l.updated_by ?? "—"}{!l.fresh && " · not today"}</small></> },
                  ]} />
                )}
              </div>
            ))}
          </State>
        </>
      )}
      {tab === "history" && <History items={fac?.items ?? []} states={fac?.states ?? []} stockists={fac?.stockists ?? []} />}
    </Page>
  );
}

function History({ items, states, stockists }: { items: Row[]; states: string[]; stockists: Row[] }) {
  const [item, setItem] = useState("");
  const [period, setPeriod] = useState("30d");
  const [frm, setFrm] = useState("");
  const [to, setTo] = useState("");
  const [state, setState] = useState("");
  const [st, setSt] = useState("");
  const itemId = item || items[0]?.id || "";
  const params = qs({ item_id: itemId, period: frm || to ? undefined : period, frm, to, state, stockist_id: st });
  const h = useLoad<{ item: string; from: string; to: string; series: { location: string; points: Row[] }[] }>(itemId ? `/api/v1/admin/stock/history${params}` : null, [params]);
  const order = h.data?.series.map((s) => s.location);
  return (
    <>
      <div className="filters">
        <select className="aselect" value={itemId} onChange={(e) => setItem(e.target.value)} aria-label="Item">{items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}</select>
        <Segmented label="Period" value={frm || to ? "custom" : period} onChange={(p) => { if (p === "custom") return; setPeriod(p); setFrm(""); setTo(""); }}
          options={[["7d", "7 days"], ["30d", "30 days"], ["90d", "90 days"], ["6m", "6 months"], ["1y", "1 year"], ...(frm || to ? [["custom", "Custom"] as [string, string]] : [])]} />
        <input className="ainput" type="date" value={frm} onChange={(e) => setFrm(e.target.value)} aria-label="From" />
        <input className="ainput" type="date" value={to} onChange={(e) => setTo(e.target.value)} aria-label="To" />
        <select className="aselect" value={state} onChange={(e) => setState(e.target.value)} aria-label="State"><option value="">All states</option>{states.map((s) => <option key={s}>{s}</option>)}</select>
        <select className="aselect" value={st} onChange={(e) => setSt(e.target.value)} aria-label="Stockist"><option value="">All stockists</option>{stockists.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select>
        {itemId && <Exports path={`/api/v1/admin/stock/history${params}`} />}
      </div>
      <State loading={h.loading && !h.data} error={h.error}>
        {h.data && (
          <>
            <h3 style={{ marginTop: 6 }}>{h.data.item} · {day(h.data.from)} – {day(h.data.to)}</h3>
            {(() => {
              const pts = h.data.series.flatMap((s) => s.points);
              if (!pts.length) return null;
              const lows = pts.map((p) => Number(p.low)), highs = pts.map((p) => Number(p.high)), avgs = pts.map((p) => Number(p.avg));
              const lastDay = pts.reduce((m, p) => (p.date > m ? p.date : m), "");
              const latest = pts.filter((p) => p.date === lastDay).map((p) => Number(p.avg));
              const days = new Set(pts.map((p) => p.date)).size;
              return (
                <div className="stat-strip">
                  <div><span>Lowest</span><b>₹{num(Math.min(...lows))}</b></div>
                  <div><span>Highest</span><b>₹{num(Math.max(...highs))}</b></div>
                  <div><span>Period average</span><b>₹{num(avgs.reduce((a, b) => a + b, 0) / avgs.length)}</b></div>
                  <div><span>Latest average ({lastDay})</span><b>₹{num(latest.reduce((a, b) => a + b, 0) / latest.length)}</b></div>
                  <div><span>Locations</span><b>{h.data.series.length}</b></div>
                  <div><span>Days with prices</span><b>{days}</b></div>
                </div>
              );
            })()}
            <LineChart series={h.data.series.map((s) => ({ name: s.location, points: s.points as any }))} order={order} />
            <h3>Daily rates</h3>
            <Table rows={h.data.series.flatMap((s) => s.points.slice(-11).map((p, i, a) => ({ loc: s.location, ...p, chg: i ? Number(p.avg) - Number(a[i - 1].avg) : null })).slice(-10)).reverse()} cols={[
              { key: "date", label: "Date" }, { key: "loc", label: "Location" }, { key: "low", label: "Low", num: true, render: (r) => num(r.low) },
              { key: "high", label: "High", num: true, render: (r) => num(r.high) }, { key: "avg", label: "Average", num: true, render: (r) => num(r.avg) },
              { key: "chg", label: "Change", num: true, render: (r) => r.chg === null ? "–" : <span className={r.chg > 0 ? "up" : r.chg < 0 ? "down" : "muted"}>{r.chg > 0 ? "▲ " : r.chg < 0 ? "▼ " : ""}{num(Math.abs(r.chg))}</span> },
              { key: "qty", label: "Quantity", num: true, render: (r) => `${num(r.qty_mt)} MT` },
            ]} />
          </>
        )}
      </State>
    </>
  );
}

export function Products() {
  const { can } = useAuth();
  const p = useLoad<Row[]>("/api/v1/admin/product-approvals");
  return (
    <Page title="Product approvals">
      <State loading={p.loading && !p.data} error={p.error}>
        <Table rows={p.data ?? []} empty="Nothing is waiting for an owner's approval." cols={[
          { key: "st", label: "Stockist", render: (r) => <>{r.stockist}<small>{r.warehouse}, {r.city}</small></> }, { key: "item", label: "Item" },
          { key: "chg", label: "Change", render: (r) => Object.entries(r.change).map(([k, v]: [string, any]) => <div key={k} className="small">{label(k)}: {num(v[0])} → <b className={Number(v[1]) > Number(v[0]) ? "up" : Number(v[1]) < Number(v[0]) ? "down" : ""}>{num(v[1])}</b></div>) },
          { key: "by", label: "Submitted by", render: (r) => <>{r.submitted_by}<small>{when(r.submitted_at)}</small></> },
          { key: "wait", label: "Waiting", num: true, render: (r) => hours(r.waiting_hours) }, { key: "rem", label: "Reminders", num: true, render: (r) => r.reminders_sent },
          ...(can("admin.products.manage") ? [{ key: "a", label: "", render: (r: Row) => <Btn onClick={async () => { if (await act("POST", `/api/v1/admin/product-approvals/${r.id}/remind`, {}, "Reminder sent to the owner.")) void p.reload(); }}>Remind owner</Btn> }] : []),
        ]} />
      </State>
    </Page>
  );
}

export function Requirements() {
  const [params] = useSearchParams();
  const [tab, setTab] = useState(params.get("view") === "unanswered" ? "unanswered" : "all");
  const r = useLoad<Row[]>(tab === "report" ? null : `/api/v1/admin/requirements${tab === "unanswered" ? "?view=unanswered" : ""}`, [tab]);
  const rep = useLoad<Row[]>(tab === "report" ? "/api/v1/admin/requirements/response-report" : null, [tab]);
  return (
    <Page title="Requirements">
      <Tabs tabs={[["all", "All requirements"], ["unanswered", "Unanswered"], ["report", "Stockist response"]]} value={tab} onChange={setTab} />
      {tab !== "report" ? (
        <State loading={r.loading && !r.data} error={r.error}>
          <Table rows={r.data ?? []} empty={tab === "unanswered" ? "Every open requirement has at least one quote." : "No requirements yet."} cols={[
            { key: "ref", label: "Ref", render: (x) => <>{x.ref}<small>{x.kind === "direct" ? `Direct to ${x.target}` : "Posted to all"}</small></> },
            { key: "buyer", label: "Buyer" }, { key: "item", label: "Item", render: (x) => <>{x.item}<small>{num(x.qty_mt)} MT</small></> },
            { key: "city", label: "Delivery", render: (x) => `${x.city}, ${x.state}` }, { key: "by", label: "Needed by", render: (x) => x.required_by ?? "—" },
            { key: "until", label: "Open until", num: true, render: (x) => when(x.open_until) }, { key: "notified", label: "Notified", num: true },
            { key: "quotes", label: "Quotes", num: true }, { key: "first", label: "First quote", num: true, render: (x) => x.first_quote_minutes === null ? "—" : `${x.first_quote_minutes} min` },
            { key: "status", label: "Status", render: (x) => <Badge v={x.status} /> },
          ]} />
        </State>
      ) : (
        <State loading={rep.loading && !rep.data} error={rep.error}>
          <p><Exports path="/api/v1/admin/requirements/response-report" /></p>
          <Table rows={rep.data ?? []} cols={[
            { key: "stockist", label: "Stockist" }, { key: "requests", label: "Requests seen", num: true }, { key: "quoted", label: "Quoted", num: true },
            { key: "rr", label: "Response rate", num: true, render: (x) => x.response_rate === null ? "—" : `${x.response_rate}%` },
            { key: "avg", label: "Avg time to quote", num: true, render: (x) => x.avg_minutes === null ? "—" : `${x.avg_minutes} min` },
            { key: "won", label: "Won", num: true }, { key: "wr", label: "Win rate", num: true, render: (x) => x.win_rate === null ? "—" : `${x.win_rate}%` },
          ]} />
        </State>
      )}
    </Page>
  );
}

export { Fragment, inr };
