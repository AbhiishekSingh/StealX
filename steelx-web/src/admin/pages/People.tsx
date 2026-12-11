import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { useAuth } from "../../lib/auth";
import { act, Badge, Btn, day, Field, KV, label, Modal, Page, qs, State, Table, Tabs, useLoad, useReason, when, EntHead, ago, Card, Toggle, Ent } from "../kit";

type Row = Record<string, any>;

// ================================================================ users (D13 filters)

export function Users() {
  const nav = useNavigate();
  const [f, setF] = useState({ q: "", org_id: "", role: "", status: "", last_login: "" });
  const list = useLoad<Row[]>(`/api/v1/admin/users${qs(f)}`, [JSON.stringify(f)]);
  const orgs = useLoad<{ rows: Row[] }>("/api/v1/admin/orgs");
  const roles = useLoad<Row[]>("/api/v1/admin/access/roles");
  const set = (k: string, v: string) => setF({ ...f, [k]: v });
  return (
    <Page title="Users">
      <div className="filters">
        <input className="ainput" placeholder="Name, mobile or email" value={f.q} onChange={(e) => set("q", e.target.value)} aria-label="Search" />
        <select className="aselect" value={f.org_id} onChange={(e) => set("org_id", e.target.value)} aria-label="Company">
          <option value="">All companies</option>{orgs.data?.rows.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select>
        <select className="aselect" value={f.role} onChange={(e) => set("role", e.target.value)} aria-label="Role">
          <option value="">All roles</option>{roles.data?.filter((r) => r.org_type !== "platform").map((r) => <option key={r.id} value={r.code}>{r.name}</option>)}
        </select>
        <select className="aselect" value={f.status} onChange={(e) => set("status", e.target.value)} aria-label="Status">
          <option value="">Any status</option>{["active", "invited", "suspended", "deactivated"].map((s) => <option key={s} value={s}>{label(s)}</option>)}
        </select>
        <select className="aselect" value={f.last_login} onChange={(e) => set("last_login", e.target.value)} aria-label="Last sign-in">
          <option value="">Any last sign-in</option><option value="today">Today</option><option value="7d">Last 7 days</option>
          <option value="30d">Last 30 days</option><option value="not30">Not in 30 days</option><option value="never">Never</option>
        </select>
      </div>
      <State loading={list.loading && !list.data} error={list.error}>
        <Table rows={list.data ?? []} onRow={(r) => nav(`/admin/users/${r.id}`)} empty="No users match these filters." cols={[
          { key: "name", label: "Person", render: (u) => <Ent name={u.name} round sub={u.phone ?? u.email} /> },
          { key: "org", label: "Company", render: (u) => <>{u.org.name}<small>{label(u.org.type)}</small></> },
          { key: "roles", label: "Role", render: (u) => u.roles.join(", ") },
          { key: "status", label: "Status", render: (u) => <Badge v={u.status} /> },
          { key: "ch", label: "Signs in on", render: (u) => label(u.login_channel) },
          { key: "last", label: "Last sign-in", num: true, render: (u) => u.last_login_at ? when(u.last_login_at) : <span className="muted">Never</span> },
        ]} />
      </State>
    </Page>
  );
}

const CAT: Record<string, string> = { portal: "Sign-in portals", admin: "Admin panel", trading: "Trading", fulfilment: "Fulfilment", company: "Company", finance: "Finance" };

export function UserPage() {
  const { id } = useParams();
  const { can, user: me } = useAuth();
  const u = useLoad<Row>(`/api/v1/admin/users/${id}`, [id]);
  const { ask, node } = useReason();
  const [grant, setGrant] = useState<{ perm: string; effect: string; expires: string } | null>(null);
  const [roleAdd, setRoleAdd] = useState("");
  const d = u.data;
  const manageUsers = can("admin.users.manage");
  const manageAccess = can("admin.access.manage");
  const nav = useNavigate();
  const reload = () => void u.reload();
  const simple = async (path: string, title: string, opts: { danger?: boolean; hint?: string } = {}) => {
    const reason = await ask(title, { ...opts, confirm: title.split(" ")[0] });
    if (reason && await act("POST", `/api/v1/admin/users/${id}/${path}`, { reason })) reload();
  };

  return (
    <Page title={d?.name ?? "User"} crumbs={d?.is_staff ? [["Admin team", "/admin/team"], [d.name]] : [["Users", "/admin/users"], [d?.name ?? "User"]]}
      head={d ? <EntHead name={d.name} round
        meta={<><Badge v={d.status} />{d.roles.map((r: Row) => <span key={r.name} className="chip">{r.name}</span>)}
          <span className="muted small">at <Link to={d.is_staff ? "/admin/team" : `/admin/orgs/${d.org.id}`}>{d.org.name}</Link></span></>}
        kpis={[["Signs in with", d.login_method === "otp" ? "Mobile OTP" : "Password + MFA"], ["Last sign-in", d.last_login_at ? ago(d.last_login_at) : "Never"], ["Added", day(d.created_at)]]}
        actions={<>
        {can("admin.view_as.manage") && !d.is_staff && d.status === "active" && <Btn onClick={() => nav(`/admin/view-as?user=${d.id}`)}>View as user</Btn>}
        {manageUsers && <>
          <Btn onClick={() => simple("force-logout", "Sign out everywhere", { hint: "Ends every session this person has open." })}>Force logout</Btn>
          {d.status === "active" && d.id !== me?.id && <Btn tone="danger" onClick={() => simple("suspend", "Suspend user", { danger: true })}>Suspend</Btn>}
          {["suspended", "deactivated"].includes(d.status) && <Btn onClick={() => simple("reactivate", "Reactivate user")}>Reactivate</Btn>}
          <Btn onClick={() => simple("reset-sign-in", d.login_method === "otp" ? "Reset OTP device" : "Reset password",
            { hint: d.login_method === "otp" ? "Signs them out everywhere; they sign in again with a code to their mobile." : "Signs them out and sends a password reset link." })}>
            {d.login_method === "otp" ? "Reset OTP device" : "Reset password"}</Btn>
          {d.login_method === "password_mfa" && <Btn onClick={() => simple("reset-mfa", "Reset authenticator", { hint: "They'll register a new authenticator from a fresh set-up link." })}>Reset MFA</Btn>}
          {d.status === "invited" && <Btn onClick={async () => { await act("POST", `/api/v1/admin/users/${id}/resend-invite`); }}>Resend invite</Btn>}
          {d.status !== "deactivated" && d.id !== me?.id && <Btn tone="danger" onClick={() => simple("deactivate", "Deactivate user", { danger: true, hint: "Soft: history is kept." })}>Deactivate</Btn>}
        </>}
      </>} /> : undefined}>
      <State loading={u.loading && !d} error={u.error}>
        {d && (
          <>
            <KV items={[["Mobile", d.phone], ["Email", d.email], ["Signs in with", d.login_method === "otp" ? "Mobile + OTP" : "Email + password + authenticator"],
              ["Signs in on", label(d.login_channel)], ["Authenticator", d.login_method === "otp" ? "Not used" : d.mfa ? "Set up" : "Not set up"],
              ["Warehouses", d.warehouses.map((w: Row) => w.name).join(", ") || "—"], ["Last sign-in", when(d.last_login_at)], ["Added", day(d.created_at)],
              ["Locked until", d.locked_until ? when(d.locked_until) : "Not locked"]]} />
            {manageAccess && (
              <div className="actionbar">
                <select className="aselect" defaultValue="" aria-label="Login channel" onChange={async (e) => {
                  const ch = e.target.value; e.target.value = "";
                  if (!ch) return;
                  const reason = await ask(`Change login to ${ch}`);
                  if (reason && await act("POST", `/api/v1/admin/users/${id}/channel`, { channel: ch, reason })) reload();
                }}><option value="">Change login channel…</option><option value="web">Web</option><option value="app">App</option><option value="both">Both</option></select>
                <select className="aselect" value={roleAdd} onChange={(e) => setRoleAdd(e.target.value)} aria-label="Role">
                  <option value="">Add a role…</option>{d.all_roles.filter((r: Row) => !d.roles.find((x: Row) => x.id === r.id)).map((r: Row) => <option key={r.id} value={r.id}>{r.name}</option>)}
                </select>
                <Btn disabled={!roleAdd} onClick={async () => { const reason = await ask("Add role"); if (reason && await act("POST", `/api/v1/admin/users/${id}/roles`, { role_id: roleAdd, action: "add", reason })) { setRoleAdd(""); reload(); } }}>Add role</Btn>
                {d.roles.length > 1 && d.roles.map((r: Row) => <Btn key={r.id} onClick={async () => { const reason = await ask(`Remove role ${r.name}`, { danger: true }); if (reason && await act("POST", `/api/v1/admin/users/${id}/roles`, { role_id: r.id, action: "remove", reason })) reload(); }}>Remove {r.name}</Btn>)}
              </div>
            )}
            <h3>What this person can do</h3>
            {Object.entries((d.can as Row[]).reduce((g: Record<string, Row[]>, c: Row) => { (g[c.category || "other"] ??= []).push(c); return g; }, {})).map(([cat, rows]) => (
              <Card key={cat} title={CAT[cat] ?? label(cat)}>
                {rows.map((c) => (
                  <div className="right-row" key={c.code}>
                    <div>
                      {c.label}{c.risk === "money" && <span className="money-tag">money · 2nd approval</span>}
                      <div className="src">
                        {c.from_roles.length ? `From ${c.from_roles.join(", ")}` : "Not in their roles"}
                        {c.personal.map((p: Row) => <span key={p.id}> · personal {p.effect}{p.expires_at ? ` until ${day(p.expires_at)}` : ""} ({p.reason})
                          {manageAccess && <> <button className="link-btn" onClick={async () => { const reason = await ask("Remove this personal change"); if (reason && await act("POST", `/api/v1/admin/users/${id}/overrides/${p.id}/end`, { reason })) reload(); }}>Undo</button></>}</span>)}
                      </div>
                    </div>
                    <span className="muted small">{c.effective ? "Can" : "Can't"}</span>
                    <Toggle checked={c.effective} disabled={!manageAccess} label={`${c.label}: ${c.effective ? "remove" : "give"}`}
                      onChange={() => setGrant({ perm: c.code, effect: c.effective ? "revoke" : "grant", expires: "" })} />
                  </div>
                ))}
              </Card>
            ))}
            {manageAccess && <p><Btn onClick={() => setGrant({ perm: "", effect: "grant", expires: "" })}>Give another right</Btn></p>}
            <h3>Sign-in history</h3>
            <Table rows={d.sign_ins} empty="No sign-ins yet." cols={[
              { key: "at", label: "When", render: (s: Row) => when(s.at) }, { key: "action", label: "Event", render: (s: Row) => label(s.action.replace("auth.", "")) },
              { key: "outcome", label: "Outcome", render: (s: Row) => <Badge v={s.outcome} /> }, { key: "how", label: "How", render: (s: Row) => [s.method, s.channel].filter(Boolean).join(", ") || "—" },
              { key: "ip", label: "Network", render: (s: Row) => s.ip ?? "—" },
            ]} />
            <h3>Active sessions</h3>
            <Table rows={d.sessions} empty="No active sessions." cols={[
              { key: "ch", label: "Channel", render: (s: Row) => label(s.channel) }, { key: "ua", label: "Device", render: (s: Row) => <small>{s.user_agent ?? "—"}</small> },
              { key: "ip", label: "Network", render: (s: Row) => s.ip ?? "—" }, { key: "seen", label: "Last active", num: true, render: (s: Row) => when(s.last_seen_at) },
            ]} />
            <h3>Personal changes (all)</h3>
            <Table rows={d.overrides} empty="No personal changes. This person has exactly their role defaults." cols={[
              { key: "perm", label: "Right" }, { key: "effect", label: "Change", render: (o: Row) => label(o.effect) }, { key: "reason", label: "Reason" },
              { key: "by", label: "By", render: (o: Row) => <>{o.granted_by ?? "—"}<small>{when(o.granted_at)}</small></> },
              { key: "exp", label: "Until", render: (o: Row) => o.expires_at ? day(o.expires_at) : "No end" }, { key: "a", label: "", render: (o: Row) => o.active ? <Badge v="active" /> : <Badge v="closed" text="Ended" /> },
            ]} />
          </>
        )}
      </State>
      {grant && d && <GrantModal user={d} init={grant} onClose={() => setGrant(null)} onDone={() => { setGrant(null); reload(); }} />}
      {node}
    </Page>
  );
}

function GrantModal({ user, init, onClose, onDone }: { user: Row; init: { perm: string; effect: string; expires: string }; onClose: () => void; onDone: () => void }) {
  const [perm, setPerm] = useState(init.perm);
  const [effect, setEffect] = useState(init.effect);
  const [expires, setExpires] = useState(init.expires);
  const [reason, setReason] = useState("");
  const all = useLoad<Row[]>(`/api/v1/admin/access/roles`);
  const known = user.can.map((c: Row) => c.code);
  const catalogue = useLoad<Row>("/api/v1/admin/access/matrix");
  const options = Array.from(new Set([...known, ...(catalogue.data?.rows.map((r: Row) => r.perm) ?? [])])) as string[];
  return (
    <Modal open title={`Change a right for ${user.name}`} onClose={onClose}>
      <div className="grid2">
        <Field label="Right"><select className="aselect" value={perm} onChange={(e) => setPerm(e.target.value)}><option value="">Choose…</option>{options.sort().map((o) => <option key={o}>{o}</option>)}</select></Field>
        <Field label="Change"><select className="aselect" value={effect} onChange={(e) => setEffect(e.target.value)}><option value="grant">Give</option><option value="revoke">Remove</option></select></Field>
        <Field label="Until (optional)" hint="Leave blank for no end date"><input className="ainput" type="date" value={expires} onChange={(e) => setExpires(e.target.value)} /></Field>
      </div>
      <Field label="Reason"><textarea className="atext" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
      <div className="modal-actions">
        <button className="btn btn-quiet sm" onClick={onClose}>Cancel</button>
        <Btn tone="primary" disabled={!perm || reason.trim().length < 3} onClick={async () => {
          const r = await act<{ status: string }>("POST", `/api/v1/admin/users/${user.id}/overrides`, { perm, effect, expires_at: expires ? `${expires}T23:59:00+05:30` : null, reason });
          if (r) onDone();
        }}>Save</Btn>
      </div>
      <span hidden>{all.data?.length}</span>
    </Modal>
  );
}

// ================================================================ admin team

type Team = { modules: { key: string; label: string; default: string }[]; staff: Row[]; my_rights: Record<string, string>;
  can_create: boolean; is_super: boolean };
const LV = ["none", "view", "full"];
const LV_LABEL: Record<string, string> = { none: "No access", view: "View only", full: "Full" };

export function TeamPage() {
  const t = useLoad<Team>("/api/v1/admin/team");
  const { can } = useAuth();
  const [edit, setEdit] = useState<Row | null>(null);
  const [adding, setAdding] = useState<"officer" | "super_admin" | null>(null);
  const nav = useNavigate();
  const d = t.data;
  return (
    <Page title="Admin team"
      actions={d?.can_create && <>
        <Btn tone="primary" onClick={() => setAdding("officer")}>Add Verification officer</Btn>
        {d.is_super && <Btn onClick={() => setAdding("super_admin")}>Add Super admin</Btn>}
      </>}>
      <State loading={t.loading && !d} error={t.error}>
        {d && (
          <Table rows={d.staff} onRow={(s) => nav(`/admin/users/${s.id}`)} cols={[
            { key: "name", label: "Name", render: (s) => <Ent name={s.name} round sub={s.email} /> }, { key: "role", label: "Role", render: (s) => s.roles.join(", ") },
            { key: "rights", label: "Rights", render: (s) => s.super ? "Full on every module" : `${s.full} full · ${s.view} view only${s.create_officers ? " · can create officers" : ""}` },
            { key: "status", label: "Status", render: (s) => <Badge v={s.status} /> }, { key: "mfa", label: "Authenticator", render: (s) => s.mfa ? "Set up" : <span className="muted">Not yet</span> },
            { key: "last", label: "Last sign-in", num: true, render: (s) => when(s.last_login_at) },
            ...(can("admin.team.manage") ? [{ key: "e", label: "", render: (s: Row) => !s.super ? <span onClick={(e) => e.stopPropagation()}><Btn onClick={() => setEdit(s)}>Edit rights</Btn></span> : null }] : []),
          ]} />
        )}
      </State>
      {d && adding && <OfficerModal team={d} kind={adding} onClose={() => setAdding(null)} onDone={() => { setAdding(null); void t.reload(); }} />}
      {d && edit && <OfficerModal team={d} kind="edit" person={edit} onClose={() => setEdit(null)} onDone={() => { setEdit(null); void t.reload(); }} />}
    </Page>
  );
}

function OfficerModal({ team, kind, person, onClose, onDone }: { team: Team; kind: "officer" | "super_admin" | "edit"; person?: Row; onClose: () => void; onDone: () => void }) {
  const init = person ? person.rights : Object.fromEntries(team.modules.map((m) => [m.key, m.default]));
  const [rights, setRights] = useState<Record<string, string>>(init);
  const [create, setCreate] = useState<boolean>(person ? person.create_officers : true);
  const [f, setF] = useState({ name: "", email: "", mobile: "", reason: kind === "edit" ? "" : "New team member" });
  const ceiling = (m: string) => (team.is_super ? 2 : LV.indexOf(team.my_rights[m] ?? "none"));
  const submit = async () => {
    if (kind === "edit") {
      const r = await act("PUT", `/api/v1/admin/team/${person!.id}/rights`, { rights, create_officers: create, reason: f.reason });
      if (r) onDone();
      return;
    }
    const r = await act<{ pending_privileged?: boolean }>("POST", "/api/v1/admin/team", { kind: kind === "super_admin" ? "super_admin" : "officer", ...f, mobile: f.mobile || null, rights, create_officers: create });
    if (r) onDone();
  };
  return (
    <Modal open wide title={kind === "edit" ? `Rights for ${person!.name}` : kind === "super_admin" ? "Add Super admin" : "Add Verification officer"} onClose={onClose}>
      {kind !== "edit" && (
        <div className="grid3">
          <Field label="Name"><input className="ainput" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Work email"><input className="ainput" type="email" value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
          <Field label="Mobile (optional)"><input className="ainput" value={f.mobile} onChange={(e) => setF({ ...f, mobile: e.target.value })} /></Field>
        </div>
      )}
      {kind === "super_admin" ? <p className="muted">Needs a second Super admin's approval.</p> : (
        <>
          
          <table className="rights"><tbody>
            {team.modules.map((m) => (
              <tr key={m.key}>
                <td>{m.label}</td>
                <td style={{ textAlign: "right" }}>
                  <span className="seg" role="group" aria-label={m.label}>
                    {LV.map((lv, i) => <button key={lv} className={rights[m.key] === lv ? "on" : ""} disabled={i > ceiling(m.key)} onClick={() => setRights({ ...rights, [m.key]: lv })}>{LV_LABEL[lv]}</button>)}
                  </span>
                </td>
              </tr>
            ))}
            <tr><td>Can create other Verification officers</td><td style={{ textAlign: "right" }}><input type="checkbox" checked={create} onChange={(e) => setCreate(e.target.checked)} aria-label="Can create officers" /></td></tr>
          </tbody></table>
        </>
      )}
      <Field label="Reason"><input className="ainput" value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} /></Field>
      <div className="modal-actions">
        <button className="btn btn-quiet sm" onClick={onClose}>Cancel</button>
        <Btn tone="primary" disabled={(kind !== "edit" && (!f.name || !f.email)) || f.reason.trim().length < 3} onClick={submit}>{kind === "edit" ? "Save rights" : "Add and send invite"}</Btn>
      </div>
    </Modal>
  );
}

export { Tabs };
