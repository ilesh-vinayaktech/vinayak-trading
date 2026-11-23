import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SectorDetail } from "@/components/market/SectorDetail";

const per = (v: number, key: "year" | "quarter", label: string, partial = false) => ({ [key]: label, partial, excess: v });
const m = (median: number | null) => ({ median, n: median === null ? 0 : 12 });
const fund = (i: number) => ({ pe: m(30 - i * 4), roe: m(8 + i * 4), profit_growth_ttm: m(i * 3), revenue_growth_ttm: m(i * 2), delivery_vs_avg: m(1 + i * 0.1), fii_change: m(i - 3), dii_change: m(i - 3), promoter_change: m(null), insider_buying: { stocks: i, buys: i } });
const NAMES = ["Aa", "Bb", "Cc", "Dd", "Ee", "PSU bank"];
const ROT = {
  as_of: "2026-11-23", summary: "x", skipped: [],
  industries: NAMES.map((name, i) => ({
    name, symbol: name === "PSU bank" ? "NIFTY PSU BANK" : `NIFTY ${name}`, stocks: 12, rank: 6 - i, rank_before: 6 - i + (i === 5 ? 3 : 0), rs: { m1: i, m3: i - 1, m6: i * 2 - 3, m12: i * 4 - 8 }, trend: i - 1, phase: i === 5 ? "Strong" : "Weak", above_200: 70,
    quarters: [per(12, "quarter", "2026Q1"), per(-6, "quarter", "2026Q2", true)], years: [per(20, "year", "2025"), per(-8, "year", "2026", true)], ahead_years: i === 5 ? 4 : 1, counted_years: 5,
  })),
};
const INSIDE = { as_of: "2026-11-23", industries: NAMES.map((name, i) => ({ name, symbol: name === "PSU bank" ? "NIFTY PSU BANK" : `NIFTY ${name}`, stocks: 12, above_50: 80, above_200: 70, up_today: 60, up_today_basis: "live", median_1m: 3, avg_score: 55, scored: 12, top: ["X"], live_change: null, live_up: 0, live_down: 0, fundamentals: fund(i) })) };
const backend = () => vi.stubGlobal("fetch", async (u: string) => new Response(JSON.stringify(String(u).includes("rotation") ? ROT : INSIDE), { status: 200 }));
const mount = (symbol: string) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><SectorDetail symbol={symbol} /></QueryClientProvider>);
afterEach(() => vi.unstubAllGlobals());

describe("SectorDetail on a sector's own page", () => {
  it("says in plain words where the sector stands and how its stocks compare with the other sectors", async () => {
    backend();
    mount("NIFTY PSU BANK");
    const s = await screen.findByTestId("sector-sentence");
    expect(s).toHaveTextContent("PSU bank is Strong: ahead of the market over 6 months (+7.0 points) and over the last 3 (+4.0).");
    expect(s).toHaveTextContent("Ranked 1 of 6 sectors by 6-month strength, up 3 in 3 months.");
    expect(s).toHaveTextContent("Ahead of the market in 4 of the last 5 years.");
    expect(s).toHaveTextContent(/Its stocks read mostly green against other sectors: better than most sectors on P\/E \(cheaper is better\), ROE, profit growth/);
  });

  it("colours the year and quarter history and each fundamentals figure against the other sectors", async () => {
    backend();
    mount("NIFTY PSU BANK");
    await screen.findByTestId("sector-sentence");
    expect(screen.getByLabelText("Years").querySelector(".bg-emerald-300")).not.toBeNull(); // 2025: +20 points
    expect(screen.getByLabelText("Quarters").querySelectorAll(".bg-emerald-300, .bg-emerald-200").length).toBeGreaterThan(0);
    expect(screen.getByText("Mostly green (+8)")).toBeInTheDocument();
    expect(screen.getByText("ROE").parentElement?.className).toContain("bg-emerald-100");
    expect(screen.getByText("P/E (cheaper is better)").parentElement?.className).toContain("bg-emerald-100"); // the lowest P/E in the group
    expect(screen.getByText(/70% of its stocks above their 200-day average/)).toBeInTheDocument();
  });

  it("shows nothing on the page of an index that is not one of the sectors", async () => {
    backend();
    const { container } = mount("NIFTY 50");
    await vi.waitFor(() => expect(container.querySelector("[data-testid]")).toBeNull());
    await new Promise((r) => setTimeout(r, 30));
    expect(container).toBeEmptyDOMElement();
  });

  it("shows nothing when the data cannot load", async () => {
    vi.stubGlobal("fetch", async () => new Response("{}", { status: 500 }));
    const { container } = mount("NIFTY PSU BANK");
    await new Promise((r) => setTimeout(r, 30));
    expect(container).toBeEmptyDOMElement();
  });
});
