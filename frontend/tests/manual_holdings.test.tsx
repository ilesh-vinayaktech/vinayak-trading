import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ManualHoldingsPanel } from "@/components/paper/ManualHoldingsPanel";
import { brokerAccountSchema } from "@/lib/schemas";

const H = (symbol: string, over: Record<string, string | number | null> = {}) => ({ symbol, instrument_id: 7, quantity: "100", unsettled: "0", average_price: "100", last_price: "120", value: "12000", pnl: "2000", platform_qty: "0", outside_qty: "100", ...over });
const ACCOUNT = {
  state: "ok", message: null, read_at: "2026-11-23T10:00:00Z", kite_user_id: "AB1234", cash: "18",
  holdings: [H("TANLA"), H("INFY", { quantity: "50", platform_qty: "50", outside_qty: "0", value: "5000", pnl: "0" }), H("ITC", { quantity: "200", platform_qty: "50", outside_qty: "150", average_price: "300", last_price: "270", value: "54000", pnl: "-6000" })],
  positions: [{ symbol: "TANLA", instrument_id: 7, product: "CNC", quantity: "10", average_price: "120", last_price: "121", pnl: "10" }],
  totals: { holdings_value: "71000", holdings_pnl: "-4000" },
};
const backend = (body: unknown) => vi.stubGlobal("fetch", async () => new Response(JSON.stringify(body), { status: 200 }));
const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ManualHoldingsPanel /></QueryClientProvider>);
afterEach(() => vi.unstubAllGlobals());

describe("ManualHoldingsPanel", () => {
  it("matches the broker schema", () => expect(brokerAccountSchema.safeParse(ACCOUNT).success).toBe(true));

  it("lists only the shares bought by hand, valued at their own quantity, with profit green and loss red", async () => {
    backend(ACCOUNT);
    mount();
    expect(await screen.findByRole("link", { name: "Open TANLA" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open ITC" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open INFY" })).toBeNull(); // all platform-bought: not shown here
    expect(screen.getByText("₹12,000")).toBeInTheDocument(); // TANLA 100 x 120
    expect(screen.getByText("₹40,500")).toBeInTheDocument(); // ITC 150 x 270, not the whole 200
    expect(screen.getByText("₹2,000").className).toContain("text-emerald-700");
    expect(screen.getByText("-₹4,500").className).toContain("text-red-700"); // 150 x (270 - 300)
    expect(screen.getByText(/TANLA 10 \(CNC\)/)).toBeInTheDocument();
  });

  it("says when every share was bought by the platform", async () => {
    backend({ ...ACCOUNT, holdings: [ACCOUNT.holdings[1]], positions: [] });
    mount();
    expect(await screen.findByText("Nothing bought by hand")).toBeInTheDocument();
  });

  it("explains an ended Kite session instead of showing numbers", async () => {
    backend({ ...ACCOUNT, state: "expired", holdings: [], positions: [], cash: null });
    mount();
    expect(await screen.findByText(/session has ended/)).toBeInTheDocument();
    expect(screen.queryByText("Worth now")).toBeNull();
  });
});
