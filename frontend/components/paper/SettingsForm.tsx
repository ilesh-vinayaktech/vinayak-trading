"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState, type FormEvent } from "react";
import { DefinitionsSection } from "@/components/paper/DefinitionsSection";
import { DEFAULTS } from "@/components/strategies/StrategyDialog";
import { PAPER_BUILTINS } from "@/lib/builtinStrategies";
import { Alert } from "@/components/ui/Alert";
import { Field } from "@/components/ui/Field";
import { Panel, SettingsSection } from "@/components/ui/Layout";
import { buttonClass, inputFull } from "@/components/ui/styles";
import { useToast } from "@/components/ui/Toast";
import { ApiError, api } from "@/lib/api/client";
import type { PaperAccount } from "@/lib/schemas";
import { useVenue } from "@/lib/venue";

const message = (e: unknown) => (e instanceof ApiError || e instanceof Error ? e.message : "Could not save. Try again.");

// the settings an account starts on (a trend pullback's); a saved strategy of any kind is then put on it by `use`, which carries its own settings
const STANDARD = { trend_sma: DEFAULTS.trend_sma, entry_rsi: DEFAULTS.entry_rsi, near_high: DEFAULTS.near_high, cooldown: DEFAULTS.cooldown, max_positions: DEFAULTS.max_positions };

/** Starts a paper account (with a starting amount) or edits one: on/off and which saved strategy it runs. The strategy's own
 *  choices (stocks, rules) are made on the Strategies page. */
export function SettingsForm({ data }: { data: PaperAccount }) {
  const qc = useQueryClient();
  const toast = useToast();
  const acct = data.account;
  const mode = useVenue();
  const live = mode === "live";
  const strategies = useQuery({ queryKey: ["strategies"], queryFn: api.strategies });
  const saved = (strategies.data?.strategies ?? []).filter((s) => !s.hidden && (!live || s.stage === "LIVE")); // hidden strategies are not offered; // a live account runs only what was promoted to the LIVE stage
  const everyName = new Set((strategies.data?.strategies ?? []).map((s) => s.name)); // hidden ones too: a hidden saved copy of a built-in rule stays hidden
  const builtins = live || !strategies.data ? [] : PAPER_BUILTINS.filter((b) => !everyName.has(b.name)).map((b) => ({ config_id: `builtin:${b.kind}`, name: b.name })); // the chart's built-in rules, saved by the server when first ticked
  const rows = [...builtins, ...saved];
  const inUse = saved.filter((s) => s.in_use).map((s) => s.config_id);
  const [cash, setCash] = useState(live ? "100000" : "1000000");
  const [pick, setPick] = useState<string[] | null>(null);
  // `in_use` is the PAPER account's flag, so a live account selects by the strategy it runs itself; a radio group holds exactly one choice
  const own = live && acct?.config_id ? [acct.config_id] : live ? [] : inUse;
  const chosen = pick ?? (acct ? own : saved[0] ? [saved[0].config_id] : []);
  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ["paper"] });
    void qc.invalidateQueries({ queryKey: ["strategies"] });
  };
  const create = useMutation({
    mutationFn: async () => {
      const s = saved.find((x) => x.config_id === chosen[0]);
      if (live && !s) throw new Error("Pick a strategy that has been promoted to the LIVE stage first.");
      // an account always starts on the standard settings; a saved strategy (a screener too) is then put on it by `use`
      const plain = !s || s.screen !== null;
      await api.createPaperAccount({ initial_cash: cash, universe: plain ? "nifty200" : s.universe, max_instruments: plain ? null : s.max_instruments, timeframe: "1D", params: STANDARD, ...(live ? { mode } : {}) });
      if (chosen.length > 0) await api.useStrategies(chosen, mode);
    },
    onSuccess: () => { toast.success(live ? "Live account started." : "Paper account started."); refresh(); },
  });
  const switchTo = useMutation({
    mutationFn: (ids: string[]) => api.useStrategies(ids, mode),
    onSuccess: () => { toast.success("Strategies changed. They apply from the next daily decision."); setPick(null); refresh(); },
  });
  const toggle = useMutation({
    mutationFn: (enabled: boolean) => api.updatePaperSettings({ enabled }, mode),
    onSuccess: (_d, enabled) => { toast.success(enabled ? "Trading is on." : "Trading is off. No new orders will be proposed."); refresh(); },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!acct) create.mutate();
  };
  const err = create.error ?? switchTo.error ?? toggle.error;
  const toggleStrategy = (id: string) => {
    const next = live ? [id] : chosen.includes(id) ? chosen.filter((x) => x !== id) : [...chosen, id]; // a live account runs one
    if (next.length === 0) return; // at least one stays on
    setPick(next);
    if (acct) switchTo.mutate(next);
  };
  const picker = rows.length > 0 && (
    <fieldset>
      <legend className="text-sm font-medium">Strategies</legend>
      <p className="mb-2 text-xs text-ink-soft">{live ? "A live account runs one strategy." : "Tick several: every ticked strategy runs on the whole market and on your holdings. For each stock you see how many say buy, and for each holding how many say sell, and you approve what to do."} Saved on the Strategies page, where you choose the index, the number of stocks and the rules.</p>
      <ul className="space-y-1">
        {rows.map((s) => (
          <li key={s.config_id}>
            <label className="inline-flex items-center gap-2 text-sm">
              <input type={live ? "radio" : "checkbox"} name="strategy" checked={live ? chosen[0] === s.config_id : chosen.includes(s.config_id)} disabled={switchTo.isPending} onChange={() => toggleStrategy(s.config_id)} aria-label={s.name} />
              {s.name}
            </label>
          </li>
        ))}
      </ul>
    </fieldset>
  );

  return (
    <Panel>
      <form onSubmit={submit} className="px-6 py-6">
        {err ? <div className="mb-4"><Alert tone="error">{message(err)}</Alert></div> : null}
        {acct ? (
          <SettingsSection title="Trading" description="Switch it off to stop new proposals. Orders already approved still fill.">
            <button type="button" role="switch" aria-checked={acct.enabled} aria-label="Trading" disabled={toggle.isPending} onClick={() => toggle.mutate(!acct.enabled)} className={`inline-flex h-7 w-12 items-center rounded-full border border-line p-0.5 transition-colors ${acct.enabled ? "bg-brand" : "bg-slate-200"}`}>
              <span className={`h-5 w-5 rounded-full bg-white shadow transition-transform ${acct.enabled ? "translate-x-5" : ""}`} />
            </button>
            <span className="ml-3 align-middle text-sm text-ink-soft">{acct.enabled ? "On" : "Off"}</span>
          </SettingsSection>
        ) : (
          <SettingsSection title={live ? "Capital" : "Starting money"} description={live ? "The most money the platform may use for live orders. Real money: it never touches shares you bought yourself." : "Pretend cash for this account. No real money is involved."}>
            <Field id="cash" label={live ? "Capital (₹)" : "Starting cash (₹)"}>
              <input id="cash" inputMode="decimal" required pattern="[0-9]+(\.[0-9]{1,2})?" value={cash} onChange={(e) => setCash(e.target.value)} className={inputFull} />
            </Field>
          </SettingsSection>
        )}
        <SettingsSection title="What it runs" description={acct ? (acct.definition ? `Strategy definition ${acct.definition}: its rules and settings are fixed by the study that passed.` : acct.screen ? `Screener: holds up to ${acct.params.max_positions} stocks that match the screen, from ${acct.screen.segments.join(" + ")} caps.` : `Index: ${data.options.universes.find((u) => u.key === acct.universe)?.label ?? acct.universe}, ${acct.max_instruments ? `top ${acct.max_instruments} stocks` : "all stocks"}.`) : "Pick a saved strategy, or start with the standard settings (Nifty 200, all stocks)."}>
          {picker || <p className="text-sm text-ink-soft">You have no saved strategies yet.</p>}
          <p className="mt-3 text-sm"><Link href="/strategies" className="font-medium text-brand underline">Manage strategies</Link></p>
        </SettingsSection>
        {live ? null : <DefinitionsSection hasAccount={!!acct} current={acct?.definition ?? null} />}
        {acct ? <p className="mb-4 text-xs text-ink-soft">Changing the strategy does not sell anything right away: holdings that no longer qualify are sold at the next daily decision.</p> : null}
        {acct ? null : <button type="submit" disabled={create.isPending} className={buttonClass("primary")}>{live ? "Start live trading" : "Start paper trading"}</button>}
      </form>
    </Panel>
  );
}
