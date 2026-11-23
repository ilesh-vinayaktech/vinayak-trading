import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { RiskCardPanel } from "@/components/market/RiskCardPanel";
import { riskCardSchema } from "@/lib/schemas";

const DATA = {
  symbol: "TANLA", name: "Tanla", as_of: "2026-11-17", risk: 1000, enough_history: true, price: 711, atr: 15, atr_pct: 2.1, stop_distance: 30, stop_price: 681,
  max_drawdown_pct: -32, worst_day_pct: -9.4, adv_value: 8e7, qty: 33, value: 23463, limited_by: "risk", cost_basis_value: 23463, round_trip_pct: 0.4, cost_vs_atr: 0.19, cost_words: "cost is noticeable",
};
let last = "";
function backend(body: unknown, status = 200) {
  vi.stubGlobal("fetch", async (url: string) => { last = String(url); return new Response(JSON.stringify(body), { status }); });
}
const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><RiskCardPanel symbol="TANLA" /></QueryClientProvider>);
afterEach(() => vi.unstubAllGlobals());

describe("RiskCardPanel", () => {
  it("matches the schema, with and without a cost schedule", () => {
    expect(riskCardSchema.safeParse(DATA).success).toBe(true);
    expect(riskCardSchema.safeParse({ ...DATA, round_trip_pct: null, cost_vs_atr: null, cost_words: null }).success).toBe(true);
  });
  it("shows the size, the stop and the cost, and asks again when the risk changes", async () => {
    backend(DATA);
    mount();
    expect(await screen.findByText(/Buy/)).toBeInTheDocument();
    expect(screen.getByText("33")).toBeInTheDocument();
    expect(screen.getByText(/0.40% of the trade/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Rupees at risk"), { target: { value: "5000" } });
    await screen.findByText(/Buy/);
    expect(last).toContain("risk=5000");
  });
  it("says the cost is unknown when no schedule covers the day", async () => {
    backend({ ...DATA, round_trip_pct: null, cost_vs_atr: null, cost_words: null });
    mount();
    expect(await screen.findByText(/unknown \(no cost schedule\)/)).toBeInTheDocument();
  });
  it("explains a risk too small to buy one share", async () => {
    backend({ ...DATA, qty: 0, value: 0, limited_by: "risk" });
    mount();
    expect(await screen.findByText(/does not buy a single share/)).toBeInTheDocument();
  });
  it("shows nothing for an unknown stock", async () => {
    backend({ detail: "no" }, 404);
    const { container } = mount();
    await vi.waitFor(() => expect(container.querySelector("[role=status]")).toBeNull());
    expect(container).toBeEmptyDOMElement();
  });
});
