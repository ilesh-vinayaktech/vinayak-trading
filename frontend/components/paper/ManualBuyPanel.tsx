"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { StatusPill } from "@/components/ui/Layout";
import { OrderImpact } from "@/components/paper/OrderImpact";
import { UpcomingNote } from "@/components/paper/UpcomingNote";
import { ApiError, api } from "@/lib/api/client";
import type { ManualCondition, ManualTrade } from "@/lib/schemas";
import type { Venue } from "@/lib/venue";

type Preset = { key: string; label: string; unit?: string; fallback?: string; make: (v: string) => ManualCondition };
const rule = (left: string, op: ManualCondition["op"], right: string): ManualCondition => ({ left, op, right });

/** The rules a person can pick; each is one condition the server evaluates (price, previous-day levels, the buy's own fill, any chart indicator). Any one that holds asks for the sale. */
export const PRESETS: Preset[] = [
  { key: "stop_price", label: "Price falls to or below ₹", unit: "₹", make: (v) => rule("price", "<=", v) },
  { key: "stop_pct", label: "Price is this % below my buy", unit: "%", fallback: "5", make: (v) => rule("price", "<=", `entry:-${v}`) },
  { key: "target_price", label: "Price reaches or passes ₹", unit: "₹", make: (v) => rule("price", ">=", v) },
  { key: "target_pct", label: "Price is this % above my buy", unit: "%", fallback: "10", make: (v) => rule("price", ">=", `entry:${v}`) },
  { key: "prev_low", label: "Price drops below the previous day's low", make: () => rule("price", "<", "prev_low") },
  { key: "prev_close", label: "Price drops below the previous day's close", make: () => rule("price", "<", "prev_close") },
  { key: "prev_high", label: "Price rises above the previous day's high", make: () => rule("price", ">", "prev_high") },
  { key: "rsi_above", label: "RSI (14) rises above", fallback: "70", make: (v) => rule("rsi:14", ">", v) },
  { key: "rsi_below", label: "RSI (14) falls below", fallback: "30", make: (v) => rule("rsi:14", "<", v) },
  { key: "below_ema", label: "Price falls below the EMA of N days, N =", fallback: "20", make: (v) => rule("price", "<", `ema:${v}`) },
  { key: "custom", label: "Custom: compare any two things…", make: () => rule("price", "<", "") },
];

const QUICK = [
  { label: "Stop 5% below buy", key: "stop_pct", v: "5" },
  { label: "Target 10% above buy", key: "target_pct", v: "10" },
  { label: "Below previous day's low", key: "prev_low", v: "" },
  { label: "Below previous day's close", key: "prev_close", v: "" },
  { label: "RSI above 70", key: "rsi_above", v: "70" },
  { label: "Below EMA 20", key: "below_ema", v: "20" },
];
const OPS: { v: ManualCondition["op"]; label: string }[] = [
  { v: "<", label: "is below" }, { v: "<=", label: "is at or below" }, { v: ">", label: "is above" }, { v: ">=", label: "is at or above" },
];
type Pick = { kind: string; n: string };
/** What can stand on either side of a custom rule: the server's operand text is built from the pick, so nobody types syntax. */
const OPERANDS: { kind: string; label: string; ask?: string; fallback?: string; text: (n: string) => string }[] = [
  { kind: "price", label: "Price now", text: () => "price" },
  { kind: "prev_low", label: "Previous day's low", text: () => "prev_low" },
  { kind: "prev_high", label: "Previous day's high", text: () => "prev_high" },
  { kind: "prev_close", label: "Previous day's close", text: () => "prev_close" },
  { kind: "entry", label: "My buy price", text: () => "entry" },
  { kind: "entry_pct", label: "My buy price moved by %", ask: "% (-5 or 10)", fallback: "-5", text: (n) => `entry:${n}` },
  { kind: "number", label: "A number (₹ or level)", ask: "number", text: (n) => n },
  { kind: "rsi", label: "RSI, days", ask: "days", fallback: "14", text: (n) => `rsi:${n}` },
  { kind: "ema", label: "EMA, days", ask: "days", fallback: "20", text: (n) => `ema:${n}` },
  { kind: "sma", label: "Simple average, days", ask: "days", fallback: "50", text: (n) => `sma:${n}` },
  { kind: "macd", label: "MACD line", text: () => "macd" },
  { kind: "macd_signal", label: "MACD signal line", text: () => "macd@signal" },
];
const operandText = (p: Pick) => { const o = OPERANDS.find((x) => x.kind === p.kind)!; return o.text((p.n.trim() || o.fallback) ?? ""); };
function OperandPicker({ label, value, onChange }: { label: string; value: Pick; onChange: (p: Pick) => void }) {
  const o = OPERANDS.find((x) => x.kind === value.kind)!;
  return (
    <span className="flex items-center gap-1">
      <select aria-label={label} value={value.kind} onChange={(e) => onChange({ kind: e.target.value, n: "" })} className="rounded border border-line px-2 py-1 text-sm">
        {OPERANDS.map((x) => <option key={x.kind} value={x.kind}>{x.label}</option>)}
      </select>
      {o.ask ? <input aria-label={`${label} value`} value={value.n} onChange={(e) => onChange({ ...value, n: e.target.value })} placeholder={o.fallback ?? o.ask} inputMode="decimal" className="w-20 rounded border border-line px-2 py-1 text-sm" /> : null}
    </span>
  );
}
const name = (s: string) => (s === "prev_low" ? "the previous day's low" : s === "prev_high" ? "the previous day's high" : s === "prev_close" ? "the previous day's close" : s.startsWith("entry") ? `my buy price${s.slice(6) ? ` ${Number(s.slice(6)) > 0 ? "+" : ""}${s.slice(6)}%` : ""}` : s);
const words = (c: ManualCondition) => `${name(c.left)} ${c.op} ${name(c.right)}`;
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
  const [pick, setPick] = useState(PRESETS[0]!.key);
  const [value, setValue] = useState("");
  const [left, setLeft] = useState<Pick>({ kind: "price", n: "" });
  const [right, setRight] = useState<Pick>({ kind: "prev_low", n: "" });
  const [op, setOp] = useState<ManualCondition["op"]>("<");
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
  const preset = PRESETS.find((p) => p.key === pick)!;
  const push = (c: ManualCondition) => {
    if (!c.left || !c.right || c.left.endsWith(":") || c.right.endsWith(":") || c.right.endsWith("-") || c.left === c.right) return;
    if (!rules.some((r) => r.left === c.left && r.op === c.op && r.right === c.right)) setRules([...rules, c]);
    setValue("");
    setSure(false);
  };
  const add = () => push(preset.key === "custom" ? rule(operandText(left), op, operandText(right)) : preset.make(value.trim() || preset.fallback || ""));
  const price = Number(limit) > 0 ? Number(limit) : null;
  const cost = price !== null && Number(qty) > 0 ? price * Number(qty) : null;
  const needsValue = preset.unit !== undefined || preset.fallback !== undefined;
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
              <div>
                <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wide text-ink-soft">Ask me to sell when ANY of these holds</p>
                <div className="flex flex-wrap gap-1.5" aria-label="Quick rules">
                  {QUICK.map((q) => <button key={q.label} type="button" onClick={() => push(PRESETS.find((p) => p.key === q.key)!.make(q.v))} className="rounded-full border border-line bg-white px-3 py-1 text-xs font-medium hover:border-brand hover:text-brand">+ {q.label}</button>)}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2 rounded-lg border border-dashed border-line p-2">
                <label className="sr-only" htmlFor="rule-pick">Rule</label>
                <select id="rule-pick" value={pick} onChange={(e) => setPick(e.target.value)} className={`${field} max-w-full`}>
                  {PRESETS.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}
                </select>
                {needsValue ? <input aria-label="Rule value" value={value} onChange={(e) => setValue(e.target.value)} placeholder={preset.fallback ?? preset.unit} inputMode="decimal" className={`${field} w-24`} /> : null}
                {preset.key === "custom" ? (
                  <>
                    <OperandPicker label="Left side" value={left} onChange={setLeft} />
                    <select aria-label="Comparison" value={op} onChange={(e) => setOp(e.target.value as ManualCondition["op"])} className={field}>{OPS.map((o) => <option key={o.v} value={o.v}>{o.label}</option>)}</select>
                    <OperandPicker label="Right side" value={right} onChange={setRight} />
                  </>
                ) : null}
                <button type="button" onClick={add} className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-semibold text-white hover:bg-slate-700">Add rule</button>
              </div>
              {rules.length ? (
                <ul className="flex flex-wrap gap-2" aria-label="Exit rules">
                  {rules.map((r, i) => (
                    <li key={`${r.left}${r.op}${r.right}${i}`} className="flex items-center gap-2 rounded-md border-l-4 border-red-500 bg-red-50 py-1 pl-2.5 pr-1.5 text-xs font-medium text-red-900"><span>Sell when {words(r)}</span>
                      <button type="button" aria-label={`Remove rule ${i + 1}`} onClick={() => { setRules(rules.filter((_, k) => k !== i)); setSure(false); }} className="rounded px-1 text-base leading-none text-red-700 hover:bg-red-100">×</button>
                    </li>
                  ))}
                </ul>
              ) : null}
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
