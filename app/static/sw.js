// yeet service worker — caches the app shell only, so the page opens on a bad
// or missing connection. It never touches uploads, downloads, previews or the
// API: those must always hit the server (Range, streaming, auth, counting).
const CACHE = 'yeet-shell-v1';
const SHELL = [
  '/',
  '/static/css/style.css',
  '/static/js/app.js',
  '/static/icons/icon-192.png',
  '/manifest.webmanifest',
];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Home page: always try the network (fresh limits and state); the cached
  // copy is only a fallback for when there is no connection.
  if (req.mode === 'navigate' && url.pathname === '/') {
    e.respondWith(
      fetch(req)
        .then(res => {
          if (res.ok) caches.open(CACHE).then(c => c.put('/', res.clone()));
          return res;
        })
        .catch(() => caches.match('/')),
    );
    return;
  }

  // Static assets: answer from cache at once, refresh it in the background.
  if (url.pathname.startsWith('/static/') || url.pathname === '/manifest.webmanifest') {
    e.respondWith(
      caches.open(CACHE).then(async c => {
        const hit = await c.match(req);
        const fresh = fetch(req)
          .then(res => { if (res.ok) c.put(req, res.clone()); return res; })
          .catch(() => hit);
        return hit || fresh;
      }),
    );
  }
  // Everything else (/f/, /raw/, /b/, /c/, /api/…) goes straight to the network.
});
