const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {init, sampleText, locationState} = require('./regional_radar.js');

assert.equal(sampleText({fresh: true, score: 50, delta_pct: 0}), '50,0 · 0,0%');
assert.equal(sampleText({fresh: true, score: 50, value: 1234, delta_pct: -5}, 'bgp'), '1.234 · −5,0%');
assert.equal(sampleText({fresh: false, score: 50, delta_pct: 0}), '—');
assert.equal(locationState({http: {fresh: true, status: 'critical'}, netflows: {fresh: true, status: 'normal'}}), 'critical');
assert.equal(locationState({bgp: {fresh: true, status: 'critical'}}), 'critical');
assert.equal(locationState({http: {fresh: true, status: 'normal', persistent: true}, netflows: {fresh: true, status: 'normal'}}), 'relevant');
assert.equal(locationState({http: {fresh: false}, netflows: {fresh: false}}), 'unknown');

const html = fs.readFileSync(path.join(__dirname, 'dashboard.html'), 'utf8');
assert.match(html, /class="panel regional-panel"/);
assert.match(html, /id="regional-rows"/);
assert.match(html, /regional_radar\.js/);

class Element {
  constructor() { this.children = []; this.dataset = {}; this.listeners = {}; this.attributes = {}; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener(event, fn) { this.listeners[event] = fn; }
  setAttribute(key, value) { this.attributes[key] = value; }
}

async function testRenderAndAcknowledgement() {
  const body = new Element(), islandsBody = new Element(), alert = new Element(), health = new Element(), acknowledge = new Element();
  const islandsAlert = new Element(), islandsHealth = new Element(), islandsAck = new Element();
  const elements = {'regional-rows': body, 'pacific-islands-rows': islandsBody, 'regional-alert': alert,
    'regional-health': health, 'regional-ack': acknowledge, 'islands-alert': islandsAlert, 'islands-health': islandsHealth, 'islands-ack': islandsAck};
  global.document = {getElementById: id => elements[id], createElement: () => new Element()};
  const targets = [
    ...['GU', 'FJ', 'NC', 'SB', 'WS', 'KI'].map(code => ({code, name: code, group_key: 'pacific_islands'})),
    {group_key: 'asia_pacific', code: 'JP', name: 'Japão', http: {fresh: true, score: 42, delta_pct: -20, status: 'critical', persistent: true, relevant_drop: 5},
      netflows: {fresh: true, score: 50, delta_pct: 0, status: 'normal', persistent: false, relevant_drop: 5},
      bgp: {fresh: true, score: 40, value: 1200, delta_pct: -20, status: 'critical', persistent: true, relevant_drop: 5}},
    {group_key: 'asia_pacific', code: 'CN', name: 'China', http: {fresh: false}, netflows: {fresh: false}},
    {group_key: 'asia_pacific', code: 'AU', name: 'Austrália', http: {fresh: true, status: 'relevant'},
      netflows: {fresh: true, status: 'normal'}},
    {group_key: 'asia_pacific', code: 'NZ', name: 'Nova Zelândia', http: {fresh: true, status: 'normal'},
      netflows: {fresh: true, status: 'normal'}}
  ];
  let acked = null;
  global.fetch = async (url, options) => url === '/api/regional'
    ? {ok: true, json: async () => ({locations: targets, targets: 11, feeds: 3, ready: 1,
        source_age_minutes: 60, timezone: 'UTC',
        reference_at: '2026-12-10T10:45:00Z', last_updated_at: '2026-12-10T11:00:00Z',
        episode: {level: 2, targets: ['JP', 'CN']}, alerts: {pending: 1}, groups: {asia_pacific: {ready: 1, targets: 5, episode: {targets: ['JP', 'CN']}, alerts: {pending: 1, through_id: 8}}, pacific_islands: {ready: 0, targets: 6, evaluation: 'normal', affected: [], episode: null, alerts: {pending: 1, through_id: 9}}}})}
    : (acked = {url, options}, {ok: true});
  const timer = global.setInterval;
  global.setInterval = () => {};
  try {
    init();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(body.children.length, 4);
    assert.deepEqual(islandsBody.children.map(row => row.children[0].textContent), ['GU', 'FJ', 'NC', 'SB', 'WS', 'KI']);
    assert.equal(body.children[0].children[4].dataset.state, 'critical');
    assert.equal(body.children[0].children[4].children[0].children[0].className, 'country-dot critical');
    assert.equal(body.children[0].children[4].children[0].children[1].textContent, 'Crítico');
    assert.equal(body.children[1].children[4].children[0].children[0].className, 'country-dot unknown');
    assert.equal(body.children[2].children[4].dataset.state, 'relevant');
    assert.equal(body.children[2].children[4].children[0].children[0].className, 'country-dot relevant');
    assert.equal(body.children[3].children[4].dataset.state, 'normal');
    assert.equal(body.children[3].children[4].children[0].children[0].className, 'country-dot normal');
    assert.match(body.children[0].children[3].children[0].textContent, /1\.200/);
    assert.match(health.textContent, /Cobertura: 1\/5/);
    assert.match(islandsAlert.textContent, /0 de 3/);
    assert.equal(islandsAck.disabled, false);
    assert.match(alert.textContent, /JP, CN/);
    assert.equal(acknowledge.disabled, false);
    await acknowledge.listeners.click();
    assert.equal(acked.url, '/api/alerts/region/asia_pacific/acknowledge');
    assert.equal(acked.options.headers['X-Alert-Through'], '8');
    await islandsAck.listeners.click();
    assert.equal(acked.url, '/api/alerts/region/pacific_islands/acknowledge');
    assert.equal(acked.options.headers['X-Alert-Through'], '9');
  } finally {
    global.setInterval = timer;
    delete global.document;
    delete global.fetch;
  }
}

testRenderAndAcknowledgement().then(() => console.log('Regional radar UI: OK')).catch(error => {
  console.error(error); process.exitCode = 1;
});
