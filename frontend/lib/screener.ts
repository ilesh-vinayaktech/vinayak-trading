import type { ScreenerCondition } from "@/lib/schemas";

/** A screen: what the builder page hands to the results page, in the address bar so Back, refresh and bookmarks all work. */
export type Screen = { conditions: ScreenerCondition[]; match: "all" | "any"; sort?: string; descending?: boolean; preset?: string };

const MAX_CONDITIONS = 25;
const OPS = new Set(["gt", "gte", "lt", "lte", "eq", "ne", "between"]);

export const encodeScreen = (s: Screen): string => JSON.stringify(s);

/** Reads a screen back from the address bar; anything that is not a well-formed screen is null (the page then shows an empty builder). */
export function decodeScreen(raw: string | null): Screen | null {
  if (!raw) return null;
  try {
    const v = JSON.parse(raw) as Partial<Screen> | null;
    if (!v || (v.match !== "all" && v.match !== "any") || !Array.isArray(v.conditions) || v.conditions.length > MAX_CONDITIONS) return null;
    for (const c of v.conditions as Partial<ScreenerCondition>[]) {
      if (typeof c?.field !== "string" || typeof c.op !== "string" || !OPS.has(c.op) || c.value === undefined || c.value === null) return null;
    }
    return { conditions: v.conditions, match: v.match, sort: typeof v.sort === "string" ? v.sort : undefined, descending: typeof v.descending === "boolean" ? v.descending : undefined, preset: typeof v.preset === "string" ? v.preset : undefined };
  } catch {
    return null;
  }
}

export const resultsHref = (s: Screen): string => `/screener/results?screen=${encodeURIComponent(encodeScreen(s))}`;
export const builderHref = (s: Screen): string => `/screener?screen=${encodeURIComponent(encodeScreen(s))}`;

const UNIT: Record<string, string> = { pct: "%", x: "", days: " d", crore: " Cr", inr: "₹", text: "" };
export const fmt = (v: string | number | boolean | null | undefined, unit: string): string => {
  if (v === null || v === undefined) return "–";
  const n = Number(v);
  if (unit === "text" || Number.isNaN(n)) return String(v);
  const s = n.toLocaleString("en-IN", { maximumFractionDigits: 2 });
  return unit === "inr" ? `₹${s}` : `${s}${UNIT[unit] ?? ""}`;
};
export const BASE_COLS = ["price", "chg_1d", "score"];
