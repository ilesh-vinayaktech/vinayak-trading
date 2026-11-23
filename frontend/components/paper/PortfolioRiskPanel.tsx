"use client";

import { useQuery } from "@tanstack/react-query";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/DataTable";
import { Panel } from "@/components/ui/Layout";
import { api } from "@/lib/api/client";
import { useVenue } from "@/lib/venue";

const pct = (n: number | null, d = 1) => (n === null ? "not enough history" : `${n.toFixed(d)}%`);

/** The book as one portfolio: how concentrated, which sectors, how alike the holdings move, how volatile, how much it follows the market. */
export function PortfolioRiskPanel() {
  const mode = useVenue();
  const q = useQuery({ queryKey: ["paper", mode, "risk"], queryFn: () => api.paperRisk(mode), refetchInterval: 60_000 });
  if (q.isLoading) return <div role="status" aria-label="Loading portfolio risk"><Skeleton className="h-32 w-full" /></div>;
  if (q.isError || !q.data) return <Alert tone="error" title="Could not load portfolio risk">Try again in a moment.</Alert>;
  const d = q.data;
  if (d.top === null) return <Panel title="Portfolio risk"><p className="p-3 text-sm text-ink-soft">Nothing is held, so the whole account is cash.</p></Panel>;
  const heavy = d.sectors.find((s) => s.pct > 30);
  return (
    <Panel title="Portfolio risk">
      <div className="grid gap-4 p-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <div><div className="text-xs text-ink-faint">Largest holding</div><div className="font-medium tabular-nums">{d.top.symbol} {pct(d.top.pct)} of the account</div></div>
        <div><div className="text-xs text-ink-faint">Cash</div><div className="font-medium tabular-nums">{pct(d.cash_pct, 0)}</div></div>
        <div><div className="text-xs text-ink-faint">Like this many equal holdings</div><div className="font-medium tabular-nums">{d.effective_names?.toFixed(1)}</div></div>
        <div><div className="text-xs text-ink-faint">Worst fall of the account so far</div><div className="font-medium tabular-nums">{pct(d.equity_drawdown_pct)}</div></div>
        <div><div className="text-xs text-ink-faint">Yearly swing (volatility)</div><div className="font-medium tabular-nums">{pct(d.volatility_pct)}</div></div>
        <div><div className="text-xs text-ink-faint">Beta against the Nifty 500</div><div className="font-medium tabular-nums">{d.beta === null ? "not enough history" : d.beta.toFixed(2)}</div></div>
        <div><div className="text-xs text-ink-faint">How alike the holdings move</div><div className="font-medium tabular-nums">{d.avg_correlation === null ? "needs two holdings and history" : d.avg_correlation.toFixed(2)}</div></div>
      </div>
      <div className="border-t border-line p-3 text-sm">
        <h3 className="mb-1 text-xs font-semibold text-ink-soft">Sectors (share of the account)</h3>
        <ul className="space-y-1">{d.sectors.map((s) => <li key={s.sector} className="flex items-center gap-2"><span className="w-48 truncate">{s.sector}</span><span aria-hidden="true" className="h-2 rounded-sm bg-brand" style={{ width: `${Math.min(100, s.pct)}%`, maxWidth: "50%" }} /><span className="tabular-nums text-ink-soft">{s.pct.toFixed(1)}%</span></li>)}</ul>
        {heavy ? <p className="mt-2 text-ink-soft">{heavy.sector} is {heavy.pct.toFixed(0)}% of the account: one bad week there moves everything.</p> : null}
        {d.missing_history.length ? <p className="mt-2 text-ink-faint">No price history for {d.missing_history.join(", ")}: left out of volatility, beta and correlation.</p> : null}
      </div>
      <p className="border-t border-line px-3 py-2 text-xs text-ink-faint">From the last year of daily closes (based on {d.days} common days); shares weighted as they are today, cash earns nothing. A beta of 1 moves with the market, 0.5 half as much. Days with a move above 40% are left out as probable splits. This shows how the book is built, not where prices go.</p>
    </Panel>
  );
}
