/** What this DEVICE has chosen: whether the app locks itself, and after how long away. It is only a preference (the server enforces the lock), so it is kept in the browser's own storage and nothing secret is in it. */
import { LOCK_CHOICES } from "@/lib/schemas";

export type DeviceLock = { enabled: boolean; afterS: number };
const KEY = "appLock.v1";
const offered = (n: unknown): n is number => LOCK_CHOICES.some(([s]) => s === n);

export function readDeviceLock(): DeviceLock | null {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) ?? "null") as Partial<DeviceLock> | null;
    return v && v.enabled === true && offered(v.afterS) ? { enabled: true, afterS: v.afterS } : null;
  } catch {
    return null; // no storage, or junk in it: no lock setting
  }
}

export function writeDeviceLock(v: DeviceLock): void {
  try {
    localStorage.setItem(KEY, JSON.stringify(v));
  } catch {
    /* a browser that refuses storage just never remembers it */
  }
}

export function clearDeviceLock(): void {
  try {
    localStorage.removeItem(KEY);
  } catch {
    /* nothing to forget */
  }
}
