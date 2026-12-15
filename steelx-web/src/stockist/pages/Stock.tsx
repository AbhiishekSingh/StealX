/* eslint-disable @typescript-eslint/no-explicit-any */
import { Plus, Search } from "lucide-react";
import { useMemo, useState } from "react";

import { Spark } from "../../admin/LineChart";
import { Btn, Card, Drawer, Empty, Field, Note, Page, Segmented, State, Table, Tabs, Toggle, act, ago, inr, label, num, qs, toast, useDialog, useLoad, when } from "../../admin/kit";
import { api, ApiError } from "../../lib/api";
import { useStockist } from "../StockistShell";

export type Line = {
  id: string; version: number; warehouse_id: string; warehouse: string; item_id: string; item: string; category: string | null; size: string | null;
  brand_id: string | null; brand: string | null; qty_mt: number; held_mt: number; available_mt: number; rate: number; last_rate: number | null;
  show_price: boolean; status: string; fresh: boolean; buyer_visible: boolean; qty_confirmed_at: string | null; rate_updated_at: string | null;
  updated_at: string; trend: number[]; pending: { id: string; change: Record<string, any>; kind: string; at: string } | null;
};
type StockData = { lines: Line[]; new_pending: any[]; cutoff: string; cutoff_passed: boolean; needs_approval: boolean; can_show_price: boolean; can_update: boolean };
export type Masters = { items: { id: string; name: string; category: string; size: string; dealt: boolean }[]; brands: { id: string; name: string; short: string }[];
  reasons: Record<string, string[]>; gst_pct: number; quote_validity_hours: number };
type Edit = { qty_mt?: number; rate?: number; show_price?: boolean };

export function lineState(l: Line, cutoffPassed: boolean, isOwner = false): [string, string] {
  if (l.pending) return ["warn", isOwner ? "Needs your approval" : "Waiting for owner"];
  if (l.status === "sold_out") return ["quiet", "Sold out"];
  if (l.fresh) return ["good", "Confirmed today"];
  return cutoffPassed ? ["bad", "Hidden from buyers"] : ["warn", "Not confirmed today"];
}

export default function Stock() {
  const { ctx, reload: reloadCtx } = useStockist();
  const [wh, setWh] = useState<string>("all");
  const [view, setView] = useState("all");
  const [q, setQ] = useState("");
  const s = useLoad<StockData>(`/api/v1/stockist/stock${qs({ warehouse_id: wh === "all" ? null : wh, view })}`, []);
  const m = useLoad<Masters>("/api/v1/stockist/masters");
  const [edits, setEdits] = useState<Record<string, Edit>>({});
  const [bad, setBad] = useState<Record<string, string>>({});
  const [adding, setAdding] = useState(false);
  const dlg = useDialog();
  const [moves, setMoves] = useState<{ id: string; name: string } | null>(null);

  const rows = useMemo(() => {
    const t = q.trim().toLowerCase();
    return (s.data?.lines ?? []).filter((l) => !t || `${l.item} ${l.brand} ${l.warehouse}`.toLowerCase().includes(t));
  }, [s.data, q]);
  const changed = Object.keys(edits).filter((id) => {
    const l = s.data?.lines.find((x) => x.id === id);
    const e = edits[id];
    return l && ((e.qty_mt !== undefined && e.qty_mt !== l.qty_mt) || (e.rate !== undefined && e.rate !== l.rate) || (e.show_price !== undefined && e.show_price !== l.show_price));
  });
  const unconfirmed = rows.filter((l) => !l.fresh && l.status !== "sold_out" && !changed.includes(l.id) && !l.pending);
  const setE = (id: string, patch: Edit) => setEdits((x) => ({ ...x, [id]: { ...x[id], ...patch } }));

  async function save(ids: string[], confirmOnly = false) {
    const lines = ids.map((id) => {
      const l = s.data!.lines.find((x) => x.id === id)!;
      const e = confirmOnly ? {} : edits[id] ?? {};
      return { id, version: l.version, ...e, confirm: true };
    });
    try {
      const r = await api<{ saved: number; waiting_approval: number }>("POST", "/api/v1/stockist/stock/save", { lines });
      toast(r.waiting_approval ? `${r.waiting_approval} change${r.waiting_approval > 1 ? "s" : ""} sent to the owner for approval.` + (r.saved ? ` ${r.saved} saved.` : "")
        : `${r.saved} line${r.saved === 1 ? "" : "s"} saved.`);
      setEdits({});
      setBad({});
      void s.reload();
      reloadCtx();
    } catch (e) {
      const err = e as ApiError;
      const list = (err.body.rows as { id: string; message: string }[] | undefined) ?? [];
      setBad(Object.fromEntries(list.map((r) => [r.id, r.message])));
      toast(list[0]?.message ?? err.message, "bad");
    }
  }

  const multi = (ctx?.warehouses.length ?? 0) > 1;
  return (
    <Page title="Today's stock" actions={s.data?.can_update && <Btn tone="primary" icon={Plus} onClick={() => setAdding(true)}>Add item</Btn>}>
      {multi && (
        <Tabs tabs={[["all", "All my warehouses"], ...(ctx?.warehouses ?? []).map((w) => [w.id, w.name] as [string, string])]} value={wh} onChange={(v) => { setWh(v); setEdits({}); }} />
      )}
      {s.data?.needs_approval && <Note tone="warn">Your changes go to the owner for approval before buyers see them. Confirming an unchanged quantity doesn't need approval.</Note>}
      {s.data && s.data.cutoff_passed && unconfirmed.length > 0 && (
        <Note tone="bad">{unconfirmed.length} line{unconfirmed.length > 1 ? "s are" : " is"} hidden from buyers because the quantity wasn't confirmed before {s.data.cutoff}. Confirm them to show them again.</Note>
      )}
      <div className="filters">
        <span className="searchbox"><Search size={15} /><input className="ainput" placeholder="Search item, brand or warehouse" value={q} onChange={(e) => setQ(e.target.value)} /></span>
        <Segmented label="Show" value={view} onChange={(v) => { setView(v); setEdits({}); }}
          options={[["all", "All"], ["stale", "Not confirmed"], ["shown", "Shown to buyers"], ["sold_out", "Sold out"], ["pending", "Waiting approval"]]} />
      </div>

      <State loading={s.loading && !s.data} error={s.error}>
        {s.data && (rows.length ? (
          <div className="atable-wrap">
            <table className="atable stock-table">
              <thead><tr>
                <th>Item</th><th>Brand</th>{wh === "all" && multi && <th>Warehouse</th>}
                <th className="num">Quantity MT</th><th className="num">Available</th>
                <th className="num">Rate ₹/MT</th><th>Buyers see price</th><th>Status</th><th>7 days</th><th />
              </tr></thead>
              <tbody>
                {rows.map((l) => {
                  const e = edits[l.id] ?? {};
                  const [tone, text] = lineState(l, s.data!.cutoff_passed, !!ctx?.can.approve);
                  const dirty = changed.includes(l.id);
                  const qty = e.qty_mt ?? l.qty_mt;
                  return (
                    <tr key={l.id} className={(dirty ? "dirty" : "") + (bad[l.id] ? " row-bad" : "")} title={bad[l.id]}>
                      <td><b>{l.item}</b><small>{[l.size, l.category].filter(Boolean).join(" · ")}</small></td>
                      <td>{l.brand ?? "—"}</td>
                      {wh === "all" && multi && <td>{l.warehouse}</td>}
                      <td className="num">
                        <input className="ainput cell-in" type="number" min={l.held_mt} step="0.5" aria-label={`Quantity of ${l.item} ${l.brand ?? ""}`}
                          disabled={!s.data!.can_update} value={qty} onChange={(ev) => setE(l.id, { qty_mt: ev.target.value === "" ? 0 : Number(ev.target.value) })} />
                      </td>
                      <td className="num">{num(Math.max(0, qty - l.held_mt), 1)}{l.held_mt > 0 && <small>{num(l.held_mt, 1)} held</small>}</td>
                      <td className="num">
                        <input className="ainput cell-in rate" type="number" min={1} step="10" aria-label={`Rate of ${l.item} ${l.brand ?? ""}`}
                          disabled={!s.data!.can_update} value={e.rate ?? l.rate} onChange={(ev) => setE(l.id, { rate: Number(ev.target.value) })} />
                        {l.last_rate !== null && l.last_rate !== l.rate && <small className={l.rate > l.last_rate ? "up" : "down"}>was {inr(l.last_rate)}</small>}
                      </td>
                      <td>
                        <Toggle label={`Show price of ${l.item} to buyers`} disabled={!s.data!.can_show_price || !s.data!.can_update}
                          checked={e.show_price ?? l.show_price} onChange={(v) => setE(l.id, { show_price: v })} />
                      </td>
                      <td>
                        <span className={"badge " + tone}>{text}</span>
                        <small>{l.qty_confirmed_at ? `Qty ${ago(l.qty_confirmed_at)}` : ""}</small>
                        {l.pending && <small>Proposed {pendingText(l.pending.change)}</small>}
                      </td>
                      <td>{l.trend.length > 1 ? <Spark values={l.trend} /> : <span className="muted">—</span>}</td>
                      <td className="num">
                        <Btn size="xs" tone="ghost" onClick={() => setMoves({ id: l.id, name: `${l.item}${l.brand ? ` · ${l.brand}` : ""}` })}>Movements</Btn>
                        {s.data!.can_update && l.status !== "sold_out" && (
                          <Btn size="xs" tone="ghost" onClick={async () => {
                            if (await dlg.confirm(`Mark ${l.item} (${l.brand ?? ""}) as sold out?`, l.held_mt ? `${num(l.held_mt, 1)} MT held for deals stays reserved.` : "Buyers won't see it until you add quantity again.", { confirm: "Mark sold out" })
                              && await act("POST", `/api/v1/stockist/stock/${l.id}/sold-out`, undefined, s.data!.needs_approval ? "Sent to the owner for approval." : "Marked sold out.")) { void s.reload(); reloadCtx(); }
                          }}>Sold out</Btn>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : <Empty title={view === "all" ? "No stock lines yet" : "Nothing in this view"} text={view === "all" ? "Add the items you hold at this warehouse." : undefined} />)}
      </State>

      {!!s.data?.new_pending.length && (
        <Card title="New items waiting for the owner">
          <div className="atable-wrap"><table className="atable compact"><tbody>
            {s.data.new_pending.map((p) => (
              <tr key={p.id}><td><b>{p.item}</b><small>{p.brand} · {p.warehouse}</small></td><td className="num">{num(p.change.qty_mt, 1)} MT</td>
                <td className="num">{inr(p.change.rate)}</td><td className="num muted">{ago(p.at)}</td></tr>
            ))}
          </tbody></table></div>
        </Card>
      )}

      {s.data?.can_update && (changed.length > 0 || unconfirmed.length > 0) && (
        <div className="savebar" role="region" aria-label="Unsaved changes">
          <span className="grow">{changed.length ? `${changed.length} change${changed.length > 1 ? "s" : ""} not saved` : `${unconfirmed.length} line${unconfirmed.length > 1 ? "s" : ""} not confirmed today`}</span>
          {changed.length > 0 && <Btn tone="ghost" onClick={() => { setEdits({}); setBad({}); }}>Discard</Btn>}
          {unconfirmed.length > 0 && <Btn onClick={() => save(unconfirmed.map((l) => l.id), true)}>Confirm {unconfirmed.length} unchanged</Btn>}
          {changed.length > 0 && <Btn tone="primary" onClick={() => save(changed)}>{s.data.needs_approval ? "Send for approval" : `Save ${changed.length}`}</Btn>}
        </div>
      )}

      {adding && m.data && <AddItem m={m.data} onClose={() => setAdding(false)} onDone={() => { setAdding(false); void s.reload(); reloadCtx(); }}
        canShow={!!s.data?.can_show_price} needsApproval={!!s.data?.needs_approval} defaultWh={wh === "all" ? ctx?.warehouses[0]?.id : wh} />}
      {moves && <MovementsDrawer line={moves} onClose={() => setMoves(null)} />}
      {dlg.node}
    </Page>
  );
}

function pendingText(c: Record<string, any>) {
  const parts = [];
  if (c.qty_mt) parts.push(`${Array.isArray(c.qty_mt) ? c.qty_mt[1] : c.qty_mt} MT`);
  if (c.rate) parts.push(inr(Array.isArray(c.rate) ? c.rate[1] : c.rate));
  if (c.show_price) parts.push((Array.isArray(c.show_price) ? c.show_price[1] : c.show_price) ? "shown" : "hidden");
  return parts.join(", ") || "change";
}

function AddItem({ m, onClose, onDone, canShow, needsApproval, defaultWh }: { m: Masters; onClose: () => void; onDone: () => void; canShow: boolean; needsApproval: boolean; defaultWh?: string }) {
  const { ctx } = useStockist();
  const [f, setF] = useState({ warehouse_id: defaultWh ?? "", item_id: "", brand_id: "", qty_mt: "", rate: "", show_price: false });
  const [cat, setCat] = useState("");
  const cats = Array.from(new Set(m.items.map((i) => i.category))).filter(Boolean);
  const items = m.items.filter((i) => !cat || i.category === cat);
  const ok = f.warehouse_id && f.item_id && f.brand_id && f.qty_mt !== "" && Number(f.rate) > 0;
  return (
    <Drawer open title="Add item" onClose={onClose}
      foot={<><Btn tone="ghost" onClick={onClose}>Cancel</Btn><Btn tone="primary" disabled={!ok} onClick={async () => {
        const r = await act<{ status: string }>("POST", "/api/v1/stockist/stock/lines", { ...f, qty_mt: Number(f.qty_mt), rate: Number(f.rate) },
          needsApproval ? "Sent to the owner for approval." : "Item added. Buyers can see it now.");
        if (r) onDone();
      }}>{needsApproval ? "Send for approval" : "Add item"}</Btn></>}>
      <div className="grid2">
        <Field label="Warehouse"><select className="aselect" value={f.warehouse_id} onChange={(e) => setF({ ...f, warehouse_id: e.target.value })}>
          <option value="">Choose</option>{ctx?.warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}, {w.city}</option>)}</select></Field>
        <Field label="Category"><select className="aselect" value={cat} onChange={(e) => { setCat(e.target.value); setF({ ...f, item_id: "" }); }}>
          <option value="">All categories</option>{cats.map((c) => <option key={c}>{c}</option>)}</select></Field>
        <Field label="Item"><select className="aselect" value={f.item_id} onChange={(e) => setF({ ...f, item_id: e.target.value })}>
          <option value="">Choose</option>{items.map((i) => <option key={i.id} value={i.id}>{i.name}{i.dealt ? "" : " (new for you)"}</option>)}</select></Field>
        <Field label="Brand"><select className="aselect" value={f.brand_id} onChange={(e) => setF({ ...f, brand_id: e.target.value })}>
          <option value="">Choose</option>{m.brands.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}</select></Field>
        <Field label="Quantity MT"><input className="ainput" type="number" min={0} step="0.5" value={f.qty_mt} onChange={(e) => setF({ ...f, qty_mt: e.target.value })} /></Field>
        <Field label="Rate ₹/MT" hint="Metal only, ex-warehouse, before GST. Needed even if buyers don't see it.">
          <input className="ainput" type="number" min={1} step="10" value={f.rate} onChange={(e) => setF({ ...f, rate: e.target.value })} /></Field>
      </div>
      <label className="toggle-row" style={{ marginTop: 8 }}>
        <Toggle label="Show price to buyers" checked={f.show_price} disabled={!canShow} onChange={(v) => setF({ ...f, show_price: v })} />
        <span>Show price to buyers{!canShow && <small className="muted"> Your owner hasn't allowed this.</small>}</span>
      </label>
    </Drawer>
  );
}

const MOVE_TEXT: Record<string, string> = {
  opening: "Opening balance", new_line: "Line added", stock_update: "Quantity updated", sold_out: "Marked sold out",
  approved_change: "Approved change", dispatch: "Dispatched",
};

/** Every change to a line's quantity (append-only, written by the database). */
export function MovementsDrawer({ line, onClose }: { line: { id: string; name: string }; onClose: () => void }) {
  const m = useLoad<any[]>(`/api/v1/stockist/stock/${line.id}/movements`);
  return (
    <Drawer open title="Stock movements" sub={line.name} onClose={onClose}>
      <State loading={m.loading && !m.data} error={m.error}>
        <Table compact rows={m.data ?? []} empty="No movements yet" cols={[
          { key: "at", label: "When", render: (x) => when(x.at) },
          { key: "r", label: "What", render: (x) => <>{MOVE_TEXT[x.reason] ?? label(x.reason)}{x.ref && <small>{x.ref}</small>}</> },
          { key: "d", label: "Change", num: true, render: (x) => <b className={x.delta < 0 ? "down" : "up"}>{x.delta > 0 ? "+" : ""}{num(x.delta, 2)} MT</b> },
          { key: "n", label: "Quantity after", num: true, render: (x) => `${num(x.new_qty, 2)} MT` },
          { key: "by", label: "By", render: (x) => x.by ?? "—" },
        ]} />
      </State>
    </Drawer>
  );
}
