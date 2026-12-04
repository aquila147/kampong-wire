/// <reference lib="webworker" />
declare const self: ServiceWorkerGlobalScope;

const CACHE_NAME = 'kampong-wire-v1';
const PROGRAMME_CACHE = 'programme-cache-v1';

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return cache.addAll([
        '/',
        '/index.html',
        '/manifest.json',
      ]);
    })
  );
});

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);

  // Audio files: cache-first
  if (url.pathname.endsWith('.m4a') || url.pathname.endsWith('.aac')) {
    event.respondWith(
      caches.match(event.request).then((cached) => {
        return cached || fetch(event.request).then((response) => {
          return caches.open(PROGRAMME_CACHE).then((cache) => {
            cache.put(event.request, response.clone());
            return response;
          });
        });
      })
    );
    return;
  }

  // API calls: network-first (fall back to cache for GET only)
  if (url.pathname.startsWith('/api/')) {
    if (event.request.method === 'GET') {
      event.respondWith(
        fetch(event.request).catch(() => {
          return caches.match(event.request).then((c) => c ?? Response.error());
        })
      );
    }
    return;
  }

  // Everything else: network-first
  event.respondWith(
    fetch(event.request).catch(() => {
      return caches.match(event.request).then((c) => c ?? Response.error());
    })
  );
});

export {};
