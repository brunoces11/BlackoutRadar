const test = require('node:test');
const assert = require('node:assert/strict');
const {init, renderEvent, renderOS, safeLink} = require('./event_details.js');

class Element {
  constructor(tag) {
    this.tag = tag; this.children = []; this.dataset = {}; this.listeners = {};
    this.open = false; this.hidden = false; this.textContent = '';
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  addEventListener(name, listener) { this.listeners[name] = listener; }
  emit(name) { this.listeners[name]?.(); }
  showModal() { this.open = true; }
  close() { this.open = false; this.emit('close'); }
}
const text = item => [item.textContent, ...item.children.map(text)].join(' ');
function documentFor(t, ids = {}) {
  const original = global.document;
  global.document = {createElement: tag => new Element(tag), getElementById: id => {
    assert.ok(ids[id], 'Unexpected element: ' + id); return ids[id];
  }};
  t.after(() => { if (original === undefined) delete global.document; else global.document = original; });
}
const event = (key, extra = {}) => ({key, source: 'outages', event_id: key, pending: 1,
  start_at: '2026-11-28T10:00:00Z', raw: {description: 'Description ' + key, eventType: 'OUTAGE'}, ...extra});

test('source links accept HTTP/HTTPS and reject executable, relative or credential URLs', () => {
  assert.equal(safeLink('https://radar.cloudflare.com/'), 'https://radar.cloudflare.com/');
  assert.equal(safeLink('http://example.com/source'), 'http://example.com/source');
  for (const value of [null, 'javascript:alert(1)', 'data:text/html,test', '/relative', 'https://user:secret@example.com']) {
    assert.equal(safeLink(value), null);
  }
});

test('event details show source content as text, distinguish source status and local acknowledgment', t => {
  documentFor(t);
  const item = event('a', {source: 'anomalies', source_status: 'VERIFIED',
    raw: {type: 'AS', asnDetails: {asn: '123', name: 'Network'}, outageId: 'outage-2',
      visibleInDataSources: ['HTTP', 'NET'], description: '<img src=x onerror=alert(1)>', linkedUrl: 'javascript:alert(1)'}});
  const entry = renderEvent(item, value => value || '—');
  const content = text(entry);
  assert.ok(content.includes('Anomalia · AS123 Network'));
  assert.ok(content.includes('VERIFIED') && content.includes('Pendente'));
  assert.ok(content.includes('outage-2') && content.includes('HTTP, NET'));
  assert.ok(content.includes('<img src=x onerror=alert(1)>'));
  assert.ok(content.includes('Sem encerramento informado'));
  assert.ok(!entry.children.some(child => child.tag === 'a'));
  assert.equal(entry.dataset.key, 'a');
  const linked = renderEvent(event('b', {pending: 0, acknowledged_at: 'acknowledged',
    raw: {description: 'Source', linkedUrl: 'https://example.com/source'}}), value => value || '—');
  const link = linked.children.find(child => child.tag === 'a');
  assert.equal(link.href, 'https://example.com/source');
  assert.equal(link.rel, 'noopener noreferrer');
  assert.ok(text(linked).includes('acknowledged'));
  const legacy = renderEvent(event('c', {raw: null, is_simulation: 1}), value => value || '—');
  assert.ok(text(legacy).includes('TESTE') && text(legacy).includes('não foram armazenados'));
});

test('OS details show each trigger sample, control baseline, escalation and episode end', t => {
  documentFor(t);
  const entry = renderOS({key: 'os:1', os: 'IOS', episode_id: 1, highest_level: 2,
    pending: 2, started_at: 'start', detected_at: 'detected', ended_at: 'ended', notices: [
      {notification_id: 1, level: 1, created_at: 'notice-1', acknowledged_at: null,
        sample: {hour: 'hour-1', current: .88, baseline: 1, drop_pct: 12, controls: [{hour: 'control-1', value: 1}]}},
      {notification_id: 2, level: 2, created_at: 'notice-2', acknowledged_at: 'ack',
        sample: {hour: 'hour-2', current: .81, baseline: 1, drop_pct: 19, controls: []}},
      {notification_id: 3, level: 2, created_at: 'notice-3', sample: null}
    ]}, value => value || '—');
  const content = text(entry);
  for (const value of ['iOS', 'Intermediário', 'Altíssimo', '12%', '19%', '88 / 100', '81 / 100',
    'control-1', 'quatro semanas anteriores', 'ended', 'ack', 'Não armazenada para este alerta']) assert.ok(content.includes(value), value);
});

test('both controls load the correct history, paginate, refresh, and expose load errors', async t => {
  const ids = {};
  for (const kind of ['outage', 'os']) {
    for (const suffix of ['details', 'dialog', 'pending-items', 'details-note', 'details-more', 'details-refresh']) {
      ids[kind + '-' + suffix] = new Element(suffix);
    }
  }
  documentFor(t, ids);
  const requests = [];
  let fail = false, delay = null;
  t.mock.method(global, 'fetch', async url => {
    requests.push(url);
    if (fail) return {ok: false, status: 503};
    if (delay) await delay;
    const params = new URL(url, 'http://localhost').searchParams;
    const kind = params.get('kind'), offset = Number(params.get('offset'));
    return {ok: true, json: async () => kind === 'os' ? {kind, total: 1, next_offset: null,
      items: [{key: 'os:1', os: 'IOS', episode_id: 1, highest_level: 1, notices: []}]} :
      {kind, total: 2, next_offset: offset === 0 ? 1 : null, items: [event(offset ? 'b' : 'a')]}};
  });
  const loaded = () => new Promise(resolve => setImmediate(resolve));
  init(() => 'UTC');
  assert.equal(requests.length, 0); // Closed controls do not fetch or acknowledge events.
  ids['outage-details'].open = true; ids['outage-details'].emit('toggle'); await loaded();
  assert.equal(ids['outage-dialog'].open, true);
  assert.deepEqual(requests, ['/api/events?kind=outage&offset=0']);
  const list = ids['outage-pending-items'];
  assert.equal(list.children.length, 1);
  assert.equal(list.children[0].open, true);
  assert.equal(ids['outage-details-more'].hidden, false);
  ids['outage-details-more'].emit('click'); await loaded();
  assert.equal(list.children.length, 2);
  assert.equal(ids['outage-details-more'].hidden, true);
  assert.ok(ids['outage-details-note'].textContent.includes('2 de 2'));

  fail = true; ids['outage-details-refresh'].emit('click'); await loaded();
  assert.equal(list.children.length, 2);
  assert.ok(ids['outage-details-note'].textContent.includes('HTTP 503'));
  assert.ok(ids['outage-details-note'].textContent.includes('consulta anterior'));
  assert.equal(ids['outage-details-refresh'].disabled, false);
  fail = false;
  ids['outage-dialog'].close();
  assert.equal(ids['outage-details'].open, false);
  ids['os-details'].open = true; ids['os-details'].emit('toggle'); await loaded();
  assert.equal(ids['os-dialog'].open, true);
  assert.ok(requests.at(-1).includes('kind=os'));
  assert.ok(text(ids['os-pending-items']).includes('iOS'));

  // A slower previous request must not overwrite the latest successful refresh.
  let release;
  delay = new Promise(resolve => { release = resolve; });
  ids['outage-details-refresh'].emit('click');
  delay = null;
  ids['outage-details-refresh'].emit('click'); await loaded();
  const newest = list.children[0]; release(); await loaded();
  assert.equal(list.children[0], newest);
  assert.ok(requests.every(url => url.startsWith('/api/events?')));
});
