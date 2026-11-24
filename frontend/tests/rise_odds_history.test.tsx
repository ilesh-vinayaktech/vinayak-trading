import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RiseOddsPanel } from "@/components/market/RiseOddsPanel";
import { riseOddsHistorySchema } from "@/lib/schemas";
import raw from "./rise_history.fixture.json"; // a trimmed real response of /api/market/rise-odds/history

const HIST = riseOddsHistorySchema.parse(raw);

afterEach(() => vi.unstubAllGlobals());

describe("rise odds: how past calls did", () => {
  it("shows each past day's picks against the median stock, and the stocks when a day is opened", async () => {
    vi.stubGlobal("fetch", async (url: string) => new Response(JSON.stringify(String(url).includes("history") ? HIST : { day: null, horizon: 5, kind: "rel", side: "top", model_version: null, items: [] }), { status: 200 }));
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><RiseOddsPanel /></QueryClientProvider>);
    fireEvent.click(screen.getByRole("tab", { name: "How past calls did" }));
    const first = HIST.days[0]!;
    fireEvent.click(await screen.findByRole("button", { name: first.day }));
    expect(screen.getAllByText(first.top[0]!.symbol).length).toBeGreaterThan(0);
    expect(screen.getByText(/of the picks beat the median stock/)).toBeInTheDocument();
  });
});
