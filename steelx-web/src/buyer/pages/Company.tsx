/* eslint-disable @typescript-eslint/no-explicit-any */
import { Upload, UserPlus } from "lucide-react";
import { useRef, useState } from "react";

import { Badge, Btn, Card, Drawer, Empty, Field, Note, Page, State, Table, Toggle, act, compactInr, day, inr, label, toast, useDialog, useLoad, when } from "../../admin/kit";
import { upload, ApiError } from "../../lib/api";
import { useBuyer } from "../BuyerShell";

// ================================================================ credit & EMIs

type Credit = {
  nbfc: string | null; status: string | null; limit: number | null; used: number | null; available: number | null; emi_status: string | null; full: boolean;
  consent?: { given: boolean; at: string | null; text_version: string | null };
  documents?: { id: string; type: string; status: string; reason: string | null; note: string | null; requested_at: string; version: number }[];
  emis?: { order_no: string; seq: number; due: string; amount: number; principal: number; interest: number; status: string; paid_at: string | null }[];
};

export function Credit() {
  const { reload: reloadCtx } = useBuyer();
  const c = useLoad<Credit>("/api/v1/buyer/credit");
  const dlg = useDialog();
  const x = c.data;
  const pct = x?.limit ? Math.min(100, ((x.used ?? 0) / x.limit) * 100) : 0;
  const nextDue = x?.emis?.find((e) => e.status !== "paid");
  return (
    <Page title="Credit & EMIs">
      <State loading={c.loading && !c.data} error={c.error}>
        {x && <>
          <div className="buyer-kpis">
            <div className="kpi"><span>Credit limit</span><b>{x.limit !== null ? compactInr(x.limit) : "—"}</b><span className="delta">{x.nbfc ?? "No NBFC yet"} · {label(x.status)}</span></div>
            <div className="kpi"><span>Used</span><b>{x.used !== null ? compactInr(x.used) : "—"}</b><span className="delta">orders on credit</span></div>
            <div className="kpi"><span>Available</span><b className={x.available !== null && x.limit && x.available < x.limit * 0.1 ? "down" : "up"}>{x.available !== null ? compactInr(x.available) : "—"}</b>
              <span className="delta">for new orders</span></div>
            <div className="kpi"><span>Repayments</span><b>{x.emi_status ?? "—"}</b><span className="delta">{nextDue ? `next ${inr(nextDue.amount)} on ${day(nextDue.due)}` : "nothing due"}</span></div>
          </div>
          {x.limit !== null && <div className="meter" role="img" aria-label={`${pct.toFixed(0)}% of the limit used`}><i style={{ width: `${pct}%` }} /></div>}
          {!x.full ? <Note>Your Buyer owner manages consent, documents and EMIs with the NBFC. Orders above the available credit are held by the NBFC.</Note> : <>
            <Card title="Sharing with NBFCs" pad>
              <label className="toggle-row">
                <Toggle checked={!!x.consent?.given} label="Share my company's details with NBFCs" onChange={async (v) => {
                  if (!v && !(await dlg.confirm("Stop sharing with NBFCs", "NBFCs won't get your details as a new lead. Existing credit and orders aren't affected.", { confirm: "Stop sharing", danger: true }))) return;
                  if (await act("POST", "/api/v1/buyer/credit/consent", { give: v }, v ? "Consent given." : "Consent withdrawn.")) void c.reload();
                }} />
                Share my company's details with NBFCs on Steel Exchange to get credit offers
              </label>
              <p className="muted small">{x.consent?.given ? `Given ${when(x.consent.at)} (consent text ${x.consent.text_version}). You can withdraw at any time.` : "Not given. NBFCs can't see your company as a lead."}</p>
            </Card>
            <Card title="Documents the NBFC asked for">
              {x.documents?.length ? x.documents.map((d) => <DocRow key={d.id} d={d} onDone={() => { void c.reload(); reloadCtx(); }} />)
                : <Empty title="Nothing requested" />}
            </Card>
            <Card title="EMI schedule">
              <Table rows={x.emis ?? []} rowKey={(e) => `${e.order_no}-${e.seq}`} empty="No EMIs yet" cols={[
                { key: "o", label: "Order", render: (e) => <><b>{e.order_no}</b><small>EMI {e.seq}</small></> },
                { key: "d", label: "Due", render: (e) => day(e.due) },
                { key: "p", label: "Principal", num: true, render: (e) => inr(e.principal) },
                { key: "i", label: "Interest", num: true, render: (e) => inr(e.interest) },
                { key: "a", label: "Amount", num: true, render: (e) => <b>{inr(e.amount)}</b> },
                { key: "s", label: "Status", render: (e) => <><Badge v={e.status === "paid" ? "approved" : e.status === "overdue" ? "failed" : "pending"} text={label(e.status)} />{e.paid_at && <small>{day(e.paid_at)}</small>}</> },
              ]} />
            </Card>
          </>}
        </>}
      </State>
      {dlg.node}
    </Page>
  );
}

function DocRow({ d, onDone }: { d: NonNullable<Credit["documents"]>[number]; onDone: () => void }) {
  const ref = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  return (
    <div className="doc-row">
      <div className="grow">
        <b>{d.type}</b>
        <small>Asked {day(d.requested_at)} · version {d.version}{d.reason ? ` · ${d.reason}` : ""}</small>
        {d.note && <small>{d.note}</small>}
      </div>
      <Badge v={d.status} text={d.status === "reupload" ? "Upload again" : undefined} />
      {d.status !== "approved" && <>
        <Btn icon={Upload} disabled={busy} onClick={() => ref.current?.click()}>{d.status === "reupload" ? "Upload again" : "Replace"}</Btn>
        <input ref={ref} hidden type="file" accept="application/pdf,image/png,image/jpeg" aria-label={`Upload ${d.type}`} onChange={async (e) => {
          const f = e.target.files?.[0];
          if (!f) return;
          const fd = new FormData();
          fd.append("file", f);
          setBusy(true);
          try { await upload(`/api/v1/buyer/credit/documents/${d.id}`, fd); toast(`${d.type} uploaded. The NBFC will review it.`); onDone(); }
          catch (err) { toast((err as ApiError).message, "bad"); } finally { setBusy(false); e.target.value = ""; }
        }} />
      </>}
    </div>
  );
}

// ================================================================ team (Purchase managers)

export function Team() {
  const t = useLoad<{ staff: any[]; warehouses: any[]; can_add_role: string | null }>("/api/v1/company/staff");
  const [adding, setAdding] = useState(false);
  const dlg = useDialog();
  const go = async (u: any, action: string, msg: string) => { if (await act("POST", `/api/v1/company/staff/${u.id}`, { action }, msg)) void t.reload(); };
  return (
    <Page title="Team" actions={<Btn tone="primary" icon={UserPlus} onClick={() => setAdding(true)}>Add Purchase manager</Btn>}>
      <Note>Purchase managers can find steel, send enquiries, negotiate and buy at shown prices. Deals they agree still need your approval.</Note>
      <State loading={t.loading && !t.data} error={t.error}>
        <Table rows={t.data?.staff ?? []} empty="Nobody yet" cols={[
          { key: "name", label: "Person", render: (u) => <>{u.name}<small>{u.phone}</small></> },
          { key: "roles", label: "Role", render: (u) => u.roles.join(", ") },
          { key: "status", label: "Status", render: (u) => <Badge v={u.status} /> },
          { key: "last", label: "Last sign-in", num: true, render: (u) => when(u.last_login_at) },
          { key: "a", label: "", render: (u) => u.manageable && u.status !== "deactivated" && (
            <span className="row-actions">
              {u.status === "suspended" ? <Btn size="xs" onClick={() => go(u, "reactivate", `${u.name} can sign in again.`)}>Reactivate</Btn>
                : <Btn size="xs" onClick={() => go(u, "suspend", `${u.name} is suspended.`)}>Suspend</Btn>}
              <Btn size="xs" tone="danger" onClick={async () => {
                if (await dlg.confirm(`Remove ${u.name}`, "They lose access straight away. Their past actions stay in the record.", { confirm: "Remove", danger: true })) await go(u, "remove", `${u.name} removed.`);
              }}>Remove</Btn>
            </span>) },
        ]} />
      </State>
      {adding && <AddPerson onClose={() => setAdding(false)} onDone={() => { setAdding(false); void t.reload(); }} />}
      {dlg.node}
    </Page>
  );
}

function AddPerson({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState({ name: "", mobile: "" });
  return (
    <Drawer open title="Add Purchase manager" sub="They sign in with their mobile number and an OTP." onClose={onClose}
      foot={<><Btn tone="ghost" onClick={onClose}>Cancel</Btn><Btn tone="primary" disabled={f.name.trim().length < 2 || f.mobile.replace(/\D/g, "").length < 10}
        onClick={async () => { if (await act("POST", "/api/v1/company/staff", { ...f, warehouse_ids: [] }, "Purchase manager added. They can sign in with their mobile now.")) onDone(); }}>Add</Btn></>}>
      <div className="grid2">
        <Field label="Name"><input className="ainput" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} autoFocus /></Field>
        <Field label="Mobile"><input className="ainput" inputMode="numeric" value={f.mobile} onChange={(e) => setF({ ...f, mobile: e.target.value })} /></Field>
      </div>
    </Drawer>
  );
}
