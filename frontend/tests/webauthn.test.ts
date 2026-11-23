import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { b64urlToBytes, bytesToB64url, createPasskey, signChallenge, webauthnSupported } from "@/lib/webauthn";
import { clearDeviceLock, readDeviceLock, writeDeviceLock } from "@/lib/appLock";

const buf = (...n: number[]) => new Uint8Array(n).buffer;
function stubBrowser(over: { create?: unknown; get?: unknown }) {
  vi.stubGlobal("PublicKeyCredential", class {});
  Object.defineProperty(navigator, "credentials", { value: { create: over.create, get: over.get }, configurable: true });
}
const memory = () => { const m = new Map<string, string>(); return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) }; };
beforeEach(() => vi.stubGlobal("localStorage", memory()));
afterEach(() => { vi.unstubAllGlobals(); Object.defineProperty(navigator, "credentials", { value: undefined, configurable: true }); });

describe("base64url", () => {
  it("round-trips any bytes, including the ones that need - and _ and no padding", () => {
    const raw = new Uint8Array([0xfb, 0xff, 0x00, 0x3e, 0x3f, 0x01]);
    const text = bytesToB64url(raw);
    expect(text).not.toMatch(/[+/=]/);
    expect([...b64urlToBytes(text)]).toEqual([...raw]);
    expect(bytesToB64url(new Uint8Array([1, 2, 3]).buffer)).toBe("AQID");
  });
});

describe("registering a passkey", () => {
  const options = { challenge: "AQID", rp: { id: "h.example", name: "n" }, user: { id: "BAUG", name: "jane", displayName: "Jane" }, pubKeyCredParams: [{ type: "public-key", alg: -7 }], excludeCredentials: [{ id: "CQ", type: "public-key" }], authenticatorSelection: { userVerification: "required" } };
  it("hands the browser real bytes and returns what the server needs, as JSON", async () => {
    const create = vi.fn().mockResolvedValue({ id: "AQID", rawId: buf(1, 2, 3), type: "public-key", response: { clientDataJSON: buf(7), attestationObject: buf(8, 9), getTransports: () => ["internal"] }, getClientExtensionResults: () => ({}) });
    stubBrowser({ create });
    const out = await createPasskey(options);
    const sent = create.mock.calls[0]?.[0].publicKey;
    expect([...new Uint8Array(sent.challenge)]).toEqual([1, 2, 3]);
    expect([...new Uint8Array(sent.user.id)]).toEqual([4, 5, 6]);
    expect([...new Uint8Array(sent.excludeCredentials[0].id)]).toEqual([9]);
    expect(sent.authenticatorSelection.userVerification).toBe("required");
    expect(out).toEqual({ id: "AQID", rawId: "AQID", type: "public-key", response: { clientDataJSON: "Bw", attestationObject: "CAk", transports: ["internal"] }, clientExtensionResults: {} });
  });
  it("explains a cancelled or unrecognised fingerprint in plain words", async () => {
    stubBrowser({ create: vi.fn().mockRejectedValue(Object.assign(new Error("x"), { name: "NotAllowedError" })) });
    await expect(createPasskey(options)).rejects.toThrow(/cancelled or not recognised/i);
  });
});

describe("unlocking", () => {
  const options = { challenge: "AQID", rpId: "h.example", allowCredentials: [{ id: "CQ", type: "public-key" }], userVerification: "required" };
  it("signs the server's challenge and returns the answer as JSON", async () => {
    const get = vi.fn().mockResolvedValue({ id: "CQ", rawId: buf(9), type: "public-key", response: { clientDataJSON: buf(1), authenticatorData: buf(2), signature: buf(3), userHandle: null }, getClientExtensionResults: () => ({}) });
    stubBrowser({ get });
    const out = await signChallenge(options);
    const sent = get.mock.calls[0]?.[0].publicKey;
    expect([...new Uint8Array(sent.challenge)]).toEqual([1, 2, 3]);
    expect([...new Uint8Array(sent.allowCredentials[0].id)]).toEqual([9]);
    expect(out).toMatchObject({ id: "CQ", rawId: "CQ", response: { clientDataJSON: "AQ", authenticatorData: "Ag", signature: "Aw", userHandle: null } });
  });
  it("says so when the browser has no way to check a fingerprint", async () => {
    expect(webauthnSupported()).toBe(false);
    await expect(signChallenge(options)).rejects.toThrow(/not supported/i);
  });
});

describe("the lock setting kept on this device", () => {
  it("remembers the choice, forgets it on request, and survives a browser that refuses storage", () => {
    expect(readDeviceLock()).toBeNull();
    writeDeviceLock({ enabled: true, afterS: 300 });
    expect(readDeviceLock()).toEqual({ enabled: true, afterS: 300 });
    clearDeviceLock();
    expect(readDeviceLock()).toBeNull();
    localStorage.setItem("appLock.v1", "not json");
    expect(readDeviceLock()).toBeNull(); // junk is no setting
    localStorage.setItem("appLock.v1", JSON.stringify({ enabled: true, afterS: 7 }));
    expect(readDeviceLock()).toBeNull(); // a time the server does not offer is no setting
    vi.stubGlobal("localStorage", { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); }, removeItem: () => { throw new Error("blocked"); } });
    expect(readDeviceLock()).toBeNull();
    expect(() => clearDeviceLock()).not.toThrow();
    expect(() => writeDeviceLock({ enabled: true, afterS: 300 })).not.toThrow();
  });
});
