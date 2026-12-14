import { ArrowRight, CheckCircle2 } from "lucide-react";
import { Link } from "react-router-dom";

import { Spark } from "../../admin/LineChart";
import { Card, Empty, Page, State, compactInr, inr, num, useLoad } from "../../admin/kit";
import { useStockist } from "../StockistShell";

type HomeData = {
  actions: { kind: string; title: string; link: string; urgent?: boolean }[];
  figures: { stock_mt: number; lines: number; fresh: number; shown: number; held_mt: number; payments_today: number };
  ticker: { id: string; item: string; brand: string | null; warehouse: string; rate: number; prev: number | null; change_pct: number | null; show_price: boolean }[];
};

export default function StockistHome() {
  const { ctx } = useStockist();
  const h = useLoad<HomeData>("/api/v1/stockist/home");
  const f = h.data?.figures;
  return (
    <Page title="Home">
      <State loading={h.loading && !h.data} error={h.error}>
        {h.data && f && (
          <>
            <div className="kpis6">
              <div className="kpi"><span>Available to sell</span><b>{num(f.stock_mt, 1)} MT</b><span className="delta">{f.lines} stock lines</span></div>
              <div className="kpi"><span>Confirmed today</span><b className={f.fresh < f.lines ? "down" : "up"}>{f.fresh} / {f.lines}</b>
                <span className="delta">{ctx?.cutoff_passed ? "Cutoff passed" : `Cutoff ${ctx?.cutoff ?? ""}`}</span></div>
              <div className="kpi"><span>Prices shown to buyers</span><b>{f.shown}</b><span className="delta">of {f.lines} lines</span></div>
              <div className="kpi"><span>Held for deals</span><b>{num(f.held_mt, 1)} MT</b><span className="delta">not available to others</span></div>
              <div className="kpi"><span>Paid by NBFC today</span><b className={f.payments_today ? "up" : undefined}>{f.payments_today ? compactInr(f.payments_today) : "₹0"}</b></div>
            </div>

            <div className="dash">
              <div className="dash-main">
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
                  ) : (
                    <Empty title="You're all caught up" icon={CheckCircle2} />
                  )}
                </Card>
              </div>
              <aside className="rail">
                <Card title="My rates today">
                  {h.data.ticker.length ? (
                    <div className="ticker">
                      {h.data.ticker.map((t) => (
                        <div key={t.id} className="ticker-row">
                          <span className="grow">{t.item}<small>{[t.brand, t.warehouse].filter(Boolean).join(" · ")}</small></span>
                          <span className="num">
                            <b>{inr(t.rate)}</b>
                            {t.change_pct !== null && t.change_pct !== 0 && (
                              <small className={t.change_pct > 0 ? "up" : "down"}>{t.change_pct > 0 ? "▲" : "▼"} {Math.abs(t.change_pct).toFixed(1)}%</small>
                            )}
                          </span>
                          {t.prev !== null && <Spark values={[t.prev, t.rate]} />}
                        </div>
                      ))}
                    </div>
                  ) : <Empty title="No stock lines yet" />}
                </Card>
              </aside>
            </div>
          </>
        )}
      </State>
    </Page>
  );
}
