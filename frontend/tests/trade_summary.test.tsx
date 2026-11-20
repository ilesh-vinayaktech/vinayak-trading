import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { TradeSummary, type Trade } from "@/components/charts/TradeSummary";

const closed: Trade = { qty: 100, status: "closed", entry_day: "2026-03-03", entry_price: "311.79", exit_day: "2026-03-20", exit_price: "261.00", mark_day: null, gross: "-5079.00", charges: "70.12", slippage: "28.64", cost: "98.76", net: "-5177.76", return_pct: "-16.61" };

describe("TradeSummary", () => {
  it("shows a closed trade's entry, exit, costs and a loss in red", () => {
    render(<TradeSummary t={closed} />);
    const box = screen.getByTestId("trade-summary");
    expect(box).toHaveTextContent("Trade of 100 shares");
    expect(box).toHaveTextContent("Bought 2026-03-03 at ₹311.79, sold 2026-03-20 at ₹261.00");
    expect(box).toHaveTextContent("Gross-₹5,079.00");
    expect(box).toHaveTextContent("Charges₹70.12");
    expect(box).toHaveTextContent("Slippage₹28.64");
    expect(screen.getByTestId("trade-net")).toHaveTextContent("-₹5,177.76 (-16.61%)");
    expect(screen.getByTestId("trade-net").className).toContain("text-red-700");
    expect(box).not.toHaveTextContent("estimate");
  });
  it("marks a trade still held at the last close and says its exit charges are an estimate", () => {
    render(<TradeSummary t={{ ...closed, status: "open", exit_day: null, mark_day: "2026-11-19", exit_price: "340.00", gross: "2821.00", net: "2722.24", return_pct: "8.73" }} />);
    const box = screen.getByTestId("trade-summary");
    expect(box).toHaveTextContent("Trade of 100 shares (open)");
    expect(box).toHaveTextContent("still held; valued at the close of 2026-11-19 (₹340.00)");
    expect(screen.getByTestId("trade-net")).toHaveTextContent("+₹2,722.24 (+8.73%)");
    expect(screen.getByTestId("trade-net").className).toContain("text-emerald-700");
    expect(box).toHaveTextContent("The exit charges are an estimate");
  });
  it("says a sell decided on the last bar fills at the next open", () => {
    render(<TradeSummary t={{ ...closed, status: "pending_exit", exit_day: null, mark_day: "2026-11-19" }} />);
    expect(screen.getByTestId("trade-summary")).toHaveTextContent("sells at the next open; valued at the close of 2026-11-19");
  });
  it("says a buy decided on the last bar has no fill yet", () => {
    render(<TradeSummary t={{ ...closed, status: "pending_entry", entry_day: null, entry_price: null, exit_price: null, gross: null, slippage: null, charges: null, cost: null, net: null, return_pct: null }} />);
    expect(screen.getByTestId("trade-summary")).toHaveTextContent("Trade of 100 shares: buys at the next open, so there is no fill yet.");
  });
  it("says so when no cost schedule covers the dates instead of inventing a net", () => {
    render(<TradeSummary t={{ ...closed, charges: null, cost: null, net: null, return_pct: null }} />);
    expect(screen.getByTestId("trade-net")).toHaveTextContent("–");
    expect(screen.getByTestId("trade-summary")).toHaveTextContent("Chargesunknown");
    expect(screen.getByText(/No cost schedule covers these dates/)).toBeInTheDocument();
  });
});
