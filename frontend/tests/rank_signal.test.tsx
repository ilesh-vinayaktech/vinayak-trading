import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RankSignalPanel } from "@/components/market/RankSignalPanel";
import { rankSignalSchema, rankSignalTodaySchema } from "@/lib/schemas";

const load = (n: string) => JSON.parse(readFileSync(join(__dirname, `contract/${n}.json`), "utf8"));
const TODAY = rankSignalTodaySchema.parse(load("market_rank_signal_today")); // real responses: they must parse with the schemas the page uses
const EMPTY = rankSignalTodaySchema.parse(load("market_rank_signal_today_empty"));
rankSignalSchema.parse(load("market_rank_signal"));
rankSignalSchema.parse(load("market_rank_signal_unscored"));
const wrap = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);
afterEach(() => vi.unstubAllGlobals());

describe("RankSignalPanel", () => {
  it("lists what to buy, sell and watch with the day, the counts and the honest evidence", async () => {
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify(TODAY), { status: 200 }));
    wrap(<RankSignalPanel />);
    const buy = TODAY.buy[0]!;
    const link = within(await screen.findByTestId("rank-buy")).getByRole("link", { name: buy.symbol });
    expect(link).toHaveAttribute("href", `/data/instruments?id=${buy.instrument_id}`);
    expect(screen.getByTestId("rank-summary")).toHaveTextContent(`As of the close of ${TODAY.day}`);
    expect(screen.getByTestId("rank-summary")).toHaveTextContent(`${TODAY.counts.buy} to buy at the next open, ${TODAY.counts.sell} to sell, ${TODAY.counts.watch} to watch`);
    expect(screen.getByText(/second close in a row outside the top 25%/)).toBeInTheDocument();
    expect(screen.getByText(/not confirmatory/)).toBeInTheDocument();
    expect(screen.getByText(/not advice and not an order/)).toBeInTheDocument();
    expect(screen.getByText(/until 20 are held/)).toBeInTheDocument();
  });
  it("shows a held stock that left the liquid stocks as out, and says when nothing is on watch", async () => {
    const out = { ...TODAY, sell: [{ ...TODAY.buy[0]!, action: "SELL" as const, rank_pct: null, score: null, instrument_id: 77, symbol: "GONE" }], watch: [] };
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify(out), { status: 200 }));
    wrap(<RankSignalPanel />);
    const row = within(await screen.findByTestId("rank-sell")).getByRole("link", { name: "GONE" }).closest("tr")!;
    expect(row).toHaveTextContent("out");
    expect(screen.getByText("Nothing on watch.")).toBeInTheDocument();
  });
  it("says nothing is ranked yet when the signal has never been made", async () => {
    vi.stubGlobal("fetch", async () => new Response(JSON.stringify(EMPTY), { status: 200 }));
    wrap(<RankSignalPanel />);
    expect(await screen.findByText(/No stock has been ranked yet/)).toBeInTheDocument();
    expect(screen.queryByTestId("rank-summary")).not.toBeInTheDocument();
  });
  it("reports a failed load instead of an empty list", async () => {
    vi.stubGlobal("fetch", async () => new Response("{}", { status: 500 }));
    wrap(<RankSignalPanel />);
    expect(await screen.findByText("Could not load the rank signal")).toBeInTheDocument();
  });
});
