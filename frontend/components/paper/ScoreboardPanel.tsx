"use client";

import { useQuery } from "@tanstack/react-query";
import { Alert } from "@/components/ui/Alert";
import { Panel, StatCard } from "@/components/ui/Layout";
import { api } from "@/lib/api/client";
import { useVenue } from "@/lib/venue";

const pct = (n: number | null) => (n === null ? "n/a" : `${n >= 0 ? "+" : ""}${n.toFixed(1)}%`);
const VERDICT = { too_early: ["Too early to say", undefined], ahead: ["Ahead of the market", "good"], behind: ["Behind the market", "bad"] } as const;

/** What the account has earned since it started against the market over the same days. It says "too early" until there are enough sessions and closed trades. */
export function ScoreboardPanel() {
  const mode = useVenue();
  const q = useQuery({ queryKey: ["paper", mode, "scoreboard"], queryFn: () => api.paperScoreboard(mode), retry: false });
  if (q.isError) return <Alert tone="error" title="Could not load the scoreboard">Try again in a moment.</Alert>;
  const s = q.data;
  if (!s) return null;
  const [label, tone] = VERDICT[s.verdict];
  return (
    <Panel title={`Scoreboard since ${s.since}`}>
      <div className="grid gap-4 p-5 sm:grid-cols-2 xl:grid-cols-5">
        <StatCard label="Verdict" value={label} tone={tone} hint={`${s.days} sessions, ${s.trades} closed trades`} />
        <StatCard label="Account return" value={pct(s.return_pct)} hint="After costs" />
        <StatCard label="Market over the same days" value={pct(s.benchmark_pct)} hint={s.benchmark} />
        <StatCard label="Random 10-stock baskets" value={s.control ? `${pct(s.control.median_pct)} typical` : "n/a"} hint={s.control ? `Middle 80%: ${pct(s.control.p10_pct)} to ${pct(s.control.p90_pct)}. You beat ${s.control.beat_pct.toFixed(0)}% of 1,000, before their costs` : "Too few liquid stocks priced"} />
        <StatCard label="Difference" value={pct(s.excess_pct)} hint={s.win_rate_pct === null ? "No closed trades yet" : `${s.win_rate_pct.toFixed(0)}% of trades won`} />
      </div>
      <p className="px-5 pb-4 text-xs text-ink-soft">{s.note}</p>
    </Panel>
  );
}
