"use client";

import { useQuery } from "@tanstack/react-query";
import { Alert } from "@/components/ui/Alert";
import { StockLink } from "@/components/paper/StockLink";
import { DataTable, EmptyState, type Column } from "@/components/ui/DataTable";
import { Panel } from "@/components/ui/Layout";
import { api } from "@/lib/api/client";
import { REJECT_REASONS, type Journal } from "@/lib/schemas";
import { useVenue } from "@/lib/venue";

type Trade = Journal["trades"][number];
const money = (s: string) => Number(s).toLocaleString("en-IN", { maximumFractionDigits: 0 });
const columns: Column<Trade>[] = [
  { key: "symbol", header: "Stock", cell: (t) => <StockLink symbol={t.symbol} id={t.instrument_id} /> },
  { key: "held", header: "Held", cell: (t) => <span className="whitespace-nowrap text-ink-soft">{t.entry_day} to {t.exit_day} ({t.days} d)</span> },
  { key: "ret", header: "Return after costs", className: "text-right", cell: (t) => <span className={`tabular-nums ${t.return_pct >= 0 ? "text-emerald-700" : "text-red-700"}`}>{t.return_pct.toFixed(1)}% (Rs {money(t.pnl)})</span> },
  { key: "odds", header: "Rise odds at entry", className: "text-right", hideBelow: "md", cell: (t) => (t.entry_odds_pct === null ? "n/a" : `${t.entry_odds_pct.toFixed(0)}th pct`) },
  { key: "why", header: "Why in", hideBelow: "sm", cell: (t) => <span className="text-ink-soft">{t.entry_reason}</span> },
  { key: "out", header: "Why out", hideBelow: "sm", cell: (t) => <span className="text-ink-soft">{t.exit_reason}</span> },
];

/** Every closed trade with the reason given when it was bought and sold and what it earned after costs, so decisions can be judged afterwards. */
export function JournalPanel() {
  const mode = useVenue();
  const q = useQuery({ queryKey: ["paper", mode, "journal"], queryFn: () => api.paperJournal(mode) });
  if (q.isError) return <Alert tone="error" title="Could not load the journal">Try again in a moment.</Alert>;
  const s = q.data?.summary;
  const d = q.data?.declined;
  const label = (code: string) => REJECT_REASONS.find(([c]) => c === code)?.[1] ?? "No reason given";
  return (
    <Panel title="Decision journal">
      {d && d.rejected + d.expired > 0 ? (
        <p className="px-3 pt-2 text-sm text-ink-soft" data-testid="declined">
          Orders not taken: {d.rejected} rejected{d.reasons.length ? ` (${d.reasons.map((r) => `${label(r.reason)} ${r.count}`).join(", ")})` : ""} and {d.expired} left to expire unanswered.
          {d.expired > d.rejected ? " More orders expire than you answer: check that the alert reaches you in time." : ""}
        </p>
      ) : null}
      {s && s.trades > 0 ? (
        <p className="px-3 pt-2 text-sm text-ink-soft">
          {s.trades} closed trades: {s.wins} won ({s.win_rate_pct?.toFixed(0)}%), average {s.avg_return_pct?.toFixed(1)}% after costs, held {s.avg_days?.toFixed(0)} days on average, Rs {money(s.net_pnl)} in total.
          {s.trades < 30 ? " Too few trades to say whether the strategy works." : ""}
        </p>
      ) : null}
      <DataTable caption="Closed trades" columns={columns} rows={q.data?.trades} rowKey={(t) => `${t.symbol}-${t.entry_day}-${t.exit_day}`} loading={q.isLoading} empty={<EmptyState icon="scroll" title="No closed trades yet">A trade appears here once a bought stock has been sold.</EmptyState>} />
    </Panel>
  );
}
