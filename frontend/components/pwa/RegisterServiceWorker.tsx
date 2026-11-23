"use client";

import { useEffect } from "react";

/** Registers the service worker that makes the console installable. Production only: in development a worker would serve stale files. A failure is harmless (the site works without it). */
export function RegisterServiceWorker() {
  useEffect(() => {
    if (process.env.NODE_ENV !== "production" || !("serviceWorker" in navigator)) return;
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => undefined);
  }, []);
  return null;
}
