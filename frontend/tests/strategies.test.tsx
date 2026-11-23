import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import StrategiesPage from "@/app/strategies/page";
import { Providers } from "@/app/providers";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn() }),
  usePathname: () => "/strategies",
  useSearchParams: () => new URLSearchParams(""),
}));

const OPTIONS = {
  universes: [
    { key: "nifty50", label: "Nifty 50" },
    { key: "nifty200", label: "Nifty 200" },
  ],
  timeframes: [
    { key: "1D", label: "Daily", available: true },
    { key: "1h", label: "1 hour", available: false },
  ],
  params: { trend_sma: [100, 200], entry_rsi: [20, 25, 30], near_high: [50, 60, 70, 80, 90], cooldown: [0, 10, 20, 40], max_positions: [5, 10, 20] },
};
const S = {
  config_id: "c1",
  name: "Cautious",
  strategy_id: "trend_pullback",
  universe: "nifty50",
  max_instruments: 20,
  timeframe: "1D",
  params: { trend_sma: 200, entry_rsi: 30, near_high: 90, cooldown: 20, max_positions: 10 },
  screen: null,
  in_use: false,
  stage: "RESEARCH",
  created_at: "2026-11-11T10:00:00+00:00",
};
const list = (strategies: unknown[]) => ({ label: "UNVALIDATED", options: OPTIONS, strategies });
const who = {
  user: { id: "u1", email: "jane@example.com", name: "Jane Roe", role: "TRADER", permissions: ["strategy:own"], mfa_enabled: true, enrolment_required: false, must_change_password: false },
};

const calls: { method: string; path: string; body: unknown }[] = [];
function backend(table: Record<string, unknown>) {
  calls.length = 0;
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const method = init?.method ?? "GET";
    calls.push({ method, path: url.pathname, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const hit = table[`${method} ${url.pathname}`];
    if (hit === undefined) return new Response(JSON.stringify({ detail: "no route" }), { status: 404 });
    const [status, body] = Array.isArray(hit) && typeof hit[0] === "number" ? (hit as [number, unknown]) : [200, hit];
    return new Response(JSON.stringify(body), { status });
  });
}
const mount = () => render(<Providers><StrategiesPage /></Providers>);
const posted = () => calls.filter((c) => c.method === "POST");
const ready = (strategies: unknown[], extra: Record<string, unknown> = {}) => ({ "GET /api/auth/me": who, "GET /api/strategies": list(strategies), ...extra });

beforeEach(() => {
  document.cookie = "csrf=tok";
});
afterEach(() => vi.unstubAllGlobals());

describe("the strategies list", () => {
  it("shows a saved screener by its rules and classes, and offers no change to its rules but can give it to the paper account", async () => {
    const screener = {
      ...S, config_id: "c9", name: "Dip buyer", strategy_id: "screener", universe: "segments", max_instruments: null, params: { max_positions: 10 },
      screen: { screen: { conditions: [{ field: "rsi_14", op: "lte", value: "40" }], match: "all", sort: "rsi_14", descending: false }, segments: ["large", "mid"] },
    };
    backend(ready([screener]));
    mount();
    expect(await screen.findByText("large + mid caps")).toBeInTheDocument();
    expect(screen.getByText("Screener: 1 condition, ranked by rsi_14, up to 10 stocks")).toBeInTheDocument();
    const row = screen.getByText("Dip buyer").closest("tr") as HTMLElement;
    expect(within(row).queryByRole("button", { name: "Change" })).not.toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Use in my trading account" })).toBeInTheDocument();
    expect(within(row).getByRole("button", { name: "Delete" })).toBeInTheDocument();
  });

  it("says it is unvalidated and shows each strategy's index, number of stocks, rules and whether the paper account uses it", async () => {
    backend(ready([S, { ...S, config_id: "c2", name: "Bolder", universe: "nifty200", max_instruments: null, in_use: true }]));
    mount();
    expect(await screen.findByText("Unvalidated research")).toBeInTheDocument();
    expect(await screen.findByText("Nifty 50, top 20 stocks")).toBeInTheDocument();
    expect(screen.getByText("Nifty 200, all stocks")).toBeInTheDocument();
    expect(screen.getAllByText(/Strong stocks in an uptrend of 200 days · buy a dip \(RSI < 30\) · hold until a strong sell signal · up to 10 stocks/).length).toBeGreaterThan(0);
    expect(screen.getByText("In use")).toBeInTheDocument();
    expect(screen.getByText("Not used")).toBeInTheDocument();
    const used = screen.getByText("Bolder").closest("tr") as HTMLElement;
    expect(within(used).queryByRole("button", { name: "Delete" })).not.toBeInTheDocument(); // one in use cannot be deleted
    expect(within(used).queryByRole("button", { name: "Use in my trading account" })).not.toBeInTheDocument();
  });

  it("invites the first strategy when there are none", async () => {
    backend(ready([]));
    mount();
    expect(await screen.findByText("No strategies yet")).toBeInTheDocument();
  });

  it("says so when the list cannot be loaded", async () => {
    backend({ "GET /api/auth/me": who });
    mount();
    expect(await screen.findByText("Could not load your strategies")).toBeInTheDocument();
  });
});

describe("hiding and showing", () => {
  const json = { ...S, config_id: "j1", name: "My JSON", strategy_id: "definition", params: {}, definition: { strategy_id: "TRY_X", version: 1, sha256: "abc", description: "Buy the strongest fifth." } };

  it("hides a strategy that is not in use, marks it Hidden and takes away its Use button, and shows it again", async () => {
    backend(ready([S], { "POST /api/strategies/c1/visibility": { ok: true } }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Hide Cautious" }));
    await waitFor(() => expect(posted()[0]).toMatchObject({ path: "/api/strategies/c1/visibility", body: { hidden: true } }));
    expect(await screen.findByText("Hidden: it is out of the chart dropdown and the paper-trading picker, and still saved.")).toBeInTheDocument();
    cleanup();
    backend(ready([{ ...S, hidden: true }], { "POST /api/strategies/c1/visibility": { ok: true } }));
    mount();
    expect((await screen.findAllByText("Hidden")).length).toBeGreaterThan(0);
    expect(screen.queryByRole("button", { name: "Use in my trading account" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show Cautious" }));
    await waitFor(() => expect(posted()[0]).toMatchObject({ body: { hidden: false } }));
  });

  it("cannot hide the strategy the account is running", async () => {
    backend(ready([{ ...S, in_use: true }]));
    mount();
    await screen.findByText("Cautious");
    expect(screen.queryByRole("button", { name: "Hide Cautious" })).not.toBeInTheDocument();
  });

  it("shows a registered JSON strategy with its rules and no Change button", async () => {
    backend(ready([json]));
    mount();
    expect(await screen.findByText(/JSON strategy TRY_X v1 \(registered, not editable\): Buy the strongest fifth\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Change" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide My JSON" })).toBeInTheDocument();
  });
});

describe("creating and changing", () => {
  it("creates a strategy from the chosen name, index, number of stocks, time frame and rules", async () => {
    backend(ready([], { "POST /api/strategies": { config_id: "new" } }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New strategy" }));
    fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "  Quick  " } });
    fireEvent.change(screen.getByLabelText("Index"), { target: { value: "nifty50" } });
    fireEvent.change(screen.getByLabelText("Number of stocks"), { target: { value: "30" } });
    fireEvent.change(screen.getByLabelText("Buy when the 5-day RSI is below"), { target: { value: "20" } });
    fireEvent.click(screen.getByRole("button", { name: "Create strategy" }));
    await waitFor(() =>
      expect(posted()[0]).toMatchObject({
        path: "/api/strategies",
        body: { name: "Quick", universe: "nifty50", max_instruments: 30, timeframe: "1D", params: { trend_sma: 200, entry_rsi: 20, near_high: 90, cooldown: 20, max_positions: 10 } },
      }),
    );
    expect(await screen.findByText("Strategy created.")).toBeInTheDocument();
  });

  it("creates a trend ride strategy with its own settings and none of the pullback's", async () => {
    backend(ready([], { "POST /api/strategies": { config_id: "new" } }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New strategy" }));
    fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "Ride" } });
    fireEvent.change(screen.getByLabelText("Strategy"), { target: { value: "trend_ride" } });
    expect(screen.queryByLabelText("Buy when the 5-day RSI is below")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Only buy a stock within this % of its 1-year high"), { target: { value: "70" } });
    fireEvent.change(screen.getByLabelText("After a sell signal, do not buy it again for (sessions)"), { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "Create strategy" }));
    await waitFor(() =>
      expect(posted()[0]).toMatchObject({
        path: "/api/strategies",
        body: { name: "Ride", strategy_id: "trend_ride", params: { breakout: 20, near_high: 70, cooldown: 0, max_positions: 10 } },
      }),
    );
    expect((posted()[0]?.body as { params: Record<string, number> }).params).not.toHaveProperty("trend_sma");
  });

  it("creates the frozen breakout strategy with 10 stocks and lets the number be changed to 20, with none of the other settings", async () => {
    backend(ready([], { "POST /api/strategies": { config_id: "new" } }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New strategy" }));
    fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "Breakout" } });
    fireEvent.change(screen.getByLabelText("Strategy"), { target: { value: "breakout_ride" } });
    for (const gone of ["Buy when the 5-day RSI is below", "Only buy a stock within this % of its 1-year high", "After a sell signal, do not buy it again for (sessions)"]) expect(screen.queryByLabelText(gone)).not.toBeInTheDocument();
    const slots = screen.getByLabelText("Most stocks held at once") as HTMLSelectElement;
    expect([...slots.options].map((o) => o.value)).toEqual(["10", "20"]);
    expect(slots.value).toBe("10"); // the primary setting
    fireEvent.click(screen.getByRole("button", { name: "Create strategy" }));
    await waitFor(() => expect(posted()[0]).toMatchObject({ body: { name: "Breakout", strategy_id: "breakout_ride", params: { max_positions: 10 } } }));
    expect(Object.keys((posted()[0]?.body as { params: Record<string, number> }).params)).toEqual(["max_positions"]);
  });

  it("creates the rise-odds basket with no settings of its own, and says what paper cash it needs", async () => {
    backend(ready([], { "POST /api/strategies": { config_id: "new" } }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New strategy" }));
    fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "Rise basket" } });
    fireEvent.change(screen.getByLabelText("Strategy"), { target: { value: "rise_tilt" } });
    for (const gone of ["Most stocks held at once", "Buy when the 5-day RSI is below", "Only buy a stock within this % of its 1-year high"]) expect(screen.queryByLabelText(gone)).not.toBeInTheDocument();
    expect(screen.getByText(/about Rs 20 lakh of paper cash/)).toBeInTheDocument();
    expect(screen.getByText(/loses at double the trading cost/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create strategy" }));
    await waitFor(() => expect(posted()[0]).toMatchObject({ body: { name: "Rise basket", strategy_id: "rise_tilt", params: {} } }));
  });

  it("lists a saved rise-odds basket with its frozen rule in words", async () => {
    backend(ready([{ ...S, name: "Rise basket", strategy_id: "rise_tilt", params: {}, universe: "nifty500", max_instruments: null }]));
    mount();
    expect(await screen.findByText(/Rise odds basket v1 \(frozen\): weekly, the stocks ranked 95 or more/)).toBeInTheDocument();
  });

  it("changes a saved breakout strategy from 10 to 20 stocks", async () => {
    const saved = { ...S, name: "Breakout", strategy_id: "breakout_ride", params: { max_positions: 10 } };
    backend(ready([saved], { "POST /api/strategies/c1": { ok: true } }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    fireEvent.change(await screen.findByLabelText("Most stocks held at once"), { target: { value: "20" } });
    fireEvent.click(screen.getByRole("button", { name: "Save strategy" }));
    await waitFor(() => expect(posted()[0]).toMatchObject({ path: "/api/strategies/c1", body: { strategy_id: "breakout_ride", params: { max_positions: 20 } } }));
  });

  it("needs a name, refuses a nonsense number of stocks, and only offers the daily time frame", async () => {
    backend(ready([]));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New strategy" }));
    const create = await screen.findByRole("button", { name: "Create strategy" });
    expect(create).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "X" } });
    expect(create).toBeEnabled();
    fireEvent.change(screen.getByLabelText("Number of stocks"), { target: { value: "3" } });
    expect(screen.getByText("Enter a whole number from 5 to 500, or leave it empty.")).toBeInTheDocument();
    expect(create).toBeDisabled();
    const frames = within(screen.getByLabelText("Time frame")).getAllByRole("option");
    expect(frames.map((o) => [o.textContent, (o as HTMLOptionElement).disabled])).toEqual([["Daily", false], ["1 hour (not available yet)", true]]);
    expect(posted()).toHaveLength(0);
  });

  it("shows the server's reason when the name is taken", async () => {
    backend(ready([], { "POST /api/strategies": [400, { detail: "you already have a strategy with that name" }] }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "New strategy" }));
    fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "Cautious" } });
    fireEvent.click(screen.getByRole("button", { name: "Create strategy" }));
    expect(await screen.findByText("you already have a strategy with that name")).toBeInTheDocument();
  });

  it("changes an existing strategy, starting from its current choices, and warns when the paper account uses it", async () => {
    backend(ready([{ ...S, in_use: true }], { "POST /api/strategies/c1": { ok: true } }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    expect(await screen.findByLabelText("Name")).toHaveValue("Cautious");
    expect(screen.getByLabelText("Index")).toHaveValue("nifty50");
    expect(screen.getByLabelText("Number of stocks")).toHaveValue("20");
    expect(screen.getByText(/Your trading account uses this strategy/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Number of stocks"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save strategy" }));
    await waitFor(() => expect(posted()[0]).toMatchObject({ path: "/api/strategies/c1", body: { name: "Cautious", max_instruments: null } }));
    expect(await screen.findByText("Strategy saved.")).toBeInTheDocument();
  });

  it("closes the dialog without saving when cancelled", async () => {
    backend(ready([S]));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Change" }));
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByLabelText("Name")).not.toBeInTheDocument());
    expect(posted()).toHaveLength(0);
  });
});

describe("using and deleting", () => {
  it("gives the paper account a strategy", async () => {
    backend(ready([S], { "POST /api/strategies/c1/use": { ok: true } }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Use in my trading account" }));
    await waitFor(() => expect(posted()[0]?.path).toBe("/api/strategies/c1/use"));
    expect(await screen.findByText("Your trading account now uses this strategy.")).toBeInTheDocument();
  });

  it("asks before deleting and then deletes", async () => {
    backend(ready([S], { "POST /api/strategies/c1/delete": { ok: true } }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect(posted()).toHaveLength(0);
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    await waitFor(() => expect(posted()[0]?.path).toBe("/api/strategies/c1/delete"));
    expect(await screen.findByText("Strategy deleted.")).toBeInTheDocument();
  });

  it("shows the server's reason when giving the strategy fails", async () => {
    backend(ready([S], { "POST /api/strategies/c1/use": [400, { detail: "no paper account yet" }] }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Use in my trading account" }));
    expect(await screen.findByText("no paper account yet")).toBeInTheDocument();
  });
});


describe("the stage of a strategy", () => {
  const HISTORY = { label: "UNVALIDATED", stage: "PAPER", history: [{ change_id: 1, from_stage: "RESEARCH", to_stage: "PAPER", approver: "Jane", at: "2026-11-12T06:00:00+00:00", run_id: null, reason: "prove the plumbing", waived: ["entered paper under the owner's waiver: the strategy is unvalidated research"] }] };
  it("shows each strategy's stage, its history with the waiver, and moves it with a reason", async () => {
    backend(ready([{ ...S, stage: "PAPER" }], { "GET /api/strategies/c1/stage": HISTORY, "POST /api/strategies/c1/stage": { stage: "RESEARCH" } }));
    render(<Providers><StrategiesPage /></Providers>);
    expect(await screen.findByText("Paper trading")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Stage" }));
    expect(await screen.findByText(/prove the plumbing/)).toBeInTheDocument();
    expect(screen.getByText(/entered paper under the owner's waiver/)).toBeInTheDocument();
    const move = screen.getByRole("button", { name: "Move" });
    expect(move).toBeDisabled(); // a reason is required
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "rethinking it" } });
    fireEvent.click(move);
    await waitFor(() => expect(posted().find((c) => c.path === "/api/strategies/c1/stage")?.body).toEqual({ to_stage: "RESEARCH", reason: "rethinking it", run_id: null }));
  });
  it("asks for the justifying run to go live and shows why the server refuses", async () => {
    backend(ready([{ ...S, stage: "PAPER" }], { "GET /api/strategies/c1/stage": HISTORY, "POST /api/strategies/c1/stage": [400, { detail: "not eligible to go live: placeholder cost model" }] }));
    render(<Providers><StrategiesPage /></Providers>);
    fireEvent.click(await screen.findByRole("button", { name: "Stage" }));
    fireEvent.change(await screen.findByLabelText("Move to"), { target: { value: "LIVE" } });
    fireEvent.change(screen.getByLabelText("Backtest run that justifies it"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "validated" } });
    fireEvent.click(screen.getByRole("button", { name: "Move" }));
    expect(await screen.findByText(/not eligible to go live: placeholder cost model/)).toBeInTheDocument();
    expect(posted().find((c) => c.path === "/api/strategies/c1/stage")?.body).toEqual({ to_stage: "LIVE", reason: "validated", run_id: 5 });
  });
  it("lets the owner waive the backtest for live, only by ticking a box that says every order still needs manual approval", async () => {
    backend(ready([{ ...S, stage: "PAPER" }], { "GET /api/strategies/c1/stage": HISTORY, "POST /api/strategies/c1/stage": { stage: "LIVE" } }));
    render(<Providers><StrategiesPage /></Providers>);
    fireEvent.click(await screen.findByRole("button", { name: "Stage" }));
    expect(screen.queryByLabelText(/Waive the backtest/)).not.toBeInTheDocument(); // only when going live
    fireEvent.change(await screen.findByLabelText("Move to"), { target: { value: "LIVE" } });
    const waive = screen.getByLabelText(/Waive the backtest requirement/);
    expect(waive).not.toBeChecked(); // never on by default
    expect(screen.getByText(/every order still needs your manual approval/i)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "first small real order" } });
    fireEvent.click(waive);
    fireEvent.click(screen.getByRole("button", { name: "Move" }));
    await waitFor(() => expect(posted().find((c) => c.path === "/api/strategies/c1/stage")?.body).toEqual({ to_stage: "LIVE", reason: "first small real order", run_id: null, waive_backtest: true }));
  });
  it("offers only the next step up and any step down", async () => {
    backend(ready([S], { "GET /api/strategies/c1/stage": { ...HISTORY, stage: "RESEARCH", history: [] } }));
    render(<Providers><StrategiesPage /></Providers>);
    fireEvent.click(await screen.findByRole("button", { name: "Stage" }));
    const to = await screen.findByLabelText("Move to");
    expect(within(to).getAllByRole("option").map((o) => o.textContent)).toEqual(["Paper trading"]); // research cannot jump to live
    expect(await screen.findByText(/No moves yet/)).toBeInTheDocument();
  });
});

describe("generated strategy definitions", () => {
  const D = { strategy_id: "ALPHA_RET_20D_H20", version: 1, description: "d", rebalance: "MONTHLY", max_positions: 20, plain: { when: "Once a month", summary: "Once a month: buy the 20% of stocks with the highest price change over the last month; sell when one falls into the 50% with the lowest.", buy: "Buy a stock when it is among the 20% of stocks with the highest price change over the last month.", sell: "Sell it when it falls into the 50% with the lowest.", size: "Hold at most 20 stocks, each the same size (never more than 10% of the money in one)." }, entry: "ret_20d TOP_PERCENT 20", exit: "ret_20d BOTTOM_PERCENT 50", created_by: "agent", created_at: "2026-11-16T10:00:00+00:00", experiment_id: null, study_name: null, study: "none", trials_done: 0, verdict: null, earlier_verdict: null, hidden: false };

  it("lists each definition and points at the pipeline page to run it: there is no run button here", async () => {
    backend(ready([], { "GET /api/intel/definitions": { definitions: [D] } }));
    mount();
    expect(await screen.findByText(/Once a month: buy the 20% of stocks with the highest price change/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Run/ })).not.toBeInTheDocument();
    expect(screen.getByText(/run them from the Strategy pipeline page/)).toBeInTheDocument();
  });

  it("hides a definition from the list, and shows it again from the hidden ones", async () => {
    const table: Record<string, unknown> = ready([], { "GET /api/intel/definitions": { definitions: [D] }, "POST /api/strategies/definitions/ALPHA_RET_20D_H20/1/visibility": { ok: true } });
    backend(table);
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Hide ALPHA_RET_20D_H20 v1" }));
    table["GET /api/intel/definitions"] = { definitions: [{ ...D, hidden: true }] }; // what the server answers once it is hidden
    await waitFor(() => expect(posted()[0]).toMatchObject({ path: "/api/strategies/definitions/ALPHA_RET_20D_H20/1/visibility", body: { hidden: true } }));
    fireEvent.click(await screen.findByRole("button", { name: "Show hidden (1)" }));
    expect(await screen.findByRole("button", { name: "Show ALPHA_RET_20D_H20 v1" })).toBeInTheDocument();
  });

  it("links an existing study", async () => {
    backend(ready([], { "GET /api/intel/definitions": { definitions: [{ ...D, experiment_id: 13, study_name: "ALPHA_RET_20D_H20 v1 2016-2022", study: "judged", trials_done: 9, verdict: false, earlier_verdict: null, hidden: false }, { ...D, strategy_id: "ALPHA_VOL_20D_H5", experiment_id: 14, study: "running" }] } }));
    mount();
    const links = await screen.findAllByRole("link", { name: "Open study" });
    expect(links.map((l) => l.getAttribute("href"))).toEqual(["/research/studies/13", "/research/studies/14"]);
  });
});
