// Tiene l'app pronta anche senza rete e mostra le notifiche dove il sistema non lo fa da solo.
// La versione la scrive scripts/publish_app.sh: se cambia un file, cambia lei, e i telefoni scaricano l'app nuova.
const V = 'desk-74adc8e44a17';
const FILES = ['./', 'app.css', 'app.js', 'manifest.webmanifest', 'manifest-altri.webmanifest', 'icons/180.png', 'icons/192.png'];

self.addEventListener('install', e => e.waitUntil(caches.open(V).then(c => c.addAll(FILES.map(f => new Request(f, { cache: 'reload' })))).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith('desk-') && k !== V).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.origin !== location.origin || !u.href.startsWith(self.registration.scope)) return;      // i dati passano sempre dalla rete
  e.respondWith(caches.open(V).then(c => c.match(e.request.mode === 'navigate' ? './' : e.request, { ignoreSearch: true })).then(r => r || fetch(e.request)));
});

// iOS 18.4 e successivi leggono questo messaggio da soli e qui non passa niente. Serve agli altri.
self.addEventListener('push', e => {
  let m = {};
  try { m = e.data.json(); } catch { /* messaggio vuoto: si mostra comunque qualcosa, il sistema lo pretende */ }
  const n = m.notification || {}, badge = +(m.app_badge || 0);
  e.waitUntil(Promise.all([
    self.registration.showNotification(n.title || 'Trading desk', { body: n.body, lang: n.lang, silent: !!n.silent, icon: 'icons/192.png', data: { url: n.navigate } }),
    badge ? self.navigator.setAppBadge?.(badge)?.catch(() => 0) : 0]));
});
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = new URL(e.notification.data?.url || './', self.registration.scope), here = url.href.startsWith(self.registration.scope) ? url : new URL(self.registration.scope);
  e.waitUntil(self.clients.matchAll({ type: 'window' }).then(async w => {
    const c = w.find(x => x.url.startsWith(self.registration.scope));
    if (!c) return self.clients.openWindow(here.href);
    await c.focus().catch(() => 0); c.postMessage({ go: here.hash.slice(1) });
  }));
});
