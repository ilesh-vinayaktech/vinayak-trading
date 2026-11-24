"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, api } from "@/lib/api/client";
import { buttonClass } from "@/components/ui/styles";
import type { AiRecord } from "@/lib/schemas";

const TONE = { up: "bg-emerald-50 text-emerald-700", down: "bg-red-50 text-red-700", sideways: "bg-slate-100 text-slate-700" } as const;
const WORD = { up: "Rise", down: "Fall", sideways: "Sideways" } as const;

function Record({ r }: { r: AiRecord }) {
  if (r.unproven) return <div>Unproven: {r.scored} of {r.needed} calls scored so far{r.hit_rate_pct !== null ? ` (${r.hits} right)` : ""}. Treat the confidence as the model&apos;s own figure, not a probability.</div>;
  return <div>Record: {r.hits} of {r.scored} calls right ({r.hit_rate_pct?.toFixed(0)}%). {r.by_confidence.filter((b) => b.scored > 0).map((b) => `${b.label}: ${b.hits}/${b.scored}`).join(" · ")}</div>;
}

function useAiReview(symbol: string) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["ai-review", symbol], queryFn: () => api.aiReview(symbol), staleTime: 60_000 });
  const ask = useMutation({ mutationFn: () => api.aiAsk(symbol), onSuccess: () => qc.invalidateQueries({ queryKey: ["ai-review", symbol] }) });
  const err = ask.error ? (ask.error instanceof ApiError ? ask.error.message : "The AI review failed. Try again.") : null;
  return { q, ask, err };
}

/** The ask button for places where the decision is made (the orders table): the answer shows in the AiReviewCard (same cache) beside the stock. Gone once the stock has today's review. */
export function AiReviewButton({ symbol }: { symbol: string }) {
  const { q, ask, err } = useAiReview(symbol);
  if (!q.data?.enabled || q.data.review) return null;
  return (
    <>
      <button type="button" disabled={ask.isPending} onClick={() => ask.mutate()} className={buttonClass("secondary", true)} aria-label={`AI review of ${symbol}`}>{ask.isPending ? "Asking the AI (about 15 s)…" : "AI review"}</button>
      {err ? <span role="alert" className="w-full text-right text-xs text-amber-700">{err}</span> : null}
    </>
  );
}

/** The model's read of one stock (public market data only, never your holdings): asked on request, kept for the day, scored after 5 sessions. Advice only: it never approves or blocks an order. */
export function AiReviewCard({ symbol, withButton = true }: { symbol: string; withButton?: boolean }) {
  const [open, setOpen] = useState(false);
  const { q, ask, err } = useAiReview(symbol);
  if (!q.data?.enabled) return null;
  const r = q.data.review;
  return (
    <div className="mt-1 text-xs font-normal text-ink-soft" data-testid="ai-review">
      {r ? (
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`rounded px-1.5 py-0.5 font-semibold ${TONE[r.direction]}`}>AI: {WORD[r.direction]} in {r.horizon_days} sessions</span>
            <span title="The model's own percentages for the three outcomes (they add up to 100). They are kept so we can check them later; they are not calibrated probabilities.">{r.probs ? (["down", "sideways", "up"] as const).map((k) => `${WORD[k]} ${r.probs?.[k]}%`).join(" · ") : `confidence ${Math.round(r.confidence)}`}</span>
            <button type="button" className="underline" aria-expanded={open} onClick={() => setOpen((v) => !v)}>{open ? "hide" : "why"}</button>
          </div>
          <div>{r.summary}</div>
          {open ? (
            <div className="space-y-1">
              {([["For", r.reasons], ["Against", r.risks], ["Would change its mind", r.would_change_mind]] as const).map(([h, xs]) => xs.length ? <div key={h}><span className="font-medium">{h}:</span><ul className="list-disc pl-4">{xs.map((x) => <li key={x}>{x}</li>)}</ul></div> : null)}
              {q.data.record ? <Record r={q.data.record} /> : null}
              <div>From the {r.as_of} close. Advice only.</div>
            </div>
          ) : null}
        </div>
      ) : withButton ? (
        <button type="button" className={buttonClass("secondary", true)} disabled={ask.isPending} onClick={() => ask.mutate()}>{ask.isPending ? "Asking the AI (about 15 s)…" : "AI review"}</button>
      ) : null}
      {err && withButton ? <div role="alert" className="text-amber-700">{err}</div> : null}
    </div>
  );
}
