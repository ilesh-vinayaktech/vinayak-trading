import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Providers } from "@/app/providers";
import ResultsPage from "@/app/screener/results/page";
import { builderHref, encodeScreen, resultsHref, type Screen } from "@/lib/screener";

const nav = vi.hoisted(() => ({ replace: vi.fn(), search: "" }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  usePathname: () => "/screener/results",
  useSearchParams: () => new URLSearchParams(nav.search),
}));

const SCREEN: Screen = { conditions: [{ field: "pe", op: "between", value: ["1", "20"] }, { field: "rsi_14", op: "lte", value: "40" }], match: "all", sort: "rsi_14", descending: false, preset: "value-oversold" };
const META = {
  fields: [
    { key: "pe", label: "Price to earnings (P/E)", group: "valuation", kind: "fundamental", unit: "x" },
    { key: "price", label: "Last close", group: "trend", kind: "technical", unit: "inr" },
    { key: "chg_1d", label: "Change, 1 day", group: "momentum", kind: "technical", unit: "pct" },
    { key: "rsi_14", label: "RSI (14)", group: "momentum", kind: "technical", unit: "x" },
  ],
  presets: [],
};
const ROW = { instrument_id: 1, symbol: "TCS", name: "Tata Consultancy", price: "3500.0000", chg_1d: "1.5000", pe: "18.0000", rsi_14: "35.0000" };
let runAnswer: () => Response;
const calls: { path: string; body: unknown }[] = [];

beforeEach(() => {
  document.cookie = "csrf=tok";
  calls.length = 0;
  nav.replace.mockClear();
  nav.search = `screen=${encodeURIComponent(encodeScreen(SCREEN))}`;
  runAnswer = () => new Response(JSON.stringify({ total: 1, sort: "rsi_14", rows: [ROW] }), { status: 200 });
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input)).pathname;
    calls.push({ path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (path.endsWith("/meta")) return new Response(JSON.stringify(META), { status: 200 });
    if (path.endsWith("/run")) return runAnswer();
    return new Response(JSON.stringify({ quotes: {}, odds: {}, signals: {}, notes: {}, user: { id: "u", email: "a@b.c", name: "A", role: "TRADER", permissions: ["research:read"], mfa_enabled: true, enrolment_required: false, must_change_password: false } }), { status: 200 });
  });
});
afterEach(() => vi.unstubAllGlobals());
const mount = () => render(<Providers><ResultsPage /></Providers>);

describe("screener results page", () => {
  it("runs the screen from its address and lists every match with the fields it screened on", async () => {
    mount();
    expect(await screen.findByText("Tata Consultancy")).toBeInTheDocument();
    expect(screen.getByText("₹3,500")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /RSI \(14\)/ })).toBeInTheDocument();
    expect(screen.getByText("1 stock match")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "TCS" })).toHaveAttribute("href", "/data/instruments?id=1");
    expect(calls.find((c) => c.path === "/api/screener/run")?.body).toEqual({ conditions: SCREEN.conditions, match: "all", sort: "rsi_14", descending: false });
  });

  it("says in words what was screened and offers the way back to edit it", async () => {
    mount();
    await screen.findByText("Tata Consultancy"); // the field names have arrived
    expect(screen.getByTestId("screen-words")).toHaveTextContent("Stocks where Price to earnings (P/E) between 1 and 20, and RSI (14) ≤ 40.");
    expect(screen.getByRole("link", { name: /Edit this screen/ })).toHaveAttribute("href", builderHref(SCREEN));
  });

  it("sorts by a column by changing the address, so the sorted list can be shared and refreshed", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: /RSI \(14\)/ })); // the screen's own sort column, ascending: a click reverses it
    expect(nav.replace).toHaveBeenCalledWith(resultsHref({ ...SCREEN, sort: "rsi_14", descending: true }));
    fireEvent.click(screen.getByRole("button", { name: /Change, 1 day/ }));
    expect(nav.replace).toHaveBeenLastCalledWith(resultsHref({ ...SCREEN, sort: "chg_1d", descending: true }));
  });

  it("on a phone lists each match as a card with its price and figures, and sorts from a menu instead of column headers", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
    mount();
    const list = within(await screen.findByRole("list", { name: "Screen results" }));
    expect(list.getByRole("link", { name: "TCS" })).toHaveAttribute("href", "/data/instruments?id=1");
    expect(list.getByText("Tata Consultancy")).toBeInTheDocument();
    expect(list.getByText("₹3,500")).toBeInTheDocument();
    expect(list.getByText("RSI (14)")).toBeInTheDocument();
    expect(screen.queryByRole("table")).toBeNull();
    fireEvent.change(screen.getByLabelText("Sort by"), { target: { value: "chg_1d" } });
    expect(nav.replace).toHaveBeenLastCalledWith(resultsHref({ ...SCREEN, sort: "chg_1d", descending: true }));
    fireEvent.click(screen.getByRole("button", { name: /Lowest first: tap for highest first/ })); // the screen's own order is ascending: the button reverses it
    expect(nav.replace).toHaveBeenLastCalledWith(resultsHref({ ...SCREEN, sort: "rsi_14", descending: true }));
  });

  it("says plainly when nothing matches and when the screen cannot be run", async () => {
    runAnswer = () => new Response(JSON.stringify({ total: 0, sort: null, rows: [] }), { status: 200 });
    const first = mount();
    expect(await screen.findByText("Nothing matches")).toBeInTheDocument();
    first.unmount();
    runAnswer = () => new Response(JSON.stringify({ detail: "unknown field nope" }), { status: 400 });
    mount();
    expect(await screen.findByText("unknown field nope")).toBeInTheDocument();
  });

  it("sends someone who arrives without a usable screen back to the builder", async () => {
    for (const search of ["", "screen=%7Bnot-json", `screen=${encodeURIComponent(JSON.stringify({ conditions: "pe", match: "all" }))}`]) {
      nav.search = search;
      const view = mount();
      expect(await screen.findByText("No screen to show")).toBeInTheDocument();
      expect(screen.getByRole("link", { name: "Go to the screener" })).toHaveAttribute("href", "/screener");
      expect(calls.some((c) => c.path === "/api/screener/run")).toBe(false);
      view.unmount();
    }
  });
});
