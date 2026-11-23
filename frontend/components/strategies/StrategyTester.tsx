"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { ApiError, api } from "@/lib/api/client";
import type { TradeSummary } from "@/lib/schemas";

type Tab = "overview" | "trades" | "editor";
type Mark = { day: string; action: "BUY" | "SELL"; reason?: string | null };

const money = (s: string | null) => (s === null ? "-" : Number(s).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const tone = (s: string | null) => (s === null ? "text-slate-900" : Number(s) > 0 ? "text-green-700" : Number(s) < 0 ? "text-red-700" : "text-slate-900");

function Elapsed({ running }: { running: boolean }) {
  const [s, setS] = useState(0);
  useEffect(() => {
    if (!running) return;
    setS(0);
    const t = setInterval(() => setS((x) => x + 1), 1000);
    return () => clearInterval(t);
  }, [running]);
  return <>{s}s</>;
}

/** Indeterminate progress: the server does not report percentages, so the bar slides and the elapsed time counts up. */
function Progress({ label }: { label: string }) {
  return (
    <div role="progressbar" aria-label={label} className="space-y-1">
      <div className="h-1.5 w-full overflow-hidden rounded bg-slate-200">
        <div className="h-full w-1/3 animate-[tester-slide_1.2s_ease-in-out_infinite] rounded bg-blue-600" />
      </div>
      <p className="text-xs text-slate-600">{label}</p>
    </div>
  );
}

const pct = (s: string | null) => (s === null ? "-" : `${s}%`);
const num = (s: string | null) => s ?? "-";

/** The strategy as a daily curve on this stock (100 shares held only while in a trade), beside buy-and-hold, then by year and by market regime. */
function Performance({ p }: { p: NonNullable<TradeSummary["performance"]> }) {
  const s = p.strategy;
  const b = p.buy_hold;
  const rows: [string, string, string][] = [
    ["Total return", pct(s.total_return_pct), pct(b.total_return_pct)],
    ["CAGR (needs 1 year or more)", pct(s.cagr_pct), pct(b.cagr_pct)],
    ["Sharpe", num(s.sharpe), num(b.sharpe)],
    ["Max drawdown", pct(s.max_drawdown_pct), pct(b.max_drawdown_pct)],
    ["Calmar", num(s.calmar), num(b.calmar)],
    ["Longest time under water (sessions)", `${s.longest_underwater_sessions}${s.recovered ? "" : " (not recovered)"}`, `${b.longest_underwater_sessions}${b.recovered ? "" : " (not recovered)"}`],
    ["Exposure (time in the stock)", pct(s.exposure_pct), pct(b.exposure_pct)],
    ["Trades per year", num(s.trades_per_year), "-"],
    ["Cost as % of capital", pct(s.cost_pct_of_capital), "-"],
  ];
  return (
    <div className="space-y-3" data-testid="performance">
      <table className="w-full text-xs">
        <thead><tr className="text-left text-slate-500"><th className="py-1">Performance on this stock</th><th className="text-right">Strategy</th><th className="text-right">Buy and hold</th></tr></thead>
        <tbody>
          {rows.map(([k, a, h]) => (
            <tr key={k} className="border-t border-slate-100"><td className="py-1">{k}</td><td className="text-right">{a}</td><td className="text-right">{h}</td></tr>
          ))}
        </tbody>
      </table>
      <div className="grid gap-3 md:grid-cols-2">
        <table className="w-full text-xs">
          <thead><tr className="text-left text-slate-500"><th className="py-1">Year</th><th className="text-right">Trades</th><th className="text-right">Strategy</th><th className="text-right">Buy and hold</th></tr></thead>
          <tbody>
            {p.by_year.map((y) => (
              <tr key={y.year} className="border-t border-slate-100"><td className="py-1">{y.year}</td><td className="text-right">{y.trades}</td><td className={`text-right ${tone(y.return_pct)}`}>{pct(y.return_pct)}</td><td className={`text-right ${tone(y.buy_hold_return_pct)}`}>{pct(y.buy_hold_return_pct)}</td></tr>
            ))}
          </tbody>
        </table>
        <table className="w-full text-xs">
          <thead><tr className="text-left text-slate-500"><th className="py-1">Market regime</th><th className="text-right">Sessions</th><th className="text-right">Held</th><th className="text-right">Strategy P/L</th><th className="text-right">Buy and hold</th></tr></thead>
          <tbody>
            {p.by_regime.map((r) => (
              <tr key={r.regime} className="border-t border-slate-100"><td className="py-1">{r.regime}</td><td className="text-right">{r.sessions}</td><td className="text-right">{r.days_held}</td><td className={`text-right ${tone(r.net)}`}>{money(r.net)}</td><td className={`text-right ${tone(r.buy_hold_net)}`}>{money(r.buy_hold_net)}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-[11px] text-slate-500">
        Capital {money(p.capital)} (100 shares at the first close), no reinvesting. Each trade&apos;s whole cost is taken on its exit day{p.costs_included ? "" : "; some trades have no cost schedule, so the strategy numbers are before costs"}. Buy and hold is before costs. Regime is the app&apos;s own market regime for each day. One stock and one period: not a portfolio test.
      </p>
    </div>
  );
}

function Kpi({ label, value, sub, cls = "text-slate-900", id }: { label: string; value: string; sub?: string; cls?: string; id?: string }) {
  return (
    <div className="rounded border border-slate-200 p-3">
      <div className="text-[11px] uppercase tracking-wide text-slate-500">{label}</div>
      <div className={`text-lg font-semibold ${cls}`} data-testid={id}>{value}</div>
      {sub ? <div className="text-[11px] text-slate-500">{sub}</div> : null}
    </div>
  );
}

/** A TradingView-style "Strategy Tester" under the chart: Overview (totals), List of trades, and an Editor where a strategy definition (JSON) is added to the chart. */
export function StrategyTester({ instrumentId, start, end, marks, strategyName, running, error, scratchText, onScratchText, onRun, jsonError }: {
  instrumentId: number | null; start: string; end: string; marks: Mark[]; strategyName: string; running: boolean; error: string;
  scratchText: string; onScratchText: (s: string) => void; onRun: () => void; jsonError: string;
}) {
  const [tab, setTab] = useState<Tab>("overview");
  const [open, setOpen] = useState(true);
  const qc = useQueryClient();
  const [reg, setReg] = useState(false); // the "register as a strategy" form
  const [regName, setRegName] = useState("");
  const [regReason, setRegReason] = useState("");
  const [regError, setRegError] = useState("");
  const register = useMutation({
    mutationFn: () => {
      let definition: unknown;
      try {
        definition = JSON.parse(scratchText);
      } catch {
        throw new Error("Not valid JSON");
      }
      return api.registerDefinition({ definition, name: regName.trim() || undefined, reason: regReason.trim() });
    },
    onSuccess: () => {
      setRegError("");
      void qc.invalidateQueries({ queryKey: ["strategies"] });
      void qc.invalidateQueries({ queryKey: ["intel", "definitions"] });
    },
    onError: (e) => setRegError(e instanceof ApiError || e instanceof Error ? e.message : "Could not register."),
  });
  useEffect(() => {
    if (error || jsonError) setTab("editor"); // a failed run shows its reason where the strategy is typed
  }, [error, jsonError]);
  const q = useQuery({
    queryKey: ["trade-summary", instrumentId, start, end, marks.map((m) => `${m.day}${m.action}`).join()],
    queryFn: () => api.tradeSummary({ instrument_id: instrumentId as number, start, end, marks: marks.map((m) => ({ day: m.day, action: m.action })) }),
    enabled: instrumentId !== null && marks.length > 0 && !running,
  });
  const t = q.data;
  const tabs: [Tab, string][] = [["overview", "Overview"], ["trades", "List of trades"], ["editor", "Editor"]];
  return (
    <section className="rounded border border-slate-300 bg-white" aria-label="Strategy tester">
      <div className="flex items-center gap-1 border-b border-slate-200 px-2">
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="px-2 py-2 text-xs font-semibold text-slate-800">
          {open ? "▾" : "▸"} Strategy Tester
        </button>
        {strategyName ? <span className="truncate text-xs text-slate-500">{strategyName}</span> : null}
        <div role="tablist" className="ml-auto flex">
          {tabs.map(([id, label]) => (
            <button
              key={id}
              role="tab"
              type="button"
              aria-selected={tab === id}
              onClick={() => { setTab(id); setOpen(true); }}
              className={`border-b-2 px-3 py-2 text-xs font-medium ${tab === id ? "border-blue-600 text-blue-700" : "border-transparent text-slate-600 hover:text-slate-900"}`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      {open ? (
        <div className="p-3">
          {tab === "editor" ? (
            <div className="space-y-2">
              <textarea
                aria-label="Scratch definition"
                value={scratchText}
                onChange={(e) => onScratchText(e.target.value)}
                rows={12}
                spellCheck={false}
                className="w-full rounded border border-slate-300 bg-slate-50 p-2 font-mono text-xs"
                placeholder='Paste a strategy definition (JSON). Scratch only: nothing is registered or stored.'
              />
              <div className="flex items-center gap-3">
                <button type="button" disabled={running || scratchText.trim() === ""} onClick={onRun} className="rounded bg-blue-600 px-4 py-1.5 text-xs font-medium text-white disabled:opacity-50">
                  {running ? "Running..." : "Add to chart"}
                </button>
                {jsonError ? <span className="text-xs text-red-700">{jsonError}</span> : null}
              </div>
              <div className="rounded border border-slate-200 p-2">
                <button type="button" onClick={() => setReg(!reg)} aria-expanded={reg} className="text-xs font-medium text-blue-700">{reg ? "▾" : "▸"} Register as a strategy</button>
                {reg ? (
                  <div className="mt-2 space-y-2 text-xs">
                    <p className="text-slate-600">Registering saves this definition for good (a registered version is never edited; change a rule and register the next version) and adds it to the chart dropdown and the Strategies page, where you can hide it or give it to your paper account. It is unvalidated research: no study or holdout stands behind it.</p>
                    <label className="block">Name (up to 60 characters; the strategy id if empty)
                      <input value={regName} onChange={(e) => setRegName(e.target.value)} maxLength={60} className="mt-1 w-full rounded border border-slate-300 px-2 py-1" />
                    </label>
                    <label className="block">Why register it (at least 10 characters)
                      <textarea value={regReason} onChange={(e) => setRegReason(e.target.value)} rows={2} maxLength={500} className="mt-1 w-full rounded border border-slate-300 px-2 py-1" />
                    </label>
                    <button type="button" disabled={register.isPending || regReason.trim().length < 10 || scratchText.trim() === ""} onClick={() => register.mutate()} className="rounded bg-slate-800 px-3 py-1.5 font-medium text-white disabled:opacity-50">
                      {register.isPending ? "Registering..." : "Register"}
                    </button>
                    {regError ? <p role="alert" className="rounded border border-red-200 bg-red-50 p-2 text-red-800">{regError}</p> : null}
                    {register.isSuccess ? <p role="status" className="rounded border border-green-200 bg-green-50 p-2 text-green-800">Registered {register.data.strategy_id} v{register.data.version}. It is in the chart dropdown now; open Strategies to hide it or use it for paper trading.</p> : null}
                  </div>
                ) : null}
              </div>
              {running ? <Progress label="Running on this stock: loading stored features, computing any missing days, deciding each session." /> : null}
              {running ? <p className="text-xs text-slate-500">Elapsed <Elapsed running={running} /> (a first run on features not yet stored can take minutes)</p> : null}
              {error && !running ? <p role="alert" className="rounded border border-red-200 bg-red-50 p-2 text-xs text-red-800">{error}</p> : null}
            </div>
          ) : running ? (
            <div className="space-y-1">
              <Progress label="Running the strategy on this stock..." />
              <p className="text-xs text-slate-500">Elapsed <Elapsed running={running} /></p>
            </div>
          ) : marks.length === 0 ? (
            <p className="text-sm text-slate-600">{strategyName ? "This strategy made no buy or sell calls on this stock in the chart's range." : "Choose a strategy in the toolbar, or add one in the Editor tab."}</p>
          ) : q.isError ? (
            <p role="alert" className="text-sm text-red-700">Could not price the trades.</p>
          ) : q.isFetching || !t ? (
            <Progress label="Pricing the trades (costs and slippage)..." />
          ) : tab === "overview" ? (
            <div className="space-y-2">
              <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
                <Kpi label="Net profit / loss" id="sum-net" value={money(t.net)} cls={tone(t.net)} sub={t.net === null ? "needs cost schedule" : `${money(t.gross)} before costs`} />
                <Kpi label="Total cost" value={money(t.cost)} sub="charges + slippage" />
                <Kpi label="Buys / sells" id="sum-counts" value={`${t.buys} / ${t.sells}`} />
                <Kpi label="Closed / open" value={`${t.closed} / ${t.open}`} />
                <Kpi label="Wins / losses" value={`${t.wins} / ${t.losses}`} sub={t.wins + t.losses > 0 ? `${Math.round((100 * t.wins) / (t.wins + t.losses))}% win rate` : undefined} />
              </div>
              {t.unpriced > 0 ? <p className="text-xs text-amber-700">{t.unpriced} trade(s) have no cost schedule for their date, so total cost and net profit are not shown.</p> : null}
              {t.pending_entry > 0 ? <p className="text-xs text-slate-600">A buy on the last bar fills at the next open and is not counted yet.</p> : null}
              {t.performance ? <Performance p={t.performance} /> : null}
              <p className="text-[11px] text-slate-500">Each buy is a round trip of {t.qty} shares filled at the next open, with broker charges and 5 bps slippage per side. An open trade is marked at the last close. Research only, not advice.</p>
            </div>
          ) : (
            <div className="max-h-80 overflow-auto">
              <table className="w-full text-xs">
                <thead className="sticky top-0 bg-white"><tr className="text-left text-slate-500"><th className="py-1">#</th><th>Entry</th><th>Exit</th><th className="text-right">Buy</th><th className="text-right">Sell</th><th className="text-right">Cost</th><th className="text-right">Net P&amp;L</th><th className="text-right">%</th><th className="pl-3">Why</th></tr></thead>
                <tbody>
                  {t.trades.map((x, i) => (
                    <tr key={i} className="border-t border-slate-100">
                      <td className="py-1">{i + 1}</td>
                      <td>{x.entry_day ?? "-"}</td>
                      <td>{x.exit_day ?? (x.mark_day ? `open (${x.mark_day})` : "-")}</td>
                      <td className="text-right">{money(x.entry_price)}</td>
                      <td className="text-right">{money(x.exit_price)}</td>
                      <td className="text-right">{money(x.cost)}</td>
                      <td className={`text-right ${tone(x.net ?? x.gross)}`}>{money(x.net ?? x.gross)}</td>
                      <td className={`text-right ${tone(x.return_pct)}`}>{x.return_pct === null ? "-" : `${money(x.return_pct)}%`}</td>
                      <td className="min-w-64 whitespace-pre-line pl-3 align-top text-slate-600">
                        {[["Buy", x.buy_day], ["Sell", x.sell_day]].flatMap(([label, day]) => {
                          const why = marks.find((m) => m.day === day)?.reason;
                          return why ? [`${label}: ${why}`] : [];
                        }).join("\n") || "-"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      ) : null}
    </section>
  );
}
