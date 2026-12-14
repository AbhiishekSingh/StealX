/* eslint-disable @typescript-eslint/no-explicit-any */
import { UserPlus } from "lucide-react";
import { useEffect, useState } from "react";

import { LineChart } from "../../admin/LineChart";
import { Badge, Btn, Card, Drawer, Empty, Field, Note, Page, Segmented, State, Table, Toggle, act, compactInr, hours, inr, num, useDialog, useLoad, when } from "../../admin/kit";
import { useStockist } from "../StockistShell";
import type { Masters } from "./Stock";

// ================================================================ reports

export function Reports() {
  const { ctx } = useStockist();
  const [days, setDays] = useState("30");
  const s = useLoad<any>(`/api/v1/stockist/reports/summary?days=${days}`);
  const m = useLoad<Masters>("/api/v1/stockist/masters");
  const dealt = (m.data?.items ?? []).filter((i) => i.dealt);
  const [item, setItem] = useState("");
  const [wh, setWh] = useState("");
  useEffect(() => { if (!item && dealt.length) setItem(dealt[0].id); }, [dealt, item]);
  const ph = useLoad<{ series: { warehouse: string; brand: string | null; points: { d: string; rate: number; qty_mt: number }[] }[] }>(
    item ? `/api/v1/stockist/reports/price-history?item_id=${item}&days=${days}${wh ? `&warehouse_id=${wh}` : ""}` : null);
  const x = s.data;
  return (
    <Page title="Reports" actions={<Segmented label="Period" value={days} onChange={setDays} options={[["30", "30 days"], ["90", "90 days"], ["365", "1 year"]]} />}>
      <State loading={s.loading && !s.data} error={s.error}>
        {x && (
          <div className="kpis6">
            <div className="kpi"><span>Enquiries quoted</span><b>{x.enquiries_quoted}</b><span className="delta">{x.quotes_sent} quotes and counters</span></div>
            <div className="kpi"><span>Won</span><b>{x.won}</b><span className="delta">{x.win_rate !== null ? `${x.win_rate}% win rate` : "—"}</span></div>
            <div className="kpi"><span>Typical first reply</span><b>{hours(x.median_response_hours)}</b><span className="delta">median, from enquiry to quote</span></div>
            <div className="kpi"><span>Deals approved</span><b>{x.deals_approved}</b></div>
            <div className="kpi"><span>Sales (metal value)</span><b className={x.sales_value ? "up" : undefined}>{x.sales_value ? compactInr(x.sales_value) : "₹0"}</b></div>
          </div>
        )}
      </State>
      <Card title="My rate history" actions={<span className="row-actions">
        <select className="aselect" aria-label="Item" value={item} onChange={(e) => setItem(e.target.value)}>{dealt.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}</select>
        <select className="aselect" aria-label="Warehouse" value={wh} onChange={(e) => setWh(e.target.value)}><option value="">All warehouses</option>{ctx?.warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select>
      </span>}>
        <div className="card-pad">
          {ph.data?.series.length ? <LineChart series={ph.data.series.map((sr) => ({ name: [sr.warehouse, sr.brand].filter(Boolean).join(" · "), points: sr.points.map((p) => ({ date: p.d, avg: p.rate, qty_mt: p.qty_mt })) }))} height={280} />
            : <Empty title="No rates for this item in the period" />}
        </div>
      </Card>
      {x && (
        <Card title="Sales by item" actions={<span className="exports">
          {(["quotes", "sales", "rates"] as const).map((k) => <a key={k} className="btn sm btn-quiet" href={`/api/v1/stockist/reports/export?kind=${k}&days=${days}&format=xlsx`}>Excel: {k === "quotes" ? "quotes" : k === "sales" ? "deals" : "rate history"}</a>)}
        </span>}>
          <Table rows={x.by_item} rowKey={(r) => r.item} empty="No approved deals in this period" cols={[
            { key: "item", label: "Item" }, { key: "deals", label: "Deals", num: true, render: (r) => r.deals },
            { key: "qty", label: "Quantity", num: true, render: (r) => `${num(r.qty_mt, 1)} MT` }, { key: "v", label: "Metal value", num: true, render: (r) => inr(r.value) },
          ]} />
        </Card>
      )}
    </Page>
  );
}

// ================================================================ team (owner)

type Person = { id: string; name: string; phone: string; status: string; roles: string[]; warehouse_ids: string[]; owner: boolean; price_allowed: boolean; last_login_at: string | null };

export function Team() {
  const t = useLoad<{ people: Person[]; warehouses: { id: string; name: string; city: string }[] }>("/api/v1/stockist/team");
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Person | null>(null);
  const dlg = useDialog();
  const whName = (id: string) => t.data?.warehouses.find((w) => w.id === id)?.name ?? "";
  return (
    <Page title="Team" actions={<Btn tone="primary" icon={UserPlus} onClick={() => setAdding(true)}>Add Stockist admin</Btn>}>
      <Note>Stockist admins update stock and rates for their warehouses, quote on enquiries and dispatch. You approve their changes and every deal.</Note>
      <State loading={t.loading && !t.data} error={t.error}>
        <Table rows={t.data?.people ?? []} cols={[
          { key: "name", label: "Person", render: (u) => <>{u.name}<small>{u.phone} · {u.roles.join(", ")}</small></> },
          { key: "wh", label: "Warehouses", render: (u) => u.owner ? <span className="muted">All</span> : u.warehouse_ids.map(whName).join(", ") || <span className="down">None assigned</span> },
          { key: "price", label: "May show prices", render: (u) => u.owner ? <span className="muted">Yes</span> : (
            <Toggle label={`${u.name} may show prices to buyers`} checked={u.price_allowed} disabled={u.status !== "active"} onChange={async (v) => {
              if (await act("PUT", `/api/v1/stockist/team/${u.id}/show-price`, { allowed: v }, v ? `${u.name} may now show prices.` : `${u.name} can no longer show prices.`)) void t.reload();
            }} />) },
          { key: "st", label: "Status", render: (u) => <Badge v={u.status} /> },
          { key: "last", label: "Last sign-in", num: true, render: (u) => when(u.last_login_at) },
          { key: "a", label: "", render: (u) => !u.owner && u.status !== "deactivated" && (
            <span className="row-actions">
              <Btn size="xs" onClick={() => setEditing(u)}>Warehouses</Btn>
              {u.status === "suspended" ? <Btn size="xs" onClick={async () => { if (await act("POST", `/api/v1/company/staff/${u.id}`, { action: "reactivate" })) void t.reload(); }}>Reactivate</Btn>
                : <Btn size="xs" onClick={async () => { if (await act("POST", `/api/v1/company/staff/${u.id}`, { action: "suspend" })) void t.reload(); }}>Suspend</Btn>}
              <Btn size="xs" tone="danger" onClick={async () => {
                if (await dlg.confirm(`Remove ${u.name}`, "They lose access straight away. Their past actions stay in the record.", { confirm: "Remove", danger: true })
                  && await act("POST", `/api/v1/company/staff/${u.id}`, { action: "remove" })) void t.reload();
              }}>Remove</Btn>
            </span>) },
        ]} />
      </State>
      {adding && t.data && <AddPerson whs={t.data.warehouses} onClose={() => setAdding(false)} onDone={() => { setAdding(false); void t.reload(); }} />}
      {editing && t.data && <EditWarehouses p={editing} whs={t.data.warehouses} onClose={() => setEditing(null)} onDone={() => { setEditing(null); void t.reload(); }} />}
      {dlg.node}
    </Page>
  );
}

function AddPerson({ whs, onClose, onDone }: { whs: { id: string; name: string; city: string }[]; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ name: "", mobile: "", warehouse_ids: [] as string[] });
  return (
    <Drawer open title="Add Stockist admin" sub="They sign in with their mobile number and an OTP." onClose={onClose}
      foot={<><Btn tone="ghost" onClick={onClose}>Cancel</Btn><Btn tone="primary" disabled={f.name.trim().length < 2 || f.mobile.replace(/\D/g, "").length < 10}
        onClick={async () => { if (await act("POST", "/api/v1/company/staff", f, "Stockist admin added. They can sign in with their mobile now.")) onDone(); }}>Add</Btn></>}>
      <div className="grid2">
        <Field label="Name"><input className="ainput" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
        <Field label="Mobile"><input className="ainput" inputMode="numeric" value={f.mobile} onChange={(e) => setF({ ...f, mobile: e.target.value })} /></Field>
      </div>
      <WhPicker whs={whs} value={f.warehouse_ids} onChange={(v) => setF({ ...f, warehouse_ids: v })} />
    </Drawer>
  );
}

function WhPicker({ whs, value, onChange }: { whs: { id: string; name: string; city: string }[]; value: string[]; onChange: (v: string[]) => void }) {
  return (
    <Field label="Warehouses they work on">
      <div className="choice-list">{whs.map((w) => (
        <label key={w.id} className="choice"><input type="checkbox" checked={value.includes(w.id)} onChange={(e) => onChange(e.target.checked ? [...value, w.id] : value.filter((x) => x !== w.id))} /> {w.name}, {w.city}</label>
      ))}</div>
    </Field>
  );
}

function EditWarehouses({ p, whs, onClose, onDone }: { p: Person; whs: { id: string; name: string; city: string }[]; onClose: () => void; onDone: () => void }) {
  const [v, setV] = useState(p.warehouse_ids);
  return (
    <Drawer open title={p.name} sub="They see and update only these warehouses." onClose={onClose}
      foot={<><Btn tone="ghost" onClick={onClose}>Cancel</Btn><Btn tone="primary" onClick={async () => {
        if (await act("PUT", `/api/v1/stockist/team/${p.id}/warehouses`, { warehouse_ids: v }, "Warehouses updated.")) onDone();
      }}>Save</Btn></>}>
      <WhPicker whs={whs} value={v} onChange={setV} />
    </Drawer>
  );
}
