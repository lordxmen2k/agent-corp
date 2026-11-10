/*
 * LumiGreet service worker.
 *
 * Scope of this file, and nothing wider: cache the STATIC SHELL only.
 *
 * Rules:
 *  - Only GET requests for same-origin static assets are ever considered.
 *  - API traffic (/api/*) is never cached, never read from cache, never
 *    written to cache. Post bodies, prompts and membership data never touch
 *    the Cache Storage API.
 *  - The shell is versioned. On activation, older shell caches are deleted.
 */

const SHELL_CACHE = 'lumigreet-shell-v1';

const SHELL_ASSETS = [
  '/',
  '/index.html',
  '/manifest.webmanifest',
  '/icons/icon.svg',
  '/icons/icon-maskable.svg',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      await Promise.all(
        SHELL_ASSETS.map(async (url) => {
          try {
            await cache.add(new Request(url, { cache: 'reload' }));
          } catch {
            /* A missing shell asset must not block installation. */
          }
        })
      );
      await self.skipWaiting();
    })()
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(
        names
          .filter((name) => name.startsWith('lumigreet-shell-') && name !== SHELL_CACHE)
          .map((name) => caches.delete(name))
      );
      await self.clients.claim();
    })()
  );
});

function isStaticShellRequest(request) {
  if (request.method !== 'GET') return false;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return false;
  // Never touch the API, never touch anything dynamic.
  if (url.pathname.startsWith('/api/')) return false;
  if (request.headers.get('accept')?.includes('application/json')) return false;
  if (url.pathname.startsWith('/assets/')) return true;
  if (SHELL_ASSETS.includes(url.pathname)) return true;
  return false;
}

self.addEventListener('fetch', (event) => {
  const { request } = event;

  // API calls: straight to the network. No cache read, no cache write.
  const url = new URL(request.url);
  if (url.origin === self.location.origin && url.pathname.startsWith('/api/')) {
    return;
  }

  // Navigations: network first, fall back to the cached shell when offline.
  if (request.mode === 'navigate') {
    event.respondWith(
      (async () => {
        try {
          const fresh = await fetch(request);
          const cache = await caches.open(SHELL_CACHE);
          cache.put('/index.html', fresh.clone()).catch(() => undefined);
          return fresh;
        } catch {
          const cached = await caches.match('/index.html');
          if (cached) return cached;
          return new Response(
            '<!doctype html><meta charset="utf-8"><title>LumiGreet</title>' +
              '<p>LumiGreet is offline right now. Your circle is still there; try again in a moment.</p>',
            { status: 503, headers: { 'content-type': 'text/html; charset=utf-8' } }
          );
        }
      })()
    );
    return;
  }

  if (!isStaticShellRequest(request)) return;

  event.respondWith(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      const cached = await cache.match(request);
      const network = fetch(request)
        .then((response) => {
          if (response && response.status === 200 && response.type === 'basic') {
            cache.put(request, response.clone()).catch(() => undefined);
          }
          return response;
        })
        .catch(() => undefined);
      if (cached) {
        network.catch(() => undefined);
        return cached;
      }
      const fresh = await network;
      if (fresh) return fresh;
      return new Response('', { status: 504, statusText: 'Gateway Timeout' });
    })()
  );
});

self.addEventListener('push', (event) => {
  // Payloads carry a type only. No post text, no names, no content.
  let type = 'prompt';
  try {
    const data = event.data ? event.data.json() : null;
    if (data && typeof data.type === 'string') type = data.type;
  } catch {
    type = 'prompt';
  }
  event.waitUntil(
    self.registration.showNotification('LumiGreet', {
      body: 'Something is waiting in your circle.',
      icon: '/icons/icon.svg',
      badge: '/icons/icon.svg',
      tag: type,
      renotify: false,
      data: { path: '/home' },
    })
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const path = (event.notification.data && event.notification.data.path) || '/home';
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        if ('focus' in client) {
          client.navigate(path);
          return client.focus();
        }
      }
      return self.clients.openWindow(path);
    })
  );
});
