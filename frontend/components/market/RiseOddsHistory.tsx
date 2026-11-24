"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/DataTable";
import { Tabs } from "@/components/ui/Layout";
import { api } from "@/lib/api/client";

const pct = (v: number | null) => (v === null ? "–" : `${v > 0 ? "+" : ""}${v.toFixed(1)}%`);
const tone = (v: number | null) => (v === null || v === 0 ? "text-ink-soft" : v > 0 ? "text-emerald-700" : "text-red-700");
const price = (v: number | null) => (v === null ? "–" : v.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
/** Share of the picks (with a price by then) that were right at each session: beat (rise side) or lagged (lag side) the median stock, and ended above the call price. */
function share(list: { returns: (number | null)[] }[], k: number, ok: (v: number) => boolean) {
  const have = list.map((r) => r.returns[k]).filter((v): v is number => v !== null);
  return have.length === 0 ? null : { n: have.filter(ok).length, of: have.length };
}
const short = (iso: string | null) => (iso ? new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-IN", { day: "numeric", month: "short", timeZone: "UTC" }) : "–");

/** The picks the model made on one past day, and how each stood on the sessions after it: change since that day's close. */
export function RiseOddsHistory({ kind }: { kind: "rel" | "up" }) {
  const [day, setDay] = useState<string | undefined>(undefined);
  const [side, setSide] = useState<"top" | "bottom">("top");
  const q = useQuery({ queryKey: ["market", "rise-odds-history", kind, day ?? "latest"], queryFn: () => api.marketRiseHistory(kind, day), staleTime: 5 * 60_000 });
  if (q.isError) return <div className="p-3"><Alert tone="error" title="Could not load the past calls">Try again in a moment.</Alert></div>;
  if (q.isLoading || !q.data) return <div role="status" aria-label="Loading the past calls" className="p-3"><Skeleton className="h-32 w-full" /></div>;
  const d = q.data;
  if (d.day === null) return <p className="p-3 text-sm text-ink-soft">No stock has been scored yet.</p>;
  const list = side === "top" ? d.top : d.bottom;
  const labels: { key: "top" | "bottom"; label: string }[] = kind === "rel" ? [{ key: "top", label: "Rise picks" }, { key: "bottom", label: "Lag picks" }] : [{ key: "top", label: "Up picks" }, { key: "bottom", label: "Down picks" }];
  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2 px-3 pt-2">
        <label className="flex items-center gap-2 text-sm text-ink-soft">Called on
          <select className="rounded-md border border-line bg-panel px-2 py-1 text-sm text-ink" value={d.day} onChange={(e) => setDay(e.target.value)}>
            {d.scored_days.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
        <Tabs label="Past picks side" tabs={labels} value={side} onChange={setSide} />
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] text-left text-sm">
          <caption className="sr-only">Each pick made on {d.day}: its change since that day&apos;s close, at the close of each session after</caption>
          <thead className="border-b border-line text-xs text-ink-soft">
            <tr><th scope="col" className="px-3 py-2">Stock</th><th scope="col" className="px-2">Name</th><th scope="col" className="px-2 text-right">Odds then</th><th scope="col" className="px-2 text-right">Price then</th>
              {d.sessions.map((s, i) => <th key={i} scope="col" className="px-2 text-right">{`+${i + 1} day${i ? "s" : ""}`}<div className="font-normal text-ink-faint">{short(s)}</div></th>)}<th scope="col" className="px-2 text-right">Price at +5 days</th></tr>
          </thead>
          <tbody>
            {list.map((r) => (
              <tr key={r.instrument_id} className="border-b border-line">
                <th scope="row" className="whitespace-nowrap px-3 py-1.5 font-medium">{r.symbol}</th>
                <td className="max-w-48 truncate px-2 text-xs text-ink-soft">{r.name ?? ""}</td>
                <td className="px-2 text-right tabular-nums text-ink-soft">{Math.round(r.prob * 100)}%</td>
                <td className="px-2 text-right tabular-nums">{price(r.price)}</td>
                {r.returns.map((v, i) => <td key={i} className={`px-2 text-right tabular-nums ${tone(v)}`}>{pct(v)}</td>)}
                <td className={`px-2 text-right font-medium tabular-nums ${tone(r.returns[4] ?? null)}`}>{price(r.prices[4] ?? null)}</td>
              </tr>
            ))}
            <tr className="bg-slate-50 font-medium">
              <th scope="row" className="px-3 py-1.5" colSpan={4}>Median stock</th>
              {d.market_median_pct.map((v, i) => <td key={i} className={`px-2 text-right tabular-nums ${tone(v)}`}>{pct(v)}</td>)}
              <td />
            </tr>
            {([[side === "top" ? "Picks that beat the median stock (right calls)" : "Picks that lagged the median stock (right calls)", (k: number, v: number) => (side === "top" ? v > (d.market_median_pct[k] ?? 0) : v < (d.market_median_pct[k] ?? 0))], ["Picks that ended above the call price", (_k: number, v: number) => v > 0]] as const).map(([label, ok]) => (
              <tr key={label} className="border-t border-line">
                <th scope="row" className="px-3 py-1.5 font-medium" colSpan={4}>{label}</th>
                {d.sessions.map((_, k) => { const c = share(list, k, (v) => ok(k, v)); return <td key={k} className={`px-2 text-right tabular-nums ${c === null ? "text-ink-soft" : c.n * 2 >= c.of ? "text-emerald-700" : "text-red-700"}`} title={c ? `${c.n} of ${c.of}` : undefined}>{c === null ? "–" : `${Math.round((100 * c.n) / c.of)}%`}</td>; })}
                <td />
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
