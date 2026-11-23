import type { Industries } from "@/lib/schemas";

type Measure = { median: number | null; n: number };
export type Tone = "good" | "bad" | "neutral";
/** One industry's figures in the order the table shows them. `buys` is the share of its stocks with an insider buy in 90 days (0-1). */
export type Row = { name: string; stocks: number; pe: Measure; roe: Measure; profit: Measure; revenue: Measure; delivery: Measure; fii: Measure; dii: Measure; buys: number };

const MIN_INDUSTRIES = 5;
/** Each column: which way is better. P/E is the only one where lower is better. */
export const COLUMNS = ["pe", "roe", "profit", "revenue", "delivery", "fii", "dii", "buys"] as const;
export type Col = (typeof COLUMNS)[number];
const HIGHER_IS_BETTER: Record<Col, boolean> = { pe: false, roe: true, profit: true, revenue: true, delivery: true, fii: true, dii: true, buys: true };

export function toRows(groups: Industries["industries"]): Row[] {
  return groups.map((g) => ({
    name: g.name, stocks: g.stocks, pe: g.fundamentals.pe, roe: g.fundamentals.roe, profit: g.fundamentals.profit_growth_ttm, revenue: g.fundamentals.revenue_growth_ttm,
    delivery: g.fundamentals.delivery_vs_avg, fii: g.fundamentals.fii_change, dii: g.fundamentals.dii_change, buys: g.stocks > 0 ? g.fundamentals.insider_buying.stocks / g.stocks : 0,
  }));
}

const value = (r: Row, c: Col): number | null => (c === "buys" ? r.buys : r[c].median);
const quantile = (sorted: number[], q: number) => sorted[Math.floor(q * (sorted.length - 1))] ?? 0;

/** Better third green, worse third red, against the other industries in the same column; neutral when there is too little to compare. */
export function rate(v: number | null, all: number[], higherIsBetter: boolean): Tone {
  if (v === null || all.length < MIN_INDUSTRIES) return "neutral";
  const s = [...all].sort((a, b) => a - b);
  const lo = quantile(s, 1 / 3), hi = quantile(s, 2 / 3);
  if (lo === hi) return "neutral";
  const top = v >= hi, bottom = v <= lo;
  if (top) return higherIsBetter ? "good" : "bad";
  if (bottom) return higherIsBetter ? "bad" : "good";
  return "neutral";
}

export function tone(r: Row, c: Col, rows: Row[]): Tone {
  const all = rows.map((x) => value(x, c)).filter((x): x is number => x !== null);
  return rate(value(r, c), all, HIGHER_IS_BETTER[c]);
}

export function overall(r: Row, rows: Row[]): { score: number; label: "Mostly green" | "Mixed" | "Mostly red" } {
  const score = COLUMNS.reduce((a, c) => a + (tone(r, c, rows) === "good" ? 1 : tone(r, c, rows) === "bad" ? -1 : 0), 0);
  return { score, label: score >= 3 ? "Mostly green" : score <= -3 ? "Mostly red" : "Mixed" };
}

/** A few plain sentences: who is strongest and weakest across the columns, who is cheapest, who has the most insider buying. */
export function summarise(rows: Row[]): string {
  if (rows.length < MIN_INDUSTRIES) return "Too few industries have figures to compare.";
  const ranked = rows.map((r) => ({ r, ...overall(r, rows) })).sort((a, b) => b.score - a.score);
  const names = (xs: typeof ranked) => xs.map((x) => `${x.r.name} (${x.score > 0 ? "+" : ""}${x.score})`).join(", ");
  const pes = rows.filter((r) => r.pe.median !== null).sort((a, b) => (a.pe.median as number) - (b.pe.median as number));
  const buys = [...rows].sort((a, b) => b.buys - a.buys)[0];
  const parts = [`Strongest: ${names(ranked.slice(0, 3))}.`, `Weakest: ${names(ranked.slice(-3).reverse())}.`];
  if (pes[0]) parts.push(`Cheapest on P/E: ${pes[0].name} (${(pes[0].pe.median as number).toFixed(1)}).`);
  if (buys && buys.buys > 0) parts.push(`Most insider buying: ${buys.name} (${Math.round(100 * buys.buys)}% of its stocks).`);
  return parts.join(" ");
}
