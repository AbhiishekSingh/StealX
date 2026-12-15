import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { useAuth } from "../../lib/auth";
import { act, Badge, Btn, day, Field, label, Modal, Page, State, Table, Tabs, useLoad, useReason, when, useDialog } from "../kit";

type Row = Record<string, any>;

// ================================================================ notifications

export function Notifications() {
  const { can } = useAuth();
  const [tab, setTab] = useState("templates");
  const t = useLoad<{ events: Record<string, string[]>; channels: string[]; templates: Row[] }>("/api/v1/admin/notifications/templates");
  const [logF, setLogF] = useState({ channel: "", status: "" });
  const log = useLoad<{ counts: Record<string, number>; rows: Row[] }>(tab === "log" ? `/api/v1/admin/notifications/log?channel=${logF.channel}&status=${logF.status}` : null, [tab, logF.channel, logF.status]);
  const ann = useLoad<Row[]>(tab === "announce" ? "/api/v1/admin/notifications/announcements" : null, [tab]);
  const orgs = useLoad<{ rows: Row[] }>(tab === "announce" ? "/api/v1/admin/orgs?status=active" : null, [tab]);
  const [edit, setEdit] = useState<Row | null>(null);
  const [compose, setCompose] = useState<Row | null>(null);
  const manage = can("admin.notifications.manage");
  return (
    <Page title="Notifications">
      <Tabs tabs={[["templates", "Templates"], ["log", "Delivery log"], ["announce", "Announcements"]]} value={tab} onChange={setTab} />
      {tab === "templates" && (
        <State loading={t.loading && !t.data} error={t.error}>
          {manage && <p><Btn tone="primary" onClick={() => setEdit({ event: "", channel: "whatsapp", title: "", body: "", active: true, reason: "" })}>New template</Btn></p>}
          <Table rows={t.data?.templates ?? []} onRow={manage ? (r) => setEdit({ ...r, reason: "" }) : undefined} cols={[
            { key: "event", label: "Event", render: (r) => label(r.event) }, { key: "channel", label: "Channel", render: (r) => label(r.channel) },
            { key: "body", label: "Message", render: (r) => <>{r.title && <b>{r.title}</b>}<small style={{ whiteSpace: "pre-wrap" }}>{r.body}</small></> },
            { key: "active", label: "Status", render: (r) => r.active ? <Badge v="active" /> : <Badge v="deactivated" text="Off" /> }, { key: "v", label: "Version", num: true, render: (r) => `v${r.version}` },
          ]} />
        </State>
      )}
      {tab === "log" && (
        <>
          <div className="filters">
            <select className="aselect" value={logF.channel} onChange={(e) => setLogF({ ...logF, channel: e.target.value })} aria-label="Channel"><option value="">All channels</option>{t.data?.channels.map((c) => <option key={c} value={c}>{label(c)}</option>)}</select>
            <select className="aselect" value={logF.status} onChange={(e) => setLogF({ ...logF, status: e.target.value })} aria-label="Status"><option value="">Any status</option>{["queued", "sent", "delivered", "failed"].map((s) => <option key={s} value={s}>{label(s)}</option>)}</select>
            {log.data && <span className="muted small">{Object.entries(log.data.counts).map(([k, v]) => `${label(k)} ${v}`).join(" · ")}</span>}
          </div>
          <State loading={log.loading && !log.data} error={log.error}>
            <Table rows={log.data?.rows ?? []} empty="Nothing sent yet." cols={[{ key: "at", label: "When", render: (r) => when(r.at) }, { key: "event", label: "Event", render: (r) => label(r.event) },
              { key: "channel", label: "Channel", render: (r) => label(r.channel) }, { key: "to", label: "To", render: (r) => r.to ?? "—" },
              { key: "status", label: "Status", render: (r) => <Badge v={r.status === "delivered" ? "ok" : r.status} text={label(r.status)} /> }, { key: "detail", label: "Detail", render: (r) => r.detail ?? "—" }]} />
          </State>
        </>
      )}
      {tab === "announce" && (
        <>
          {manage && <p><Btn tone="primary" onClick={() => setCompose({ audience: "all", org_ids: [], title: "", body: "", channels: ["in_app"] })}>New announcement</Btn></p>}
          <State loading={ann.loading && !ann.data} error={ann.error}>
            <Table rows={ann.data ?? []} empty="No announcements yet." cols={[{ key: "title", label: "Announcement", render: (a) => <>{a.title}<small>{a.body}</small></> },
              { key: "aud", label: "Audience", render: (a) => label(a.audience) }, { key: "ch", label: "Channels", render: (a) => a.channels.map(label).join(", ") },
              { key: "n", label: "Recipients", num: true, render: (a) => a.recipients }, { key: "by", label: "Sent", num: true, render: (a) => <>{when(a.at)}<small>{a.by}</small></> }]} />
          </State>
        </>
      )}
      {edit && t.data && (
        <Modal open wide title={edit.id ? `${label(edit.event)} · ${label(edit.channel)}` : "New template"} onClose={() => setEdit(null)}>
          {!edit.id && <div className="grid2">
            <Field label="Event"><select className="aselect" value={edit.event} onChange={(e) => setEdit({ ...edit, event: e.target.value })}><option value="">Choose…</option>{Object.keys(t.data.events).map((ev) => <option key={ev} value={ev}>{label(ev)}</option>)}</select></Field>
            <Field label="Channel"><select className="aselect" value={edit.channel} onChange={(e) => setEdit({ ...edit, channel: e.target.value })}>{t.data.channels.map((c) => <option key={c} value={c}>{label(c)}</option>)}</select></Field>
          </div>}
          <p className="muted small">Placeholders for this event: {(t.data.events[edit.event] ?? []).map((p) => `{{${p}}}`).join(" ") || "choose an event"}</p>
          {["email", "push", "in_app"].includes(edit.channel) && <Field label="Title"><input className="ainput" value={edit.title ?? ""} onChange={(e) => setEdit({ ...edit, title: e.target.value })} /></Field>}
          <Field label="Message"><textarea className="atext" rows={5} value={edit.body} onChange={(e) => setEdit({ ...edit, body: e.target.value })} /></Field>
          <label className="row" style={{ justifyContent: "flex-start" }}><input type="checkbox" checked={edit.active} onChange={(e) => setEdit({ ...edit, active: e.target.checked })} /> Active</label>
          <Field label="Reason"><input className="ainput" value={edit.reason} onChange={(e) => setEdit({ ...edit, reason: e.target.value })} /></Field>
          <div className="modal-actions"><button className="btn btn-quiet sm" onClick={() => setEdit(null)}>Cancel</button>
            <Btn tone="primary" disabled={edit.reason.length < 3 || edit.body.length < 2} onClick={async () => {
              const r = edit.id ? await act("PUT", `/api/v1/admin/notifications/templates/${edit.id}`, edit, "Template saved as a new version.") : await act("POST", "/api/v1/admin/notifications/templates", edit, "Template added.");
              if (r) { setEdit(null); void t.reload(); }
            }}>Save</Btn></div>
        </Modal>
      )}
      {compose && (
        <Modal open title="New announcement" onClose={() => setCompose(null)}>
          <Field label="Send to"><select className="aselect" value={compose.audience} onChange={(e) => setCompose({ ...compose, audience: e.target.value })}>
            <option value="all">All companies</option><option value="stockists">All stockists</option><option value="buyers">All buyers</option><option value="nbfcs">All NBFCs</option><option value="selected">Selected companies</option></select></Field>
          {compose.audience === "selected" && <Field label="Companies"><select className="aselect" multiple size={6} value={compose.org_ids} onChange={(e) => setCompose({ ...compose, org_ids: Array.from(e.target.selectedOptions).map((o) => o.value) })}>
            {orgs.data?.rows.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>}
          <Field label="Title"><input className="ainput" value={compose.title} onChange={(e) => setCompose({ ...compose, title: e.target.value })} /></Field>
          <Field label="Message"><textarea className="atext" rows={4} value={compose.body} onChange={(e) => setCompose({ ...compose, body: e.target.value })} /></Field>
          <div className="filters" style={{ marginTop: 10 }}>{["in_app", "push", "whatsapp", "sms", "email"].map((c) => (
            <label key={c} className="row" style={{ margin: 0 }}><input type="checkbox" checked={compose.channels.includes(c)} onChange={(e) => setCompose({ ...compose, channels: e.target.checked ? [...compose.channels, c] : compose.channels.filter((x: string) => x !== c) })} /> {label(c)}</label>))}</div>
          <div className="modal-actions"><button className="btn btn-quiet sm" onClick={() => setCompose(null)}>Cancel</button>
            <Btn tone="primary" disabled={compose.title.length < 3 || compose.body.length < 3 || !compose.channels.length} onClick={async () => {
              const r = await act<{ recipients: number }>("POST", "/api/v1/admin/notifications/announce", compose);
              if (r) { setCompose(null); void ann.reload(); }
            }}>Send announcement</Btn></div>
        </Modal>
      )}
    </Page>
  );
}

// ================================================================ view as user

export function ViewAs() {
  const [params] = useSearchParams();
  const [q, setQ] = useState("");
  const users = useLoad<Row[]>(`/api/v1/admin/users?q=${encodeURIComponent(q)}&status=active`, [q]);
  const hist = useLoad<Row[]>("/api/v1/admin/view-as");
  const [pick, setPick] = useState<string>(params.get("user") ?? "");
  const [reason, setReason] = useState("");
  const { can } = useAuth();
  const target = users.data?.find((u) => u.id === pick);
  const start = async () => {
    const r = await act<Row>("POST", "/api/v1/admin/view-as", { user_id: pick, reason }, "Support view started in a new tab.");
    if (!r) return;
    const w = window.open(`/support-view#${encodeURIComponent(JSON.stringify({ token: r.token, sid: r.session_id, exp: r.expires_at, user: r.user }))}`, "_blank");
    if (!w) window.location.href = `/support-view#${encodeURIComponent(JSON.stringify({ token: r.token, sid: r.session_id, exp: r.expires_at, user: r.user }))}`;
    setReason("");
    void hist.reload();
  };
  return (
    <Page title="View as user">
      {can("admin.view_as.manage") && (
        <div className="board-item" style={{ padding: 16 }}>
          <div className="grid3">
            <Field label="Find a person"><input className="ainput" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Name or mobile" /></Field>
            <Field label="Person"><select className="aselect" value={pick} onChange={(e) => setPick(e.target.value)}><option value="">Choose…</option>
              {users.data?.map((u) => <option key={u.id} value={u.id}>{u.name} · {u.org.name}</option>)}</select></Field>
            <Field label="Reason (e.g. ticket number)"><input className="ainput" value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          </div>
          <p className="row"><span className="muted small">{target ? `${target.name}, ${target.roles.join(", ")} at ${target.org.name}` : "Pick a person and give a reason."}</span>
            <Btn tone="primary" disabled={!pick || reason.trim().length < 3} onClick={start}>Start support view</Btn></p>
        </div>
      )}
      <h3>Support views</h3>
      <State loading={hist.loading && !hist.data} error={hist.error}>
        <Table rows={hist.data ?? []} empty="No support views yet." cols={[
          { key: "who", label: "Admin → user", render: (v) => <>{v.admin}<small>viewed {v.user}</small></> }, { key: "reason", label: "Reason" },
          { key: "when", label: "Started", render: (v) => when(v.started_at) }, { key: "end", label: "Ended", render: (v) => v.active ? <Badge v="running" text="Active now" /> : when(v.ended_at ?? v.expires_at) },
          { key: "pages", label: "Pages viewed", render: (v) => <small>{v.pages.map((p: Row) => p.path.replace("/api/v1/", "")).join(", ") || "—"}</small> },
          { key: "a", label: "", render: (v) => v.active ? <Btn onClick={async () => { if (await act("POST", `/api/v1/admin/view-as/${v.id}/end`, {}, "Support view ended.")) void hist.reload(); }}>End now</Btn> : null },
        ]} />
      </State>
    </Page>
  );
}

// ================================================================ privacy & retention

export function Privacy() {
  const { can } = useAuth();
  const [tab, setTab] = useState("requests");
  const reqs = useLoad<Row[]>(tab === "requests" ? "/api/v1/admin/privacy/requests" : null, [tab]);
  const cons = useLoad<Row[]>(tab === "consents" ? "/api/v1/admin/privacy/consents" : null, [tab]);
  const holds = useLoad<Row[]>(tab === "holds" ? "/api/v1/admin/privacy/holds" : null, [tab]);
  const ret = useLoad<Row>(tab === "retention" ? "/api/v1/admin/privacy/retention" : null, [tab]);
  const users = useLoad<Row[]>(tab === "requests" || tab === "holds" ? "/api/v1/admin/users" : null, [tab]);
  const orgs = useLoad<{ rows: Row[] }>(tab === "holds" ? "/api/v1/admin/orgs" : null, [tab]);
  const [newReq, setNewReq] = useState<Row | null>(null);
  const [newHold, setNewHold] = useState<Row | null>(null);
  const { ask, node } = useReason();
  const dlg = useDialog();
  const manage = can("admin.privacy.manage");
  return (
    <Page title="Privacy & retention">
      <Tabs tabs={[["requests", "Data requests"], ["consents", "Consent records"], ["holds", "Legal holds"], ["retention", "Retention"]]} value={tab} onChange={setTab} />
      {tab === "requests" && <>
        {manage && <p><Btn tone="primary" onClick={() => setNewReq({ user_id: "", kind: "access", details: "" })}>Log a request</Btn></p>}
        <State loading={reqs.loading && !reqs.data} error={reqs.error}>
          <Table rows={reqs.data ?? []} empty="No data requests." cols={[
            { key: "ref", label: "Ref", render: (r) => <>{r.ref}<small>{label(r.kind === "access" ? "see my data" : r.kind === "correct" ? "correct my data" : "delete my data")}</small></> },
            { key: "user", label: "Person" }, { key: "details", label: "Details", render: (r) => <small>{r.details}</small> },
            { key: "status", label: "Status", render: (r) => <>{<Badge v={r.status} />}{r.overdue && <> <Badge v="failed" text="Overdue" /></>}</> },
            { key: "due", label: "Due", num: true, render: (r) => day(r.due_at) },
            { key: "hist", label: "Steps", render: (r) => <small>{r.history.map((h: Row) => `${label(h.status)} (${h.by})`).join(" → ")}</small> },
            ...(manage ? [{ key: "a", label: "", render: (r: Row) => !["completed", "rejected"].includes(r.status) ? (
              <span style={{ display: "flex", gap: 6, flexWrap: "wrap", justifyContent: "flex-end" }}>
                {r.status === "received" && <Btn onClick={async () => { const note = await ask("Mark in progress"); if (note && await act("POST", `/api/v1/admin/privacy/requests/${r.id}/status`, { status: "in_progress", note })) void reqs.reload(); }}>Start</Btn>}
                {r.kind === "delete" ? <Btn tone="danger" onClick={async () => { if (await dlg.confirm("Anonymise personal data", "Name, mobile and email are replaced for good. Records needed by law are kept. This can't be undone.", { confirm: "Anonymise", danger: true }) && await act("POST", `/api/v1/admin/privacy/requests/${r.id}/anonymise`, {}, "Personal data anonymised.")) void reqs.reload(); }}>Anonymise</Btn>
                  : <Btn onClick={async () => { const note = await ask("Mark completed"); if (note && await act("POST", `/api/v1/admin/privacy/requests/${r.id}/status`, { status: "completed", note })) void reqs.reload(); }}>Complete</Btn>}
                <Btn onClick={async () => { const note = await ask("Reject request", { danger: true }); if (note && await act("POST", `/api/v1/admin/privacy/requests/${r.id}/status`, { status: "rejected", note })) void reqs.reload(); }}>Reject</Btn>
              </span>) : null }] : []),
          ]} />
        </State>
      </>}
      {tab === "consents" && <State loading={cons.loading && !cons.data} error={cons.error}>
        <Table rows={cons.data ?? []} cols={[{ key: "user", label: "Person", render: (c) => <>{c.user}<small>{c.company}</small></> }, { key: "purpose", label: "Consent", render: (c) => label(c.purpose) },
          { key: "v", label: "Text version" , render: (c) => c.version }, { key: "ch", label: "Given on", render: (c) => label(c.channel) }, { key: "at", label: "Given", num: true, render: (c) => day(c.given_at) },
          { key: "w", label: "Withdrawn", num: true, render: (c) => c.withdrawn_at ? day(c.withdrawn_at) : "—" }]} />
      </State>}
      {tab === "holds" && <>
        {manage && <p><Btn tone="primary" onClick={() => setNewHold({ entity_type: "organisation", entity_id: "", reason: "" })}>Place a legal hold</Btn></p>}
        <State loading={holds.loading && !holds.data} error={holds.error}>
          <Table rows={holds.data ?? []} empty="No legal holds." cols={[{ key: "entity", label: "On", render: (h) => <>{h.entity}<small>{label(h.entity_type)}</small></> }, { key: "reason", label: "Reason" },
            { key: "placed", label: "Placed", render: (h) => <>{h.placed_by}<small>{day(h.placed_at)}</small></> },
            { key: "status", label: "Status", render: (h) => h.released_at ? <>{<Badge v="closed" text="Released" />}<small>{h.release_reason}</small></> : <Badge v="active" text="In force" /> },
            ...(manage ? [{ key: "a", label: "", render: (h: Row) => !h.released_at ? <Btn onClick={async () => { const reason = await ask("Release legal hold"); if (reason && await act("POST", `/api/v1/admin/privacy/holds/${h.id}/release`, { reason })) void holds.reload(); }}>Release</Btn> : null }] : [])]} />
        </State>
      </>}
      {tab === "retention" && <State loading={ret.loading && !ret.data} error={ret.error}>
        {ret.data && <><p className="pending" style={{ maxWidth: "none" }}>{ret.data.status}</p>
          <Table rows={ret.data.rows} cols={[{ key: "data", label: "Data" }, { key: "class", label: "Class" }, { key: "rule", label: "Proposed rule" }]} /></>}
      </State>}
      {newReq && (
        <Modal open title="Log a data request" onClose={() => setNewReq(null)}>
          <Field label="Person"><select className="aselect" value={newReq.user_id} onChange={(e) => setNewReq({ ...newReq, user_id: e.target.value })}><option value="">Choose…</option>{users.data?.map((u) => <option key={u.id} value={u.id}>{u.name} · {u.org.name}</option>)}</select></Field>
          <Field label="They want to"><select className="aselect" value={newReq.kind} onChange={(e) => setNewReq({ ...newReq, kind: e.target.value })}><option value="access">See their data</option><option value="correct">Correct their data</option><option value="delete">Delete their data</option></select></Field>
          <Field label="Details"><textarea className="atext" rows={3} value={newReq.details} onChange={(e) => setNewReq({ ...newReq, details: e.target.value })} /></Field>
          <div className="modal-actions"><button className="btn btn-quiet sm" onClick={() => setNewReq(null)}>Cancel</button>
            <Btn tone="primary" disabled={!newReq.user_id || newReq.details.length < 3} onClick={async () => { if (await act("POST", "/api/v1/admin/privacy/requests", newReq, "Request logged. It's due in 30 days.")) { setNewReq(null); void reqs.reload(); } }}>Log request</Btn></div>
        </Modal>
      )}
      {newHold && (
        <Modal open title="Place a legal hold" onClose={() => setNewHold(null)}>
          <Field label="On"><select className="aselect" value={newHold.entity_type} onChange={(e) => setNewHold({ ...newHold, entity_type: e.target.value, entity_id: "" })}><option value="organisation">A company</option><option value="user">A person</option></select></Field>
          <Field label={newHold.entity_type === "user" ? "Person" : "Company"}><select className="aselect" value={newHold.entity_id} onChange={(e) => setNewHold({ ...newHold, entity_id: e.target.value })}><option value="">Choose…</option>
            {newHold.entity_type === "user" ? users.data?.map((u) => <option key={u.id} value={u.id}>{u.name} · {u.org.name}</option>) : orgs.data?.rows.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}</select></Field>
          <Field label="Reason"><input className="ainput" value={newHold.reason} onChange={(e) => setNewHold({ ...newHold, reason: e.target.value })} /></Field>
          <div className="modal-actions"><button className="btn btn-quiet sm" onClick={() => setNewHold(null)}>Cancel</button>
            <Btn tone="primary" disabled={!newHold.entity_id || newHold.reason.length < 3} onClick={async () => { if (await act("POST", "/api/v1/admin/privacy/holds", newHold, "Legal hold placed.")) { setNewHold(null); void holds.reload(); } }}>Place hold</Btn></div>
        </Modal>
      )}
      {node}{dlg.node}
    </Page>
  );
}

// ================================================================ system health

export function Health() {
  const { can } = useAuth();
  const jobs = useLoad<{ jobs: Row[]; recent: Row[] }>("/api/v1/admin/health/jobs");
  const ints = useLoad<Row[]>("/api/v1/admin/health/integrations");
  const manage = can("admin.health.manage");
  return (
    <Page title="System health">
      <h3 style={{ marginTop: 0 }}>Integrations</h3>
      <State loading={ints.loading && !ints.data} error={ints.error}>
        <Table rows={ints.data ?? []} cols={[{ key: "name", label: "Integration" }, { key: "status", label: "Status", render: (i) => <Badge v={i.status} text={label(i.status)} /> }, { key: "detail", label: "Detail" }]} />
      </State>
      <h3>Background jobs</h3>
      <State loading={jobs.loading && !jobs.data} error={jobs.error}>
        <Table rows={jobs.data?.jobs ?? []} cols={[
          { key: "label", label: "Job", render: (j) => <>{j.label}<small>{j.schedule ?? j.job}</small></> }, { key: "status", label: "Last run", render: (j) => <>{<Badge v={j.last_status} />}<small>{when(j.last_run)}</small></> },
          { key: "result", label: "Result", render: (j) => <small>{j.last_error ?? (j.last_result ? Object.entries(j.last_result).map(([k, v]) => `${label(k)} ${v}`).join(", ") : "—")}</small> },
          { key: "f", label: "Failures (7 days)", num: true, render: (j) => j.failures_7d },
          ...(manage ? [{ key: "a", label: "", render: (j: Row) => (
            <span style={{ display: "flex", gap: 6, justifyContent: "flex-end" }}>
              <Btn onClick={async () => { const r = await act<Row>("POST", `/api/v1/admin/health/jobs/${j.job}/run`, {}, "Job run."); if (r) void jobs.reload(); }}>Run now</Btn>
              {j.last_status === "failed" && <Btn tone="primary" onClick={async () => { if (await act("POST", `/api/v1/admin/health/runs/${j.last_id}/retry`, {}, "Retried.")) void jobs.reload(); }}>Retry</Btn>}
            </span>) }] : []),
        ]} />
        <h3>Recent runs</h3>
        <Table rows={jobs.data?.recent ?? []} cols={[{ key: "job", label: "Job" }, { key: "status", label: "Status", render: (r) => <Badge v={r.status} /> },
          { key: "trigger", label: "Trigger", render: (r) => `${label(r.trigger)}${r.attempt > 1 ? ` (attempt ${r.attempt})` : ""}` },
          { key: "res", label: "Result", render: (r) => <small>{r.error ?? JSON.stringify(r.result ?? {})}</small> }, { key: "at", label: "Started", num: true, render: (r) => when(r.started_at) }]} />
      </State>
    </Page>
  );
}
