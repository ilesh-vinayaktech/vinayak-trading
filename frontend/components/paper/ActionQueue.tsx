"use client";

import { useQuery } from "@tanstack/react-query";
import { StatCard } from "@/components/ui/Layout";
import { api } from "@/lib/api/client";
import type { Venue } from "@/lib/venue";

const LABEL: Record<Venue, string> = { paper: "Paper", live: "Live" };

/** Two small cards for one account on the home page: how many orders wait for your answer and how many holdings have an announced action or results meeting. Each opens the real page. Nothing without that account. */
export function ActionQueue({ venue = "paper" }: { venue?: Venue }) {
  const acct = useQuery({ queryKey: ["paper", venue, "account"], queryFn: () => api.paperAccount(venue), retry: false, staleTime: 60_000 });
  const has = acct.data?.account != null;
  const sum = useQuery({ queryKey: ["paper", venue, "summary"], queryFn: () => api.paperSummary(venue), enabled: has, refetchInterval: 60_000 });
  if (!has || !sum.data) return null;
  const events = sum.data.positions.filter((p) => p.upcoming.length > 0);
  const pending = sum.data.pending_orders;
  const base = `/paper?mode=${venue}`;
  const real = venue === "live" ? " (real money)" : "";
  return (
    <>
      <StatCard label={`${LABEL[venue]}: orders to answer${real}`} value={pending} tone={pending > 0 ? (venue === "live" ? "bad" : "warn") : undefined} href={`${base}&tab=orders`} hint={pending > 0 ? "Open the orders to approve or reject" : "Nothing waiting"} />
      <StatCard label={`${LABEL[venue]}: holdings with an event`} value={events.length} tone={events.length > 0 ? "warn" : undefined} href={base} hint={events.length > 0 ? events.slice(0, 3).map((p) => p.symbol).join(", ") + (events.length > 3 ? ` +${events.length - 3}` : "") : "No ex-date or results meeting near"} />
    </>
  );
}
