import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import IntelPage from "@/app/market/intel/page";
import { Providers } from "@/app/providers";

vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn() }), usePathname: () => "/market/intel", useSearchParams: () => new URLSearchParams("") }));

const ME = { user: { id: "u1", email: "a@b.c", name: "A", role: "ADMIN", permissions: ["research:read"], mfa_enabled: true, enrolment_required: false, must_change_password: false, locked: false } };
const quote = (ltp: string, pct: number) => ({ ltp, prev_close: "100", change: "2.5", change_pct: pct, source: "live", as_of: "2026-11-24T05:00:00+00:00" });
const TABLE: Record<string, unknown> = {
  "GET /api/auth/me": ME,
  "GET /api/nse/flows": { rows: [{ date: "2026-11-23", fii_buy: 1, fii_sell: 2, fii_net: -1, dii_buy: 3, dii_sell: 1, dii_net: 2 }] },
  "GET /api/nse/most-active": { day: "2026-11-23", rows: [{ id: 7, symbol: "AAA", close: 100, volume: 5000, traded_value: 5e8 }] },
  "GET /api/nse/deals": { rows: [{ date: "2026-11-23", kind: "bulk", client: "FUND LLP", side: "BUY", quantity: 1000000, price: 200, value_cr: 20, remarks: null, id: 7, symbol: "AAA" }] },
  "GET /api/nse/insider": { rows: [{ id: 7, did: "1", symbol: "AAA", person: "P Person", category: "Promoters", type: "Buy", mode: "Market", quantity: 100, value: 30000, pct_after: 52, from_date: null, intimation_date: null, broadcast_at: "2026-11-22T10:00:00+00:00" }] },
  "GET /api/live/quotes": { quotes: { "7": quote("102.50", 2.5) } },
  "GET /api/live/indices": { live: true, indices: [{ exchange: "NSE", symbol: "NIFTY 50", source: "live", ltp: "25000.00", prev_close: "24900", change: "100", change_pct: 0.4, day_high: null, day_low: null, as_of: "2026-11-24T05:00:00+00:00", spark: [] }] },
};
beforeEach(() => vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
  const hit = TABLE[`${init?.method ?? "GET"} ${new URL(String(input)).pathname}`];
  return new Response(JSON.stringify(hit ?? {}), { status: hit === undefined ? 404 : 200 });
}));
afterEach(() => vi.unstubAllGlobals());
const mount = () => render(<Providers><IntelPage /></Providers>);
const open = async (tab: string) => fireEvent.click(await screen.findByRole("tab", { name: tab }));

describe("FII / DII page shows today's price move like everywhere else", () => {
  it("shows the market's move today above the tabs, including on the flows tab that has no stock prices", async () => {
    mount();
    const strip = await screen.findByRole("region", { name: "Market indices" });
    expect(await within(strip).findByText("Nifty 50")).toBeInTheDocument();
    expect(within(strip).getByText(/0\.40%/)).toBeInTheDocument();
  });

  it("keeps the live price column at every screen width, and lets the previous close give way to it on a phone", async () => {
    mount();
    await open("Most active");
    const live = await screen.findByRole("columnheader", { name: "Live price" });
    expect(live.className).not.toMatch(/hidden/); // it used to be hidden below sm, so a phone showed only yesterday's close
    expect(screen.getByRole("columnheader", { name: "Close" }).className).toContain("hidden sm:table-cell");
    expect(await screen.findByText("+2.50%")).toBeInTheDocument();
  });

  it("on a phone lists bulk and block deals as cards that carry the live price and move", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
    mount();
    await open("Bulk / block deals");
    const list = within(await screen.findByRole("list", { name: "Bulk and block deals" }));
    expect(await list.findByText("+2.50%")).toBeInTheDocument();
    expect(list.getByText("FUND LLP")).toBeInTheDocument();
    expect(list.getByText(/10,00,000 shares at/)).toBeTruthy();
    expect(list.getByRole("link", { name: "AAA" })).toHaveAttribute("href", "/data/instruments?id=7");
    expect(screen.queryByRole("table", { name: "Bulk and block deals" })).toBeNull();
  });

  it("on a phone lists insider trades as cards with the live price and move", async () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true, addEventListener() {}, removeEventListener() {} }));
    mount();
    await open("Insider trades");
    const list = within(await screen.findByRole("list", { name: "Insider trades" }));
    await waitFor(() => expect(list.getByText("+2.50%")).toBeInTheDocument());
    expect(list.getByText(/P Person/)).toBeInTheDocument();
    expect(list.getByText("Buy")).toBeInTheDocument();
    expect(list.getByText(/holding after \+?52/)).toBeTruthy();
  });
});
