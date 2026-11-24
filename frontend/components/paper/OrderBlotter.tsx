"use client";

import { Fragment, useState } from "react";
import { AiReviewCard } from "@/components/paper/AiReviewCard";
import { OrderContext } from "@/components/paper/OrderContext";
import { OrderImpact } from "@/components/paper/OrderImpact";
import { StockLink } from "@/components/paper/StockLink";
import { UpcomingNote } from "@/components/paper/UpcomingNote";
import { HoldText } from "@/components/market/HoldCell";
import { NoteChips } from "@/components/market/NoteChips";
import { PriceText } from "@/components/market/LivePrice";
import { RiseText } from "@/components/market/RiseCell";
import { EmptyState } from "@/components/ui/DataTable";
import { Icon } from "@/components/ui/Icon";
import { RelativeTime } from "@/components/ui/Layout";
import { buttonClass } from "@/components/ui/styles";
import { fmtMoney } from "@/lib/formatting";
import { REJECT_REASONS, type OrderImpact as Impact, type PaperOrder } from "@/lib/schemas";
import type { LiveQuote, StockNote } from "@/lib/schemas";
import type { Venue } from "@/lib/venue";

type Rise = Parameters<typeof RiseText>[0]["odds"];
type Hold = Parameters<typeof HoldText>[0]["signal"];
type How = { type: "MARKET" | "LIMIT"; price: string };
type Filter = "ALL" | "BUY" | "SELL";

export type BlotterProps = {
  orders: PaperOrder[];
  quotes: Record<string, LiveQuote>;
  rise: Record<string, Rise>;
  hold: Record<string, Hold>;
  notes: Record<string, StockNote[]>;
  impact: Record<string, Impact> | undefined;
  venue: Venue;
  busy: boolean;
  onApprove: (o: PaperOrder, how?: { order_type: "MARKET" | "LIMIT"; limit_price?: string }) => void;
  onReject: (o: PaperOrder, reason?: string) => void;
  onApproveMany: (orders: PaperOrder[]) => void;
};

const th = "px-3 py-2 text-[11px] font-semibold uppercase tracking-wide text-ink-soft";
const num = "px-3 py-2 text-right tabular-nums whitespace-nowrap";
const rupees = (n: number) => `₹${fmtMoney(String(n), 0)}`;

function Side({ side }: { side: PaperOrder["side"] }) {
  return <span className={`inline-block w-11 rounded px-1.5 py-0.5 text-center text-[11px] font-bold ${side === "BUY" ? "bg-emerald-600 text-white" : "bg-red-600 text-white"}`}>{side}</span>;
}

/**
 * The orders waiting for an answer as a dense blotter: one line per order (side, stock, shares, price, value, live price, signals, time left) with Approve and Reject always in view, a filter by side,
 * tick boxes for answering several at once, and the full story of an order (why, cost and impact, AI review, order type, reason for a no) one click away under its row.
 */
export function OrderBlotter({ orders, quotes, rise, hold, notes, impact, venue, busy, onApprove, onReject, onApproveMany }: BlotterProps) {
  const [filter, setFilter] = useState<Filter>("ALL");
  const [open, setOpen] = useState<Set<string>>(new Set());
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [sure, setSure] = useState(false);
  const [how, setHow] = useState<Record<string, How>>({});
  const [why, setWhy] = useState<Record<string, string>>({});
  const buys = orders.filter((o) => o.side === "BUY").length;
  const sells = orders.length - buys;
  const shown = orders.filter((o) => filter === "ALL" || o.side === filter);
  const chosen = shown.filter((o) => picked.has(o.order_id));
  const target = chosen.length > 0 ? chosen : shown; // nothing ticked: "all shown"
  const flip = (set: Set<string>, id: string) => { const n = new Set(set); if (!n.delete(id)) n.add(id); return n; };
  const limitBad = (o: PaperOrder) => how[o.order_id]?.type === "LIMIT" && !(Number(how[o.order_id]?.price) > 0);
  const approve = (o: PaperOrder) => onApprove(o, how[o.order_id]?.type === "LIMIT" ? { order_type: "LIMIT", limit_price: how[o.order_id]?.price } : undefined);
  const bulkLabel = chosen.length > 0 ? `Approve ${chosen.length} selected at market` : `Approve all ${shown.length} at market`;
  const run = () => { onApproveMany(target); setPicked(new Set()); setSure(false); };

  const seg = (on: boolean) => `px-3 py-1 text-xs font-semibold ${on ? "bg-slate-900 text-white" : "bg-white text-ink-soft hover:bg-slate-50"}`;
  return (
    <div>
      <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-2.5">
        <div role="group" aria-label="Show orders" className="inline-flex overflow-hidden rounded-md border border-line">
          <button type="button" aria-pressed={filter === "ALL"} onClick={() => setFilter("ALL")} className={seg(filter === "ALL")}>All {orders.length}</button>
          <button type="button" aria-pressed={filter === "BUY"} onClick={() => setFilter("BUY")} className={seg(filter === "BUY")}>Buy {buys}</button>
          <button type="button" aria-pressed={filter === "SELL"} onClick={() => setFilter("SELL")} className={seg(filter === "SELL")}>Sell {sells}</button>
        </div>
        <span className="text-xs text-ink-soft">{chosen.length > 0 ? `${chosen.length} selected` : "Tick rows to answer several at once"}</span>
        <div className="ml-auto flex items-center gap-2">
          {sure ? (
            <>
              <span className="text-xs font-medium">{venue === "live" ? <b className="text-red-700">REAL MONEY. </b> : null}Approve {target.length} order{target.length === 1 ? "" : "s"} at market?</span>
              <button type="button" disabled={busy} onClick={run} className={buttonClass("primary", true)}>Confirm</button>
              <button type="button" onClick={() => setSure(false)} className={buttonClass("secondary", true)}>Back</button>
            </>
          ) : (
            <button type="button" disabled={busy || target.length === 0} onClick={() => (venue === "live" ? setSure(true) : run())} className={buttonClass("secondary", true)}>{bulkLabel}</button>
          )}
        </div>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[56rem] text-left text-[13px]">
          <caption className="sr-only">Orders waiting for your answer</caption>
          <thead>
            <tr className="border-b border-line bg-slate-50/70">
              <th scope="col" className="w-8 px-3 py-2">
                <input type="checkbox" aria-label="Select all shown" checked={shown.length > 0 && chosen.length === shown.length} onChange={(e) => setPicked(e.target.checked ? new Set(shown.map((o) => o.order_id)) : new Set())} />
              </th>
              <th scope="col" className={th}>Side</th>
              <th scope="col" className={th}>Stock</th>
              <th scope="col" className={`${th} text-right`}>Shares</th>
              <th scope="col" className={`${th} text-right`}>Price</th>
              <th scope="col" className={`${th} text-right`}>Value</th>
              <th scope="col" className={`${th} text-right`}>Live</th>
              <th scope="col" className={`${th} hidden text-right md:table-cell`}>Rise odds</th>
              <th scope="col" className={`${th} hidden text-right md:table-cell`}>Hold</th>
              <th scope="col" className={`${th} hidden xl:table-cell`}>Signals</th>
              <th scope="col" className={`${th} hidden lg:table-cell`}>Why</th>
              <th scope="col" className={`${th} hidden lg:table-cell`}>Expires</th>
              <th scope="col" className={`${th} text-right`}><span className="sr-only">Answer</span></th>
            </tr>
          </thead>
          <tbody>
            {shown.map((o) => {
              const id = String(o.instrument_id);
              const imp = impact?.[o.order_id];
              const expanded = open.has(o.order_id);
              const edge = o.side === "BUY" ? "border-l-emerald-500" : "border-l-red-500";
              return (
                <Fragment key={o.order_id}>
                  <tr className={`border-b border-line transition-colors hover:bg-slate-50 ${expanded ? "bg-slate-50" : ""}`}>
                    <td className={`border-l-4 ${edge} px-3 py-2`}>
                      <input type="checkbox" aria-label={`Select ${o.side} ${o.symbol}`} checked={picked.has(o.order_id)} onChange={() => setPicked(flip(picked, o.order_id))} />
                    </td>
                    <td className="px-3 py-2"><Side side={o.side} /></td>
                    <td className="px-3 py-2">
                      <div className="flex items-center gap-1.5">
                        <button type="button" aria-expanded={expanded} aria-label={`Details for ${o.symbol}`} onClick={() => setOpen(flip(open, o.order_id))} className="rounded p-0.5 text-ink-soft hover:bg-slate-200">
                          <span className={`block transition-transform ${expanded ? "" : "-rotate-90"}`}><Icon name="chevron" size={14} /></span>
                        </button>
                        <span className="font-semibold"><StockLink symbol={o.symbol} id={o.instrument_id} /></span>
                        {o.upcoming.length > 0 ? <span className="text-amber-600" title={`Announced: ${o.upcoming.map((u) => `${u.kind} ${u.ex_date}`).join(", ")}`} role="img" aria-label="Announced event near"><Icon name="alert" size={14} /></span> : null}
                      </div>
                      <div className="ml-[1.4rem]"><UpcomingNote items={o.upcoming} /></div>
                      <div data-testid="order-strategy" title={o.strategy ?? undefined} className="ml-[1.4rem] max-w-[11rem] truncate text-[11px] text-ink-soft">by {o.strategy || "the strategy"}</div>
                    </td>
                    <td className={num}>{fmtMoney(o.qty, 0)}</td>
                    <td className={num}>₹{fmtMoney(o.ref_price)}</td>
                    <td className={num}>{imp ? rupees(imp.value) : <span className="text-ink-faint">–</span>}</td>
                    <td className={num}><PriceText quote={quotes[id]} /></td>
                    <td className={`${num} hidden md:table-cell`}><RiseText odds={rise[id]} /></td>
                    <td className={`${num} hidden md:table-cell`}><HoldText signal={hold[id]} /></td>
                    <td className="hidden max-w-[16rem] px-3 py-2 xl:table-cell"><NoteChips notes={notes[id]} max={2} /></td>
                    <td className="hidden max-w-[13rem] truncate px-3 py-2 text-ink-soft lg:table-cell" title={o.reason}>{o.reason}</td>
                    <td className="hidden whitespace-nowrap px-3 py-2 text-ink-soft lg:table-cell"><RelativeTime iso={o.expires_at} /></td>
                    <td className="px-3 py-2">
                      <div className="flex items-center justify-end gap-1.5">
                        <select aria-label={`Order type for ${o.symbol}`} value={how[o.order_id]?.type ?? "MARKET"} onChange={(e) => setHow((h) => ({ ...h, [o.order_id]: { type: e.target.value as "MARKET" | "LIMIT", price: h[o.order_id]?.price ?? o.ref_price } }))} className="rounded border border-line bg-white px-1 py-1 text-xs">
                          <option value="MARKET">Market</option>
                          <option value="LIMIT">Limit</option>
                        </select>
                        {how[o.order_id]?.type === "LIMIT" ? <input aria-label={`Limit price for ${o.symbol}`} title={o.tick_size ? `Price step ₹${o.tick_size}: the limit is rounded to the nearest step` : "The limit is rounded to the nearest price step"} placeholder={o.tick_size ? `step ${o.tick_size}` : undefined} inputMode="decimal" value={how[o.order_id]?.price ?? ""} onChange={(e) => setHow((h) => ({ ...h, [o.order_id]: { type: "LIMIT", price: e.target.value } }))} className="w-20 rounded border border-line px-2 py-1 text-right text-xs tabular-nums" /> : null}
                        <button type="button" disabled={busy || limitBad(o)} onClick={() => approve(o)} className={buttonClass("primary", true)} aria-label={`Approve ${o.side} ${o.symbol}`}>Approve</button>
                        <button type="button" disabled={busy} onClick={() => onReject(o, why[o.order_id] || undefined)} className={buttonClass("secondary", true)} aria-label={`Reject ${o.side} ${o.symbol}`}>Reject</button>
                      </div>
                    </td>
                  </tr>
                  {expanded ? (
                    <tr className="border-b border-line bg-slate-50/60">
                      <td colSpan={13} className="px-4 py-3">
                        <div className="grid gap-4 text-xs lg:grid-cols-3">
                          <div className="space-y-1.5">
                            <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-soft">Why this order</p>
                            <p className="text-sm">{o.reason}</p>
                            <p className="text-ink-soft">by {o.strategy || "the strategy"} · proposed <RelativeTime iso={o.created_at} /> · answer by <RelativeTime iso={o.expires_at} /></p>
                            <div className="md:hidden"><RiseText odds={rise[id]} /> · <HoldText signal={hold[id]} /></div>
                            {notes[id]?.length ? <NoteChips notes={notes[id]} max={6} /> : null}
                          </div>
                          <div className="space-y-1.5">
                            <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-soft">Cost and account impact</p>
                            <OrderContext symbol={o.symbol} side={o.side} />
                            <OrderImpact impact={imp} side={o.side} />
                          </div>
                          <div className="space-y-2">
                            <p className="text-[11px] font-semibold uppercase tracking-wide text-ink-soft">AI review (advice only)</p>
                            <AiReviewCard symbol={o.symbol} />
                            <label className="block">
                              <span className="mb-1 block text-[11px] font-semibold uppercase tracking-wide text-ink-soft">If you reject it</span>
                              <select aria-label={`Why not, for ${o.symbol} (optional)`} value={why[o.order_id] ?? ""} onChange={(e) => setWhy((w) => ({ ...w, [o.order_id]: e.target.value }))} className="w-full rounded border border-line bg-white px-2 py-1.5 text-xs">
                                <option value="">Why not? (optional)</option>
                                {REJECT_REASONS.map(([code, label]) => <option key={code} value={code}>{label}</option>)}
                              </select>
                            </label>
                          </div>
                        </div>
                      </td>
                    </tr>
                  ) : null}
                </Fragment>
              );
            })}
          </tbody>
        </table>
        {shown.length === 0 ? <EmptyState icon="tasks" title="Nothing to approve">{orders.length === 0 ? "The strategy decides once a day after the market closes. New proposals appear here." : "No orders on this side."}</EmptyState> : null}
      </div>
    </div>
  );
}
