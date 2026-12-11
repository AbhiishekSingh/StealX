// Multi-series line chart (one line per location) with crosshair tooltip, legend and end labels.
// Price charts: each location's line is green if its rate rose over the period, red if it fell, grey if flat,
// and is named at its end with the change, so identity never rests on colour alone.
import { useMemo, useRef, useState } from "react";

type Pt = { date: string; avg: number; low?: number; high?: number; qty_mt?: number };
type Series = { name: string; points: Pt[] };

export function LineChart({ series, height = 300, unit = "₹/MT", order }: { series: Series[]; height?: number; unit?: string; order?: string[] }) {
  const ref = useRef<SVGSVGElement>(null);
  const [hover, setHover] = useState<number | null>(null);
  const [off, setOff] = useState<Set<string>>(new Set());
  const W = 900, H = height, L = 64, R = 150, T = 16, B = 30;
  void order;
  // Green if the location's rate ended the period higher, red if lower, grey if flat. Lines are named at their ends.
  const trend = (n: string) => {
    const pts = series.find((s) => s.name === n)?.points ?? [];
    const a = pts[0]?.avg, b = pts[pts.length - 1]?.avg;
    return a === undefined || b === undefined || a === b ? 0 : b > a ? 1 : -1;
  };
  const color = (n: string) => (trend(n) > 0 ? "var(--good)" : trend(n) < 0 ? "var(--bad)" : "var(--chalk-3)");
  const pct = (n: string) => {
    const pts = series.find((s) => s.name === n)?.points ?? [];
    const a = pts[0]?.avg, b = pts[pts.length - 1]?.avg;
    return a ? ((100 * (b - a)) / a) : 0;
  };
  const capped = series.slice(0, 8); // more than 8 series would need a 9th hue: fold or filter instead
  const shown = capped.filter((s) => !off.has(s.name));

  const { dates, x, y, ticks, lo, hi } = useMemo(() => {
    const dates = Array.from(new Set(shown.flatMap((s) => s.points.map((p) => p.date)))).sort();
    const vals = shown.flatMap((s) => s.points.map((p) => p.avg));
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (!isFinite(lo)) { lo = 0; hi = 1; }
    const pad = (hi - lo) * 0.08 || hi * 0.02 || 1;
    lo -= pad; hi += pad;
    const x = (d: string) => L + (dates.length < 2 ? (W - L - R) / 2 : (dates.indexOf(d) / (dates.length - 1)) * (W - L - R));
    const y = (v: number) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
    const step = (hi - lo) / 4;
    const ticks = [0, 1, 2, 3, 4].map((i) => lo + step * i);
    return { dates, x, y, ticks, lo, hi };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [series, H, off]);

  if (!dates.length && !off.size) return <p className="empty">No prices recorded in this period.</p>;

  const onMove = (e: React.MouseEvent) => {
    const r = ref.current!.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    let best = 0, dist = Infinity;
    dates.forEach((d, i) => { const dd = Math.abs(x(d) - px); if (dd < dist) { dist = dd; best = i; } });
    setHover(best);
  };
  const hd = hover !== null ? dates[hover] : null;
  const fmt = (v: number) => Math.round(v).toLocaleString("en-IN");
  // end labels: nudge apart so they never collide
  const ends = shown.map((s) => ({ name: s.name, v: s.points[s.points.length - 1]?.avg, yy: y(s.points[s.points.length - 1]?.avg ?? lo) }))
    .sort((a, b) => a.yy - b.yy);
  for (let i = 1; i < ends.length; i++) if (ends[i].yy - ends[i - 1].yy < 14) ends[i].yy = ends[i - 1].yy + 14;

  return (
    <div className="chart-wrap">
      <svg ref={ref} viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label={`Average rate by location, ${dates[0]} to ${dates[dates.length - 1]}`}
        onMouseMove={onMove} onMouseLeave={() => setHover(null)} style={{ display: "block" }}>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={L} x2={W - R} y1={y(t)} y2={y(t)} style={{ stroke: "var(--chart-grid)" }} />
            <text x={L - 8} y={y(t) + 4} textAnchor="end" style={{ fill: "var(--chart-text)" }} fontSize="12">{fmt(t)}</text>
          </g>
        ))}
        {[0, Math.floor((dates.length - 1) / 2), dates.length - 1].filter((v, i, a) => a.indexOf(v) === i).map((i) => (
          <text key={i} x={x(dates[i])} y={H - 8} textAnchor="middle" style={{ fill: "var(--chart-text)" }} fontSize="12">
            {new Date(dates[i]).toLocaleDateString("en-IN", { day: "numeric", month: "short" })}
          </text>
        ))}
        {shown.map((s) => (
          <path key={s.name} fill="none" style={{ stroke: color(s.name) }} strokeWidth="2" strokeLinejoin="round" strokeLinecap="round"
            d={s.points.map((p, i) => `${i ? "L" : "M"}${x(p.date).toFixed(1)},${y(p.avg).toFixed(1)}`).join("")} />
        ))}
        {ends.map((e) => (
          <text key={e.name} x={W - R + 8} y={e.yy + 4} style={{ fill: "var(--chart-strong)" }} fontSize="12">{e.name}
            <tspan style={{ fill: color(e.name) }} fontWeight="600"> {trend(e.name) > 0 ? "▲" : trend(e.name) < 0 ? "▼" : "•"}{Math.abs(pct(e.name)).toFixed(1)}%</tspan></text>
        ))}
        {hd && (
          <g>
            <line x1={x(hd)} x2={x(hd)} y1={T} y2={H - B} style={{ stroke: "var(--chart-text)" }} strokeDasharray="3 3" />
            {shown.map((s) => {
              const p = s.points.find((q) => q.date === hd);
              return p ? <circle key={s.name} cx={x(hd)} cy={y(p.avg)} r="4.5" style={{ fill: color(s.name), stroke: "var(--chart-surface)" }} strokeWidth="2" /> : null;
            })}
          </g>
        )}
        <text x={L} y={T - 4} style={{ fill: "var(--chart-text)" }} fontSize="11">{unit}</text>
      </svg>
      {hd && (
        <div className="chart-tip" style={{ left: `min(calc(${(x(hd) / W) * 100}% + 12px), calc(100% - 200px))`, top: 10 }}>
          <b>{new Date(hd).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })}</b>
          {shown.map((s) => {
            const p = s.points.find((q) => q.date === hd);
            return p ? (
              <div key={s.name}><span><i style={{ display: "inline-block", width: 8, height: 8, borderRadius: 4, background: color(s.name), marginRight: 6 }} />{s.name}</span><span>₹{fmt(p.avg)}</span></div>
            ) : null;
          })}
        </div>
      )}
      {capped.length > 1 && (
        <div className="legend" aria-label="Locations: select to show or hide">
          {capped.map((s) => (
            <button key={s.name} className={off.has(s.name) ? "off" : ""} aria-pressed={!off.has(s.name)}
              onClick={() => setOff((o) => { const n = new Set(o); if (n.has(s.name)) n.delete(s.name); else if (capped.length - n.size > 1) n.add(s.name); return n; })}>
              <i style={{ background: color(s.name) }} />{s.name}
              <span style={{ color: color(s.name), fontWeight: 600, marginLeft: 4 }}>{trend(s.name) > 0 ? "▲" : trend(s.name) < 0 ? "▼" : ""}{Math.abs(pct(s.name)).toFixed(1)}%</span>
            </button>
          ))}
        </div>
      )}
      {series.length > 8 && <p className="muted small">Showing 8 of {series.length} locations. Filter by state to see the rest.</p>}
      <span hidden>{hi}</span>
    </div>
  );
}

/** 7-day trend sparkline for table rows. One series → no legend. */
let sparkId = 0;
/** Trend line coloured by direction: green if the period ended higher, red if lower, grey if flat. */
export function Spark({ values }: { values: number[]; neutral?: boolean }) {
  const [id] = useState(() => `sp${++sparkId}`);
  if (values.length < 2) return <span className="muted">—</span>;
  const w = 160, h = 30, lo = Math.min(...values), hi = Math.max(...values);
  const xy = values.map((v, i) => [(i / (values.length - 1)) * w, h - 3 - ((v - lo) / (hi - lo || 1)) * (h - 8)] as const);
  const pts = xy.map((p) => p.join(",")).join(" ");
  const first = values[0], last = values[values.length - 1];
  const dir = last > first ? "up" : last < first ? "down" : "flat";
  const [lx, ly] = xy[xy.length - 1];
  return (
    <svg className={"spark " + dir} viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" role="img"
      aria-label={`Trend ${dir === "up" ? "up" : dir === "down" ? "down" : "flat"} over ${values.length} days`}>
      <defs>
        <linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0" stopColor="currentColor" stopOpacity=".22" />
          <stop offset="1" stopColor="currentColor" stopOpacity="0" />
        </linearGradient>
      </defs>
      <polygon points={`0,${h} ${pts} ${w},${h}`} fill={`url(#${id})`} />
      <polyline points={pts} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
      <circle cx={Math.min(lx, w - 3)} cy={ly} r="2.6" fill="currentColor" />
    </svg>
  );
}
