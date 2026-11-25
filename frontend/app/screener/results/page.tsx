"use client";

import { HeartButton } from "@/components/market/HeartButton";
import { PriceCell, PriceText, useLiveQuotes } from "@/components/market/LivePrice";
import { RISE_HEADER, RISE_HELP, RiseCell, RiseText, useRiseOdds } from "@/components/market/RiseCell";
import { HOLD_HEADER, HOLD_HELP, HoldCell, HoldText, useHoldSignal } from "@/components/market/HoldCell";
import { NOTE_LIMIT, NoteChips, useNotes } from "@/components/market/NoteChips";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useMemo } from "react";
import { PageHeader } from "@/components/layout/PageHeader";
import { Alert } from "@/components/ui/Alert";
import { EmptyState, Skeleton } from "@/components/ui/DataTable";
import { Panel } from "@/components/ui/Layout";
import { buttonClass } from "@/components/ui/styles";
import { ApiError, api } from "@/lib/api/client";
import { useNarrow } from "@/lib/useNarrow";
import { BASE_COLS, builderHref, decodeScreen, encodeScreen, fmt, resultsHref, type Screen } from "@/lib/screener";

const OPS: Record<string, string> = { gt: ">", gte: "≥", lt: "<", lte: "≤", eq: "=", ne: "≠", between: "between" };

function Results({ screen }: { screen: Screen }) {
  const router = useRouter();
  const narrow = useNarrow();
  const meta = useQuery({ queryKey: ["screener-meta"], queryFn: api.screenerMeta, staleTime: Infinity });
  const key = encodeScreen(screen);
  const run = useQuery({
    queryKey: ["screener-run", key],
    queryFn: () => api.runScreener({ conditions: screen.conditions, match: screen.match, sort: screen.sort, descending: screen.descending }),
    staleTime: 5 * 60_000,
    retry: false,
  });
  const rows = run.data?.rows ?? [];
  const ids = rows.map((r) => Number(r.instrument_id));
  const quotes = useLiveQuotes(ids);
  const rise = useRiseOdds(ids);
  const hold = useHoldSignal(ids);
  const notes = useNotes(ids);
  const byKey = useMemo(() => new Map((meta.data?.fields ?? []).map((f) => [f.key, f])), [meta.data]);
  const cols = useMemo(() => [...new Set([...BASE_COLS, ...screen.conditions.map((c) => c.field), ...(screen.sort ? [screen.sort] : [])])].filter((k) => byKey.has(k)), [screen, byKey]);
  const words = screen.conditions.map((c) => `${byKey.get(c.field)?.label ?? c.field} ${OPS[c.op] ?? c.op} ${Array.isArray(c.value) ? c.value.join(" and ") : String(c.value)}`);
  const sortBy = (k: string) => router.replace(resultsHref({ ...screen, sort: k, descending: screen.sort === k ? !screen.descending : true }));
  const err = run.error instanceof ApiError ? run.error.message : run.error ? "Could not run the screen." : null;
  return (
    <div className="space-y-6">
      <Panel title="The screen">
        <div className="flex flex-wrap items-center justify-between gap-3 p-5">
          <p className="max-w-3xl text-sm text-ink-soft" data-testid="screen-words">
            {words.length === 0 ? "No conditions: every listed stock." : `Stocks where ${words.join(screen.match === "all" ? ", and " : ", or ")}.`}
          </p>
          <Link href={builderHref(screen)} className={buttonClass("secondary")}>← Edit this screen</Link>
        </div>
      </Panel>
      {run.isLoading ? (
        <Panel>
          <div className="flex items-center gap-3 p-5 text-sm text-ink-soft" role="status">
            <span className="h-4 w-4 animate-spin rounded-full border-2 border-line border-t-brand" aria-hidden />
            Running screen across all listed stocks…
          </div>
          <Skeleton className="mx-5 mb-5 h-40" />
        </Panel>
      ) : null}
      {err ? <Alert tone="error">{err}</Alert> : null}
      {run.data ? (
        <Panel title={`${run.data.total} stock${run.data.total === 1 ? "" : "s"} match${rows.length < run.data.total ? ` (showing ${rows.length})` : ""}`}>
          {rows.length === 0 ? (
            <EmptyState title="Nothing matches">Loosen a condition. A stock with no figure for a field never matches a condition on it.</EmptyState>
          ) : narrow ? (
            <div>
              <div className="flex items-center gap-2 border-b border-line p-4">
                <select aria-label="Sort by" value={screen.sort ?? ""} onChange={(e) => sortBy(e.target.value)} className="h-11 min-w-0 flex-1 rounded-lg border border-line bg-white px-3 text-sm">
                  {screen.sort ? null : <option value="">Sort by…</option>}
                  {cols.map((k) => <option key={k} value={k}>{byKey.get(k)?.label}</option>)}
                </select>
                <button type="button" aria-label={screen.descending ? "Highest first: tap for lowest first" : "Lowest first: tap for highest first"} disabled={!screen.sort} onClick={() => screen.sort && sortBy(screen.sort)} className={`${buttonClass("secondary")} h-11 w-11 shrink-0 px-0`}>{screen.descending ? "↓" : "↑"}</button>
              </div>
              <ul aria-label="Screen results" className="divide-y divide-line">
                {rows.map((r) => (
                  <li key={String(r.instrument_id)} className="space-y-2 p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <HeartButton symbol={String(r.symbol)} id={Number(r.instrument_id)} /> <Link href={`/data/instruments?id=${r.instrument_id}`} className="text-base font-medium text-brand hover:underline">{r.symbol}</Link>
                        <span className="block truncate text-xs text-ink-soft">{r.name}</span>
                      </div>
                      <PriceText quote={quotes[String(r.instrument_id)]} />
                    </div>
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs"><RiseText odds={rise[String(r.instrument_id)]} /><HoldText signal={hold[String(r.instrument_id)]} /></div>
                    <NoteChips notes={notes[String(r.instrument_id)]} max={2} />
                    <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
                      {cols.map((k) => (
                        <div key={k}>
                          <dt className="text-ink-soft">{byKey.get(k)?.label}</dt>
                          <dd className="tabular-nums">{fmt(r[k], byKey.get(k)?.unit ?? "x")}</dd>
                        </div>
                      ))}
                    </dl>
                  </li>
                ))}
              </ul>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-sm">
                <caption className="sr-only">Screen results</caption>
                <thead>
                  <tr className="border-b border-line text-xs uppercase tracking-wide text-ink-soft">
                    <th scope="col" className="px-5 py-2 font-medium">Stock</th>
                    <th scope="col" className="px-5 py-2 text-right font-medium">Price</th>
                    <th scope="col" className="px-5 py-2 text-right font-medium" title={RISE_HELP}>{RISE_HEADER}</th>
                    <th scope="col" className="px-5 py-2 text-right font-medium" title={HOLD_HELP}>{HOLD_HEADER}</th>
                    <th scope="col" className="px-5 py-2 font-medium" title={`Notes are worked out for the first ${NOTE_LIMIT} stocks of a result`}>Notes</th>
                    {cols.map((k) => (
                      <th key={k} scope="col" className="px-5 py-2 text-right font-medium" aria-sort={screen.sort === k ? (screen.descending ? "descending" : "ascending") : undefined}>
                        <button type="button" onClick={() => sortBy(k)} className="uppercase hover:text-ink">
                          {byKey.get(k)?.label}
                          {screen.sort === k ? (screen.descending ? " ↓" : " ↑") : ""}
                        </button>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {rows.map((r) => (
                    <tr key={String(r.instrument_id)} className="hover:bg-slate-50">
                      <td className="px-5 py-2">
                        <HeartButton symbol={String(r.symbol)} id={Number(r.instrument_id)} /> <Link href={`/data/instruments?id=${r.instrument_id}`} className="font-medium text-brand hover:underline">{r.symbol}</Link>
                        <span className="block max-w-56 truncate text-xs text-ink-soft">{r.name}</span>
                      </td>
                      <PriceCell quote={quotes[String(r.instrument_id)]} />
                      <RiseCell odds={rise[String(r.instrument_id)]} />
                      <HoldCell signal={hold[String(r.instrument_id)]} />
                      <td className="px-5 py-2"><NoteChips notes={notes[String(r.instrument_id)]} max={2} /></td>
                      {cols.map((k) => (
                        <td key={k} className="px-5 py-2 text-right tabular-nums">{fmt(r[k], byKey.get(k)?.unit ?? "x")}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Panel>
      ) : null}
    </div>
  );
}

function Page() {
  const screen = decodeScreen(useSearchParams().get("screen"));
  return (
    <>
      <PageHeader title="Screen results" subtitle="Every stock that matches, with live prices. Screens are rules of thumb for finding candidates to research, not advice." />
      {screen ? (
        <Results screen={screen} />
      ) : (
        <Panel>
          <EmptyState title="No screen to show">
            Pick a ready-made screen or build your own, then run it. <Link href="/screener" className="font-medium text-brand hover:underline">Go to the screener</Link>
          </EmptyState>
        </Panel>
      )}
    </>
  );
}

export default function ScreenerResultsPage() {
  return <Suspense fallback={null}><Page /></Suspense>;
}
