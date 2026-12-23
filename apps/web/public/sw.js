// Service Worker for The Foyer PWA
const CACHE_NAME = 'foyer-v5';
const STATIC_CACHE = 'foyer-static-v5';

// Files to cache immediately
const STATIC_FILES = [
  '/',
  '/manifest.json'
  // Removed icon files as they're now inline SVG
];

function jsonServiceUnavailable(message) {
  return new Response(
    JSON.stringify({
      detail: message || 'Service temporarily unavailable',
    }),
    {
      status: 503,
      headers: {
        'Content-Type': 'application/json',
      },
    },
  );
}

function textServiceUnavailable(message) {
  return new Response(message || 'Service temporarily unavailable', {
    status: 503,
    headers: {
      'Content-Type': 'text/plain; charset=utf-8',
    },
  });
}

// Install event - cache static files
self.addEventListener('install', (event) => {
  console.log('Service Worker installing...');
  event.waitUntil(
    caches.open(STATIC_CACHE)
      .then((cache) => cache.addAll(STATIC_FILES))
      .catch((error) => {
        console.error('Failed to cache static files:', error);
      })
  );
  self.skipWaiting();
});

self.addEventListener('message', (event) => {
  if (event.data?.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

// Activate event - drop every older cache, including stored API responses
self.addEventListener('activate', (event) => {
  console.log('Service Worker activating...');
  event.waitUntil(
    caches.keys().then((cacheNames) => {
      return Promise.all(
        cacheNames.map((cacheName) => {
          if (cacheName !== STATIC_CACHE) {
            console.log('Deleting old cache:', cacheName);
            return caches.delete(cacheName);
          }
        })
      );
    })
  );
  self.clients.claim();
});

// Fetch event - serve the app shell and static files from cache when offline.
// API responses are never stored: they are per-member and go stale immediately.
self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);

  // Skip caching for non-HTTP/HTTPS requests (chrome-extension, etc.)
  if (url.protocol !== 'http:' && url.protocol !== 'https:') {
    return;
  }

  // API calls always go to the network. A failure is reported as 503, not a cached copy.
  if (url.pathname.startsWith('/api/')) {
    event.respondWith(
      fetch(request).catch(() =>
        jsonServiceUnavailable('Unable to reach API right now. Please try again.'),
      ),
    );
    return;
  }

  // Skip caching for external domains (only cache our own domain)
  if (url.origin !== self.location.origin) {
    return;
  }

  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response.status === 200) {
            const responseClone = response.clone();
            caches.open(STATIC_CACHE).then((cache) => {
              try {
                return cache.put('/', responseClone);
              } catch (error) {
                console.warn('Failed to update cached app shell:', error);
              }
            });
          }

          return response;
        })
        .catch(() =>
          caches.match('/').then(
            (cachedIndex) => cachedIndex || textServiceUnavailable('Offline and no cached app shell available.'),
          ),
        ),
    );
    return;
  }

  // Handle static files
  event.respondWith(
    caches.match(request)
      .then((response) => {
        if (response) {
          return response;
        }

        return fetch(request)
          .then((response) => {
            // Cache static files
            if (response.status === 200 && request.method === 'GET' && response.type === 'basic') {
              const responseClone = response.clone();
              caches.open(STATIC_CACHE)
                .then((cache) => {
                  try {
                    return cache.put(request, responseClone);
                  } catch (error) {
                    console.warn('Failed to cache static file:', error);
                  }
                });
            }
            return response;
          });
      })
      .catch((error) => {
        console.log('Fetch failed:', error);
        return textServiceUnavailable('Network request failed.');
      })
  );
});
