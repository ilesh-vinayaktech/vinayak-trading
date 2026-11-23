import { describe, expect, it } from "vitest";
import { decodeScreen, encodeScreen, fmt, resultsHref, type Screen } from "@/lib/screener";

const SCREEN: Screen = { conditions: [{ field: "pe", op: "between", value: ["1", "20"] }, { field: "rsi_14", op: "lte", value: "40" }], match: "all", sort: "rsi_14", descending: false, preset: "value-oversold" };

describe("a screen in the address bar", () => {
  it("round-trips, so the results page can be bookmarked, refreshed and shared", () => {
    expect(decodeScreen(encodeScreen(SCREEN))).toEqual(SCREEN);
  });
  it("builds the results page address from a screen", () => {
    const href = resultsHref(SCREEN);
    expect(href.startsWith("/screener/results?screen=")).toBe(true);
    expect(decodeScreen(new URL(href, "http://x").searchParams.get("screen"))).toEqual(SCREEN);
  });
  it("accepts a screen with no sort and no preset", () => {
    const bare: Screen = { conditions: [{ field: "pe", op: "gt", value: "5" }], match: "any" };
    expect(decodeScreen(encodeScreen(bare))).toEqual(bare);
  });
  it("says nothing rather than guessing when the address is missing, mangled or not a screen", () => {
    expect(decodeScreen(null)).toBeNull();
    expect(decodeScreen("")).toBeNull();
    expect(decodeScreen("{not json")).toBeNull();
    expect(decodeScreen(JSON.stringify({ conditions: "pe", match: "all" }))).toBeNull(); // conditions must be a list
    expect(decodeScreen(JSON.stringify({ conditions: [{ field: "pe" }], match: "all" }))).toBeNull(); // a condition needs an operator and a value
    expect(decodeScreen(JSON.stringify({ conditions: [], match: "some" }))).toBeNull(); // all or any
    expect(decodeScreen(JSON.stringify({ conditions: Array.from({ length: 40 }, () => ({ field: "pe", op: "gt", value: "1" })), match: "all" }))).toBeNull(); // a page address is not a place for a novel
  });
});

describe("a figure in a results table", () => {
  it("shows a dash for nothing, the unit for a number, and text as it is", () => {
    expect(fmt(null, "pct")).toBe("–");
    expect(fmt("3500.0000", "inr")).toBe("₹3,500");
    expect(fmt("1.5", "pct")).toBe("1.5%");
    expect(fmt("Breakout", "text")).toBe("Breakout");
  });
});
