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
});
