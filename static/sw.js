const CACHE_NAME = 'twijncraft-shell-%__RELEASE_UUID__%';
const SCOPE_URL = self.registration.scope;
const OFFLINE_PAGE = new URL('offline.html', SCOPE_URL).pathname;
const ICON_URL = new URL('icon.svg', SCOPE_URL).pathname;
const ICON_192_URL = new URL('icons/icon-192.png', SCOPE_URL).pathname;

self.addEventListener('install', event => {
    event.waitUntil(
        caches.open(CACHE_NAME)
            .then(cache => cache.addAll([
                OFFLINE_PAGE,
                ICON_URL,
                ICON_192_URL
            ]))
            .then(() => self.skipWaiting())
    );
});

self.addEventListener('activate', event => {
    event.waitUntil(
        caches.keys()
            .then(keys => Promise.all(
                keys.filter(key => key.startsWith('twijncraft-shell-') && key !== CACHE_NAME)
                    .map(key => caches.delete(key))
            ))
            .then(() => self.clients.claim())
    );
});

self.addEventListener('fetch', event => {
    if (event.request.method !== 'GET' || event.request.mode !== 'navigate') return;
    const url = new URL(event.request.url);
    if (url.origin !== self.location.origin) return;

    event.respondWith(
        fetch(event.request).catch(async () => {
            const offlinePage = await caches.match(OFFLINE_PAGE);
            if (offlinePage) return offlinePage;
            return new Response('Twijncraft needs a network connection to play.', {
                status: 503,
                headers: { 'Content-Type': 'text/plain; charset=utf-8' }
            });
        })
    );
});
