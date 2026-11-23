"use client";

import { useQuery } from "@tanstack/react-query";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/DataTable";
import { api } from "@/lib/api/client";
import type { Rotation } from "@/lib/schemas";

type Group = Rotation["industries"][number];
const PILL: Record<Group["phase"], string> = { Leading: "bg-emerald-200 text-emerald-900", Weakening: "bg-amber-100 text-amber-900", Improving: "bg-sky-100 text-sky-900", Lagging: "bg-red-200 text-red-900" };
const MEANING: Record<Group["phase"], string> = {
  Leading: "Ahead of the market over 6 months and over the last 3",
  Weakening: "Ahead over 6 months but behind over the last 3",
  Improving: "Behind over 6 months but ahead over the last 3",
  Lagging: "Behind the market over 6 months and over the last 3",
};

/** Background for a figure in points against the market: green when ahead, red when behind, deeper the bigger it is. */
export const shade = (v: number | null): string =>
  v === null ? "" : v >= 15 ? "bg-emerald-300" : v >= 5 ? "bg-emerald-200" : v > 0 ? "bg-emerald-100" : v <= -15 ? "bg-red-300" : v <= -5 ? "bg-red-200" : v < 0 ? "bg-red-100" : "";
const pts = (v: number | null, d = 1) => (v === null ? "–" : `${v > 0 ? "+" : ""}${v.toFixed(d)}`);
const move = (g: Group) => (g.rank_before === null ? "–" : g.rank_before === g.rank ? "same" : g.rank_before > g.rank ? `up ${g.rank_before - g.rank}` : `down ${g.rank - g.rank_before}`);

/** Which industries are ahead of the market and which lag, over five years: today's relative strength, the phase, and the history by year and by quarter. */
export function RotationView() {
  const q = useQuery({ queryKey: ["market", "rotation"], queryFn: api.marketRotation, staleTime: 30 * 60_000 });
  if (q.isError) return <div className="p-3"><Alert tone="error" title="Could not load the rotation">Try again in a moment.</Alert></div>;
  if (q.isLoading || !q.data) return <div role="status" aria-label="Loading the rotation" className="p-3"><Skeleton className="h-40 w-full" /></div>;
  const d = q.data;
  if (d.industries.length === 0) return <div className="p-3"><Alert tone="info" title="No rotation yet">There are too few daily bars or no industry list to compare industries.</Alert></div>;
  const years = d.industries[0]?.years ?? [];
  const quarters = d.industries[0]?.quarters ?? [];
  return (
    <div className="overflow-x-auto">
      <p className="px-3 pt-2 text-sm" data-testid="rotation-summary">{d.summary}</p>
      <p className="px-3 pb-1 text-xs text-ink-soft">
        Every figure is points ahead (green) or behind (red) of the market: the median return of the industry&apos;s liquid stocks minus the median of all stocks in the list, as of {d.as_of}. This is not the same as the other tabs, which rank by score and 1-month move.
      </p>
      <table className="w-full min-w-[980px] text-left text-sm">
        <caption className="sr-only">Industry rotation against the market, strongest over 6 months first</caption>
        <thead className="border-b border-line text-xs text-ink-soft">
          <tr>
            <th scope="col" className="px-3 py-2">Industry</th>
            <th scope="col" className="px-2">Phase</th>
            <th scope="col" className="px-2 text-right" title="Points against the market over 21 sessions">1 month</th>
            <th scope="col" className="px-2 text-right" title="63 sessions">3 months</th>
            <th scope="col" className="px-2 text-right" title="126 sessions: the strength used for the phase and the order">6 months</th>
            <th scope="col" className="px-2 text-right" title="252 sessions">12 months</th>
            <th scope="col" className="px-2 text-right" title="Share of its stocks above their 200-day average">Above 200-day</th>
            <th scope="col" className="px-2 text-right" title="Rank by 6-month strength now, and how it moved against 3 months ago">Rank</th>
            {years.map((y) => <th key={y.year} scope="col" className="px-1 text-right text-xs" title={y.partial ? "The year so far" : "Calendar year"}>{y.year}{y.partial ? "*" : ""}</th>)}
            <th scope="col" className="px-2 text-right" title="Full calendar years it beat the market">Years ahead</th>
          </tr>
        </thead>
        <tbody>
          {d.industries.map((g) => (
            <tr key={g.name} className="border-b border-line last:border-0">
              <th scope="row" className="px-3 py-1.5 font-medium">{g.name} <span className="text-xs font-normal text-ink-faint">({g.stocks})</span></th>
              <td className="px-2"><span title={MEANING[g.phase]} className={`whitespace-nowrap rounded px-1.5 py-0.5 text-xs font-medium ${PILL[g.phase]}`}>{g.phase}</span></td>
              {(["m1", "m3", "m6", "m12"] as const).map((k) => <td key={k} className={`px-2 text-right tabular-nums ${shade(g.rs[k])}`}>{pts(g.rs[k])}</td>)}
              <td className="px-2 text-right tabular-nums">{g.above_200 === null ? "–" : `${Math.round(g.above_200)}%`}</td>
              <td className="whitespace-nowrap px-2 text-right tabular-nums">{g.rank} <span className="text-xs text-ink-faint">{move(g)}</span></td>
              {g.years.map((y) => <td key={y.year} className={`px-1 text-right text-xs tabular-nums ${shade(y.excess)}`}>{pts(y.excess, 0)}</td>)}
              <td className="px-2 text-right tabular-nums">{g.ahead_years} of {g.counted_years}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3 className="px-3 pt-4 text-xs font-semibold text-ink-soft">Quarter by quarter (oldest on the left, the quarter still running on the right)</h3>
      <table className="mt-1 w-full min-w-[980px] text-left text-xs">
        <caption className="sr-only">Quarterly points against the market</caption>
        <thead className="text-ink-faint"><tr><th scope="col" className="px-3 py-1 font-normal">Industry</th>{quarters.map((x) => <th key={x.quarter} scope="col" className="px-0.5 text-center font-normal" title={x.quarter}>{x.quarter.slice(2, 4)}{x.quarter.slice(4)}</th>)}</tr></thead>
        <tbody>
          {d.industries.map((g) => (
            <tr key={g.name}>
              <th scope="row" className="whitespace-nowrap px-3 py-0.5 font-normal">{g.name}</th>
              {g.quarters.map((x) => <td key={x.quarter} title={`${g.name} ${x.quarter}: ${pts(x.excess)} points against the market${x.partial ? " (so far)" : ""}`} className={`h-5 min-w-5 border border-white text-center tabular-nums ${shade(x.excess)}`}>{x.excess === null ? "" : Math.round(Math.abs(x.excess)) >= 10 ? Math.round(x.excess) : ""}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
      {d.skipped.length > 0 ? <p className="px-3 pt-2 text-xs text-ink-faint">Left out, too few liquid stocks (under 5): {d.skipped.map((s) => `${s.name} (${s.stocks})`).join(", ")}.</p> : null}
      <p className="px-3 py-2 text-xs text-ink-faint">* the year or quarter still running. A stock counts when its 20-day median traded value was at least Rs 5 crore at the start of the period. Industries are today&apos;s Nifty 500 industry list applied to the past, so stocks that have left the index are missing and the history flatters every industry a little. It describes what happened; our own test of rotating into the leading industries did not pass its rule.</p>
    </div>
  );
}
