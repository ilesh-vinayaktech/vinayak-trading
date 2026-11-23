import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SectorPanel } from "@/components/market/SectorPanel";
import { RotationView, shade } from "@/components/market/RotationView";
import { rotationSchema } from "@/lib/schemas";

const per = (v: number, key: "year" | "quarter", label: string, partial = false) => ({ [key]: label, partial, excess: v });
const G = (name: string, phase: string, symbol: string | null, rank: number, m: [number, number, number, number], ys: number[], over = {}) => ({
  name, symbol, stocks: 20, rank, rank_before: rank + 2, rs: { m1: m[0], m3: m[1], m6: m[2], m12: m[3] }, trend: m[1], phase, above_200: 64.4,
  quarters: ys.map((v, i) => per(v, "quarter", `202${i % 5}Q${(i % 4) + 1}`, i === ys.length - 1)),
  years: ys.slice(0, 3).map((v, i) => per(v, "year", `202${3 + i}`, i === 2)), ahead_years: 4, counted_years: 5, ...over,
});
const DATA = {
  as_of: "2026-11-23", summary: "Strong (ahead of the market over 6 months and over the last 3): Healthcare. Weak (behind over both): Metals.", skipped: [{ name: "Diversified", stocks: 1 }],
  industries: [G("Healthcare", "Strong", "NIFTY HEALTHCARE", 1, [6, 8, 8.3, 22], [12, 6, -3, 20]), G("Metals", "Weak", null, 2, [-4.6, -6.7, -17.7, 5.3], [-20, -7, -2, -16], { ahead_years: 0, rank_before: 1 })],
};
const backend = (body: unknown) => vi.stubGlobal("fetch", async () => new Response(JSON.stringify(body), { status: 200 }));
const wrap = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);
afterEach(() => vi.unstubAllGlobals());

describe("RotationView", () => {
  it("matches the schema", () => expect(rotationSchema.safeParse(DATA).success).toBe(true));

  it("shades ahead of the market green and behind red, deeper the bigger it is", () => {
    expect(shade(20)).toBe("bg-emerald-300");
    expect(shade(7)).toBe("bg-emerald-200");
    expect(shade(1)).toBe("bg-emerald-100");
    expect(shade(-1)).toBe("bg-red-100");
    expect(shade(-7)).toBe("bg-red-200");
    expect(shade(-20)).toBe("bg-red-300");
    expect(shade(null)).toBe("");
    expect(shade(0)).toBe("");
  });

  it("shows the summary, each industry's phase, its windows coloured, its rank move and the years it was ahead", async () => {
    backend(DATA);
    wrap(<RotationView />);
    expect(await screen.findByTestId("rotation-summary")).toHaveTextContent("Healthcare");
    const row = screen.getAllByRole("rowheader", { name: /Healthcare/ })[0]!.closest("tr") as HTMLElement;
    expect(row).toHaveTextContent("Strong");
    expect(screen.getAllByRole("link", { name: "Healthcare" })[0]).toHaveAttribute("href", "/market/index?symbol=NIFTY%20HEALTHCARE");
    expect(row).toHaveTextContent("up 2"); // was rank 3 three months ago
    expect(row).toHaveTextContent("4 of 5");
    expect(row.querySelector("td.bg-emerald-300")).not.toBeNull(); // +22 over 12 months
    const worst = screen.getAllByRole("rowheader", { name: /Metals/ })[0]!.closest("tr") as HTMLElement;
    expect(worst).toHaveTextContent("Weak");
    expect(worst).toHaveTextContent("down 1");
    expect(worst.querySelector("td.bg-red-300")).not.toBeNull(); // -17.7 over 6 months
    expect(screen.getByText(/Diversified \(1\)/)).toBeInTheDocument(); // left out for too few stocks
    expect(screen.getByText(/did not pass its rule/)).toBeInTheDocument();
  });

  it("says so when there is nothing to compare, and when loading fails", async () => {
    backend({ as_of: null, summary: null, skipped: [], industries: [] });
    const { unmount } = wrap(<RotationView />);
    expect(await screen.findByText("No history yet")).toBeInTheDocument();
    unmount();
    vi.stubGlobal("fetch", async () => new Response("{}", { status: 500 }));
    wrap(<RotationView />);
    expect(await screen.findByText("Could not load the rotation")).toBeInTheDocument();
  });
});

describe("the sectors panel", () => {
  const SECTORS = { as_of: "2026-11-23", benchmark: "NIFTY 500", sectors: [{ name: "PSU bank", score: 70, close: 1, ret_1d: 0.01, ret_5d: 0, ret_21d: 0, ret_63d: 0, ret_252d: null, above_50: true, above_200: true, rs_ratio: 101, rs_momentum: 100, quadrant: "Leading", symbol: "NIFTY PSU BANK", now: null }] };
  it("has one set of names across its tabs and asks for the 5-year history only when that tab is opened", async () => {
    const urls: string[] = [];
    vi.stubGlobal("fetch", async (u: string) => { urls.push(String(u)); return new Response(JSON.stringify(String(u).includes("rotation") ? DATA : SECTORS), { status: 200 }); });
    wrap(<SectorPanel />);
    expect(await screen.findByRole("link", { name: "PSU bank" })).toHaveAttribute("href", "/market/index?symbol=NIFTY%20PSU%20BANK");
    expect(urls.some((u) => u.includes("rotation"))).toBe(false);
    fireEvent.click(screen.getByRole("tab", { name: "5-year history" }));
    expect(await screen.findByTestId("rotation-summary")).toBeInTheDocument();
    expect(urls.some((u) => u.includes("/api/market/rotation") && u.includes("by=index"))).toBe(true);
  });
});
