/* eslint-disable @typescript-eslint/no-explicit-any */
// Pieces shared by the buyer screens: masters, service labels, a live price breakup.
import type { ReactNode } from "react";

import { useLoad } from "../../admin/kit";
import type { ItemSpec } from "../../lib/itemSpec";

export type Item = {
  id: string; name: string; category: string; category_code: string; product: string; grade: string | null; size: string | null; form: string | null; mine: boolean;
} & ItemSpec;
export type Brand = { id: string; name: string; short: string };
export type Address = { id: string; name: string; address: string; city: string; state: string };
export type Masters = {
  items: Item[]; brands: Brand[]; addresses: Address[];
  reasons: Record<string, string[]>; gst_pct: number; open_days: number; delivery_window_hours: number; direct_reply_hours: number;
};
export type Svc = { mode: "free" | "per_mt" | "on_request" | "not_offered"; rate: number | null };

export const SERVICES: [string, string][] = [["loading", "Loading"], ["transport", "Transport"], ["unloading", "Unloading"]];
export const SVC_LABEL: Record<string, string> = Object.fromEntries(SERVICES);

export function useMasters() {
  return useLoad<Masters>("/api/v1/buyer/masters");
}

export function svcText(s: Svc) {
  return s.mode === "free" ? "free" : s.mode === "per_mt" ? `₹${s.rate}/MT` : s.mode === "on_request" ? "on request" : "not offered";
}

export function SvcPills({ services }: { services: Record<string, Svc> | null | undefined }) {
  const list = SERVICES.filter(([k]) => services?.[k] && services[k].mode !== "not_offered");
  if (!list.length) return <span className="muted small">Ex-warehouse only</span>;
  return (
    <span className="svc-pills">
      {list.map(([k, l]) => <span key={k} className={"svc-pill" + (services![k].mode === "free" ? " free" : "")}>{l} {svcText(services![k])}</span>)}
    </span>
  );
}

/** Same arithmetic as the server's breakup(): metal + per-MT services, GST on the lot. The server's numbers are what count. */
export function calcBreakup(rate: number, qty: number, services: Record<string, Svc>, keep: string[], gst: number) {
  const metal = rate * qty;
  const svc = keep.filter((k) => services[k] && ["free", "per_mt"].includes(services[k].mode)).map((k) => ({
    service: k, label: SVC_LABEL[k] ?? k, mode: services[k].mode, rate: services[k].rate, amount: services[k].mode === "per_mt" ? (services[k].rate ?? 0) * qty : 0,
  }));
  const taxable = metal + svc.reduce((a, s) => a + s.amount, 0);
  const g = Math.round(taxable * gst) / 100;
  return { metal, services: svc, taxable, gst_pct: gst, gst: g, total: taxable + g } as any;
}

export const today = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
export const plusDays = (n: number) => new Date(Date.now() + n * 864e5 - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);

/** Like Field, but a <div role="group">: for chip groups and option lists, which can't sit inside a <label>. */
export function Group({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className="afield" role="group" aria-label={label}>
      <span>{label}</span>
      {children}
      {hint && <small className="muted">{hint}</small>}
    </div>
  );
}
