import { describe, expect, it } from "vitest";
import type { Col, Tone } from "@/components/market/industryFundamentals";
import { sectorSentence } from "@/components/market/sectorSentence";
import type { Rotation } from "@/lib/schemas";

const g = (over: Partial<Rotation["industries"][number]> = {}): Rotation["industries"][number] => ({
  name: "PSU bank", symbol: "NIFTY PSU BANK", stocks: 12, rank: 2, rank_before: 5, rs: { m1: 1, m3: 3.4, m6: 6.1, m12: 12 }, trend: 3.4, phase: "Strong", above_200: 70,
  quarters: [], years: [], ahead_years: 3, counted_years: 5, ...over,
});
const tones = (over: Partial<Record<Col, Tone>> = {}): Record<Col, Tone> => ({ pe: "neutral", roe: "neutral", profit: "neutral", revenue: "neutral", delivery: "neutral", fii: "neutral", dii: "neutral", buys: "neutral", ...over });

describe("sectorSentence", () => {
  it("states the phase with the 6 and 3 month figures, the rank and its move, and the years ahead", () => {
    const s = sectorSentence(g(), 20, null, null);
    expect(s).toContain("PSU bank is Strong: ahead of the market over 6 months (+6.1 points) and over the last 3 (+3.4).");
    expect(s).toContain("Ranked 2 of 20 sectors by 6-month strength, up 3 in 3 months.");
    expect(s).toContain("Ahead of the market in 3 of the last 5 years.");
  });
  it("words each phase differently and keeps minus signs", () => {
    expect(sectorSentence(g({ phase: "Fading", rs: { m1: 0, m3: -2, m6: 5, m12: 0 } }), 20, null, null)).toContain("but behind over the last 3 (-2.0)");
    expect(sectorSentence(g({ phase: "Recovering", rs: { m1: 0, m3: 2, m6: -5, m12: 0 } }), 20, null, null)).toContain("behind the market over 6 months (-5.0 points) but ahead over the last 3 (+2.0)");
    expect(sectorSentence(g({ phase: "Weak", rs: { m1: 0, m3: -2, m6: -5, m12: 0 } }), 20, null, null)).toContain("behind the market over 6 months (-5.0 points) and over the last 3 (-2.0)");
  });
  it("says down, same or nothing about the rank move, and leaves out the years when there are none", () => {
    expect(sectorSentence(g({ rank: 6, rank_before: 4 }), 20, null, null)).toContain("down 2 in 3 months");
    expect(sectorSentence(g({ rank_before: 2 }), 20, null, null)).toContain("by 6-month strength.");
    expect(sectorSentence(g({ rank_before: null }), 20, null, null)).toContain("by 6-month strength.");
    expect(sectorSentence(g({ counted_years: 0, ahead_years: 0 }), 20, null, null)).not.toContain("years");
  });
  it("adds how the stocks inside compare: better and worse columns, in plain words", () => {
    const s = sectorSentence(g(), 20, tones({ roe: "good", profit: "good", pe: "bad" }), "Mostly green");
    expect(s).toContain("Its stocks read mostly green against other sectors: better than most sectors on ROE, profit growth; worse on P/E (cheaper is better).");
    expect(sectorSentence(g(), 20, tones(), "Mixed")).toContain("Its stocks read mixed against other sectors.");
  });
});
