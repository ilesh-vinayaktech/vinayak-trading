"use client";

import { StrategyTester } from "@/components/strategies/StrategyTester";
import { BUILTIN_STRATEGIES, SAVED_BUILTIN_NAMES } from "@/lib/builtinStrategies";
import { useQuery } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import {
  ChartWorkspace,
  BASES,
  presetStart,
} from "@/components/charts/ChartWorkspace";
import { FundamentalsPanel } from "@/components/fundamentals/FundamentalsPanel";
import { SmartMoneyPanel } from "@/components/market/SmartMoneyPanel";
import { AiReviewCard } from "@/components/paper/AiReviewCard";
import { SignalsGlance } from "@/components/paper/SignalsGlance";
import { ManualBuyPanel } from "@/components/paper/ManualBuyPanel";
import { HeartButton } from "@/components/market/HeartButton";
import { PriceAlertPanel } from "@/components/market/PriceAlertPanel";
import { LevelsPanel } from "@/components/market/LevelsPanel";
import { RiskCardPanel } from "@/components/market/RiskCardPanel";
import { StockNotesPanel } from "@/components/market/StockNotesPanel";
import { ScorePanel } from "@/components/market/ScorePanel";
import { RiseEffectPanel } from "@/components/market/RiseEffectPanel";
import { PageHeader } from "@/components/layout/PageHeader";
import { MarketDepth } from "@/components/charts/MarketDepth";
import type { LiveView, Mark } from "@/components/charts/PriceChart";
import { useAuth } from "@/lib/auth";
import { Badge } from "@/components/status/Badge";
import { Card, Stat } from "@/components/status/LoadState";
import { DataTable } from "@/components/tables/DataTable";
import { api } from "@/lib/api/client";
import { shortHash } from "@/lib/formatting";
import type {
  Adjust,
  Instrument,
  InstrumentDetail,
  Timeframe,
} from "@/lib/schemas";
import { type Cadence, cadenceFits, intradayStart, isIntraday, latestDay } from "@/lib/timeframes";

const HOLD_ID = "hold:v1"; // the built-in hold signal, offered beside the saved strategies
const RANK_ID = "rank:v1"; // the built-in rank signal (frozen rule), offered the same way
const TRY_ID = "try:scratch"; // a definition typed on the chart (scratch run, nothing is stored)
const MOM_ID = "momdel:v1"; // the built-in momentum x delivery signal (frozen rule), offered the same way
const TILT_ID = "risetilt:v1"; // the built-in rise-odds basket (rule D, frozen), offered the same way
const BUILTIN_PREFIX = "builtin:"; // built-in rule strategies run with their default settings, no saved strategy needed

type Action = InstrumentDetail["actions"][number];

const ACTION_COLUMNS: ColumnDef<Action, unknown>[] = [
  { header: "Ex-date", accessorKey: "ex_date" },
  { header: "Kind", accessorKey: "kind" },
  {
    header: "Status",
    accessorKey: "status",
    cell: ({ getValue }) => {
      const s = String(getValue());
      return (
        <Badge tone={s === "ok" ? "good" : "warn"}>
          {s === "ok" ? "verified" : s}
        </Badge>
      );
    },
  },
  {
    header: "Amount / share ratio",
    cell: ({ row }) =>
      row.original.amount
        ? `₹${row.original.amount} per share`
        : row.original.num
          ? `${row.original.num}:${row.original.den} (shares after : before)`
          : "-",
  },
  {
    header: "Subject",
    accessorKey: "subject",
    cell: ({ getValue }) => (
      <span className="text-xs text-ink-soft">{String(getValue() ?? "")}</span>
    ),
  },
];

function Explorer() {
  const raw = useSearchParams().get("id"); // deep link, e.g. from the screener
  const linked = raw !== null && /^\d+$/.test(raw) ? Number(raw) : null;
  const { can } = useAuth();
  const [nearHigh, setNearHigh] = useState(90); // percent of its 1-year high a stock must be at or above (built-in strategies)
  const [cooldown, setCooldown] = useState(20); // sessions a sell signal blocks buying the stock again (built-in strategies)
  const [strategyId, setStrategyId] = useState(HOLD_ID); // the hold signal is drawn unless another strategy (or none) is chosen
  const [scratchText, setScratchText] = useState(""); // the JSON typed in the scratch panel
  const [scratch, setScratch] = useState<unknown>(null); // the parsed definition last run
  const [ranText, setRanText] = useState(""); // its text: typing in the editor does not re-run it, "Add to chart" does
  const [scratchError, setScratchError] = useState("");
  const [picked, setPicked] = useState<Instrument | null>(null);
  const adjust: Adjust = "none"; // the chart shows prices as traded; there is no basis control
  const [timeframe, setTimeframe] = useState<Timeframe>("1d");
  const [range, setRange] = useState<{
    id: number | null;
    start: string;
    end: string;
  }>({ id: null, start: "", end: "" });
  useEffect(() => {
    if (linked !== null) setPicked(null); // a new ?id= (header search) wins over the last in-page pick
  }, [linked]);
  const id = picked?.id ?? linked;

  const detail = useQuery({
    queryKey: ["instrument", id],
    queryFn: () => api.instrument(id as number),
    enabled: id !== null,
  });
  // each newly opened instrument starts on its last year of data
  useEffect(() => {
    const d = detail.data;
    if (d && d.id === id && range.id !== d.id && d.bars.last)
      setRange({
        id: d.id,
        start: presetStart(d.bars.last, d.bars.first, 12),
        end: d.bars.last,
      });
  }, [detail.data, id, range.id]);
  const ready = range.id === id && id !== null;
  // a chosen strategy runs on the open stock over the chart's own date range; its decisions are drawn on the chart
  const saved = useQuery({
    queryKey: ["strategies"],
    queryFn: api.strategies,
    enabled: can("strategy:own"),
  });
  const strategies = (saved.data?.strategies ?? []).filter((x) => !x.hidden && !SAVED_BUILTIN_NAMES.has(x.name)); // a hidden strategy stays saved but is not offered here; the saved copy of a built-in rule is offered as the built-in
  const ownDefinitions = new Set((saved.data?.strategies ?? []).flatMap((x) => (x.definition ? [x.definition.strategy_id] : []))); // a registered JSON strategy is offered through its saved strategy (so hiding works), not twice
  // the generated strategy definitions are offered too, as "def:ID:VERSION"; they are drawn over the chart's own range, to the latest bar
  const defs = useQuery({
    queryKey: ["intel", "definitions"],
    queryFn: api.intelDefinitions,
    enabled: can("strategy:own"),
  });
  // a strategy is offered on a candle at least as long as its own rebalance period: saved strategies decide daily; a definition decides daily, weekly or monthly
  const offered = [
    { id: HOLD_ID, name: "Hold signal (frozen rule)", cadence: "DAILY" as Cadence },
    { id: RANK_ID, name: "Rank signal (frozen rule)", cadence: "DAILY" as Cadence },
    { id: MOM_ID, name: "Momentum + delivery (frozen rule)", cadence: "DAILY" as Cadence },
    { id: TILT_ID, name: "Rise odds basket (frozen rule D: weekly, top 5% by rise odds)", cadence: "DAILY" as Cadence },
    ...BUILTIN_STRATEGIES.map((b) => ({ id: `${BUILTIN_PREFIX}${b.kind}`, name: b.label, cadence: "DAILY" as Cadence })),
    ...(scratch !== null ? [{ id: TRY_ID, name: "Scratch definition (not stored)", cadence: "DAILY" as Cadence }] : []),
    ...strategies.map((s) => ({ id: s.config_id, name: s.name, cadence: "DAILY" as Cadence })),
    ...(defs.data?.definitions ?? []).filter((d) => !d.hidden && !ownDefinitions.has(d.strategy_id)).map((d) => ({
      id: `def:${d.strategy_id}:${d.version}`,
      name: `Definition: ${d.strategy_id}`,
      cadence: d.rebalance as Cadence,
    })),
  ].filter((o) => cadenceFits(timeframe, o.cadence));
  const chosen = offered.some((o) => o.id === strategyId) ? strategyId : "";
  // The strategy is calculated for the period the chart showed when it was chosen (or when the stock, its settings or the typed definition changed). Zooming or panning does NOT re-run it: the refresh button does.
  const runKey = `${chosen}|${id}|${cooldown}|${nearHigh}|${chosen === TRY_ID ? ranText : ""}`;
  const [applied, setApplied] = useState<{ key: string; start: string; end: string } | null>(null);
  const calc = applied?.key === runKey ? applied : { key: runKey, start: range.start, end: range.end };
  useEffect(() => {
    if (ready && applied?.key !== runKey) setApplied({ key: runKey, start: range.start, end: range.end });
  }, [ready, applied, runKey, range.start, range.end]);
  const stale = ready && applied?.key === runKey && (applied.start !== range.start || applied.end !== range.end);
  const signals = useQuery({
    queryKey: ["signals", chosen, id, calc.start, calc.end, cooldown, nearHigh, chosen === TRY_ID ? ranText : null],
    queryFn: () => {
      if (chosen === TRY_ID)
        return api.tryDefinition({ definition: scratch, instrument_id: id as number, start: calc.start, end: calc.end });
      if (chosen.startsWith("def:")) {
        const [, sid = "", version = "1"] = chosen.split(":");
        return api.definitionSignals(sid, Number(version), {
          instrument_id: id as number,
          start: calc.start,
          end: calc.end,
        });
      }
      if (chosen.startsWith(BUILTIN_PREFIX)) {
        return api.builtinSignals(chosen.slice(BUILTIN_PREFIX.length), {
          instrument_id: id as number,
          start: calc.start,
          end: calc.end,
          cooldown,
          near_high: nearHigh,
        });
      }
      return api.strategySignals(chosen, {
        instrument_id: id as number,
        start: calc.start,
        end: calc.end,
        holding: false,
      });
    },
    enabled:
      chosen !== "" && chosen !== HOLD_ID && chosen !== RANK_ID && chosen !== MOM_ID && chosen !== TILT_ID && (chosen !== TRY_ID || scratch !== null) && ready && calc.start <= calc.end && !isIntraday(timeframe),
  });
  // the hold signal: its BUY and SELL days for the open stock (one request; the chart draws those inside its range)
  const hold = useQuery({
    queryKey: ["market", "hold-signal", detail.data?.symbol],
    queryFn: () => api.marketHoldSignal(detail.data?.symbol ?? ""),
    enabled: chosen === HOLD_ID && !!detail.data?.symbol && !isIntraday(timeframe),
    staleTime: 10 * 60_000,
    retry: false,
  });
  // the rank signal: the same, its BUY and SELL days for the open stock
  const rank = useQuery({
    queryKey: ["market", "rank-signal", detail.data?.symbol],
    queryFn: () => api.marketRankSignal(detail.data?.symbol ?? ""),
    enabled: chosen === RANK_ID && !!detail.data?.symbol && !isIntraday(timeframe),
    staleTime: 10 * 60_000,
    retry: false,
  });
  // the momentum x delivery signal: its BUY and SELL days for the open stock
  const mom = useQuery({
    queryKey: ["market", "momentum-signal", detail.data?.symbol],
    queryFn: () => api.marketMomentumSignal(detail.data?.symbol ?? ""),
    enabled: chosen === MOM_ID && !!detail.data?.symbol && !isIntraday(timeframe),
    staleTime: 10 * 60_000,
    retry: false,
  });
  // the rise-odds basket (rule D): its BUY and SELL days for the open stock
  const tilt = useQuery({
    queryKey: ["market", "rise-tilt", detail.data?.symbol],
    queryFn: () => api.marketRiseTilt(detail.data?.symbol ?? ""),
    enabled: chosen === TILT_ID && !!detail.data?.symbol && !isIntraday(timeframe),
    staleTime: 10 * 60_000,
    retry: false,
  });
  // the live price: polled every 2 s while the chart reaches the latest day, on every timeframe; the server builds the
  // candle still forming (today, this week, this month, or the current N-minute bar) and the chart moves it in place
  const lastDay = detail.data?.bars.last ?? "";
  const atLatest =
    lastDay !== "" &&
    range.end >= (isIntraday(timeframe) ? latestDay(lastDay) : lastDay);
  const liveQ = useQuery({
    queryKey: ["live", id, timeframe, adjust],
    queryFn: () => api.live(id as number, timeframe, adjust),
    enabled: ready && atLatest,
    refetchInterval: 2000,
    refetchIntervalInBackground: false, // a hidden tab does not poll
  });
  const liveView = useMemo<LiveView | null>(() => {
    const d = liveQ.data;
    return d?.candle
      ? {
          candle: d.candle,
          prevClose: d.quote?.prev_close ?? null,
          live: d.live,
        }
      : null;
  }, [liveQ.data]);
  const [, defId = "", defVersion = ""] = chosen.startsWith("def:") ? chosen.split(":") : [];
  const plain = defs.data?.definitions.find((d) => d.strategy_id === defId && String(d.version) === defVersion)?.plain;
  const marks = useMemo<Mark[]>(
    () =>
      chosen === HOLD_ID
        ? (hold.data?.marks ?? []).map((m) => ({
            day: m.day,
            action: m.action,
            label: m.action === "BUY" ? "H-BUY" : "H-SELL",
            reason: `Hold signal: rank ${Math.round(m.rank_pct)} of 100 on this day, so the frozen rule ${m.action === "BUY" ? "buys at the next open (rank 90 or more)" : "sells at the next open (rank 20 or less)"}. A lean from past prices, not advice.`,
          }))
        : chosen === MOM_ID
          ? (mom.data?.marks ?? []).map((m) => ({
              day: m.day,
              action: m.action,
              label: m.action === "BUY" ? "M-BUY" : "M-SELL",
              reason:
                m.action === "BUY"
                  ? `Momentum + delivery: month-end, rank ${m.rank_pct === null ? "-" : Math.round(m.rank_pct)} of 100 on 12-1 month momentum plus delivery %, a slot free among the rule's 20 and the close above its 100-session average, so the frozen rule buys at the next open. It beat the market in development but not on 2025-26. Not advice.`
                  : `Momentum + delivery: the first close under its 100-session average, so the frozen rule sells at the next open. Not advice.`,
            }))
        : chosen === TILT_ID
          ? (tilt.data?.marks ?? []).map((m) => ({
              day: m.day,
              action: m.action,
              label: m.action === "BUY" ? "T-BUY" : "T-SELL",
              reason:
                m.action === "BUY"
                  ? `Rise odds basket: first session of the week, rank ${m.rank_pct === null ? "-" : Math.round(m.rank_pct)} of 100 on rise odds (95 or more), so the frozen rule buys at the next open, equal weight with the rest of the basket. Development evidence only: not separable from the plain basket, and it loses at double the trading cost. Not advice.`
                  : `Rise odds basket: first session of the week, ${m.rank_pct === null ? "no rank (not scored)" : `rank ${Math.round(m.rank_pct)}, under 80`}, so the frozen rule sells at the next open. Not advice.`,
            }))
        : chosen === RANK_ID
          ? (rank.data?.marks ?? []).map((m) => ({
              day: m.day,
              action: m.action,
              label: m.action === "BUY" ? "R-BUY" : "R-SELL",
              reason:
                m.action === "BUY"
                  ? `Rank signal: rank ${m.rank_pct === null ? "-" : Math.round(m.rank_pct)} of 100 on this day and a slot free among the rule's 20, so the frozen rule buys at the next open. A lean from past prices, not advice.`
                  : `Rank signal: the second close in a row outside the top 25% (rank ${m.rank_pct === null ? "none, out of the liquid stocks" : Math.round(m.rank_pct)}), so the frozen rule sells at the next open. A lean from past prices, not advice.`,
            }))
          : (signals.data?.days ?? []).flatMap((d) =>
            d.action ? [{ day: d.day, action: d.action, reason: d.reason, plain, trade: d.trade }] : [],
          ),
    [signals.data, plain, chosen, hold.data, rank.data, mom.data, tilt.data],
  );
  const buys = marks.filter((m) => m.action === "BUY").length;
  const strategyStatus =
    chosen === "" || isIntraday(timeframe)
      ? null
      : chosen === HOLD_ID
        ? hold.isError
          ? "Could not load"
          : hold.isFetching || !hold.data
            ? "Loading..."
            : !hold.data.scored
              ? "Not scored (outside the rule's stocks)"
              : `${buys} buy, ${marks.length - buys} sell${hold.data.latest ? `; today ${hold.data.latest.action === "NONE" ? "no call" : hold.data.latest.action}, rank ${Math.round(hold.data.latest.rank_pct)}` : ""}`
        : chosen === MOM_ID
          ? mom.isError
            ? "Could not load"
            : mom.isFetching || !mom.data
              ? "Loading..."
              : !mom.data.scored
                ? "Never held by the rule"
                : `${buys} buy, ${marks.length - buys} sell${mom.data.latest ? `; newest call ${mom.data.latest.action}${mom.data.latest.in_position ? " (held)" : ""}` : ""}`
        : chosen === TILT_ID
          ? tilt.isError
            ? "Could not load"
            : tilt.isFetching || !tilt.data
              ? "Loading..."
              : !tilt.data.scored
                ? "Never held by the rule"
                : `${buys} buy, ${marks.length - buys} sell${tilt.data.latest ? `; newest call ${tilt.data.latest.action}${tilt.data.latest.in_position ? " (held)" : ""}` : ""}`
        : chosen === RANK_ID
          ? rank.isError
            ? "Could not load"
            : rank.isFetching || !rank.data
              ? "Loading..."
              : !rank.data.scored
                ? "Not scored (never among the liquid stocks)"
                : `${buys} buy, ${marks.length - buys} sell${rank.data.latest ? `; today ${rank.data.latest.action === "NONE" ? "no call" : rank.data.latest.action}${rank.data.latest.rank_pct === null ? "" : `, rank ${Math.round(rank.data.latest.rank_pct)}`}` : ""}`
        : signals.isError
          ? "Could not run"
          : signals.isFetching || !signals.data
            ? "Running..."
            : `${buys} buy, ${marks.length - buys} sell`;
  // a chosen benchmark's levels are drawn over the stock (daily and longer timeframes), cut to the chart's own range
  const [benchId, setBenchId] = useState("");
  const benchList = useQuery({ queryKey: ["benchmarks"], queryFn: api.benchmarks });
  const bench = benchList.data?.benchmarks.find((b) => String(b.id) === benchId);
  const benchOn = !!bench && ready && !isIntraday(timeframe);
  const benchLevels = useQuery({
    queryKey: ["benchmark-levels", benchId, range.start],
    queryFn: () => api.benchmarkLevels(Number(benchId), range.start, 5000),
    enabled: benchOn,
  });
  const benchPoints = useMemo(
    () => (benchOn ? (benchLevels.data?.levels ?? []).filter((p) => p.date >= range.start && p.date <= range.end) : []),
    [benchOn, benchLevels.data, range.start, range.end],
  );
  const benchStatus = !benchOn
    ? null
    : benchLevels.isError
      ? "Could not load"
      : benchLevels.isFetching
        ? "Loading..."
        : benchPoints.length === 0
          ? "No data in this range"
          : null;
  const bars = useQuery({
    queryKey: ["bars", id, range.start, range.end, adjust, timeframe],
    queryFn: () =>
      api.bars(id as number, range.start, range.end, adjust, timeframe),
    enabled: ready && range.start <= range.end,
  });
  const pickTimeframe = (t: Timeframe) => {
    setTimeframe(t);
    const last = detail.data?.bars.last ?? null;
    if (!last) return;
    if (isIntraday(t)) {
      const end = latestDay(last); // today's minutes come from the live feed
      setRange((r) => ({ ...r, start: intradayStart(end, t), end }));
    } else {
      const months = t === "1mo" ? 0 : t === "1w" ? 60 : 12; // monthly: all history; weekly: 5 years; daily: 1 year
      setRange((r) => ({
        ...r,
        start: presetStart(last, detail.data?.bars.first ?? null, months),
        end: last,
      }));
    }
  };
  const actions = useMemo(() => detail.data?.actions ?? [], [detail.data]);
  const upcoming = useMemo(() => detail.data?.upcoming ?? [], [detail.data]);
  const actionsNewestFirst = useMemo(() => [...actions].reverse(), [actions]); // the API sends oldest first; the chart markers keep that order
  const mode = BASES.find((m) => m.value === adjust) ?? BASES[0];

  return (
    <div className="space-y-4">
      <PageHeader
        title="Data Explorer"
        subtitle="Bars from the backend bar reader; intraday timeframes are built from stored 1-minute bars. Adjustment happens there, never in the browser."
      />

      {detail.data ? (
        <div className="flex flex-wrap items-center justify-end gap-2">
          <span className="inline-flex items-center gap-1 text-sm font-semibold"><HeartButton symbol={detail.data.symbol} id={detail.data.id} />{detail.data.symbol}</span>
          <button type="button" onClick={() => document.getElementById("price-alerts")?.scrollIntoView({ behavior: "smooth", block: "start" })} className="rounded border border-line px-3 py-1.5 text-sm font-medium hover:bg-slate-50">Set alert…</button>
          <button type="button" onClick={() => document.getElementById("manual-buy")?.scrollIntoView({ behavior: "smooth", block: "start" })} className="rounded bg-brand px-3 py-1.5 text-sm font-medium text-white">Buy {detail.data.symbol}…</button>
        </div>
      ) : null}

      <ChartWorkspace
        picked={picked ?? (detail.data?.id === id ? detail.data : null)}
        onPick={(i) => {
          setPicked(i);
          setRange({ id: null, start: "", end: "" });
        }}
        instrument={detail.data ?? null}
        adjust={adjust}
        timeframe={timeframe}
        onTimeframe={pickTimeframe}
        start={range.start}
        end={range.end}
        onRange={(s, e) => setRange((r) => ({ ...r, start: s, end: e }))}
        bars={bars.data}
        loading={id !== null && (detail.isLoading || bars.isLoading || !ready)}
        error={detail.error ?? bars.error}
        signals={marks}
        live={liveView}
        benchmark={{
          options: (benchList.data?.benchmarks ?? []).map((b) => ({ id: String(b.id), name: b.name })),
          value: benchId,
          onChange: setBenchId,
          status: benchStatus,
          name: bench?.name ?? "",
          points: benchPoints,
        }}
        strategy={{
          options: offered.map((o) => ({ id: o.id, name: o.name })),
          value: chosen,
          onChange: setStrategyId,
          status: strategyStatus,
          stale,
          onRefresh: () => {
            if (stale) setApplied({ key: runKey, start: range.start, end: range.end });
            else void signals.refetch();
          },
        }}
      />

      {detail.data ? <SignalsGlance key={`sg-${detail.data.id}`} instrumentId={detail.data.id} /> : null}

      {detail.data ? <div id="price-alerts"><PriceAlertPanel key={`pa-${detail.data.id}`} instrumentId={detail.data.id} symbol={detail.data.symbol} /></div> : null}
      {detail.data ? <div id="manual-buy"><ManualBuyPanel key={`mb-${detail.data.id}`} instrumentId={detail.data.id} symbol={detail.data.symbol} /></div> : null}

      {liveQ.data?.depth ? <MarketDepth depth={liveQ.data.depth} /> : null}

      {chosen.startsWith(BUILTIN_PREFIX) && chosen !== `${BUILTIN_PREFIX}breakout_ride` ? (
        <div className="flex flex-wrap items-center gap-4 text-xs text-slate-600">
        <label className="flex items-center gap-2">
          Buy only within this % of the 1-year high
          <select aria-label="Near high" value={nearHigh} onChange={(e) => setNearHigh(Number(e.target.value))} className="rounded border border-slate-300 px-1 py-0.5">
            {[50, 60, 70, 80, 90].map((n) => (
              <option key={n} value={n}>{n}</option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2">
          Cooldown after a sell signal (sessions)
          <select aria-label="Cooldown" value={cooldown} onChange={(e) => setCooldown(Number(e.target.value))} className="rounded border border-slate-300 px-1 py-0.5">
            {[0, 10, 20, 40].map((n) => (
              <option key={n} value={n}>{n}</option>
            ))}
          </select>
        </label>
        </div>
      ) : null}

      <StrategyTester
        instrumentId={id}
        start={calc.start}
        end={calc.end}
        marks={marks.filter((m) => m.day >= calc.start && m.day <= calc.end)}
        strategyName={offered.find((o) => o.id === chosen)?.name ?? ""}
        running={chosen === TRY_ID && signals.isFetching}
        error={chosen === TRY_ID && signals.isError ? (signals.error as Error).message : ""}
        scratchText={scratchText}
        onScratchText={setScratchText}
        jsonError={scratchError}
        onRun={() => {
          // say why nothing runs instead of doing nothing
          if (id === null) return setScratchError("Open a stock on the chart first (search a symbol above).");
          if (isIntraday(timeframe)) return setScratchError("Strategies decide on daily bars or longer: switch the chart to 1D, 1W or 1M.");
          if (!ready) return setScratchError("The chart is still loading this stock: try again in a moment.");
          try {
            setScratch(JSON.parse(scratchText));
            setRanText(scratchText);
            setApplied({ key: `${TRY_ID}|${id}|${cooldown}|${nearHigh}|${scratchText}`, start: range.start, end: range.end }); // "Add to chart" runs for the period on screen now
            setScratchError("");
            setStrategyId(TRY_ID);
          } catch {
            setScratchError("Not valid JSON");
          }
        }}
      />

      {bars.data ? (
        <div
          className="flex flex-wrap items-center gap-2 text-xs"
          data-testid="quality-strip"
        >
          <Badge tone="neutral">basis: {mode?.label}</Badge>
          {bars.data.source ? (
            <Badge tone="neutral">
              prices:{" "}
              {bars.data.source === "kite" ? "Kite candles" : "NSE bhavcopy"}
            </Badge>
          ) : null}
          <Badge tone="neutral">
            adjustment version {shortHash(bars.data.adjustment_version, 16)}
          </Badge>
          <Badge tone={bars.data.clean ? "good" : "warn"}>
            {bars.data.clean
              ? "no unpriced or provisional events"
              : "data-quality warnings"}
          </Badge>
          <span className="text-ink-soft">{mode?.blurb}</span>
        </div>
      ) : null}
      {bars.data && bars.data.unapplied.length > 0 ? (
        <p className="text-sm text-amber-800" role="alert">
          Unpriced actions affect these prices:{" "}
          {bars.data.unapplied.map((a) => `${a.kind} ${a.ex_date}`).join(", ")}.
        </p>
      ) : null}
      {bars.data && bars.data.provisional.length > 0 ? (
        <p className="text-sm text-amber-800" role="alert">
          Provisional (unverified) adjustments applied:{" "}
          {bars.data.provisional
            .map((a) => `${a.kind} ${a.ex_date}`)
            .join(", ")}
          .
        </p>
      ) : null}

      {detail.data ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <StockNotesPanel key={`nt-${detail.data.symbol}`} instrumentId={detail.data.id} symbol={detail.data.symbol} />
          <ScorePanel key={`sc-${detail.data.symbol}`} symbol={detail.data.symbol} />
        </div>
      ) : null}

      {detail.data ? <RiseEffectPanel key={`re-${detail.data.symbol}`} symbol={detail.data.symbol} /> : null}

      {detail.data ? <RiskCardPanel key={`rc-${detail.data.symbol}`} symbol={detail.data.symbol} /> : null}
      {detail.data ? <div className="rounded border border-line bg-white p-3 text-sm"><div className="mb-1 font-medium">AI review</div><AiReviewCard symbol={detail.data.symbol} /></div> : null}
      {detail.data ? <LevelsPanel key={`lv-${detail.data.symbol}`} symbol={detail.data.symbol} instrumentId={id ?? undefined} /> : null}

      {detail.data ? <SmartMoneyPanel key={`sm-${detail.data.id}`} instrumentId={detail.data.id} /> : null}

      {detail.data ? (
        <FundamentalsPanel
          key={detail.data.id}
          instrumentId={detail.data.id}
          symbol={detail.data.symbol}
        />
      ) : null}

      {detail.data ? (
        <>
          <Card title={`${detail.data.symbol} - ${detail.data.name ?? ""}`}>
            <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
              <Stat label="ISIN" value={detail.data.isin ?? "-"} />
              <Stat label="First bar" value={detail.data.bars.first ?? "-"} />
              <Stat label="Last bar" value={detail.data.bars.last ?? "-"} />
              <Stat label="Bars" value={detail.data.bars.count} />
            </div>
          </Card>
          {upcoming.length > 0 ? (
            <Card
              title="Coming up"
              note="Announced by the company, not applied to prices until the ex-date. Dates can still be revised."
            >
              <DataTable data={upcoming} columns={ACTION_COLUMNS} empty="" />
            </Card>
          ) : null}
          <Card
            title="Corporate actions"
            note="Markers on the chart: blue = verified, amber = under review."
          >
            <div data-testid="actions-scroll" tabIndex={0} className="max-h-96 overflow-y-auto rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand/40">
              <DataTable
                data={actionsNewestFirst}
                columns={ACTION_COLUMNS}
                empty="No corporate actions recorded."
              />
            </div>
            {actions.length > 0 ? (
              <p className="mt-2 text-xs text-ink-soft">
                {actions.length} {actions.length === 1 ? "action" : "actions"}, newest first.
              </p>
            ) : null}
          </Card>
        </>
      ) : null}
    </div>
  );
}

export default function InstrumentsPage() {
  return (
    <Suspense fallback={null}>
      <Explorer />
    </Suspense>
  );
}
