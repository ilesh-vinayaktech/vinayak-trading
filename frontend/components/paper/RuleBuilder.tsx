"use client";

import { useState } from "react";
import type { ManualCondition } from "@/lib/schemas";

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
function OperandPicker({ label, value, onChange, options }: { label: string; value: Pick; onChange: (p: Pick) => void; options: typeof OPERANDS }) {
  const o = OPERANDS.find((x) => x.kind === value.kind)!;
  return (
    <span className="flex items-center gap-1">
      <select aria-label={label} value={value.kind} onChange={(e) => onChange({ kind: e.target.value, n: "" })} className="rounded border border-line px-2 py-1 text-sm">
        {options.map((x) => <option key={x.kind} value={x.kind}>{x.label}</option>)}
      </select>
      {o.ask ? <input aria-label={`${label} value`} value={value.n} onChange={(e) => onChange({ ...value, n: e.target.value })} placeholder={o.fallback ?? o.ask} inputMode="decimal" className="w-20 rounded border border-line px-2 py-1 text-sm" /> : null}
    </span>
  );
}
const name = (s: string) => (s === "prev_low" ? "the previous day's low" : s === "prev_high" ? "the previous day's high" : s === "prev_close" ? "the previous day's close" : s.startsWith("entry") ? `my buy price${s.slice(6) ? ` ${Number(s.slice(6)) > 0 ? "+" : ""}${s.slice(6)}%` : ""}` : s);
export const words = (c: ManualCondition) => `${name(c.left)} ${c.op} ${name(c.right)}`;
const field = "rounded-md border border-line bg-white px-2 py-1.5 text-sm text-ink outline-none focus:border-brand";
/** A rule written against "my buy" needs a buy: price alerts do not offer it. */
const needsBuy = (key: string) => key === "stop_pct" || key === "target_pct";

/** Picks conditions, one at a time or from a quick list; ANY one holding acts. Used by the manual buy (ask to sell) and by price alerts (tell me). */
export function RuleBuilder({ rules, onChange, alert = false }: { rules: ManualCondition[]; onChange: (r: ManualCondition[]) => void; alert?: boolean }) {
  const [pick, setPick] = useState(PRESETS[0]!.key);
  const [value, setValue] = useState("");
  const [left, setLeft] = useState<Pick>({ kind: "price", n: "" });
  const [right, setRight] = useState<Pick>({ kind: "prev_low", n: "" });
  const [op, setOp] = useState<ManualCondition["op"]>("<");
  const preset = PRESETS.find((p) => p.key === pick)!;
  const needsValue = preset.unit !== undefined || preset.fallback !== undefined;
  const operands = alert ? OPERANDS.filter((o) => !o.kind.startsWith("entry")) : OPERANDS;
  const push = (c: ManualCondition) => {
    if (!c.left || !c.right || c.left.endsWith(":") || c.right.endsWith(":") || c.right.endsWith("-") || c.left === c.right) return;
    if (!rules.some((r) => r.left === c.left && r.op === c.op && r.right === c.right)) onChange([...rules, c]);
    setValue("");
  };
  const add = () => push(preset.key === "custom" ? rule(operandText(left), op, operandText(right)) : preset.make(value.trim() || preset.fallback || ""));
  const verb = alert ? "Alert when" : "Sell when";
  return (
    <>
      <div>
        <p className="mb-1.5 text-[11px] font-medium uppercase tracking-wide text-ink-soft">{alert ? "Tell me when ANY of these holds" : "Ask me to sell when ANY of these holds"}</p>
        <div className="flex flex-wrap gap-1.5" aria-label="Quick rules">
          {QUICK.filter((q) => !alert || !needsBuy(q.key)).map((q) => <button key={q.label} type="button" onClick={() => push(PRESETS.find((p) => p.key === q.key)!.make(q.v))} className="rounded-full border border-line bg-white px-3 py-1 text-xs font-medium hover:border-brand hover:text-brand">+ {q.label}</button>)}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-dashed border-line p-2">
        <label className="sr-only" htmlFor="rule-pick">Rule</label>
        <select id="rule-pick" value={pick} onChange={(e) => setPick(e.target.value)} className={`${field} max-w-full`}>
          {PRESETS.filter((p) => !alert || !needsBuy(p.key)).map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}
        </select>
        {needsValue ? <input aria-label="Rule value" value={value} onChange={(e) => setValue(e.target.value)} placeholder={preset.fallback ?? preset.unit} inputMode="decimal" className={`${field} w-24`} /> : null}
        {preset.key === "custom" ? (
          <>
            <OperandPicker label="Left side" value={left} onChange={setLeft} options={operands} />
            <select aria-label="Comparison" value={op} onChange={(e) => setOp(e.target.value as ManualCondition["op"])} className={field}>{OPS.map((o) => <option key={o.v} value={o.v}>{o.label}</option>)}</select>
            <OperandPicker label="Right side" value={right} onChange={setRight} options={operands} />
          </>
        ) : null}
        <button type="button" onClick={add} className="rounded-md bg-slate-900 px-3 py-1.5 text-sm font-semibold text-white hover:bg-slate-700">Add rule</button>
      </div>
      {rules.length ? (
        <ul className="flex flex-wrap gap-2" aria-label={alert ? "Alert rules" : "Exit rules"}>
          {rules.map((r, i) => (
            <li key={`${r.left}${r.op}${r.right}${i}`} className="flex items-center gap-2 rounded-md border-l-4 border-red-500 bg-red-50 py-1 pl-2.5 pr-1.5 text-xs font-medium text-red-900"><span>{verb} {words(r)}</span>
              <button type="button" aria-label={`Remove rule ${i + 1}`} onClick={() => onChange(rules.filter((_, k) => k !== i))} className="rounded px-1 text-base leading-none text-red-700 hover:bg-red-100">×</button>
            </li>
          ))}
        </ul>
      ) : null}
    </>
  );
}
