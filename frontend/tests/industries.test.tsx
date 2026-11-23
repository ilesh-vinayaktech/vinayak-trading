import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SectorInside } from "@/components/market/SectorInside";
import { industriesSchema } from "@/lib/schemas";

const DATA = {
  as_of: "2026-11-17",
  industries: [
    { name: "Information Technology", symbol: "NIFTY IT", stocks: 25, above_50: 80, above_200: 64, up_today: 52, up_today_basis: "live", median_1m: 3.4, avg_score: 58.2, scored: 20, top: ["TANLA", "COFORGE"], live_change: 0.84, live_up: 17, live_down: 6, fundamentals: { pe: { median: 24.5, n: 23 }, roe: { median: 18.2, n: 24 }, profit_growth_ttm: { median: 12.4, n: 20 }, revenue_growth_ttm: { median: null, n: 0 }, delivery_vs_avg: { median: 1.12, n: 25 }, fii_change: { median: -0.31, n: 25 }, dii_change: { median: 0.2, n: 25 }, promoter_change: { median: null, n: 0 }, insider_buying: { stocks: 3, buys: 7 } } },
    { name: "Realty", symbol: null, stocks: 11, above_50: 18.2, above_200: 45, up_today: null, up_today_basis: "last close", median_1m: -4.1, avg_score: null, scored: 0, top: [], live_change: null, live_up: 0, live_down: 0, fundamentals: { pe: { median: null, n: 0 }, roe: { median: null, n: 0 }, profit_growth_ttm: { median: 12.4, n: 20 }, revenue_growth_ttm: { median: null, n: 0 }, delivery_vs_avg: { median: 1.12, n: 25 }, fii_change: { median: -0.31, n: 25 }, dii_change: { median: 0.2, n: 25 }, promoter_change: { median: null, n: 0 }, insider_buying: { stocks: 3, buys: 7 } } },
  ],
};
function backend(body: unknown, status = 200) {
  vi.stubGlobal("fetch", async () => new Response(JSON.stringify(body), { status }));
}
const mount = (view: "breadth" | "fundamentals" = "breadth") => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><SectorInside view={view} /></QueryClientProvider>);
afterEach(() => vi.unstubAllGlobals());

describe("SectorInside", () => {
  it("matches the schema", () => expect(industriesSchema.safeParse(DATA).success).toBe(true));

  it("shows each group's breadth, median move, score with how many were scored, and the best names; a missing figure is a dash", async () => {
    backend(DATA);
    mount();
    expect(await screen.findByRole("rowheader", { name: "Information Technology" })).toBeInTheDocument();
    expect(screen.getByText("+0.84%")).toBeInTheDocument(); // the group's average move today, from live prices
    expect(screen.getByRole("link", { name: "Information Technology" })).toHaveAttribute("href", "/market/index?symbol=NIFTY%20IT");
    expect(screen.getByText("80%")).toBeInTheDocument();
    expect(screen.getByText("+3.4%")).toBeInTheDocument();
    expect(screen.getByText("58")).toBeInTheDocument();
    expect(screen.getByText("(20)")).toBeInTheDocument(); // only 20 of 25 were scored
    expect(screen.getByText("TANLA, COFORGE")).toBeInTheDocument();
    expect(screen.getAllByText("–").length).toBeGreaterThanOrEqual(2); // Realty: no up-today figure, no score
    expect(screen.getByText("-4.1%")).toBeInTheDocument();
  });

  it("marks 'Up today' as the previous session when only the snapshot is available, and not when it is live", async () => {
    backend({ as_of: "2026-11-17", industries: [{ ...DATA.industries[0]!, up_today: 100, up_today_basis: "last close" }, { ...DATA.industries[1]!, name: "Banks", up_today: 0, up_today_basis: "live" }] });
    mount();
    await screen.findByRole("rowheader", { name: "Information Technology" });
    expect(screen.getByText("prev")).toBeInTheDocument(); // exactly one: the stale one
    expect(screen.getByText("100%").closest("td")).toHaveTextContent("100%prev");
    expect(screen.getByText("0%").closest("td")).not.toHaveTextContent("prev");
  });

  it("has a fundamentals view with medians, a dash where too few stocks have the figure, and the insider count", async () => {
    backend(DATA);
    mount("fundamentals");
    expect(await screen.findByText("24.5")).toBeInTheDocument();
    expect(screen.getByText("18.2%")).toBeInTheDocument();
    expect(screen.getAllByText("+12%")).toHaveLength(2); // both groups have 20 stocks with the figure in this fixture
    expect(screen.getAllByText("1.12×")).toHaveLength(2);
    expect(screen.getAllByText("-0.31")).toHaveLength(2);
    expect(screen.getByText("3 of 25")).toBeInTheDocument();
    expect(screen.getAllByText("–").length).toBeGreaterThanOrEqual(2); // Realty: no P/E or ROE median
    expect(screen.getByText(/no edge in ranking stocks on fundamentals/)).toBeInTheDocument();
    expect(screen.getByTestId("industry-summary")).toHaveTextContent(/too few industries/i); // two sectors are not enough to colour or rank
    expect(screen.getAllByText(/^Mixed \(0\)$/)).toHaveLength(2); // and every row stays neutral
  });

  it("colours the better third green and the worse third red, flips P/E, and writes the summary", async () => {
    const mk = (name: string, i: number) => ({
      ...DATA.industries[0]!, name, symbol: null,
      fundamentals: { ...DATA.industries[0]!.fundamentals, pe: { median: 40 - i * 5, n: 20 }, roe: { median: 5 + i * 5, n: 20 }, profit_growth_ttm: { median: i * 4, n: 20 }, revenue_growth_ttm: { median: i * 2, n: 20 }, delivery_vs_avg: { median: 1 + i * 0.1, n: 20 }, fii_change: { median: i - 3, n: 20 }, dii_change: { median: i - 3, n: 20 } },
    });
    backend({ as_of: "2026-11-17", industries: ["Aa", "Bb", "Cc", "Dd", "Ee", "Ff"].map(mk) });
    mount("fundamentals");
    const best = (await screen.findByRole("rowheader", { name: "Ff" })).closest("tr") as HTMLElement;
    const worst = screen.getByRole("rowheader", { name: "Aa" }).closest("tr") as HTMLElement;
    expect(best.querySelectorAll("td.bg-emerald-100").length).toBeGreaterThanOrEqual(6); // cheap P/E (index 5 has the lowest P/E) and high everything else
    expect(worst.querySelectorAll("td.bg-red-100").length).toBeGreaterThanOrEqual(6);
    expect(best).toHaveTextContent("Mostly green");
    expect(worst).toHaveTextContent("Mostly red");
    expect(screen.getByTestId("industry-summary")).toHaveTextContent(/Strongest: .*Weakest: .*Cheapest on P\/E: Ff/);
  });

  it("says so when there is no data, and when loading fails", async () => {
    backend({ as_of: null, industries: [] });
    mount();
    expect(await screen.findByText("No sector breadth yet")).toBeInTheDocument();
    vi.unstubAllGlobals();
    backend({}, 500);
    mount();
    expect(await screen.findByText("Could not load the sectors")).toBeInTheDocument();
  });
});
