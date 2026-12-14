/* eslint-disable @typescript-eslint/no-explicit-any */
import { CheckCircle2 } from "lucide-react";
import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";

import { Badge, Btn, Empty, Page, State, Tabs, act, hours, inr, label, useLoad, useReason, when } from "../../admin/kit";
import { useStockist } from "../StockistShell";
import type { Masters } from "./Stock";

type Change = { id: string; kind: string; status: string; warehouse: string; item: string; brand: string | null; change: Record<string, any>;
  batch: string | null; submitted_by: string | null; submitted_at: string; waiting_hours: number | null; decided_by: string | null;
  decided_at: string | null; reason: string | null };

export function changeText(c: Change["change"], kind: string) {
  if (kind === "new_line") return `New line: ${c.qty_mt} MT at ${inr(c.rate)}${c.show_price ? ", shown to buyers" : ""}`;
  if (kind === "sold_out") return "Mark sold out";
  const parts: string[] = [];
  if (c.qty_mt) parts.push(`Quantity ${c.qty_mt[0]} → ${c.qty_mt[1]} MT`);
  if (c.rate) parts.push(`Rate ${inr(c.rate[0])} → ${inr(c.rate[1])}`);
  if (c.show_price) parts.push(c.show_price[1] ? "Show price to buyers" : "Hide price from buyers");
  return parts.join(" · ");
}

export default function Approvals() {
  const { ctx, reload: reloadCtx } = useStockist();
  const loc = useLocation();
  const owner = !!ctx?.can.approve;
  const [tab, setTab] = useState<"pending" | "decided" | "mine">(() => (new URLSearchParams(loc.search).get("tab") as any) ?? "pending");
  useEffect(() => { if (ctx && !owner) setTab("mine"); }, [ctx, owner]);
  const list = useLoad<Change[]>(ctx ? `/api/v1/stockist/approvals?tab=${owner ? tab : "mine"}` : null);
  const m = useLoad<Masters>("/api/v1/stockist/masters");
  const [sel, setSel] = useState<Set<string>>(new Set());
  const { ask, node } = useReason();
  const after = () => { setSel(new Set()); void list.reload(); reloadCtx(); };
  const rows = list.data ?? [];

  return (
    <Page title="Stock approvals" actions={owner && tab === "pending" && sel.size > 0 && (
      <Btn tone="primary" onClick={async () => { if (await act("POST", "/api/v1/stockist/approvals/approve-many", { ids: [...sel] }, `${sel.size} change${sel.size > 1 ? "s" : ""} approved.`)) after(); }}>
        Approve {sel.size} selected</Btn>)}>
      {owner && <Tabs tabs={[["pending", "Waiting", ctx?.counts.approvals], ["decided", "Decided"], ...(ctx?.can.stock ? [["mine", "My changes"] as ["mine", string]] : [])]} value={tab} onChange={setTab} />}
      <State loading={list.loading && !list.data} error={list.error}>
        {rows.length ? (
          <div className="cards">
            {rows.map((c) => (
              <div key={c.id} className="board-item approval">
                {owner && tab === "pending" && <input type="checkbox" aria-label={`Select ${c.item}`} checked={sel.has(c.id)} onChange={(e) => {
                  const n = new Set(sel); if (e.target.checked) n.add(c.id); else n.delete(c.id); setSel(n);
                }} />}
                <div className="grow">
                  <b>{c.item}{c.brand ? ` · ${c.brand}` : ""}</b>
                  <div>{changeText(c.change, c.kind)}</div>
                  <small className="muted">{c.warehouse} · {c.submitted_by ?? "—"} · {when(c.submitted_at)}{c.batch ? ` · batch ${c.batch}` : ""}
                    {c.status === "pending" && c.waiting_hours !== null ? ` · waiting ${hours(c.waiting_hours)}` : ""}</small>
                  {c.status !== "pending" && <small className="muted">{label(c.status)}{c.decided_by ? ` by ${c.decided_by}` : ""}{c.decided_at ? `, ${when(c.decided_at)}` : ""}{c.reason ? `. Reason: ${c.reason}` : ""}</small>}
                </div>
                <Badge v={c.status} />
                {owner && c.status === "pending" && tab === "pending" && (
                  <span className="row-actions">
                    <Btn tone="primary" onClick={async () => { if (await act("POST", `/api/v1/stockist/approvals/${c.id}/approve`, undefined, "Approved. Buyers see the new values now.")) after(); }}>Approve</Btn>
                    <Btn tone="danger" onClick={async () => {
                      const reason = await ask(`Reject change to ${c.item}`, { chips: m.data?.reasons.product_rejection, confirm: "Reject", danger: true,
                        hint: "The person who made it is told the reason and can send it again." });
                      if (reason && await act("POST", `/api/v1/stockist/approvals/${c.id}/reject`, { reason }, "Rejected.")) after();
                    }}>Reject</Btn>
                  </span>
                )}
                {tab === "mine" && c.status === "pending" && (
                  <span className="row-actions">
                    <Btn onClick={async () => { if (await act("POST", `/api/v1/stockist/approvals/${c.id}/remind`, undefined, "Reminder sent to the owner.")) after(); }}>Remind owner</Btn>
                    <Btn tone="ghost" onClick={async () => { if (await act("POST", `/api/v1/stockist/approvals/${c.id}/withdraw`, undefined, "Withdrawn.")) after(); }}>Withdraw</Btn>
                  </span>
                )}
              </div>
            ))}
          </div>
        ) : <Empty title={tab === "pending" ? "Nothing waiting for approval" : "No changes yet"} icon={CheckCircle2} />}
      </State>
      {node}
    </Page>
  );
}
