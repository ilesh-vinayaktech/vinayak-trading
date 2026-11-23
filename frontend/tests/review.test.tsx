import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { JournalPanel } from "@/components/paper/JournalPanel";
import { PortfolioRiskPanel } from "@/components/paper/PortfolioRiskPanel";
import { journalSchema, portfolioRiskSchema } from "@/lib/schemas";

const RISK = { equity: "101000", cash_pct: 79.2, top: { symbol: "TANLA", pct: 20.8 }, effective_names: 1, sectors: [{ sector: "IT", pct: 35 }, { sector: "Unclassified", pct: 5 }], missing_history: ["NEW"], volatility_pct: 14.2, beta: 0.62, avg_correlation: null, days: 250, equity_drawdown_pct: -3.1 };
const JOURNAL = {
  summary: { trades: 1, wins: 1, win_rate_pct: 100, avg_return_pct: 8, avg_days: 10, net_pnl: "80" },
  trades: [{ symbol: "TANLA", qty: "10", entry_day: "2026-11-01", exit_day: "2026-11-11", entry_price: "100", exit_price: "110", entry_reason: "entry: breakout", exit_reason: "exit: stop", entry_odds_pct: 88, pnl: "80", return_pct: 8, days: 10 }],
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
  it("journal explains an empty book of trades", async () => {
    backend({ summary: { ...JOURNAL.summary, trades: 0, wins: 0, win_rate_pct: null, avg_return_pct: null, avg_days: null }, trades: [] });
    wrap(<JournalPanel />);
    expect(await screen.findByText("No closed trades yet")).toBeInTheDocument();
  });
});
