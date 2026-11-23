"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { PageHeader } from "@/components/layout/PageHeader";
import { STAGE_LABEL, StageDialog } from "@/components/strategies/StageDialog";
import { DefinitionsPanel } from "@/components/strategies/DefinitionsPanel";
import { StrategyDialog } from "@/components/strategies/StrategyDialog";
import { Alert } from "@/components/ui/Alert";
import { DataTable, EmptyState, type Column } from "@/components/ui/DataTable";
import { Panel, StatusPill } from "@/components/ui/Layout";
import { buttonClass } from "@/components/ui/styles";
import { useToast } from "@/components/ui/Toast";
import { ConfirmButton } from "@/components/users/ConfirmButton";
import { ApiError, api } from "@/lib/api/client";
import type { Strategies, StrategyConfig } from "@/lib/schemas";

const message = (e: unknown) => (e instanceof ApiError ? e.message : "Something went wrong. Try again.");
const rules = (s: StrategyConfig) => {
  const p = s.params;
  return s.definition
    ? `JSON strategy ${s.definition.strategy_id} v${s.definition.version} (registered, not editable): ${s.definition.description}`
    : s.screen
    ? `Screener: ${s.screen.screen.conditions.length} condition${s.screen.screen.conditions.length === 1 ? "" : "s"}, ranked by ${s.screen.screen.sort}, up to ${p.max_positions} stocks`
    : s.strategy_id === "rise_tilt"
      ? "Rise odds basket v1 (frozen): weekly, the stocks ranked 95 or more by the rise-odds model, kept while ranked 80 or more · equal weight · about Rs 20 lakh of paper cash recommended (about 70 stocks held)"
    : s.strategy_id === "breakout_ride"
      ? `Breakout ride v1 (frozen): any stock closing above its highest close of the last 20 sessions · hold until a strong sell signal · 20-session cooldown · up to ${p.max_positions} stocks`
      : s.strategy_id === "trend_ride"
      ? `Trend ride: strong stocks at a fresh ${p.breakout}-day high · within ${p.near_high}% of the 1-year high · hold until a strong sell signal · ${p.cooldown}-session cooldown · up to ${p.max_positions} stocks`
      : `Strong stocks in an uptrend of ${p.trend_sma} days · buy a dip (RSI < ${p.entry_rsi}) · hold until a strong sell signal · up to ${p.max_positions} stocks`;
};

export default function StrategiesPage() {
  const qc = useQueryClient();
  const toast = useToast();
  const q = useQuery({ queryKey: ["strategies"], queryFn: api.strategies });
  const [editing, setEditing] = useState<StrategyConfig | "new" | null>(null);
  const [staging, setStaging] = useState<StrategyConfig | null>(null);
  const done = (text: string) => {
    void qc.invalidateQueries({ queryKey: ["strategies"] });
    void qc.invalidateQueries({ queryKey: ["paper"] });
    toast.success(text);
  };
  const use = useMutation({ mutationFn: (id: string) => api.useStrategy(id), onSuccess: () => done("Your trading account now uses this strategy.") });
  const hide = useMutation({ mutationFn: (v: { id: string; hidden: boolean }) => api.setStrategyHidden(v.id, v.hidden), onSuccess: (_d, v) => done(v.hidden ? "Hidden: it is out of the chart dropdown and the paper-trading picker, and still saved." : "Shown again.") });
  const remove = useMutation({ mutationFn: (id: string) => api.deleteStrategy(id), onSuccess: () => done("Strategy deleted.") });
  const options = q.data?.options as Strategies["options"] | undefined;
  const err = use.error ?? remove.error ?? hide.error;
  const columns: Column<StrategyConfig>[] = [
    { key: "name", header: "Name", cell: (s) => <span className={`font-medium ${s.hidden ? "text-ink-soft" : ""}`}>{s.name}{s.hidden ? <span className="ml-2"><StatusPill tone="neutral">Hidden</StatusPill></span> : null}</span> },
    { key: "on", header: "Trades", cell: (s) => s.screen ? `${s.screen.segments.join(" + ")} caps` : `${options?.universes.find((u) => u.key === s.universe)?.label ?? s.universe}, ${s.max_instruments ? `top ${s.max_instruments} stocks` : "all stocks"}` },
    { key: "rules", header: "Rules", hideBelow: "md", cell: (s) => <span className="text-ink-soft">{rules(s)}</span> },
    { key: "stage", header: "Stage", cell: (s) => <StatusPill tone={s.stage === "LIVE" ? "bad" : s.stage === "PAPER" ? "info" : "neutral"}>{STAGE_LABEL[s.stage]}</StatusPill> },
    { key: "used", header: "Trading account", cell: (s) => (s.in_use ? <StatusPill tone="good">In use</StatusPill> : <span className="text-ink-soft">Not used</span>) },
    {
      key: "actions",
      header: "",
      className: "text-right",
      cell: (s) => (
        <span className="inline-flex flex-wrap justify-end gap-2">
          {!s.screen && !s.definition ? <button type="button" onClick={() => setEditing(s)} className={buttonClass("secondary")}>Change</button> : null}
          <button type="button" onClick={() => setStaging(s)} className={buttonClass("secondary")}>Stage</button>
          {!s.in_use && !s.hidden ? <button type="button" onClick={() => use.mutate(s.config_id)} disabled={use.isPending} className={buttonClass("secondary")}>Use in my trading account</button> : null}
          {s.hidden || !s.in_use ? <button type="button" onClick={() => hide.mutate({ id: s.config_id, hidden: !s.hidden })} disabled={hide.isPending} aria-label={`${s.hidden ? "Show" : "Hide"} ${s.name}`} className={buttonClass("secondary")}>{s.hidden ? "Show" : "Hide"}</button> : null}
          {!s.in_use ? <ConfirmButton tone="danger" question={`Delete ${s.name}?`} confirmLabel="Delete" onConfirm={() => remove.mutate(s.config_id)}>Delete</ConfirmButton> : null}
        </span>
      ),
    },
  ];
  return (
    <div className="space-y-6">
      <PageHeader
        title="Strategies"
        subtitle="Save named sets of choices: which stocks, how many, and the rules. Your trading account runs the one you pick."
        actions={options ? <button type="button" onClick={() => setEditing("new")} className={buttonClass("primary")}>New strategy</button> : undefined}
      />
      <Alert tone="warn" title="Unvalidated research">
        None of these strategies has passed validation. They show whether the plumbing works, not that a strategy makes money.
      </Alert>
      {q.isError ? <Alert tone="error" title="Could not load your strategies">Try again in a moment.</Alert> : null}
      {err ? <Alert tone="error">{message(err)}</Alert> : null}
      <Panel title="Your strategies">
        <DataTable
          caption="Your strategies"
          columns={columns}
          rows={q.data?.strategies}
          rowKey={(s) => s.config_id}
          loading={q.isLoading}
          empty={<EmptyState icon="flask" title="No strategies yet">Create one to choose the stocks and rules, then give it to your trading account.</EmptyState>}
        />
      </Panel>
      <DefinitionsPanel canRun />
      {staging ? <StageDialog key={staging.config_id} strategy={staging} onClose={() => setStaging(null)} /> : null}
      {editing && options ? <StrategyDialog key={editing === "new" ? "new" : editing.config_id} open onClose={() => setEditing(null)} options={options} strategy={editing === "new" ? undefined : editing} /> : null}
    </div>
  );
}
