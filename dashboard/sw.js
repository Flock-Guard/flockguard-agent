// FlockGuard service worker: makes the dashboard installable as an app and lets it open on a
// weak network (the final is judged in a hall with weak Wi-Fi).
//
// - The app's own files (pages, js/, css/, vendor/, icons/, fonts/, the manifest) are kept in a
//   cache. They are always asked from the network first; only when the network does not answer
//   within 4 s, or fails, the kept copy is used. So a new deploy is picked up on the next load
//   that has a connection.
// - Opening a page: the network first, then the kept index.html, then offline.html.
// - Gateway data (readings, approvals, /api/…) is NEVER cached here: js/api.js keeps its own
//   last copy and says how old it is, so the page can't show an old state as if it were live.
const CACHE = "fg-shell-v62";
const NET_WAIT_MS = 4000;
const SHELL = [
  "./", "index.html", "login.html", "signup.html", "offline.html", "how.html", "manifest.webmanifest",
  "css/style.css", "css/portal.css",
  "js/app.js", "js/api.js", "js/bidi.js", "js/bits.js", "js/format.js", "js/labels.js", "js/perm.js",
  "js/portal.js", "js/initials.js", "js/tour.js", "js/pwa.js", "js/ui.js", "js/login.js", "js/signup.js", "js/status.js", "js/advice.js",
  "js/pages/overview.js", "js/pages/approvals.js", "js/pages/tasks.js", "js/pages/flock.js",
  "js/pages/report.js", "js/pages/impact.js", "js/pages/log.js", "js/pages/house.js", "js/pages/extras.js", "js/pages/charts.js", "js/pages/timeline.js",
  "js/pages/farms.js", "js/pages/team.js", "js/pages/admin.js", "js/pages/account.js", "js/pages/settings.js", "js/pages/night.js", "js/pages/how.js",
  "vendor/chart.umd.min.js",
  "fonts/IBMPlexSansArabic-Regular.woff2", "fonts/IBMPlexSansArabic-Medium.woff2",
  "fonts/IBMPlexSansArabic-SemiBold.woff2", "fonts/IBMPlexSansArabic-Bold.woff2",
  "icons/icon.svg", "icons/icon-192.png", "icons/icon-512.png", "icons/icon-maskable-512.png", "icons/apple-touch-icon.png",
];
const STATIC = /^\/(index\.html|login\.html|signup\.html|offline\.html|how\.html|manifest\.webmanifest|js\/|css\/|vendor\/|icons\/|fonts\/)/;

self.addEventListener("install", (e) => {
  // all of the new version or none of it: a half-kept shell (weak Wi-Fi during a deploy) would mix old
  // and new modules and blank the app. If a file fails, the install fails and the old version stays.
  e.waitUntil(caches.open(CACHE)
    .then((c) => c.addAll(SHELL.map((u) => new Request(u, { cache: "reload" }))))
    .then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

/** The network, but give up after NET_WAIT_MS; a good answer refreshes the kept copy. */
function fromNetwork(request, key) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("slow")), NET_WAIT_MS);
    fetch(request, { cache: "no-store" }).then((res) => {
      clearTimeout(timer);
      if (res.ok && res.type === "basic") {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(key || request, copy)).catch(() => null);
      }
      resolve(res);
    }, (err) => { clearTimeout(timer); reject(err); });
  });
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  if (req.mode === "navigate") {
    // only the app's pages; anything else (the gateway's /docs) goes straight to the network
    if (!(url.pathname === "/" || /^\/(index|login|signup)\.html$/.test(url.pathname))) return;
    const page = url.pathname.endsWith("login.html") ? "login.html" : url.pathname.endsWith("signup.html") ? "signup.html" : "index.html";
    e.respondWith(fromNetwork(req, page)
      .catch(() => caches.match(page, { ignoreSearch: true }))
      .then((res) => res || caches.match("offline.html")));
    return;
  }
  if (!STATIC.test(url.pathname)) return;     // the API, /farms, /api/…: never from here
  e.respondWith(fromNetwork(req).catch(() => caches.match(req, { ignoreSearch: true })
    .then((res) => res || Response.error())));
});
