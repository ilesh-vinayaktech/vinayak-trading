"use client";

import { useQuery } from "@tanstack/react-query";
import { LineSeries, LineStyle, createSeriesMarkers, type ISeriesApi, type Time } from "lightweight-charts";
import { useEffect, type MutableRefObject } from "react";
import { api } from "@/lib/api/client";
import type { BasePatterns } from "@/lib/schemas";
import type { ChartHandles } from "./DrawingTools";

export type PatternKind = BasePatterns["patterns"][number]["kind"];
/** The patterns the layer list offers, with the colour of each one's shape. */
export const PATTERN_KINDS: { kind: PatternKind; label: string; color: string; hint: string; bear?: boolean }[] = [
  { kind: "cup", label: "Cup with handle", color: "#2563eb", hint: "A rounded dip and recovery, then a small pullback (the handle). Buy above the right rim." },
  { kind: "flag", label: "Bull flag", color: "#7c3aed", hint: "A sharp rise (the pole) then a tight, slightly falling channel. Buy above the flag." },
  { kind: "double_bottom", label: "Double bottom", color: "#0891b2", hint: "Two lows at about the same price with a rally between. Buy above the neckline." },
  { kind: "asc_triangle", label: "Ascending triangle", color: "#ea580c", hint: "A flat top with rising lows. Buy above the top." },
  { kind: "sym_triangle", label: "Symmetrical triangle", color: "#db2777", hint: "Lower highs and higher lows squeezing together. Buy above the upper line." },
  { kind: "tight", label: "Tight base", color: "#0d9488", hint: "Each pullback shallower than the last, volume drying up. Buy above the last tight range." },
  { kind: "pullback", label: "Pullback to 21/50 EMA", color: "#64748b", hint: "A dip to the 21 or 50-day average on lighter volume in an uptrend. Buy above the signal bar." },
  { kind: "inv_cup", label: "Inverted cup with handle", color: "#b91c1c", bear: true, hint: "A rounded top and a small bounce. Breaks down below the right rim's low side." },
  { kind: "bear_flag", label: "Bear flag", color: "#c2410c", bear: true, hint: "A sharp fall then a tight, slightly rising channel. Breaks down below the flag." },
  { kind: "double_top", label: "Double top", color: "#be123c", bear: true, hint: "Two highs at about the same price with a dip between. Breaks down below the neckline." },
  { kind: "desc_triangle", label: "Descending triangle", color: "#9a3412", bear: true, hint: "A flat bottom with falling highs. Breaks down below the bottom." },
  { kind: "sym_triangle_dn", label: "Symmetrical triangle (down)", color: "#a21caf", bear: true, hint: "Lower highs and higher lows squeezing together, in a downtrend. Breaks down below the lower line." },
];
export const ALL_PATTERN_KINDS: ReadonlySet<PatternKind> = new Set(PATTERN_KINDS.map((k) => k.kind));
const COLOR = Object.fromEntries(PATTERN_KINDS.map((k) => [k.kind, k.color])) as Record<PatternKind, string>;
const LIVE = new Set(["waiting", "breakout"]);
const STATE_TEXT: Record<string, string> = { waiting: "waiting for the break", breakout: "broke out", done: "broke out earlier", stopped: "stopped out", failed: "failed before the break", expired: "no break in 10 days" };

/** Draws every chart pattern found on the stock's daily candles: the pattern's own shape in blue (cup and handle, flag and its pole, the W of a double bottom, triangle lines, the tight base's shrinking swings), a green line at the buy-above price (top of the range), a red dashed line at the stop (low of the range), both from where the pattern began to 10 sessions after it was recognised, and a label on the bar it was recognised.
 * Patterns that are still live are bold; old ones (broke out, stopped, expired) are faint. Daily candles only. Takes everything off again when switched off or changed. */
export function useBasePatterns(handles: MutableRefObject<ChartHandles | null>, ready: number, on: boolean, symbol: string, adjust: string, firstDay: string | undefined, kinds: ReadonlySet<PatternKind>) {
  const q = useQuery({ queryKey: ["market", "base-patterns", symbol, adjust, firstDay], queryFn: () => api.marketBasePatterns(symbol, firstDay ?? "", adjust), enabled: on && !!firstDay, retry: false, staleTime: 5 * 60_000 });
  useEffect(() => {
    const h = handles.current;
    const found = (q.data?.patterns ?? []).filter((p) => kinds.has(p.kind));
    if (!h || !on || found.length === 0) return;
    const extra: ISeriesApi<"Line">[] = [];
    const line = (from: string, to: string, price: number, color: string, dashed: boolean, title: string) => {
      const s = h.chart.addSeries(LineSeries, { color, lineWidth: 2, lineStyle: dashed ? LineStyle.Dashed : LineStyle.Solid, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false, title, autoscaleInfoProvider: () => null });
      s.setData([{ time: from as Time, value: price }, { time: to as Time, value: price }]);
      extra.push(s);
    };
    // the pattern's own shape (cup curve, flag channel, triangle lines, W, zigzag): points in time order, one per day
    const shape = (pts: { day: string; price: number }[], color: string) => {
      const seen = new Set<string>();
      const data = [...pts].sort((a, b) => (a.day < b.day ? -1 : a.day > b.day ? 1 : 0)).filter((d) => !seen.has(d.day) && seen.add(d.day)).map((d) => ({ time: d.day as Time, value: d.price }));
      if (data.length < 2) return;
      const s = h.chart.addSeries(LineSeries, { color, lineWidth: 2, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false, autoscaleInfoProvider: () => null });
      s.setData(data);
      extra.push(s);
    };
    for (const p of found) {
      const live = LIVE.has(p.state);
      for (const ln of p.lines) shape(ln, live ? COLOR[p.kind] : `${COLOR[p.kind]}55`);
      line(p.start, p.end, p.trigger, live ? (p.bearish ? "#dc2626" : "#16a34a") : (p.bearish ? "#dc262655" : "#16a34a55"), false, live ? `${p.label}: ${p.bearish ? "breaks below" : "buy above"}` : "");
      line(p.start, p.end, p.stop, live ? "#64748b" : "#64748b55", true, live ? `${p.label}: ${p.bearish ? "invalid above" : "stop"}` : "");
    }
    // a small circle on the day the pattern was recognised, and an arrow on the day it broke out (up, green, below the bar) or broke down (down, red, above the bar), drawn like the BUY and SELL signals
    const marks = found.flatMap((p) => {
      const live = LIVE.has(p.state);
      const out: { time: Time; position: "aboveBar" | "belowBar"; shape: "circle" | "arrowUp" | "arrowDown"; color: string; text: string }[] = [
        { time: p.signal as Time, position: p.bearish ? "belowBar" : "aboveBar", shape: "circle", color: live ? COLOR[p.kind] : "#94a3b8", text: `${p.label}${STATE_TEXT[p.state] ? ` (${STATE_TEXT[p.state]})` : ""}` },
      ];
      if (p.filled) out.push({ time: p.filled as Time, position: p.bearish ? "aboveBar" : "belowBar", shape: p.bearish ? "arrowDown" : "arrowUp", color: p.bearish ? "#f23645" : "#089981", text: `${p.label} ${p.bearish ? "breakdown" : "breakout"}` });
      return out;
    }).sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
    const layer = createSeriesMarkers(h.series, marks);
    return () => {
      // eslint-disable-next-line react-hooks/exhaustive-deps -- read at cleanup on purpose: is this still the chart the lines were drawn on?
      if (handles.current?.chart !== h.chart) return; // the chart was replaced: its lines went with it
      for (const s of extra) h.chart.removeSeries(s);
      layer.detach();
    };
  }, [handles, ready, on, q.data, kinds]);
  const counts = Object.fromEntries(PATTERN_KINDS.map((k) => [k.kind, { n: 0, live: 0 }])) as Record<PatternKind, { n: number; live: number }>;
  for (const p of q.data?.patterns ?? []) { counts[p.kind].n += 1; if (LIVE.has(p.state)) counts[p.kind].live += 1; }
  return { loading: on && q.isLoading, failed: on && q.isError, counts };
}

const Glyph = () => (
  <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M3 18c3 0 4-9 8-9s4 9 10 9" />
    <path d="M7 6h14" />
    <path d="M7 21h14" strokeDasharray="2 2" />
  </svg>
);

/** The rail button that draws the chart patterns, and beside it a list of them with a checkbox and a count for each (the number found on this chart, and how many are live now). Daily candles only. */
export function BasePatternsButton({ on, onToggle, daily, loading, failed, counts, kinds, onKinds, open, onOpen }: { on: boolean; onToggle: () => void; daily: boolean; loading: boolean; failed: boolean; counts: Record<PatternKind, { n: number; live: number }>; kinds: ReadonlySet<PatternKind>; onKinds: (k: Set<PatternKind>) => void; open: boolean; onOpen: (v: boolean) => void }) {
  const flip = (k: PatternKind) => {
    const next = new Set(kinds);
    if (next.has(k)) next.delete(k);
    else next.add(k);
    onKinds(next);
  };
  const note = !daily ? "Chart patterns: shown on daily candles only" : failed ? "The chart patterns could not be loaded" : loading ? "Looking for chart patterns…" : "Chart patterns: draw bullish and bearish chart patterns (cups, flags, double bottoms and tops, triangles, tight bases, pullbacks to the 21/50 EMA) with their breakout arrows";
  return (
    <div className="relative">
      <button type="button" title={note} aria-label="Chart patterns" aria-pressed={on} disabled={!daily} onClick={onToggle} className={`relative flex h-9 w-9 items-center justify-center rounded-md transition-colors disabled:opacity-40 ${on ? "bg-blue-50 text-blue-700" : "text-slate-600 hover:bg-slate-100"}`}>
        <Glyph />
      </button>
      {on && open ? (
        <div role="group" aria-label="Chart pattern layers" className="absolute bottom-0 left-full z-30 ml-2 max-h-[min(24rem,60vh)] w-72 overflow-y-auto rounded-lg border border-line bg-white p-3 text-left shadow-lg">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-sm font-semibold">Chart patterns</span>
            <button type="button" aria-label="Close the pattern list" onClick={() => onOpen(false)} className="rounded px-1.5 text-slate-500 hover:bg-slate-100">×</button>
          </div>
          {[{ title: "Bullish: buy above", bear: false }, { title: "Bearish: breaks below", bear: true }].map((g) => (
            <div key={g.title} className="mb-2">
              <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">{g.title}</div>
              <ul className="space-y-1.5">
                {PATTERN_KINDS.filter((k) => !!k.bear === g.bear).map((k) => (
                  <li key={k.kind}>
                    <label className="flex cursor-pointer items-center gap-2 text-sm" title={k.hint}>
                      <input type="checkbox" checked={kinds.has(k.kind)} onChange={() => flip(k.kind)} />
                      <span aria-hidden="true" className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: k.color }} />
                      <span>{k.label} <span className="text-xs text-slate-500">({counts[k.kind].n}{counts[k.kind].live > 0 ? `, ${counts[k.kind].live} live` : ""})</span></span>
                    </label>
                  </li>
                ))}
              </ul>
            </div>
          ))}
          <p className="mt-2 text-xs text-slate-500">Shape in the pattern&apos;s colour. Bullish: green line = buy above. Bearish: red line = breaks below. Grey dashed = stop / invalid level. Arrows mark the breakout (green up) or breakdown (red down). Bold = live now, faint = past. The newest six of each kind are drawn. Past tests found no edge over the market after costs: shapes to look at, not signals.</p>
        </div>
      ) : null}
      {on && !open ? <button type="button" aria-label="Show the pattern list" title="Show the pattern list" onClick={() => onOpen(true)} className="absolute -right-1 top-1/2 flex h-5 w-3 -translate-y-1/2 items-center justify-center rounded-sm bg-white text-[10px] text-slate-500 shadow-sm ring-1 ring-line">›</button> : null}
    </div>
  );
}
