import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import BacktestsPage from "@/app/research/backtests/page";
import DashboardPage from "@/app/dashboard/page";
import { createSeriesMarkers } from "lightweight-charts";
import { AuthProvider } from "@/lib/auth";
import InstrumentsPage from "@/app/data/instruments/page";
import { shiftDays, todayIST } from "@/lib/timeframes";
import SystemPage from "@/app/system/page";
import { benchmarkDetail, dashboard, route } from "./fixtures";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
  usePathname: () => "/dashboard",
}));
const scale = vi.hoisted(() => ({ range: { from: 0, to: 100 } as { from: number; to: number } | null, set: vi.fn(), fit: vi.fn(), update: vi.fn() }));
vi.mock("lightweight-charts", () => {
  const series = () => ({ setData: vi.fn(), update: scale.update, createPriceLine: vi.fn(() => ({})), removePriceLine: vi.fn(), coordinateToPrice: vi.fn(() => 100), priceToCoordinate: vi.fn(() => 50) });
  return {
    ColorType: { Solid: "solid" },
    CrosshairMode: { Normal: 0 },
    LineStyle: { Dashed: 2 },
    PriceScaleMode: { Normal: 0, Logarithmic: 1 },
    CandlestickSeries: "Candlestick",
    LineSeries: "Line",
    AreaSeries: "Area",
    HistogramSeries: "Histogram",
    createSeriesMarkers: vi.fn(),
    createChart: () => ({
      addSeries: series,
      removeSeries: vi.fn(),
      panes: () => [{ getHeight: () => 400, setHeight: vi.fn(), getHTMLElement: () => document.createElement("div") }],
      takeScreenshot: vi.fn(),
      priceScale: () => ({ applyOptions: vi.fn() }),
      timeScale: () => ({ fitContent: scale.fit, getVisibleLogicalRange: () => scale.range, setVisibleLogicalRange: scale.set, getVisibleRange: () => null, setVisibleRange: vi.fn(), subscribeVisibleLogicalRangeChange: vi.fn(), unsubscribeVisibleLogicalRangeChange: vi.fn(), timeToCoordinate: vi.fn(() => 10), width: vi.fn(() => 800), height: vi.fn(() => 28), coordinateToLogical: vi.fn(() => 0) }),
      applyOptions: vi.fn(),
      subscribeCrosshairMove: vi.fn((handler: unknown) => {
        (globalThis as Record<string, unknown>).__crosshairMove = handler; // lets a test hover a bar
      }),
      unsubscribeCrosshairMove: vi.fn(),
      subscribeClick: vi.fn(),
      unsubscribeClick: vi.fn(),
      remove: vi.fn(),
    }),
  };
});

function wrap(ui: ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.pushState({}, "", "/");
});

describe("Dashboard", () => {
  it("shows ingested, validated, eligible and gate states separately for each series", async () => {
    vi.stubGlobal("fetch", route({ "/api/dashboard": dashboard }));
    wrap(<DashboardPage />);
    const net = (await screen.findByText("Nifty 50 Net Total Return Index")).closest("tr") as HTMLElement;
    expect(within(net).getByText("no (see findings)")).toBeInTheDocument(); // not technically validated
    expect(within(net).getAllByText("eligible").length).toBe(1); // daily research only
    expect(within(net).getByText("not eligible")).toBeInTheDocument(); // gate
    expect(within(net).getByText("blocked")).toBeInTheDocument(); // intraday
    expect(screen.getByText(/Benchmark gate: disabled/)).toBeInTheDocument();
    expect(screen.getByText("not persisted yet")).toBeInTheDocument();
    const platform = (screen.getByText("Platform status").closest("section") as HTMLElement);
    expect(within(platform).getByText("attention")).toBeInTheDocument();
    expect(within(platform).getByText(/No Kite data feed is connected/)).toBeInTheDocument();
    expect(within(platform).getByText(/11 scheduled jobs have never run/)).toBeInTheDocument();
    expect(screen.getByText("redis not configured")).toBeInTheDocument();
    const fresh = screen.getByTestId("freshness");
    expect(fresh).toHaveTextContent("data current");
    expect(fresh).toHaveTextContent("Fri, 6 Nov 2026"); // the latest session, not a day-count
    expect(fresh).toHaveTextContent("Mon, 9 Nov 2026");
    expect(screen.getByTestId("pending-review")).toHaveTextContent("529");
    expect(screen.getByTestId("provisional")).toHaveTextContent("10");
    expect(screen.getByText("quarantined: 0")).toBeInTheDocument();
    expect(screen.getByText("holiday / no file: 100")).toBeInTheDocument(); // days the exchange published nothing
    const syncs = screen.getByRole("table", { name: "Scheduled syncs" });
    const ok = within(syncs).getByText("bhavcopy-daily").closest("tr") as HTMLElement;
    expect(within(ok).getByText("ok")).toBeInTheDocument();
    expect(within(ok).getByText("Mon..Fri 18:30 IST")).toBeInTheDocument();
    expect(within(ok).getAllByText(/18:15 IST/).length).toBeGreaterThan(0); // 12:45 UTC, in exchange time
    const bad = within(syncs).getByText("kite-reconcile").closest("tr") as HTMLElement;
    expect(within(bad).getByText("failed")).toBeInTheDocument();
    expect(within(bad).getByText(/reconcile_kite_prices.py exited 3/)).toBeInTheDocument();
    expect(within(bad).getByText(/12 Nov.*20:01 IST/)).toBeInTheDocument(); // the last success (the day before), kept apart from the failed last run
    const never = within(syncs).getByText("fundamentals-daily").closest("tr") as HTMLElement;
    expect(within(never).getByText("never run")).toBeInTheDocument();
    expect(screen.queryByText(/not published/)).not.toBeInTheDocument();
  });

  it("says everything is fine when there is nothing to report, and DOWN loudly when the data is gone", async () => {
    vi.stubGlobal("fetch", route({ "/api/dashboard": { ...dashboard, platform: { status: "OK", reasons: [] } } }));
    const { unmount } = wrap(<DashboardPage />);
    const ok = within((await screen.findByText("Platform status")).closest("section") as HTMLElement);
    expect(ok.getByText("ok")).toBeInTheDocument();
    expect(ok.getByText("Everything is current and every scheduled job is on time.")).toBeInTheDocument();
    unmount();
    vi.stubGlobal("fetch", route({ "/api/dashboard": { ...dashboard, platform: { status: "DOWN", reasons: [{ level: "down", text: "No price data is loaded yet." }] } } }));
    wrap(<DashboardPage />);
    const down = within((await screen.findByText("Platform status")).closest("section") as HTMLElement);
    expect(down.getByText("down")).toBeInTheDocument();
    expect(down.getByText("No price data is loaded yet.")).toBeInTheDocument();
  });

  it("says plainly when the API cannot be reached", async () => {
    vi.stubGlobal("fetch", route({}));
    wrap(<DashboardPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load the dashboard");
  });
});

describe("Benchmark detail", () => {
  it("does not let an unresolved benchmark read as fully validated", async () => {
    window.history.pushState({}, "", "/data/benchmarks?id=3");
    vi.stubGlobal("fetch", route({ "/api/benchmarks/3": benchmarkDetail, "/api/benchmarks/3/levels": { levels: [{ date: "2000-01-03", level: "1688.44" }, { date: "2026-11-06", level: "33034.81" }], total_observations: 6676, returned: 2, downsampled: true, method: "min-max per bucket (extremes preserved)" } }));
    const { default: BenchmarksPage } = await import("@/app/data/benchmarks/page");
    wrap(<BenchmarksPage />);
    expect(await screen.findByText(/1 unresolved finding apply/)).toBeInTheDocument();
    expect(screen.getByText("Active findings (1)")).toBeInTheDocument();
    expect(screen.getByText("Resolved findings (1)")).toBeInTheDocument();
    expect(screen.getByText("technical not passed")).toBeInTheDocument();
    expect(screen.getByText("U02")).toBeInTheDocument();
    expect(screen.getAllByText(/Historical session hours are not verified/).length).toBeGreaterThan(0); // blocker and finding
    expect(screen.getByText(/no historical session hours are held as evidence/)).toBeInTheDocument();
    expect(screen.getByText("gate disabled")).toBeInTheDocument();
    // per-series dependencies, not just the all-series totals
    expect(screen.getByText("weekday by calendar rule only; no exchange evidence")).toBeInTheDocument();
    expect(screen.getByText("no value; exchange files either side chain over the day")).toBeInTheDocument();
    expect(screen.getByText(/All four series together/)).toBeInTheDocument();
    // existence, kind and hours are separate facts and the UI never calls a session "special"
    const props = screen.getByText(/listed special sessions: what is established/).parentElement as HTMLElement;
    expect(within(props).getByText("Session existence").closest("tr")).toHaveTextContent("confirmed");
    expect(within(props).getByText("Session kind").closest("tr")).toHaveTextContent("unconfirmed: 32");
    expect(within(props).getByText("Opening time").closest("tr")).toHaveTextContent("unknown: 32");
    expect(within(props).getByText("Closing time").closest("tr")).toHaveTextContent("unknown: 32");
    expect(screen.queryByText(/confirmed special/i)).not.toBeInTheDocument();
    // chart controls and the down-sampling disclosure
    expect(screen.getByRole("button", { name: "All" })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByTestId("sampling-note")).toHaveTextContent("Showing 2 of 6,676 observations: down-sampled, every peak and trough kept");
    expect(await screen.findByTestId("level-legend")).toHaveTextContent("2026-11-06 level 33034.81");
    expect(screen.getByText("legacy report format")).toBeInTheDocument();
  });
});

describe("Backtests", () => {
  const run = (id: number, metrics: Record<string, unknown>) => ({ run_id: id, strategy_id: "trend_pullback", strategy_version: "1", reader_mode: "research", created_at: "2026-11-12T06:00:00+00:00", metrics, accounting_complete: true, ledger_reconciled: true, result_hash: "abc", label: null, study: null });
  it("says so when there are no runs, and does not offer a run it cannot make", async () => {
    vi.stubGlobal("fetch", route({ "/api/backtests": { items: [], total: 0, limit: 50, offset: 0 } }));
    wrap(<BacktestsPage />);
    expect(await screen.findByText("No runs yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /run backtest/i })).not.toBeInTheDocument();
  });
  it("names the study a run belongs to and labels the verdict's stress runs so they are not mistaken for trials", async () => {
    vi.stubGlobal("fetch", route({ "/api/backtests": { items: [{ ...run(5, {}), label: "verdict: 2x costs", study: { experiment_id: 7, name: "My study" } }], total: 1, limit: 50, offset: 0 } }));
    wrap(<BacktestsPage />);
    expect(await screen.findByText("verdict: 2x costs")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "My study" })).toHaveAttribute("href", "/research/studies/7");
  });
  it("lists each run with its return and a link to the full report", async () => {
    vi.stubGlobal("fetch", route({ "/api/backtests": { items: [run(2, { total_return: 1.1553, cagr: 0.14, max_drawdown: -0.27 }), run(3, { total_return: -0.05 })], total: 2, limit: 50, offset: 0 } }));
    wrap(<BacktestsPage />);
    const link = await screen.findByRole("link", { name: "#2 · view report" });
    expect(link).toHaveAttribute("href", "/research/backtests/2");
    const row = link.closest("tr") as HTMLElement;
    expect(within(row).getByText("115.5%")).toBeInTheDocument();
    expect(within(row).getByText("-27.0%")).toBeInTheDocument();
    expect(within(screen.getByRole("link", { name: "#3 · view report" }).closest("tr") as HTMLElement).getByText("-5.0%")).toBeInTheDocument();
  });
});

describe("System Activity", () => {
  const row = (id: number, status: string) => ({ id, source: "nse", dataset: "bhav", partition: `2022-08-0${id}`, status, at: "2026-11-07T10:00:00+00:00" });
  const activity = (offset: number, items: ReturnType<typeof row>[]) => ({
    ingestion: { items, total: 30, limit: 25, offset },
    validations: [{ benchmark_id: 1, name: "Nifty 200 TRI", latest: null }],
    backtests: [],
    jobs: { persisted: false, note: "job runtime and resource use are not recorded" },
  });

  it("calls a day the exchange published no file a holiday / no file, not an alarming status", async () => {
    vi.stubGlobal("fetch", route({ "/api/system/activity": activity(0, [row(1, "not_published")]) }));
    wrap(<SystemPage />);
    expect(await screen.findByText("holiday / no file")).toBeInTheDocument();
    expect(screen.queryByText("not published")).not.toBeInTheDocument();
  });

  it("flags a quarantined partition as a problem and lists each date only once", async () => {
    vi.stubGlobal("fetch", route({ "/api/system/activity": activity(0, [row(3, "quarantined"), row(1, "loaded")]) }));
    wrap(<SystemPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("1 partition(s) on this page are currently quarantined: 2022-08-03");
    expect(screen.queryByText(/superseded/)).not.toBeInTheDocument();
    expect(screen.getByText("Nifty 200 TRI")).toBeInTheDocument();
    expect(screen.getByText("never validated")).toBeInTheDocument();
    expect(screen.getByText("job runtime and resource use are not recorded")).toBeInTheDocument();
    expect(screen.getByText("1-2 of 30 events")).toBeInTheDocument();
  });

  it("pages through the log", async () => {
    const calls: string[] = [];
    vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
      const url = new URL(String(input));
      calls.push(url.searchParams.get("offset") ?? "");
      return new Response(JSON.stringify(activity(Number(url.searchParams.get("offset")), [row(1, "loaded")])));
    });
    wrap(<SystemPage />);
    expect(await screen.findByRole("button", { name: "Newer" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Older" }));
    await waitFor(() => expect(calls).toContain("25"));
    expect(await screen.findByText("26-26 of 30 events")).toBeInTheDocument();
  });
});

describe("Data Explorer", () => {
  const inst = { id: 7, symbol: "XYZ", isin: "INE000A01010", name: "Xyz Ltd", status: "active", listed_on: null, delisted_on: null };
  const detail = { ...inst, bars: { first: "2024-01-01", last: "2024-12-31", count: 250 }, actions: [{ ex_date: "2024-06-12", kind: "bonus", status: "review", num: "1", den: "1", amount: null, subject: "Bonus 1:1" }], upcoming: [] as { ex_date: string; kind: string; status: string; num: string | null; den: string | null; amount: string | null; subject: string | null }[] };
  const bars = {
    adjust: "none",
    timeframe: "1d",
    adjustment_version: "a7ca8ba234cb8b8a",
    source: "nse",
    clean: false,
    bars: [
      { date: "2024-06-10", open: "99", high: "100", low: "98", close: "99.5", volume: "900", factor: "1" },
      { date: "2024-06-11", open: "100", high: "101", low: "99", close: "100.5", volume: "1000", factor: "1" },
    ],
    unapplied: [{ kind: "demerger", ex_date: "2024-07-01" }],
    provisional: [],
  };

  it("shows announced future actions in their own card, apart from the history, and nothing when none are announced", async () => {
    const soon = { ex_date: "2026-11-24", kind: "dividend", status: "ok", num: null, den: null, amount: "7", subject: "Interim Dividend - Rs 7 Per Share" };
    const withUpcoming = { ...detail, upcoming: [soon] };
    const routes = (d: unknown) => route({ "/api/instruments": [inst], "/api/instruments/7": d, "/api/instruments/7/bars": bars, "/api/instruments/7/fundamentals": { instrument_id: 7, symbol: "XYZ", bases: [], basis: null, periods: [] }, "/api/nse/instrument/7": { symbol: "XYZ", delivery: [], holdings: [], insider: [], deals: [] } });
    vi.stubGlobal("fetch", routes(withUpcoming));
    const { unmount } = wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
    fireEvent.change(screen.getByLabelText("Symbol, ISIN or name"), { target: { value: "xy" } });
    fireEvent.click(await screen.findByRole("button", { name: /XYZ/ }));
    const card = (await screen.findByText("Coming up")).closest("section") as HTMLElement;
    expect(within(card).getByText("2026-11-24")).toBeInTheDocument();
    expect(within(card).getByText(/not applied to prices until the ex-date/)).toBeInTheDocument();
    const history = screen.getByTestId("actions-scroll");
    expect(within(history).queryByText("2026-11-24")).not.toBeInTheDocument(); // it is not history yet
    unmount();
    vi.stubGlobal("fetch", routes(detail));
    wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
    fireEvent.change(screen.getByLabelText("Symbol, ISIN or name"), { target: { value: "xy" } });
    fireEvent.click(await screen.findByRole("button", { name: /XYZ/ }));
    await screen.findByTestId("actions-scroll");
    expect(screen.queryByText("Coming up")).not.toBeInTheDocument();
  });

  it("lists corporate actions newest first in a list whose scrollbar is always visible", async () => {
    const action = (ex_date: string, kind: string) => ({ ex_date, kind, status: "ok", num: null, den: null, amount: "5", subject: `${kind} ${ex_date}` });
    const long = { ...detail, actions: [action("2005-07-11", "dividend"), action("2015-03-02", "dividend"), action("2026-10-14", "dividend")] }; // the API sends oldest first
    vi.stubGlobal("fetch", route({ "/api/instruments": [inst], "/api/instruments/7": long, "/api/instruments/7/bars": bars, "/api/instruments/7/fundamentals": { instrument_id: 7, symbol: "XYZ", bases: [], basis: null, periods: [] }, "/api/nse/instrument/7": { symbol: "XYZ", delivery: [], holdings: [], insider: [], deals: [] } }));
    wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
    fireEvent.change(screen.getByLabelText("Symbol, ISIN or name"), { target: { value: "xy" } });
    fireEvent.click(await screen.findByRole("button", { name: /XYZ/ }));
    const area = await screen.findByTestId("actions-scroll");
    const dates = within(area).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell")[0]?.textContent);
    expect(dates).toEqual(["2026-10-14", "2015-03-02", "2005-07-11"]);
    expect(area).toHaveClass("overflow-y-auto"); // it scrolls, so the user must be able to see that
    expect(area.className).not.toMatch(/scrollbar-width:none|webkit-scrollbar/); // nothing hides the scrollbar
    expect(area).toHaveAttribute("tabindex", "0"); // and the keyboard can scroll it
    expect(screen.getByText("3 actions, newest first.")).toBeInTheDocument();
  });

  it("labels the price basis, shows the adjustment version and surfaces data-quality warnings", async () => {
    vi.stubGlobal("fetch", route({ "/api/market/context": { symbol: "XYZ", name: "Xyz Ltd", as_of: "2026-11-17", adjusted: false, regime: { label: "uptrend", nifty_close: 22590, as_of: "2026-11-17" }, sector: { name: "IT", n: 25, window: 20, sector_ret: 3.1, market_ret: 1.2, verdict: "outperforming" }, strength: { ret_60d: 12.4, nifty_ret_60d: 2.7, sector_ret_60d: 5.5 }, momentum: { rsi: 61.2, adx: 27.4, adx_label: "strong trend", ema_trend: "above" }, breakout: { above_20d_high: true, high_20d: 1480.5, breakout: "crossed today", new_52w_high: false, high_52w: 1520, extension_atr: 3.4 } }, "/api/instruments": [inst], "/api/instruments/7": detail, "/api/instruments/7/bars": bars, "/api/instruments/7/fundamentals": { instrument_id: 7, symbol: "XYZ", bases: [], basis: null, periods: [] }, "/api/nse/instrument/7": { symbol: "XYZ", delivery: [], holdings: [], insider: [], deals: [] } }));
    wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
    fireEvent.change(screen.getByLabelText("Symbol, ISIN or name"), { target: { value: "xy" } });
    fireEvent.click(await screen.findByRole("button", { name: /XYZ/ }));
    expect(await screen.findByText("basis: Raw (as traded)")).toBeInTheDocument();
    expect(screen.getByText("prices: NSE bhavcopy")).toBeInTheDocument();
    expect(screen.getByText("adjustment version a7ca8ba234cb8b8a")).toBeInTheDocument();
    expect(screen.getByText("data-quality warnings")).toBeInTheDocument();
    expect(screen.getByTestId("ohlc-legend")).toHaveTextContent("C 100.5");
    expect(screen.getByTestId("ohlc-legend")).toHaveTextContent("factor 1");
    expect(screen.getByText("1:1 (shares after : before)")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent("demerger 2024-07-01");
    expect(screen.getByTestId("price-chart")).toBeInTheDocument();
    // the rail: tools by group with flyouts, undo/redo in the top bar, and a strategy loader that is honestly disabled
    expect(screen.getByRole("button", { name: "Cursor" })).toHaveAttribute("aria-pressed", "true");
    fireEvent.click(screen.getByRole("button", { name: "Lines tools" }));
    const menu = within(screen.getByRole("menu", { name: "Lines" }));
    for (const tool of ["Trend line", "Ray", "Extended line", "Horizontal line", "Horizontal ray", "Vertical line", "Cross line", "Arrow"]) expect(menu.getByRole("menuitem", { name: new RegExp(tool) })).toBeInTheDocument();
    expect(menu.getByRole("menuitem", { name: /Trend line/ })).toHaveTextContent("Alt+T");
    fireEvent.click(menu.getByRole("menuitem", { name: /^Trend line/ }));
    expect(screen.getByTestId("tool-hint")).toHaveTextContent("Trend line: click two points");
    for (const group of ["Channels", "Shapes", "Fibonacci", "Measure", "Forecast", "Annotation"]) expect(screen.getByRole("button", { name: `${group} tools` })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Magnet" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Undo" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Redo" })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Objects \(0\)/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Screenshot" })).toBeEnabled();
    expect(screen.getByRole("group", { name: "Chart type" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "1Y" })).toBeInTheDocument();
    expect(screen.getByLabelText("Strategy")).toBeEnabled(); // the built-in hold signal is always offered on a daily chart, with no saved strategy at all
    expect(screen.getByText("Bonus 1:1")).toBeInTheDocument();
    expect(screen.getByText("review")).toBeInTheDocument(); // an unverified action is not shown as verified
    expect(screen.queryByLabelText("Price basis")).not.toBeInTheDocument(); // no basis dropdown: prices are shown as traded
    const kept = new Map<string, string>(); // a stand-in for the browser's storage, empty at the start
    vi.stubGlobal("localStorage", { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) });
    const auto = screen.getByRole("button", { name: "Auto analysis" });
    expect(auto).toHaveAttribute("aria-pressed", "false");
    expect(screen.queryByRole("group", { name: "Auto analysis layers" })).not.toBeInTheDocument();
    fireEvent.click(auto);
    expect(auto).toHaveAttribute("aria-pressed", "true");
    const layers = screen.getByRole("group", { name: "Auto analysis layers" });
    for (const name of ["Support and resistance", "Trend lines", "Pivot points", "Fibonacci retracement", "Range high and low", "Volume profile", "Candlestick patterns"]) expect(within(layers).getByRole("checkbox", { name: new RegExp(name) })).toBeChecked();
    expect(within(layers).getByRole("checkbox", { name: /Channels/ })).not.toBeChecked(); // channels start off: they are the busiest layer
    fireEvent.click(within(layers).getByRole("checkbox", { name: /Pivot points/ }));
    expect(within(layers).getByRole("checkbox", { name: /Pivot points/ })).not.toBeChecked();
    await waitFor(() => expect(JSON.parse(localStorage.getItem("chart.autoAnalysis.v1") ?? "null")).toMatchObject({ on: true }));
    expect(JSON.parse(localStorage.getItem("chart.autoAnalysis.v1") ?? "{}").kinds).not.toContain("pivots"); // the choice is remembered in this browser
    const ctx = screen.getByRole("button", { name: "Market context" });
    expect(ctx).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(ctx);
    expect(ctx).toHaveAttribute("aria-pressed", "true");
    const panel = within(screen.getByRole("group", { name: "Market context details" }));
    expect(panel.getByText(/not a buy or sell signal and not a prediction of direction/)).toBeInTheDocument();
    expect(await screen.findByLabelText("Market regime")).toHaveTextContent("Uptrend");
    expect(screen.getByLabelText("Sector strength")).toHaveTextContent("IT is outperforming the market over 20 sessions: median +3.1% against +1.2%");
    expect(screen.getByLabelText("Relative strength")).toHaveTextContent("+12.4%");
    expect(screen.getByLabelText("Momentum and trend")).toHaveTextContent("RSI 61; ADX 27 (strong trend");
    const facts = screen.getByLabelText("Breakout and extension context");
    expect(facts).toHaveTextContent("the latest close is above the previous 20-day high (₹1,480.5)");
    expect(facts).toHaveTextContent("not a new 52-week high (previous high ₹1,520)");
    expect(facts).toHaveTextContent("3.4 ATR above it");
    expect(facts).toHaveTextContent("the latest close crossed above the previous 20-day high");
    expect(facts).toHaveTextContent("They do not say what the stock will do next");
    expect(facts.textContent ?? "").not.toMatch(/bullish|bearish|probab|chance|likely|signal to|buy |sell /i);
    expect(screen.getByLabelText("Research confidence")).toHaveTextContent("none survived correction");
    expect(screen.queryByText(/buy signal$/i)).toBeNull();
    await waitFor(() => expect(JSON.parse(localStorage.getItem("chart.marketContext.v1") ?? "null")).toEqual({ on: true }));
  });

  it("brings the auto-analysis layers back as they were left, from this browser's storage", async () => {
    const kept = new Map<string, string>([["chart.autoAnalysis.v1", JSON.stringify({ on: true, kinds: ["levels", "channels"] })]]);
    vi.stubGlobal("localStorage", { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) });
    vi.stubGlobal("fetch", route({ "/api/instruments": [inst], "/api/instruments/7": detail, "/api/instruments/7/bars": bars, "/api/instruments/7/fundamentals": { instrument_id: 7, symbol: "XYZ", bases: [], basis: null, periods: [] }, "/api/nse/instrument/7": { symbol: "XYZ", delivery: [], holdings: [], insider: [], deals: [] } }));
    wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
    fireEvent.change(screen.getByLabelText("Symbol, ISIN or name"), { target: { value: "xy" } });
    fireEvent.click(await screen.findByRole("button", { name: /XYZ/ }));
    const auto = await screen.findByRole("button", { name: "Auto analysis" });
    await waitFor(() => expect(auto).toHaveAttribute("aria-pressed", "true"));
    const layers = within(screen.getByRole("group", { name: "Auto analysis layers" }));
    expect(layers.getByRole("checkbox", { name: /Support and resistance/ })).toBeChecked();
    expect(layers.getByRole("checkbox", { name: /Channels/ })).toBeChecked();
    expect(layers.getByRole("checkbox", { name: /Pivot points/ })).not.toBeChecked();
  });

  it("closes the suggestion list once an instrument is chosen and reopens it when typing again", async () => {
    vi.stubGlobal("fetch", route({ "/api/instruments": [inst], "/api/instruments/7": detail, "/api/instruments/7/bars": bars, "/api/instruments/7/fundamentals": { instrument_id: 7, symbol: "XYZ", bases: [], basis: null, periods: [] }, "/api/nse/instrument/7": { symbol: "XYZ", delivery: [], holdings: [], insider: [], deals: [] } }));
    wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
    const box = screen.getByLabelText("Symbol, ISIN or name");
    fireEvent.change(box, { target: { value: "xy" } });
    fireEvent.click(await screen.findByRole("button", { name: /XYZ/ }));
    await screen.findByText("basis: Raw (as traded)");
    expect(screen.queryByRole("list", { name: "Matches" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Symbol, ISIN or name")).not.toBeInTheDocument(); // the popover closed
    fireEvent.click(within(screen.getByLabelText("Chart controls")).getByRole("button", { name: /XYZ/ })); // the chosen symbol is now the toolbar's button
    fireEvent.change(screen.getByLabelText("Symbol, ISIN or name"), { target: { value: "XY" } });
    expect(await screen.findByRole("list", { name: "Matches" })).toBeInTheDocument();
  });

  it("offers intraday timeframes: asks the API for them, narrows the ranges and keeps indicators on", async () => {
    const urls: string[] = [];
    const respond = route({ "/api/instruments": [inst], "/api/instruments/7": detail, "/api/instruments/7/bars": bars, "/api/instruments/7/fundamentals": { instrument_id: 7, symbol: "XYZ", bases: [], basis: null, periods: [] }, "/api/nse/instrument/7": { symbol: "XYZ", delivery: [], holdings: [], insider: [], deals: [] } });
    vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
      urls.push(String(input));
      return respond(input);
    });
    wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
    fireEvent.change(screen.getByLabelText("Symbol, ISIN or name"), { target: { value: "xy" } });
    fireEvent.click(await screen.findByRole("button", { name: /XYZ/ }));
    await screen.findByText("basis: Raw (as traded)");
    fireEvent.click(screen.getByRole("button", { name: "Timeframe: 1D" }));
    const menu = within(screen.getByRole("menu", { name: "Timeframes" }));
    expect(screen.getAllByRole("group").map((g) => g.getAttribute("aria-label"))).toEqual(expect.arrayContaining(["MINUTES", "HOURS", "DAYS"]));
    expect(menu.getAllByRole("menuitemradio").map((b) => b.textContent?.replace("✓", ""))).toEqual([
      "1 minute", "3 minutes", "5 minutes", "10 minutes", "15 minutes", "30 minutes", "45 minutes", "1 hour", "2 hours", "3 hours", "4 hours", "1 day", "1 week", "1 month",
    ]);
    expect(menu.getByRole("menuitemradio", { name: /1 day/ })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(menu.getByRole("menuitemradio", { name: "5 minutes" }));
    expect(screen.queryByRole("menu", { name: "Timeframes" })).not.toBeInTheDocument(); // closes on pick
    const end = todayIST(); // intraday ranges reach today: today's minutes come from the live feed
    await waitFor(() => expect(urls.some((u) => u.includes("timeframe=5m") && u.includes(`start=${shiftDays(end, -30)}`) && u.includes(`end=${end}`))).toBe(true));
    expect(screen.getByRole("button", { name: "Indicators" })).toBeEnabled(); // indicators follow the timeframe
    expect(screen.getByRole("button", { name: "Timeframe: 5m" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "2Y" })).not.toBeInTheDocument(); // 5m is served up to 124 days
    expect(screen.getByRole("button", { name: "3M" })).toBeInTheDocument();
  });

  it("explains an empty search instead of showing nothing", async () => {
    vi.stubGlobal("fetch", route({ "/api/instruments": [] }));
    wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
    fireEvent.change(screen.getByLabelText("Symbol, ISIN or name"), { target: { value: "zzz" } });
    expect(await screen.findByText("No instrument matches.")).toBeInTheDocument();
  });

  describe("moving the chart", () => {
    const long = { ...detail, bars: { first: "2020-01-01", last: "2024-12-31", count: 1200 } };
    const open = async (d: typeof detail, urls: string[] = []) => {
      const respond = route({ "/api/instruments": [inst], "/api/instruments/7": d, "/api/instruments/7/bars": bars });
      vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
        urls.push(String(input));
        return respond(input);
      });
      wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
      fireEvent.change(screen.getByLabelText("Symbol, ISIN or name"), { target: { value: "xy" } });
      fireEvent.click(await screen.findByRole("button", { name: /XYZ/ }));
      await screen.findByText("basis: Raw (as traded)");
      scale.set.mockClear();
      scale.fit.mockClear();
    };

    it("has a Max button that shows everything available: from the first stored bar on daily candles, and the longest span the API serves on minute candles", async () => {
      const urls: string[] = [];
      await open(long, urls);
      fireEvent.click(screen.getByRole("button", { name: "Max" }));
      await waitFor(() => expect(urls.some((u) => u.includes("/bars") && !u.includes("timeframe=") && u.includes("start=2020-01-01") && u.includes("end=2024-12-31"))).toBe(true));
      expect(screen.queryByRole("button", { name: "All" })).not.toBeInTheDocument(); // it replaced the old 'All'
      fireEvent.click(screen.getByRole("button", { name: /^Timeframe:/ }));
      fireEvent.click(within(screen.getByRole("menu", { name: "Timeframes" })).getByRole("menuitemradio", { name: "5 minutes" }));
      const end = todayIST();
      await waitFor(() => expect(screen.getByRole("button", { name: "Max" })).toBeEnabled());
      fireEvent.click(screen.getByRole("button", { name: "Max" }));
      await waitFor(() => expect(urls.some((u) => u.includes("timeframe=5m") && u.includes(`start=${shiftDays(end, -124)}`) && u.includes(`end=${end}`))).toBe(true)); // 5-minute candles are served up to 124 days
    });

    it("zooms in to half the width around the middle and zooms out to twice the width", async () => {
      scale.range = { from: 20, to: 80 };
      await open(detail);
      fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
      expect(scale.set).toHaveBeenLastCalledWith({ from: 35, to: 65 });
      fireEvent.click(screen.getByRole("button", { name: "Zoom out" }));
      expect(scale.set).toHaveBeenLastCalledWith({ from: -10, to: 110 }); // twice the 60 bars in view
    });

    it("stops zooming in once only a handful of bars are in view", async () => {
      scale.range = { from: 40, to: 48 };
      await open(detail);
      fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
      expect(scale.set).not.toHaveBeenCalled();
    });

    it("moves a quarter of the view left and right, and fits everything", async () => {
      scale.range = { from: 20, to: 120 };
      await open(detail);
      fireEvent.click(screen.getByRole("button", { name: "Move right" }));
      expect(scale.set).toHaveBeenLastCalledWith({ from: 45, to: 145 });
      fireEvent.click(screen.getByRole("button", { name: "Move left" }));
      expect(scale.set).toHaveBeenLastCalledWith({ from: -5, to: 95 });
      fireEvent.click(screen.getByRole("button", { name: "Fit all" }));
      expect(scale.fit).toHaveBeenCalledTimes(1);
    });

    it("asks for earlier history when moving left or zooming out from the first loaded bar", async () => {
      scale.range = { from: 0, to: 100 };
      const urls: string[] = [];
      await open(long, urls);
      const before = urls.filter((u) => u.includes("/bars")).length;
      fireEvent.click(screen.getByRole("button", { name: "Move left" }));
      await waitFor(() => expect(urls.filter((u) => u.includes("/bars")).length).toBeGreaterThan(before));
      expect(urls.filter((u) => u.includes("/bars")).at(-1)).toMatch(/start=2022-12-3[01]/); // the year before, ending where it ended
      expect(urls.filter((u) => u.includes("/bars")).at(-1)).toContain("end=2024-12-31");
    });

    it("never goes back past the instrument's first bar", async () => {
      scale.range = { from: 0, to: 100 };
      const urls: string[] = [];
      await open(detail, urls); // the chart already starts on the first bar, 2024-01-01
      const before = urls.length;
      fireEvent.click(screen.getByRole("button", { name: "Move left" }));
      fireEvent.click(screen.getByRole("button", { name: "Zoom out" }));
      expect(urls.length).toBe(before);
    });

    it("does nothing before the chart has laid out", async () => {
      scale.range = null;
      await open(detail);
      fireEvent.click(screen.getByRole("button", { name: "Zoom in" }));
      expect(scale.set).not.toHaveBeenCalled();
      scale.range = { from: 0, to: 100 };
    });
  });

  describe("live price", () => {
    const quote = { ltp: "2875.5", open: "2860", high: "2880", low: "2855", prev_close: "2865", volume: "1234567", updated_at: "2026-11-12T04:30:00+00:00" };
    const dayCandle = { time: "2026-11-12", open: "2860", high: "2880", low: "2855", close: "2875.5", volume: "1234567" };
    const live = (over: Record<string, unknown> = {}) => ({ today: "2026-11-12", candle: dayCandle, live: true, feed: { state: "CONNECTED", last_tick_at: "2026-11-12T04:30:00+00:00" }, depth: null, session_date: "2026-11-12", quote, ...over });
    const liveCalls = (urls: string[]) => urls.filter((u) => u.includes("/api/live/7"));
    const open = async (liveBody: unknown, urls: string[] = [], stored: unknown = bars) => {
      const respond = route({ "/api/instruments": [inst], "/api/instruments/7": detail, "/api/instruments/7/bars": stored, "/api/live/7": liveBody });
      vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
        urls.push(String(input));
        return respond(input);
      });
      wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
      fireEvent.change(screen.getByLabelText("Symbol, ISIN or name"), { target: { value: "xy" } });
      fireEvent.click(await screen.findByRole("button", { name: /XYZ/ }));
      await screen.findByText("basis: Raw (as traded)");
      scale.update.mockClear();
    };
    const pick = (name: string) => {
      fireEvent.click(screen.getByRole("button", { name: /^Timeframe:/ }));
      fireEvent.click(within(screen.getByRole("menu", { name: "Timeframes" })).getByRole("menuitemradio", { name }));
    };

    it("shows the market depth while the feed is live", async () => {
      const book = { buy: [{ price: "2899.95", qty: 120, orders: 3 }], sell: [{ price: "2900.05", qty: 90, orders: 4 }], total_buy: 5000, total_sell: 4200 };
      await open(live({ depth: book }));
      const panel = await screen.findByRole("region", { name: "Market depth" });
      expect(within(panel).getByText("2899.95")).toBeTruthy();
      expect(within(panel).getByText("Total offers 4,200")).toBeTruthy();
    });

    it("moves today's daily candle with the server's live candle and says it is live", async () => {
      const urls: string[] = [];
      await open(live(), urls);
      await waitFor(() => expect(scale.update).toHaveBeenCalledWith({ time: "2026-11-12", open: 2860, high: 2880, low: 2855, close: 2875.5 }));
      expect(scale.update).toHaveBeenCalledWith(expect.objectContaining({ time: "2026-11-12", value: 1234567 })); // the volume bar
      expect(liveCalls(urls)[0]).toContain("timeframe=1d");
      expect(liveCalls(urls)[0]).toContain("adjust=none");
      expect(screen.getByTestId("live-badge")).toHaveTextContent("LIVE");
      expect(screen.getByTestId("ohlc-legend")).toHaveTextContent("C 2875.5");
    });

    it("shows the live values, not an older stored copy of today's bar, when the mouse is on today's candle", async () => {
      // the stored daily bar of a day still in session can be a snapshot taken earlier (here close 2870, volume 300000); the live candle is the truth
      const stale = { date: "2026-11-12", open: "2860", high: "2880", low: "2860", close: "2870", volume: "300000", factor: "1" };
      await open(live(), [], { ...bars, bars: [...bars.bars, stale] });
      const move = () => (globalThis as unknown as { __crosshairMove: (p: { time: string }) => void }).__crosshairMove;
      await waitFor(() => expect(typeof move()).toBe("function"));
      act(() => move()({ time: "2026-11-12" }));
      const legend = screen.getByTestId("ohlc-legend");
      expect(legend).toHaveTextContent("C 2875.5");
      expect(legend).not.toHaveTextContent("C 2870");
      expect(screen.getByTestId("live-badge")).toHaveTextContent("LIVE");
      act(() => move()({ time: "2024-06-10" })); // an older bar is still its own stored values
      expect(screen.getByTestId("ohlc-legend")).toHaveTextContent("C 99.5");
    });

    it("asks for this week's candle on the weekly chart and draws it on the week's first day", async () => {
      const urls: string[] = [];
      await open(live({ candle: { ...dayCandle, time: "2026-11-09", open: "2800" } }), urls);
      pick("1 week");
      await waitFor(() => expect(liveCalls(urls).some((u) => u.includes("timeframe=1w"))).toBe(true));
      await waitFor(() => expect(scale.update).toHaveBeenCalledWith({ time: "2026-11-09", open: 2800, high: 2880, low: 2855, close: 2875.5 }));
    });

    it("draws the current intraday bar at its own minute, reaching today in the range it asks for", async () => {
      const urls: string[] = [];
      const t = 1794456000; // a UTC minute
      await open(live({ candle: { time: t, open: "2870", high: "2876", low: "2869", close: "2875.5", volume: "900" } }), urls);
      pick("5 minutes");
      await waitFor(() => expect(liveCalls(urls).some((u) => u.includes("timeframe=5m"))).toBe(true));
      await waitFor(() => expect(scale.update).toHaveBeenCalledWith({ time: t + 19800, open: 2870, high: 2876, low: 2869, close: 2875.5 }));
      const asked = urls.filter((u) => u.includes("/bars") && u.includes("timeframe=5m")).at(-1) ?? "";
      expect(asked).toContain(`end=${todayIST()}`); // today's minutes come live, so the range reaches today
    });

    it("still shows the last price after the market closes but does not call it live", async () => {
      await open(live({ live: false, feed: { state: "STOPPED", last_tick_at: "2026-11-12T10:05:00+00:00" } }));
      expect(await screen.findByTestId("live-badge")).toHaveTextContent("last price");
    });

    it("ignores a candle older than the bars the chart already has", async () => {
      await open(live({ candle: { ...dayCandle, time: "2024-06-01" } }));
      await new Promise((r) => setTimeout(r, 100));
      expect(scale.update).not.toHaveBeenCalled();
    });

    it("draws nothing when there is no candle yet", async () => {
      await open(live({ candle: null, quote: null, live: false }));
      await new Promise((r) => setTimeout(r, 100));
      expect(scale.update).not.toHaveBeenCalled();
      expect(screen.queryByTestId("live-badge")).not.toBeInTheDocument();
    });

    it("keeps asking every couple of seconds, and stops once the chart is moved back to an older range", async () => {
      const urls: string[] = [];
      await open(live(), urls);
      await waitFor(() => expect(liveCalls(urls).length).toBeGreaterThanOrEqual(2), { timeout: 4500 });
      fireEvent.click(screen.getByRole("button", { name: "Custom range" }));
      fireEvent.change(screen.getByLabelText("To"), { target: { value: "2024-06-30" } });
      await waitFor(() => expect(urls.some((u) => u.includes("/bars") && u.includes("end=2024-06-30"))).toBe(true));
      const before = liveCalls(urls).length;
      await new Promise((r) => setTimeout(r, 2600));
      expect(liveCalls(urls).length).toBe(before);
    }, 15000);
  });

  describe("strategy on the chart", () => {
    const params = { trend_sma: 200, entry_rsi: 30, near_high: 90, cooldown: 20, max_positions: 10 };
    const saved = (id: string, name: string) => ({ config_id: id, name, strategy_id: "trend_pullback", universe: "nifty200", max_instruments: null, timeframe: "1D", params, screen: null, in_use: false, created_at: "2026-11-11T10:00:00+00:00", stage: "RESEARCH" });
    const me = { user: { id: "u1", email: "j@example.com", name: "Jane", role: "TRADER", permissions: ["strategy:own"], mfa_enabled: true, enrolment_required: false, must_change_password: false } };
    const trade = { qty: 100, status: "closed", entry_day: "2024-06-11", entry_price: "101.05", exit_day: "2024-06-12", exit_price: "104.50", mark_day: null, gross: "345.00", charges: "48.20", slippage: "10.28", cost: "58.48", net: "286.52", return_pct: "2.84" };
    const day = (d: string, over: Record<string, unknown> = {}) => ({ day: d, close: "100", sma: "90", rsi: "20", ready: true, action: null, reason: null, holding_after: false, fill_day: null, fill_price: null, ...over });
    const signals = {
      label: "UNVALIDATED",
      strategy: "Cautious",
      params,
      notes: [],
      summary: { buys: 1, sells: 1 },
      days: [day("2024-06-10", { action: "BUY", reason: "oversold in an uptrend", trade }), day("2024-06-11", { action: "SELL", reason: "rsi_above_exit", trade })],
    };
    const holdSignal = {
      symbol: "XYZ",
      name: "XYZ Ltd",
      scored: true,
      latest: { day: "2024-06-11", action: "SELL", rank_pct: 12, prob: 0.41, in_position: false, entry_day: null },
      model_version: "hold1-2022-12-31",
      marks: [{ day: "2024-06-10", action: "BUY", rank_pct: 94.2 }, { day: "2024-06-11", action: "SELL", rank_pct: 12 }],
      rule: { buy_at: 90, sell_at: 20, max_positions: 10 },
    };
    const table = {
      "/api/auth/me": me,
      "/api/instruments": [inst],
      "/api/instruments/7": detail,
      "/api/instruments/7/bars": bars,
      "/api/strategies": { label: "UNVALIDATED", options: { universes: [], timeframes: [], params: { trend_sma: [], entry_rsi: [], near_high: [50, 60, 70, 80, 90], cooldown: [0, 10, 20, 40], max_positions: [] } }, strategies: [saved("c1", "Cautious"), saved("c2", "Bolder")] },
      "/api/strategies/c1/signals": signals,
      "/api/strategies/definitions/try": { ...signals, strategy: "TRY_X (scratch)" },
      "/api/strategies/builtin/trend_ride/signals": { ...signals, strategy: "Trend ride v2" },
      "/api/strategies/builtin/breakout_ride/signals": { ...signals, strategy: "Breakout ride v1 (frozen)" },
      "/api/market/hold-signal": holdSignal,
      "/api/market/momentum-signal": {
        symbol: "XYZ", name: "Xyz Ltd", scored: true,
        latest: { day: "2024-06-11", action: "SELL", in_position: false, entry_day: null },
        marks: [{ day: "2024-06-10", action: "BUY", rank_pct: 97.2 }, { day: "2024-06-11", action: "SELL", rank_pct: null }],
        rule: { version: "momdel1", slots: 20, delivery_floor: 0.2, dma: 100 },
      },
      "/api/market/rise-tilt": {
        symbol: "XYZ", name: "Xyz Ltd", scored: true,
        latest: { day: "2024-06-11", action: "SELL", in_position: false, entry_day: null, rank_pct: 61.5 },
        marks: [{ day: "2024-06-10", action: "BUY", rank_pct: 97.4 }, { day: "2024-06-11", action: "SELL", rank_pct: 61.5 }],
        rule: { version: "tilt1", buy_at: 95, keep_at: 80, cadence: "first session of each week" },
      },
      "/api/market/rank-signal": {
        symbol: "XYZ", name: "Xyz Ltd", scored: true, model_version: "rank1-2024",
        latest: { day: "2024-06-20", action: "WATCH", rank_pct: 61.2, score: 0.004, in_position: true, entry_day: "2024-06-10", sell_signals: 1 },
        marks: [{ day: "2024-06-10", action: "BUY", rank_pct: 98.4 }, { day: "2024-06-11", action: "SELL", rank_pct: null }],
        rule: { max_positions: 20, keep_top: 75, confirm: 2, horizon: 20 },
      },
    };
    const open = async (urls: string[] = []) => {
      const respond = route(table);
      vi.stubGlobal("fetch", async (input: RequestInfo | URL) => {
        urls.push(String(input));
        return respond(input);
      });
      wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
      fireEvent.change(screen.getByLabelText("Symbol, ISIN or name"), { target: { value: "xy" } });
      fireEvent.click(await screen.findByRole("button", { name: /XYZ/ }));
      await screen.findByText("basis: Raw (as traded)");
    };

    it("runs a definition typed in the Strategy Tester editor on the open stock when Add to chart is clicked", async () => {
      const urls: string[] = [];
      await open(urls);
      fireEvent.click(await screen.findByRole("tab", { name: "Editor" }));
      fireEvent.change(screen.getByLabelText("Scratch definition"), { target: { value: JSON.stringify({ strategy_id: "TRY_X", version: 1 }) } });
      fireEvent.click(screen.getByRole("button", { name: "Add to chart" }));
      await waitFor(() => expect(urls.some((u) => u.includes("/api/strategies/definitions/try"))).toBe(true));
    });

    it("offers the frozen breakout strategy in the chart dropdown, draws it, and hides the settings it does not have", async () => {
      const urls: string[] = [];
      await open(urls);
      const pick = await screen.findByLabelText("Strategy");
      await waitFor(() => expect(within(pick).getAllByRole("option")).toHaveLength(10));
      fireEvent.change(pick, { target: { value: "builtin:breakout_ride" } });
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("1 buy, 1 sell"));
      expect(urls.some((u) => u.includes("/api/strategies/builtin/breakout_ride/signals"))).toBe(true);
      expect(screen.queryByLabelText("Near high")).not.toBeInTheDocument(); // the breakout is frozen: no near-high or cooldown settings
      expect(screen.queryByLabelText("Cooldown")).not.toBeInTheDocument();
    });

    it("does not re-run the strategy when the period changes: it marks it stale and the refresh button recalculates for the new period", async () => {
      const urls: string[] = [];
      await open(urls);
      const pick = await screen.findByLabelText("Strategy");
      await waitFor(() => expect(within(pick).getAllByRole("option")).toHaveLength(10));
      fireEvent.change(pick, { target: { value: "c1" } });
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("1 buy, 1 sell"));
      const asked = () => urls.filter((u) => u.includes("/api/strategies/c1/signals"));
      expect(asked()).toHaveLength(1);
      expect(asked()[0]).toContain("start=2024-01-01");
      fireEvent.click(screen.getByRole("button", { name: "3M" })); // zoom in: a new period on screen
      await waitFor(() => expect(screen.getByTestId("strategy-stale")).toBeInTheDocument());
      expect(asked()).toHaveLength(1); // nothing was asked again
      fireEvent.click(screen.getByRole("button", { name: "Recalculate strategy" }));
      await waitFor(() => expect(asked()).toHaveLength(2));
      expect(asked()[1]).not.toContain("start=2024-01-01");
      await waitFor(() => expect(screen.queryByTestId("strategy-stale")).not.toBeInTheDocument());
    });

    it("leaves a hidden strategy out of the chart dropdown and offers a registered JSON strategy once, through its saved strategy", async () => {
      const def = { strategy_id: "TRY_X", version: 1, description: "d", rebalance: "DAILY", max_positions: 10, plain: { when: "Daily", summary: "s", buy: "b", sell: "s", size: "z" }, entry: "e", exit: "x", created_by: "portal:u1", created_at: "2026-11-21T10:00:00+00:00", experiment_id: null, study_name: null, study: "none", trials_done: 0, verdict: null, earlier_verdict: null, hidden: false };
      const t = table as Record<string, unknown>;
      const saved0 = t["/api/strategies"] as { strategies: unknown[] };
      t["/api/intel/definitions"] = { definitions: [def] };
      t["/api/strategies"] = { ...saved0, strategies: [...saved0.strategies, { ...(saved0.strategies[0] as object), config_id: "h1", name: "Secret", hidden: true }, { ...(saved0.strategies[0] as object), config_id: "j1", name: "My JSON", strategy_id: "definition", params: {}, definition: { strategy_id: "TRY_X", version: 1, sha256: "a", description: "d" } }] };
      await open();
      const pick = await screen.findByLabelText("Strategy");
      await waitFor(() => expect(within(pick).getAllByRole("option").map((o) => o.textContent)).toContain("My JSON"));
      const names = within(pick).getAllByRole("option").map((o) => o.textContent);
      expect(names).not.toContain("Secret"); // hidden
      expect(names).not.toContain("Definition: TRY_X"); // not offered a second time
      t["/api/strategies"] = saved0;
      delete t["/api/intel/definitions"];
    });

    it("leaves a hidden generated definition out of the chart dropdown and shows the others", async () => {
      const def = { strategy_id: "GEN_ONE", version: 1, description: "d", rebalance: "DAILY", max_positions: 10, plain: { when: "Daily", summary: "s", buy: "b", sell: "s", size: "z" }, entry: "e", exit: "x", created_by: "agent", created_at: "2026-11-21T10:00:00+00:00", experiment_id: null, study_name: null, study: "none", trials_done: 0, verdict: null, earlier_verdict: null, hidden: false };
      const t = table as Record<string, unknown>;
      t["/api/intel/definitions"] = { definitions: [def, { ...def, strategy_id: "GEN_HIDDEN", hidden: true }] };
      await open();
      const pick = await screen.findByLabelText("Strategy");
      await waitFor(() => expect(within(pick).getAllByRole("option").map((o) => o.textContent)).toContain("Definition: GEN_ONE"));
      expect(within(pick).getAllByRole("option").map((o) => o.textContent)).not.toContain("Definition: GEN_HIDDEN");
      delete t["/api/intel/definitions"];
    });

    it("says why Add to chart does nothing when no stock is open", async () => {
      vi.stubGlobal("fetch", route(table));
      wrap(<AuthProvider><InstrumentsPage /></AuthProvider>);
      fireEvent.click(await screen.findByRole("tab", { name: "Editor" }));
      fireEvent.change(screen.getByLabelText("Scratch definition"), { target: { value: "{}" } });
      fireEvent.click(screen.getByRole("button", { name: "Add to chart" }));
      expect(await screen.findByText(/Open a stock on the chart first/)).toBeTruthy();
    });

    it("lists the hold signal and the saved strategies in the toolbar and draws the hold signal until another is chosen", async () => {
      await open();
      const pick = await screen.findByLabelText("Strategy");
      await waitFor(() => expect(within(pick).getAllByRole("option").map((o) => o.textContent)).toEqual(["No strategy", "Hold signal (frozen rule)", "Rank signal (frozen rule)", "Momentum + delivery (frozen rule)", "Rise odds basket (frozen rule D: weekly, top 5% by rise odds)", "Trend pullback v2 (strong stocks, hold until strong sell)", "Trend ride v2 (strong breakouts, hold until strong sell)", "Breakout ride v1 (frozen: fresh 20-day breakout, hold until strong sell)", "Cautious", "Bolder"]));
      expect(pick).toBeEnabled();
      expect(pick).toHaveValue("hold:v1");
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("1 buy, 1 sell; today SELL, rank 12"));
      fireEvent.change(pick, { target: { value: "" } }); // choosing none takes it off
      await waitFor(() => expect(screen.queryByTestId("strategy-status")).not.toBeInTheDocument());
    });

    it("offers the two built-in strategies and runs the chosen one through its own route, with no saved strategy", async () => {
      const urls: string[] = [];
      await open(urls);
      const pick = await screen.findByLabelText("Strategy");
      await waitFor(() => expect(within(pick).getAllByRole("option").map((o) => (o as HTMLOptionElement).value)).toContain("builtin:trend_ride"));
      fireEvent.change(pick, { target: { value: "builtin:trend_ride" } });
      await waitFor(() => expect(urls.some((u) => u.includes("/api/strategies/builtin/trend_ride/signals"))).toBe(true));
      expect(urls.some((u) => u.includes("/api/strategies/c1/signals"))).toBe(false);
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("1 buy, 1 sell"));
    });

    it("lets the cooldown be changed for a built-in strategy and asks again with it", async () => {
      const urls: string[] = [];
      await open(urls);
      const pick = await screen.findByLabelText("Strategy");
      expect(screen.queryByLabelText("Cooldown")).not.toBeInTheDocument(); // only for the built-in rule strategies
      fireEvent.change(pick, { target: { value: "builtin:trend_ride" } });
      await waitFor(() => expect(urls.some((u) => u.includes("/builtin/trend_ride/signals") && u.includes("cooldown=20"))).toBe(true));
      fireEvent.change(screen.getByLabelText("Near high"), { target: { value: "70" } });
      await waitFor(() => expect(urls.some((u) => u.includes("/builtin/trend_ride/signals") && u.includes("near_high=70"))).toBe(true));
      fireEvent.change(screen.getByLabelText("Cooldown"), { target: { value: "0" } });
      await waitFor(() => expect(urls.some((u) => u.includes("/builtin/trend_ride/signals") && u.includes("cooldown=0"))).toBe(true));
    });

    it("draws the hold signal's buy and sell days with an H- label, explains each on hover, and does not ask for a strategy run", async () => {
      const urls: string[] = [];
      vi.mocked(createSeriesMarkers).mockClear();
      await open(urls);
      await waitFor(() => {
        const drawn = vi.mocked(createSeriesMarkers).mock.calls.at(-1)?.[1] as { text: string; position: string }[];
        expect(drawn.filter((m) => m.text.startsWith("H-")).map((m) => [m.text, m.position])).toEqual([["H-BUY", "belowBar"], ["H-SELL", "aboveBar"]]);
      });
      expect(urls.some((u) => u.includes("/api/market/hold-signal?symbol=XYZ"))).toBe(true);
      expect(urls.some((u) => u.includes("/api/strategies/") && u.includes("/signals"))).toBe(false); // the built-in rule is not a saved strategy
      const move = () => (globalThis as unknown as { __crosshairMove: (p: { time: string }) => void }).__crosshairMove;
      await waitFor(() => expect(typeof move()).toBe("function"));
      act(() => move()({ time: "2024-06-10" }));
      expect(await screen.findByTestId("decision-hover")).toHaveTextContent("Hold signal: rank 94 of 100");
      expect(screen.getByTestId("decision-hover")).toHaveTextContent("buys at the next open");
    });

    it("draws the rank signal's buy and sell days with an R- label, explains each on hover, and does not ask for a strategy run", async () => {
      const urls: string[] = [];
      await open(urls);
      const pick = await screen.findByLabelText("Strategy");
      vi.mocked(createSeriesMarkers).mockClear();
      fireEvent.change(pick, { target: { value: "rank:v1" } });
      await waitFor(() => {
        const drawn = vi.mocked(createSeriesMarkers).mock.calls.at(-1)?.[1] as { text: string; position: string }[];
        expect(drawn.filter((m) => m.text.startsWith("R-")).map((m) => [m.text, m.position])).toEqual([["R-BUY", "belowBar"], ["R-SELL", "aboveBar"]]);
      });
      expect(urls.some((u) => u.includes("/api/market/rank-signal?symbol=XYZ"))).toBe(true);
      expect(urls.some((u) => u.includes("/api/strategies/") && u.includes("/signals"))).toBe(false);
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("1 buy, 1 sell; today WATCH, rank 61"));
      const move = () => (globalThis as unknown as { __crosshairMove: (p: { time: string }) => void }).__crosshairMove;
      act(() => move()({ time: "2024-06-11" }));
      expect(await screen.findByTestId("decision-hover")).toHaveTextContent("the second close in a row outside the top 25% (rank none, out of the liquid stocks)");
    });

    it("draws the momentum + delivery signal's buy and sell days with an M- label, explains each on hover, and does not ask for a strategy run", async () => {
      const urls: string[] = [];
      await open(urls);
      const pick = await screen.findByLabelText("Strategy");
      vi.mocked(createSeriesMarkers).mockClear();
      fireEvent.change(pick, { target: { value: "momdel:v1" } });
      await waitFor(() => {
        const drawn = vi.mocked(createSeriesMarkers).mock.calls.at(-1)?.[1] as { text: string; position: string }[];
        expect(drawn.filter((m) => m.text.startsWith("M-")).map((m) => [m.text, m.position])).toEqual([["M-BUY", "belowBar"], ["M-SELL", "aboveBar"]]);
      });
      expect(urls.some((u) => u.includes("/api/market/momentum-signal?symbol=XYZ"))).toBe(true);
      expect(urls.some((u) => u.includes("/api/strategies/") && u.includes("/signals"))).toBe(false);
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("1 buy, 1 sell; newest call SELL"));
      const move = () => (globalThis as unknown as { __crosshairMove: (p: { time: string }) => void }).__crosshairMove;
      act(() => move()({ time: "2024-06-10" }));
      expect(await screen.findByTestId("decision-hover")).toHaveTextContent("rank 97 of 100 on 12-1 month momentum plus delivery %");
      expect(screen.getByTestId("decision-hover")).toHaveTextContent("not on 2025-26");
    });

    it("draws the rise-odds basket's buy and sell days with a T- label, explains each on hover, and does not ask for a strategy run", async () => {
      const urls: string[] = [];
      await open(urls);
      const pick = await screen.findByLabelText("Strategy");
      vi.mocked(createSeriesMarkers).mockClear();
      fireEvent.change(pick, { target: { value: "risetilt:v1" } });
      await waitFor(() => {
        const drawn = vi.mocked(createSeriesMarkers).mock.calls.at(-1)?.[1] as { text: string; position: string }[];
        expect(drawn.filter((m) => m.text.startsWith("T-")).map((m) => [m.text, m.position])).toEqual([["T-BUY", "belowBar"], ["T-SELL", "aboveBar"]]);
      });
      expect(urls.some((u) => u.includes("/api/market/rise-tilt?symbol=XYZ"))).toBe(true);
      expect(urls.some((u) => u.includes("/api/strategies/") && u.includes("/signals"))).toBe(false);
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("1 buy, 1 sell; newest call SELL"));
      const move = () => (globalThis as unknown as { __crosshairMove: (p: { time: string }) => void }).__crosshairMove;
      act(() => move()({ time: "2024-06-10" }));
      expect(await screen.findByTestId("decision-hover")).toHaveTextContent("rank 97 of 100 on rise odds (95 or more)");
      expect(screen.getByTestId("decision-hover")).toHaveTextContent("loses at double the trading cost");
      act(() => move()({ time: "2024-06-11" }));
      expect(await screen.findByTestId("decision-hover")).toHaveTextContent("rank 62, under 80");
    });

    it("says the rise-odds basket never held a stock it has no calls for", async () => {
      const original = (table as Record<string, unknown>)["/api/market/rise-tilt"];
      (table as Record<string, unknown>)["/api/market/rise-tilt"] = { symbol: "XYZ", name: "Xyz Ltd", scored: false, latest: null, marks: [], rule: { version: "tilt1", buy_at: 95, keep_at: 80, cadence: "first session of each week" } };
      await open();
      const pick = await screen.findByLabelText("Strategy");
      fireEvent.change(pick, { target: { value: "risetilt:v1" } });
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("Never held by the rule"));
      (table as Record<string, unknown>)["/api/market/rise-tilt"] = original;
    });

    it("says so when the stock is outside the stocks the hold rule ranks", async () => {
      (table as Record<string, unknown>)["/api/market/hold-signal"] = { ...holdSignal, scored: false, latest: null, marks: [], model_version: null };
      await open();
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("Not scored"));
      (table as Record<string, unknown>)["/api/market/hold-signal"] = holdSignal;
    });

    it("runs the chosen strategy over the chart's range and draws its buy and sell signals on the chart", async () => {
      const urls: string[] = [];
      await open(urls);
      const pick = await screen.findByLabelText("Strategy");
      await waitFor(() => expect(within(pick).getAllByRole("option")).toHaveLength(10));
      vi.mocked(createSeriesMarkers).mockClear();
      fireEvent.change(pick, { target: { value: "c1" } });
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("1 buy, 1 sell"));
      const asked = urls.find((u) => u.includes("/api/strategies/c1/signals")) ?? "";
      expect(asked).toContain("instrument_id=7");
      expect(asked).toContain("start=2024-01-01");
      expect(asked).toContain("end=2024-12-31");
      expect(asked).toContain("holding=false");
      expect(screen.queryByTestId("decision")).not.toBeInTheDocument(); // the trades are in the Strategy Tester, not a second list under the chart
      await waitFor(() => {
        const drawn = vi.mocked(createSeriesMarkers).mock.calls.at(-1)?.[1] as { text: string; position: string; time: string }[];
        expect(drawn.filter((m) => m.text === "BUY" || m.text === "SELL").map((m) => [m.text, m.position])).toEqual([["BUY", "belowBar"], ["SELL", "aboveBar"]]);
      });
      fireEvent.change(pick, { target: { value: "" } }); // choosing none takes them off again
      await waitFor(() => expect(screen.queryByTestId("strategy-status")).not.toBeInTheDocument());
      await waitFor(() => expect((vi.mocked(createSeriesMarkers).mock.calls.at(-1)?.[1] as { text: string }[]).some((m) => m.text === "BUY")).toBe(false));
    });

    it("offers the generated strategy definitions too and runs the chosen one over the whole chart range, to the latest bar", async () => {
      const def = { strategy_id: "ALPHA_RET_20D_H20", version: 1, description: "d", rebalance: "MONTHLY", max_positions: 20, plain: { when: "Once a month", summary: "Once a month: buy the 20% of stocks with the highest price change over the last month; sell when one falls into the 50% with the lowest.", buy: "Buy a stock when it is among the 20% of stocks with the highest price change over the last month.", sell: "Sell it when it falls into the 50% with the lowest.", size: "Hold at most 20 stocks, each the same size (never more than 10% of the money in one)." }, entry: "e", exit: "x", created_by: "agent", created_at: "2026-11-16T10:00:00+00:00", experiment_id: null, study_name: null, study: "none", trials_done: 0, verdict: null, earlier_verdict: null, hidden: false };
      (table as Record<string, unknown>)["/api/intel/definitions"] = { definitions: [def] };
      (table as Record<string, unknown>)["/api/strategies/definitions/ALPHA_RET_20D_H20/1/signals"] = { ...signals, strategy: "ALPHA_RET_20D_H20 v1" };
      const urls: string[] = [];
      await open(urls);
      const pick = await screen.findByLabelText("Strategy");
      await waitFor(() => expect(within(pick).getAllByRole("option").map((o) => o.textContent)).toContain("Definition: ALPHA_RET_20D_H20"));
      fireEvent.change(pick, { target: { value: "def:ALPHA_RET_20D_H20:1" } });
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("1 buy, 1 sell"));
      const asked = urls.find((u) => u.includes("/api/strategies/definitions/ALPHA_RET_20D_H20/1/signals")) ?? "";
      expect(asked).toContain("instrument_id=7");
      expect(asked).toContain("start=2024-01-01");
      expect(asked).toContain("end=2024-12-31");
      delete (table as Record<string, unknown>)["/api/intel/definitions"];
      delete (table as Record<string, unknown>)["/api/strategies/definitions/ALPHA_RET_20D_H20/1/signals"];
    });

    it("offers a strategy on the weekly and monthly chart only when it rebalances that often, and draws its decisions on the right candle", async () => {
      const mk = (id: string, rebalance: string) => ({ strategy_id: id, version: 1, description: "d", rebalance, max_positions: 20, plain: { when: "w", summary: "s", buy: "b", sell: "x", size: "z" }, entry: "e", exit: "x", created_by: "a", created_at: "2026-11-16T10:00:00+00:00", experiment_id: null, study_name: null, study: "none", trials_done: 0, verdict: null, earlier_verdict: null, hidden: false });
      const t = table as Record<string, unknown>;
      t["/api/intel/definitions"] = { definitions: [mk("ALPHA_DAILY_H1", "DAILY"), mk("ALPHA_WEEKLY_H5", "WEEKLY"), mk("ALPHA_MONTHLY_H20", "MONTHLY")] };
      t["/api/strategies/definitions/ALPHA_WEEKLY_H5/1/signals"] = { ...signals, strategy: "ALPHA_WEEKLY_H5 v1", days: [{ ...signals.days[0], day: "2024-06-10", action: "BUY", reason: "weekly reason" }] };
      const names = () => within(screen.getByLabelText("Strategy")).getAllByRole("option").map((o) => o.textContent);
      const urls: string[] = [];
      await open(urls);
      const pickTf = (name: string) => {
        fireEvent.click(screen.getByRole("button", { name: /^Timeframe:/ }));
        fireEvent.click(within(screen.getByRole("menu", { name: "Timeframes" })).getByRole("menuitemradio", { name }));
      };
      await waitFor(() => expect(names()).toContain("Definition: ALPHA_DAILY_H1")); // daily chart: every strategy
      expect(names()).toEqual(["No strategy", "Hold signal (frozen rule)", "Rank signal (frozen rule)", "Momentum + delivery (frozen rule)", "Rise odds basket (frozen rule D: weekly, top 5% by rise odds)", "Trend pullback v2 (strong stocks, hold until strong sell)", "Trend ride v2 (strong breakouts, hold until strong sell)", "Breakout ride v1 (frozen: fresh 20-day breakout, hold until strong sell)", "Cautious", "Bolder", "Definition: ALPHA_DAILY_H1", "Definition: ALPHA_WEEKLY_H5", "Definition: ALPHA_MONTHLY_H20"]);
      pickTf("1 week");
      await waitFor(() => expect(names()).toEqual(["No strategy", "Definition: ALPHA_WEEKLY_H5", "Definition: ALPHA_MONTHLY_H20"])); // not the daily ones
      expect(screen.getByLabelText("Strategy")).toBeEnabled();
      fireEvent.change(screen.getByLabelText("Strategy"), { target: { value: "def:ALPHA_WEEKLY_H5:1" } });
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("1 buy, 0 sell"));
      expect(urls.some((u) => u.includes("/api/strategies/definitions/ALPHA_WEEKLY_H5/1/signals"))).toBe(true);
      const move = () => (globalThis as unknown as { __crosshairMove: (p: { time: string }) => void }).__crosshairMove;
      await waitFor(() => expect(typeof move()).toBe("function"));
      act(() => move()({ time: "2024-06-10" })); // the popup explains the strategy in plain words, like the Research page, then gives the numbers
      expect(await screen.findByTestId("decision-plain")).toHaveTextContent("s");
      expect(screen.getByTestId("decision-hover")).toHaveTextContent("b"); // the plain buy line
      expect(screen.getByTestId("decision-hover")).toHaveTextContent("weekly reason");
      pickTf("1 month");
      await waitFor(() => expect(names()).toEqual(["No strategy", "Definition: ALPHA_MONTHLY_H20"])); // only monthly ones; the weekly choice is dropped
      expect(screen.queryByTestId("strategy-status")).not.toBeInTheDocument();
      pickTf("5 minutes");
      await waitFor(() => expect(screen.getByLabelText("Strategy")).toBeDisabled()); // minutes and hours have no daily decisions
      delete t["/api/intel/definitions"];
      delete t["/api/strategies/definitions/ALPHA_WEEKLY_H5/1/signals"];
    });

    it("shows why a decision was made when the mouse is over its bar, and nothing on other bars", async () => {
      await open();
      const pick = await screen.findByLabelText("Strategy");
      await waitFor(() => expect(within(pick).getAllByRole("option")).toHaveLength(10));
      fireEvent.change(pick, { target: { value: "c1" } });
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("1 buy, 1 sell"));
      const move = () => (globalThis as unknown as { __crosshairMove: (p: { time: string }) => void }).__crosshairMove;
      await waitFor(() => expect(typeof move()).toBe("function"));
      act(() => move()({ time: "2024-06-10" })); // each decision is on its own candle
      const buy = await screen.findAllByTestId("decision-hover");
      expect(buy).toHaveLength(1);
      expect(buy[0]).toHaveTextContent("BUY on 2024-06-10");
      expect(buy[0]).toHaveTextContent("oversold in an uptrend");
      act(() => move()({ time: "2024-06-11" }));
      const sell = await screen.findAllByTestId("decision-hover");
      expect(sell).toHaveLength(1);
      expect(sell[0]).toHaveTextContent("SELL on 2024-06-11");
      expect(sell[0]).toHaveTextContent("rsi_above_exit");
      expect(within(buy[0]!).getByTestId("trade-summary")).toHaveTextContent("Trade of 100 shares"); // the same round trip on both ends
      expect(within(sell[0]!).getByTestId("trade-net")).toHaveTextContent("+₹286.52 (+2.84%)");
      act(() => move()({ time: "2024-06-03" })); // not a bar: nothing is shown
      await waitFor(() => expect(screen.queryByTestId("decision-hover")).not.toBeInTheDocument());
    });

    it("keeps corporate-action arrows off the chart until Events is switched on, then draws them", async () => {
      (table as Record<string, unknown>)["/api/instruments/7"] = { ...detail, actions: [{ ...detail.actions[0], ex_date: "2024-06-11" }] }; // on the one bar there is
      await open();
      const events = await screen.findByRole("button", { name: "Events" });
      const arrows = () => (vi.mocked(createSeriesMarkers).mock.calls.at(-1)?.[1] as { text: string }[] | undefined) ?? [];
      await waitFor(() => expect(vi.mocked(createSeriesMarkers)).toHaveBeenCalled());
      expect(arrows().some((m) => m.text === "bonus")).toBe(false); // the bonus on 2024-06-12 is not drawn by default
      expect(events).toHaveAttribute("aria-pressed", "false");
      fireEvent.click(events);
      await waitFor(() => expect(arrows().some((m) => m.text === "bonus")).toBe(true));
      expect(screen.getByRole("button", { name: "Events" })).toHaveAttribute("aria-pressed", "true");
      fireEvent.click(screen.getByRole("button", { name: "Events" }));
      await waitFor(() => expect(arrows().some((m) => m.text === "bonus")).toBe(false));
    });

    it("is switched off on timeframes other than daily, because the decisions are daily", async () => {
      await open();
      const pick = await screen.findByLabelText("Strategy");
      await waitFor(() => expect(pick).toBeEnabled());
      fireEvent.click(screen.getByRole("button", { name: "Timeframe: 1D" }));
      fireEvent.click(within(screen.getByRole("menu", { name: "Timeframes" })).getByRole("menuitemradio", { name: "5 minutes" }));
      await waitFor(() => expect(screen.getByLabelText("Strategy")).toBeDisabled());
    });

    it("says so when the strategy cannot be run", async () => {
      table["/api/strategies/c1/signals"] = undefined as unknown as typeof signals;
      await open();
      const pick = await screen.findByLabelText("Strategy");
      await waitFor(() => expect(within(pick).getAllByRole("option")).toHaveLength(10));
      fireEvent.change(pick, { target: { value: "c1" } });
      await waitFor(() => expect(screen.getByTestId("strategy-status")).toHaveTextContent("Could not run"));
      table["/api/strategies/c1/signals"] = signals;
    });
  });
});
