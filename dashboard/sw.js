// FlockGuard service worker: makes the dashboard installable as an app, and shows a clear
// Arabic page when the phone has no connection.  It never caches live data or the app's own
// files (readings, approvals and the code must always be fresh), so it can't show stale states.
const CACHE = "fg-offline-v2";
const OFFLINE = "offline.html";

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll([OFFLINE])).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (e) => {
  if (e.request.mode !== "navigate") return;          // API, scripts, styles: straight to the network
  e.respondWith(fetch(e.request).catch(() => caches.match(OFFLINE)));
});
