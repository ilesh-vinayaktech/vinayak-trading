import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DataTable } from "@/components/ui/DataTable";
import { useNarrow } from "@/lib/useNarrow";

function fakeMatchMedia(initial: boolean) {
  const listeners = new Set<() => void>();
  const mql = { matches: initial, addEventListener: (_: string, f: () => void) => listeners.add(f), removeEventListener: (_: string, f: () => void) => listeners.delete(f) };
  vi.stubGlobal("matchMedia", vi.fn(() => mql));
  return { set(v: boolean) { mql.matches = v; listeners.forEach((f) => f()); }, listeners };
}
afterEach(() => vi.unstubAllGlobals());
const Probe = () => <p>{useNarrow() ? "narrow" : "wide"}</p>;

describe("useNarrow", () => {
  it("is wide where there is no way to ask (the server render, an old browser): the table is the safe default", () => {
    render(<Probe />);
    expect(screen.getByText("wide")).toBeInTheDocument();
  });
  it("follows the screen: narrow on a phone, and changes when the phone is turned", () => {
    const m = fakeMatchMedia(true);
    render(<Probe />);
    expect(screen.getByText("narrow")).toBeInTheDocument();
    act(() => m.set(false));
    expect(screen.getByText("wide")).toBeInTheDocument();
  });
  it("stops listening when the page goes away", () => {
    const m = fakeMatchMedia(true);
    render(<Probe />).unmount();
    expect(m.listeners.size).toBe(0);
  });
  it("asks about the phone layout's limit: under 768px, where the md breakpoint starts", () => {
    fakeMatchMedia(false);
    render(<Probe />);
    expect(window.matchMedia).toHaveBeenCalledWith("(max-width: 767px)");
  });
});

describe("DataTable with a card layout", () => {
  type R = { id: string; name: string };
  const rows: R[] = [{ id: "1", name: "TCS" }, { id: "2", name: "INFY" }];
  const cols = [{ key: "n", header: "Name", cell: (r: R) => <span>{r.name}</span> }];
  const card = (r: R) => <b>card of {r.name}</b>;
  const mount = () => render(<DataTable<R> caption="People" columns={cols} rows={rows} rowKey={(r) => r.id} card={card} empty={<p>nobody</p>} />);

  it("shows the table on a wide screen even when a card layout is offered", () => {
    mount();
    expect(screen.getByRole("table", { name: "People" })).toBeInTheDocument();
    expect(screen.queryByText("card of TCS")).toBeNull();
  });
  it("shows one card per row and no table on a phone", () => {
    fakeMatchMedia(true);
    mount();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getAllByRole("listitem").map((e) => e.textContent)).toEqual(["card of TCS", "card of INFY"]);
  });
  it("says nobody on a phone too, and shows placeholders while loading", () => {
    fakeMatchMedia(true);
    const none = render(<DataTable<R> caption="People" columns={cols} rows={[]} rowKey={(r) => r.id} card={card} empty={<p>nobody</p>} />);
    expect(screen.getByText("nobody")).toBeInTheDocument();
    none.unmount();
    render(<DataTable<R> caption="People" columns={cols} rows={undefined} loading rowKey={(r) => r.id} card={card} empty={<p>nobody</p>} />);
    expect(screen.queryByRole("listitem")).toBeNull();
    expect(screen.getByRole("status", { name: "Loading" })).toBeInTheDocument();
  });
});
