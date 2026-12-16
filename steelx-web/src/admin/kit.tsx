// Shared building blocks for the admin panel: data loading, tables, badges, drawers, dialogs,
// toasts, tabs, formatting. Every screen uses these, so the whole panel reads the same.
/* eslint-disable @typescript-eslint/no-explicit-any */
import {
  AlertTriangle, Check as CheckIcon, CheckCircle2, ChevronRight, Download, FileSpreadsheet, Inbox, Info, Loader2, Lock, X,
  type LucideIcon,
} from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";

import { api, ApiError } from "../lib/api";

// ---------------------------------------------------------------- data

export function useLoad<T>(path: string | null, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const lastPath = useRef<string | null>(null);
  const reload = useCallback(async () => {
    if (!path) return;
    if (lastPath.current !== null && lastPath.current.split("?")[0] !== path.split("?")[0]) setData(null); // different resource: never show stale shape
    lastPath.current = path;
    setLoading(true);
    try {
      setData(await api<T>("GET", path));
      setError(null);
    } catch (e) {
      setError((e as ApiError).message);
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);
  useEffect(() => {
    void reload();
  }, [reload]);
  return { data, error, loading, reload, setData };
}

export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const p = Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "");
  return p.length ? "?" + p.map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`).join("&") : "";
}

// ---------------------------------------------------------------- breadcrumbs (set by pages, shown in the top bar)

export type Crumb = [string, string?];
export const CrumbCtx = createContext<(c: Crumb[]) => void>(() => undefined);
export function useCrumbs(c: Crumb[]) {
  const set = useContext(CrumbCtx);
  const key = JSON.stringify(c);
  useEffect(() => {
    set(c);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, set]);
}

// ---------------------------------------------------------------- toasts

type Toast = { id: number; text: string; tone: "ok" | "bad" };
let push: ((t: Omit<Toast, "id">) => void) | null = null;
export function toast(text: string, tone: "ok" | "bad" = "ok") {
  push?.({ text, tone });
}
export function Toasts() {
  const [items, setItems] = useState<Toast[]>([]);
  useEffect(() => {
    push = (t) => {
      const id = Date.now() + Math.random();
      setItems((x) => [...x.slice(-3), { ...t, id }]);
      setTimeout(() => setItems((x) => x.filter((i) => i.id !== id)), t.tone === "bad" ? 8000 : 5200);
    };
    return () => {
      push = null;
    };
  }, []);
  return (
    <div className="toasts" role="status" aria-live="polite">
      {items.map((t) => (
        <div key={t.id} className={"toast " + t.tone}>
          <span className="ti">{t.tone === "ok" ? <CheckCircle2 size={18} /> : <AlertTriangle size={18} />}</span>
          <span className="grow">{t.text}</span>
          <button aria-label="Dismiss" onClick={() => setItems((x) => x.filter((i) => i.id !== t.id))}><X size={15} /></button>
        </div>
      ))}
    </div>
  );
}

/** Run an action, toast the outcome, return the result (or null on error). */
export async function act<T = Record<string, unknown>>(method: string, path: string, body?: unknown, ok?: string): Promise<T | null> {
  try {
    const r = await api<T>(method, path, body);
    const msg = (r as { message?: string } | null)?.message;
    if (ok !== "") toast(ok ?? msg ?? "Done."); // "" = the caller shows its own message
    const dev = r as { dev_invite_url?: string; dev_reset_url?: string } | null;
    if (dev?.dev_invite_url) toast("Test mode: invite link → " + dev.dev_invite_url);
    if (dev?.dev_reset_url) toast("Test mode: reset link → " + dev.dev_reset_url);
    return r;
  } catch (e) {
    toast((e as ApiError).message, "bad");
    return null;
  }
}

// ---------------------------------------------------------------- formatting

export const inr = (v: number | null | undefined, digits = 0) =>
  v === null || v === undefined ? "—" : "₹" + Number(v).toLocaleString("en-IN", { maximumFractionDigits: digits });
export const num = (v: number | null | undefined, digits = 0) =>
  v === null || v === undefined ? "—" : Number(v).toLocaleString("en-IN", { maximumFractionDigits: digits });
export const when = (v: string | null | undefined) =>
  v ? new Date(v).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "—";
export const day = (v: string | null | undefined) =>
  v ? new Date(v).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "—";
export const hours = (h: number | null | undefined) =>
  h === null || h === undefined ? "—" : h < 1 ? "under 1 h" : h < 48 ? `${h} h` : `${Math.round(h / 24)} days`;
const ACRONYMS: Record<string, string> = { nbfc: "NBFC", gst: "GST", pan: "PAN", otp: "OTP", mfa: "MFA", sms: "SMS", kyc: "KYC" };
export const label = (s: string | null | undefined) => (s ? (ACRONYMS[s.toLowerCase()] ?? (s.charAt(0).toUpperCase() + s.slice(1)).replace(/_/g, " ")) : "—");
export const ago = (v: string | null | undefined) => {
  if (!v) return "—";
  const m = Math.round((Date.now() - new Date(v).getTime()) / 60000);
  if (m < 1) return "just now";
  if (m < 60) return `${m} min ago`;
  if (m < 48 * 60) return `${Math.round(m / 60)} h ago`;
  return `${Math.round(m / 1440)} days ago`;
};
export const compactInr = (v: number) =>
  v >= 1e7 ? `₹${(v / 1e7).toFixed(2)} Cr` : v >= 1e5 ? `₹${(v / 1e5).toFixed(2)} L` : inr(v);

const ACTIONS: Record<string, string> = {
  "auth.login": "signed in", "auth.logout": "signed out", "auth.password_ok": "entered password", "auth.password_failed": "wrong password",
  "auth.otp_failed": "wrong code", "auth.mfa_failed": "wrong authenticator code", "auth.otp_requested": "asked for a sign-in code",
  "auth.force_logout": "signed someone out", "signup.approve": "approved a sign-up", "signup.reject": "rejected a sign-up",
  "signup.more_info": "asked a company for more", "document.approve": "approved a document", "document.reject": "rejected a document",
  "document.preview": "opened a document", "document.download": "downloaded a document", "access.change": "changed access",
  "access.change_requested": "asked to change access", "access.denied": "was refused an action", "support.view_start": "started a support view",
  "support.view_page": "viewed a page in support view", "support.view_end": "ended a support view", "org.suspend": "suspended a company",
  "org.create": "added a company", "settings.change": "changed a setting", "export.download": "exported data", "restricted.view": "viewed a restricted number",
  "deal.escalate_decision": "decided a deal by escalation", "dispute.decide": "decided a dispute", "admin.officer_create": "added an officer",
  "system.seed_demo": "loaded demo data", "system.seed_catalogue": "loaded the permission catalogue",
};
export const actionText = (a: string) => ACTIONS[a] ?? label(a.replace(/\./g, " "));

// ---------------------------------------------------------------- identity: avatars & entity cells

const AV = ["#d8b566", "#c98f5a", "#9fc2a6", "#a9b7cf", "#cfa6bd", "#c4b183", "#8fbcb8", "#d39a86"];
function hash(s: string) {
  let h = 0;
  for (const c of s) h = (h * 31 + c.charCodeAt(0)) | 0;
  return Math.abs(h);
}
export function initials(name: string) {
  const w = name.replace(/\b(private|limited|pvt|ltd|llp|and|the|of|&)\b/gi, "").trim().split(/\s+/).filter(Boolean);
  return ((w[0]?.[0] ?? "") + (w[1]?.[0] ?? "")).toUpperCase() || "?";
}
export function Avatar({ name, round, lg }: { name: string; round?: boolean; lg?: boolean }) {
  return <span className={"avatar" + (round ? " round" : "") + (lg ? " lg" : "")} style={{ background: AV[hash(name) % AV.length] }} aria-hidden="true">{initials(name)}</span>;
}
export function Ent({ name, sub, round, to }: { name: string; sub?: ReactNode; round?: boolean; to?: string }) {
  const inner = (
    <span className="ent">
      <Avatar name={name} round={round} />
      <div><b>{name}</b>{sub && <small>{sub}</small>}</div>
    </span>
  );
  return to ? <Link to={to} style={{ color: "inherit", textDecoration: "none" }} onClick={(e) => e.stopPropagation()}>{inner}</Link> : inner;
}

// ---------------------------------------------------------------- badges

const TONES: Record<string, string> = {
  active: "good", approved: "good", success: "good", succeeded: "good", delivered: "good", accepted: "good", closed: "quiet",
  ok: "good", live: "good", collected: "good", completed: "good", applied: "good", decided: "quiet", converted: "good",
  pending: "warn", pending_verification: "warn", waiting_nbfc: "warn", awaiting_payment: "warn", to_dispatch: "good", awaiting_approval: "warn", invited: "warn", open: "warn",
  info_requested: "warn", reupload: "warn", received: "warn", in_progress: "warn", issued: "warn", test: "warn", manual: "warn",
  on_hold: "bad", failed: "bad", rejected: "bad", suspended: "bad", expired: "bad", disputed: "bad", down: "bad", denied: "bad",
  cancelled: "quiet", deactivated: "quiet", sold_out: "quiet", hidden_cutoff: "bad", not_connected: "quiet", never: "quiet", pending_o1: "quiet",
  confirmed: "info", paid: "info", dispatched: "info", running: "info", reuploaded: "info", new: "info", retired: "quiet",
};
export function Badge({ v, text }: { v: string | null | undefined; text?: string }) {
  if (!v) return <span className="muted">—</span>;
  return <span className={"badge " + (TONES[v] ?? "quiet")}>{text ?? label(v)}</span>;
}

// ---------------------------------------------------------------- layout pieces

/** Page shell. `sub` is accepted for older callers but not shown: pages carry a title and their content, no blurbs. */
export function Page({ title, actions, children, crumbs, head }: { title: string; sub?: ReactNode; actions?: ReactNode; children: ReactNode; crumbs?: Crumb[]; head?: ReactNode }) {
  useCrumbs(crumbs ?? [[title]]);
  return (
    <section className="apage">
      {head ?? <header className="apage-head">
        <div>
          <h1>{title}</h1>
        </div>
        {actions && <div className="apage-actions">{actions}</div>}
      </header>}
      {children}
    </section>
  );
}

export function Card({ title, actions, children, pad }: { title?: ReactNode; sub?: ReactNode; actions?: ReactNode; children: ReactNode; pad?: boolean }) {
  return (
    <section className="card">
      {title && <header className="card-head"><div><h3>{title}</h3></div>{actions}</header>}
      <div className={pad ? "card-pad" : undefined}>{children}</div>
    </section>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: [T, string, number?][]; value: T; onChange: (v: T) => void }) {
  return (
    <div className="atabs" role="tablist">
      {tabs.map(([k, l, n]) => (
        <button key={k} role="tab" aria-selected={value === k} className={value === k ? "on" : ""} onClick={() => onChange(k)}>
          {l}
          {n !== undefined && n !== null && <span className="count">{n}</span>}
        </button>
      ))}
    </div>
  );
}

export function Segmented<T extends string>({ options, value, onChange, gold, label: aria }: { options: [T, string][]; value: T; onChange: (v: T) => void; gold?: boolean; label?: string }) {
  return (
    <span className={"segmented" + (gold ? " gold" : "")} role="group" aria-label={aria}>
      {options.map(([k, l]) => <button key={k} className={value === k ? "on" : ""} aria-pressed={value === k} onClick={() => onChange(k)}>{l}</button>)}
    </span>
  );
}

export function Toggle({ checked, onChange, label: aria, disabled }: { checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <label className="toggle" title={aria}>
      <input type="checkbox" checked={checked} disabled={disabled} aria-label={aria} onChange={(e) => onChange(e.target.checked)} />
      <span />
    </label>
  );
}

export function Empty({ title, text, icon: I = Inbox, action }: { title: string; text?: string; icon?: LucideIcon; action?: ReactNode }) {
  return (
    <div className="empty">
      <span className="ei"><I size={20} /></span>
      <b>{title}</b>
      {text && <span>{text}</span>}
      {action}
    </div>
  );
}

export function Skeleton({ rows = 6 }: { rows?: number }) {
  return (
    <div className="atable-wrap skel-table" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }).map((_, i) => (
        <div className="skel-row" key={i}>
          {[0, 1, 2, 3].map((j) => <div key={j} className="skel" style={{ width: `${[70, 45, 55, 35][(i + j) % 4]}%`, animationDelay: `${i * 60}ms` }} />)}
        </div>
      ))}
    </div>
  );
}

export function State({ loading, error, empty, children }: { loading: boolean; error: string | null; empty?: string | false; children: ReactNode }) {
  if (error) return <div className="note bad"><AlertTriangle size={16} /> {error}</div>;
  if (loading) return <Skeleton />;
  if (empty) return <Empty title={empty} />;
  return <>{children}</>;
}

export type Col<R = any> = { key: string; label: string; render?: (r: R) => ReactNode; num?: boolean; width?: string };

export function Table({ cols, rows, onRow, empty = "Nothing here yet.", emptyText, rowKey, count, compact }: {
  cols: Col<any>[]; rows: any[]; onRow?: (r: any) => void; empty?: string; emptyText?: string; rowKey?: (r: any, i: number) => string;
  count?: string; compact?: boolean;
}) {
  if (!rows.length) return <Empty title={empty} text={emptyText} />;
  return (
    <>
      <div className="atable-wrap">
        <table className={"atable" + (compact ? " compact" : "")}>
          <thead>
            <tr>
              {cols.map((c) => <th key={c.key} className={c.num ? "num" : ""} style={c.width ? { width: c.width } : undefined}>{c.label}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={rowKey ? rowKey(r, i) : (r?.id ?? i)} onClick={onRow ? () => onRow(r) : undefined} className={onRow ? "click" : ""}
                tabIndex={onRow ? 0 : undefined} onKeyDown={onRow ? (e) => e.key === "Enter" && onRow(r) : undefined}>
                {cols.map((c) => (
                  <td key={c.key} className={c.num ? "num" : ""}>
                    {c.render ? c.render(r) : String((r as Record<string, unknown>)[c.key] ?? "—")}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {count !== undefined && <div className="table-foot"><span>{rows.length} {count}</span></div>}
    </>
  );
}

export function Drawer({ open, title, sub, onClose, children, wide, foot }: {
  open: boolean; title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode; wide?: boolean; foot?: ReactNode;
}) {
  useEffect(() => {
    if (!open) return;
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside className={"drawer" + (wide ? " wide" : "")} role="dialog" aria-modal="true" aria-label={typeof title === "string" ? title : "Details"}>
        <header className="drawer-head">
          <div>
            <h2>{title}</h2>
            {sub && <div className="muted">{sub}</div>}
          </div>
          <button className="icon-btn" onClick={onClose} aria-label="Close"><X size={18} /></button>
        </header>
        <div className="drawer-body">{children}</div>
        {foot && <footer className="drawer-foot">{foot}</footer>}
      </aside>
    </div>
  );
}

export function Modal({ open, title, onClose, children, wide, lead }: { open: boolean; title: string; onClose: () => void; children: ReactNode; wide?: boolean; lead?: ReactNode }) {
  useEffect(() => {
    if (!open) return;
    const k = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="scrim center-scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={"modal" + (wide ? " wide" : "")} role="dialog" aria-modal="true" aria-label={title}>
        <h2>{title}</h2>
        {lead && <p className="lead">{lead}</p>}
        {children}
      </div>
    </div>
  );
}

/** A reason prompt: every change in the admin panel needs one. Optional quick-pick chips and a note on impact. */
export function useReason() {
  const [st, setSt] = useState<null | {
    title: string; hint?: string; options?: string[]; chips?: string[]; confirm: string; danger?: boolean; extra?: ReactNode; impact?: string;
    resolve: (v: string | null) => void;
  }>(null);
  const [text, setText] = useState("");
  const ask = (title: string, opts: { hint?: string; options?: string[]; chips?: string[]; confirm?: string; danger?: boolean; extra?: ReactNode; impact?: string } = {}) =>
    new Promise<string | null>((resolve) => {
      setText("");
      setSt({ title, confirm: opts.confirm ?? "Confirm", ...opts, resolve });
    });
  const close = (v: string | null) => {
    st?.resolve(v);
    setSt(null);
  };
  const node = (
    <Modal open={!!st} title={st?.title ?? ""} onClose={() => close(null)} lead={st?.hint}>
      {st?.impact && <div className={"note" + (st.danger ? " bad" : " warn")}><Info size={16} /> {st.impact}</div>}
      {st?.extra}
      {st?.options?.length ? (
        <div className="afield">
          <span>Reason</span>
          <div className="reason-chips" role="radiogroup" aria-label="Reason">
            {st.options.map((o) => <button key={o} role="radio" aria-checked={text === o} className={text === o ? "on" : ""} onClick={() => setText(o)}>{o}</button>)}
          </div>
        </div>
      ) : (
        <label className="afield">
          <span>Reason</span>
          <textarea id="rs-txt" className="atext" rows={3} value={text} onChange={(e) => setText(e.target.value)} autoFocus maxLength={255}
            placeholder="Recorded in the audit trail" />
          {!!st?.chips?.length && (
            <div className="reason-chips">{st.chips.map((c) => <button key={c} type="button" onClick={() => setText(c)}>{c}</button>)}</div>
          )}
        </label>
      )}
      <div className="modal-actions">
        <button className="btn btn-quiet sm" onClick={() => close(null)}>Cancel</button>
        <button className={"btn sm " + (st?.danger ? "btn-danger" : "btn-primary")} disabled={text.trim().length < 3} onClick={() => close(text.trim())}>
          {st?.confirm}
        </button>
      </div>
    </Modal>
  );
  return { ask, node };
}

/** Styled replacement for window.confirm / window.prompt. */
export function useDialog() {
  const [st, setSt] = useState<null | { title: string; text?: string; input?: { label: string; value: string }; confirm: string; danger?: boolean; resolve: (v: string | boolean | null) => void }>(null);
  const [val, setVal] = useState("");
  const confirm = (title: string, text?: string, opts: { confirm?: string; danger?: boolean } = {}) =>
    new Promise<boolean>((resolve) => setSt({ title, text, confirm: opts.confirm ?? "Confirm", danger: opts.danger, resolve: (v) => resolve(!!v) }));
  const prompt = (title: string, inputLabel: string, initial = "", opts: { confirm?: string; text?: string } = {}) =>
    new Promise<string | null>((resolve) => {
      setVal(initial);
      setSt({ title, text: opts.text, input: { label: inputLabel, value: initial }, confirm: opts.confirm ?? "Save", resolve: (v) => resolve(typeof v === "string" ? v : null) });
    });
  const close = (v: string | boolean | null) => {
    st?.resolve(v);
    setSt(null);
  };
  const node = (
    <Modal open={!!st} title={st?.title ?? ""} onClose={() => close(null)} lead={st?.text}>
      {st?.input && <label className="afield"><span>{st.input.label}</span><input className="ainput" autoFocus value={val} onChange={(e) => setVal(e.target.value)} /></label>}
      <div className="modal-actions">
        <button className="btn btn-quiet sm" onClick={() => close(null)}>Cancel</button>
        <button className={"btn sm " + (st?.danger ? "btn-danger" : "btn-primary")} disabled={!!st?.input && val.trim().length < 2}
          onClick={() => close(st?.input ? val.trim() : true)}>{st?.confirm}</button>
      </div>
    </Modal>
  );
  return { confirm, prompt, node };
}

export function Field({ label: l, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="afield">
      <span>{l}</span>
      {children}
      {hint && <small className="muted">{hint}</small>}
    </label>
  );
}

export function KV({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="kv">
      {items.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Btn({ children, onClick, tone = "quiet", disabled, title, icon: I, size = "sm" }: {
  children?: ReactNode; onClick: () => void | Promise<unknown>; tone?: "quiet" | "primary" | "danger" | "ghost"; disabled?: boolean; title?: string;
  icon?: LucideIcon; size?: "sm" | "xs";
}) {
  const [busy, setBusy] = useState(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true; // StrictMode mounts twice in development: set it again after the first cleanup
    return () => void (mounted.current = false);
  }, []);
  return (
    <button
      className={`btn ${size} btn-${tone}`}
      disabled={disabled || busy}
      title={title}
      aria-label={!children ? title : undefined}
      onClick={async (e) => {
        e.stopPropagation();
        setBusy(true);
        try {
          await onClick();
        } finally {
          if (mounted.current) setBusy(false);
        }
      }}
    >
      {busy ? <Loader2 size={15} className="spin" /> : I && <I size={15} />}
      {children}
    </button>
  );
}

export function Exports({ path }: { path: string }) {
  const sep = path.includes("?") ? "&" : "?";
  return (
    <span className="exports">
      <a className="btn sm btn-quiet" href={`${path}${sep}format=xlsx`}><FileSpreadsheet size={15} /> Excel</a>
      <a className="btn sm btn-quiet" href={`${path}${sep}format=csv`}><Download size={15} /> CSV</a>
    </span>
  );
}

export function Check({ ok, title, detail }: { ok: boolean; title: string; detail?: ReactNode }) {
  return (
    <div className={"check " + (ok ? "pass" : "fail")}>
      <span className="mark" aria-hidden="true">{ok ? <CheckIcon size={15} strokeWidth={2.6} /> : <X size={15} strokeWidth={2.6} />}</span>
      <div>
        <b>{title}</b>
        {detail && <div className="muted small">{detail}</div>}
      </div>
    </div>
  );
}

export function Note({ children, tone }: { children: ReactNode; tone?: "warn" | "bad" }) {
  return <div className={"note" + (tone ? " " + tone : "")}>{tone === "bad" ? <AlertTriangle size={16} /> : tone === "warn" ? <Lock size={16} /> : <Info size={16} />}<span>{children}</span></div>;
}

export { ChevronRight };

/** Entity header used by company and person pages: identity on the left, key numbers on the right, actions below. */
export function EntHead({ name, round, meta, kpis, actions }: { name: string; round?: boolean; meta?: ReactNode; kpis?: [string, ReactNode][]; actions?: ReactNode }) {
  return (
    <header className="ent-head">
      <Avatar name={name} round={round} lg />
      <div className="grow">
        <h1>{name}</h1>
        {meta && <div className="meta">{meta}</div>}
      </div>
      {!!kpis?.length && <div className="ent-kpis">{kpis.map(([k, v]) => <div key={k}><span>{k}</span><b>{v}</b></div>)}</div>}
      {actions && <div className="apage-actions" style={{ width: "100%", justifyContent: "flex-start" }}>{actions}</div>}
    </header>
  );
}

/** Drawer id driven by ?open=<id>, so search results and notifications can link straight to a record. */
export function useOpenParam(): [string | null, (v: string | null) => void] {
  const loc = useLocation();
  const [open, setOpen] = useState<string | null>(() => new URLSearchParams(loc.search).get("open"));
  useEffect(() => { const o = new URLSearchParams(loc.search).get("open"); if (o) setOpen(o); }, [loc.search]);
  return [open, setOpen];
}
