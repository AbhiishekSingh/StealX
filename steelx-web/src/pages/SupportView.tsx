import { useEffect, useState } from "react";
import { Navigate } from "react-router-dom";

import { api, supportView } from "../lib/api";
import { useAuth } from "../lib/auth";

/** Opened by an admin in a new tab: stores the read-only token for this tab only, then shows the user's workspace. */
export function SupportViewStart() {
  const [ready, setReady] = useState(false);
  const { reload } = useAuth();
  useEffect(() => {
    try {
      const data = JSON.parse(decodeURIComponent(window.location.hash.slice(1)));
      sessionStorage.setItem("sx_va", JSON.stringify(data));
      history.replaceState(null, "", "/support-view");
    } catch {
      /* no token: fall through */
    }
    void reload().then(() => setReady(true));
  }, [reload]);
  return ready ? <Navigate to="/home" replace /> : <div className="center">Opening support view…</div>;
}

export function SupportBanner() {
  const va = supportView();
  const [left, setLeft] = useState(() => (va ? Math.max(0, new Date(va.exp).getTime() - Date.now()) : 0));
  useEffect(() => {
    if (!va) return;
    const t = setInterval(() => setLeft(Math.max(0, new Date(va.exp).getTime() - Date.now())), 1000);
    return () => clearInterval(t);
  }, [va]);
  if (!va) return null;
  const end = async () => {
    try { await api("POST", `/api/v1/admin/view-as/${va.sid}/end`); } catch { /* already ended */ }
    sessionStorage.removeItem("sx_va");
    window.close();
    window.location.href = "/admin/view-as";
  };
  const m = Math.floor(left / 60000), s = Math.floor((left % 60000) / 1000);
  return (
    <div className="support-banner" role="status">
      <span>Support view of <b>{va.user.name}</b> ({va.user.org}). Read only — nothing can be changed. {left > 0 ? `Ends in ${m}:${String(s).padStart(2, "0")}.` : "This view has ended."}</span>
      <button className="btn sm btn-quiet" onClick={() => void end()}>End support view</button>
    </div>
  );
}
