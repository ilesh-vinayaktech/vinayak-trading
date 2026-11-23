"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { LockScreen } from "@/components/security/LockScreen";
import { LOCKED_EVENT, api, lockOnLeave } from "@/lib/api/client";
import { readDeviceLock } from "@/lib/appLock";
import type { User } from "@/lib/schemas";

const SOON = 120; // the "as soon as I leave" choice: the screen locks whenever the app comes back after being hidden

/**
 * Wraps the whole app. It shows the lock screen instead of the app when the server says the session is locked (the signed-in user came back with `locked`, or any request got 423) and when this device
 * has the lock on and the app comes back after the chosen time away. Locking also clears what the page holds in memory. The server is the real lock; this is what the person sees.
 */
export function AppLockGate({ user, onSignOut, children, autoUnlock = true }: { user: User; onSignOut: () => void; children: ReactNode; autoUnlock?: boolean }) {
  const qc = useQueryClient();
  const [local, setLocal] = useState(false);
  const locked = user.locked || local;
  const clearData = useCallback(() => qc.removeQueries({ predicate: (q) => q.queryKey[0] !== "me" }), [qc]); // nothing private stays in memory behind the lock
  const lockNow = useCallback(() => {
    setLocal(true);
    clearData();
    void api.lockNow().catch(() => undefined); // tell the server too, so another open tab is locked as well
  }, [clearData]);
  useEffect(() => {
    const on = () => {
      setLocal(true);
      clearData();
    };
    window.addEventListener(LOCKED_EVENT, on);
    return () => window.removeEventListener(LOCKED_EVENT, on);
  }, [clearData]);
  useEffect(() => {
    const device = readDeviceLock();
    if (!device || locked) return;
    let hiddenAt: number | null = null;
    const onChange = () => {
      if (document.visibilityState === "hidden") {
        hiddenAt = Date.now();
        if (device.afterS <= SOON) lockOnLeave();
      } else if (hiddenAt !== null) {
        const away = Date.now() - hiddenAt;
        hiddenAt = null;
        if (device.afterS <= SOON) {
          setLocal(true);
          clearData();
        } else if (away >= device.afterS * 1000) lockNow();
      }
    };
    document.addEventListener("visibilitychange", onChange);
    return () => document.removeEventListener("visibilitychange", onChange);
  }, [locked, lockNow, clearData]);
  const unlocked = useCallback(async () => {
    qc.setQueryData(["me"], (await api.me()).user); // the full person, not the locked stub
    setLocal(false);
    void qc.invalidateQueries();
  }, [qc]);
  if (locked) return <LockScreen name={user.name} onUnlocked={unlocked} onSignOut={onSignOut} auto={autoUnlock} />;
  return <>{children}</>;
}
