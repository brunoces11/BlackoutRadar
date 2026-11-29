const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, 'dashboard.html'), 'utf8');
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)]
  .find(match => match[1].includes('const SERVICE_PING_INTERVAL'))[1];
const settle = () => new Promise(resolve => setImmediate(resolve));

function harness(fetch, protocol = 'http:') {
  const mark = {dataset: {serviceState: 'checking'}};
  const label = {textContent: ''};
  const timeouts = new Map();
  const intervals = [];
  let nextId = 0;
  vm.runInNewContext(script, {
    document: {querySelector: () => mark, getElementById: () => label},
    location: {protocol}, AbortController, fetch,
    setTimeout(callback, delay) { const id = ++nextId; timeouts.set(id, {callback, delay}); return id; },
    clearTimeout(id) { timeouts.delete(id); },
    setInterval(callback, delay) { intervals.push({callback, delay}); }
  });
  return {mark, label, timeouts, intervals};
}

test('the tapered green orbit rotates around the fixed yellow lightning only when online', () => {
  assert.match(html, /<path class="brand-orbit" d="M[^"]+Z" fill="#41d8cc"\/>/);
  assert.match(html, /<path d="M18\.5 2\.5[^"\n]+" fill="#ffdb45"\/>/);
  assert.match(html, /\.brand-orbit\s*\{[^}]*transform-origin: 50% 50%[^}]*animation-play-state: paused/);
  assert.match(html, /\.brand-mark\[data-service-state="online"\] \.brand-orbit\s*\{\s*animation-play-state: running/);
  assert.match(html, /@keyframes brand-service-spin\s*\{\s*to\s*\{\s*transform: rotate\(1turn\)/);
});

test('checks the real API immediately and every 30 seconds; only 200 starts the orbit', async () => {
  let status = 200, calls = 0;
  const app = harness(async (url, options) => {
    assert.equal(url, '/api/status');
    assert.equal(options.cache, 'no-store');
    assert.ok(options.signal);
    calls++;
    return {status};
  });
  assert.equal(app.mark.dataset.serviceState, 'checking');
  assert.equal(calls, 1);
  assert.equal(app.intervals.length, 1);
  assert.equal(app.intervals[0].delay, 30000);
  await settle();
  assert.equal(app.mark.dataset.serviceState, 'online');
  assert.match(app.label.textContent, /HTTP 200/);
  for (const error of [503, 500, 404, 204]) {
    status = error;
    await app.intervals[0].callback();
    assert.equal(app.mark.dataset.serviceState, 'offline');
    assert.match(app.label.textContent, new RegExp(`HTTP ${error}`));
  }
  status = 200;
  await app.intervals[0].callback();
  assert.equal(app.mark.dataset.serviceState, 'online');
  assert.equal(app.timeouts.size, 0);
  assert.equal(calls, 6);
});

test('network errors and an eight-second timeout pause the animation without overlapping pings', async () => {
  let calls = 0;
  const app = harness((_, {signal}) => {
    calls++;
    if (calls === 1) return Promise.resolve({status: 200});
    if (calls === 2) return Promise.reject(new TypeError('Network error'));
    return new Promise((_, reject) => signal.addEventListener('abort', () => reject(new Error('Abort'))));
  });
  await settle();
  assert.equal(app.mark.dataset.serviceState, 'online');
  await app.intervals[0].callback();
  assert.equal(app.mark.dataset.serviceState, 'offline');
  assert.match(app.label.textContent, /sem conexão/);
  const pending = app.intervals[0].callback();
  await app.intervals[0].callback();
  assert.equal(calls, 3);
  const [timeout] = app.timeouts.values();
  assert.equal(timeout.delay, 8000);
  timeout.callback();
  await pending;
  assert.equal(app.mark.dataset.serviceState, 'offline');
  assert.match(app.label.textContent, /tempo de resposta excedido/);
  assert.equal(app.timeouts.size, 0);
});

test('opening an HTML file directly does not incorrectly report the server as online', () => {
  const app = harness(() => assert.fail('Should not fetch from a file URL'), 'file:');
  assert.equal(app.mark.dataset.serviceState, 'offline');
  assert.equal(app.intervals.length, 0);
});
