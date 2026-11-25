"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Icon } from "@/components/ui/Icon";
import { ApiError, api } from "@/lib/api/client";

/** The heart beside a stock: filled when it is on your watchlist, one click adds or removes it. Every heart on a page shares one watchlist request. */
export function HeartButton({ symbol, id }: { symbol: string; id: number }) {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: ["watchlist"], queryFn: api.watchlist, staleTime: 60_000, retry: false });
  const on = !!list.data?.items.some((w) => w.instrument_id === id);
  const toggle = useMutation({
    mutationFn: () => (on ? api.watchRemove(id) : api.watchAdd(symbol)),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["watchlist"] }),
  });
  if (!list.data) return null; // no list, no heart: a button that cannot say whether the stock is watched would mislead
  const label = on ? `Remove ${symbol} from watchlist` : `Add ${symbol} to watchlist`;
  const failed = toggle.error instanceof ApiError ? toggle.error.message : toggle.isError ? "Could not change the watchlist." : null;
  return (
    <>
      <button type="button" aria-pressed={on} aria-label={label} title={failed ?? label} disabled={toggle.isPending} onClick={(e) => { e.preventDefault(); e.stopPropagation(); toggle.mutate(); }} className={`inline-flex shrink-0 rounded p-0.5 align-middle hover:bg-slate-100 disabled:opacity-50 ${on ? "text-red-600 [&_path]:fill-current" : "text-slate-400 hover:text-red-600"}`}>
        <Icon name="heart" size={15} />
      </button>
      {failed ? <span role="alert" className="ml-1 text-xs font-normal text-red-700">{failed}</span> : null}
    </>
  );
}
