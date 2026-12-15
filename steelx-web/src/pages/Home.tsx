import { useEffect, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";

import { Brand } from "../components/ui";
import { api, ApiError } from "../lib/api";
import { loginPathFor, useAuth } from "../lib/auth";
import { supportView } from "../lib/api";
import { SupportBanner } from "./SupportView";

// Each workspace module appears only if the user holds its permission.
// The API enforces the same permission on every request; hiding here is convenience only.
const MODULES: { perm: string; name: string }[] = [
  { perm: "signup.approve", name: "Sign-up approvals" },
  { perm: "document.verify", name: "Document checks" },
  { perm: "access.manage", name: "Roles & access" },
  { perm: "user.manage", name: "Users" },
  { perm: "audit.view", name: "Audit trail" },
  { perm: "credit.decide", name: "Buyer credit" },
  { perm: "payment.disburse", name: "Payments to stockists" },
  { perm: "product.update", name: "Stock & prices" },
  { perm: "product.approve", name: "Listing approvals" },
  { perm: "product.view", name: "Products" },
  { perm: "price.negotiate", name: "Enquiries & quotes" },
  { perm: "deal.approve", name: "Deal approvals" },
  { perm: "dispatch.manage", name: "Dispatch" },
  { perm: "delivery.respond", name: "Deliveries" },
  { perm: "staff.manage", name: "Your team" },
];

type Device = { id: string; channel: string; ip: string | null; user_agent: string | null; last_seen_at: string; current: boolean };

function deviceName(ua: string | null): string {
  if (!ua) return "Unknown device";
  const browser = /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Firefox\//.test(ua) ? "Firefox" : /Safari\//.test(ua) ? "Safari" : "Browser";
  const os = /Windows/.test(ua) ? "Windows" : /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : /Mac OS/.test(ua) ? "macOS" : /Linux/.test(ua) ? "Linux" : "";
  return os ? `${browser} on ${os}` : browser;
}


export default function Home() {
  const { user, can, signOut } = useAuth();
  const nav = useNavigate();
  const loc = useLocation();
  const [devices, setDevices] = useState<Device[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const backupLeft = (loc.state as { backupLeft?: number } | null)?.backupLeft;

  const loadDevices = () => api<Device[]>("GET", "/api/v1/auth/sessions").then(setDevices).catch(() => setDevices([]));
  useEffect(() => {
    void loadDevices();
  }, []);

  if (!user) return null;
  if (user.org.type === "platform" && !supportView()) return <Navigate to="/admin" replace />;
  if (user.org.type === "stockist" && user.org.status === "active") return <Navigate to="/stockist" replace />;
  if (user.org.type === "buyer" && user.org.status === "active") return <Navigate to="/buyer" replace />;
  const pending = user.org.status === "pending_verification" || user.org.status === "rejected";
  const mine = MODULES.filter((m) => can(m.perm));

  async function out() {
    const to = loginPathFor(user);
    await signOut();
    nav(to, { replace: true });
  }

  async function endDevice(id: string) {
    try {
      await api("POST", `/api/v1/auth/sessions/${id}/revoke`);
      setMsg("Signed out of that device.");
      void loadDevices();
    } catch (e) {
      setMsg((e as ApiError).message);
    }
  }

  return (
    <>
      <SupportBanner />
      <header className="top">
        <Brand />
        <span className="grow" />
        <div className="who">
          {user.full_name}
          <small>
            {user.roles.map((r) => r.name).join(", ")}, {user.org.name}
          </small>
        </div>
        <Link className="btn btn-quiet" to="/settings">Settings</Link>
        {!supportView() && <button className="btn btn-quiet" onClick={() => void out()}>
          Sign out
        </button>}
      </header>

      <div className="work">
        <h1>{user.org.name}</h1>

        {backupLeft !== undefined && (
          <p className="notice" role="status">
            You signed in with a backup code. {backupLeft} left. Set up your authenticator again soon.
          </p>
        )}

        {pending ? (
          <div className="pending">
            <b>Waiting for approval</b>
            <p>You'll get an SMS once your GST, PAN and documents are verified.</p>
          </div>
        ) : (
          <>
            <h3>Sections</h3>
            {mine.length ? (
              <div className="modules">
                {mine.map((m) => (
                  <div className="module" key={m.perm}>
                    <b>{m.name}</b>
                    {m.perm === "staff.manage" ? <Link className="when" to="/team">Open</Link> : <span className="when">Coming soon</span>}
                  </div>
                ))}
              </div>
            ) : (
              <p className="lede">No access yet. Ask your company owner.</p>
            )}
          </>
        )}

        <h3>Signed-in devices</h3>
        <div className="devices">
          {devices.map((d) => (
            <div className="device" key={d.id}>
              <div className="grow">
                {deviceName(d.user_agent)} {d.channel === "app" ? "(app)" : ""}
                <small>
                  {d.ip ?? "Unknown network"}, last active {new Date(d.last_seen_at).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" })}
                </small>
              </div>
              {d.current ? (
                <span className="here">This device</span>
              ) : (
                <button className="btn btn-quiet" onClick={() => void endDevice(d.id)}>
                  Sign out
                </button>
              )}
            </div>
          ))}
        </div>
        {msg && <p className="notice">{msg}</p>}
      </div>
    </>
  );
}
