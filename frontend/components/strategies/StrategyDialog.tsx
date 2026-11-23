"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Alert } from "@/components/ui/Alert";
import { Dialog } from "@/components/ui/Dialog";
import { Field } from "@/components/ui/Field";
import { SettingsSection } from "@/components/ui/Layout";
import { buttonClass, inputFull } from "@/components/ui/styles";
import { useToast } from "@/components/ui/Toast";
import { ApiError, api } from "@/lib/api/client";
import type { Strategies, StrategyConfig } from "@/lib/schemas";

const message = (e: unknown) => (e instanceof ApiError ? e.message : "Could not save. Try again.");
type Params = Required<StrategyConfig["params"]>;
type Kind = "trend_pullback" | "trend_ride" | "breakout_ride" | "rise_tilt";
export const DEFAULTS: Params = { breakout: 20, trend_sma: 200, entry_rsi: 30, near_high: 90, cooldown: 20, max_positions: 10 };

function Choice({ id, label, hint, value, options, onChange }: { id: string; label: string; hint: string; value: number; options: number[]; onChange: (n: number) => void }) {
  return (
    <Field id={id} label={label} hint={hint}>
      <select id={id} value={value} onChange={(e) => onChange(Number(e.target.value))} className={inputFull}>
        {options.map((o) => (
          <option key={o} value={o}>{o}</option>
        ))}
      </select>
    </Field>
  );
}

/** Create a strategy, or change one (then `strategy` is given). Changing one changes it for the trading account that uses it. */
export function StrategyDialog({ open, onClose, options, strategy }: { open: boolean; onClose: () => void; options: Strategies["options"]; strategy?: StrategyConfig }) {
  const qc = useQueryClient();
  const toast = useToast();
  const [name, setName] = useState(strategy?.name ?? "");
  const [universe, setUniverse] = useState(strategy?.universe ?? "nifty200");
  const [cap, setCap] = useState(strategy?.max_instruments ? String(strategy.max_instruments) : "");
  const [timeframe, setTimeframe] = useState(strategy?.timeframe ?? "1D");
  const [kind, setKind] = useState<Kind>(strategy?.strategy_id === "trend_ride" || strategy?.strategy_id === "breakout_ride" || strategy?.strategy_id === "rise_tilt" ? strategy.strategy_id : "trend_pullback");
  const [params, setParams] = useState<Params>({ ...DEFAULTS, ...strategy?.params });
  const grid = options.params;
  const ride = options.ride_params ?? { breakout: [20, 55], near_high: grid.near_high, cooldown: grid.cooldown, max_positions: grid.max_positions };
  const isBreakout = kind === "breakout_ride";
  const breakoutSlots = options.breakout_params?.max_positions ?? [10, 20];
  const isRide = kind === "trend_ride";
  const isTilt = kind === "rise_tilt";
  // only the settings of the chosen kind are sent: the server refuses another kind's settings
  const sent: Record<string, number> = isTilt
    ? {}
    : isBreakout
    ? { max_positions: params.max_positions === 20 ? 20 : 10 }
    : isRide
    ? { breakout: params.breakout, near_high: params.near_high, cooldown: params.cooldown, max_positions: params.max_positions }
    : { trend_sma: params.trend_sma, entry_rsi: params.entry_rsi, near_high: params.near_high, cooldown: params.cooldown, max_positions: params.max_positions };
  const capNumber = cap.trim() === "" ? null : Number(cap);
  const capBad = capNumber !== null && (!Number.isInteger(capNumber) || capNumber < 5 || capNumber > 500);
  const body = { name: name.trim(), strategy_id: kind, universe, max_instruments: capNumber, timeframe, params: sent };
  const save = useMutation({
    mutationFn: async () => void (await (strategy ? api.changeStrategy(strategy.config_id, body) : api.createStrategy(body))),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["strategies"] });
      void qc.invalidateQueries({ queryKey: ["paper"] });
      toast.success(strategy ? "Strategy saved." : "Strategy created.");
      onClose();
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!capBad) save.mutate();
  };
  const set = <K extends keyof Params>(k: K) => (n: number) => setParams((p) => ({ ...p, [k]: n }));
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={strategy ? "Change strategy" : "New strategy"}
      description={strategy?.in_use ? "Your trading account uses this strategy. Changes apply from its next daily decision." : "A named set of choices you can run, test and give your paper account."}
      footer={
        <>
          <button type="button" onClick={onClose} className={buttonClass("secondary")}>Cancel</button>
          <button type="submit" form="strategy-form" disabled={capBad || !name.trim() || save.isPending} className={buttonClass("primary")}>{strategy ? "Save strategy" : "Create strategy"}</button>
        </>
      }
    >
      <form id="strategy-form" onSubmit={submit}>
        {save.isError ? <div className="mb-4"><Alert tone="error">{message(save.error)}</Alert></div> : null}
        <SettingsSection title="Name">
          <Field id="strategy-name" label="Name" hint="Up to 60 characters. It must differ from your other strategies.">
            <input id="strategy-name" required maxLength={60} value={name} onChange={(e) => setName(e.target.value)} className={inputFull} />
          </Field>
        </SettingsSection>
        <SettingsSection title="Kind" description="Both buy only strong stocks and hold until a strong sell signal. The kind of a saved strategy cannot be changed.">
          <Field id="kind" label="Strategy">
            <select id="kind" value={kind} disabled={!!strategy} onChange={(e) => setKind(e.target.value as Kind)} className={inputFull}>
              <option value="trend_pullback">Trend pullback v2 (buy a dip in a strong uptrend)</option>
              <option value="trend_ride">Trend ride v2 (buy a fresh high in a strong uptrend)</option>
              <option value="breakout_ride">Breakout ride v1, frozen (buy any fresh 20-day high, hold until a strong sell)</option>
              <option value="rise_tilt">Rise odds basket v1, frozen (weekly: the top 5% by rise odds, equal weight)</option>
            </select>
          </Field>
        </SettingsSection>
        <SettingsSection title="What it trades" description="The index the strategy picks from, and how many of its most liquid stocks to consider.">
          <div className="space-y-4">
            <Field id="universe" label="Index">
              <select id="universe" value={universe} onChange={(e) => setUniverse(e.target.value)} className={inputFull}>
                {options.universes.map((u) => (
                  <option key={u.key} value={u.key}>{u.label}</option>
                ))}
              </select>
            </Field>
            <Field id="cap" label="Number of stocks" hint="Leave empty to use the whole index. A number keeps only that many of the most traded stocks (5 to 500), which avoids thinly traded ones." error={capBad ? "Enter a whole number from 5 to 500, or leave it empty." : null}>
              <input id="cap" inputMode="numeric" placeholder="All" value={cap} onChange={(e) => setCap(e.target.value)} className={inputFull} />
            </Field>
            <Field id="timeframe" label="Time frame" hint="The bar size the strategy decides on. Only daily is supported today; shorter ones need intraday data in the strategy engine.">
              <select id="timeframe" value={timeframe} onChange={(e) => setTimeframe(e.target.value)} className={inputFull}>
                {options.timeframes.map((t) => (
                  <option key={t.key} value={t.key} disabled={!t.available}>{t.label}{t.available ? "" : " (not available yet)"}</option>
                ))}
              </select>
            </Field>
          </div>
        </SettingsSection>
        {isTilt ? (
          <SettingsSection title="How it behaves" description="Frozen on 2026-11-22, no settings. On the first session of each week the strategy holds the stocks the rise-odds model ranks 95 or more of 100, and keeps a held stock while it stays at 80 or more; equal weight, filled at the next open. It holds about 70 stocks at a time (35 to 99) and trades about 30 times its size a year, so costs decide it: use about Rs 20 lakh of paper cash (about Rs 29,000 a stock, the cost the study assumed) and the Nifty 500 index with no stock cap. At Rs 10 lakh a position is about Rs 14,000 and the charges alone run about a quarter higher (a Rs 2,200 sale costs 0.8% in charges, a Rs 20,000 one 0.18%). Development evidence only: it was not separable from the plain basket and it loses at double the trading cost. Paper trading is how it gets tested.">
            <p className="text-sm text-muted">Nothing to set. Create it, then switch your paper account to it from the strategy list.</p>
          </SettingsSection>
        ) : isBreakout ? (
          <SettingsSection title="How it behaves" description="Frozen on 2026-11-21: buy any stock whose close is above the highest close of its last 20 sessions, hold until a strong sell signal, no re-buy for 20 sessions after one. Only the number of stocks can change.">
            <Choice id="max" label="Most stocks held at once" hint="10 is the primary setting. 20 spreads the account thinner: smaller drawdown, lower return in the 2020-24 study." value={params.max_positions === 20 ? 20 : 10} options={breakoutSlots} onChange={set("max_positions")} />
          </SettingsSection>
        ) : (
          <SettingsSection title="How it behaves" description="The rules of the pullback strategy: buy a strong stock that has dipped inside an uptrend, and hold it until a strong sell signal (it does not sell just because the dip recovers).">
          <div className="grid gap-4 sm:grid-cols-2">
            {isRide ? <Choice id="breakout" label="Buy a close above the highest close of the last (sessions)" hint="A longer window means rarer, stronger breakouts." value={params.breakout} options={ride.breakout} onChange={set("breakout")} /> : null}
            {!isRide ? <Choice id="trend" label="Uptrend test (days)" hint="Only buy a stock trading above its average of this many days." value={params.trend_sma} options={grid.trend_sma} onChange={set("trend_sma")} /> : null}
            <Choice id="max" label="Most stocks held at once" hint="Each gets an equal share of the account." value={params.max_positions} options={isRide ? ride.max_positions : grid.max_positions} onChange={set("max_positions")} />
            <Choice id="near" label="Only buy a stock within this % of its 1-year high" hint="Lower catches earlier recoveries from a drawdown, with more (and weaker) trades." value={params.near_high} options={isRide ? ride.near_high : grid.near_high} onChange={set("near_high")} />
            <Choice id="cooldown" label="After a sell signal, do not buy it again for (sessions)" hint="Longer means fewer repeat trades on a stock that just broke down." value={params.cooldown} options={isRide ? ride.cooldown : grid.cooldown} onChange={set("cooldown")} />
            {!isRide ? <Choice id="entry" label="Buy when the 5-day RSI is below" hint="Lower means a deeper dip and fewer trades." value={params.entry_rsi} options={grid.entry_rsi} onChange={set("entry_rsi")} /> : null}
          </div>
        </SettingsSection>
        )}
      </form>
    </Dialog>
  );
}
