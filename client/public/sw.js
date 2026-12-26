// Shows a wicket notification when the server pushes one, and opens the match when it is tapped.
// It does nothing else: no caching, no offline behaviour.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));

self.addEventListener('push', (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch { data = { body: event.data && event.data.text() }; }
  const title = data.title || 'Krikbuzz Live';
  event.waitUntil(self.registration.showNotification(title, {
    body: data.body || '',
    tag: `wicket-${data.matchId || ''}-${data.seq || ''}`,   // the same wicket never shows twice
    data: { url: data.url || '/' },
    requireInteraction: false,
  }));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || '/';
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const client of open) {
      if (new URL(client.url).origin === self.location.origin && 'focus' in client) return client.focus();
    }
    return self.clients.openWindow(url);
  })());
});
