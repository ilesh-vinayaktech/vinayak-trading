"use client";

import { useQuery } from "@tanstack/react-query";
import { LineSeries, LineStyle, createSeriesMarkers, type ISeriesApi, type Time } from "lightweight-charts";
import { useEffect, type MutableRefObject } from "react";
import { api } from "@/lib/api/client";
import type { ChartHandles } from "./DrawingTools";

const LIVE = new Set(["waiting", "breakout"]);
const STATE_TEXT: Record<string, string> = { waiting: "buy-stop resting", breakout: "broke out", done: "broke out earlier", stopped: "stopped out", failed: "failed before the break", expired: "no break in 10 days" };

/** Draws every chart pattern found on the stock's daily candles: a green line at the buy-above price (top of the range), a red dashed line at the stop (low of the range), both from where the pattern began to 10 sessions after it was recognised, and a label on the bar it was recognised.
 * Patterns that are still live are bold; old ones (broke out, stopped, expired) are faint. Daily candles only. Takes everything off again when switched off or changed. */
export function useBasePatterns(handles: MutableRefObject<ChartHandles | null>, ready: number, on: boolean, symbol: string, adjust: string, firstDay: string | undefined) {
  const q = useQuery({ queryKey: ["market", "base-patterns", symbol, adjust, firstDay], queryFn: () => api.marketBasePatterns(symbol, firstDay ?? "", adjust), enabled: on && !!firstDay, retry: false, staleTime: 5 * 60_000 });
  useEffect(() => {
    const h = handles.current;
    const found = q.data?.patterns ?? [];
    if (!h || !on || found.length === 0) return;
    const extra: ISeriesApi<"Line">[] = [];
    const line = (from: string, to: string, price: number, color: string, dashed: boolean, title: string) => {
      const s = h.chart.addSeries(LineSeries, { color, lineWidth: 2, lineStyle: dashed ? LineStyle.Dashed : LineStyle.Solid, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false, title, autoscaleInfoProvider: () => null });
      s.setData([{ time: from as Time, value: price }, { time: to as Time, value: price }]);
      extra.push(s);
    };
    for (const p of found) {
      const live = LIVE.has(p.state);
      line(p.start, p.end, p.trigger, live ? "#16a34a" : "#16a34a55", false, live ? `${p.label}: buy above` : "");
      line(p.start, p.end, p.stop, live ? "#dc2626" : "#dc262655", true, live ? `${p.label}: stop` : "");
    }
    const layer = createSeriesMarkers(h.series, found.map((p) => ({ time: p.signal as Time, position: "aboveBar" as const, shape: "circle" as const, color: LIVE.has(p.state) ? "#16a34a" : "#94a3b8", text: `${p.label} (${STATE_TEXT[p.state] ?? p.state})` })));
    return () => {
      // eslint-disable-next-line react-hooks/exhaustive-deps -- read at cleanup on purpose: is this still the chart the lines were drawn on?
      if (handles.current?.chart !== h.chart) return; // the chart was replaced: its lines went with it
      for (const s of extra) h.chart.removeSeries(s);
      layer.detach();
    };
  }, [handles, ready, on, q.data]);
  return { loading: on && q.isLoading, failed: on && q.isError, count: q.data?.patterns.length ?? 0, live: q.data?.patterns.filter((p) => LIVE.has(p.state)).length ?? 0 };
}

const Glyph = () => (
  <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M3 18c3 0 4-9 8-9s4 9 10 9" />
    <path d="M7 6h14" />
    <path d="M7 21h14" strokeDasharray="2 2" />
  </svg>
);

/** The rail button that draws the base patterns (cup with handle, bull flag, double bottom, triangles, tight base, pullback to the 21/50 EMA) with their buy-above and stop prices. Daily candles only. */
export function BasePatternsButton({ on, onToggle, daily, loading, failed, count, live }: { on: boolean; onToggle: () => void; daily: boolean; loading: boolean; failed: boolean; count: number; live: number }) {
  const note = !daily ? "Chart patterns: shown on daily candles only" : failed ? "The chart patterns could not be loaded" : loading ? "Looking for chart patterns…" : on ? `Chart patterns: ${count} found, ${live} live now. Green = buy above, red dashed = stop. Past tests found no edge over the market after costs: shapes to look at, not signals` : "Chart patterns: draw cups with handles, bull flags, double bottoms, triangles, tight bases and pullbacks to the 21/50 EMA, each with its buy-above and stop price";
  return (
    <button type="button" title={note} aria-label="Chart patterns" aria-pressed={on} disabled={!daily} onClick={onToggle} className={`relative flex h-9 w-9 items-center justify-center rounded-md transition-colors disabled:opacity-40 ${on ? "bg-blue-50 text-blue-700" : "text-slate-600 hover:bg-slate-100"}`}>
      <Glyph />
    </button>
  );
}
