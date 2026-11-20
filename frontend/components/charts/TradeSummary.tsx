import type { SignalDay } from "@/lib/schemas";

export type Trade = NonNullable<SignalDay["trade"]>;

const rupees = (s: string) => {
  const n = Number(s);
  return `${n < 0 ? "-" : ""}₹${Math.abs(n).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
};
const signed = (s: string) => (Number(s) > 0 ? `+${rupees(s)}` : rupees(s));
const tone = (s: string | null) => (s === null ? "text-slate-700" : Number(s) > 0 ? "text-emerald-700" : Number(s) < 0 ? "text-red-700" : "text-slate-700");

/** What the round trip a BUY or SELL belongs to would have made, for the fixed share count the server uses: entry and exit (or the close it is marked at
 * while still held), gross, the broker's charges and slippage, and the net. Shown on the chart's hover card; research, not advice. */
export function TradeSummary({ t }: { t: Trade }) {
  if (t.status === "pending_entry") {
    return (
      <div data-testid="trade-summary" className="mt-1.5 border-t border-slate-200 pt-1.5 text-slate-600">
        Trade of {t.qty} shares: buys at the next open, so there is no fill yet.
      </div>
    );
  }
  const exit =
    t.status === "closed"
      ? `sold ${t.exit_day} at ${t.exit_price ? rupees(t.exit_price) : "–"}`
      : t.status === "pending_exit"
        ? `sells at the next open; valued at the close of ${t.mark_day} (${t.exit_price ? rupees(t.exit_price) : "–"})`
        : `still held; valued at the close of ${t.mark_day} (${t.exit_price ? rupees(t.exit_price) : "–"})`;
  const result = t.net ?? t.gross;
  return (
    <div data-testid="trade-summary" className="mt-1.5 border-t border-slate-200 pt-1.5">
      <div className="font-medium text-slate-800">
        Trade of {t.qty} shares{t.status === "closed" ? "" : " (open)"}
      </div>
      <div className="text-slate-600">
        Bought {t.entry_day} at {t.entry_price ? rupees(t.entry_price) : "–"}, {exit}
      </div>
      <dl className="mt-1 grid grid-cols-[auto_auto] gap-x-3 gap-y-0.5 font-mono">
        <dt className="text-slate-500">Gross</dt>
        <dd className={`text-right ${tone(t.gross)}`}>{t.gross ? signed(t.gross) : "–"}</dd>
        <dt className="text-slate-500">Charges</dt>
        <dd className="text-right text-slate-700">{t.charges ? rupees(t.charges) : "unknown"}</dd>
        <dt className="text-slate-500">Slippage</dt>
        <dd className="text-right text-slate-700">{t.slippage ? rupees(t.slippage) : "–"}</dd>
        <dt className="font-sans font-medium text-slate-700">Net</dt>
        <dd className={`text-right font-semibold ${tone(t.net)}`} data-testid="trade-net">
          {t.net ? `${signed(t.net)}${t.return_pct ? ` (${Number(t.return_pct) > 0 ? "+" : ""}${t.return_pct}%)` : ""}` : "–"}
        </dd>
      </dl>
      {t.net === null && result !== null ? (
        <div className="mt-0.5 text-slate-500">No cost schedule covers these dates, so the net is not worked out.</div>
      ) : null}
      {t.status !== "closed" ? <div className="mt-0.5 text-slate-500">The exit charges are an estimate until it is sold.</div> : null}
    </div>
  );
}
