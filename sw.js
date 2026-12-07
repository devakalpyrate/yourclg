const CACHE_NAME = "btechx-lite-v25";
const PRECACHE_URLS = [
  "/styles.css?v=25.0",
  "/assets/js/nav.js?v=25.0",
  "/images/dlm.png",
  "/logo.png?v=8",
];

const PROTECTED_PATHS = [
  "/paper.html",
  "/articles.html",
  "/settings.html",
  "/video-viewer.html",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) => cache.addAll(PRECACHE_URLS).catch(() => {}))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  const p = url.pathname.toLowerCase();
  if (
    p.startsWith("/api/") ||
    p === "/version.json" ||
    PROTECTED_PATHS.includes(p)
  ) {
    return;
  }

  // Static assets (CSS, JS, images, fonts): Stale-While-Revalidate
  if (
    p.endsWith(".css") ||
    p.endsWith(".js") ||
    p.endsWith(".png") ||
    p.endsWith(".jpg") ||
    p.endsWith(".webp") ||
    p.endsWith(".svg") ||
    p.endsWith(".ico")
  ) {
    event.respondWith(
      caches.open(CACHE_NAME).then((cache) =>
        cache.match(req).then((cached) => {
          const networkFetch = fetch(req)
            .then((res) => {
              if (res && res.status === 200) {
                cache.put(req, res.clone());
              }
              return res;
            })
            .catch(() => cached);
          return cached || networkFetch;
        }),
      ),
    );
    return;
  }

  // Public HTML & study Data: Network-first with fast cache fallback for slow/offline networks
  if (p === "/" || p.endsWith(".html") || p.startsWith("/data/")) {
    event.respondWith(
      caches.open(CACHE_NAME).then((cache) =>
        fetch(req)
          .then((res) => {
            if (res && res.status === 200) {
              cache.put(req, res.clone());
            }
            return res;
          })
          .catch(() => cache.match(req)),
      ),
    );
  }
});
