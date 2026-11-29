const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const charts = require('./continental_charts.js');

test('calendar event buckets respect the dashboard timezone', () => {
  assert.equal(charts.bucketTime('2026-11-29', 'America/Sao_Paulo'), Date.parse('2026-11-29T03:00Z'));
  assert.equal(charts.bucketTime('2026-11-29', 'Asia/Tokyo'), Date.parse('2026-11-28T15:00Z'));
  assert.equal(charts.bucketTime('2026-11-29T16:00:00Z', 'Asia/Tokyo'), Date.parse('2026-11-29T16:00Z'));
});

test('three real chart controllers share exact dates and ranges across hover, zoom and hourly detail', async t => {
  class Element {
    constructor(tag) {
      this.tag = tag; this.children = []; this.attrs = {}; this.listeners = {};
      this.style = {setProperty() {}};
    }
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { this.children = nodes; }
    contains(node) { return this.children.includes(node); }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    getAttribute(k) { return this.attrs[k]; }
    removeAttribute(k) { delete this.attrs[k]; }
    addEventListener(k, fn) { (this.listeners[k] ||= []).push(fn); }
    emit(k, e) { this['on' + k]?.(e); for (const fn of this.listeners[k] || []) fn(e); }
    getScreenCTM() { return {inverse() { return {}; }}; }
    getBoundingClientRect() { return {left: 0, top: 0, width: 520, height: 220.8}; }
    focus() {}
    setPointerCapture(id) { this.capture = id; }
    hasPointerCapture(id) { return this.capture === id; }
    releasePointerCapture() { this.capture = null; }
  }
  const ids = Object.fromEntries(['chart', 'continental-period', 'continental-period-note',
    'netflows-chart', 'http-chart', 'continent-legend', 'continents-health'].map(id => [id, new Element(id)]));
  ids.chart.setAttribute('viewBox', '0 0 900 230'); ids['continental-period'].value = '720';
  const document = {getElementById: id => ids[id], createElementNS: (_, tag) => new Element(tag),
    createElement: tag => new Element(tag), querySelectorAll: () => []};
  class DOMPoint { constructor(x, y) { this.x = x; this.y = y; } matrixTransform() { return this; } }
  const originalDocument = global.document, originalPoint = global.DOMPoint;
  global.document = document; global.DOMPoint = DOMPoint;
  t.after(() => { global.document = originalDocument; global.DOMPoint = originalPoint; });
  const frames = {};
  const register = charts.timeSync.register;
  t.mock.method(charts.timeSync, 'register', (id, root, frame, apply) => {
    frames[id] = frame; return register(id, root, frame, apply);
  });
  const latest = Date.parse('2026-11-29T16:00Z');
  const times = Array.from({length: 8761}, (_, i) => new Date(latest - (8760 - i) * 3600000).toISOString());
  const payload = {hours: 8760, timezone: 'America/Sao_Paulo', times,
    sources: Object.fromEntries(['netflows', 'http'].map(source => [source, {ready: 1,
      series: [{code: 'NA', label: 'América do Norte', color: '#29dcff', points: times.map(() => [50, 0])}]}]))};
  const original = JSON.stringify(payload);
  t.mock.method(global, 'fetch', async () => ({ok: true, json: async () => payload}));
  t.mock.method(global, 'setInterval', () => 0);
  charts.init(); await new Promise(resolve => setImmediate(resolve));
  const html = fs.readFileSync(path.join(__dirname, 'dashboard.html'), 'utf8');
  assert.ok(html.indexOf('<section class="panel chart-panel">') < html.indexOf('<section class="panel continental-section"'));
  const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)][0][1];
  const context = vm.createContext({document, DOMPoint, ContinentalCharts: charts});
  vm.runInContext(script.slice(0, script.indexOf('  function renderRuns')), context);
  const history = (count, hourly) => ({days: hourly ? 1 : 365,
    buckets: Array.from({length: count}, (_, i) => {
      const d = new Date(Date.parse('2026-11-29T19:00Z') - (count - 1 - i) * (hourly ? 3600000 : 86400000));
      return hourly ? d.toISOString() : d.toISOString().slice(0, 10);
    }), labels: Array.from({length: count}, (_, i) => String(i)),
    anomalies: Array.from({length: count}, (_, i) => i % 5), outages: Array(count).fill(0)});
  context.daily = history(365, false); context.hourly = history(8760, true);
  vm.runInContext('timelineHistory=timelineDailyHistory=daily; timelineHourlyHistory=hourly; resetTimelineView(); bindTimeline()', context);
  const roots = [ids.chart, ids['netflows-chart'], ids['http-chart']];
  const pointer = (x, y) => ({clientX: x, clientY: y, pointerId: 1, button: 0, pointerType: 'mouse', preventDefault() {}});
  const overlay = root => root.children.find(n => n.attrs.class === 'time-cursor');
  function synchronized() {
    const reference = frames.incidents();
    for (const frame of Object.values(frames)) {
      assert.ok(Math.abs(frame().start - reference.start) < 1);
      assert.ok(Math.abs(frame().end - reference.end) < 1);
    }
    const time = overlay(roots[0]).attrs['data-time'];
    for (const root of roots) {
      const layer = overlay(root);
      assert.equal(layer.attrs.display, 'inline'); assert.equal(layer.attrs['data-time'], time);
      assert.equal(layer.children[0].attrs.stroke, '#ffffff');
      assert.equal(layer.children[0].attrs['stroke-opacity'], '0.6');
      assert.equal(layer.children[0].attrs['stroke-dasharray'], '4 4');
      assert.equal(layer.attrs['pointer-events'], 'none');
      assert.match(layer.children[1].children[1].textContent, /\d{2}\/\d{2}\/\d{4}/);
    }
  }
  ids.chart.emit('pointermove', pointer(400, 70)); synchronized();
  ids.chart.emit('pointerdown', pointer(400, 70));
  ids.chart.emit('pointermove', pointer(500, 70)); synchronized();
  ids.chart.emit('pointerup', pointer(500, 70));
  ids['continental-period'].value = '1'; ids['continental-period'].onchange();
  ids['http-chart'].emit('pointermove', pointer(260, 70)); synchronized();
  assert.equal(frames.incidents().end - frames.incidents().start, 3600000);
  assert.equal(vm.runInContext('timelineHistory===timelineHourlyHistory', context), true);
  ids['netflows-chart'].emit('pointerdown', pointer(260, 208));
  ids['netflows-chart'].emit('pointermove', pointer(200, 208));
  ids['netflows-chart'].emit('pointerup', pointer(200, 208));
  ids['netflows-chart'].emit('pointermove', pointer(200, 70)); synchronized();
  ids['continent-legend'].children[0].onclick(); synchronized();
  ids['continental-period'].value = '8760'; ids['continental-period'].onchange();
  ids['netflows-chart'].emit('pointermove', pointer(42, 70)); synchronized();
  assert.equal(vm.runInContext('timelineHistory===timelineDailyHistory', context), true);
  for (const x of [42, 508]) {
    ids['netflows-chart'].emit('pointermove', pointer(x, 70)); synchronized();
    const tag = overlay(ids['netflows-chart']).children[1].attrs.transform;
    const position = Number(tag.match(/translate\(([^ ]+)/)[1]);
    assert.ok(position >= 42 && position + 132 <= 508);
  }
  ids['netflows-chart'].emit('pointerleave', pointer(600, 70));
  roots.forEach(root => assert.equal(overlay(root).attrs.display, 'none'));
  ids['http-chart'].emit('pointermove', {...pointer(260, 70), pointerType: 'touch'});
  roots.forEach(root => assert.equal(overlay(root).attrs.display, 'none'));
  assert.equal(JSON.stringify(payload), original);
});
