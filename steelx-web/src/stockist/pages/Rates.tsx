/* eslint-disable @typescript-eslint/no-explicit-any */
import { AlertTriangle, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import { Btn, Empty, Note, Page, Segmented, State, Table, Tabs, ago, inr, label, num, toast, useDialog, useLoad, when } from "../../admin/kit";
import { api, ApiError } from "../../lib/api";
import { useStockist } from "../StockistShell";
import type { Line } from "./Stock";

type RatesData = { warehouse: { id: string; name: string }; rows: Line[]; flag_pct: number; needs_approval: boolean; opened_at: string };

export default function Rates() {
  const { ctx } = useStockist();
  const [tab, setTab] = useState<"rates" | "history">("rates");
  const [wh, setWh] = useState<string>("");
  useEffect(() => { if (!wh && ctx?.warehouses.length) setWh(ctx.warehouses[0].id); }, [ctx, wh]);
  return (
    <Page title="Selling rates">
      <Tabs tabs={[["rates", "Rates"], ["history", "History"]]} value={tab} onChange={setTab} />
      {ctx && !ctx.can.show_price && <Note tone="warn">Selling rates need the right to show prices. Ask your owner to allow it.</Note>}
      {ctx?.can.show_price && (ctx.warehouses.length > 1) && (
        <Tabs tabs={ctx.warehouses.map((w) => [w.id, w.name] as [string, string])} value={wh} onChange={setWh} />
      )}
      {ctx?.can.show_price && wh && (tab === "rates" ? <RateBook key={wh} wh={wh} /> : <History wh={wh} />)}
    </Page>
  );
}

function RateBook({ wh }: { wh: string }) {
  const r = useLoad<RatesData>(`/api/v1/stockist/rates?warehouse_id=${wh}`);
  const [newRate, setNewRate] = useState<Record<string, number>>({});
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [f, setF] = useState({ cat: "", item: "", brand: "", q: "" });
  const [adj, setAdj] = useState<{ how: "pct" | "inr" | "set"; v: string }>({ how: "pct", v: "" });
  const dlg = useDialog();

  const rows = useMemo(() => (r.data?.rows ?? []).filter((x) =>
    (!f.cat || x.category === f.cat) && (!f.item || x.item === f.item) && (!f.brand || x.brand === f.brand) &&
    (!f.q || `${x.item} ${x.brand} ${x.size}`.toLowerCase().includes(f.q.toLowerCase()))), [r.data, f]);
  const opts = (k: keyof Line) => Array.from(new Set((r.data?.rows ?? []).map((x) => x[k] as string).filter(Boolean))).sort();
  const changed = (r.data?.rows ?? []).filter((x) => newRate[x.id] !== undefined && newRate[x.id] !== x.rate);
  const flagPct = r.data?.flag_pct ?? 15;
  const pct = (x: Line) => (newRate[x.id] !== undefined ? ((newRate[x.id] - x.rate) / x.rate) * 100 : 0);

  function apply() {
    const v = Number(adj.v);
    if (!adj.v || Number.isNaN(v)) return;
    const target = ticked.size ? rows.filter((x) => ticked.has(x.id)) : rows;
    const next = { ...newRate };
    let skipped = 0;
    for (const x of target) {
      const n = Math.round(adj.how === "pct" ? x.rate * (1 + v / 100) : adj.how === "inr" ? x.rate + v : v);
      if (n <= 0) { skipped++; continue; } // a result of ₹0 or less is never filled
      next[x.id] = n;
    }
    setNewRate(next);
    if (skipped) toast(`${skipped} row${skipped > 1 ? "s" : ""} skipped: the new rate would be ₹0 or less.`, "bad");
  }

  async function save() {
    const flagged = changed.filter((x) => Math.abs(pct(x)) > flagPct);
    if (flagged.length && !(await dlg.confirm(`${flagged.length} rate${flagged.length > 1 ? "s change" : " changes"} by more than ${flagPct}%`,
      flagged.slice(0, 4).map((x) => `${x.item} ${x.brand ?? ""}: ${inr(x.rate)} → ${inr(newRate[x.id])}`).join("; ") + ". Save anyway?", { confirm: "Save anyway" }))) return;
    try {
      const res = await api<{ saved: number; waiting_approval: number; batch: string | null }>("POST", "/api/v1/stockist/rates", {
        warehouse_id: wh, how: adj.v ? "bulk" : "manual", method: adj.v ? `${adj.how === "pct" ? adj.v + "%" : adj.how === "inr" ? "₹" + adj.v : "set " + adj.v}` : null,
        rows: changed.map((x) => ({ id: x.id, version: x.version, new_rate: newRate[x.id] })),
      });
      toast(res.waiting_approval ? `${res.waiting_approval} rate change${res.waiting_approval > 1 ? "s" : ""} sent to the owner for approval.`
        : `${res.saved} rate${res.saved > 1 ? "s" : ""} saved${res.batch ? ` (batch ${res.batch})` : ""}.`);
      setNewRate({});
      setTicked(new Set());
      setAdj({ how: adj.how, v: "" });
      void r.reload();
    } catch (e) {
      toast((e as ApiError).message, "bad");
      if ((e as ApiError).body.code === "changed_since_opened") void r.reload();
    }
  }

  return (
    <State loading={r.loading && !r.data} error={r.error}>
      {r.data && (
        <>
          {r.data.needs_approval && <Note tone="warn">Rate changes go to the owner for approval.</Note>}
          <div className="filters">
            <span className="searchbox"><Search size={15} /><input className="ainput" placeholder="Search" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} /></span>
            {(["category", "item", "brand"] as const).map((k) => (
              <select key={k} className="aselect" aria-label={label(k)} value={k === "category" ? f.cat : (f as any)[k]}
                onChange={(e) => setF({ ...f, [k === "category" ? "cat" : k]: e.target.value })}>
                <option value="">All {k === "category" ? "categories" : k + "s"}</option>
                {opts(k).map((o) => <option key={o}>{o}</option>)}
              </select>
            ))}
          </div>
          <div className="adjust-bar">
            <span>Change rates of {ticked.size ? `${ticked.size} ticked row${ticked.size > 1 ? "s" : ""}` : `all ${rows.length} rows shown`}</span>
            <Segmented label="How" value={adj.how} onChange={(how) => setAdj({ ...adj, how })} options={[["pct", "± %"], ["inr", "± ₹/MT"], ["set", "Set to ₹/MT"]]} />
            <input className="ainput" style={{ width: 110 }} type="number" aria-label="Amount" placeholder={adj.how === "pct" ? "e.g. 1.5" : "e.g. -200"}
              value={adj.v} onChange={(e) => setAdj({ ...adj, v: e.target.value })} />
            <Btn onClick={apply} disabled={!adj.v}>Fill new rates</Btn>
          </div>
          {rows.length ? (
            <div className="atable-wrap">
              <table className="atable">
                <thead><tr>
                  <th style={{ width: 34 }}><input type="checkbox" aria-label="Tick all shown" checked={rows.length > 0 && rows.every((x) => ticked.has(x.id))}
                    onChange={(e) => setTicked(e.target.checked ? new Set(rows.map((x) => x.id)) : new Set())} /></th>
                  <th>Item</th><th>Brand</th><th className="num">Available MT</th><th className="num">Current ₹/MT</th><th>Last rate update</th>
                  <th>Buyers</th><th className="num">New ₹/MT</th><th className="num">Change</th>
                </tr></thead>
                <tbody>
                  {rows.map((x) => {
                    const p = pct(x);
                    const isNew = newRate[x.id] !== undefined && newRate[x.id] !== x.rate;
                    return (
                      <tr key={x.id} className={isNew ? "dirty" : ""}>
                        <td><input type="checkbox" aria-label={`Tick ${x.item}`} checked={ticked.has(x.id)} onChange={(e) => {
                          const n = new Set(ticked); if (e.target.checked) n.add(x.id); else n.delete(x.id); setTicked(n);
                        }} /></td>
                        <td><b>{x.item}</b><small>{[x.size, x.category].filter(Boolean).join(" · ")}</small></td>
                        <td>{x.brand}</td>
                        <td className="num">{num(x.available_mt, 1)}</td>
                        <td className="num">{inr(x.rate)}</td>
                        <td>{x.rate_updated_at ? when(x.rate_updated_at) : "—"}{x.pending && <small className="muted">Waiting for owner</small>}</td>
                        <td>{x.show_price ? <span className="badge good">Shown</span> : <span className="badge quiet">Hidden</span>}</td>
                        <td className="num"><input className="ainput cell-in rate" type="number" min={1} step="10" aria-label={`New rate for ${x.item} ${x.brand}`}
                          value={newRate[x.id] ?? ""} placeholder={String(x.rate)}
                          onChange={(e) => setNewRate({ ...newRate, [x.id]: e.target.value === "" ? (undefined as any) : Number(e.target.value) })} /></td>
                        <td className="num">
                          {isNew ? <span className={p > 0 ? "up" : "down"}>{p > 0 ? "+" : ""}{inr(newRate[x.id] - x.rate)} ({p.toFixed(1)}%)
                            {Math.abs(p) > flagPct && <AlertTriangle size={13} style={{ marginLeft: 4 }} aria-label={`More than ${flagPct}%`} />}</span> : <span className="muted">—</span>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : <Empty title="No items match" />}
          {changed.length > 0 && (
            <div className="savebar">
              <span className="grow">{changed.length} new rate{changed.length > 1 ? "s" : ""} · opened {ago(r.data.opened_at)}</span>
              <Btn tone="ghost" onClick={() => setNewRate({})}>Clear</Btn>
              <Btn tone="primary" onClick={save}>{r.data.needs_approval ? `Send ${changed.length} for approval` : `Save ${changed.length} rate${changed.length > 1 ? "s" : ""}`}</Btn>
            </div>
          )}
          {dlg.node}
        </>
      )}
    </State>
  );
}

function History({ wh }: { wh: string }) {
  const [days, setDays] = useState("30");
  const h = useLoad<any[]>(`/api/v1/stockist/rates/history?warehouse_id=${wh}&days=${days}`);
  return (
    <>
      <div className="filters"><Segmented label="Period" value={days} onChange={setDays} options={[["7", "7 days"], ["30", "30 days"], ["90", "90 days"]]} /></div>
      <State loading={h.loading && !h.data} error={h.error}>
        <Table rows={h.data ?? []} rowKey={(x, i) => x.at + i} empty="No rate changes in this period." cols={[
          { key: "at", label: "When", render: (x) => when(x.at) },
          { key: "item", label: "Item", render: (x) => <>{x.item}<small>{x.brand}</small></> },
          { key: "chg", label: "Old → new ₹/MT", num: true, render: (x) => x.old === null ? inr(x.new) :
            <span className={x.new > x.old ? "up" : x.new < x.old ? "down" : ""}>{inr(x.old)} → {inr(x.new)}</span> },
          { key: "how", label: "How", render: (x) => <>{label(x.how)}{x.batch && <small className="mono">{x.batch}</small>}</> },
          { key: "by", label: "By", render: (x) => x.by ?? "—" },
          { key: "st", label: "Status", render: (x) => <><span className={"badge " + (x.status === "Rejected" ? "bad" : x.status === "Waiting approval" ? "warn" : "good")}>{x.status}</span>
            {x.approved_by && <small>{x.status === "Rejected" ? "by" : "approved by"} {x.approved_by}</small>}{x.reason && <small>{x.reason}</small>}</> },
        ]} />
      </State>
    </>
  );
}
