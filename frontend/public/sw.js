/* DermAssist service worker.
 *
 * Why it exists: without a service worker with a fetch handler, Chrome
 * on Android treats "Add to Home screen" as a plain shortcut that opens
 * in a browser tab (URL bar visible) instead of installing the app
 * full-screen. This worker is deliberately conservative so it can never
 * serve a stale app or touch medical data:
 *
 * - Only same-origin GET requests are handled. The backend API is a
 *   different origin, so scans, summaries, PDFs and clinic calls are
 *   never intercepted or cached. Photos and results are never stored.
 * - Navigations are network-first: online visitors always get the
 *   freshest HTML; the cached shell is only an offline fallback.
 * - /assets/ files are content-hashed by Vite, so cache-first is safe.
 * - Icons/manifest/favicon are stale-while-revalidate.
 * - A new worker activates immediately (skipWaiting + clients.claim)
 *   and deletes old caches, so deploys are not stuck behind it.
 */
const CACHE = "dermassist-shell-v1";

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)));
      if (self.registration.navigationPreload) {
        await self.registration.navigationPreload.enable();
      }
      await self.clients.claim();
    })()
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (request.mode === "navigate") {
    event.respondWith(
      (async () => {
        try {
          const preload = await event.preloadResponse;
          const response = preload || (await fetch(request));
          const cache = await caches.open(CACHE);
          cache.put("/index.html", response.clone());
          return response;
        } catch {
          const cache = await caches.open(CACHE);
          const shell = await cache.match("/index.html");
          return shell || Response.error();
        }
      })()
    );
    return;
  }

  if (url.pathname.startsWith("/assets/")) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(CACHE);
        const hit = await cache.match(request);
        if (hit) return hit;
        const response = await fetch(request);
        if (response.ok) cache.put(request, response.clone());
        return response;
      })()
    );
    return;
  }

  if (
    url.pathname.startsWith("/icons/") ||
    url.pathname === "/manifest.webmanifest" ||
    url.pathname === "/favicon.svg"
  ) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(CACHE);
        const hit = await cache.match(request);
        const refresh = fetch(request)
          .then((response) => {
            if (response.ok) cache.put(request, response.clone());
            return response;
          })
          .catch(() => hit);
        return hit || refresh;
      })()
    );
  }
});
