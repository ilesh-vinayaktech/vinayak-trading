import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import IndexMembersPage from "@/app/market/index/page";

let search = "symbol=NIFTY%20IT";
vi.mock("@/components/charts/IndexChart", () => ({ IndexChart: ({ symbol }: { symbol: string }) => <div data-testid="index-chart-stub" data-symbol={symbol} /> })); // the chart has its own tests
vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(search), useRouter: () => ({ replace: vi.fn() }), usePathname: () => "/" }));

const MEMBERS = { kind: "index", symbol: "NIFTY IT", name: "IT", as_of: "2026-11-17", unmatched: 1, members: [
  { instrument_id: 1, symbol: "TCS", name: "Tata Consultancy", industry: "IT" },
  { instrument_id: 2, symbol: "INFY", name: "Infosys", industry: "IT" },
  { instrument_id: 3, symbol: "WIPRO", name: "Wipro", industry: "IT" },
  { instrument_id: 4, symbol: "NOQUOTE", name: "No Quote Ltd", industry: "IT" },
] };
const quote = (ltp: string, pct: number) => ({ ltp, prev_close: "100", change: "1", change_pct: pct, source: "live", as_of: "2026-11-18T05:00:00+00:00" });
const QUOTES = { quotes: { "1": quote("3900.00", -1.2), "2": quote("1500.00", 2.5), "3": quote("250.00", 0.4) } };

function backend(members: unknown = MEMBERS, status = 200) {
  vi.stubGlobal("fetch", async (url: string) => (url.includes("/api/live/quotes") ? new Response(JSON.stringify(QUOTES), { status: 200 }) : new Response(JSON.stringify(members), { status })));
}
const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><IndexMembersPage /></QueryClientProvider>);
afterEach(() => { vi.unstubAllGlobals(); search = "symbol=NIFTY%20IT"; });
const order = () => within(screen.getByRole("table")).getAllByRole("link").map((e) => e.textContent);

describe("index members page", () => {
  it("lists every stock with its live price and change, strongest mover first, a stock with no price last", async () => {
    backend();
    mount();
    expect(await screen.findByRole("heading", { name: "IT" })).toBeInTheDocument();
    await screen.findByText("1,500.00");
    expect(order()).toEqual(["INFY", "WIPRO", "TCS", "NOQUOTE"]);
    expect(screen.getByLabelText("Summary")).toHaveTextContent("2 up");
    expect(screen.getByLabelText("Summary")).toHaveTextContent("1 down");
    expect(screen.getByLabelText("Summary")).toHaveTextContent("1 on the list not in our stock master");
  });

  it("can be sorted weakest first and by name, and a stock with no price stays last", async () => {
    backend();
    mount();
    await screen.findByText("1,500.00");
    fireEvent.click(screen.getByRole("button", { name: /Change/ })); // already by change, descending: a second click reverses it
    expect(order()).toEqual(["TCS", "WIPRO", "INFY", "NOQUOTE"]);
    fireEvent.click(screen.getByRole("button", { name: "Name" }));
    expect(order()).toEqual(["INFY", "NOQUOTE", "TCS", "WIPRO"]); // A to Z
  });

  it("opens an industry group the same way", async () => {
    search = "industry=Realty";
    backend({ ...MEMBERS, kind: "industry", symbol: null, name: "Realty", as_of: null, unmatched: 0 });
    mount();
    expect(await screen.findByText(/Nifty 500 stocks NSE files under this industry/)).toBeInTheDocument(); // the heading shows at once; the subtitle says the list arrived
    expect(screen.getByRole("heading", { name: "Realty" })).toBeInTheDocument();
  });

  it("says plainly when there is no list for the index", async () => {
    backend({ detail: "no constituent list stored for SENSEX" }, 404);
    mount();
    expect(await screen.findByText("No list of stocks for this one")).toBeInTheDocument();
    expect(screen.getByTestId("index-chart-stub")).toHaveAttribute("data-symbol", "NIFTY IT"); // no list of stocks, but the index still has a chart
    expect(screen.getByRole("heading", { name: "NIFTY IT" })).toBeInTheDocument();
    expect(screen.getByText(/Its chart is below/)).toBeInTheDocument();
  });

  it("shows the chart straight away and the stocks when their list arrives", async () => {
    backend();
    mount();
    expect(screen.getByTestId("index-chart-stub")).toBeInTheDocument(); // not held back by the list of stocks
    expect(await screen.findByText(/The 4 stocks in this index/)).toBeInTheDocument();
    expect(screen.getAllByTestId("index-chart-stub")).toHaveLength(1); // and not rebuilt when the list arrives
  });
});

describe("inside a sector index", () => {
  const nul = null as number | null;
  const stock = (id: number, symbol: string, m3: number, m6: number, rank: number, f: Partial<Record<string, number | null>> = {}) => ({
    instrument_id: id, symbol, rank6: rank, rs: { m1: 0, m3, m6, m12: nul }, pe: 17 + id, roe: 10 + id, profit_growth: 5 + id, revenue_growth: 4 + id, delivery: 1 + id / 100, fii: id / 10, dii: id / 10, insider_buys: 0, score: 50, ...f, // the middle stocks differ a little so there is a spread to rank
  });
  const SECTOR = {
    symbol: "NIFTY IT", name: "IT", as_of: "2026-11-23",
    stocks: [
      stock(1, "TCS", -2, -4.5, 5, { pe: 38, roe: 8, profit_growth: -5, revenue_growth: -2, delivery: 0.8, fii: -1, dii: -1 }),
      stock(2, "INFY", 6, 12.5, 1, { pe: 12, roe: 30, profit_growth: 25, revenue_growth: 20, delivery: 1.4, fii: 1, dii: 1, insider_buys: 2 }),
      stock(3, "WIPRO", 1, 2, 3), stock(4, "NOQUOTE", 0, 0, 4), stock(5, "OTHER", 2, 3, 2),
    ],
  };
  function sectorBackend() {
    vi.stubGlobal("fetch", async (url: string) => {
      if (url.includes("/api/live/quotes")) return new Response(JSON.stringify(QUOTES), { status: 200 });
      if (url.includes("/api/market/sector-stocks")) return new Response(JSON.stringify(SECTOR), { status: 200 });
      if (url.includes("/api/market/index-members")) return new Response(JSON.stringify(MEMBERS), { status: 200 });
      return new Response("{}", { status: 404 }); // the rotation panel above the table is tested on its own
    });
  }

  it("adds each stock's strength against its own sector, coloured, with its rank, and a fundamentals reading", async () => {
    sectorBackend();
    mount();
    await screen.findByText("1,500.00");
    const row = (sym: string) => screen.getByRole("link", { name: sym }).closest("tr") as HTMLElement;
    await vi.waitFor(() => expect(row("INFY")).toHaveTextContent("+12.5"));
    expect(row("INFY")).toHaveTextContent("#1");
    expect(row("INFY").querySelector(".bg-emerald-200")).not.toBeNull(); // +12.5 points ahead of the sector's median stock
    expect(row("TCS")).toHaveTextContent("-4.5");
    expect(row("TCS").querySelector(".bg-red-100")).not.toBeNull();
    expect(row("INFY")).toHaveTextContent("Mostly green");
    expect(row("TCS")).toHaveTextContent("Mostly red");
  });

  it("can be sorted by strength inside the sector, leader first, a stock with no figure last", async () => {
    sectorBackend();
    mount();
    await screen.findByText("1,500.00");
    await screen.findByRole("button", { name: /6 months vs sector/ });
    fireEvent.click(screen.getByRole("button", { name: /6 months vs sector/ }));
    expect(order()).toEqual(["INFY", "OTHER", "WIPRO", "NOQUOTE", "TCS"].filter((s) => ["INFY", "WIPRO", "TCS", "NOQUOTE"].includes(s)));
  });

  it("shows no sector columns where there is no sector data (an industry, Nifty 50, or a failed answer)", async () => {
    backend();
    mount();
    await screen.findByText("1,500.00");
    expect(screen.queryByRole("columnheader", { name: /vs sector/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /vs sector/ })).toBeNull();
  });
});
