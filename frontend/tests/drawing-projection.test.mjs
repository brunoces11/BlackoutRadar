import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import process from 'node:process';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';

test('desenhos acompanham zoom, deslocamento e troca de período com âncoras fracionárias', async () => {
  const dom = new JSDOM('<div id="root"></div>', { pretendToBeVisual: true });
  globalThis.window = dom.window;
  globalThis.document = dom.window.document;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  let offset = 100, spacing = 20;
  globalThis.__projectionTest = {
    coordinate(index) { return Number.isInteger(index) ? offset + spacing * index : 0; },
    logical(x) { return Math.ceil((x - offset) / spacing); },
  };
  const mock = `export const ColorType={Solid:'solid'}, CrosshairMode={Normal:0,Magnet:1}, TickMarkType={Year:0,Month:1,DayOfMonth:2,Time:3,TimeWithSeconds:4}, CandlestickSeries={}, LineSeries={}; export function createChart(){return {applyOptions(){},priceScale(){return {getVisibleRange(){return null}}},paneSize(){return {width:500,height:300}},addSeries(){return {setData(){},update(){},priceToCoordinate(p){return p},coordinateToPrice(y){return y}}},timeScale(){return {subscribeVisibleLogicalRangeChange(){},unsubscribeVisibleLogicalRangeChange(){},getVisibleLogicalRange(){return {from:0,to:10}},setVisibleLogicalRange(){},logicalToCoordinate:globalThis.__projectionTest.coordinate,coordinateToLogical:globalThis.__projectionTest.logical}},remove(){}}}`;
  const bundle = await build({ entryPoints: ['src/BtcChart.tsx'], bundle: true, write: false, platform: 'node', format: 'cjs', external: ['react'], plugins: [{ name: 'chart-mock', setup(builder) { builder.onResolve({ filter: /^lightweight-charts$/ }, () => ({ path: 'chart', namespace: 'mock' })); builder.onLoad({ filter: /.*/, namespace: 'mock' }, () => ({ contents: mock, loader: 'js' })); } }] });
  const Module = createRequire(import.meta.url)('node:module');
  const chartModule = new Module(import.meta.filename);
  chartModule.filename = import.meta.filename;
  chartModule.paths = Module._nodeModulePaths(process.cwd());
  chartModule._compile(bundle.outputFiles[0].text, import.meta.filename);
  const candle = time => ({ time, open: 10, high: 20, low: 5, close: 15 });
  const drawing = { id: 'line', tool: 'trend', first: { time: 105, price: 10 }, second: { time: 115, price: 20 }, color: '#ff8000', opacity: 100, line_width: 1, line_style: 'solid' };
  const props = { data: [100, 110, 120].map(candle), resolution: '8H', timeZone: 'UTC', onOlder() {}, drawingTool: null, onDrawingComplete() {}, drawings: [drawing], onDrawingsChange() {}, selectedId: null, onSelect() {} };
  const root = createRoot(dom.window.document.getElementById('root'));
  const render = async value => { await act(async () => { root.render(React.createElement(chartModule.exports.default, value)); await new Promise(resolve => dom.window.setTimeout(resolve, 35)); }); };
  const coordinates = () => { const line = dom.window.document.querySelector('.drawing-layer > g line'); return [Number(line.getAttribute('x1')), Number(line.getAttribute('x2'))]; };
  await render(props);
  await act(async () => { await new Promise(resolve => dom.window.setTimeout(resolve, 35)); });
  assert.deepEqual(coordinates(), [110, 130]);
  offset = 40; spacing = 40;
  await act(async () => { await new Promise(resolve => dom.window.setTimeout(resolve, 35)); });
  assert.deepEqual(coordinates(), [60, 100]);
  await render({ ...props, data: [100, 120, 140].map(candle), resolution: '1W' });
  await act(async () => { await new Promise(resolve => dom.window.setTimeout(resolve, 35)); });
  assert.deepEqual(coordinates(), [50, 70]);
  assert.deepEqual(drawing.first, { time: 105, price: 10 });
  assert.deepEqual(drawing.second, { time: 115, price: 20 });
  const outside = { ...drawing, first: { time: 85, price: 10 }, second: { time: 165, price: 20 } };
  await render({ ...props, data: [100, 120, 140].map(candle), resolution: '1W', drawings: [outside] });
  await act(async () => { await new Promise(resolve => dom.window.setTimeout(resolve, 35)); });
  assert.deepEqual(coordinates(), [10, 170]);
  await act(async () => root.unmount());
  dom.window.close();
  delete globalThis.__projectionTest;
});
