/* eslint-disable @typescript-eslint/no-explicit-any */
import { Plus, Warehouse as WhIcon } from "lucide-react";
import { useState } from "react";

import { Badge, Btn, Card, Drawer, Empty, Field, Note, Page, State, act, num, useLoad, useReason } from "../../admin/kit";
import { api, ApiError } from "../../lib/api";
import { useStockist } from "../StockistShell";

type Svc = { mode: string; rate: number | null };
type Wh = { id: string; name: string; city: string; state: string; address: string; gstin: string; status: string;
  people: { id: string; name: string; status: string }[]; lines: number; fresh: number; stock_mt: number; services: Record<string, Svc> };
const SVC: [string, string][] = [["loading", "Loading"], ["transport", "Transport to buyer"], ["unloading", "Unloading at site"]];
const MODES: [string, string][] = [["free", "Free"], ["per_mt", "₹ per MT"], ["on_request", "On request"], ["not_offered", "Not offered"]];

export function svcText(s: Svc) {
  return s.mode === "per_mt" ? `₹${s.rate}/MT` : MODES.find(([k]) => k === s.mode)?.[1] ?? "—";
}

export default function Warehouses() {
  const { ctx, reload: reloadCtx } = useStockist();
  const w = useLoad<Wh[]>("/api/v1/stockist/warehouses");
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Wh | null>(null);
  const { ask, node } = useReason();
  const manage = !!ctx?.can.warehouses;
  return (
    <Page title="Warehouses" actions={manage && <Btn tone="primary" icon={Plus} onClick={() => setAdding(true)}>Add warehouse</Btn>}>
      {!manage && <Note>You see the warehouses your owner assigned to you.</Note>}
      <State loading={w.loading && !w.data} error={w.error}>
        {w.data?.length ? (
          <div className="wh-grid">
            {w.data.map((x) => (
              <Card key={x.id} title={<>{x.name} {x.status !== "active" && <Badge v="deactivated" text="Inactive" />}</>}
                actions={manage && <span className="row-actions">
                  {x.status === "active" && <Btn size="xs" onClick={() => setEditing(x)}>Services & people</Btn>}
                  <Btn size="xs" tone="ghost" onClick={async () => {
                    const reason = await ask(x.status === "active" ? `Deactivate ${x.name}` : `Reactivate ${x.name}`,
                      { impact: x.status === "active" ? "Its stock is hidden from buyers. Stock held for deals must be cleared first." : undefined, confirm: x.status === "active" ? "Deactivate" : "Reactivate", danger: x.status === "active" });
                    if (reason && await act("POST", `/api/v1/stockist/warehouses/${x.id}/status`, { active: x.status !== "active", reason })) { void w.reload(); reloadCtx(); }
                  }}>{x.status === "active" ? "Deactivate" : "Reactivate"}</Btn></span>}>
                <div className="card-pad">
                  <div className="muted small">{x.address}</div>
                  <div className="muted small">{x.city}, {x.state} · GSTIN <span className="mono">{x.gstin}</span></div>
                  <div className="stat-strip slim">
                    <div><span>Stock lines</span><b>{x.lines}</b></div>
                    <div><span>Confirmed today</span><b className={x.fresh < x.lines ? "down" : undefined}>{x.fresh}</b></div>
                    <div><span>Available</span><b>{num(x.stock_mt, 1)} MT</b></div>
                  </div>
                  <div className="kv-inline">{SVC.map(([k, l]) => <span key={k}><small>{l}</small>{svcText(x.services[k])}</span>)}</div>
                  <div className="muted small" style={{ marginTop: 8 }}>People: {x.people.map((p) => p.name).join(", ") || "Only the owner"}</div>
                </div>
              </Card>
            ))}
          </div>
        ) : <Empty title="No warehouses yet" icon={WhIcon} />}
      </State>
      {adding && <AddWarehouse onClose={() => setAdding(false)} onDone={() => { setAdding(false); void w.reload(); reloadCtx(); }} />}
      {editing && <EditWarehouse w={editing} onClose={() => setEditing(null)} onDone={() => { setEditing(null); void w.reload(); }} />}
      {node}
    </Page>
  );
}

function usePeople() {
  return useLoad<{ people: { id: string; name: string; owner: boolean; status: string }[] }>("/api/v1/stockist/team");
}

function AddWarehouse({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [gstin, setGstin] = useState("");
  const [look, setLook] = useState<{ state: string; places: string[] } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [f, setF] = useState({ name: "", address: "", city: "", user_ids: [] as string[] });
  const team = usePeople();
  const staff = (team.data?.people ?? []).filter((p) => !p.owner && p.status !== "deactivated");
  return (
    <Drawer open title="Add warehouse" onClose={onClose}
      foot={<><Btn tone="ghost" onClick={onClose}>Cancel</Btn><Btn tone="primary" disabled={!look || f.name.length < 2 || f.address.length < 5 || f.city.length < 2}
        onClick={async () => { if (await act("POST", "/api/v1/stockist/warehouses", { gstin, ...f }, "Warehouse added.")) onDone(); }}>Add warehouse</Btn></>}>
      <Field label="GSTIN of the warehouse's state" hint="Must be registered under your company's PAN and active.">
        <span style={{ display: "flex", gap: 8 }}>
          <input className="ainput mono" value={gstin} maxLength={15} onChange={(e) => { setGstin(e.target.value.toUpperCase()); setLook(null); setErr(null); }} />
          <Btn disabled={gstin.length !== 15} onClick={async () => {
            try { setLook(await api("POST", "/api/v1/stockist/warehouses/lookup", { gstin })); setErr(null); } catch (e) { setErr((e as ApiError).message); }
          }}>Fetch</Btn>
        </span>
      </Field>
      {err && <Note tone="bad">{err}</Note>}
      {look && (
        <>
          <Field label={`Registered places in ${look.state}`}>
            <div className="choice-list">{look.places.map((p) => (
              <label key={p} className={"choice" + (f.address === p ? " on" : "")}><input type="radio" name="place" checked={f.address === p}
                onChange={() => setF({ ...f, address: p, city: (p.split(",").slice(-2, -1)[0] ?? "").trim() })} /> {p}</label>
            ))}</div>
          </Field>
          <div className="grid2">
            <Field label="Name"><input className="ainput" value={f.name} placeholder="e.g. Peenya yard" onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
            <Field label="City"><input className="ainput" value={f.city} onChange={(e) => setF({ ...f, city: e.target.value })} /></Field>
          </div>
          {!!staff.length && <Field label="People who work here">
            <div className="choice-list">{staff.map((p) => (
              <label key={p.id} className="choice"><input type="checkbox" checked={f.user_ids.includes(p.id)} onChange={(e) =>
                setF({ ...f, user_ids: e.target.checked ? [...f.user_ids, p.id] : f.user_ids.filter((x) => x !== p.id) })} /> {p.name}</label>
            ))}</div>
          </Field>}
        </>
      )}
    </Drawer>
  );
}

function EditWarehouse({ w, onClose, onDone }: { w: Wh; onClose: () => void; onDone: () => void }) {
  const [svc, setSvc] = useState<Record<string, Svc>>(w.services);
  const team = usePeople();
  const staff = (team.data?.people ?? []).filter((p) => !p.owner && p.status !== "deactivated");
  const [people, setPeople] = useState<string[]>(w.people.map((p) => p.id));
  return (
    <Drawer open title={w.name} sub="Services pre-fill every quote from this warehouse. They can be changed on a quote." onClose={onClose}
      foot={<><Btn tone="ghost" onClick={onClose}>Cancel</Btn><Btn tone="primary" onClick={async () => {
        const body = Object.fromEntries(Object.entries(svc).map(([k, v]) => [k, { mode: v.mode, rate: v.mode === "per_mt" ? Number(v.rate) : null }]));
        const a = await act("PUT", `/api/v1/stockist/warehouses/${w.id}/services`, body, "Saved.");
        const b = a && await act("PUT", `/api/v1/stockist/warehouses/${w.id}/people`, { user_ids: people }, "Saved.");
        if (a && b) onDone();
      }}>Save</Btn></>}>
      <h3 className="section-title">Services I offer</h3>
      {SVC.map(([k, l]) => (
        <div key={k} className="svc-row">
          <span className="grow">{l}</span>
          <select className="aselect" aria-label={`${l} pricing`} value={svc[k].mode} onChange={(e) => setSvc({ ...svc, [k]: { mode: e.target.value, rate: e.target.value === "per_mt" ? svc[k].rate ?? 0 : null } })}>
            {MODES.map(([m, ml]) => <option key={m} value={m}>{ml}</option>)}
          </select>
          {svc[k].mode === "per_mt" && <input className="ainput" style={{ width: 110 }} type="number" min={1} aria-label={`${l} ₹ per MT`} value={svc[k].rate ?? ""}
            onChange={(e) => setSvc({ ...svc, [k]: { mode: "per_mt", rate: Number(e.target.value) } })} />}
        </div>
      ))}
      <h3 className="section-title">People</h3>
      {staff.length ? <div className="choice-list">{staff.map((p) => (
        <label key={p.id} className="choice"><input type="checkbox" checked={people.includes(p.id)} onChange={(e) =>
          setPeople(e.target.checked ? [...people, p.id] : people.filter((x) => x !== p.id))} /> {p.name}</label>
      ))}</div> : <p className="muted">Add Stockist admins in Team first.</p>}
    </Drawer>
  );
}
