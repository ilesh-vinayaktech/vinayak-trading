import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FingerprintLockSettings } from "@/components/security/FingerprintLockSettings";
import { readDeviceLock, writeDeviceLock } from "@/lib/appLock";
import { lockStatusSchema } from "@/lib/schemas";

const webauthn = vi.hoisted(() => ({ supported: true, available: true, create: vi.fn(async () => ({ id: "new", response: {} })) }));
vi.mock("@/lib/webauthn", () => ({ webauthnSupported: () => webauthn.supported, platformAuthenticatorAvailable: async () => webauthn.available, createPasskey: webauthn.create }));

const PHONE = { id: "cred1", label: "Jane's phone", created_at: "2026-11-23T10:00:00+00:00", last_used_at: null };
let status = { passkeys: [] as (typeof PHONE)[], lock: { enabled: false, after_s: null as number | null }, choices: [120, 300, 900, 3600] };
const calls: { path: string; method: string; body: unknown }[] = [];
const memory = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) }; };

beforeEach(() => {
  status = { passkeys: [], lock: { enabled: false, after_s: null }, choices: [120, 300, 900, 3600] };
  calls.length = 0;
  webauthn.supported = true;
  webauthn.available = true;
  vi.stubGlobal("localStorage", memory());
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    const path = new URL(url, "http://x").pathname, method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (path === "/api/auth/lock" && method === "GET") return new Response(JSON.stringify(status), { status: 200 });
    if (path === "/api/auth/passkeys/options") return new Response(JSON.stringify({ challenge: "AQID" }), { status: 200 });
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  });
});
afterEach(() => vi.unstubAllGlobals());
const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><FingerprintLockSettings /></QueryClientProvider>);

describe("fingerprint lock settings", () => {
  it("matches the schema", () => expect(lockStatusSchema.safeParse(status).success).toBe(true));

  it("says plainly when this browser, or this phone, cannot do it", async () => {
    webauthn.supported = false;
    const a = mount();
    expect(await screen.findByText(/cannot use the fingerprint lock/i)).toBeInTheDocument();
    a.unmount();
    webauthn.supported = true;
    webauthn.available = false;
    mount();
    expect(await screen.findByText(/no fingerprint or screen lock/i)).toBeInTheDocument();
  });

  it("registers this phone's fingerprint under a name and shows it in the list", async () => {
    mount();
    fireEvent.change(await screen.findByLabelText("Name for this phone"), { target: { value: "Jane's phone" } });
    status = { ...status, passkeys: [PHONE] };
    fireEvent.click(screen.getByRole("button", { name: "Add this phone's fingerprint" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/api/auth/passkeys" && c.method === "POST")?.body).toMatchObject({ label: "Jane's phone", credential: { id: "new" } }));
    expect(await screen.findByText("Jane's phone")).toBeInTheDocument();
  });

  it("will not turn the lock on until a fingerprint is registered", async () => {
    mount();
    expect(await screen.findByRole("button", { name: "Turn on the lock on this phone" })).toBeDisabled();
    expect(screen.getByText(/add this phone's fingerprint first/i)).toBeInTheDocument();
  });

  it("turns the lock on with the chosen time, remembers it on this device, and turns it off again", async () => {
    status = { ...status, passkeys: [PHONE] };
    mount();
    fireEvent.change(await screen.findByLabelText("Lock the app"), { target: { value: "900" } });
    fireEvent.click(screen.getByRole("button", { name: "Turn on the lock on this phone" }));
    await waitFor(() => expect(calls.find((c) => c.path === "/api/auth/lock/enable")?.body).toEqual({ after_s: 900 }));
    expect(readDeviceLock()).toEqual({ enabled: true, afterS: 900 });
    fireEvent.click(await screen.findByRole("button", { name: "Turn off the lock on this phone" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/auth/lock/disable")).toBe(true));
    expect(readDeviceLock()).toBeNull();
  });

  it("removes a fingerprint, and forgets the device's lock when the last one goes", async () => {
    status = { ...status, passkeys: [PHONE] };
    writeDeviceLock({ enabled: true, afterS: 300 });
    mount();
    const row = (await screen.findByText("Jane's phone")).closest("li") as HTMLElement;
    status = { ...status, passkeys: [] };
    fireEvent.click(within(row).getByRole("button", { name: /Remove/ }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/api/auth/passkeys/cred1")).toBe(true));
    await waitFor(() => expect(readDeviceLock()).toBeNull()); // the server turned the lock off with its last key
  });

  it("explains how to put the app on the home screen", async () => {
    mount();
    expect(await screen.findByText(/Add to Home screen/i)).toBeInTheDocument();
  });
});
