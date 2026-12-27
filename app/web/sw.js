/* 恋爱日志 v1.9.0 service worker
 * - caches the app shell so the page still opens without a network
 * - caches the last unlocked /api/state + /api/bootstrap responses for offline viewing
 * - all writes (POST) and media always go straight to the network; when offline the
 *   page keeps daily answers / notes / photos in an IndexedDB outbox and replays them
 */
const VERSION = '1.9.0';
const CACHE = 'olu-shell-v' + VERSION;
const STATE_CACHE = 'olu-state-v' + VERSION;
const SHELL = [
  '/', '/index.html', '/css/app.css', '/js/app.js', '/js/api.js', '/js/data.js', '/js/map.js', '/js/outbox.js',
  '/manifest.webmanifest', '/assets/icon.png', '/assets/icon-192.png', '/assets/icon-512.png',
  '/assets/world.json', '/assets/china.json', '/assets/cities.json',
];

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await Promise.all(SHELL.map(async (u) => {
      try {
        const r = await fetch(u, { cache: 'reload' });
        if (r && r.ok) await cache.put(u, r);
      } catch (e) { /* best effort */ }
    }));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys
      .filter((k) => (k.startsWith('olu-shell-') && k !== CACHE) || (k.startsWith('olu-state-') && k !== STATE_CACHE))
      .map((k) => caches.delete(k)));
    await self.clients.claim();
  })());
});

async function networkFirst(request, cacheKey) {
  const cache = await caches.open(STATE_CACHE);
  try {
    const res = await fetch(request);
    if (res && res.ok) {
      try { await cache.put(cacheKey, res.clone()); } catch (e) { /* ignore quota errors */ }
    }
    return res;
  } catch (e) {
    const cached = await cache.match(cacheKey);
    if (cached) return cached;
    if (cacheKey === '/api/bootstrap') {
      // offline before the lock screen was ever cached: rebuild it from the cached state
      try {
        const stateRes = await cache.match('/api/state');
        if (stateRes) {
          const data = await stateRes.json();
          const s = (data && data.state && data.state.settings) || {};
          return new Response(JSON.stringify({
            ok: true, offline: true, version: (data.state && data.state.version) || VERSION,
            passwordEnabled: s.passwordEnabled !== false, lanBlocked: false,
            recipient: s.recipient || '', sender: s.sender || '', theme: s.theme || 'rose',
            remindersEnabled: s.remindersEnabled !== false,
          }), { status: 200, headers: { 'Content-Type': 'application/json; charset=utf-8' } });
        }
      } catch (e2) { /* fall through to the 503 below */ }
    }
    return new Response(JSON.stringify({
      ok: false, offline: true,
      error: '现在没有网络，而且这台设备还没有缓存过数据，请先联网打开一次',
    }), { status: 503, headers: { 'Content-Type': 'application/json; charset=utf-8' } });
  }
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return; // writes always go to the network
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname === '/api/state' || url.pathname === '/api/bootstrap') {
    event.respondWith(networkFirst(req, url.pathname));
    return;
  }
  if (url.pathname.startsWith('/api/') || url.pathname.startsWith('/media/')) return; // network only
  if (req.mode === 'navigate') {
    event.respondWith((async () => {
      try { return await fetch(req); }
      catch (e) {
        const cache = await caches.open(CACHE);
        return (await cache.match('/index.html')) || (await cache.match('/')) || Response.error();
      }
    })());
    return;
  }
  event.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const cached = await cache.match(url.pathname);
    const fresh = fetch(req).then((res) => {
      if (res && res.ok) cache.put(url.pathname, res.clone()).catch(() => {});
      return res;
    }).catch(() => null);
    if (cached) {
      event.waitUntil(fresh.then(() => undefined).catch(() => undefined));
      return cached;
    }
    const res = await fresh;
    return res || Response.error();
  })());
});
