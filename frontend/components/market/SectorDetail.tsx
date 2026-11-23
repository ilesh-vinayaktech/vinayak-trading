"use client";

import { useQuery } from "@tanstack/react-query";
import { MEANING, PILL, shade } from "@/components/market/RotationView";
import { COLUMNS, overall, toRows, tone, type Col } from "@/components/market/industryFundamentals";
import { COLUMN_LABEL, sectorSentence } from "@/components/market/sectorSentence";
import { Panel } from "@/components/ui/Layout";
import { api } from "@/lib/api/client";

const pts = (v: number | null, d = 1) => (v === null ? "–" : `${v > 0 ? "+" : ""}${v.toFixed(d)}`);
const TONE_CLASS = { good: "bg-emerald-100 text-emerald-900", bad: "bg-red-100 text-red-900", neutral: "bg-slate-50 text-ink" } as const;
export const PILL_OVERALL = { "Mostly green": "bg-emerald-200 text-emerald-900", Mixed: "bg-slate-100 text-ink-soft", "Mostly red": "bg-red-200 text-red-900" } as const;

/**
 * How one sector index is doing, on its own page: where it stands against the market (phase, 1 to 12 months, rank, five years of history) and how its stocks compare with the other sectors
 * (breadth, fundamentals and flows). The same figures and colours as the Sectors panel on the Overview. Nothing is shown for an index that is not one of the sectors (Nifty 50, Sensex, ...).
 */
export function SectorDetail({ symbol }: { symbol: string }) {
  const rot = useQuery({ queryKey: ["market", "rotation", "index"], queryFn: () => api.marketRotation("index"), staleTime: 30 * 60_000, retry: false });
  const inside = useQuery({ queryKey: ["market", "industries", "index"], queryFn: () => api.marketIndustries("index"), refetchInterval: 10 * 60_000, retry: false });
  const g = rot.data?.industries.find((x) => x.symbol === symbol);
  const own = inside.data?.industries.find((x) => x.symbol === symbol);
  if (!g) return null;
  const rows = inside.data ? toRows(inside.data.industries) : [];
  const row = own ? rows[inside.data!.industries.indexOf(own)] : undefined;
  const tones = row ? (Object.fromEntries(COLUMNS.map((c) => [c, tone(row, c, rows)])) as Record<Col, ReturnType<typeof tone>>) : null;
  const ov = row ? overall(row, rows) : null;
  const value = (c: Col): string => {
    if (!own) return "–";
    const f = own.fundamentals;
    const m = { pe: f.pe, roe: f.roe, profit: f.profit_growth_ttm, revenue: f.revenue_growth_ttm, delivery: f.delivery_vs_avg, fii: f.fii_change, dii: f.dii_change }[c as Exclude<Col, "buys">];
    if (c === "buys") return `${f.insider_buying.stocks} of ${own.stocks}`;
    if (m.median === null) return "–";
    return c === "pe" ? m.median.toFixed(1) : c === "roe" ? `${m.median.toFixed(1)}%` : c === "profit" || c === "revenue" ? `${pts(m.median, 0)}%` : c === "delivery" ? `${m.median.toFixed(2)}×` : pts(m.median, 2);
  };
  return (
    <Panel title="How this sector is doing">
      <p className="px-3 pt-2 text-sm" data-testid="sector-sentence">{sectorSentence(g, rot.data?.industries.length ?? 0, tones, ov?.label ?? null)}</p>
      <div className="flex flex-wrap items-center gap-x-5 gap-y-2 px-3 pt-3 text-sm">
        <span title={MEANING[g.phase]} className={`rounded px-2 py-0.5 text-xs font-semibold ${PILL[g.phase]}`}>{g.phase}</span>
        {(["m1", "m3", "m6", "m12"] as const).map((k) => (
          <span key={k} className="flex items-center gap-1.5"><span className="text-xs text-ink-faint">{{ m1: "1 month", m3: "3 months", m6: "6 months", m12: "12 months" }[k]}</span><span className={`rounded px-1.5 tabular-nums ${shade(g.rs[k])}`}>{pts(g.rs[k])}</span></span>
        ))}
        <span className="text-xs text-ink-faint">points against the median sector stock</span>
        {own ? <span className="text-xs text-ink-soft">{own.above_200 === null ? "–" : `${Math.round(own.above_200)}%`} of its stocks above their 200-day average</span> : null}
      </div>
      <div className="px-3 pt-3">
        <h3 className="mb-1 text-xs font-semibold text-ink-soft">Against the market, by year and by quarter (points)</h3>
        <div className="flex flex-wrap items-center gap-1" aria-label="Years">
          {g.years.map((y) => <span key={y.year} title={`${y.year}${y.partial ? " so far" : ""}: ${pts(y.excess)} points`} className={`rounded px-2 py-0.5 text-xs tabular-nums ${shade(y.excess)}`}>{y.year}{y.partial ? "*" : ""} {pts(y.excess, 0)}</span>)}
        </div>
        <div className="mt-1 flex flex-wrap gap-0.5" aria-label="Quarters">
          {g.quarters.map((x) => <span key={x.quarter} title={`${x.quarter}${x.partial ? " so far" : ""}: ${pts(x.excess)} points`} className={`h-4 w-4 rounded-sm ${shade(x.excess) || "bg-slate-100"}`} />)}
        </div>
      </div>
      {tones && ov ? (
        <div className="px-3 pt-3">
          <h3 className="mb-1 text-xs font-semibold text-ink-soft">Inside: its stocks against the other sectors <span className={`ml-1 rounded px-1.5 py-0.5 font-medium ${PILL_OVERALL[ov.label]}`}>{ov.label} ({ov.score > 0 ? "+" : ""}{ov.score})</span></h3>
          <div className="grid gap-2 sm:grid-cols-4">
            {COLUMNS.map((c) => (
              <div key={c} className={`rounded px-2 py-1 ${TONE_CLASS[tones[c]]}`}>
                <div className="text-xs opacity-80">{COLUMN_LABEL[c]}</div>
                <div className="tabular-nums font-medium">{value(c)}</div>
              </div>
            ))}
          </div>
        </div>
      ) : null}
      <p className="px-3 py-3 text-xs text-ink-faint">Median stock of the sector minus the median stock held by any sector index; * the year or quarter still running; quarters run oldest to newest. Green is the better third of sectors for that figure, red the worse third (cheaper P/E counts as better). This describes what happened and does not predict what comes next. Sectors overlap, so a stock appears in every sector it belongs to.</p>
    </Panel>
  );
}
