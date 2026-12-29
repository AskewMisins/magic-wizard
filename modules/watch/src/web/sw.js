// Only the page itself is kept for when there's no connection, so it opens and shows the last known state. Numbers always come live.
const SHELL = "server-page-2", FILES = ["/", "/app.js", "/control.js", "/extra.js", "/style.css", "/icon.svg", "/app.webmanifest"];
self.addEventListener("install", (e) => { e.waitUntil(caches.open(SHELL).then((c) => c.addAll(FILES))); self.skipWaiting(); });
self.addEventListener("activate", (e) => { e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== SHELL).map((k) => caches.delete(k))))); self.clients.claim(); });
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin || u.pathname.startsWith("/api/") || u.pathname.startsWith("/setup")) return;
  e.respondWith(fetch(e.request).then((r) => { if (r.ok) { const c = r.clone(); caches.open(SHELL).then((s) => s.put(e.request, c)); } return r; }).catch(() => caches.match(e.request).then((r) => r || caches.match("/"))));
});
