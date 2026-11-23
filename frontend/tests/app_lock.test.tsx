import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppLockGate } from "@/components/security/AppLockGate";
import { LockScreen } from "@/components/security/LockScreen";
import { LOCKED_EVENT } from "@/lib/api/client";
import { meSchema, type User } from "@/lib/schemas";
import { writeDeviceLock } from "@/lib/appLock";

vi.mock("@/lib/webauthn", () => ({ signChallenge: vi.fn(async () => ({ id: "cred", response: {} })) }));

const USER: User = { id: "u1", email: "jane@example.com", name: "Jane", role: "TRADER", permissions: ["strategy:own"], mfa_enabled: true, enrolment_required: false, must_change_password: false, locked: false };
const calls: { path: string; method: string }[] = [];
let answers: Record<string, () => Response> = {};
const json = (body: unknown, status = 200) => () => new Response(JSON.stringify(body), { status });
const memory = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) }; };

beforeEach(() => {
  calls.length = 0;
  answers = { "POST /api/auth/unlock/options": json({ challenge: "AQID" }), "POST /api/auth/unlock": json({ ok: true }), "POST /api/auth/lock": json({ ok: true }), "GET /api/auth/me": json({ user: USER }) };
  vi.stubGlobal("localStorage", memory());
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const path = new URL(url, "http://x").pathname, method = init?.method ?? "GET";
    calls.push({ path, method });
    return (answers[`${method} ${path}`] ?? json({}, 404))();
  });
});
afterEach(() => vi.unstubAllGlobals());

const wrap = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);
const setVisibility = (state: "hidden" | "visible") => { Object.defineProperty(document, "visibilityState", { value: state, configurable: true }); document.dispatchEvent(new Event("visibilitychange")); };

describe("the lock screen", () => {
  it("asks the phone for the fingerprint and unlocks when the server accepts it", async () => {
    const done = vi.fn();
    wrap(<LockScreen name="Jane" onUnlocked={done} onSignOut={vi.fn()} auto={false} />);
    expect(screen.getByText("Locked")).toBeInTheDocument();
    expect(screen.getByText(/Jane/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Unlock with fingerprint" }));
    await waitFor(() => expect(done).toHaveBeenCalled());
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual(["POST /api/auth/unlock/options", "POST /api/auth/unlock"]);
  });

  it("says so when the fingerprint is not accepted and lets the person try again, without unlocking", async () => {
    answers["POST /api/auth/unlock"] = json({ detail: "Fingerprint not accepted." }, 401);
    const done = vi.fn();
    wrap(<LockScreen name="Jane" onUnlocked={done} onSignOut={vi.fn()} auto={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Unlock with fingerprint" }));
    expect(await screen.findByText("Fingerprint not accepted.")).toBeInTheDocument();
    expect(done).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Unlock with fingerprint" })).toBeEnabled();
  });

  it("ends the session when the server says too many tries, so only the password can start another", async () => {
    answers["POST /api/auth/unlock"] = json({ detail: "Fingerprint not accepted. Sign in again." }, 401);
    const out = vi.fn();
    wrap(<LockScreen name="Jane" onUnlocked={vi.fn()} onSignOut={out} auto={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Unlock with fingerprint" }));
    await waitFor(() => expect(out).toHaveBeenCalled());
  });

  it("always offers a way out with the password", () => {
    const out = vi.fn();
    wrap(<LockScreen name="Jane" onUnlocked={vi.fn()} onSignOut={out} auto={false} />);
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(out).toHaveBeenCalled();
  });
});

describe("the gate around the app", () => {
  const app = (user: User = USER, out = vi.fn()) => wrap(<AppLockGate user={user} onSignOut={out} autoUnlock={false}><p>Positions and money</p></AppLockGate>);

  it("shows the app to an unlocked session and only the lock screen to a locked one, so nothing private is in the page", () => {
    const first = app();
    expect(screen.getByText("Positions and money")).toBeInTheDocument();
    first.unmount();
    app({ ...USER, locked: true });
    expect(screen.queryByText("Positions and money")).toBeNull();
    expect(screen.getByText("Locked")).toBeInTheDocument();
  });

  it("covers the app at once when the server answers 423 to anything", async () => {
    app();
    act(() => void window.dispatchEvent(new Event(LOCKED_EVENT)));
    await screen.findByText("Locked");
    expect(screen.queryByText("Positions and money")).toBeNull();
  });

  it("locks when the app comes back after longer away than this device chose, and not before", () => {
    writeDeviceLock({ enabled: true, afterS: 300 });
    const now = vi.spyOn(Date, "now");
    app();
    now.mockReturnValue(1_000_000);
    act(() => setVisibility("hidden"));
    now.mockReturnValue(1_000_000 + 200_000); // away 3 minutes
    act(() => setVisibility("visible"));
    expect(screen.getByText("Positions and money")).toBeInTheDocument();
    now.mockReturnValue(2_000_000);
    act(() => setVisibility("hidden"));
    now.mockReturnValue(2_000_000 + 400_000); // away 6 minutes
    act(() => setVisibility("visible"));
    expect(screen.getByText("Locked")).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/api/auth/lock")).toBe(true); // and the server is told, so another tab is locked too
    now.mockRestore();
  });

  it("with 'as soon as I leave' locks the server the moment the app is hidden and the screen when it returns", () => {
    writeDeviceLock({ enabled: true, afterS: 120 });
    app();
    act(() => setVisibility("hidden"));
    expect(calls.some((c) => c.path === "/api/auth/lock")).toBe(true); // sent as the app goes to the background
    act(() => setVisibility("visible"));
    expect(screen.getByText("Locked")).toBeInTheDocument();
  });

  it("never locks a device that has not turned the lock on", () => {
    app();
    act(() => setVisibility("hidden"));
    act(() => setVisibility("visible"));
    expect(screen.getByText("Positions and money")).toBeInTheDocument();
    expect(calls).toEqual([]);
  });

  it("returns to the app after a successful unlock, with the person's full details fetched again", async () => {
    app({ ...USER, locked: true });
    fireEvent.click(screen.getByRole("button", { name: "Unlock with fingerprint" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/auth/unlock")).toBe(true));
    expect(calls.some((c) => c.path === "/api/auth/me")).toBe(true);
  });
});

describe("the lock screen asks by itself", () => {
  it("asks for the fingerprint as soon as it appears, once, so opening the app is one touch", async () => {
    const done = vi.fn();
    wrap(<LockScreen name="Jane" onUnlocked={done} onSignOut={vi.fn()} />);
    await waitFor(() => expect(done).toHaveBeenCalledTimes(1));
    expect(calls.filter((c) => c.path === "/api/auth/unlock")).toHaveLength(1);
  });
});

describe("the answer of a locked session", () => {
  it("is read as a person with no permissions and no address, marked locked, so nothing in the console shows or allows anything", () => {
    const out = meSchema.parse({ user: { id: "u1", name: "Jane", locked: true } });
    expect(out.user).toMatchObject({ id: "u1", name: "Jane", locked: true, email: "", permissions: [], enrolment_required: false });
  });
  it("still reads an ordinary answer, and an older one that says nothing about the lock as not locked", () => {
    const old: Partial<User> = { ...USER };
    delete old.locked;
    expect(meSchema.parse({ user: USER }).user.locked).toBe(false);
    expect(meSchema.parse({ user: old }).user.locked).toBe(false);
  });
});
