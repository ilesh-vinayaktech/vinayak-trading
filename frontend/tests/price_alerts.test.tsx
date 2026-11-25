import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { HeartButton } from "@/components/market/HeartButton";
import { PriceAlertPanel } from "@/components/market/PriceAlertPanel";
import { ApiError, api } from "@/lib/api/client";

const mount = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);
const item = { instrument_id: 7, symbol: "AAA", name: "A", added_at: "2026-11-25T04:00:00+00:00", added_price: null };
const rule = { left: "price", op: "<" as const, right: "prev_low" };
const alert = { alert_id: "a1", instrument_id: 7, symbol: "AAA", conditions: [rule], status: "TRIGGERED" as const, trigger_detail: "price 190.00 < prev_low 195.00", created_at: "x", triggered_at: "y" };

afterEach(() => vi.restoreAllMocks());

describe("the heart beside a stock", () => {
  it("adds a stock that is not watched", async () => {
    vi.spyOn(api, "watchlist").mockResolvedValue({ items: [] });
    const add = vi.spyOn(api, "watchAdd").mockResolvedValue({ ok: true });
    mount(<HeartButton symbol="AAA" id={7} />);
    const heart = await screen.findByRole("button", { name: "Add AAA to watchlist" });
    expect(heart).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(heart);
    await waitFor(() => expect(add).toHaveBeenCalledWith("AAA"));
  });
  it("is filled for a watched stock and removes it", async () => {
    vi.spyOn(api, "watchlist").mockResolvedValue({ items: [item] });
    const remove = vi.spyOn(api, "watchRemove").mockResolvedValue({ ok: true });
    mount(<HeartButton symbol="AAA" id={7} />);
    const heart = await screen.findByRole("button", { name: "Remove AAA from watchlist" });
    expect(heart).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(heart);
    await waitFor(() => expect(remove).toHaveBeenCalledWith(7));
  });
  it("says why a stock could not be added", async () => {
    vi.spyOn(api, "watchlist").mockResolvedValue({ items: [] });
    vi.spyOn(api, "watchAdd").mockRejectedValue(new ApiError(400, "the watchlist holds at most 50 stocks"));
    mount(<HeartButton symbol="AAA" id={7} />);
    fireEvent.click(await screen.findByRole("button", { name: "Add AAA to watchlist" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("at most 50");
  });
});

describe("price alerts on a stock", () => {
  it("offers no rule that needs a buy, and saves the chosen rules", async () => {
    vi.spyOn(api, "priceAlerts").mockResolvedValue({ alerts: [] });
    const add = vi.spyOn(api, "priceAlertAdd").mockResolvedValue({ alert_id: "a" });
    mount(<PriceAlertPanel instrumentId={7} symbol="AAA" />);
    expect(screen.getByRole("button", { name: "Save alert" })).toBeDisabled();
    expect(screen.queryByRole("option", { name: /below my buy/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "+ Stop 5% below buy" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Rule"), { target: { value: "custom" } });
    expect(screen.queryByRole("option", { name: /My buy price/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "+ Below previous day's low" }));
    expect(screen.getByText("Alert when price < the previous day's low")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save alert" }));
    await waitFor(() => expect(add).toHaveBeenCalledWith({ instrument_id: 7, conditions: [rule] }));
  });
  it("shows a fired alert with its numbers, re-arms it and deletes it", async () => {
    vi.spyOn(api, "priceAlerts").mockResolvedValue({ alerts: [alert] });
    const rearm = vi.spyOn(api, "priceAlertRearm").mockResolvedValue({ ok: true });
    const remove = vi.spyOn(api, "priceAlertRemove").mockResolvedValue({ ok: true });
    mount(<PriceAlertPanel instrumentId={7} symbol="AAA" />);
    expect(await screen.findByText("price 190.00 < prev_low 195.00")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Watch again" }));
    await waitFor(() => expect(rearm.mock.calls[0]?.[0]).toBe("a1"));
    fireEvent.click(screen.getByRole("button", { name: /Delete alert/ }));
    await waitFor(() => expect(remove.mock.calls[0]?.[0]).toBe("a1"));
  });
});
