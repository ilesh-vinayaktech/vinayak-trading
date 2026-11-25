"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { RuleBuilder, words } from "@/components/paper/RuleBuilder";
import { StatusPill } from "@/components/ui/Layout";
import { ApiError, api } from "@/lib/api/client";
import type { ManualCondition } from "@/lib/schemas";

/** Alerts on one stock: the same rules as an exit, but it only tells you (portal and Telegram). It fires once; "Watch again" re-arms it. No order is ever made. */
export function PriceAlertPanel({ instrumentId, symbol }: { instrumentId: number; symbol: string }) {
  const qc = useQueryClient();
  const [rules, setRules] = useState<ManualCondition[]>([]);
  const list = useQuery({ queryKey: ["alerts", instrumentId], queryFn: () => api.priceAlerts(instrumentId), refetchInterval: 60_000, retry: false });
  const refresh = () => qc.invalidateQueries({ queryKey: ["alerts"] });
  const add = useMutation({ mutationFn: () => api.priceAlertAdd({ instrument_id: instrumentId, conditions: rules }), onSuccess: () => { setRules([]); return refresh(); } });
  const rearm = useMutation({ mutationFn: api.priceAlertRearm, onSuccess: refresh });
  const remove = useMutation({ mutationFn: api.priceAlertRemove, onSuccess: refresh });
  const err = add.error instanceof ApiError ? add.error.message : add.isError ? "Could not save the alert." : null;
  return (
    <section aria-label={`Alerts on ${symbol}`} className="overflow-hidden rounded-xl border border-line bg-white shadow-sm">
      <header className="bg-slate-900 px-4 py-2.5 text-white"><h2 className="text-sm font-semibold tracking-wide">Alerts on {symbol} <span className="ml-2 font-normal text-slate-400">checked every 5 minutes in market hours</span></h2></header>
      <div className="space-y-3 px-4 py-3 text-sm">
        <RuleBuilder rules={rules} onChange={setRules} alert />
        <button type="button" disabled={!rules.length || add.isPending} onClick={() => add.mutate()} className="rounded-md bg-brand px-4 py-2 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:opacity-40">Save alert</button>
        {err ? <p role="alert" className="text-xs text-red-700">{err}</p> : null}
        {list.isError ? <p className="text-xs text-red-700">Could not load your alerts.</p> : null}
        {list.data?.alerts.length ? (
          <ul className="divide-y divide-line border-t border-line" aria-label="Saved alerts">
            {list.data.alerts.map((a) => (
              <li key={a.alert_id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>
                  <StatusPill tone={a.status === "TRIGGERED" ? "warn" : "good"}>{a.status === "TRIGGERED" ? "Fired" : "Watching"}</StatusPill> {a.conditions.map(words).join("  or  ")}
                  {a.trigger_detail ? <span className="block text-xs text-ink-soft">{a.trigger_detail}</span> : null}
                </span>
                <span className="flex gap-2">
                  {a.status === "TRIGGERED" ? <button type="button" onClick={() => rearm.mutate(a.alert_id)} className="rounded-md border border-line px-2.5 py-1 text-xs font-medium hover:bg-slate-50">Watch again</button> : null}
                  <button type="button" aria-label={`Delete alert ${a.conditions.map(words).join(" or ")}`} onClick={() => remove.mutate(a.alert_id)} className="rounded-md border border-red-200 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50">Delete</button>
                </span>
              </li>
            ))}
          </ul>
        ) : null}
        {rearm.isError || remove.isError ? <p role="alert" className="text-xs text-red-700">Could not change the alert.</p> : null}
      </div>
    </section>
  );
}
