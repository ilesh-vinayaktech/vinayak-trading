"use client";

import { HOLD_HEADER, HoldText, useHoldSignal } from "@/components/market/HoldCell";
import { NoteChips, useNotes } from "@/components/market/NoteChips";
import { RISE_HEADER, RiseText, useRiseOdds } from "@/components/market/RiseCell";
import { Panel } from "@/components/ui/Layout";

/** The signals we already compute for one stock, side by side, so agreement and disagreement show at a glance. */
export function SignalsGlance({ instrumentId }: { instrumentId: number }) {
  const k = String(instrumentId);
  const rise = useRiseOdds([instrumentId])[k];
  const hold = useHoldSignal([instrumentId])[k];
  const notes = useNotes([instrumentId])[k];
  return (
    <Panel title="Signals at a glance">
      <dl className="grid gap-3 px-5 py-4 text-sm sm:grid-cols-3">
        <div><dt className="text-xs text-ink-soft">{RISE_HEADER}</dt><dd><RiseText odds={rise} /></dd></div>
        <div><dt className="text-xs text-ink-soft">{HOLD_HEADER}</dt><dd><HoldText signal={hold} /></dd></div>
        <div><dt className="text-xs text-ink-soft">Notes</dt><dd><NoteChips notes={notes} /></dd></div>
      </dl>
    </Panel>
  );
}
