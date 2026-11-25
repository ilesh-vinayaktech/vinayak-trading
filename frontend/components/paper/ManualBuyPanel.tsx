"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { StatusPill } from "@/components/ui/Layout";
import { OrderImpact } from "@/components/paper/OrderImpact";
import { UpcomingNote } from "@/components/paper/UpcomingNote";
import { RuleBuilder, words } from "@/components/paper/RuleBuilder";
export { PRESETS } from "@/components/paper/RuleBuilder";
import { ApiError, api } from "@/lib/api/client";
import type { ManualCondition, ManualTrade } from "@/lib/schemas";
import type { Venue } from "@/lib/venue";

const STATUS = { WAITING: ["info", "Buy not filled yet"], OPEN: ["good", "Watching"], TRIGGERED: ["warn", "Waiting for your answer to sell"], CLOSED: ["neutral", "Sold"], CANCELLED: ["neutral", "Stopped"] } as const;

/** Buy one stock now and say when to be asked to sell it. The buy is placed by this click; a sale is only ever PROPOSED when a rule holds, and waits for your Approve (portal or Telegram). */
export function ManualBuyPanel({ instrumentId, symbol }: { instrumentId: number; symbol: string }) {
  const qc = useQueryClient();
  const live = useQuery({ queryKey: ["paper", "account", "live"], queryFn: () => api.paperAccount("live"), retry: false, staleTime: 5 * 60_000 });
  const paper = useQuery({ queryKey: ["paper", "account", "paper"], queryFn: () => api.paperAccount("paper"), retry: false, staleTime: 5 * 60_000 });
  const [venue, setVenue] = useState<Venue>("paper");
  const [qty, setQty] = useState("1");
  const [limit, setLimit] = useState("");
  const [rules, setRules] = useState<ManualCondition[]>([]);
  const [sure, setSure] = useState(false);
  const trades = useQuery({ queryKey: ["paper", "manual", instrumentId, venue], queryFn: () => api.manualTrades(instrumentId, venue), refetchInterval: 30_000, retry: false });
  const refresh = () => void qc.invalidateQueries({ queryKey: ["paper", "manual"] });
  const buy = useMutation({
    mutationFn: () => api.manualBuy({ instrument_id: instrumentId, qty, conditions: rules, order_type: limit.trim() ? "LIMIT" : "MARKET", ...(limit.trim() ? { limit_price: limit.trim() } : {}) }, venue),
    onSuccess: () => { setSure(false); setRules([]); refresh(); void qc.invalidateQueries({ queryKey: ["paper", "orders"] }); },
  });
  const cancel = useMutation({ mutationFn: (id: string) => api.cancelManualTrade(id, venue), onSuccess: refresh });
  const ticket = useQuery({ queryKey: ["paper", "ticket", instrumentId, venue, qty, limit.trim()], queryFn: () => api.paperTicket({ instrument_id: instrumentId, qty, ...(limit.trim() ? { price: limit.trim() } : {}) }, venue), enabled: sure && Number(qty) > 0, retry: false, staleTime: 15_000 });
  const hasLive = live.isSuccess;
  const hasAccount = (venue === "live" ? live : paper).isSuccess;
  const price = Number(limit) > 0 ? Number(limit) : null;
  const cost = price !== null && Number(qty) > 0 ? price * Number(qty) : null;
  const ready = hasAccount && rules.length > 0 && Number(qty) > 0;
  const err = buy.error instanceof ApiError ? buy.error.message : buy.isError ? "Could not place the buy." : null;
  const field = "rounded-md border border-line bg-white px-2 py-1.5 text-sm text-ink outline-none focus:border-brand";
  const seg = (on: boolean) => `px-3 py-1.5 text-xs font-semibold transition-colors ${on ? "bg-slate-900 text-white" : "bg-white text-ink-soft hover:bg-slate-50"}`;
  const isLive = venue === "live";
  return (
    <section aria-label={`Buy ${symbol} with exit rules`} className="overflow-hidden rounded-xl border border-line bg-white shadow-sm">
      <header className="flex flex-wrap items-center justify-between gap-2 bg-slate-900 px-4 py-2.5 text-white">
        <h2 className="text-sm font-semibold tracking-wide">Buy {symbol} <span className="ml-2 font-normal text-slate-400">with exit rules</span></h2>
        <span className={`rounded px-2 py-0.5 text-[11px] font-bold uppercase tracking-wider ${isLive ? "bg-red-600" : "bg-slate-700 text-slate-200"}`}>{isLive ? "Live · real money" : "Paper"}</span>
      </header>
      <div className="px-4 py-3 text-sm">
        {!paper.isSuccess && !hasLive ? <p className="text-ink-soft">Start a paper or live account on the Trading page first.</p> : (
          <div className="grid gap-5 lg:grid-cols-[minmax(0,20rem)_minmax(0,1fr)]">
            <div className="space-y-3 rounded-lg border border-line bg-slate-50 p-3">
              {hasLive && paper.isSuccess ? (
                <div role="group" aria-label="Account" className="inline-flex overflow-hidden rounded-md border border-line">
                  <button type="button" aria-pressed={!isLive} onClick={() => { setVenue("paper"); setSure(false); }} className={seg(!isLive)}>Paper</button>
                  <button type="button" aria-pressed={isLive} onClick={() => { setVenue("live"); setSure(false); }} className={seg(isLive)}>Live</button>
                </div>
              ) : null}
              <div className="grid grid-cols-2 gap-3">
                <label className="flex flex-col justify-end gap-1 text-[11px] font-medium uppercase tracking-wide text-ink-soft">Shares
                  <input value={qty} onChange={(e) => { setQty(e.target.value); setSure(false); }} inputMode="numeric" className={`${field} text-base font-semibold tabular-nums`} />
                </label>
                <label className="flex flex-col justify-end gap-1 text-[11px] font-medium uppercase tracking-wide text-ink-soft">Limit price
                  <input value={limit} onChange={(e) => { setLimit(e.target.value); setSure(false); }} inputMode="decimal" placeholder="Market" className={`${field} text-base font-semibold tabular-nums`} />
                </label>
              </div>
              <p className="text-xs text-ink-soft">{limit.trim() ? "Limit order: fills at this price or better." : "Market order: fills at the next price."}{cost !== null ? ` Value about ₹${Math.round(cost).toLocaleString("en-IN")}.` : ""}</p>
              {sure ? (
                <div className="space-y-2 rounded-md border border-amber-300 bg-amber-50 p-2.5 text-xs">
                  <p>{isLive ? <b>REAL MONEY. </b> : null}Buy {qty} {symbol} {limit.trim() ? `at ₹${limit.trim()} or better` : "at the market"}, and ask you before any sale?</p>
                  {ticket.isLoading ? <p className="text-ink-soft">Checking the account impact...</p> : null}
                  {ticket.data ? <div aria-label="Pre-trade ticket"><OrderImpact impact={ticket.data.impact} side="BUY" /><UpcomingNote items={ticket.data.upcoming} /></div> : null}
                  <div className="flex gap-2">
                    <button type="button" disabled={buy.isPending} onClick={() => buy.mutate()} className="flex-1 rounded-md bg-emerald-600 py-2 text-sm font-bold text-white hover:bg-emerald-700 disabled:opacity-60">Confirm buy</button>
                    <button type="button" onClick={() => setSure(false)} className="rounded-md border border-line bg-white px-3 text-sm">Back</button>
                  </div>
                </div>
              ) : <button type="button" disabled={!ready} onClick={() => setSure(true)} className={`w-full rounded-md py-2.5 text-sm font-bold text-white shadow-sm transition-colors disabled:cursor-not-allowed disabled:opacity-40 ${isLive ? "bg-red-600 hover:bg-red-700" : "bg-emerald-600 hover:bg-emerald-700"}`}>Buy {symbol}…</button>}
              {!rules.length ? <p className="text-xs text-ink-faint">Add at least one exit rule to enable Buy.</p> : null}
              {err ? <p role="alert" className="text-xs text-red-700">{err}</p> : null}
            </div>
            <div className="min-w-0 space-y-3">
              <RuleBuilder rules={rules} onChange={(r) => { setRules(r); setSure(false); }} />
            </div>
          </div>
        )}
        {trades.data?.trades.length ? (
          <div className="mt-4 border-t border-line pt-3">
            <p className="mb-1 text-[11px] font-medium uppercase tracking-wide text-ink-soft">Your manual buys of {symbol}</p>
            <ul className="divide-y divide-line" aria-label="Manual buys">
              {trades.data.trades.map((t: ManualTrade) => (
                <li key={t.trade_id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                  <span>
                    <StatusPill tone={STATUS[t.status][0]}>{STATUS[t.status][1]}</StatusPill> <span className="tabular-nums">{t.qty} shares</span>{t.entry_price ? ` bought at ₹${Number(t.entry_price).toFixed(2)}` : ""}
                    <span className="block text-xs text-ink-faint">{t.conditions.map(words).join("  or  ")}</span>
                    {t.trigger_detail ? <span className="block text-xs text-ink-soft">{t.trigger_detail}</span> : null}
                  </span>
                  {t.status === "OPEN" || t.status === "TRIGGERED" ? <button type="button" onClick={() => cancel.mutate(t.trade_id)} className="rounded-md border border-red-200 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50" aria-label={`Stop watching ${t.qty} shares`}>Stop watching</button> : null}
                </li>
              ))}
            </ul>
            {cancel.isError ? <p role="alert" className="text-red-700">Could not stop it.</p> : null}
          </div>
        ) : null}
      </div>
    </section>
  );
}
