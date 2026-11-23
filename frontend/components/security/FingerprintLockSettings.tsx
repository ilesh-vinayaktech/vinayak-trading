"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Alert } from "@/components/ui/Alert";
import { buttonClass, inputClass } from "@/components/ui/styles";
import { ApiError, api } from "@/lib/api/client";
import { clearDeviceLock, readDeviceLock, writeDeviceLock } from "@/lib/appLock";
import { fmtDateTime } from "@/lib/formatting";
import { LOCK_CHOICES } from "@/lib/schemas";
import { createPasskey, platformAuthenticatorAvailable, webauthnSupported } from "@/lib/webauthn";

const message = (e: unknown) => (e instanceof ApiError || e instanceof Error ? e.message : "Something went wrong. Try again.");

/** Add this phone's fingerprint and lock the app behind it. The phone keeps the private key and checks the fingerprint; the server keeps only a public key and refuses every request of a locked session. */
export function FingerprintLockSettings() {
  const qc = useQueryClient();
  const status = useQuery({ queryKey: ["lock"], queryFn: api.lockStatus, retry: false });
  const [canUse, setCanUse] = useState<boolean | null>(null);
  const [label, setLabel] = useState("This phone");
  const [after, setAfter] = useState<number>(readDeviceLock()?.afterS ?? 300);
  const [device, setDevice] = useState(readDeviceLock());
  const [installEvent, setInstallEvent] = useState<{ prompt: () => Promise<void> } | null>(null);
  useEffect(() => {
    void platformAuthenticatorAvailable().then(setCanUse);
    const on = (e: Event) => { e.preventDefault(); setInstallEvent(e as unknown as { prompt: () => Promise<void> }); };
    window.addEventListener("beforeinstallprompt", on);
    return () => window.removeEventListener("beforeinstallprompt", on);
  }, []);
  const refresh = () => qc.invalidateQueries({ queryKey: ["lock"] });
  const add = useMutation({
    mutationFn: async () => api.addPasskey(await createPasskey(await api.passkeyOptions()), label.trim() || "This phone"),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.removePasskey(id),
    onSuccess: async () => {
      const fresh = await qc.fetchQuery({ queryKey: ["lock"], queryFn: api.lockStatus, staleTime: 0 });
      if (fresh.passkeys.length === 0) { clearDeviceLock(); setDevice(null); } // the server turned the lock off with the last key
    },
  });
  const enable = useMutation({
    mutationFn: () => api.lockEnable(after),
    onSuccess: () => { writeDeviceLock({ enabled: true, afterS: after }); setDevice({ enabled: true, afterS: after }); void refresh(); },
  });
  const disable = useMutation({
    mutationFn: () => api.lockDisable(),
    onSuccess: () => { clearDeviceLock(); setDevice(null); void refresh(); },
  });
  const passkeys = status.data?.passkeys ?? [];
  const supported = webauthnSupported();
  const note = (title: string, text: string) => <div className="max-w-xl rounded-lg bg-slate-50 px-4 py-3 text-sm text-ink-soft"><p className="font-medium text-ink">{title}</p><p className="mt-1">{text}</p></div>; // plain text, not an alert: it is an explanation, not something that went wrong
  if (!supported) return note("Fingerprint lock is not available here", "This browser cannot use the fingerprint lock. Open the console in Chrome (Android) or Safari (iPhone) on your phone, over https, to turn it on.");
  if (canUse === false) return note("No fingerprint on this device", "This device has no fingerprint or screen lock set up, so it has nothing to lock the app with. Set one up in the phone settings and come back.");
  const error = add.error ?? remove.error ?? enable.error ?? disable.error;
  return (
    <div className="max-w-xl space-y-5">
      <p className="text-sm leading-relaxed text-ink-soft">
        With the lock on, the console asks for your fingerprint every time you open it after being away. The phone checks the fingerprint and signs a one-time request; the server then lets the app in. Without it nothing is shown, even to someone holding your phone.
      </p>
      {error ? <Alert tone="error">{message(error)}</Alert> : null}
      <div>
        <h3 className="mb-2 text-xs font-semibold text-ink-soft">Fingerprints on your account</h3>
        {passkeys.length === 0 ? <p className="text-sm text-ink-faint">None yet.</p> : (
          <ul className="divide-y divide-line rounded-lg border border-line">
            {passkeys.map((p) => (
              <li key={p.id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
                <span><span className="font-medium">{p.label}</span> <span className="text-xs text-ink-faint">added {fmtDateTime(p.created_at)}{p.last_used_at ? `, used ${fmtDateTime(p.last_used_at)}` : ""}</span></span>
                <button type="button" disabled={remove.isPending} onClick={() => remove.mutate(p.id)} className={buttonClass("secondary", true)} aria-label={`Remove ${p.label}`}>Remove</button>
              </li>
            ))}
          </ul>
        )}
        <div className="mt-3 flex flex-wrap items-end gap-2">
          <label className="text-sm">
            <span className="mb-1 block text-xs text-ink-soft">Name for this phone</span>
            <input aria-label="Name for this phone" value={label} maxLength={60} onChange={(e) => setLabel(e.target.value)} className={`${inputClass} w-48`} />
          </label>
          <button type="button" disabled={add.isPending} onClick={() => add.mutate()} className={buttonClass("secondary")}>Add this phone&apos;s fingerprint</button>
        </div>
      </div>
      <div>
        <h3 className="mb-2 text-xs font-semibold text-ink-soft">Lock on this phone</h3>
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-sm">
            <span className="mb-1 block text-xs text-ink-soft">Lock the app</span>
            <select aria-label="Lock the app" value={after} onChange={(e) => setAfter(Number(e.target.value))} className={inputClass}>
              {LOCK_CHOICES.map(([s, text]) => <option key={s} value={s}>{text}</option>)}
            </select>
          </label>
          {device ? (
            <button type="button" disabled={disable.isPending} onClick={() => disable.mutate()} className={buttonClass("secondary")}>Turn off the lock on this phone</button>
          ) : (
            <button type="button" disabled={enable.isPending || passkeys.length === 0} onClick={() => enable.mutate()} className={buttonClass("primary")}>Turn on the lock on this phone</button>
          )}
        </div>
        {passkeys.length === 0 ? <p className="mt-2 text-xs text-ink-faint">Add this phone&apos;s fingerprint first.</p> : null}
        {device ? <p className="mt-2 text-xs text-ink-soft">The lock is on for this phone. A phone left locked stays signed in for up to 30 days; the fingerprint is what protects it, so remove a lost phone&apos;s fingerprint here or sign it out under Sessions.</p> : null}
      </div>
      <div className="rounded-lg bg-slate-50 px-3 py-3 text-sm text-ink-soft">
        <p className="font-medium text-ink">Use it as an app</p>
        <p className="mt-1">On Android, open the browser menu and choose <b>Install app</b>. On iPhone, tap Share and choose <b>Add to Home screen</b>. It then opens full screen and asks for your fingerprint.</p>
        {installEvent ? <button type="button" onClick={() => void installEvent.prompt()} className={`${buttonClass("secondary", true)} mt-2`}>Install the app now</button> : null}
      </div>
    </div>
  );
}
