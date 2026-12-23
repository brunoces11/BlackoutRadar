import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { webcrypto } from 'node:crypto';
import vm from 'node:vm';
import test from 'node:test';

const clientSource = readFileSync(new URL('./web_push.js', import.meta.url), 'utf8');
const workerSource = readFileSync(new URL('./sw.js', import.meta.url), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));

async function browser({ ios = false, standalone = false, permission = 'granted', notification = false } = {}) {
  const elements = new Map();
  for (const id of ['push-toggle', 'push-test', 'push-feedback', 'notification-settings', 'push-controls', 'push-controls-ios']) {
    elements.set(id, { disabled: true, textContent: '', events: {}, children: [], append(child) { this.children.push(child); }, addEventListener(name, fn) { this.events[name] = fn; } });
  }
  const calls = [], store = new Map();
  let sub = null;
  const registration = { pushManager: {
    async getSubscription() { return sub; },
    async subscribe(options) {
      calls.push(['pushManager', options]);
      sub = { async unsubscribe() { sub = null; return true; }, toJSON() { return { endpoint: 'https://fcm.googleapis.com/test', keys: { auth: 'test', p256dh: 'test' } }; } };
      return sub;
    }
  } };
  const context = {
    document: { getElementById: id => elements.get(id) },
    navigator: { userAgent: ios ? 'iPhone' : 'Android', platform: '', maxTouchPoints: 1,
      serviceWorker: { async register() { return registration; }, ready: Promise.resolve(registration) } },
    Notification: { permission: 'default', requestPermission() { calls.push(['permission']); return Promise.resolve(permission); } },
    isSecureContext: true, crypto: webcrypto, Uint8Array, URLSearchParams,
    localStorage: { getItem: k => store.get(k), setItem: (k, v) => store.set(k, v) },
    matchMedia: () => ({ matches: standalone }), location: { search: notification ? '?notification=9' : '' },
    atob: s => Buffer.from(s, 'base64').toString('binary'), btoa: s => Buffer.from(s, 'binary').toString('base64'),
    async fetch(url, options) {
      calls.push([url, options]);
      return { ok: true, json: async () => url === '/api/push/status' ? { enabled: true, public_key: 'AAAA' } : url.startsWith('/api/notifications/feed') ? {items: [{notification_id: 9, title: 'Teste', body: 'Detalhes'}]} : { subscribed: true, queued: true } };
    }
  };
  context.window = { PushManager: function () {}, Notification: context.Notification };
  vm.runInNewContext(clientSource, context);
  await settle(); await settle();
  return { elements, calls, store };
}

test('notification links do not expand settings automatically', async () => {
  const { elements } = await browser({ notification: true });
  assert.notEqual(elements.get('notification-settings').open, true);
  assert.match(elements.get('push-feedback').textContent, /Alerta #9: Teste/);
});

test('iPhone explains Home Screen and requests no permission automatically', async () => {
  const { elements, calls } = await browser({ ios: true });
  assert.deepEqual(elements.get('push-controls-ios').children, [elements.get('push-controls')]);
  assert.match(elements.get('push-feedback').textContent, /Tela de Início/);
  assert.equal(elements.get('push-toggle').disabled, true);
  assert.equal(calls.length, 0);
});

test('installed iPhone uses the same activation and test controls in the iOS column', async () => {
  const { elements, calls } = await browser({ ios: true, standalone: true });
  assert.deepEqual(elements.get('push-controls-ios').children, [elements.get('push-controls')]);
  assert.equal(elements.get('push-toggle').disabled, false);
  await elements.get('push-toggle').events.click();
  await elements.get('push-test').events.click();
  assert.ok(calls.find(c => c[0] === '/api/push/subscribe'));
  assert.ok(calls.find(c => c[0] === '/api/push/test'));
});

test('permission is requested in the click gesture; subscribe, own test and unsubscribe', async () => {
  const { elements, calls } = await browser();
  assert.equal(elements.get('push-controls-ios').children.length, 0);
  assert.equal(elements.get('push-toggle').disabled, false);
  assert.equal(calls.some(c => c[0] === 'permission'), false);
  const action = elements.get('push-toggle').events.click();
  assert.equal(calls.at(-1)[0], 'permission');
  await action;
  const registered = calls.find(c => c[0] === '/api/push/subscribe');
  const body = JSON.parse(registered[1].body);
  assert.match(body.token, /^[A-Za-z0-9_-]{43}$/);
  assert.equal(registered[1].headers['X-Requested-With'], 'blackout-radar');
  assert.equal(elements.get('push-test').disabled, false);
  await elements.get('push-test').events.click();
  assert.equal(JSON.parse(calls.find(c => c[0] === '/api/push/test')[1].body).token, body.token);
  await elements.get('push-toggle').events.click();
  assert.ok(calls.find(c => c[0] === '/api/push/unsubscribe'));
  assert.equal(elements.get('push-test').disabled, true);
});

test('denied permission never creates a server subscription', async () => {
  const { elements, calls } = await browser({ permission: 'denied' });
  await elements.get('push-toggle').events.click();
  assert.match(elements.get('push-feedback').textContent, /Permissão não concedida/);
  assert.equal(calls.some(c => c[0] === '/api/push/subscribe'), false);
});

test('service worker displays push and opens only the application origin', async () => {
  const handlers = new Map(), shown = [], navigated = [];
  const self = { addEventListener: (name, fn) => handlers.set(name, fn),
    location: { origin: 'https://radar.criativai.site' },
    registration: { async showNotification(title, options) { shown.push({ title, options }); } },
    clients: { async matchAll() { return []; }, async openWindow(url) { navigated.push(url); } } };
  vm.runInNewContext(workerSource, { self, URL });
  let completed;
  handlers.get('push')({ data: { json: () => ({ notification_id: 9, title: 'Windows', body: 'Significativa', url: '/?notification=9' }) }, waitUntil(p) { completed = p; } });
  await completed;
  assert.equal(shown[0].options.tag, 'blackout-radar-9');
  assert.equal(shown[0].options.renotify, false);
  handlers.get('notificationclick')({ notification: { close() {}, data: { url: 'https://evil.test/' } }, waitUntil(p) { completed = p; } });
  await completed;
  assert.equal(navigated.length, 0);
  handlers.get('notificationclick')({ notification: { close() {}, data: { url: '/?notification=9' } }, waitUntil(p) { completed = p; } });
  await completed;
  assert.equal(navigated[0], 'https://radar.criativai.site/?notification=9');
});
