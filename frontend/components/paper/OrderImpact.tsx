"use client";

import { PILL } from "@/components/market/RotationView";
import type { OrderImpact as Impact } from "@/lib/schemas";

const money = (n: number) => `₹${Math.round(n).toLocaleString("en-IN")}`;
const pct = (n: number | null, d = 1) => (n === null ? null : `${n.toFixed(d)}%`);

/**
 * What approving this order does to the account, under the stock's name: how big it is, what you lose if the stop is hit, what getting in and out costs, how concentrated the account becomes, the phase of
 * its sector, and a warning for each limit it crosses. Facts only: it never blocks or changes the order, and shows nothing for what could not be worked out.
 */
export function OrderImpact({ impact: i, side }: { impact: Impact | undefined; side: "BUY" | "SELL" }) {
  if (!i) return null;
  const lines: string[] = [];
  if (i.pct_of_equity !== null) lines.push(`${money(i.value)} is ${pct(i.pct_of_equity)} of the account`);
  if (side === "BUY" && i.risk_if_stopped !== null && i.stop_price !== null) lines.push(`stop at ${money(i.stop_price)}: you lose ${money(i.risk_if_stopped)} (${pct(i.risk_pct_of_equity)}) if it is hit`);
  if (i.round_trip_pct !== null) lines.push(`in and out costs ${pct(i.round_trip_pct, 2)}${i.cost_vs_atr !== null ? ` (${Math.round(100 * i.cost_vs_atr)}% of a normal day's move)` : ""}`);
  if (i.industry && i.industry_pct_before !== null && i.industry_pct_after !== null) lines.push(`${i.industry} goes from ${pct(i.industry_pct_before)} to ${pct(i.industry_pct_after)} of the account`);
  if (lines.length === 0 && i.warnings.length === 0 && !i.sectors?.length) return null;
  return (
    <div className="mt-1 space-y-0.5 text-xs font-normal text-ink-soft" aria-label="What this order does to the account">
      {lines.map((l) => <div key={l}>{l}</div>)}
      {i.sectors?.length ? (
        <div className="flex flex-wrap items-center gap-1">
          {i.sectors.map((s) => (
            <span key={s.name} title={`Rank ${s.rank} of ${s.of} sectors by 6-month strength`} className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${PILL[s.phase as keyof typeof PILL] ?? "bg-slate-100"}`}>{s.name}: {s.phase}</span>
          ))}
        </div>
      ) : null}
      {i.warnings.map((w) => <div key={w} className="font-medium text-amber-700">⚠ {w}</div>)}
    </div>
  );
}
