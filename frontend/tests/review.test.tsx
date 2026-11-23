import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { JournalPanel } from "@/components/paper/JournalPanel";
import { PortfolioRiskPanel } from "@/components/paper/PortfolioRiskPanel";
import { journalSchema, kiteRiskSchema, portfolioRiskSchema } from "@/lib/schemas";
import { VenueContext } from "@/lib/venue";

const RISK = { equity: "101000", cash_pct: 79.2, top: { symbol: "TANLA", pct: 20.8 }, effective_names: 1, sectors: [{ sector: "IT", pct: 35 }, { sector: "Unclassified", pct: 5 }], missing_history: ["NEW"], volatility_pct: 14.2, beta: 0.62, avg_correlation: null, days: 250, equity_drawdown_pct: -3.1 };
const JOURNAL = {
  declined: { rejected: 3, expired: 5, reasons: [{ reason: "too_big", count: 2 }, { reason: "none", count: 1 }] },
  summary: { trades: 1, wins: 1, win_rate_pct: 100, avg_return_pct: 8, avg_days: 10, net_pnl: "80" },
  trades: [{ symbol: "TANLA", instrument_id: 7, qty: "10", entry_day: "2026-11-01", exit_day: "2026-11-11", entry_price: "100", exit_price: "110", entry_reason: "entry: breakout", exit_reason: "exit: stop", entry_odds_pct: 88, pnl: "80", return_pct: 8, days: 10 }],
};
const backend = (body: unknown) => vi.stubGlobal("fetch", async () => new Response(JSON.stringify(body), { status: 200 }));
const wrap = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);
afterEach(() => vi.unstubAllGlobals());

describe("portfolio risk and journal", () => {
  it("match their schemas", () => {
    expect(portfolioRiskSchema.safeParse(RISK).success).toBe(true);
    expect(journalSchema.safeParse(JOURNAL).success).toBe(true);
  });
  it("risk panel shows the largest holding, a heavy-sector warning and the stocks left out", async () => {
    backend(RISK);
    wrap(<PortfolioRiskPanel />);
    expect(await screen.findByText(/TANLA 20.8% of the account/)).toBeInTheDocument();
    expect(screen.getByText(/IT is 35% of the account/)).toBeInTheDocument();
    expect(screen.getByText(/No price history for NEW/)).toBeInTheDocument();
    expect(screen.getByText("0.62")).toBeInTheDocument();
  });
  it("an unclassified share is described as stocks outside the sector lists, not as a sector", async () => {
    backend({ ...RISK, sectors: [{ sector: "Unclassified", pct: 100 }] });
    wrap(<PortfolioRiskPanel />);
    expect(await screen.findByText(/100% of the account is in stocks that are not in any sector list we hold/)).toBeInTheDocument();
    expect(screen.queryByText(/Unclassified is/)).toBeNull();
  });
  it("risk panel says so when everything is cash", async () => {
    backend({ ...RISK, top: null, effective_names: null, sectors: [] });
    wrap(<PortfolioRiskPanel />);
    expect(await screen.findByText(/whole account is cash/)).toBeInTheDocument();
  });
  it("journal shows each closed trade with its reasons and warns that few trades prove little", async () => {
    backend(JOURNAL);
    wrap(<JournalPanel />);
    expect(await screen.findByText("entry: breakout")).toBeInTheDocument();
    expect(screen.getByText("exit: stop")).toBeInTheDocument();
    expect(screen.getByText(/Too few trades/)).toBeInTheDocument();
  });
  it("journal says why orders were not taken, and notices when more expire than are answered", async () => {
    backend(JOURNAL);
    wrap(<JournalPanel />);
    const d = await screen.findByTestId("declined");
    expect(d).toHaveTextContent("3 rejected (Too big 2, No reason given 1) and 5 left to expire unanswered");
    expect(d).toHaveTextContent("More orders expire than you answer");
    expect(screen.queryByTestId("declined")).not.toBeNull();
  });
  it("journal opens the stock from its symbol", async () => {
    backend(JOURNAL);
    wrap(<JournalPanel />);
    expect(await screen.findByRole("link", { name: "Open TANLA" })).toHaveAttribute("href", "/data/instruments?id=7");
  });
  it("journal shows nothing about declined orders when there are none", async () => {
    backend({ ...JOURNAL, declined: { rejected: 0, expired: 0, reasons: [] } });
    wrap(<JournalPanel />);
    await screen.findByText("entry: breakout");
    expect(screen.queryByTestId("declined")).toBeNull();
  });
  it("journal explains an empty book of trades", async () => {
    backend({ declined: JOURNAL.declined, summary: { ...JOURNAL.summary, trades: 0, wins: 0, win_rate_pct: null, avg_return_pct: null, avg_days: null }, trades: [] });
    wrap(<JournalPanel />);
    expect(await screen.findByText("No closed trades yet")).toBeInTheDocument();
  });
});

describe("portfolio risk of the whole Kite account", () => {
  const rest = Object.fromEntries(Object.entries(RISK).filter(([k]) => k !== "equity" && k !== "equity_drawdown_pct")); // a Kite account has no equity curve of ours
  const KITE = { ...rest, state: "ok", message: null, equity: 250000, manual_value: 175000, manual_pct: 70, top: { symbol: "ITC", pct: 40 }, missing_history: ["BBB"] };
  const live = (ui: React.ReactElement) => wrap(<VenueContext.Provider value="live">{ui}</VenueContext.Provider>);
  const urls: string[] = [];
  const backendFor = (kite: unknown) => vi.stubGlobal("fetch", async (u: string) => { urls.push(String(u)); return new Response(JSON.stringify(String(u).includes("/api/kite/risk") ? kite : RISK), { status: 200 }); });

  it("matches the schema, including the states that carry no numbers", () => {
    expect(kiteRiskSchema.safeParse(KITE).success).toBe(true);
    expect(kiteRiskSchema.safeParse({ state: "expired", message: null }).success).toBe(true);
  });
  it("has no switch on paper and never asks Kite", async () => {
    urls.length = 0;
    backendFor(KITE);
    wrap(<PortfolioRiskPanel />);
    await screen.findByText(/TANLA 20.8% of the account/);
    expect(screen.queryByRole("tab", { name: "Whole Kite account" })).toBeNull();
    expect(urls.some((u) => u.includes("/api/kite/risk"))).toBe(false);
  });
  it("on live starts with the platform's book and asks Kite only when the account is chosen, then says how much was bought by hand", async () => {
    urls.length = 0;
    backendFor(KITE);
    live(<PortfolioRiskPanel />);
    await screen.findByText(/TANLA 20.8% of the account/);
    expect(urls.some((u) => u.includes("/api/kite/risk"))).toBe(false);
    fireEvent.click(screen.getByRole("tab", { name: "Whole Kite account" }));
    expect(await screen.findByText(/ITC 40.0% of the account/)).toBeInTheDocument();
    expect(screen.getByTestId("manual-share")).toHaveTextContent("70% of this account (₹1,75,000) was bought outside the platform");
    expect(screen.getByText(/No price history for BBB/)).toBeInTheDocument();
    expect(screen.queryByText("Worst fall of the account so far")).toBeNull(); // a Kite account has no equity curve of ours
  });
  it("explains an ended Kite session instead of showing numbers", async () => {
    backendFor({ state: "expired", message: null });
    live(<PortfolioRiskPanel />);
    fireEvent.click(await screen.findByRole("tab", { name: "Whole Kite account" }));
    expect(await screen.findByText(/session has ended/)).toBeInTheDocument();
    expect(screen.queryByText(/of the account/)).toBeNull();
  });
});
