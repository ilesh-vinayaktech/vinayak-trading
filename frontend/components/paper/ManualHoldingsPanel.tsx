"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Alert } from "@/components/ui/Alert";
import { DataTable, EmptyState, Skeleton, type Column } from "@/components/ui/DataTable";
import { Panel, StatCard } from "@/components/ui/Layout";
import { api } from "@/lib/api/client";
import { fmtMoney } from "@/lib/formatting";
import type { BrokerAccount } from "@/lib/schemas";

type Holding = BrokerAccount["holdings"][number];
const n = (s: string) => Number.parseFloat(s);
const tone = (v: number) => (v < 0 ? "text-red-700" : v > 0 ? "text-emerald-700" : "");
const rupees = (v: number) => (v < 0 ? `-₹${fmtMoney(String(Math.round(-v)), 0)}` : `₹${fmtMoney(String(Math.round(v)), 0)}`);

/** What the by-hand shares of one holding are worth and earn. Display only: Kite gives one average price for the whole holding, so the by-hand part is taken at that average. */
const byHand = (h: Holding) => {
  const q = n(h.outside_qty), last = n(h.last_price), avg = n(h.average_price);
  return { qty: q, value: q * last, pnl: q * (last - avg) };
};

const columns: Column<Holding>[] = [
  { key: "symbol", header: "Stock", cell: (h) => (h.instrument_id === null ? <span className="font-medium">{h.symbol}</span> : <Link href={`/data/instruments?id=${h.instrument_id}`} className="font-medium text-brand hover:underline" aria-label={`Open ${h.symbol}`}>{h.symbol}</Link>) },
  { key: "hand", header: "Bought by you", className: "text-right", cell: (h) => <span className="tabular-nums">{fmtMoney(h.outside_qty, 0)}</span> },
  { key: "plat", header: "Bought by the platform", className: "text-right", hideBelow: "md", cell: (h) => <span className="tabular-nums text-ink-soft">{fmtMoney(h.platform_qty, 0)}</span> },
  { key: "avg", header: "Average", className: "text-right", hideBelow: "sm", cell: (h) => `₹${fmtMoney(h.average_price)}` },
  { key: "last", header: "Last", className: "text-right", hideBelow: "sm", cell: (h) => `₹${fmtMoney(h.last_price)}` },
  { key: "value", header: "Value", className: "text-right", cell: (h) => rupees(byHand(h).value) },
  { key: "pnl", header: "Profit / loss", className: "text-right", cell: (h) => <span className={`tabular-nums ${tone(byHand(h).pnl)}`}>{rupees(byHand(h).pnl)}</span> },
];

/** The live account's other half: shares and orders placed by hand in the Kite app. Listed here so the whole picture is in one place; the platform never sells or counts them. */
export function ManualHoldingsPanel() {
  const q = useQuery({ queryKey: ["broker", "account"], queryFn: api.brokerAccount, refetchInterval: 5 * 60_000 }); // each read asks Kite, so not often
  if (q.isLoading) return <div role="status" aria-label="Loading your Kite holdings"><Skeleton className="h-28 w-full" /></div>;
  if (q.isError || !q.data) return <Alert tone="error" title="Could not read your Kite holdings">Try again in a moment.</Alert>;
  const d = q.data;
  if (d.state !== "ok")
    return (
      <Alert tone={d.state === "unavailable" ? "error" : "info"} title="Your Kite holdings are not shown">
        {d.message ?? (d.state === "not_connected" ? "Connect Kite to see the shares you bought yourself here." : "The Kite session has ended (Zerodha ends it at 06:00 IST). Connect again.")}{" "}
        {d.state !== "unavailable" ? <Link href="/kite" className="font-medium text-brand hover:underline">Open Kite connection</Link> : null}
      </Alert>
    );
  const mine = d.holdings.filter((h) => n(h.outside_qty) > 0);
  const total = mine.reduce((a, h) => a + byHand(h).value, 0), pnl = mine.reduce((a, h) => a + byHand(h).pnl, 0);
  const all = n(d.totals.holdings_value);
  return (
    <Panel title="Shares you bought yourself (outside the platform)">
      <div className="grid gap-4 p-3 sm:grid-cols-3">
        <StatCard label="Worth now" value={rupees(total)} hint={`${mine.length} stock${mine.length === 1 ? "" : "s"}`} />
        <StatCard label="Profit / loss" value={rupees(pnl)} tone={pnl < 0 ? "bad" : pnl > 0 ? "good" : undefined} />
        <StatCard label="Share of your Kite holdings" value={all > 0 ? `${((100 * total) / all).toFixed(0)}%` : "-"} hint={`Whole Kite account: ₹${fmtMoney(d.totals.holdings_value)}`} />
      </div>
      <DataTable caption="Shares bought by hand" columns={columns} rows={mine} rowKey={(h) => h.symbol} empty={<EmptyState icon="chart" title="Nothing bought by hand">Every share in your Kite account was bought by the platform.</EmptyState>} />
      {d.positions.length > 0 ? (
        <p className="border-t border-line px-3 py-2 text-sm text-ink-soft">Today at Kite: {d.positions.map((p) => `${p.symbol} ${fmtMoney(p.quantity, 0)} (${p.product})`).join(", ")}. These include orders the platform placed today; they join the holdings once settled.</p>
      ) : null}
      <p className="border-t border-line px-3 py-2 text-xs text-ink-faint">Read from Kite, read only. The platform only sells shares it bought with its own orders, so these are never sold, cancelled or counted as a mismatch. Kite gives one average price per stock, so the by-hand part is valued at it. These shares are not in the account value above, which is the platform&apos;s own book.</p>
    </Panel>
  );
}
