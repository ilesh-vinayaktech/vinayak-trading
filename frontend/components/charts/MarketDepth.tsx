"use client";

import type { Live } from "@/lib/schemas";

type Depth = NonNullable<Live["depth"]>;

/** The order book Kite sends while the market is live: five best bids and offers, with the totals waiting on each side. */
export function MarketDepth({ depth }: { depth: Depth }) {
  const rows = depth.buy.map((b, i) => ({ b, s: depth.sell[i] }));
  const peak = Math.max(1, ...depth.buy.map((l) => l.qty), ...depth.sell.map((l) => l.qty));
  const total = depth.total_buy + depth.total_sell;
  const buyPct = total > 0 ? Math.round((100 * depth.total_buy) / total) : 50;
  const cell = (l: Depth["buy"][number] | undefined, side: "buy" | "sell") =>
    l && l.qty > 0 ? (
      <div className="relative flex justify-between px-2 py-1 tabular-nums">
        <span aria-hidden="true" className={`absolute inset-y-0 ${side === "buy" ? "right-0 bg-emerald-100" : "left-0 bg-red-100"}`} style={{ width: `${(100 * l.qty) / peak}%` }} />
        <span className="relative">{side === "buy" ? `${l.qty} (${l.orders})` : l.price}</span>
        <span className="relative">{side === "buy" ? l.price : `${l.qty} (${l.orders})`}</span>
      </div>
    ) : (
      <div className="px-2 py-1 text-slate-400">-</div>
    );
  return (
    <section aria-label="Market depth" className="rounded-lg border border-line bg-white p-3 text-xs">
      <div className="mb-2 flex items-center justify-between">
        <h2 className="text-sm font-semibold">Market depth</h2>
        <span className="text-slate-500">Buyers {buyPct}% · Sellers {100 - buyPct}% of the book</span>
      </div>
      <div className="grid grid-cols-2 gap-x-3">
        <div className="px-2 pb-1 font-medium text-emerald-700">Bid: quantity (orders) and price</div>
        <div className="px-2 pb-1 font-medium text-red-700">Offer: price and quantity (orders)</div>
        {rows.map((r, i) => (
          <div key={i} className="contents">
            {cell(r.b, "buy")}
            {cell(r.s, "sell")}
          </div>
        ))}
        <div className="border-t border-line px-2 pt-1 font-medium">Total bids {depth.total_buy.toLocaleString("en-IN")}</div>
        <div className="border-t border-line px-2 pt-1 text-right font-medium">Total offers {depth.total_sell.toLocaleString("en-IN")}</div>
      </div>
    </section>
  );
}
