// Dashboard: answers "what do I do first?" (work queue), "how is trade going?" (headline numbers, funnel, rates)
// and "where is money stuck?" (money at risk). Every count links to the filtered list behind it. Officers see only
// the sections their rights allow: the server leaves the rest out.
import {
  AlertTriangle, ArrowDownRight, ArrowUpRight, Check, CheckCircle2, ChevronDown, ChevronUp, ClipboardList, Clock, Download,
  FileCheck2, FileClock, Gavel, Handshake, KeyRound, PackageCheck, RefreshCw, ShieldAlert, Timer, Truck, UserPlus, Wallet, type LucideIcon,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { actionText, ago, Avatar, Card, compactInr, Drawer, num, Segmented, State, useCrumbs, useLoad } from "../kit";
import { LineChart, Spark } from "../LineChart";

type Q = {
  key: string; label: string; count: number; oldest_hours: number | null; target_hours: number | null; progress: number | null;
  state: "overdue" | "due" | "ok"; action: string; link: string; detail: string | null; amount: number | null;
};
type Kpi = { key: string; label: string; value: number; previous: number | null; unit: string | null; avg7: number | null; series: number[]; note?: string };
type Cell = { avg: number; change: number | null; change_pct: number | null; stale_days?: number };
type Dash = {
  period: Period; city: string | null; cities: string[]; updated_at: string;
  summary: { overdue: number; waiting: number; queues: number; at_risk: number };
  queue: Q[]; kpis: Kpi[];
  funnel: { days: number; direct_deals: number; steps: { label: string; value: number; note: string | null }[] } | null;
  money: { key: string; label: string; amount: number; count: number; tone: "bad" | "warn" | null; note: string; link: string }[];
  health: { name: string; status: "ok" | "warn" | "bad" }[] | null;
  rates: { cities: string[]; rows: { item_id: string; item: string; cells: Record<string, Cell>; spread_pct: number | null }[];
           movers: { item: string; item_id: string; city: string; avg: number; change: number; change_pct: number }[] } | null;
  activity: { at: string; who: string; action: string; outcome: string; company: string | null; category: "business" | "security" }[];
};
type Period = "today" | "7d" | "30d";

const ICONS: Record<string, LucideIcon> = {
  signups: UserPlus, documents: FileCheck2, expiring: FileClock, stale_stock: Timer, product_approvals: PackageCheck, unanswered: ClipboardList,
  deals_waiting: Handshake, escalated: AlertTriangle, held: Truck, payments: Wallet, disputes: Gavel, security: ShieldAlert, access: KeyRound,
};
const PERIOD_WORD: Record<Period, string> = { today: "yesterday", "7d": "the previous 7 days", "30d": "the previous 30 days" };

const dur = (h: number) => (h < 48 ? `${h} h` : `${Math.round(h / 24)} days`);
const fmtVal = (v: number, unit: string | null) => (unit === "₹" ? compactInr(v) : `${num(v, unit === "MT" ? 0 : 1)}${unit === "MT" ? " MT" : ""}`);

/** Plain-words comparison for a headline number. */
function delta(k: Kpi, period: Period): { text: string; dir: "up" | "down" | "flat" } | null {
  if (k.note) return { text: k.note, dir: "flat" };
  if (k.previous === null) return null;
  // Trade value today is compared with the 7-day average: a single day against one other day swings too much.
  const base = period === "today" && k.key === "trade_value" && k.avg7 ? k.avg7 : k.previous;
  const than = period === "today" && k.key === "trade_value" && k.avg7 ? "7-day avg" : PERIOD_WORD[period];
  if (k.value === base) return { text: `Same as ${than}`, dir: "flat" };
  const dir = k.value > base ? "up" : "down";
  if (!base) return { text: `${dir === "up" ? "Up" : "Down"} from ${fmtVal(base, k.unit)} ${than === "yesterday" ? "yesterday" : "in " + than}`, dir };
  const pct = Math.abs((100 * (k.value - base)) / base);
  const absText = k.unit === "₹" ? `${pct.toFixed(0)}%` : num(Math.abs(k.value - base));
  return { text: `${dir === "up" ? "▲" : "▼"} ${absText} vs ${than}`, dir };
}

export default function Dashboard() {
  useCrumbs([["Dashboard"]]);
  const [period, setPeriod] = useState<Period>("today");
  const [city, setCity] = useState("");
  const [tick, setTick] = useState(0);
  const path = `/api/v1/admin/dashboard?period=${period}${city ? `&city=${encodeURIComponent(city)}` : ""}`;
  const { data, loading, error, reload } = useLoad<Dash>(path, [path, tick]);
  const [cell, setCell] = useState<{ item_id: string; item: string; city: string } | null>(null);
  const hist = useLoad<{ series: { location: string; points: { date: string; avg: number }[] }[] }>(
    cell ? `/api/v1/admin/stock/history?item_id=${cell.item_id}&city=${encodeURIComponent(cell.city)}&period=30d` : null, [cell]);

  // Keep the numbers fresh while the page is open; pause when the tab is hidden.
  useEffect(() => {
    const t = setInterval(() => { if (!document.hidden) setTick((x) => x + 1); }, 60000);
    return () => clearInterval(t);
  }, []);
  const [, rerender] = useState(0);
  useEffect(() => { const t = setInterval(() => rerender((x) => x + 1), 30000); return () => clearInterval(t); }, []);

  const s = data?.summary;

  return (
    <section className="apage dash2">
      <header className="dash-head">
        <div className="dash-title">
          <h1>Dashboard</h1>
          {s && (s.waiting ? <span className="dash-flags">
            {s.overdue > 0 && <span className="flag bad">{s.overdue} overdue</span>}
            {s.at_risk > 0 && <span className="flag bad">{compactInr(s.at_risk)} at risk</span>}
            {!s.overdue && <span className="flag good">On track</span>}
          </span> : <span className="dash-flags"><span className="flag good">All clear</span></span>)}
        </div>
        <div className="dash-ctl">
          <Segmented label="Period" value={period} onChange={setPeriod} options={[["today", "Today"], ["7d", "7 days"], ["30d", "30 days"]]} />
          <span className="pill-select"><select aria-label="City" value={city} onChange={(e) => setCity(e.target.value)}>
            <option value="">All cities</option>
            {data?.cities.map((c) => <option key={c} value={c}>{c}</option>)}
          </select></span>
          <a className="btn sm btn-quiet" href={`/api/v1/admin/dashboard/export?period=${period}${city ? `&city=${encodeURIComponent(city)}` : ""}&format=xlsx`}>
            <Download size={15} /> Export
          </a>
          <button className="fresh" onClick={() => void reload()} title="Refresh now" aria-label="Refresh now">
            <RefreshCw size={13} className={loading ? "spin" : ""} /> {data ? `Updated ${ago(data.updated_at)}` : "Loading"}
          </button>
        </div>
      </header>

      <State loading={loading && !data} error={error}>
        {data && (
          <>
            {!!data.kpis.length && (
              <div className="kpis6">
                {data.kpis.map((k) => {
                  const d = delta(k, period);
                  return (
                    <div className="kpi" key={k.key}>
                      <span>{k.label}</span>
                      <b>{fmtVal(k.value, k.unit)}</b>
                      {d && <span className={"delta " + d.dir}>{d.text}</span>}
                      {k.series.length > 1 ? <Spark values={k.series} neutral /> : <i className="spark-gap" />}
                    </div>
                  );
                })}
              </div>
            )}

            <div className="dash">
              <div className="dash-main">
                <WorkQueue q={data.queue} />
                {data.funnel && <Funnel f={data.funnel} />}
              </div>
              <aside className="rail">
                {!!data.money.length && (
                  <Card title="Money at risk">
                    {data.money.map((m) => (
                      <Link key={m.key} to={m.link} className="money-row">
                        <span>{m.label}<small>{m.note}</small></span>
                        <b className={!m.amount ? "zero" : m.key === "commission" ? "good" : "bad"}>{m.amount ? compactInr(m.amount) : "₹0"}</b>
                      </Link>
                    ))}
                  </Card>
                )}
                {data.rates && !!data.rates.movers.length && (
                  <Card title="Biggest movers">
                    {data.rates.movers.slice(0, 5).map((m) => (
                      <div className="mover" key={m.item + m.city}>
                        <span>{m.item}</span>
                        <span className={"pct " + (m.change >= 0 ? "up" : "down")}>
                          {m.change >= 0 ? <ArrowUpRight size={14} /> : <ArrowDownRight size={14} />} {Math.abs(m.change_pct).toFixed(1)}%
                        </span>
                        <small>{m.city}</small>
                        <small style={{ textAlign: "right" }}>₹{num(m.avg)}/MT</small>
                      </div>
                    ))}
                  </Card>
                )}
                {!!data.activity.length && <Activity items={data.activity} />}
              </aside>
            </div>

            {data.rates && <div className="rates-full"><Rates r={data.rates} onCell={setCell} /></div>}

            {data.health && (
              <div className="health-strip" role="status" aria-label="Platform status">
                <b>Platform</b>
                {data.health.map((h) => <span key={h.name}><i className={"hdot " + h.status} />{h.name}</span>)}
                <span className="grow" />
                <Link to="/admin/health">System health</Link>
              </div>
            )}
          </>
        )}
      </State>

      <Drawer open={!!cell} title={cell ? cell.item : ""} sub={cell ? `${cell.city} · daily average rate, last 30 days` : null} onClose={() => setCell(null)} wide>
        <State loading={hist.loading} error={hist.error}>
          {hist.data && <LineChart series={hist.data.series.map((x) => ({ name: x.location, points: x.points }))} />}
        </State>
      </Drawer>
    </section>
  );
}

// ---------------------------------------------------------------- work queue

function WorkQueue({ q }: { q: Q[] }) {
  const [all, setAll] = useState(false);
  const open = q.filter((x) => x.count > 0);
  const clear = q.filter((x) => x.count === 0);
  const shown = all ? open : open.slice(0, 6);
  const hidden = open.slice(6);
  return (
    <Card title="Work queue" actions={open.length ? <span className="count-tag">{open.reduce((t, x) => t + x.count, 0)}</span> : undefined}>
      {!open.length && <div className="q-clear"><CheckCircle2 size={18} /> All clear</div>}
      {shown.map((x) => {
        const I = ICONS[x.key] ?? Clock;
        const pct = x.progress !== null ? Math.max(4, x.progress * 100) : x.state === "overdue" ? 100 : null;
        const age = x.oldest_hours !== null ? dur(x.oldest_hours) : null;
        const timing = [age, x.target_hours && `of ${dur(x.target_hours)}`].filter(Boolean).join(" ") || "";
        return (
          <div className={"q-row " + x.state} key={x.key}>
            <span className="qi"><I size={16} /></span>
            <span className="qt"><Link to={x.link}>{x.label}</Link>{x.detail && <small>{x.detail}</small>}</span>
            <b className="qc">{x.count}</b>
            <span className="qsla">
              {pct !== null ? <span className="bar"><i style={{ width: `${pct}%` }} /></span> : <span className="bar none" />}
              <small>{timing}</small>
            </span>
            <Link to={x.link} className={"btn sm " + (x.state === "overdue" ? "btn-primary" : "btn-quiet")}>{x.action}</Link>
          </div>
        );
      })}
      {!!hidden.length && (
        <button className="q-more" onClick={() => setAll(!all)} aria-expanded={all}>
          {all ? <><ChevronUp size={15} /> Show fewer</> : <><ChevronDown size={15} /> {hidden.length} more</>}
        </button>
      )}
      {!!clear.length && (
        <div className="q-ok"><Check size={14} /> {clear.map((c, i) => <span key={c.key}>{i ? ", " : ""}<Link to={c.link}>{c.label}</Link></span>)}</div>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------- trade funnel

function Funnel({ f }: { f: NonNullable<Dash["funnel"]> }) {
  const top = f.steps[0]?.value || 0;
  return (
    <Card title={`Trade funnel · ${f.days} days`}>
      <div className="funnel">
        {f.steps.map((st, i) => {
          const prev = i ? f.steps[i - 1].value : null;
          const rate = prev ? Math.round((100 * st.value) / prev) : null;
          return (
            <div className="fs" key={st.label}>
              <span>{st.label}</span>
              <b>{st.value}</b>
              <i className="fbar" style={{ width: top ? `${Math.max(3, (100 * st.value) / top)}%` : "3%" }} />
              <small>{i === 0 ? "\u00a0" : rate !== null ? <span className={rate >= 50 ? "up" : "down"}>{rate}%</span> : "—"}{st.note ? <span className="down"> · {st.note}</span> : ""}</small>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- rates

function Rates({ r, onCell }: { r: NonNullable<Dash["rates"]>; onCell: (c: { item_id: string; item: string; city: string }) => void }) {
  const [mode, setMode] = useState<"rs" | "pct">("pct");
  return (
    <Card title="Today's rates · ₹/MT"
      actions={<Segmented label="Change shown as" value={mode} onChange={setMode} options={[["pct", "%"], ["rs", "₹"]]} />}>
      <div className="atable-wrap flush">
        <table className="atable rates rates-table compact">
          <thead><tr><th>Item</th>{r.cities.map((c) => <th key={c} className="num">{c}</th>)}<th className="num" title="Gap between the cheapest and dearest city today">Spread</th></tr></thead>
          <tbody>
            {r.rows.map((row) => (
              <tr key={row.item_id}>
                <td>{row.item}</td>
                {r.cities.map((c) => {
                  const v = row.cells[c];
                  if (!v) return <td key={c} className="num empty-cell" aria-label="No price">–</td>;
                  const stale = (v.stale_days ?? 0) > 0;
                  const dir = !stale && v.change ? (v.change > 0 ? "cell-up" : "cell-down") : "";
                  const big = !stale && v.change_pct !== null && Math.abs(v.change_pct) >= 2 ? " cell-big" : "";
                  return (
                    <td key={c} className={"num " + dir + big + (stale ? " stale" : "")}>
                      <button className="ratebtn" onClick={() => onCell({ item_id: row.item_id, item: row.item, city: c })} aria-label={`${row.item} in ${c}: ₹${num(v.avg)}`}>
                        <b>{num(v.avg)}</b>
                        {stale ? <small className="stale-tag">{v.stale_days === 1 ? "1 day old" : `${v.stale_days} days old`}</small>
                          : v.change ? <small className={v.change > 0 ? "up" : "down"}>{v.change > 0 ? "▲" : "▼"} {mode === "pct" && v.change_pct !== null ? `${Math.abs(v.change_pct).toFixed(1)}%` : num(Math.abs(v.change))}</small>
                          : <small className="flat">0.0%</small>}
                      </button>
                    </td>
                  );
                })}
                <td className={"num spread" + (row.spread_pct !== null && row.spread_pct >= 5 ? " wide" : "")}>{row.spread_pct !== null ? `${row.spread_pct.toFixed(1)}%` : "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------- activity

function Activity({ items }: { items: Dash["activity"] }) {
  const [tab, setTab] = useState<"business" | "security" | "all">("business");
  const list = items.filter((a) => tab === "all" || a.category === tab).slice(0, 8);
  return (
    <Card title="Activity" actions={<Segmented label="Show" value={tab} onChange={setTab} options={[["business", "Business"], ["security", "Security"], ["all", "All"]]} />}>
      {list.length ? (
        <ul className="feed">
          {list.map((a, i) => (
            <li key={i} className={a.outcome !== "success" ? "bad" : ""}>
              <span className="fi"><Avatar name={a.who} round /><span>{a.who.split(" ")[0]} {actionText(a.action)}{a.outcome !== "success" ? ` (${a.outcome})` : ""}
                {a.company && <small className="fc">{a.company}</small>}</span></span>
              <small>{ago(a.at)}</small>
            </li>
          ))}
        </ul>
      ) : <p className="muted small" style={{ padding: "4px 18px 16px" }}>No activity</p>}
      <div className="card-foot"><Link to="/admin/audit" className="small">Audit trail</Link></div>
    </Card>
  );
}
