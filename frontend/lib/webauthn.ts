/** The browser side of the fingerprint lock (WebAuthn). The server sends options with every binary value as base64url text; the browser API wants real bytes, and the server wants its answer back as text. */

export const b64urlToBytes = (text: string): Uint8Array<ArrayBuffer> => {
  const b64 = text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4);
  const bin = atob(b64);
  const out = new Uint8Array(new ArrayBuffer(bin.length));
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
};

export const bytesToB64url = (raw: ArrayBuffer | Uint8Array): string => {
  const bytes = raw instanceof Uint8Array ? raw : new Uint8Array(raw);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
};

/** Whether this browser can ask a phone's sensor to check a person. False in an old browser, or where the page is not on https. */
export const webauthnSupported = (): boolean => typeof window !== "undefined" && "PublicKeyCredential" in window && Boolean(navigator.credentials);

/** Whether the phone has a screen lock or fingerprint it can use for this (a laptop without one answers false). */
export async function platformAuthenticatorAvailable(): Promise<boolean> {
  if (!webauthnSupported()) return false;
  try {
    return await PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable();
  } catch {
    return false;
  }
}

type Descriptor = { id: string; type: string; transports?: string[] };
const descriptors = (list: unknown): PublicKeyCredentialDescriptor[] | undefined =>
  Array.isArray(list) ? (list as Descriptor[]).map((d) => ({ ...d, id: b64urlToBytes(d.id), type: "public-key" as const, transports: d.transports as AuthenticatorTransport[] | undefined })) : undefined;

/** A cancelled prompt and an unrecognised fingerprint look the same to the page, on purpose. */
function friendly(e: unknown): Error {
  if (e instanceof Error && (e.name === "NotAllowedError" || e.name === "AbortError")) return new Error("The fingerprint was cancelled or not recognised. Try again.");
  if (e instanceof Error && e.name === "InvalidStateError") return new Error("This phone is already registered.");
  return e instanceof Error ? e : new Error("The fingerprint check failed.");
}

/** Ask the phone to create a passkey (it checks the fingerprint). Returns the answer in the form the server verifies. */
export async function createPasskey(options: Record<string, unknown>): Promise<Record<string, unknown>> {
  if (!webauthnSupported()) throw new Error("This browser does not support fingerprint lock (it is not supported here, or the page is not on https).");
  const o = options as { challenge: string; user: { id: string; name: string; displayName: string }; excludeCredentials?: unknown };
  let cred: PublicKeyCredential | null;
  try {
    cred = (await navigator.credentials.create({
      publicKey: { ...(options as object), challenge: b64urlToBytes(o.challenge), user: { ...o.user, id: b64urlToBytes(o.user.id) }, excludeCredentials: descriptors(o.excludeCredentials) } as unknown as PublicKeyCredentialCreationOptions,
    })) as PublicKeyCredential | null;
  } catch (e) {
    throw friendly(e);
  }
  if (!cred) throw new Error("The phone did not return a passkey.");
  const r = cred.response as AuthenticatorAttestationResponse;
  return {
    id: cred.id,
    rawId: bytesToB64url(cred.rawId),
    type: cred.type,
    response: { clientDataJSON: bytesToB64url(r.clientDataJSON), attestationObject: bytesToB64url(r.attestationObject), transports: r.getTransports?.() ?? [] },
    clientExtensionResults: cred.getClientExtensionResults(),
  };
}

/** Ask the phone to sign the server's challenge (it checks the fingerprint). Returns the answer in the form the server verifies. */
export async function signChallenge(options: Record<string, unknown>): Promise<Record<string, unknown>> {
  if (!webauthnSupported()) throw new Error("This browser does not support fingerprint lock (it is not supported here, or the page is not on https).");
  const o = options as { challenge: string; allowCredentials?: unknown };
  let cred: PublicKeyCredential | null;
  try {
    cred = (await navigator.credentials.get({ publicKey: { ...(options as object), challenge: b64urlToBytes(o.challenge), allowCredentials: descriptors(o.allowCredentials) } as unknown as PublicKeyCredentialRequestOptions })) as PublicKeyCredential | null;
  } catch (e) {
    throw friendly(e);
  }
  if (!cred) throw new Error("The phone did not return a signature.");
  const r = cred.response as AuthenticatorAssertionResponse;
  return {
    id: cred.id,
    rawId: bytesToB64url(cred.rawId),
    type: cred.type,
    response: { clientDataJSON: bytesToB64url(r.clientDataJSON), authenticatorData: bytesToB64url(r.authenticatorData), signature: bytesToB64url(r.signature), userHandle: r.userHandle ? bytesToB64url(r.userHandle) : null },
    clientExtensionResults: cred.getClientExtensionResults(),
  };
}
