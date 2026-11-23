import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

describe("global layout rules", () => {
  it("makes every horizontal scroll container position: relative, so screen-reader-only text inside a wide table cannot widen the page", () => {
    const css = readFileSync("app/globals.css", "utf8");
    expect(css).toMatch(/\.overflow-x-auto\s*\{\s*position:\s*relative;?\s*\}/);
  });
});
