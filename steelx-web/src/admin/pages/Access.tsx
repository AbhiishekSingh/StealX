import { Lock } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { useAuth } from "../../lib/auth";
import { act, Badge, Btn, Field, label, Modal, Page, State, Table, Tabs, useLoad, useReason, when, useDialog } from "../kit";

type Row = Record<string, any>;
type Matrix = { columns: { id: string; code: string; name: string; login: string; custom: boolean }[];
  rows: { perm: string; label: string; options: string[]; money: boolean; cells: Record<string, string> }[] };
const OPT: Record<string, string> = { yes: "Yes", view: "View", approved_only: "Approved only", responds: "Responds", no: "No" };

export default function Access() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "table";
  const { can } = useAuth();
  const pending = useLoad<Row[]>("/api/v1/admin/access/requests");
  return (
    <Page title="Roles & access">
      <Tabs tabs={[["table", "Who can do what"], ["roles", "Roles"], ["pending", "Waiting for approval", pending.data?.length], ["history", "Access history"]]}
        value={tab} onChange={(t) => setParams({ tab: t })} />
      {tab === "table" && <MatrixEditor canEdit={can("admin.access.manage")} onPending={() => void pending.reload()} />}
      {tab === "roles" && <Roles canEdit={can("admin.access.manage")} />}
      {tab === "pending" && <Pending list={pending} />}
      {tab === "history" && <HistoryTab />}
    </Page>
  );
}

function MatrixEditor({ canEdit, onPending }: { canEdit: boolean; onPending: () => void }) {
  const m = useLoad<Matrix>("/api/v1/admin/access/matrix");
  const { ask, node } = useReason();
  const change = async (roleId: string, row: Matrix["rows"][0], value: string, colName: string) => {
    const reason = await ask(`${colName}: “${row.label}” → ${OPT[value]}`, {
      hint: row.money ? "This is a money right. It will wait for a second Super admin before it applies." : "Applies to everyone with this role on their next request.",
      confirm: row.money ? "Send for approval" : "Apply change" });
    if (!reason) return;
    const r = await act<{ status: string }>("POST", "/api/v1/admin/access/matrix", { role_id: roleId, perm: row.perm, value, reason });
    if (r) { void m.reload(); if (r.status === "pending") onPending(); }
  };
  const channel = async (col: Matrix["columns"][0], value: string) => {
    const reason = await ask(`${col.name}: login → ${label(value)}`, { hint: "Sets the default for new users of this role. Existing users are changed too." });
    if (reason && await act("POST", `/api/v1/admin/access/roles/${col.id}/channel`, { channel: value, reason, apply_to_users: true })) void m.reload();
  };
  return (
    <State loading={m.loading && !m.data} error={m.error}>
      {m.data && (
        <div className="atable-wrap">
          <table className="atable matrix">
            <thead><tr><th>Action</th>{m.data.columns.map((c) => <th key={c.id}>{c.name}</th>)}</tr></thead>
            <tbody>
              {m.data.rows.map((r) => (
                <tr key={r.perm}>
                  <td>{r.label}{r.money && <span className="money-tag" title="Changes need a second Super admin"><Lock size={11} /> Needs 2nd approval</span>}</td>
                  {m.data!.columns.map((c) => {
                    const v = r.cells[c.id];
                    return (
                      <td key={c.id}>
                        {canEdit ? (
                          <span className={"pill-select v-" + v}><select value={v} aria-label={`${r.label} for ${c.name}`} onChange={(e) => change(c.id, r, e.target.value, c.name)}>
                            {r.options.map((o) => <option key={o} value={o}>{OPT[o]}</option>)}
                          </select></span>
                        ) : <span className={"pill-static " + (v === "no" ? "muted" : "")} style={v === "yes" ? { background: "var(--straw)", color: "var(--on-straw)" } : v === "no" ? {} : { background: "var(--straw-soft)", color: "var(--straw)" }}>{OPT[v]}</span>}
                      </td>
                    );
                  })}
                </tr>
              ))}
              <tr>
                <td><b>Sign-in channel</b><small>Web, app or both</small></td>
                {m.data.columns.map((c) => (
                  <td key={c.id}>{canEdit ? (
                    <span className="pill-select"><select value={c.login} aria-label={`Login for ${c.name}`} onChange={(e) => channel(c, e.target.value)}>
                      <option value="web">Web</option><option value="app">App</option><option value="both">Both</option>
                    </select></span>) : label(c.login)}</td>
                ))}
              </tr>
            </tbody>
          </table>
        </div>
      )}
      {node}
    </State>
  );
}

function Roles({ canEdit }: { canEdit: boolean }) {
  const r = useLoad<Row[]>("/api/v1/admin/access/roles");
  const [form, setForm] = useState<{ name: string; org_type: string; clone_from: string; description: string; reason: string } | null>(null);
  const [perms, setPerms] = useState<{ role: Row; rows: Row[] } | null>(null);
  const { ask, node } = useReason();
  const dlg = useDialog();
  return (
    <>
      {canEdit && <p><Btn tone="primary" onClick={() => setForm({ name: "", org_type: "stockist", clone_from: "", description: "", reason: "" })}>Create or clone a role</Btn></p>}
      <State loading={r.loading && !r.data} error={r.error}>
        <Table rows={r.data ?? []} cols={[
          { key: "name", label: "Role", render: (x) => <>{x.name}<small>{x.system ? "Default role" : "Custom role"}{x.description ? ` · ${x.description}` : ""}</small></> },
          { key: "side", label: "Side", render: (x) => label(x.org_type) }, { key: "login", label: "Login", render: (x) => label(x.login) },
          { key: "users", label: "Users", num: true }, { key: "perms", label: "Rights", num: true, render: (x) => x.permissions },
          { key: "status", label: "Status", render: (x) => <Badge v={x.status === "active" ? "active" : "deactivated"} text={label(x.status)} /> },
          { key: "a", label: "", render: (x) => (
            <span style={{ display: "flex", gap: 6, justifyContent: "flex-end" }}>
              <Btn onClick={async () => setPerms({ role: x, rows: await (await fetch(`/api/v1/admin/access/roles/${x.id}/permissions`, { credentials: "same-origin" })).json() })}>Rights</Btn>
              {canEdit && <Btn onClick={() => setForm({ name: `${x.name} copy`, org_type: x.org_type, clone_from: x.id, description: "", reason: "" })}>Clone</Btn>}
              {canEdit && <Btn onClick={async () => {
                const name = await dlg.prompt(`Rename ${x.name}`, "New role name", x.name, { confirm: "Continue" }); if (!name || name === x.name) return;
                const reason = await ask(`Rename ${x.name} to ${name}`);
                if (reason && await act("PATCH", `/api/v1/admin/access/roles/${x.id}`, { name, reason })) void r.reload();
              }}>Rename</Btn>}
              {canEdit && x.code !== "super_admin" && <Btn onClick={async () => {
                const next = x.status === "active" ? "inactive" : "active";
                const reason = await ask(`${next === "inactive" ? "Deactivate" : "Reactivate"} ${x.name}`, { danger: next === "inactive" });
                if (reason && await act("PATCH", `/api/v1/admin/access/roles/${x.id}`, { status: next, reason })) void r.reload();
              }}>{x.status === "active" ? "Deactivate" : "Reactivate"}</Btn>}
            </span>) },
        ]} />
      </State>
      {form && (
        <Modal open title={form.clone_from ? "Clone role" : "Create role"} onClose={() => setForm(null)}>
          <div className="grid2">
            <Field label="Name"><input className="ainput" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
            {!form.clone_from && <Field label="Side"><select className="aselect" value={form.org_type} onChange={(e) => setForm({ ...form, org_type: e.target.value })}>
              <option value="stockist">Stockist</option><option value="buyer">Buyer</option><option value="nbfc">NBFC</option><option value="platform">Platform staff</option></select></Field>}
            <Field label="Description"><input className="ainput" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field>
          </div>
          <Field label="Reason"><input className="ainput" value={form.reason} onChange={(e) => setForm({ ...form, reason: e.target.value })} /></Field>
          <div className="modal-actions">
            <button className="btn btn-quiet sm" onClick={() => setForm(null)}>Cancel</button>
            <Btn tone="primary" disabled={form.name.length < 2 || form.reason.length < 3} onClick={async () => {
              if (await act("POST", "/api/v1/admin/access/roles", { ...form, clone_from: form.clone_from || null }, "Role created. Set its rights in the table.")) { setForm(null); void r.reload(); }
            }}>Save</Btn>
          </div>
        </Modal>
      )}
      {perms && (
        <Modal open title={`Rights of ${perms.role.name}`} onClose={() => setPerms(null)}>
          <Table rows={perms.rows} empty="This role has no rights yet." cols={[{ key: "code", label: "Right" }, { key: "scope", label: "Scope", render: (p) => label(p.scope) }, { key: "level", label: "Level", render: (p) => label(p.level) }]} />
        </Modal>
      )}
      {node}{dlg.node}
    </>
  );
}

function Pending({ list }: { list: { data: Row[] | null; loading: boolean; error: string | null; reload: () => Promise<void> } }) {
  const { ask, node } = useReason();
  return (
    <State loading={list.loading && !list.data} error={list.error}>
      <Table rows={list.data ?? []} empty="Nothing is waiting. Money and privileged changes appear here until a second Super admin decides." cols={[
        { key: "summary", label: "Change", render: (r) => <>{r.summary}<small>Reason: {r.reason}</small></> },
        { key: "by", label: "Asked by", render: (r) => <>{r.requested_by}<small>{when(r.requested_at)}</small></> },
        { key: "a", label: "", render: (r) => r.mine ? <span className="muted small">Your request: another Super admin must decide</span> : (
          <span style={{ display: "flex", gap: 6, justifyContent: "flex-end" }}>
            <Btn tone="primary" onClick={async () => { if (await act("POST", `/api/v1/admin/access/requests/${r.id}`, { approve: true }, "Approved and applied.")) void list.reload(); }}>Approve</Btn>
            <Btn tone="danger" onClick={async () => { const note = await ask("Reject this change", { danger: true, confirm: "Reject" }); if (note && await act("POST", `/api/v1/admin/access/requests/${r.id}`, { approve: false, note }, "Rejected.")) void list.reload(); }}>Reject</Btn>
          </span>) },
      ]} />
      {node}
    </State>
  );
}

function HistoryTab() {
  const h = useLoad<Row[]>("/api/v1/admin/access/history");
  return (
    <State loading={h.loading && !h.data} error={h.error}>
      <Table rows={h.data ?? []} empty="No access changes yet." cols={[
        { key: "at", label: "When", render: (r) => when(r.at) }, { key: "by", label: "By", render: (r) => r.by ?? "—" },
        { key: "what", label: "What", render: (r) => r.summary ?? label(r.action.replace("access.", "")) },
        { key: "chg", label: "Old → new", render: (r) => r.old !== null || r.new !== null ? `${typeof r.old === "object" ? "…" : r.old ?? "—"} → ${typeof r.new === "object" ? "updated" : r.new ?? "—"}` : "—" },
        { key: "reason", label: "Why", render: (r) => r.reason ?? "—" },
      ]} />
    </State>
  );
}
