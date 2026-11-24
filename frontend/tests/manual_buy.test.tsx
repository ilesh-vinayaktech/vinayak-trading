import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ManualBuyPanel, PRESETS } from "@/components/paper/ManualBuyPanel";
import { ApiError, api } from "@/lib/api/client";

const account = { account: {} } as never;
const none = () => Promise.reject(new ApiError(404, "no live account yet"));
const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ManualBuyPanel instrumentId={7} symbol="AAA" /></QueryClientProvider>);
const trade = { trade_id: "t1", symbol: "AAA", instrument_id: 7, qty: "10", conditions: [{ left: "price", op: "<" as const, right: "prev_low" }], status: "OPEN" as const, entry_price: "200", trigger_detail: null, exit_status: null, created_at: "x", closed_at: null };

afterEach(() => vi.restoreAllMocks());

describe("manual buy with exit rules", () => {
  it("every preset makes a condition the server accepts the shape of", () => {
    expect(PRESETS.find((p) => p.key === "prev_low")!.make("")).toEqual({ left: "price", op: "<", right: "prev_low" });
    expect(PRESETS.find((p) => p.key === "stop_pct")!.make("5")).toEqual({ left: "price", op: "<=", right: "entry:-5" });
    expect(PRESETS.find((p) => p.key === "target_pct")!.make("10")).toEqual({ left: "price", op: ">=", right: "entry:10" });
    expect(PRESETS.find((p) => p.key === "rsi_above")!.make("70")).toEqual({ left: "rsi:14", op: ">", right: "70" });
  });
  it("needs a rule before it will buy, asks to confirm, then sends the rules with the quantity", async () => {
    vi.spyOn(api, "paperAccount").mockImplementation((m) => (m === "live" ? none() : Promise.resolve(account)));
    vi.spyOn(api, "manualTrades").mockResolvedValue({ trades: [] });
    const buy = vi.spyOn(api, "manualBuy").mockResolvedValue({ trade_id: "t" });
    mount();
    const button = await screen.findByRole("button", { name: "Buy AAA…" });
    await waitFor(() => expect(button).toBeDisabled()); // no rule yet
    fireEvent.change(screen.getByLabelText("Rule"), { target: { value: "prev_low" } });
    fireEvent.click(screen.getByRole("button", { name: "Add rule" }));
    fireEvent.change(screen.getByLabelText("Shares"), { target: { value: "10" } });
    fireEvent.click(screen.getByRole("button", { name: "Buy AAA…" }));
    expect(buy).not.toHaveBeenCalled(); // one click is only the question
    fireEvent.click(screen.getByRole("button", { name: "Confirm buy" }));
    await waitFor(() => expect(buy).toHaveBeenCalledWith({ instrument_id: 7, qty: "10", conditions: [{ left: "price", op: "<", right: "prev_low" }], order_type: "MARKET" }, "paper"));
  });
  it("a limit price makes it a limit order and a refused buy shows the reason", async () => {
    vi.spyOn(api, "paperAccount").mockImplementation((m) => (m === "live" ? none() : Promise.resolve(account)));
    vi.spyOn(api, "manualTrades").mockResolvedValue({ trades: [] });
    vi.spyOn(api, "manualBuy").mockRejectedValue(new ApiError(400, "risk: ORDER_TOO_BIG"));
    mount();
    fireEvent.change(await screen.findByLabelText("Limit price (empty = market)"), { target: { value: "199.5" } });
    fireEvent.change(screen.getByLabelText("Rule value"), { target: { value: "190" } });
    fireEvent.click(screen.getByRole("button", { name: "Add rule" }));
    expect(screen.getByText("Sell when price <= 190")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Buy AAA…" }));
    expect(screen.getByText(/at ₹199.5 or better/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Confirm buy" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("risk: ORDER_TOO_BIG");
  });
  it("a quick-rule chip adds the rule in one click", async () => {
    vi.spyOn(api, "paperAccount").mockImplementation((m) => (m === "live" ? none() : Promise.resolve(account)));
    vi.spyOn(api, "manualTrades").mockResolvedValue({ trades: [] });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "+ Stop 5% below buy" }));
    expect(screen.getByText("Sell when price <= my buy price -5%")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "+ Stop 5% below buy" })); // the same rule twice is one rule
    expect(screen.getAllByText(/Sell when/)).toHaveLength(1);
  });
  it("lists this stock's manual buys in plain words and can stop watching one", async () => {
    vi.spyOn(api, "paperAccount").mockImplementation((m) => (m === "live" ? none() : Promise.resolve(account)));
    vi.spyOn(api, "manualTrades").mockResolvedValue({ trades: [trade] });
    const stop = vi.spyOn(api, "cancelManualTrade").mockResolvedValue({ ok: true });
    mount();
    expect(await screen.findByText("Watching")).toBeInTheDocument();
    expect(screen.getByText("price < the previous day's low")).toBeInTheDocument();
    expect(screen.getByText(/bought at ₹200.00/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Stop watching 10 shares" }));
    await waitFor(() => expect(stop).toHaveBeenCalledWith("t1", "paper"));
  });
});

describe("custom rule dropdowns", () => {
  it("builds the rule from dropdowns, so no syntax is typed", async () => {
    vi.spyOn(api, "paperAccount").mockImplementation((m) => (m === "live" ? none() : Promise.resolve(account)));
    vi.spyOn(api, "manualTrades").mockResolvedValue({ trades: [] });
    const buy = vi.spyOn(api, "manualBuy").mockResolvedValue({ trade_id: "t" });
    mount();
    fireEvent.change(await screen.findByLabelText("Rule"), { target: { value: "custom" } });
    fireEvent.change(screen.getByLabelText("Left side"), { target: { value: "rsi" } });
    fireEvent.change(screen.getByLabelText("Comparison"), { target: { value: ">" } });
    fireEvent.change(screen.getByLabelText("Right side"), { target: { value: "number" } });
    fireEvent.change(screen.getByLabelText("Right side value"), { target: { value: "70" } });
    fireEvent.click(screen.getByRole("button", { name: "Add rule" }));
    expect(screen.getByText("Sell when rsi:14 > 70")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Buy AAA…" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm buy" }));
    await waitFor(() => expect(buy).toHaveBeenCalledWith(expect.objectContaining({ conditions: [{ left: "rsi:14", op: ">", right: "70" }] }), "paper"));
  });
});
