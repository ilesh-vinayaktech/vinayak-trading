import { existsSync, readFileSync } from "node:fs";
import { runInNewContext } from "node:vm";
import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";
import manifest from "@/app/manifest";
import { isPublicPath } from "@/lib/publicPaths";
import { config, middleware } from "@/middleware";

describe("web app manifest", () => {
  const m = manifest();
  it("is an installable standalone app that opens on the overview, in the console's own colours", () => {
    expect(m.name).toBe("Vinayak Trading Research Console");
    expect(m.short_name).toBe("Trading");
    expect(m).toMatchObject({ start_url: "/overview", scope: "/", display: "standalone", theme_color: "#0f172a", background_color: "#0f172a" });
  });
  it("has the icons Android needs to offer the install: 192 and 512, and a maskable one", () => {
    const has = (size: string, purpose: string) => m.icons?.some((i) => i.sizes === size && i.type === "image/png" && (i.purpose ?? "any") === purpose);
    expect(has("192x192", "any")).toBe(true);
    expect(has("512x512", "any")).toBe(true);
    expect(has("512x512", "maskable")).toBe(true);
  });
  it("points only at icon files that exist", () => {
    for (const i of m.icons ?? []) expect(existsSync(`public${i.src}`), i.src).toBe(true);
    expect(existsSync("public/icons/apple-touch-icon.png")).toBe(true);
  });
});

/** Run public/sw.js in a bare context with a fake `self`, and hand back its routing function. */
function loadWorker() {
  const listeners: Record<string, unknown> = {};
  const self = { location: { origin: "https://trading.example" }, addEventListener: (t: string, f: unknown) => (listeners[t] = f), skipWaiting() {}, clients: { claim() {} } };
  const ctx: Record<string, unknown> = { self, URL, caches: {} };
  runInNewContext(readFileSync("public/sw.js", "utf8"), ctx);
  return { route: ctx.route as (url: string, method: string, mode: string) => string, listeners };
}

describe("service worker", () => {
  const { route, listeners } = loadWorker();
  it("never touches the API, other sites, or anything but a GET: data and sign-in always go to the network", () => {
    expect(route("https://trading.example/api/paper/summary", "GET", "cors")).toBe("network");
    expect(route("https://trading.example/api/auth/login", "POST", "cors")).toBe("network");
    expect(route("https://other.example/x.js", "GET", "cors")).toBe("network");
    expect(route("https://trading.example/overview", "POST", "navigate")).toBe("network");
  });
  it("keeps pages out of every cache (they sit behind the sign-in) and only falls back to the offline page when the network is down", () => {
    expect(route("https://trading.example/overview", "GET", "navigate")).toBe("page");
    expect(route("https://trading.example/paper?x=1", "GET", "navigate")).toBe("page");
  });
  it("caches only hashed build files and the icons", () => {
    expect(route("https://trading.example/_next/static/chunks/a1b2.js", "GET", "no-cors")).toBe("static");
    expect(route("https://trading.example/icons/icon-192.png", "GET", "no-cors")).toBe("static");
    expect(route("https://trading.example/manifest.webmanifest", "GET", "cors")).toBe("network");
  });
  it("installs, cleans up old caches and takes over open pages", () => {
    expect(Object.keys(listeners).sort()).toEqual(["activate", "fetch", "install"]);
  });
});

describe("the app files are reachable without signing in (the browser fetches them without the cookie)", () => {
  const req = (path: string) => new NextRequest(`http://localhost:3000${path}`);
  it("the page gate lets the offline page through, and the matcher leaves the manifest, worker and icons alone", () => {
    expect(isPublicPath("/offline")).toBe(true);
    expect(middleware(req("/offline")).headers.get("location")).toBeNull();
    const m = new RegExp(`^${config.matcher[0]}$`);
    for (const p of ["/manifest.webmanifest", "/sw.js", "/icons/icon-192.png", "/icons/apple-touch-icon.png"]) expect(m.test(p), p).toBe(false);
    for (const p of ["/overview", "/paper", "/account/security"]) expect(m.test(p), p).toBe(true); // real pages still need the session
  });
});
