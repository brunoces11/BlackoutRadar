'use strict';
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

function settings(write, value) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('blackout-radar-push', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('settings');
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const transaction = db.transaction('settings', write ? 'readwrite' : 'readonly');
      const store = transaction.objectStore('settings');
      const operation = write ? store.put(value, 'subscription') : store.get('subscription');
      transaction.oncomplete = () => { db.close(); resolve(operation.result); };
      transaction.onerror = () => { db.close(); reject(transaction.error); };
    };
  });
}
self.addEventListener('message', event => {
  if (event.data?.type !== 'RADAR_PUSH_CONFIG' || !event.source?.url ||
      new URL(event.source.url).origin !== self.location.origin) return;
  const value = event.data.value;
  if (value !== null && (!/^[A-Za-z0-9_-]{43}$/.test(value?.token) || !/^[A-Za-z0-9_-]{87}$/.test(value?.public_key))) return;
  event.waitUntil(settings(true, value));
});
self.addEventListener('pushsubscriptionchange', event => {
  event.waitUntil((async () => {
    const config = await settings(false);
    if (!config) return;
    const key = config.public_key;
    const bytes = Uint8Array.from(atob(key.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - key.length % 4) % 4)), c => c.charCodeAt(0));
    const subscription = event.newSubscription || await self.registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes });
    const response = await fetch('/api/push/subscribe', { method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'blackout-radar' },
      body: JSON.stringify({ token: config.token, subscription: subscription.toJSON() }) });
    if (!response.ok) throw new Error('Falha ao renovar inscrição');
  })());
});

self.addEventListener('push', event => {
  let notice = {};
  try { notice = event.data?.json() || {}; } catch (_) { /* Always show a visible notification. */ }
  event.waitUntil(self.registration.showNotification(notice.title || 'Blackout Radar', {
    body: notice.body || 'Há um novo alerta. Abra o Radar para consultar.',
    icon: '/icons/radar-192.png',
    badge: '/icons/radar-192.png',
    tag: `blackout-radar-${notice.notification_id || 'update'}`,
    renotify: false,
    data: { url: notice.url || '/' }
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil((async () => {
    const url = new URL(event.notification.data?.url || '/', self.location.origin);
    if (url.origin !== self.location.origin) return;
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const client of windows) {
      if (new URL(client.url).origin === url.origin) {
        await client.navigate(url.href);
        return client.focus();
      }
    }
    return self.clients.openWindow(url.href);
  })());
});
