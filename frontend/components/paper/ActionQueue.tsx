"use client";

import { useQuery } from "@tanstack/react-query";
import { OrdersPanel } from "@/components/paper/OrdersPanel";
import { StockLink } from "@/components/paper/StockLink";
import { UpcomingNote } from "@/components/paper/UpcomingNote";
import { Panel } from "@/components/ui/Layout";
import { api } from "@/lib/api/client";

/** Everything that needs an answer today, in one place on the home page: orders to approve or reject, and announced actions near what you hold. Shows nothing without a paper account. */
export function ActionQueue() {
  const acct = useQuery({ queryKey: ["paper", "paper", "account"], queryFn: () => api.paperAccount("paper"), retry: false, staleTime: 60_000 });
  const has = acct.data?.account != null;
  const sum = useQuery({ queryKey: ["paper", "paper", "summary"], queryFn: () => api.paperSummary("paper"), enabled: has, refetchInterval: 60_000 });
  if (!has || !sum.data) return null;
  const events = sum.data.positions.filter((p) => p.upcoming.length > 0);
  const pending = sum.data.pending_orders;
  if (pending === 0 && events.length === 0) return <Panel title="Today"><p className="px-5 py-4 text-sm text-ink-soft">Nothing needs your answer.</p></Panel>;
  return (
    <div className="space-y-4" aria-label="Needs your action today">
      {pending > 0 ? <OrdersPanel only="pending" /> : null}
      {events.length > 0 ? (
        <Panel title="Announced actions on what you hold">
          <ul className="divide-y divide-line">
            {events.map((p) => <li key={p.instrument_id} className="px-5 py-3 text-sm"><StockLink symbol={p.symbol} id={p.instrument_id} /><UpcomingNote items={p.upcoming} /></li>)}
          </ul>
        </Panel>
      ) : null}
    </div>
  );
}
