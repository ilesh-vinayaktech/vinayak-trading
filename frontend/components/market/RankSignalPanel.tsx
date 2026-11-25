"use client";
import { HeartButton } from "@/components/market/HeartButton";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Alert } from "@/components/ui/Alert";
import { money } from "@/components/market/LivePrice";
import { Skeleton } from "@/components/ui/DataTable";
import { Panel } from "@/components/ui/Layout";
import { api } from "@/lib/api/client";
import type { RankSignalToday } from "@/lib/schemas";

type Item = RankSignalToday["buy"][number];

const rankText = (r: number | null) => (r === null ? "out" : String(Math.round(r)));

function Table({ caption, rows, empty, testId, tone, held }: { caption: string; rows: Item[]; empty: string; testId: string; tone: string; held: boolean }) {
  return (
    <div className="overflow-x-auto" data-testid={testId}>
      <table className="w-full min-w-[260px] text-left text-sm">
        <caption className="pb-1 text-left text-xs font-medium text-ink-soft">{caption}</caption>
        <thead className="border-b border-line text-xs text-ink-soft">
          <tr>
            <th scope="col" className="py-1.5 pr-2">Stock</th>
            {held ? <th scope="col" className="px-2 text-right">Held since</th> : null}
            <th scope="col" className="px-2 text-right">Last close</th>
            <th scope="col" className="px-2 text-right">Rank</th>
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? <tr><td colSpan={held ? 4 : 3} className="py-2 text-xs text-ink-soft">{empty}</td></tr> : null}
          {rows.map((r) => (
            <tr key={r.instrument_id} className="border-b border-line last:border-0">
              <th scope="row" className="whitespace-nowrap py-1.5 pr-2 font-medium"><HeartButton symbol={r.symbol} id={r.instrument_id} /> <Link href={`/data/instruments?id=${r.instrument_id}`} className="text-brand hover:underline">{r.symbol}</Link></th>
              {held ? <td className="px-2 text-right tabular-nums text-ink-soft">{r.entry_day ?? "–"}</td> : null}
              <td className="px-2 text-right tabular-nums">{r.close !== null ? money(r.close) : "–"}</td>
              <td className={`px-2 text-right tabular-nums ${tone}`}>{rankText(r.rank_pct)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The day's calls of the frozen rank rule: what to buy at the next open (into the slots free among its 20), what to sell (the second close in a row outside the top 25%), what to watch (the first). The rule's own calls, long only: never an order. */
export function RankSignalPanel() {
  const q = useQuery({ queryKey: ["market", "rank-today"], queryFn: () => api.marketRankToday(20), staleTime: 5 * 60_000 });
  const d = q.data;
  const slots = d?.rule.max_positions ?? 20;
  const keep = d?.rule.keep_top ?? 75;
  return (
    <Panel title="Rank signal: today's calls">
      {q.isError ? <div className="p-3"><Alert tone="error" title="Could not load the rank signal">Try again in a moment.</Alert></div> : null}
      {q.isLoading ? <div role="status" aria-label="Loading the rank signal" className="p-3"><Skeleton className="h-32 w-full" /></div> : null}
      {d && d.day === null ? <p className="p-3 text-sm text-ink-soft">No stock has been ranked yet. The signal is made each trading morning before the open, once the US close is in.</p> : null}
      {d && d.day !== null ? (
        <>
          <p className="px-3 pt-2 text-sm" data-testid="rank-summary">
            As of the close of <strong>{d.day}</strong>: <strong>{d.counts.buy}</strong> to buy at the next open, <strong>{d.counts.sell}</strong> to sell, <strong>{d.counts.watch}</strong> to watch, <strong>{d.counts.in_position}</strong> of {slots} held by the rule, out of {d.scored} stocks ranked.
          </p>
          <div className="grid gap-4 p-3 md:grid-cols-3">
            <Table caption="Buy at the next open, best first" rows={d.buy} empty="Nothing to buy: every slot is held." testId="rank-buy" tone="text-emerald-700" held={false} />
            <Table caption={`Sell at the next open (second close in a row outside the top ${100 - keep}%)`} rows={d.sell} empty="Nothing to sell today." testId="rank-sell" tone="text-red-700" held />
            <Table caption="Watch: one sell signal, sold if the next close is outside the top too" rows={d.watch} empty="Nothing on watch." testId="rank-watch" tone="text-amber-700" held />
          </div>
        </>
      ) : null}
      <p className="border-t border-line px-3 py-2 text-xs text-ink-faint">
        A frozen rule (model {d?.model_version ?? "–"}): a model ranks the liquid stocks each night by their expected {d?.rule.horizon ?? 20}-session return against the others; the best not held are bought at the next open until {slots} are held, and a held stock is sold after {d?.rule.confirm ?? 2} closes in a row outside the top {100 - keep}% (or out of the liquid stocks). No stop, long only. Made each morning, because it reads the US close.
        Tested on 2019 to 2024 (walk-forward, real costs): 42.9% a year, worst fall -35%, against 23-26% for random picks under the same rule. Read once on 2025 to 2026, outside the formal holdout route and so not confirmatory: 25.1% a year against 4.0% for the Nifty 500 total return, worst fall -27% against -15%, nearly all of it in 2026. About two years, not conclusive, and flattered by survivorship. A lean from past prices, not advice and not an order.
      </p>
    </Panel>
  );
}
