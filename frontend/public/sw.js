/* Service worker de NEXTRADE AI : coque hors ligne et notifications push. Ne met JAMAIS en cache une donnée de marché. */
const VERSION = "__VERSION__";
const FILES = ["__PRECACHE__"];
const CACHE = "nextrade-" + VERSION;

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(FILES)));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((ks) => Promise.all(ks.filter((k) => k.startsWith("nextrade-") && k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("message", (e) => {
  if (e.data === "update") self.skipWaiting();
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api") || url.pathname.endsWith(".html")) return;
  if (e.request.mode === "navigate") {
    // La coque vient du cache : l'app s'ouvre aussitôt, même si le serveur gratuit est en train de se réveiller.
    e.respondWith(caches.match("/").then((r) => r || fetch(e.request)));
    return;
  }
  e.respondWith(caches.match(e.request).then((r) => r || fetch(e.request)));
});

self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data.json(); } catch { /* message illisible : on affiche tout de même l'alerte exigée par iOS */ }
  e.waitUntil(self.registration.showNotification(d.title || "NEXTRADE AI", {
    body: d.body || "", tag: d.tag, icon: "/icons/icon-192.png", badge: "/icons/badge.png", data: { url: d.url || "/" },
  }));
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const target = new URL(e.notification.data?.url || "/", location.origin);
  if (target.origin !== location.origin) return;
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((ws) => {
    const w = ws[0];
    if (!w) return self.clients.openWindow(target.href);
    w.postMessage({ type: "navigate", url: target.pathname });
    return w.focus();
  }));
});
