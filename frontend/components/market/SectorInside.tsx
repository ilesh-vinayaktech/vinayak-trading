"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Pct } from "@/components/market/LivePrice";
import { Alert } from "@/components/ui/Alert";
import { Skeleton } from "@/components/ui/DataTable";
import { api } from "@/lib/api/client";
import type { Industries } from "@/lib/schemas";
import { RotationView } from "@/components/market/RotationView";
import { overall, summarise, toRows, tone, type Col, type Row } from "@/components/market/industryFundamentals";

const pct = (v: number | null) => (v === null ? "–" : `${Math.round(v)}%`);
/** A share of stocks as a background that deepens with how many are on the right side (green above 60%, red below 40%). */
const shade = (v: number | null) => (v === null ? "" : v >= 75 ? "bg-emerald-200" : v >= 60 ? "bg-emerald-100" : v <= 25 ? "bg-red-200" : v <= 40 ? "bg-red-100" : "");

type Group = Industries["industries"][number];
const med = (m: { median: number | null; n: number }, d = 1, unit = "") => (m.median === null ? "–" : `${m.median.toFixed(d)}${unit}`);
const signed = (m: { median: number | null; n: number }, d = 1, unit = "") => (m.median === null ? "–" : `${m.median > 0 ? "+" : ""}${m.median.toFixed(d)}${unit}`);

/** The money-and-business view of each group: value, quality, growth, delivery and who is buying. Medians over the stocks that have the figure; a dash where fewer than 5 do. */
export function Fundamentals({ groups }: { groups: Group[] }) {
  const rows = toRows(groups);
  const cell = (r: Row, c: Col) => (tone(r, c, rows) === "good" ? "bg-emerald-100 text-emerald-900" : tone(r, c, rows) === "bad" ? "bg-red-100 text-red-900" : "");
  const PILL = { "Mostly green": "bg-emerald-200 text-emerald-900", Mixed: "bg-slate-100 text-ink-soft", "Mostly red": "bg-red-200 text-red-900" } as const;
  return (
    <div className="overflow-x-auto">
      <p className="px-3 pt-2 text-sm" data-testid="industry-summary">{summarise(rows)}</p>
      <p className="px-3 pb-1 text-xs text-ink-soft"><span className="rounded bg-emerald-100 px-1.5 py-0.5 text-emerald-900">Green</span> is in the better third of sectors for that column, <span className="rounded bg-red-100 px-1.5 py-0.5 text-red-900">red</span> the worse third (for P/E lower is better). Overall counts greens minus reds.</p>
      <table className="w-full min-w-[900px] text-left text-sm">
        <caption className="sr-only">Sector fundamentals and flows, best average score first</caption>
        <thead className="border-b border-line text-xs text-ink-soft">
          <tr>
            <th scope="col" className="px-3 py-2">Sector</th>
            <th scope="col" className="px-2 text-right" title="Median price to earnings. Lower is cheaper.">P/E</th>
            <th scope="col" className="px-2 text-right" title="Median return on equity">ROE</th>
            <th scope="col" className="px-2 text-right" title="Median profit growth, trailing twelve months">Profit growth</th>
            <th scope="col" className="px-2 text-right" title="Median revenue growth, trailing twelve months">Revenue growth</th>
            <th scope="col" className="px-2 text-right" title="Today's delivery share against the stock's own norm: above 1 means more of the volume is being kept, not traded away">Delivery vs norm</th>
            <th scope="col" className="px-2 text-right" title="Median change in the foreign institutions' holding, last quarter, in points">FII change</th>
            <th scope="col" className="px-2 text-right" title="Median change in the domestic institutions' holding, last quarter, in points">DII change</th>
            <th scope="col" className="px-2 text-right" title="Stocks where insiders bought in the last 90 days">Insider buying</th>
            <th scope="col" className="px-2">Overall</th>
          </tr>
        </thead>
        <tbody>
          {groups.map((g, i) => {
            const r = rows[i] as Row, o = overall(r, rows);
            return (
              <tr key={g.name} className="border-b border-line last:border-0">
                <th scope="row" className="px-3 py-1.5 font-medium"><GroupLink g={g} /></th>
                <td className={`px-2 text-right tabular-nums ${cell(r, "pe")}`}>{med(g.fundamentals.pe, 1)}</td>
                <td className={`px-2 text-right tabular-nums ${cell(r, "roe")}`}>{med(g.fundamentals.roe, 1, "%")}</td>
                <td className={`px-2 text-right tabular-nums ${cell(r, "profit")}`}>{signed(g.fundamentals.profit_growth_ttm, 0, "%")}</td>
                <td className={`px-2 text-right tabular-nums ${cell(r, "revenue")}`}>{signed(g.fundamentals.revenue_growth_ttm, 0, "%")}</td>
                <td className={`px-2 text-right tabular-nums ${cell(r, "delivery")}`}>{med(g.fundamentals.delivery_vs_avg, 2, "×")}</td>
                <td className={`px-2 text-right tabular-nums ${cell(r, "fii")}`}>{signed(g.fundamentals.fii_change, 2)}</td>
                <td className={`px-2 text-right tabular-nums ${cell(r, "dii")}`}>{signed(g.fundamentals.dii_change, 2)}</td>
                <td className={`px-2 text-right tabular-nums ${cell(r, "buys")}`} title={`${g.fundamentals.insider_buying.buys} buys`}>{g.fundamentals.insider_buying.stocks} of {g.stocks}</td>
                <td className="px-2"><span className={`whitespace-nowrap rounded px-1.5 py-0.5 text-xs font-medium ${PILL[o.label]}`}>{o.label} ({o.score > 0 ? "+" : ""}{o.score})</span></td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="px-3 py-2 text-xs text-ink-faint">Medians over the stocks that have the figure; a dash means fewer than 5 do. Colours compare sectors with each other today, they do not say a sector will rise: our own tests found no edge in ranking stocks on fundamentals, so read them as context for a decision, not as a signal.</p>
    </div>
  );
}

/** The sector's name, opening its page (chart, stocks and this analysis) when it stands for an index; NSE industry groups open their stock list. */
function GroupLink({ g }: { g: { name: string; symbol: string | null } }) {
  const href = g.symbol ? `/market/index?symbol=${encodeURIComponent(g.symbol)}` : `/market/index?industry=${encodeURIComponent(g.name)}`;
  return <Link href={href} className="text-brand hover:underline" title="Its stocks and the analysis of the sector">{g.name}</Link>;
}

function Breadth({ groups }: { groups: Group[] }) {
  const d = { industries: groups };
  return (
      <div className="overflow-x-auto">
        <table className="w-full min-w-[720px] text-left text-sm">
          <caption className="sr-only">Breadth inside each sector, best average score first</caption>
          <thead className="border-b border-line text-xs text-ink-soft">
            <tr>
              <th scope="col" className="px-3 py-2">Sector</th>
              <th scope="col" className="px-2 text-right">Stocks</th>
              <th scope="col" className="px-2 text-right" title="Average change today of its stocks, from live prices">Today</th>
              <th scope="col" className="px-2 text-right" title="Above their 50-day average">Above 50-day</th>
              <th scope="col" className="px-2 text-right" title="Above their 200-day average">Above 200-day</th>
              <th scope="col" className="px-2 text-right" title="Share of its stocks up on the day, from live prices. Marked prev when live prices are not available and the previous session is shown instead.">Up today</th>
              <th scope="col" className="px-2 text-right" title="Median change over a month">1 month</th>
              <th scope="col" className="px-2 text-right" title="Average swing score of its scored stocks">Avg score</th>
              <th scope="col" className="px-2">Best scored</th>
            </tr>
          </thead>
          <tbody>
            {d.industries.map((g) => (
              <tr key={g.name} className="border-b border-line last:border-0">
                <th scope="row" className="px-3 py-1.5 font-medium"><GroupLink g={g} /></th>
                <td className="px-2 text-right tabular-nums">{g.stocks}</td>
                <td className="whitespace-nowrap px-2 text-right tabular-nums" title={g.live_change === null ? "No live prices yet" : `${g.live_up} up, ${g.live_down} down`}><Pct v={g.live_change} /></td>
                <td className={`px-2 text-right tabular-nums ${shade(g.above_50)}`}>{pct(g.above_50)}</td>
                <td className={`px-2 text-right tabular-nums ${shade(g.above_200)}`}>{pct(g.above_200)}</td>
                <td className={`px-2 text-right tabular-nums ${shade(g.up_today)}`}>{pct(g.up_today)}{g.up_today_basis === "last close" && g.up_today !== null ? <span className="ml-1 text-xs text-ink-faint" title="No live prices for this group yet: this is the previous session">prev</span> : null}</td>
                <td className="px-2 text-right tabular-nums">{g.median_1m === null ? "–" : `${g.median_1m > 0 ? "+" : ""}${g.median_1m.toFixed(1)}%`}</td>
                <td className="px-2 text-right tabular-nums">{g.avg_score === null ? "–" : Math.round(g.avg_score)}{g.scored > 0 && g.scored < g.stocks ? <span className="text-xs text-ink-faint"> ({g.scored})</span> : null}</td>
                <td className="px-2 text-xs text-ink-soft">{g.top.join(", ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
  );
}

/** What is inside each sector index: breadth, fundamentals and flows, and five years of history, for the stocks of every sector index the Sector panel lists. */
export function SectorInside({ view }: { view: "breadth" | "fundamentals" | "history" }) {
  const q = useQuery({ queryKey: ["market", "industries", "index"], queryFn: () => api.marketIndustries("index"), refetchInterval: 10 * 60_000, enabled: view !== "history" });
  if (view === "history") return <RotationView />;
  if (q.isError) return <Alert tone="error" title="Could not load the sectors">Try again in a moment.</Alert>;
  if (q.isLoading || !q.data) return <div role="status" aria-label="Loading the sectors"><Skeleton className="h-40 w-full" /></div>;
  const d = q.data;
  if (d.industries.length === 0) return <Alert tone="info" title="No sector breadth yet">The constituent lists or the stock table have not loaded.</Alert>;
  return (
    <>
      <p className="px-3 pt-2 text-xs text-ink-soft">The stocks of each sector index, as of {d.as_of}. A strong sector index with a weak share of stocks above their averages is one or two big names carrying it. Sectors overlap (Bank holds PSU bank and Private bank), so the stocks are counted in each sector they belong to.</p>
      {view === "fundamentals" ? <Fundamentals groups={d.industries} /> : <Breadth groups={d.industries} />}
    </>
  );
}
