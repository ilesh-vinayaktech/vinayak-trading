/* Service worker of the console. It exists so the app can be installed and opens with a clear message when the network is down. It deliberately caches almost nothing:
 * the API and every page sit behind the sign-in and show money, so they are never stored. Only the hashed build files and the icons are kept, for speed. */
const STATIC = "console-static-v1";
const OFFLINE = "/offline";

/** What to do with a request: "network" = do not touch it, "static" = cache first (immutable files), "page" = network only, the offline page when the network is down. */
function route(url, method, mode) {
  const u = new URL(url);
  if (method !== "GET" || u.origin !== self.location.origin) return "network";
  if (u.pathname.startsWith("/api/")) return "network";
  if (u.pathname.startsWith("/_next/static/") || u.pathname.startsWith("/icons/")) return "static";
  if (mode === "navigate") return "page";
  return "network";
}

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(STATIC).then((c) => c.addAll([OFFLINE, "/icons/icon-192.png"])).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== STATIC).map((k) => caches.delete(k)))).then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (e) => {
  const what = route(e.request.url, e.request.method, e.request.mode);
  if (what === "static") {
    e.respondWith(
      caches.match(e.request).then((hit) => hit || fetch(e.request).then((res) => {
        if (res.ok) { const copy = res.clone(); caches.open(STATIC).then((c) => c.put(e.request, copy)); }
        return res;
      })),
    );
  } else if (what === "page") {
    e.respondWith(fetch(e.request).catch(() => caches.match(OFFLINE)));
  }
});
