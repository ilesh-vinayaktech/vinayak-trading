"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/DataTable";
import { Panel, Tabs } from "@/components/ui/Layout";
import { api } from "@/lib/api/client";
import type { KiteRisk, PortfolioRisk } from "@/lib/schemas";
import { useVenue } from "@/lib/venue";

const pct = (n: number | null, d = 1) => (n === null ? "not enough history" : `${n.toFixed(d)}%`);
type Shown = Omit<PortfolioRisk, "equity" | "equity_drawdown_pct"> & { equity_drawdown_pct?: number | null; manual_pct?: number | null; manual_value?: number };
type Scope = "platform" | "account";

/** The book as one portfolio: how concentrated, which sectors, how alike the holdings move, how volatile, how much it follows the market. In Live, a switch widens it to the whole Kite account, shares bought by hand included. */
export function PortfolioRiskPanel() {
  const mode = useVenue();
  const [scope, setScope] = useState<Scope>("platform");
  const platform = useQuery({ queryKey: ["paper", mode, "risk"], queryFn: () => api.paperRisk(mode), refetchInterval: 60_000, enabled: scope === "platform" || mode !== "live" });
  const account = useQuery({ queryKey: ["broker", "risk"], queryFn: api.kiteRisk, refetchInterval: 5 * 60_000, enabled: mode === "live" && scope === "account" }); // each read asks Kite
  const wide = mode === "live" && scope === "account";
  const q = wide ? account : platform;
  const switcher = mode === "live" ? <div className="px-3 pt-2"><Tabs tabs={[{ key: "platform", label: "Platform book" }, { key: "account", label: "Whole Kite account" }]} value={scope} onChange={setScope} label="What to measure" /></div> : null;
  if (q.isLoading) return <div role="status" aria-label="Loading portfolio risk"><Skeleton className="h-32 w-full" /></div>;
  if (q.isError || !q.data) return <Alert tone="error" title="Could not load portfolio risk">Try again in a moment.</Alert>;
  const k = wide ? (q.data as KiteRisk) : null;
  if (k && k.state !== "ok")
    return (
      <Panel title="Portfolio risk">
        {switcher}
        <div className="p-3"><Alert tone={k.state === "unavailable" ? "error" : "info"} title="Your Kite account is not shown">{k.message ?? (k.state === "not_connected" ? "Connect Kite to see your whole account here." : "The Kite session has ended (Zerodha ends it at 06:00 IST). Connect again.")}{" "}{k.state !== "unavailable" ? <Link href="/kite" className="font-medium text-brand hover:underline">Open Kite connection</Link> : null}</Alert></div>
      </Panel>
    );
  const d = q.data as unknown as Shown;
  if (d.top === null) return <Panel title="Portfolio risk">{switcher}<p className="p-3 text-sm text-ink-soft">{wide ? "Nothing is held in the Kite account, so it is all cash." : "Nothing is held, so the whole account is cash."}</p></Panel>;
  const heavy = d.sectors.find((s) => s.pct > 30);
  return (
    <Panel title={wide ? "Portfolio risk: whole Kite account" : "Portfolio risk"}>
      {switcher}
      {wide && d.manual_pct != null ? <p className="px-3 pt-2 text-sm" data-testid="manual-share">{d.manual_pct.toFixed(0)}% of this account (₹{Math.round(d.manual_value ?? 0).toLocaleString("en-IN")}) was bought outside the platform. The platform never sells it; it is counted here because it is part of what you can lose.</p> : null}
      <div className="grid gap-4 p-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
        <div><div className="text-xs text-ink-faint">Largest holding</div><div className="font-medium tabular-nums">{d.top.symbol} {pct(d.top.pct)} of the account</div></div>
        <div><div className="text-xs text-ink-faint">Cash</div><div className="font-medium tabular-nums">{pct(d.cash_pct, 0)}</div></div>
        <div><div className="text-xs text-ink-faint">Like this many equal holdings</div><div className="font-medium tabular-nums">{d.effective_names?.toFixed(1)}</div></div>
        {d.equity_drawdown_pct === undefined ? null : <div><div className="text-xs text-ink-faint">Worst fall of the account so far</div><div className="font-medium tabular-nums">{pct(d.equity_drawdown_pct)}</div></div>}
        <div><div className="text-xs text-ink-faint">Yearly swing (volatility)</div><div className="font-medium tabular-nums">{pct(d.volatility_pct)}</div></div>
        <div><div className="text-xs text-ink-faint">Beta against the Nifty 500</div><div className="font-medium tabular-nums">{d.beta === null ? "not enough history" : d.beta.toFixed(2)}</div></div>
        <div><div className="text-xs text-ink-faint">How alike the holdings move</div><div className="font-medium tabular-nums">{d.avg_correlation === null ? "needs two holdings and history" : d.avg_correlation.toFixed(2)}</div></div>
      </div>
      <div className="border-t border-line p-3 text-sm">
        <h3 className="mb-1 text-xs font-semibold text-ink-soft">Sectors (share of the account)</h3>
        <ul className="space-y-1">{d.sectors.map((s) => <li key={s.sector} className="flex items-center gap-2"><span className="w-48 truncate">{s.sector}</span><span aria-hidden="true" className="h-2 rounded-sm bg-brand" style={{ width: `${Math.min(100, s.pct)}%`, maxWidth: "50%" }} /><span className="tabular-nums text-ink-soft">{s.pct.toFixed(1)}%</span></li>)}</ul>
        {heavy ? <p className="mt-2 text-ink-soft">{heavy.sector === "Unclassified" ? `${heavy.pct.toFixed(0)}% of the account is in stocks that are not in any sector list we hold` : `${heavy.sector} is ${heavy.pct.toFixed(0)}% of the account`}: one bad week there moves everything.</p> : null}
        {d.missing_history.length ? <p className="mt-2 text-ink-faint">No price history for {d.missing_history.join(", ")}: left out of volatility, beta and correlation.</p> : null}
      </div>
      <p className="border-t border-line px-3 py-2 text-xs text-ink-faint">From the last year of daily closes (based on {d.days} common days); shares weighted as they are today, cash earns nothing. A beta of 1 moves with the market, 0.5 half as much. Days with a move above 40% are left out as probable splits. This shows how the book is built, not where prices go.</p>
    </Panel>
  );
}
