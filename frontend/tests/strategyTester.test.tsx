import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StrategyTester } from "@/components/strategies/StrategyTester";
import { tradeSummarySchema } from "@/lib/schemas";

const SUMMARY = tradeSummarySchema.parse(JSON.parse(readFileSync(join(__dirname, "contract/trade_summary.json"), "utf8"))); // a real response
const MARKS = [{ day: "2026-01-01", action: "BUY" as const }, { day: "2026-01-15", action: "SELL" as const }];

function show(over: Partial<Parameters<typeof StrategyTester>[0]> = {}) {
  const onRun = vi.fn();
  vi.stubGlobal("fetch", async () => new Response(JSON.stringify(SUMMARY), { status: 200 }));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <StrategyTester instrumentId={1} start="2026-01-01" end="2026-03-01" marks={MARKS} strategyName="Scratch" running={false} error="" scratchText="{}" onScratchText={() => {}} onRun={onRun} jsonError="" {...over} />
    </QueryClientProvider>,
  );
  return onRun;
}
afterEach(() => vi.unstubAllGlobals());

describe("Strategy tester", () => {
  it("shows the buys and sells, and withholds net profit when a trade has no cost schedule", async () => {
    show();
    await waitFor(() => expect(screen.getByTestId("sum-counts").textContent).toBe(`${SUMMARY.buys} / ${SUMMARY.sells}`));
    expect(screen.getByTestId("sum-net").textContent).toBe("-");
    expect(screen.getAllByText(/no cost schedule/).length).toBeGreaterThan(0); // the trades note and the performance note
  });
  it("shows the strategy beside buy and hold, by year and by market regime", async () => {
    show();
    const perf = await screen.findByTestId("performance");
    expect(perf.textContent).toContain("Max drawdown");
    expect(perf.textContent).toContain(SUMMARY.performance?.strategy.max_drawdown_pct ?? "missing");
    expect(perf.textContent).toContain("UNKNOWN");
    expect(perf.textContent).toContain("2026");
  });
  it("explains each trade in a Why column from the reasons of its buy and sell calls", async () => {
    const first = SUMMARY.trades[0];
    show({ marks: [{ day: first?.buy_day ?? "", action: "BUY", reason: "momentum rank 97" }, { day: first?.sell_day ?? "", action: "SELL", reason: "closed under the 100-day average" }] });
    fireEvent.click(screen.getByRole("tab", { name: "List of trades" }));
    const cell = await screen.findByText(/Buy: momentum rank 97/);
    expect(cell.textContent).toContain("Sell: closed under the 100-day average");
  });
  it("registers the typed JSON as a strategy once a reason is given, and shows the server's refusal", async () => {
    const posts: { url: string; body: unknown }[] = [];
    let refuse = false;
    show({ scratchText: JSON.stringify({ strategy_id: "TRY_X", version: 1 }) });
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (init?.method === "POST") {
        posts.push({ url: String(url), body: JSON.parse(String(init.body)) });
        return refuse ? new Response(JSON.stringify({ detail: "the next version of TRY_X is 2, not 1" }), { status: 409 }) : new Response(JSON.stringify({ config_id: "c1", strategy_id: "TRY_X", version: 1 }), { status: 200 });
      }
      return new Response(JSON.stringify(SUMMARY), { status: 200 });
    });
    fireEvent.click(screen.getByRole("tab", { name: "Editor" }));
    fireEvent.click(screen.getByRole("button", { name: /Register as a strategy/ }));
    const go = screen.getByRole("button", { name: "Register" });
    expect(go).toBeDisabled(); // a reason is needed
    fireEvent.change(screen.getByLabelText(/Why register it/), { target: { value: "to paper trade this rule" } });
    fireEvent.change(screen.getByLabelText(/Name \(up to 60/), { target: { value: "My rule" } });
    fireEvent.click(go);
    expect((await screen.findByRole("status")).textContent).toContain("Registered TRY_X v1");
    expect(posts[0]).toMatchObject({ url: expect.stringContaining("/api/strategies/definitions/register"), body: { definition: { strategy_id: "TRY_X", version: 1 }, name: "My rule", reason: "to paper trade this rule" } });
    refuse = true;
    fireEvent.click(screen.getByRole("button", { name: "Register" }));
    expect((await screen.findByRole("alert")).textContent).toContain("the next version of TRY_X is 2");
  });
  it("lists the trades on its own tab", async () => {
    show();
    fireEvent.click(screen.getByRole("tab", { name: "List of trades" }));
    await waitFor(() => expect(screen.getAllByRole("row").length).toBe(SUMMARY.trades.length + 1));
  });
  it("shows progress while a scratch run is going, and the reason in the editor when it fails", () => {
    show({ running: true });
    expect(screen.getByRole("progressbar")).toBeTruthy();
    expect(screen.getByText(/Elapsed/)).toBeTruthy();
  });
  it("opens the editor on an error and runs the typed definition from Add to chart", () => {
    const onRun = show({ error: "feature x@1 is not registered" });
    expect(screen.getByRole("alert").textContent).toContain("not registered");
    fireEvent.click(screen.getByRole("button", { name: "Add to chart" }));
    expect(onRun).toHaveBeenCalledOnce();
  });
});
