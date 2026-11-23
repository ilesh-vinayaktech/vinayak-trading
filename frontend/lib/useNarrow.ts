"use client";

import { useEffect, useState } from "react";

/** True on a phone-sized screen (under Tailwind's md breakpoint). False where nothing can be asked (the server render, an old browser): the full table is the safe default. */
export function useNarrow(): boolean {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const q = window.matchMedia("(max-width: 767px)");
    const on = () => setNarrow(q.matches);
    on();
    q.addEventListener("change", on);
    return () => q.removeEventListener("change", on);
  }, []);
  return narrow;
}
