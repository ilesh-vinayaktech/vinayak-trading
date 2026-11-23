"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/DataTable";
import { Panel } from "@/components/ui/Layout";
import { ApiError, api } from "@/lib/api/client";

const money = (n: number) => n.toLocaleString("en-IN", { maximumFractionDigits: 2 });
const crore = (n: number) => `Rs ${(n / 1e7).toFixed(2)} crore`;

/** How far one stock normally moves, how bad it has dipped, how liquid it is, how many shares a fixed rupee risk buys, and what the trade costs. No direction. */
export function RiskCardPanel({ symbol }: { symbol: string }) {
  const [risk, setRisk] = useState(1000);
  const q = useQuery({ queryKey: ["market", "risk-card", symbol, risk], queryFn: () => api.marketRiskCard(symbol, risk), retry: false });
  if (q.isLoading) return <div role="status" aria-label="Loading the risk card"><Skeleton className="h-32 w-full" /></div>;
  if (q.isError) return q.error instanceof ApiError && q.error.status === 404 ? null : <Alert tone="error" title="Could not load the risk card">Try again in a moment.</Alert>;
  const d = q.data;
  if (!d) return null;
  if (!d.enough_history || d.atr === undefined || d.atr_pct === undefined || d.price === undefined || d.stop_price === undefined || d.stop_distance === undefined || d.adv_value === undefined)
    return <Alert tone="info" title="Not enough history for a risk card">{d.symbol} has too few bars since its last split or bonus.</Alert>;
  const qty = d.qty ?? 0;
  return (
    <Panel title="Risk and cost of a trade">
      <div className="grid gap-4 p-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <div><div className="text-xs text-ink-faint">Normal daily move (14-day ATR)</div><div className="font-medium tabular-nums">{money(d.atr)} ({d.atr_pct.toFixed(1)}%)</div></div>
        <div><div className="text-xs text-ink-faint">Worst dip in the last year</div><div className="font-medium tabular-nums">{d.max_drawdown_pct?.toFixed(0)}% (worst day {d.worst_day_pct?.toFixed(1)}%)</div></div>
        <div><div className="text-xs text-ink-faint">Traded per day (median, 20 days)</div><div className="font-medium tabular-nums">{crore(d.adv_value)}</div></div>
        <div><div className="text-xs text-ink-faint">Round-trip cost</div><div className="font-medium tabular-nums">{d.round_trip_pct == null ? "unknown (no cost schedule)" : `${d.round_trip_pct.toFixed(2)}% of the trade`}</div></div>
      </div>
      <div className="border-t border-line p-3 text-sm">
        <label className="flex flex-wrap items-center gap-2">
          <span className="text-ink-soft">If I risk Rs</span>
          <input type="number" min={1} step={100} value={risk} onChange={(e) => setRisk(Math.max(1, Number(e.target.value) || 1))} className="w-28 rounded border border-line px-2 py-1 tabular-nums" aria-label="Rupees at risk" />
          <span className="text-ink-soft">on this trade:</span>
        </label>
        <p className="mt-2">
          {qty > 0
            ? <>Buy <b>{qty}</b> shares (about Rs {money(d.value ?? 0)}) with a stop at <b>{money(d.stop_price)}</b>, 2 ATR ({money(d.stop_distance)}) below {money(d.price)}.{d.limited_by === "liquidity" ? " Size is held back by liquidity: never more than 5% of a day's traded value." : ""}</>
            : <>Rs {money(risk)} does not buy a single share with a 2 ATR stop ({money(d.stop_distance)}) or the stock is too thinly traded. Raise the amount at risk.</>}
        </p>
        {d.cost_words ? <p className="mt-1 text-ink-soft">Round-trip cost is {((d.cost_vs_atr ?? 0) * 100).toFixed(0)}% of a normal day&apos;s move: {d.cost_words}.</p> : null}
      </div>
      <p className="border-t border-line px-3 py-2 text-xs text-ink-faint">As of {d.as_of}. This says how big and how costly, not which way the stock goes. Cost is the broker and statutory charges from the cost schedule plus slippage for a trade this size (Rs 20,000 where the risk buys less).</p>
    </Panel>
  );
}
