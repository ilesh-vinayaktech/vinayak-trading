import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RiseOddsPanel } from "@/components/market/RiseOddsPanel";
import { riseOddsHistorySchema } from "@/lib/schemas";
import raw from "./rise_history.fixture.json"; // a trimmed real response of /api/market/rise-odds/history

const HIST = riseOddsHistorySchema.parse(raw);

afterEach(() => vi.unstubAllGlobals());

describe("rise odds: past calls", () => {
  it("shows a past day's picks session by session against the median stock, for the day picked", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", async (url: string) => {
      asked.push(String(url));
      return new Response(JSON.stringify(String(url).includes("history") ? HIST : { day: null, horizon: 5, kind: "rel", side: "top", model_version: null, items: [] }), { status: 200 });
    });
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><RiseOddsPanel /></QueryClientProvider>);
    fireEvent.click(screen.getByRole("tab", { name: /Past calls/ }));
    expect(await screen.findByText(HIST.top[0]!.symbol)).toBeInTheDocument();
    expect(screen.getByText("+5 days")).toBeInTheDocument();
    expect(screen.getByText("Median stock")).toBeInTheDocument();
    expect(screen.getByText("Price then")).toBeInTheDocument();
    expect(screen.getByText("Price at +5 days")).toBeInTheDocument();
    expect(screen.getByText(/Picks that beat the median stock/)).toBeInTheDocument();
    expect(screen.getByText("Picks that ended above the call price")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Lag picks" }));
    expect(screen.getByText(HIST.bottom[0]!.symbol)).toBeInTheDocument();
    expect(screen.getByText(/Picks that lagged the median stock/)).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox"), { target: { value: HIST.scored_days[1] } });
    await screen.findByText("Median stock");
    expect(asked.some((u) => u.includes(`day=${HIST.scored_days[1]}`))).toBe(true);
  });
});
