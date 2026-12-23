const assert = require('node:assert/strict');
const {init, percentage, variation, visibleRows} = require('./country_traffic.js');
const fs = require('node:fs');
const path = require('node:path');

assert.equal(percentage(4.4), '4,4%');
assert.equal(percentage(null), '—');
assert.deepEqual(variation(12.3, 'normal'), {text: '▲ +12,3%', className: 'country-variation-normal'});
assert.deepEqual(variation(-2.5, 'normal'), {text: '▼ −2,5%', className: 'country-variation-normal'});
assert.deepEqual(variation(-29.5, 'relevant'), {text: '▼ −29,5%', className: 'country-variation-relevant'});
assert.deepEqual(variation(-51.2, 'critical'), {text: '▼ −51,2%', className: 'country-variation-critical'});
assert.deepEqual(variation(32, 'relevant'), {text: '▲ +32,0%', className: 'country-variation-relevant'});
assert.deepEqual(variation(0, 'normal'), {text: '▸ 0,0%', className: 'country-variation-normal'});
assert.deepEqual(variation(null), {text: '—', className: 'country-neutral'});
assert.equal(visibleRows(Array(30).fill({}), false).length, 10);
assert.equal(visibleRows(Array(30).fill({}), true).length, 30);
const ranked = Array.from({length: 30}, (_, i) => ({code: String(i), status: 'normal'}));
ranked[5].status = 'critical';
ranked[20].status = 'relevant';
ranked[25].status = 'unknown';
assert.deepEqual(visibleRows(ranked, false).map(row => row.code), ['5', '20', '0', '1', '2', '3', '4', '6', '7', '8']);
assert.deepEqual(visibleRows(ranked, true).map(row => row.code), ['5', '20', ...ranked.filter(row => !['5', '20'].includes(row.code)).map(row => row.code)]);
assert.equal(ranked[0].code, '0');
ranked[5].status = 'normal';
assert.equal(visibleRows(ranked, false)[0].code, '20');
ranked[20].status = 'normal';
assert.deepEqual(visibleRows(ranked, false), ranked.slice(0, 10));
const manyAlerts = ranked.map((row, i) => ({...row, status: i >= 15 ? 'relevant' : 'normal'}));
assert.deepEqual(visibleRows(manyAlerts, false).map(row => row.code), manyAlerts.slice(15, 25).map(row => row.code));

const html = fs.readFileSync(path.join(__dirname, 'dashboard.html'), 'utf8');
assert.match(html, /<\/section>\s*<section class="panel country-section"[^>]*>/);
assert.ok(html.indexOf('class="panel continental-section"') < html.indexOf('class="panel country-section"'));
assert.ok(html.indexOf('class="os-section"') < html.indexOf('class="panel continental-section"'));
assert.match(html, /country-dot\.relevant\s*\{ background: #ffdd57/);
assert.match(html, /country-variation-normal\s*\{ color: #a5b6c4/);
assert.match(html, /country-variation-relevant\s*\{ color: #ffdd57/);
assert.match(html, /country-variation-critical\s*\{ color: #ff7676/);
assert.match(html, /data-card-help="countries"/);
for (const key of ['country-reference', 'country-current', 'country-variation', 'country-status']) {
  assert.match(html, new RegExp(`<th[^>]*>[^<]+<button[^>]*data-card-help="${key}"[^>]*aria-controls="card-help-popup"[^>]*>\\?</button></th>`));
  assert.match(html, new RegExp(`'${key}': \\['[^']+', '[^']+'\\]`));
}
assert.match(html, /id="country-expand"/);

class Element {
  constructor() { this.children = []; this.attributes = {}; this.listeners = {}; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(event, fn) { this.listeners[event] = fn; }
}

async function testInteraction() {
  const body = new Element(), expand = new Element(), health = new Element();
  const excluded = ['CN', 'IN', 'AU', 'NZ', 'JP'];
  const countries = Array.from({length: 30}, (_, i) => ({code: excluded[i] || (i === 5 ? 'BR' : 'US'),
    name: 'País', reference_share: 4.4, current_share: 3.1, variation: i === 20 ? -25 : 5, status: i < 5 ? 'critical' : i === 20 ? 'relevant' : 'normal'}));
  const elements = {'country-rows': body, 'country-expand': expand, 'country-health': health};
  global.document = {getElementById: id => elements[id], createElement: () => new Element(), createTextNode: text => text};
  global.fetch = async () => ({ok: true, json: async () => ({countries, fresh: true, ready: 30, total: 30, current_hour: '2026-11-29T03:00:00Z'})});
  const timer = global.setInterval;
  global.setInterval = () => {};
  try {
    init();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(body.children.length, 10);
    assert.equal(body.children[0].children[3].className, 'country-variation-relevant');
    assert.equal(body.children[0].children[3].textContent, '▼ −25,0%');
    assert.equal(body.children[0].children[4].children[0].children[0].className, 'country-dot relevant');
    assert.equal(body.children[1].children[3].className, 'country-variation-normal');
    assert.equal(body.children[1].children[3].textContent, '▲ +5,0%');
    expand.listeners.click();
    assert.equal(body.children.length, 25);
    assert.ok(body.children.every(row => !excluded.includes(row.children[0].children[2].textContent)));
    assert.equal(expand.attributes['aria-expanded'], 'true');
    expand.listeners.click();
    assert.equal(body.children.length, 10);
    assert.equal(expand.attributes['aria-expanded'], 'false');
    assert.equal(expand.textContent, 'Expandir para 25 países ▾');
    assert.match(health.textContent, /Hora de referência:/);
    global.RadarI18n = {english: true};
    init();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(expand.textContent, 'Expand to 25 countries ▾');
    assert.match(health.textContent, /Reference hour:/);
    assert.match(health.textContent, /25\/25 countries with complete data/);
    expand.listeners.click();
    assert.equal(expand.textContent, 'Collapse to 10 countries ▴');
    countries.splice(15);
    init();
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(body.children.length, 10);
    assert.equal(expand.disabled, true);
    assert.match(health.textContent, /10\/10 countries with complete data/);
  } finally { global.setInterval = timer; delete global.RadarI18n; }
}

testInteraction().then(() => console.log('Country traffic UI: OK')).catch(error => {
  console.error(error); process.exitCode = 1;
});
