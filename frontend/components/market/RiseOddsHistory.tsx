"use client";

import { useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/DataTable";
import { api } from "@/lib/api/client";

const pct = (v: number | null) => (v === null ? "–" : `${v > 0 ? "+" : ""}${v.toFixed(1)}%`);
const tone = (v: number | null) => (v === null || v === 0 ? "" : v > 0 ? "text-emerald-700" : "text-red-700");

/** What the model's past top and bottom picks did over the 5 sessions after each call, against the median stock that day. */
export function RiseOddsHistory({ kind }: { kind: "rel" | "up" }) {
  const q = useQuery({ queryKey: ["market", "rise-odds-history", kind], queryFn: () => api.marketRiseHistory(kind), staleTime: 5 * 60_000 });
  const [open, setOpen] = useState<string | null>(null);
  const [rise, lag] = kind === "rel" ? ["Rise picks", "Lag picks"] : ["Up picks", "Down picks"];
  if (q.isError) return <div className="p-3"><Alert tone="error" title="Could not load the past calls">Try again in a moment.</Alert></div>;
  if (q.isLoading || !q.data) return <div role="status" aria-label="Loading the past calls" className="p-3"><Skeleton className="h-32 w-full" /></div>;
  const { summary: s, days } = q.data;
  if (days.length === 0) return <p className="p-3 text-sm text-ink-soft">No past call has had its 5 sessions yet.</p>;
  return (
    <div>
      <div className="grid gap-3 px-3 py-3 text-sm sm:grid-cols-2">
        {([[rise, s.top, "beat"], [lag, s.bottom, "lagged"]] as const).map(([label, v, verb]) => (
          <div key={label} className="rounded-lg border border-line px-3 py-2">
            <div className="text-xs text-ink-soft">{label}, last {v.days} days</div>
            <div className="mt-0.5"><span className={`text-lg font-semibold tabular-nums ${tone(label === rise ? v.excess_pct : v.excess_pct === null ? null : -v.excess_pct)}`}>{pct(v.excess_pct)}</span> <span className="text-ink-soft">vs the median stock over 5 sessions</span></div>
            <div className="text-xs text-ink-soft">{v.hit_pct === null ? "–" : `${v.hit_pct}%`} of the picks {verb} the median stock</div>
          </div>
        ))}
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] text-left text-sm">
          <caption className="sr-only">Each past scored day: what its top and bottom picks did over the next 5 sessions</caption>
          <thead className="border-b border-line text-xs text-ink-soft"><tr><th scope="col" className="px-3 py-2">Called on</th><th scope="col" className="px-2 text-right">Median stock</th><th scope="col" className="px-2 text-right">{rise}</th><th scope="col" className="px-2 text-right">Beat it</th><th scope="col" className="px-2 text-right">{lag}</th><th scope="col" className="px-2 text-right">Lagged it</th></tr></thead>
          <tbody>
            {days.map((d) => (
              <Fragment key={d.day}>
                <tr className="cursor-pointer border-b border-line hover:bg-slate-50" onClick={() => setOpen(open === d.day ? null : d.day)}>
                  <th scope="row" className="whitespace-nowrap px-3 py-1.5 font-medium"><button type="button" className="text-brand hover:underline" aria-expanded={open === d.day} onClick={(e) => { e.stopPropagation(); setOpen(open === d.day ? null : d.day); }}>{d.day}</button></th>
                  <td className="px-2 text-right tabular-nums text-ink-soft">{pct(d.market_median_pct)}</td>
                  <td className={`px-2 text-right tabular-nums ${tone(d.top_median_pct)}`}>{pct(d.top_median_pct)}</td>
                  <td className="px-2 text-right tabular-nums text-ink-soft">{d.top_hit_pct === null ? "–" : `${Math.round(d.top_hit_pct)}%`}</td>
                  <td className={`px-2 text-right tabular-nums ${tone(d.bottom_median_pct)}`}>{pct(d.bottom_median_pct)}</td>
                  <td className="px-2 text-right tabular-nums text-ink-soft">{d.bottom_hit_pct === null ? "–" : `${Math.round(d.bottom_hit_pct)}%`}</td>
                </tr>
                {open === d.day ? (
                  <tr className="border-b border-line bg-slate-50/60">
                    <td colSpan={6} className="px-3 py-2 text-xs">
                      <div className="grid gap-3 sm:grid-cols-2">
                        {([[rise, d.top], [lag, d.bottom]] as const).map(([label, list]) => (
                          <div key={label}><div className="mb-1 font-medium text-ink-soft">{label}: change over the next 5 sessions</div>
                            <ul className="columns-2 gap-4">{list.map((p) => <li key={p.instrument_id} className="flex justify-between gap-2"><span>{p.symbol}</span><span className={`tabular-nums ${tone(p.return_pct)}`}>{pct(p.return_pct)}</span></li>)}</ul>
                          </div>
                        ))}
                      </div>
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
