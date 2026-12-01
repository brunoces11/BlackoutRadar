const test = require('node:test');
const assert = require('node:assert/strict');
const {curve, seriesPath, y, periodLabel, zoomWindow, panWindow, init} = require('./continental_charts.js');

test('linear scale gives all intervals equal proportional height and preserves the endpoints', () => {
  assert.ok(Math.abs((y(40) - y(60)) / (y(0) - y(100)) - .2) < 1e-10);
  assert.equal(y(100), 12);
  assert.equal(y(0), 194.8);
  assert.equal(y(50), 103.4);
  for (let value = 0; value <= 100; value++) {
    assert.ok(Math.abs(y(value) + y(100 - value) - 2 * y(50)) < 1e-10);
    if (value) assert.ok(y(value) < y(value - 1));
  }
  assert.ok(Math.abs((y(50) - y(55)) - (y(90) - y(95))) < 1e-10);
  for (let value = 0; value < 100; value += 10) {
    assert.ok(Math.abs(y(value) - y(value + 10) - (y(0) - y(100)) / 10) < 1e-10);
  }
});

test('dropdown periods all have labels and the one-hour path uses two real points', () => {
  for (const hours of [1, 4, 8, 12, 24, 168, 720, 2160, 4464, 8760]) assert.ok(periodLabel(hours));
  const path = seriesPath([[48, -7.7], [52, 8.3]]);
  assert.equal((path.match(/M/g) || []).length, 1);
  assert.equal((path.match(/C/g) || []).length, 1);
});

test('missing hours break the curve; a real zero is drawn', () => {
  const path = seriesPath([[50, 0], [0, -100], null, [60, 50], [55, 22]]);
  assert.equal((path.match(/M/g) || []).length, 2);
  assert.equal((path.match(/C/g) || []).length, 2);
  assert.equal(seriesPath([null, null]), '');
  assert.ok(!path.includes('NaN'));
});

test('rounded curves stay within the measured endpoints, even at abrupt peaks', () => {
  const sequences = [[0, 100, 0, 99, 1], [50, 50, 50], [1, 2, 3, 90, 99], [99, 3, 2, 1, 0]];
  for (const values of sequences) {
    const points = values.map((v, i) => [i * 20, v]);
    const path = curve(points);
    const segments = [...path.matchAll(/C([\d.-]+),([\d.-]+) ([\d.-]+),([\d.-]+) ([\d.-]+),([\d.-]+)/g)];
    assert.equal(segments.length, points.length - 1);
    segments.forEach((segment, i) => {
      const a = points[i][1], b = Number(segment[2]), c = Number(segment[4]), d = points[i + 1][1];
      for (let step = 0; step <= 100; step++) {
        const t = step / 100, u = 1 - t;
        const value = u ** 3 * a + 3 * u ** 2 * t * b + 3 * u * t ** 2 * c + t ** 3 * d;
        assert.ok(value >= Math.min(a, d) - .001 && value <= Math.max(a, d) + .001);
      }
    });
  }
});

test('a year of hourly values produces a finite continuous cubic path', () => {
  const path = seriesPath(Array.from({length: 8761}, (_, i) => [50 + 15 * Math.sin(i / 9), 0]));
  assert.equal((path.match(/M/g) || []).length, 1);
  assert.equal((path.match(/C/g) || []).length, 8760);
  assert.ok(!/NaN|Infinity/.test(path));
});

test('time zoom keeps the grabbed instant fixed and reverses without changing the data range', () => {
  const view = {start: 0, end: 720}, anchor = .3;
  const zoomed = zoomWindow(view, 150, anchor, 721);
  assert.ok(zoomed.end - zoomed.start < 720);
  assert.ok(Math.abs(zoomed.start + (zoomed.end - zoomed.start) * anchor - 216) < 1e-10);
  const restored = zoomWindow(zoomed, -150, anchor, 721);
  assert.ok(Math.abs(restored.start) < 1e-10);
  assert.ok(Math.abs(restored.end - 720) < 1e-10);
  assert.deepEqual(view, {start: 0, end: 720});
});

test('time zoom stays inside the selected history and never invents sub-hour samples', () => {
  for (const count of [1, 2, 5, 25, 721, 2161]) {
    for (const anchor of [0, .5, 1]) {
      for (const delta of [-100000, 0, 100000]) {
        const window = zoomWindow({start: 0, end: count - 1}, delta, anchor, count);
        assert.ok(window.start >= 0 && window.end <= count - 1);
        assert.ok(window.end - window.start >= Math.min(1, count - 1));
      }
    }
  }
  assert.deepEqual(zoomWindow({start: 0, end: 1}, 150, .5, 2), {start: 0, end: 1});
});

test('time panning moves with the drag direction and preserves the visible duration', () => {
  const view = {start: 100, end: 124};
  assert.deepEqual(panWindow(view, 466, 217), {start: 76, end: 100});
  assert.deepEqual(panWindow(view, -466, 217), {start: 124, end: 148});
  assert.deepEqual(view, {start: 100, end: 124});
  for (const count of [1, 2, 25, 721, 2161]) {
    const span = Math.min(24, count - 1), initial = {start: count - 1 - span, end: count - 1};
    for (const delta of [-100000, -100, 0, 100, 100000]) {
      const shifted = panWindow(initial, delta, count);
      assert.ok(shifted.start >= 0 && shifted.end <= count - 1 + 1e-9);
      assert.ok(Math.abs(shifted.end - shifted.start - span) < 1e-9);
    }
    const full = {start: 0, end: count - 1};
    assert.deepEqual(panWindow(full, 1000, count), full);
  }
});

test('plot panning and axis zoom synchronize both charts without hover panels', async t => {
  class Element {
    constructor(tag) {
      this.tag = tag; this.children = []; this.attrs = {}; this.capture = null;
      this.style = {setProperty() {}};
    }
    setAttribute(key, value) { this.attrs[key] = String(value); }
    removeAttribute(key) { delete this.attrs[key]; }
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { this.children = nodes; }
    getBoundingClientRect() { return {left: 0, top: 0, width: 520, height: 220.8}; }
    contains(node) { return this.children.includes(node); }
    addEventListener() {}
    focus() {}
    setPointerCapture(id) { this.capture = id; }
    hasPointerCapture(id) { return this.capture === id; }
    releasePointerCapture() { this.capture = null; }
  }
  const ids = Object.fromEntries(['continental-period', 'continental-period-note', 'netflows-chart',
    'http-chart', 'continent-legend', 'continents-health'].map(id => [id, new Element(id)]));
  ids['continental-period'].value = '24';
  const originalDocument = global.document;
  global.document = {
    getElementById(id) { assert.ok(ids[id], `Unexpected element: ${id}`); return ids[id]; },
    createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag)
  };
  t.after(() => {
    if (originalDocument === undefined) delete global.document;
    else global.document = originalDocument;
  });
  let latest = Date.UTC(2026, 10, 27, 23);
  const data = hours => ({hours, timezone: 'UTC',
    times: Array.from({length: hours + 1}, (_, i) => new Date(latest - (hours - i) * 3600000).toISOString()),
    sources: Object.fromEntries(['netflows', 'http'].map(source => [source, {ready: 6,
      series: ['NA', 'SA', 'EU', 'AF', 'AS', 'OC'].map(code => ({code, label: code, color: '#29dcff',
        points: Array.from({length: hours + 1}, (_, i) => i === 3 ? null : [45 + i % 10, i])}))}]))
  });
  const requests = [];
  t.mock.method(global, 'fetch', async url => {
    requests.push(url);
    return {ok: true, json: async () => data(Number(url.split('=')[1]))};
  });
  let refresh;
  t.mock.method(global, 'setInterval', callback => { refresh = callback; return 0; });
  const loaded = () => new Promise(resolve => setImmediate(resolve));
  const roots = [ids['netflows-chart'], ids['http-chart']];
  const lines = root => root.children.find(child => child.attrs['clip-path']).children[0];
  const transform = root => lines(root).attrs.transform;
  const matrix = root => transform(root).slice(7, -1).split(' ').map(Number);
  const tickLabels = root => root.children.find(child => child.attrs['pointer-events'] === 'none').children.map(tick => tick.textContent);
  const pointer = (clientX, clientY = 208) => ({clientX, clientY, button: 0, pointerId: 7, preventDefault() {}});
  init(); await loaded();
  const full = transform(roots[0]), originalPath = lines(roots[0]).children[0].attrs.d;
  assert.deepEqual(requests, ['/api/continents?hours=8760']);
  assert.equal(matrix(roots[0])[0], 365); // A 24-hour view has a year of older history available.
  for (const root of roots) {
    const labels = root.children.filter(child => child.tag === 'text');
    assert.deepEqual(labels.map(child => child.textContent), ['0', '10', '20', '30', '40', '50', '60', '70', '80', '90', '100']);
    const grid = root.children.filter(child => child.tag === 'line');
    assert.equal(grid.length, 11); // Zero baseline plus ten reference lines, from 10 through 100.
    grid.forEach((line, i) => {
      const expectedY = 194.8 - i * 18.28;
      assert.ok(Math.abs(Number(line.attrs.y1) - expectedY) < 1e-10);
      assert.equal(line.attrs.y1, line.attrs.y2);
      assert.ok(Math.abs(Number(labels[i].attrs.y) - expectedY - 4) < 1e-10);
      assert.equal(line.attrs['stroke-dasharray'], i === 5 ? '5 5' : undefined);
    });
  }

  // Hovering cannot activate inspection, panning, or zoom.
  roots[0].onpointermove(pointer(260, 70));
  assert.equal(transform(roots[0]), full);
  const initial = matrix(roots[0]);
  roots[0].onpointerdown(pointer(260, 70));
  assert.equal(roots[0].attrs['data-dragging'], 'pan');
  roots[0].onpointermove(pointer(410, 70));
  assert.equal(matrix(roots[0])[0], initial[0]);
  assert.ok(Math.abs(matrix(roots[0])[4] - initial[4] - 150) < 1e-8);
  assert.equal(transform(roots[0]), transform(roots[1]));
  assert.equal(lines(roots[0]).children[0].attrs.d, originalPath);
  roots[0].onpointerup(pointer(410, 70));
  assert.equal(roots[0].capture, null);
  assert.equal(roots[0].attrs['data-dragging'], undefined);
  roots[1].onpointerdown(pointer(410, 70));
  roots[1].onpointermove(pointer(260, 70));
  roots[1].onpointerup(pointer(260, 70));
  roots.forEach(root => assert.equal(transform(root), full));

  // Dragging cannot move past either end of the published history.
  roots[0].onpointerdown(pointer(260, 70));
  roots[0].onpointermove(pointer(1000000, 300));
  assert.equal(matrix(roots[0])[0], initial[0]);
  assert.ok(Math.abs(matrix(roots[0])[4] - 42 * (1 - initial[0])) < 1e-8);
  roots[0].onpointermove(pointer(-1000000, -300));
  roots[0].onpointercancel(pointer(-1000000, -300));
  roots.forEach(root => assert.equal(transform(root), full));
  assert.equal(roots[0].capture, null);

  for (const root of roots) {
    root.onpointerdown(pointer(260));
    assert.equal(root.capture, 7);
    assert.equal(root.attrs['data-dragging'], 'zoom');
    root.onpointermove(pointer(410));
    assert.notEqual(transform(root), full);
    assert.equal(transform(roots[0]), transform(roots[1]));
    assert.equal(lines(roots[0]).children[0].attrs.d, originalPath);
    root.onpointermove(pointer(620, 300)); // Capture keeps dragging beyond the SVG.
    root.onpointerup(pointer(620, 300));
    assert.equal(root.capture, null);
    root.ondblclick(pointer(260));
    assert.equal(transform(roots[0]), full);
    assert.equal(transform(roots[1]), full);
  }

  roots[1].onkeydown({key: '+', preventDefault() {}});
  const zoomed = transform(roots[0]);
  assert.notEqual(zoomed, full);
  assert.equal(transform(roots[1]), zoomed);
  ids['continent-legend'].children[0].onclick();
  roots.forEach(root => { assert.equal(lines(root).children.length, 5); assert.equal(transform(root), zoomed); });
  await refresh();
  roots.forEach(root => assert.equal(transform(root), zoomed));
  const historicalLabels = tickLabels(roots[0]);
  latest += 3600000;
  await refresh();
  roots.forEach(root => assert.deepEqual(tickLabels(root), historicalLabels));

  roots[1].onkeydown({key: 'ArrowLeft', preventDefault() {}});
  const moved = matrix(roots[0]);
  assert.equal(transform(roots[0]), transform(roots[1]));
  roots[0].onkeydown({key: 'ArrowRight', preventDefault() {}});
  assert.equal(matrix(roots[0])[0], moved[0]);
  assert.notEqual(matrix(roots[0])[4], moved[4]);
  roots[0].onkeydown({key: 'Home', preventDefault() {}});
  roots.forEach(root => assert.equal(transform(root), full));
  const liveLabels = tickLabels(roots[0]);
  latest += 3600000;
  await refresh();
  roots.forEach(root => assert.notDeepEqual(tickLabels(root), liveLabels));

  roots[0].onpointerdown(pointer(260, 70));
  await refresh();
  assert.equal(roots[0].capture, null);
  assert.equal(roots[0].attrs['data-dragging'], undefined);

  ids['continental-period'].value = '1'; ids['continental-period'].onchange(); await loaded();
  assert.equal(matrix(roots[0])[0], 8760);
  roots[0].onpointerdown(pointer(260)); roots[0].onpointermove(pointer(500)); roots[0].onpointercancel(pointer(500));
  roots.forEach(root => {
    assert.equal(matrix(root)[0], 8760);
    assert.equal(lines(root).children[0].attrs.d, originalPath);
  });
  assert.equal(roots[0].capture, null);

  ids['continental-period'].value = '8760'; ids['continental-period'].onchange(); await loaded();
  roots[0].onpointerdown(pointer(260, 70)); roots[0].onpointermove(pointer(500, 70)); roots[0].onpointerup(pointer(500, 70));
  roots.forEach(root => assert.equal(transform(root), 'matrix(1 0 0 1 0 0)'));
  roots.forEach(root => assert.ok(tickLabels(root).every(label => /\d{2}\/\d{2}\/\d{2}/.test(label))));
  const previousLanguage = global.RadarI18n;
  try {
    global.RadarI18n = {english: true};
    await refresh();
    assert.match(ids['continents-health'].textContent, /^Updated:/);
    assert.deepEqual(ids['continent-legend'].children.map(item => item.children[1].textContent),
      ['North America', 'South America', 'Europe', 'Africa', 'Asia', 'Oceania']);
    global.RadarI18n = {english: false};
    await refresh();
    assert.match(ids['continents-health'].textContent, /^Atualizado:/);
    assert.deepEqual(ids['continent-legend'].children.map(item => item.children[1].textContent),
      ['NA', 'SA', 'EU', 'AF', 'AS', 'OC']);
  } finally {
    if (previousLanguage === undefined) delete global.RadarI18n;
    else global.RadarI18n = previousLanguage;
  }
});
