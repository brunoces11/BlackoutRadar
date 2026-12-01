const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const ContinentalCharts = require('./continental_charts.js');

test('incidence chart zooms on its axis and pans through available history', () => {
  class Element {
    constructor(tag) { this.tag = tag; this.attrs = {}; this.children = []; this.style = {}; }
    setAttribute(key, value) { this.attrs[key] = String(value); }
    removeAttribute(key) { delete this.attrs[key]; }
    append(...children) { this.children.push(...children); }
    replaceChildren(...children) { this.children = children; }
    getScreenCTM() { return {inverse() { return {}; }}; }
    contains(node) { return this.children.includes(node); }
    addEventListener() {}
    focus() {}
    setPointerCapture(id) { this.capture = id; }
    hasPointerCapture(id) { return this.capture === id; }
    releasePointerCapture() { this.capture = null; }
  }
  const chart = new Element('svg');
  const document = {getElementById: () => chart, createElementNS: (_, tag) => new Element(tag)};
  class DOMPoint { constructor(x,y) { this.x=x; this.y=y; } matrixTransform() { return this; } }
  const context = vm.createContext({document, DOMPoint, ContinentalCharts});
  const html = fs.readFileSync(require('node:path').join(__dirname, 'dashboard.html'), 'utf8');
  const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)][0][1];
  vm.runInContext(script.slice(0, script.indexOf('  function renderRuns')), context);
  context.data = {days:90, labels:Array.from({length:90},(_,i)=>`dia ${i}`),
    anomalies:Array.from({length:90},(_,i)=>i%5), outages:Array(90).fill(0)};
  vm.runInContext('timelineHistory=data; resetTimelineView(); bindTimeline()', context);
  assert.match(chart.textContent, /^Média visível:/);
  context.RadarI18n = {english: true};
  vm.runInContext('drawChart(data)', context);
  assert.match(chart.textContent, /^Visible average: .* anomalies\/day · .* outages\/day$/);
  context.RadarI18n.english = false;
  vm.runInContext('drawChart(data)', context);
  const view = () => JSON.parse(vm.runInContext('JSON.stringify(timelineView)', context));
  const pointer = (x,y) => ({clientX:x, clientY:y, button:0, pointerId:1, preventDefault() {}});
  assert.deepEqual(view(), {start:60,end:89});
  chart.onpointerdown(pointer(400,100));
  chart.onpointermove(pointer(600,100));
  assert.ok(view().start < 60);
  assert.equal(view().end-view().start, 29);
  chart.onpointerup(pointer(600,100));
  const beforeZoom = view();
  chart.onpointerdown(pointer(400,280));
  chart.onpointermove(pointer(550,280));
  assert.ok(view().end-view().start < beforeZoom.end-beforeZoom.start);
  chart.onpointercancel(pointer(550,280));
  assert.equal(chart.capture, null);
  chart.ondblclick();
  assert.deepEqual(view(), {start:60,end:89});
  chart.onkeydown({key:'ArrowLeft', preventDefault() {}});
  assert.ok(view().start < 60);
  chart.onkeydown({key:'Home', preventDefault() {}});
  assert.deepEqual(view(), {start:60,end:89});
  assert.equal(chart.children.filter(node=>node.tag==='line').length, 10);

  // The Y axis adjusts the number of incidence rows without changing the time window.
  const beforeY = view();
  chart.onpointerdown(pointer(24,100));
  assert.equal(chart.attrs['data-dragging'], 'zoom-y');
  chart.onpointermove(pointer(24,1000));
  assert.equal(vm.runInContext('timelineY', context), 50);
  assert.equal(chart.children.filter(node=>node.tag==='line').length, 51);
  assert.deepEqual(view(), beforeY);
  chart.onpointermove(pointer(24,-1000));
  assert.equal(vm.runInContext('timelineY', context), 9);
  assert.equal(chart.children.filter(node=>node.tag==='line').length, 10);
  chart.onpointerup(pointer(24,-1000));
  assert.equal(chart.capture, null);
  chart.onkeydown({key:'ArrowDown', preventDefault() {}});
  assert.equal(chart.children.filter(node=>node.tag==='line').length, 11);
  chart.onkeydown({key:'ArrowUp', preventDefault() {}});
  assert.equal(chart.children.filter(node=>node.tag==='line').length, 10);

  // A published peak above 50 expands the scale even if the user selected nine.
  context.data.anomalies[80] = 73;
  vm.runInContext('drawChart(data)', context);
  assert.equal(vm.runInContext('timelineCeiling', context), 73);
  const grid = chart.children.filter(node=>node.tag==='line');
  assert.equal(grid.length, 74);
  assert.equal(grid.at(-1).attrs.y1, '18');
  const labels = chart.children.filter(node=>node.tag==='text');
  assert.ok(labels.some(node=>node.textContent==='73'));
  assert.ok(labels.length < 25); // Dense grid does not make the text overlap.
  const yLabels = labels.filter(node=>node.attrs.x==='37');
  for (let i=1; i<yLabels.length; i++) {
    assert.ok(Number(yLabels[i-1].attrs.y)-Number(yLabels[i].attrs.y)>=20);
  }
  const points = chart.children.filter(node=>node.tag==='circle');
  assert.ok(points.every(node=>node.attrs['clip-path']==='url(#incidence-clip)'));
  assert.ok(points.every(node=>Number(node.attrs.cy)>=18 && Number(node.attrs.cy)<=262));
  chart.ondblclick();
  assert.equal(vm.runInContext('timelineY', context), null);
  assert.equal(vm.runInContext('timelineCeiling', context), 73);

  // Six-month selection exposes the entire available daily history.
  context.history = {labels:Array.from({length:186},(_,i)=>`dia ${i}`),
    anomalies:Array(186).fill(0),outages:Array(186).fill(0)};
  vm.runInContext('days=186; timelineHistory=history; resetTimelineView()', context);
  assert.deepEqual(view(), {start:0,end:185});
  assert.equal(chart.children.filter(node=>node.tag==='line').length, 10);
  context.history = {labels:Array.from({length:365},(_,i)=>`dia ${i}`),
    anomalies:Array(365).fill(0),outages:Array(365).fill(0)};
  vm.runInContext('days=365; timelineHistory=history; resetTimelineView()', context);
  assert.deepEqual(view(), {start:0,end:364});
});
