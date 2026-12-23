const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync(require('node:path').join(__dirname, 'dashboard.html'), 'utf8');
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)][0][1];
const start = script.indexOf('  function osGaugeScore(');
const end = script.indexOf('  function renderOS(data)', start);
assert.ok(start >= 0 && end > start);

class Element {
  constructor() { this.attrs = {}; this.children = []; }
  setAttribute(key, value) { this.attrs[key] = String(value); }
  append(child) { this.children.push(child); }
  get firstElementChild() { return this.children[0]; }
  querySelectorAll(selector) {
    return this.children.flatMap(child => [child, ...child.querySelectorAll(selector)])
      .filter(child => child.attrs.class === selector.slice(1));
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0]; }
}

test('OS gauges display valid samples when the historical peak exceeds the alert threshold', () => {
  const context = vm.createContext({document: {createElementNS: () => new Element()}, NS: 'svg'});
  vm.runInContext(script.slice(start, end), context);
  for (const [os, peak] of Object.entries({WINDOWS: 10.034, MACOSX: 13.820, LINUX: 13.007, IOS: 8.825, ANDROID: 5.721})) {
    const holder = new Element();
    const card = {dataset: {os}, querySelector: () => holder};
    const item = {label: os, available: true, limits: {peak_pct: peak, medium_pct: 9, critical_pct: 15},
      sample: {current: 0.9, baseline: 1, drop_pct: 10}};
    assert.ok(context.renderOSGauge(card, item) > 0, os);
    assert.notEqual(holder.querySelector('.gauge-value').textContent, '\u2014', os);
    assert.equal(context.osAlertLevel(item.sample.drop_pct, item.limits), 1, os);
    item.available = false;
    assert.equal(context.renderOSGauge(card, item), null, os);
    assert.equal(holder.querySelector('.gauge-value').textContent, '\u2014', os);
  }
  assert.equal(context.osGaugeZones({peak_pct: 101, medium_pct: 9, critical_pct: 15}), null);
  assert.equal(context.osGaugeZones({peak_pct: 10, medium_pct: 15, critical_pct: 9}), null);
  assert.ok(context.osGaugeZones({peak_pct: 100, medium_pct: 9, critical_pct: 15}));
});

test('all OS cards use 15% and 22% drop boundaries', () => {
  const context = vm.createContext({});
  vm.runInContext(script.slice(start, end), context);
  const limits = {medium_pct: 15, critical_pct: 22};
  assert.equal(context.osAlertLevel(12.87, limits), 0);
  assert.equal(context.osAlertLevel(14.999, limits), 0);
  assert.equal(context.osAlertLevel(15, limits), 1);
  assert.equal(context.osAlertLevel(21.999, limits), 1);
  assert.equal(context.osAlertLevel(22, limits), 2);
  assert.ok(Math.abs(context.osGaugeScore(0.8713, 1) - 46.56) < 0.01);
});
