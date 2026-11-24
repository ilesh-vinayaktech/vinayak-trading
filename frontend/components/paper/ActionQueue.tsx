"use client";

import { useQuery } from "@tanstack/react-query";
import { OrdersPanel } from "@/components/paper/OrdersPanel";
import { StockLink } from "@/components/paper/StockLink";
import { UpcomingNote } from "@/components/paper/UpcomingNote";
import { Panel } from "@/components/ui/Layout";
import { api } from "@/lib/api/client";
import { VenueContext, type Venue } from "@/lib/venue";

/** Everything that needs an answer today for one account, in one place on the home page: orders to approve or reject, and announced actions near what you hold. Shows nothing without that account. */
export function ActionQueue({ venue = "paper" }: { venue?: Venue }) {
  const acct = useQuery({ queryKey: ["paper", venue, "account"], queryFn: () => api.paperAccount(venue), retry: false, staleTime: 60_000 });
  const has = acct.data?.account != null;
  const sum = useQuery({ queryKey: ["paper", venue, "summary"], queryFn: () => api.paperSummary(venue), enabled: has, refetchInterval: 60_000 });
  if (!has || !sum.data) return null;
  const name = venue === "live" ? "live account, real money" : "paper account";
  const events = sum.data.positions.filter((p) => p.upcoming.length > 0);
  const pending = sum.data.pending_orders;
  if (pending === 0 && events.length === 0) return <Panel title={`Today: ${name}`}><p className="px-5 py-4 text-sm text-ink-soft">Nothing needs your answer.</p></Panel>;
  return (
    <VenueContext.Provider value={venue}>
    <div className="space-y-4" aria-label={`Needs your action today: ${name}`}>
      <h2 className={`text-sm font-semibold ${venue === "live" ? "text-red-700" : "text-ink-soft"}`}>Needs your action: {name}</h2>
      {pending > 0 ? <OrdersPanel only="pending" /> : null}
      {events.length > 0 ? (
        <Panel title="Announced actions on what you hold">
          <ul className="divide-y divide-line">
            {events.map((p) => <li key={p.instrument_id} className="px-5 py-3 text-sm"><StockLink symbol={p.symbol} id={p.instrument_id} /><UpcomingNote items={p.upcoming} /></li>)}
          </ul>
        </Panel>
      ) : null}
    </div>
    </VenueContext.Provider>
  );
}
