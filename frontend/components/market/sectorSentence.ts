import type { Col, Tone } from "@/components/market/industryFundamentals";
import type { Rotation } from "@/lib/schemas";

type Group = Rotation["industries"][number];
const pts = (v: number | null) => (v === null ? "n/a" : `${v > 0 ? "+" : ""}${v.toFixed(1)}`);
export const COLUMN_LABEL: Record<Col, string> = { pe: "P/E (cheaper is better)", roe: "ROE", profit: "profit growth", revenue: "revenue growth", delivery: "delivery", fii: "FII buying", dii: "DII buying", buys: "insider buying" };

/** One short paragraph about a sector, from its rotation figures and, where known, how its fundamentals compare with the other sectors. Plain words, nothing the figures do not say. */
export function sectorSentence(g: Group, total: number, tones: Record<Col, Tone> | null, overallLabel: string | null): string {
  const six = pts(g.rs.m6), three = pts(g.rs.m3);
  const phase = {
    Strong: `ahead of the market over 6 months (${six} points) and over the last 3 (${three})`,
    Fading: `ahead of the market over 6 months (${six} points) but behind over the last 3 (${three})`,
    Recovering: `behind the market over 6 months (${six} points) but ahead over the last 3 (${three})`,
    Weak: `behind the market over 6 months (${six} points) and over the last 3 (${three})`,
  }[g.phase];
  const parts = [`${g.name} is ${g.phase}: ${phase}.`];
  const move = g.rank_before === null || g.rank_before === g.rank ? "" : g.rank_before > g.rank ? `, up ${g.rank_before - g.rank} in 3 months` : `, down ${g.rank - g.rank_before} in 3 months`;
  parts.push(`Ranked ${g.rank} of ${total} sectors by 6-month strength${move}.`);
  if (g.counted_years > 0) parts.push(`Ahead of the market in ${g.ahead_years} of the last ${g.counted_years} years.`);
  if (tones && overallLabel) {
    const cols = Object.keys(tones) as Col[];
    const good = cols.filter((c) => tones[c] === "good").map((c) => COLUMN_LABEL[c]);
    const bad = cols.filter((c) => tones[c] === "bad").map((c) => COLUMN_LABEL[c]);
    const tail = [good.length ? `better than most sectors on ${good.join(", ")}` : "", bad.length ? `worse on ${bad.join(", ")}` : ""].filter(Boolean).join("; ");
    parts.push(`Its stocks read ${overallLabel.toLowerCase()} against other sectors${tail ? `: ${tail}` : ""}.`);
  }
  return parts.join(" ");
}
