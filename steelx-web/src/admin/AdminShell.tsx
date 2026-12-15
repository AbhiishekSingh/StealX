import {
  Activity, Bell, Building2, ClipboardList, Eye, FileCheck2, Gavel, Handshake, KeyRound, LayoutDashboard, LineChart, ListTree,
  LogOut, PackageCheck, PanelLeftClose, PanelLeftOpen, Percent, Plus, Receipt, ScrollText, Search, Send, ShieldCheck, SlidersHorizontal,
  Truck, UserPlus, Users, type LucideIcon, FileBarChart2, LifeBuoy, LockKeyhole, ChevronRight, CornerDownLeft,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";

import { Brand } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Avatar, CrumbCtx, Toasts, ago, type Crumb } from "./kit";

// Sidebar groups. A link shows only when the person holds admin.<module>.view (the server enforces regardless).
export const NAV: { group: string; items: [string, string, string, LucideIcon][] }[] = [
  { group: "Overview", items: [["dashboard", "Dashboard", "/admin", LayoutDashboard]] },
  { group: "Onboarding", items: [["signups", "Sign-up approvals", "/admin/signups", UserPlus], ["documents", "Document verification", "/admin/documents", FileCheck2],
    ["orgs", "Companies", "/admin/orgs", Building2], ["users", "Users", "/admin/users", Users]] },
  { group: "Market", items: [["stock", "Stock & price history", "/admin/stock", LineChart], ["products", "Product approvals", "/admin/products", PackageCheck],
    ["requirements", "Requirements", "/admin/requirements", ClipboardList]] },
  { group: "Trade", items: [["deals", "Deals & escalation", "/admin/deals", Handshake], ["orders", "Orders & payments", "/admin/orders", Truck],
    ["disputes", "Disputes", "/admin/disputes", Gavel], ["commission", "Commission", "/admin/commission", Percent]] },
  { group: "Control", items: [["team", "Admin team", "/admin/team", ShieldCheck], ["access", "Roles & access", "/admin/access", KeyRound],
    ["settings", "Settings", "/admin/settings", SlidersHorizontal], ["masters", "Masters", "/admin/masters", ListTree]] },
  { group: "Insight", items: [["reports", "Reports", "/admin/reports", FileBarChart2], ["audit", "Audit & security", "/admin/audit", ScrollText]] },
  { group: "Support", items: [["support", "Support tickets", "/admin/support", LifeBuoy], ["notifications", "Notifications", "/admin/notifications", Send], ["view_as", "View as user", "/admin/view-as", Eye],
    ["privacy", "Privacy & retention", "/admin/privacy", LockKeyhole], ["health", "System health", "/admin/health", Activity]] },
];
const HOT = new Set(["deals", "disputes", "access", "support"]);
// Sidebar keys are admin module names; support tickets use the Companies module's rights.
const MODULE_OF: Record<string, string> = { support: "orgs" };
const modOf = (m: string) => MODULE_OF[m] ?? m;

type Inbox = { unread: number; items: { id: string; kind: string; title: string; body: string | null; at: string; read: boolean; link: string | null }[] };
type Hit = { kind: string; title: string; sub: string; link: string; icon?: LucideIcon };

export default function AdminShell({ children }: { children: ReactNode }) {
  const { user, can, signOut } = useAuth();
  const nav = useNavigate();
  const loc = useLocation();
  const [inbox, setInbox] = useState<Inbox | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [open, setOpen] = useState<null | "inbox" | "me">(null);
  const [palette, setPalette] = useState(false);
  const [crumbs, setCrumbs] = useState<Crumb[]>([]);
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem("sx_nav") === "min"; } catch { return false; }
  });

  const load = useCallback(() => {
    api<Inbox>("GET", "/api/v1/inbox").then(setInbox).catch(() => undefined);
    api<Record<string, number>>("GET", "/api/v1/admin/nav-counts").then(setCounts).catch(() => undefined);
  }, []);
  useEffect(() => {
    load();
    const t = setInterval(load, 60000);
    return () => clearInterval(t);
  }, [load]);
  useEffect(() => { setOpen(null); load(); }, [loc.pathname, load]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPalette(true); }
      if (e.key === "Escape") setOpen(null);
    };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, []);
  const toggleNav = () => {
    setCollapsed((c) => { try { localStorage.setItem("sx_nav", c ? "full" : "min"); } catch { /* ignore */ } return !c; });
  };

  if (!user) return null;
  const roleName = user.roles.map((r) => r.name).join(", ");
  const groups = NAV.map((g) => ({ ...g, items: g.items.filter(([m]) => m === "settings" || can(`admin.${modOf(m)}.view`)) })).filter((g) => g.items.length);

  return (
    <CrumbCtx.Provider value={setCrumbs}>
      <div className={"admin" + (collapsed ? " collapsed" : "")}>
        <nav className="side" aria-label="Admin sections">
          <div className="side-top">
            <Brand />
            <button className="collapse-btn" onClick={toggleNav} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} title={collapsed ? "Expand" : "Collapse"}>
              {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
            </button>
          </div>
          {groups.map((g) => (
            <div className="side-group" key={g.group}>
              <span>{g.group}</span>
              {g.items.map(([m, l, to, I]) => (
                <NavLink key={m} to={to} end={to === "/admin"} className={({ isActive }) => "nav" + (isActive ? " active" : "")} title={collapsed ? l : undefined}>
                  <I size={17} strokeWidth={1.9} />
                  <span className="nav-label">{l}</span>
                  {!!counts[m] && <span className={"nav-count" + (HOT.has(m) ? " hot" : "")}>{counts[m]}</span>}
                  {!!counts[m] && <i className="dotcount" />}
                </NavLink>
              ))}
            </div>
          ))}
        </nav>

        <div className="amain">
          <header className="atop">
            <nav className="crumbs" aria-label="Breadcrumb">
              <Link to="/admin">Admin</Link>
              {crumbs.map(([l, to], i) => (
                <span key={i} style={{ display: "contents" }}>
                  <ChevronRight size={14} />
                  {to && i < crumbs.length - 1 ? <Link to={to}>{l}</Link> : <b>{l}</b>}
                </span>
              ))}
            </nav>
            <span className="grow" />
            <button className="search-trigger" onClick={() => setPalette(true)} aria-label="Search (Ctrl+K)">
              <Search size={16} /><span>Search</span><kbd>Ctrl K</kbd>
            </button>
            <button className="icon-btn" aria-label={`Notifications, ${inbox?.unread ?? 0} unread`} onClick={() => setOpen(open === "inbox" ? null : "inbox")}>
              <Bell size={18} />
              {!!inbox?.unread && <span className="dot">{inbox.unread > 9 ? "9+" : inbox.unread}</span>}
            </button>
            <button className="me" onClick={() => setOpen(open === "me" ? null : "me")} aria-haspopup="menu" aria-expanded={open === "me"}>
              <Avatar name={user.full_name} round />
              <span className="who">{user.full_name}<small>{roleName}</small></span>
            </button>

            {open === "inbox" && inbox && (
              <div className="pop inbox-pop" role="dialog" aria-label="Notifications">
                <div className="pop-head">
                  <b>Notifications</b>
                  <button className="link-btn" onClick={async () => { await api("POST", "/api/v1/inbox/read-all"); load(); }}>Mark all read</button>
                </div>
                {inbox.items.length ? inbox.items.map((i) => (
                  <div key={i.id} className={"inbox-item" + (i.read ? "" : " unread") + (i.link ? " link" : "")}
                    onClick={() => { if (i.link) { nav(i.link); setOpen(null); } }}>
                    <span className="ii">{i.kind.startsWith("access") ? <KeyRound size={15} /> : i.kind.includes("support") ? <Eye size={15} /> : <Bell size={15} />}</span>
                    <div>
                      {i.title}
                      {i.body && <div className="muted small">{i.body}</div>}
                      <small>{ago(i.at)}</small>
                    </div>
                  </div>
                )) : <div className="empty" style={{ margin: 16 }}><b>You're all caught up</b></div>}
              </div>
            )}
            {open === "me" && (
              <div className="pop menu-pop" role="menu">
                <div style={{ padding: "8px 10px 10px" }}><b>{user.full_name}</b><div className="muted small">{user.email}</div></div>
                <hr />
                <Link to={`/admin/users/${user.id}`} role="menuitem"><Users size={15} /> My account and sign-ins</Link>
                <Link to="/admin/settings?tab=appearance" role="menuitem"><SlidersHorizontal size={15} /> Settings and appearance</Link>
                <button role="menuitem" onClick={toggleNav}>{collapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />} {collapsed ? "Expand" : "Collapse"} sidebar</button>
                <hr />
                <button role="menuitem" onClick={async () => { await signOut(); nav("/admin/login", { replace: true }); }}><LogOut size={15} /> Sign out</button>
              </div>
            )}
          </header>
          {children}
        </div>
        {palette && <Palette onClose={() => setPalette(false)} can={can} />}
        <Toasts />
      </div>
    </CrumbCtx.Provider>
  );
}

// ---------------------------------------------------------------- Ctrl+K command palette

const KIND_ICON: Record<string, LucideIcon> = { Company: Building2, Person: Users, Deal: Handshake, Order: Truck, Dispute: Gavel, Go: ChevronRight, Do: Plus };

function Palette({ onClose, can }: { onClose: () => void; can: (c: string) => boolean }) {
  const nav = useNavigate();
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<Hit[]>([]);
  const [sel, setSel] = useState(0);
  const list = useRef<HTMLDivElement>(null);

  const pages: Hit[] = useMemo(() => NAV.flatMap((g) => g.items.filter(([m]) => m === "settings" || can(`admin.${modOf(m)}.view`))
    .map(([, l, to, I]) => ({ kind: "Go", title: l, sub: g.group, link: to, icon: I }))), [can]);
  const actions: Hit[] = useMemo(() => [
    ...(can("admin.orgs.manage") ? [["Add stockist", "/admin/orgs?add=stockist"], ["Add buyer", "/admin/orgs?add=buyer"], ["Add NBFC", "/admin/orgs?add=nbfc"]] : []),
    ...(can("admin.officer.create") ? [["Add Verification officer", "/admin/team?add=officer"]] : []),
    ...(can("admin.notifications.manage") ? [["Send an announcement", "/admin/notifications?tab=announce"]] : []),
  ].map(([t, l]) => ({ kind: "Do", title: t, sub: "Action", link: l, icon: Plus })), [can]);

  useEffect(() => {
    const term = q.trim();
    if (term.length < 2) { setHits([]); return; }
    const t = setTimeout(() => api<Hit[]>("GET", `/api/v1/admin/search?q=${encodeURIComponent(term)}`).then(setHits).catch(() => setHits([])), 160);
    return () => clearTimeout(t);
  }, [q]);

  const lc = q.trim().toLowerCase();
  const items = [
    ...hits,
    ...pages.filter((p) => !lc || p.title.toLowerCase().includes(lc)).slice(0, lc ? 6 : 8),
    ...actions.filter((a) => !lc || a.title.toLowerCase().includes(lc)),
  ];
  useEffect(() => setSel(0), [q, hits.length]);
  const go = (h: Hit) => { nav(h.link); onClose(); };

  let lastKind = "";
  return (
    <div className="palette-scrim" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="palette" role="dialog" aria-modal="true" aria-label="Search">
        <div className="palette-input">
          <Search size={18} />
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search companies, people, deals, orders, or jump to a page"
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(s + 1, items.length - 1)); }
              if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(s - 1, 0)); }
              if (e.key === "Enter" && items[sel]) go(items[sel]);
              if (e.key === "Escape") onClose();
            }} aria-activedescendant={`pi-${sel}`} />
          <span className="kbd">Esc</span>
        </div>
        <div className="palette-list" ref={list} role="listbox">
          {!items.length && <div className="palette-group">No matches for “{q}”.</div>}
          {items.map((h, i) => {
            const group = h.kind === "Go" ? "Pages" : h.kind === "Do" ? "Actions" : "Results";
            const head = group !== lastKind ? <div className="palette-group">{group}</div> : null;
            lastKind = group;
            const I = h.icon ?? KIND_ICON[h.kind] ?? Receipt;
            return (
              <div key={h.kind + h.link + i}>
                {head}
                <div id={`pi-${i}`} role="option" aria-selected={i === sel} className={"palette-item" + (i === sel ? " on" : "")}
                  onMouseEnter={() => setSel(i)} onClick={() => go(h)}>
                  <span className="pi"><I size={15} /></span>
                  <span>{h.title}</span>
                  <small>{h.kind !== "Go" && h.kind !== "Do" ? `${h.kind} · ` : ""}{h.sub}</small>
                </div>
              </div>
            );
          })}
        </div>
        <div className="palette-foot"><span>↑↓ to move</span><span><CornerDownLeft size={12} /> to open</span><span>Esc to close</span></div>
      </div>
    </div>
  );
}
