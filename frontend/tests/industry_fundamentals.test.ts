import { describe, expect, it } from "vitest";
import { overall, rate, summarise, type Row } from "@/components/market/industryFundamentals";

const m = (median: number | null) => ({ median, n: median === null ? 0 : 20 });
const row = (name: string, o: Partial<Record<string, number | null>> & { buys?: number; stocks?: number }): Row => ({
  name, stocks: o.stocks ?? 10, pe: m(o.pe ?? null), roe: m(o.roe ?? null), profit: m(o.profit ?? null), revenue: m(o.revenue ?? null), delivery: m(o.delivery ?? null), fii: m(o.fii ?? null), dii: m(o.dii ?? null), buys: o.buys ?? 0,
});

describe("rate", () => {
  const vals = [1, 2, 3, 4, 5, 6, 7, 8, 9];
  it("marks the top third good and the bottom third bad when higher is better", () => {
    expect(rate(9, vals, true)).toBe("good");
    expect(rate(1, vals, true)).toBe("bad");
    expect(rate(5, vals, true)).toBe("neutral");
  });
  it("reverses for lower-is-better (a cheap P/E is good)", () => {
    expect(rate(1, vals, false)).toBe("good");
    expect(rate(9, vals, false)).toBe("bad");
  });
  it("is neutral without a value, and with fewer than 5 industries to compare, and when every value is equal", () => {
    expect(rate(null, vals, true)).toBe("neutral");
    expect(rate(9, [1, 9, 5], true)).toBe("neutral");
    expect(rate(3, [3, 3, 3, 3, 3, 3], true)).toBe("neutral");
  });
});

describe("overall and summarise", () => {
  const rows = ["A", "B", "C", "D", "E", "F"].map((n, i) => row(n, { pe: 30 - i * 4, roe: 5 + i * 4, profit: i * 5, revenue: i * 3, delivery: 1 + i * 0.1, fii: i - 3, dii: i - 3, buys: i, stocks: 10 }));
  it("counts greens minus reds over the columns: the best industry is mostly green, the worst mostly red", () => {
    expect(overall(rows[5]!, rows).label).toBe("Mostly green");
    expect(overall(rows[0]!, rows).label).toBe("Mostly red");
    expect(overall(rows[5]!, rows).score).toBeGreaterThan(0);
  });
  it("names the strongest and weakest industries, the cheapest and the one with most insider buying, in plain words", () => {
    const s = summarise(rows);
    expect(s).toMatch(/Strongest: [EF] \(\+8\), [EF] \(\+8\)/); // E and F tie on every column
    expect(s).not.toMatch(/Strongest:[^.]*\bA\b/);
    expect(s).toMatch(/Weakest: [AB] \(-8\), [AB] \(-8\)/);
    expect(s).toContain("Cheapest on P/E: F");
    expect(s).toContain("insider buying: F");
  });
  it("says there is too little to compare when fewer than 5 industries have figures", () => {
    expect(summarise(rows.slice(0, 3))).toMatch(/too few/i);
  });
});
