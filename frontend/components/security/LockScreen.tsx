"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api } from "@/lib/api/client";
import { signChallenge } from "@/lib/webauthn";

/**
 * Covers the whole app while the session is locked. Nothing behind it is rendered, so no balance or position is in the page. Unlocking asks the phone to check the fingerprint and sign a
 * fresh challenge from the server; the server verifies the signature before it serves anything again. Signing out is always offered, for a phone whose fingerprint no longer works.
 */
export function LockScreen({ name, onUnlocked, onSignOut, auto = true }: { name: string; onUnlocked: () => void | Promise<void>; onSignOut: () => void; auto?: boolean }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const tried = useRef(false);
  const unlock = useCallback(async () => {
    setBusy(true);
    setError(null);
    try {
      await api.unlock(await signChallenge(await api.unlockOptions()));
      await onUnlocked();
    } catch (e) {
      const text = e instanceof Error ? e.message : "The fingerprint check failed.";
      setError(text);
      if (e instanceof ApiError && e.status === 401 && /sign in again/i.test(text)) onSignOut(); // too many tries: the session is gone, only the password starts another
    } finally {
      setBusy(false);
    }
  }, [onUnlocked, onSignOut]);
  useEffect(() => {
    if (!auto || tried.current) return;
    tried.current = true;
    void unlock(); // ask for the fingerprint as soon as the app opens; if the browser wants a tap first, the button is there
  }, [auto, unlock]);
  return (
    <div role="dialog" aria-modal="true" aria-label="Locked" className="fixed inset-0 z-[100] flex flex-col items-center justify-center gap-5 bg-slate-900 p-6 text-center text-white">
      <div className="flex h-16 w-16 items-center justify-center rounded-2xl bg-slate-800 text-3xl" aria-hidden="true">🔒</div>
      <div>
        <h1 className="text-xl font-semibold">Locked</h1>
        <p className="mt-1 text-sm text-slate-300">{name ? `${name}, u` : "U"}se your fingerprint to open the console.</p>
      </div>
      <button type="button" disabled={busy} onClick={() => void unlock()} className="w-full max-w-xs rounded-xl bg-emerald-500 px-4 py-3 text-base font-semibold text-slate-950 disabled:opacity-60">
        Unlock with fingerprint
      </button>
      {error ? <p role="alert" className="max-w-xs text-sm text-red-300">{error}</p> : null}
      <button type="button" onClick={onSignOut} className="text-sm text-slate-300 underline">Sign out</button>
    </div>
  );
}
