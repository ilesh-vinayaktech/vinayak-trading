import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LevelsPanel, withPrice } from "@/components/market/LevelsPanel";
import { stockLevelsSchema } from "@/lib/schemas";

const lv = (price: number, d: number) => ({ price, touches: 4, bars_since: 10, distance_pct: d });
const DATA = {
  symbol: "TANLA",
  name: "Tanla Platforms",
  as_of: "2026-11-17",
  enough_history: true,
  since_split: null,
  price: 711,
  supports: [lv(688, -3.2), lv(650, -8.6)],
  resistances: [lv(726, 2.1)],
  status: { state: "Breakout", level: 705, volume_ratio: 2.1, delivery_vs_avg: 1.4 },
  profile: { bins: [{ price: 690, share: 0.1 }, { price: 700, share: 0.3 }, { price: 710, share: 0.2 }], poc: 700, value_low: 685, value_high: 715 },
  returns: { bins: [{ low: -2, high: 0, count: 100 }, { low: 0, high: 2, count: 140 }], last: 1.2, last_percentile: 71, worst: -6, best: 7 },
  high_52w: 733,
  low_52w: 540,
  series: [{ day: "2026-11-14", close: 700 }, { day: "2026-11-17", close: 711 }],
};
function backend(body: unknown, status = 200) {
  vi.stubGlobal("fetch", async () => new Response(JSON.stringify(body), { status }));
}
const mount = (instrumentId?: number) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <LevelsPanel symbol="TANLA" instrumentId={instrumentId} />
    </QueryClientProvider>,
  );
/** The levels answer, and a live quote for instrument 7 as the live feed would give it. */
function backendWithQuote(ltp: string, source: "live" | "close") {
  vi.stubGlobal("fetch", async (u: string) =>
    new Response(JSON.stringify(String(u).includes("/api/live/quotes") ? { quotes: { "7": { ltp, prev_close: "700", change: "25", change_pct: 3.57, source, as_of: "2026-11-23T10:30:00+00:00" } } } : DATA), { status: 200 }),
  );
}
afterEach(() => vi.unstubAllGlobals());

describe("LevelsPanel", () => {
  it("matches the schema", () => expect(stockLevelsSchema.safeParse(DATA).success).toBe(true));

  it("shows the breakout state with its volume and delivery, the levels and the histogram", async () => {
    backend(DATA);
    mount();
    expect(await screen.findByText("Breakout")).toBeInTheDocument();
    expect(screen.getByText(/volume 2.1× its norm/)).toBeInTheDocument();
    expect(screen.getByText(/delivery 1.4× its norm/)).toBeInTheDocument();
    expect(screen.getByText(/Resistance 726 · \+2\.1% · touched 4×/)).toBeInTheDocument();
    expect(screen.getByText(/Support 688 · -3\.2% · touched 4×/)).toBeInTheDocument();
    expect(screen.getByText("Last close 711")).toBeInTheDocument(); // no live price: it says so, it does not call the close "now"
    expect(screen.getByText("Most traded")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /price ladder/ })).toBeInTheDocument();
    expect(screen.getByText(/Most volume traded near 700/)).toBeInTheDocument();
    expect(screen.getByText("What this means for TANLA")).toBeInTheDocument();
    expect(screen.getByText(/closed above 705, which now turns from resistance into support/)).toBeInTheDocument();
    expect(screen.getByText(/Volume is 2\.1× its norm, so the move has support/)).toBeInTheDocument();
    expect(screen.getByText(/bigger than 71% of days/)).toBeInTheDocument();
  });

  it("puts the LIVE price on the ladder, measures every level from it, and says the state is as of the last close", async () => {
    backendWithQuote("725", "live");
    mount(7);
    expect(await screen.findByText("Price now 725")).toBeInTheDocument(); // not the last close, 711
    expect(screen.getByText(/Resistance 726 · \+0\.1% · touched 4×/)).toBeInTheDocument(); // was +2.1% from 711
    expect(screen.getByText(/Support 688 · -5\.1% · touched 4×/)).toBeInTheDocument();
    expect(screen.getByText(/Live 725/)).toBeInTheDocument();
    expect(screen.getByText(/state as of the close of 2026-11-17/)).toBeInTheDocument();
    expect(screen.queryByText("Price now 711")).toBeNull();
  });

  it("moves a level the live price has crossed to the other side", async () => {
    backendWithQuote("730", "live");
    mount(7);
    expect(await screen.findByText("Price now 730")).toBeInTheDocument();
    expect(screen.getByText(/Support 726 · -0\.5% · touched 4×/)).toBeInTheDocument(); // the broken resistance is support now
    expect(screen.queryByText(/Resistance 726/)).toBeNull();
  });

  it("keeps the last close, and calls it that, when there is no live price", async () => {
    backendWithQuote("711", "close");
    mount(7);
    expect(await screen.findByText("Last close 711")).toBeInTheDocument();
    expect(screen.queryByText(/^Live /)).toBeNull();
    vi.unstubAllGlobals();
    backend(DATA);
    mount();
    expect(await screen.findAllByText("Last close 711")).not.toHaveLength(0); // no instrument id: never asks for a quote
  });

  it("says plainly when there are too few bars, and shows nothing for an instrument with no levels", async () => {
    backend({ symbol: "NEW", name: null, as_of: "2026-11-17", enough_history: false });
    mount();
    expect(await screen.findByText("Not enough history for levels")).toBeInTheDocument();
  });

  it("shows nothing when the instrument is not a stock (404) and an error otherwise", async () => {
    backend({ detail: "no listed stock" }, 404);
    const { container } = mount();
    await vi.waitFor(() => expect(container.textContent).toBe(""));
    vi.unstubAllGlobals();
    backend({}, 500);
    mount();
    expect(await screen.findByText("Could not load the levels")).toBeInTheDocument();
  });
});

describe("withPrice", () => {
  it("recomputes distances from the new price and splits the levels around it, nearest first", () => {
    const out = withPrice(DATA, 700);
    expect(out.price).toBe(700);
    expect(out.supports?.map((l) => l.price)).toEqual([688, 650]);
    expect(out.resistances?.map((l) => l.price)).toEqual([726]);
    expect(out.resistances?.[0]?.distance_pct).toBeCloseTo(3.714, 2);
    expect(withPrice(DATA, 800).resistances).toEqual([]); // every level is now below
    expect(withPrice(DATA, 800).supports?.map((l) => l.price)).toEqual([726, 688, 650]);
  });
});
