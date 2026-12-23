import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import process from 'node:process';
import { URL } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';

test('interface carrega candles, troca período e solicita histórico anterior', async () => {
  const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', { url: 'http://localhost/' });
  const { window } = dom;
  globalThis.window = window;
  globalThis.document = window.document;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  Object.defineProperty(globalThis, 'navigator', { value: window.navigator, configurable: true });
  const requests = [];
  const batches = [];
  let range = { from: 0, to: 10 };
  let listener;
  globalThis.__chartTest = {
    onRange(fn) { listener = fn; },
    getRange() { return range; },
    setRange(value) { range = value; },
    setData(value) { batches.push(value); },
  };
  globalThis.fetch = async (url) => {
    const params = new URL(url, 'http://localhost').searchParams;
    const resolution = params.get('resolution');
    const before = params.get('before');
    requests.push({ resolution, before });
    const time = before ? 50 : resolution === '1D' ? 100 : 200;
    return { ok: true, json: async () => ({ resolution, candles: [{ time, open: 10, high: 12, low: 9, close: 11 }], version: resolution, source: 'Deribit BTC-PERPETUAL', first_time: 50, last_closed_end: time + 1, incomplete_excluded: true, next_before: before ? null : time }) };
  };
  const chartModule = `export const ColorType = {Solid:'solid'}; export const CandlestickSeries = {}; export function createChart() { return {addSeries(){return {setData:globalThis.__chartTest.setData}}, timeScale(){return {subscribeVisibleLogicalRangeChange:globalThis.__chartTest.onRange,unsubscribeVisibleLogicalRangeChange(){},getVisibleLogicalRange:globalThis.__chartTest.getRange,setVisibleLogicalRange:globalThis.__chartTest.setRange}},remove(){}} }`;
  const bundle = await build({ entryPoints: ['src/App.tsx'], bundle: true, write: false, platform: 'node', format: 'cjs', external: ['react'], plugins: [{ name: 'chart-mock', setup(builder) { builder.onResolve({ filter: /^lightweight-charts$/ }, () => ({ path: 'chart', namespace: 'mock' })); builder.onLoad({ filter: /.*/, namespace: 'mock' }, () => ({ contents: chartModule, loader: 'js' })); } }] });
  const require = createRequire(import.meta.url);
  const Module = require('node:module');
  const appModule = new Module(import.meta.filename);
  appModule.filename = import.meta.filename;
  appModule.paths = Module._nodeModulePaths(process.cwd());
  appModule._compile(bundle.outputFiles[0].text, import.meta.filename);
  const root = createRoot(window.document.getElementById('root'));
  await act(async () => root.render(React.createElement(appModule.exports.default)));
  assert.equal(requests[0].resolution, '1D');
  assert.equal(batches.at(-1)[0].time, 100);
  assert.match(window.document.body.textContent, /BTC-PERPETUAL/);
  const selector = window.document.querySelector('select[aria-label="Período do gráfico"]');
  assert.deepEqual([...selector.options].map(option => option.value), ['15M', '30M', '1H', '2H', '4H', '12H', '1D', '1W']);
  selector.value = '1H';
  await act(async () => selector.dispatchEvent(new window.Event('change', { bubbles: true })));
  assert.equal(requests.at(-1).resolution, '1H');
  assert.equal(batches.at(-1)[0].time, 200);
  range = { from: 10, to: 50 };
  await act(async () => listener());
  assert.deepEqual(requests.at(-1), { resolution: '1H', before: '200' });
  assert.deepEqual(batches.at(-1).map(item => item.time), [50, 200]);
  assert.deepEqual(range, { from: 11, to: 51 });
  await act(async () => root.unmount());
  dom.window.close();
  delete globalThis.__chartTest;
});
