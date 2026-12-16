// Stockist workspace (Stockist owner + Stockist admin). Same shell language as the admin panel:
// grouped sidebar with counts, breadcrumbs, notifications. Links show only what this person may do;
// the API enforces every right regardless.
import {
  Bell, Building2, ChevronRight, ClipboardList, History, LifeBuoy, FileBarChart2, Gavel, Handshake, LayoutDashboard, LogOut, Package, PackageCheck,
  PanelLeftClose, PanelLeftOpen, SlidersHorizontal, Tags, Truck, Users, Warehouse, type LucideIcon,
} from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";

import { CrumbCtx, Avatar, Toasts, ago, type Crumb } from "../admin/kit";
import { Brand } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { SupportBanner } from "../pages/SupportView";

export type Ctx = {
  org: { id: string; name: string; status: string };
  can: Record<string, boolean>;
  all_warehouses: boolean;
  needs_approval: boolean;
  warehouses: { id: string; name: string; city: string; state: string }[];
  counts: Record<string, number>;
  cutoff: string;
  cutoff_passed: boolean;
  pay_terms?: { terms: "advance" | "on_delivery" | "credit"; credit_days: number | null; label: string };
};

const StockistCtx = createContext<{ ctx: Ctx | null; reload: () => void }>({ ctx: null, reload: () => undefined });
export const useStockist = () => useContext(StockistCtx);

// key, label, path, icon, right needed (from context.can)
const NAV: { group: string; items: [string, string, string, LucideIcon, string][] }[] = [
  { group: "Overview", items: [["home", "Home", "/stockist", LayoutDashboard, "view"]] },
  { group: "Stock", items: [["stock", "Today's stock", "/stockist/stock", Package, "view"], ["rates", "Selling rates", "/stockist/rates", Tags, "rates"],
    ["approvals", "Stock approvals", "/stockist/approvals", PackageCheck, "stock"], ["warehouses", "Warehouses", "/stockist/warehouses", Warehouse, "view"]] },
  { group: "Trade", items: [["enquiries", "Enquiries & quotes", "/stockist/enquiries", ClipboardList, "negotiations"], ["deals", "Deal approvals", "/stockist/deals", Handshake, "deals"],
    ["orders", "Orders & dispatch", "/stockist/orders", Truck, "orders"], ["disputes", "Disputes", "/stockist/disputes", Gavel, "disputes"]] },
  { group: "Company", items: [["reports", "Reports", "/stockist/reports", FileBarChart2, "view"], ["team", "Team", "/stockist/team", Users, "team"],
    ["profile", "Company profile", "/stockist/profile", Building2, "profile"], ["support", "Help & support", "/stockist/support", LifeBuoy, "support"]] },
];
const HOT = new Set(["deals", "orders", "disputes"]);

type Inbox = { unread: number; items: { id: string; kind: string; title: string; body: string | null; at: string; read: boolean; link: string | null }[] };

export default function StockistShell({ children }: { children: ReactNode }) {
  const { user, signOut } = useAuth();
  const nav = useNavigate();
  const loc = useLocation();
  const [ctx, setCtx] = useState<Ctx | null>(null);
  const [inbox, setInbox] = useState<Inbox | null>(null);
  const [open, setOpen] = useState<null | "inbox" | "me">(null);
  const [crumbs, setCrumbs] = useState<Crumb[]>([]);
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem("sx_nav") === "min"; } catch { return false; }
  });

  const load = useCallback(() => {
    api<Ctx>("GET", "/api/v1/stockist/context").then(setCtx).catch(() => undefined);
    api<Inbox>("GET", "/api/v1/inbox").then(setInbox).catch(() => undefined);
  }, []);
  useEffect(() => {
    load();
    const t = setInterval(load, 60000);
    return () => clearInterval(t);
  }, [load]);
  useEffect(() => { setOpen(null); load(); }, [loc.pathname, load]);
  useEffect(() => {
    const k = (e: KeyboardEvent) => e.key === "Escape" && setOpen(null);
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, []);
  const toggleNav = () => setCollapsed((c) => { try { localStorage.setItem("sx_nav", c ? "full" : "min"); } catch { /* ignore */ } return !c; });

  if (!user) return null;
  const roleName = user.roles.map((r) => r.name).join(", ");
  const groups = ctx ? NAV.map((g) => ({ ...g, items: g.items.filter(([, , , , right]) => ctx.can[right]) })).filter((g) => g.items.length) : [];

  return (
    <StockistCtx.Provider value={{ ctx, reload: load }}>
      <CrumbCtx.Provider value={setCrumbs}>
        <SupportBanner />
        <div className={"admin company" + (collapsed ? " collapsed" : "")}>
          <nav className="side" aria-label="Workspace sections">
            <div className="side-top">
              <Brand />
              <button className="collapse-btn" onClick={toggleNav} aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}>
                {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
              </button>
            </div>
            {ctx && <div className="org-chip" title={ctx.org.name}><Avatar name={ctx.org.name} /><span className="nav-label">{ctx.org.name}</span></div>}
            {groups.map((g) => (
              <div className="side-group" key={g.group}>
                <span>{g.group}</span>
                {g.items.map(([k, l, to, I]) => {
                  const n = ctx?.counts[k];
                  return (
                    <NavLink key={k} to={to} end={to === "/stockist"} className={({ isActive }) => "nav" + (isActive ? " active" : "")} title={collapsed ? l : undefined}>
                      <I size={17} strokeWidth={1.9} />
                      <span className="nav-label">{l}</span>
                      {!!n && <span className={"nav-count" + (HOT.has(k) ? " hot" : "")}>{n}</span>}
                      {!!n && <i className="dotcount" />}
                    </NavLink>
                  );
                })}
              </div>
            ))}
          </nav>

          <div className="amain">
            <header className="atop">
              <nav className="crumbs" aria-label="Breadcrumb">
                <Link to="/stockist">{ctx?.org.name ?? "Workspace"}</Link>
                {crumbs.map(([l, to], i) => (
                  <span key={i} style={{ display: "contents" }}>
                    <ChevronRight size={14} />
                    {to && i < crumbs.length - 1 ? <Link to={to}>{l}</Link> : <b>{l}</b>}
                  </span>
                ))}
              </nav>
              <span className="grow" />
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
                      <span className="ii"><Bell size={15} /></span>
                      <div>{i.title}{i.body && <div className="muted small">{i.body}</div>}<small>{ago(i.at)}</small></div>
                    </div>
                  )) : <div className="empty" style={{ margin: 16 }}><b>You're all caught up</b></div>}
                </div>
              )}
              {open === "me" && (
                <div className="pop menu-pop" role="menu">
                  <div style={{ padding: "8px 10px 10px" }}><b>{user.full_name}</b><div className="muted small">{roleName}, {user.org.name}</div></div>
                  <hr />
                  <Link to="/stockist/activity" role="menuitem"><History size={15} /> My activity</Link>
                  <Link to="/settings" role="menuitem"><SlidersHorizontal size={15} /> Settings and appearance</Link>
                  <button role="menuitem" onClick={toggleNav}>{collapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />} {collapsed ? "Expand" : "Collapse"} sidebar</button>
                  <hr />
                  <button role="menuitem" onClick={async () => { await signOut(); nav("/login", { replace: true }); }}><LogOut size={15} /> Sign out</button>
                </div>
              )}
            </header>
            {children}
          </div>
          <Toasts />
        </div>
      </CrumbCtx.Provider>
    </StockistCtx.Provider>
  );
}
