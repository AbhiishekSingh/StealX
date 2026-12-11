import { useState } from "react";
import { Link } from "react-router-dom";

import { act, Badge, Btn, Field, Page, State, Table, Toasts, useLoad, when, useDialog } from "../admin/kit";
import { Brand } from "../components/ui";

type Row = Record<string, any>;

/** Owners add and manage their own staff (Stockist admins / Purchase managers). No Steel Exchange approval needed. */
export default function CompanyTeam() {
  const t = useLoad<{ staff: Row[]; warehouses: Row[]; can_add_role: string | null }>("/api/v1/company/staff");
  const [f, setF] = useState({ name: "", mobile: "", warehouse_ids: [] as string[] });
  const dlg = useDialog();
  const role = t.data?.can_add_role === "stockist_admin" ? "Stockist admin" : "Purchase manager";
  return (
    <>
      <header className="top"><Brand /><span className="grow" /><Link className="btn btn-quiet" to="/home">Back to workspace</Link></header>
      <Page title="Your team">
        <State loading={t.loading && !t.data} error={t.error}>
          {t.data && (
            <>
              <div className="board-item" style={{ padding: 16 }}>
                <div className="grid3">
                  <Field label="Name"><input className="ainput" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
                  <Field label="Mobile"><input className="ainput" inputMode="numeric" value={f.mobile} onChange={(e) => setF({ ...f, mobile: e.target.value })} /></Field>
                  {!!t.data.warehouses.length && <Field label="Warehouses"><select className="aselect" multiple size={3} value={f.warehouse_ids} onChange={(e) => setF({ ...f, warehouse_ids: Array.from(e.target.selectedOptions).map((o) => o.value) })}>
                    {t.data.warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}</select></Field>}
                </div>
                <p><Btn tone="primary" disabled={f.name.length < 2 || f.mobile.length < 10} onClick={async () => { if (await act("POST", "/api/v1/company/staff", f, `${role} added. They can sign in with their mobile now.`)) { setF({ name: "", mobile: "", warehouse_ids: [] }); void t.reload(); } }}>Add {role}</Btn></p>
              </div>
              <Table rows={t.data.staff} cols={[
                { key: "name", label: "Person", render: (u) => <>{u.name}<small>{u.phone}</small></> }, { key: "roles", label: "Role", render: (u) => u.roles.join(", ") },
                { key: "wh", label: "Warehouses", render: (u) => u.warehouses.join(", ") || "—" }, { key: "status", label: "Status", render: (u) => <Badge v={u.status} /> },
                { key: "last", label: "Last sign-in", num: true, render: (u) => when(u.last_login_at) },
                { key: "a", label: "", render: (u) => u.manageable ? (
                  <span style={{ display: "flex", gap: 6, justifyContent: "flex-end" }}>
                    {u.status === "suspended" ? <Btn onClick={async () => { if (await act("POST", `/api/v1/company/staff/${u.id}`, { action: "reactivate" })) void t.reload(); }}>Reactivate</Btn>
                      : u.status !== "deactivated" && <Btn onClick={async () => { if (await act("POST", `/api/v1/company/staff/${u.id}`, { action: "suspend" })) void t.reload(); }}>Suspend</Btn>}
                    {u.status !== "deactivated" && <Btn tone="danger" onClick={async () => { if (await dlg.confirm(`Remove ${u.name}`, "They lose access straight away. Their past actions stay in the record.", { confirm: "Remove", danger: true }) && await act("POST", `/api/v1/company/staff/${u.id}`, { action: "remove" })) void t.reload(); }}>Remove</Btn>}
                  </span>) : null },
              ]} />
            </>
          )}
        </State>
      </Page>
      {dlg.node}
      <Toasts />
    </>
  );
}
