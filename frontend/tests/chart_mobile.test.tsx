import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { DrawingTools } from "@/components/charts/DrawingTools";

vi.stubGlobal("localStorage", { getItem: () => null, setItem: () => undefined, removeItem: () => undefined });
const mount = () => render(<DrawingTools handles={null} ready={0} tick={0} bars={[]} instrumentId={1} adjust="split" timeframe="1d"><div /></DrawingTools>);

describe("drawing tools on a phone", () => {
  it("are folded away until the Draw button is tapped, and fold away again with Done, so the chart keeps the full width", () => {
    mount();
    const rail = screen.getByRole("toolbar", { name: "Drawing tools" });
    expect(rail.className).toContain("hidden"); // phone: not shown
    expect(rail.className).toContain("md:flex"); // desktop: always there, as before
    fireEvent.click(screen.getByRole("button", { name: "Show drawing tools" }));
    expect(rail.className).toContain("flex");
    expect(rail.className).not.toMatch(/(^| )hidden( |$)/);
    expect(screen.getByRole("button", { name: "Hide drawing tools" })).toHaveTextContent("Done");
    fireEvent.click(screen.getByRole("button", { name: "Hide drawing tools" }));
    expect(rail.className).toMatch(/(^| )hidden( |$)/);
  });
  it("the Draw button is for phones only", () => {
    mount();
    expect(screen.getByRole("button", { name: "Show drawing tools" }).className).toContain("md:hidden");
  });
});
