/* Xeer AI — service worker (PWA).
   Shell en cache pour le hors-ligne ; l'API reste toujours réseau. */
const CACHE_NAME = "xeer-ai-v10";  // v10 : accessibilité (phase 17) ; v9 : nouveau logo
const SHELL = [
  "/",
  "/index.html",
  "/app.html",
  "/assets/xeer.css",
  "/assets/api.js",
  "/assets/theme.css",
  "/assets/render.js",
  "/assets/icon.svg",
  "/assets/favicon.svg",
  "/assets/brand/logo-couleur-fond-sombre.svg",
  "/assets/brand/logo-couleur-fond-blanc.svg",
  "/assets/brand/symbole-couleur-fond-sombre.svg",
  "/assets/brand/symbole-couleur-fond-blanc.svg",
  "/manifest.webmanifest",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    ).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.pathname.startsWith("/api/")) return;

  event.respondWith(
    fetch(event.request)
      .then((resp) => {
        const copy = resp.clone();
        caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
        return resp;
      })
      .catch(() => caches.match(event.request).then((cached) => cached || caches.match("/index.html")))
  );
});
