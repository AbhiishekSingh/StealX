import { ArrowRight, CheckCircle2, ClipboardList, Search } from "lucide-react";
import { Link } from "react-router-dom";

import { Card, Empty, Page, State, compactInr, day, label, useLoad } from "../../admin/kit";
import { useBuyer } from "../BuyerShell";

type HomeData = {
  actions: { kind: string; title: string; link: string; urgent?: boolean }[];
  figures: {
    open_items: number; offers: number; orders_in_progress: number; credit_available: number | null; credit_status: string | null;
    next_emi: { amount: number; due: string; overdue: boolean } | null;
  };
};

export default function BuyerHome() {
  const { ctx } = useBuyer();
  const h = useLoad<HomeData>("/api/v1/buyer/home");
  const f = h.data?.figures;
  return (
    <Page title="Home" actions={ctx?.verified && <>
      {ctx.can.find && <Link className="btn btn-quiet sm" to="/buyer/find"><Search size={15} /> Find steel</Link>}
      {ctx.can.post && <Link className="btn btn-primary sm" to="/buyer/enquiries/new"><ClipboardList size={15} /> New enquiry</Link>}
    </>}>
      <State loading={h.loading && !h.data} error={h.error}>
        {h.data && f && (
          <>
            <div className="buyer-kpis">
              <Link to="/buyer/enquiries" className="kpi"><span>Open enquiry items</span><b>{f.open_items}</b><span className="delta">still collecting quotes</span></Link>
              <Link to="/buyer/enquiries" className="kpi"><span>Offers to answer</span><b className={f.offers ? "down" : undefined}>{f.offers}</b>
                <span className="delta">{f.offers ? "counter, accept or decline" : "nothing waiting on you"}</span></Link>
              <Link to="/buyer/orders" className="kpi"><span>Orders in progress</span><b>{f.orders_in_progress}</b><span className="delta">with the NBFC or on the way</span></Link>
              <Link to="/buyer/credit" className="kpi"><span>Credit available</span>
                <b>{f.credit_available !== null ? compactInr(f.credit_available) : "—"}</b>
                <span className="delta">{f.next_emi ? <>{f.next_emi.overdue ? "EMI overdue: " : "Next EMI: "}{compactInr(f.next_emi.amount)} on {day(f.next_emi.due)}</> : label(f.credit_status) }</span></Link>
            </div>
            <Card title="Needs your action">
              {h.data.actions.length ? (
                <div className="todo">
                  {h.data.actions.map((a) => (
                    <Link key={a.kind} to={a.link} className={"todo-row" + (a.urgent ? " urgent" : "")}>
                      <i aria-hidden="true" />
                      <span className="grow">{a.title}</span>
                      <ArrowRight size={16} />
                    </Link>
                  ))}
                </div>
              ) : <Empty title="You're all caught up" icon={CheckCircle2} />}
            </Card>
          </>
        )}
      </State>
    </Page>
  );
}
