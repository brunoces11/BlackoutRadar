import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import process from 'node:process';
import { URL } from 'node:url';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { Simulate } from 'react-dom/test-utils';

test('interface carrega candles, troca período e solicita histórico anterior', async () => {
  const dom = new JSDOM('<!doctype html><html><body><div id="root"></div></body></html>', { url: 'http://localhost/', pretendToBeVisual: true });
  const { window } = dom;
  const style = window.document.createElement('style');
  style.textContent = readFileSync('src/styles.css', 'utf8');
  window.document.head.appendChild(style);
  globalThis.window = window;
  globalThis.document = window.document;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  const sockets = [];
  globalThis.WebSocket = class {
    constructor() { sockets.push(this); }
    send() {}
    close() { this.onclose?.(); }
  };
  Object.defineProperty(globalThis, 'navigator', { value: window.navigator, configurable: true });
  const requests = [];
  const batches = [];
  const updates = [];
  const chartOptions = [];
  const initialChartOptions = [];
  let persisted = { schema_version: 1, id: 'default', revision: 0, resolution: '1D', time_zone: 'UTC', drawings: [] };
  let flushLayout;
  const realSetInterval = window.setInterval.bind(window);
  window.setInterval = (callback, delay) => delay === 30000 ? (flushLayout = callback, 123456) : realSetInterval(callback, delay);
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  const now = Math.floor(Date.now() / 1000);
  const daily = Math.floor((now - 28800) / 86400) * 86400 + 28800;
  const hourly = Math.floor(now / 3600) * 3600;
  let range = { from: 0, to: 10 };
  let listener;
  globalThis.__chartTest = {
    onRange(fn) { listener = fn; },
    getRange() { return range; },
    setRange(value) { range = value; },
    setData(value) { batches.push(value); },
    applyOptions(value) { chartOptions.push(value); },
    createOptions(value) { initialChartOptions.push(value); },
  };
  globalThis.fetch = async (url, options) => {
    if (url === '/api/monitor-opcoes/status') {
      return { ok: true, json: async () => ({ monitor: { negocios_conectado: true, cotacoes_ms: Date.now(), resumos_ausentes: 0, recuperacao: 'sequências verificadas', erro: null, historico_completo: false, autenticacao_necessaria: true, lacunas_sequencia: 0, lacunas_livros: 0 }, livros: { conectado: true, esperados: 2, validos: 2, coletado_ms: Date.now(), erro: null } }) };
    }
    if (url === '/api/layout') {
      if (options?.method === 'PUT') persisted = { ...JSON.parse(options.body), revision: persisted.revision + 1 };
      return { ok: true, json: async () => persisted };
    }
    const params = new URL(url, 'http://localhost').searchParams;
    const resolution = params.get('resolution');
    const before = params.get('before');
    requests.push({ resolution, before });
    const step = resolution === '1D' ? 86400 : 3600;
    const time = before ? Number(before) - step : resolution === '1D' ? daily : hourly;
    return { ok: true, json: async () => ({ resolution, candles: [{ time: time - step, open: 10, high: 12, low: 9, close: 11 }, { time, open: 10, high: 12, low: 9, close: 11 }], version: `deribit:${resolution}:${now}`, source: 'Deribit BTC-PERPETUAL', as_of: now, first_time: time - step, last_closed_end: now, incomplete_excluded: false, next_before: before ? null : time - step }) };
  };
  globalThis.__chartTest.update = value => updates.push(value);
  const chartModule = `export const ColorType = {Solid:'solid'}; export const CrosshairMode = {Normal:0}; export const TickMarkType = {Year:0,Month:1,DayOfMonth:2,Time:3,TimeWithSeconds:4}; export const CandlestickSeries = {}; export function createChart(element, options) { globalThis.__chartTest.createOptions(options); return {applyOptions:globalThis.__chartTest.applyOptions,subscribeClick:globalThis.__chartTest.onClick,unsubscribeClick(){},paneSize(){return {width:500,height:300}},addSeries(){return {setData:globalThis.__chartTest.setData,update:globalThis.__chartTest.update,coordinateToPrice(y){return y},priceToCoordinate(price){return price}}}, timeScale(){return {coordinateToLogical(){return 3},logicalToCoordinate(value){return value * 10},subscribeVisibleLogicalRangeChange:globalThis.__chartTest.onRange,unsubscribeVisibleLogicalRangeChange(){},getVisibleLogicalRange:globalThis.__chartTest.getRange,setVisibleLogicalRange:globalThis.__chartTest.setRange}},remove(){}} }`;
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
  assert.equal(batches.at(-1).at(-1).time, daily);
  assert.equal(window.document.querySelector('.identity strong').textContent, 'BTC Deribit');
  assert.match(window.document.querySelector('.status-indicators .options-status').title, /Opções: verificar coleta/);
  assert.equal(window.document.querySelector('header .options-status, header .connection'), null);
  assert.equal(initialChartOptions[0].localization.priceFormatter(1234.56), '1.235');
  assert.equal(initialChartOptions[0].localization.priceFormatter(1234.12), '1.234');
  window.SVGElement.prototype.setPointerCapture = function () {};
  window.HTMLElement.prototype.setPointerCapture = function () {};
  const drawingLayer = window.document.querySelector('.drawing-layer');
  const pointer = (element, type, x, y) => { const event = new window.MouseEvent(type, { bubbles: true, button: 0, clientX: x, clientY: y }); Object.defineProperty(event, 'pointerId', { value: 1 }); element.dispatchEvent(event); };
  assert.ok(Number(window.getComputedStyle(drawingLayer).zIndex) > 2);
  assert.equal(window.getComputedStyle(drawingLayer).pointerEvents, 'none');
  assert.equal(window.getComputedStyle(drawingLayer.parentElement).isolation, 'isolate');
  const buttons = [...window.document.querySelectorAll('.drawing-tools button')];
  assert.equal(buttons.length, 4);
  for (const [index, button] of buttons.entries()) {
    await act(async () => button.click());
    assert.equal(button.getAttribute('aria-pressed'), 'true');
    await act(async () => {
      const input = window.document.querySelector('.drawing-input');
      pointer(input, 'pointerdown', 10, 10);
      pointer(drawingLayer, 'pointerup', 10, 10);
      if (index !== 1) { pointer(drawingLayer, 'pointermove', 20, 20); }
      await new Promise(resolve => window.setTimeout(resolve, 30));
    });
    if (index !== 1) {
      assert.ok(window.document.querySelector('.drawing-preview'));
      assert.ok(persisted.drawings.every(item => item.id !== 'preview'));
      await act(async () => pointer(window.document.querySelector('.drawing-input'), 'pointerdown', 20, 20));
    }
    await act(async () => { await new Promise(resolve => window.setTimeout(resolve, 40)); });
    assert.equal(button.getAttribute('aria-pressed'), 'false');
    assert.equal(window.document.querySelectorAll('.drawing-layer > g').length, index + 1);
  }
  assert.match(window.document.querySelector('.drawing-layer').textContent, /\+100\.00%/);
  await act(async () => { await new Promise(resolve => window.setTimeout(resolve, 350)); });
  assert.equal(persisted.drawings.length, 4);
  assert.equal(persisted.drawings[1].first.time, daily + 2 * 86400);
  assert.ok(persisted.drawings.every(item => item.id && item.line_style === 'solid'));
  assert.ok(persisted.drawings.every(item => item.line_width === 1));
  await act(async () => pointer(window.document.querySelector('.drawing-hit'), 'pointerdown', 10, 10));
  assert.ok(window.document.querySelector('.drawing-settings'));
  const toolbar = window.document.querySelector('.drawing-settings');
  const dragHandle = window.document.querySelector('.drawing-settings-drag');
  assert.ok(window.document.querySelector('[aria-label="Excluir desenho"] svg'));
  assert.equal(window.document.querySelectorAll('.drawing-select svg, .drawing-line-trigger svg').length, 2);
  await act(async () => { pointer(dragHandle, 'pointerdown', 10, 10); pointer(dragHandle, 'pointermove', 60, 40); pointer(dragHandle, 'pointerup', 60, 40); });
  assert.match(toolbar.style.transform, /50px.*30px/);
  const widthSelect = window.document.querySelector('[aria-label="Espessura da linha"]');
  assert.equal(widthSelect.querySelector('option[value="0.5"]').textContent, '0,5 px');
  await act(async () => { widthSelect.value = '0.5'; widthSelect.dispatchEvent(new window.Event('change', { bubbles: true })); });
  assert.equal(widthSelect.value, '0.5');
  assert.ok(window.document.querySelector('.drawing-settings'));
  await act(async () => { pointer(drawingLayer, 'pointermove', 10, 15); pointer(drawingLayer, 'pointerup', 10, 15); });
  await act(async () => { await new Promise(resolve => window.setTimeout(resolve, 350)); });
  assert.equal(persisted.drawings[0].first.price, 15);
  const secondPrice = persisted.drawings[0].second.price;
  await act(async () => { pointer(window.document.querySelector('.drawing-handle'), 'pointerdown', 10, 15); pointer(drawingLayer, 'pointermove', 10, 18); pointer(drawingLayer, 'pointerup', 10, 18); });
  await act(async () => { await new Promise(resolve => window.setTimeout(resolve, 350)); });
  assert.equal(persisted.drawings[0].first.price, 18);
  assert.equal(persisted.drawings[0].second.price, secondPrice);
  const styleButton = window.document.querySelector('[aria-label="Tipo de linha"]');
  await act(async () => styleButton.click());
  const options = window.document.querySelectorAll('[role="menuitemradio"]');
  assert.equal(options.length, 4);
  assert.ok([...options].every(option => option.textContent === '' && option.querySelector('svg path')));
  await act(async () => window.document.querySelector('[aria-label="Linha pontilhada"]').click());
  assert.ok(window.document.querySelector('.drawing-settings'));
  await act(async () => window.document.querySelector('[aria-label="Cor do desenho"]').click());
  assert.equal(window.document.querySelectorAll('.drawing-color-swatches button').length, 12);
  assert.equal(window.document.querySelectorAll('.drawing-gray-swatches button').length, 6);
  await act(async () => window.document.querySelector('[aria-label="Cor #ff0000"]').click());
  const opacity = window.document.querySelector('[aria-label="Opacidade do desenho"]');
  await act(async () => Simulate.change(opacity, { target: { value: '45' } }));
  assert.equal(window.document.querySelector('[aria-label="Opacidade em porcentagem"]').value, '45');
  assert.equal(window.document.querySelector('.drawing-layer > g').getAttribute('stroke-opacity'), '0.45');
  await act(async () => Simulate.change(window.document.querySelector('[aria-label="Opacidade em porcentagem"]'), { target: { valueAsNumber: 70 } }));
  assert.equal(opacity.value, '70');
  await act(async () => Simulate.change(opacity, { target: { value: '45' } }));
  assert.ok(window.document.querySelector('.drawing-settings'));
  await act(async () => { await new Promise(resolve => window.setTimeout(resolve, 350)); });
  assert.equal(persisted.drawings[0].line_style, 'dotted');
  assert.equal(persisted.drawings[0].line_width, 0.5);
  assert.equal(persisted.drawings[0].color, '#ff0000');
  assert.equal(persisted.drawings[0].opacity, 45);
  assert.equal(persisted.revision, 4);
  await act(async () => pointer(window.document.querySelector('.chart-inner'), 'pointerdown', 100, 100));
  assert.equal(window.document.querySelector('.drawing-settings'), null);
  await act(async () => buttons[0].click());
  await act(async () => window.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape' })));
  assert.equal(buttons[0].getAttribute('aria-pressed'), 'false');
  const timezoneButton = window.document.querySelector('button[aria-label="Escolher fuso horário"]');
  await act(async () => timezoneButton.click());
  assert.equal(window.document.querySelector('dialog').open, true);
  await act(async () => [...window.document.querySelectorAll('dialog button')].find(button => button.textContent === 'Brasil · Brasília / Rio de Janeiro').click());
  assert.match(timezoneButton.title, /Brasília/);
  assert.equal(window.document.querySelector('dialog').open, false);
  const exampleTime = Date.UTC(2025, 0, 1, 1) / 1000;
  assert.equal(chartOptions.at(-1).timeScale.tickMarkFormatter(exampleTime, 3), '22:00');
  assert.match(chartOptions.at(-1).localization.timeFormatter(exampleTime), /31\/12\/2024.*22:00/);
  await act(async () => timezoneButton.click());
  await act(async () => [...window.document.querySelectorAll('dialog button')].find(button => button.textContent === 'Deribit · UTC').click());
  assert.equal(chartOptions.at(-1).timeScale.tickMarkFormatter(exampleTime, 3), '01:00');
  await act(async () => sockets[0].onopen());
  await act(async () => sockets[0].onmessage({ data: JSON.stringify({ method: 'subscription', params: { channel: 'chart.trades.BTC-PERPETUAL.1', data: { tick: Math.floor(now / 60) * 60000, open: 11, high: 14, low: 10, close: 13 } } }) }));
  assert.equal(updates.at(-1).close, 13);
  assert.match(window.document.body.textContent, /Ao vivo/);
  assert.equal(window.document.querySelector('footer'), null);
  const connection = window.document.querySelector('.chart-area .status-indicators .connection');
  assert.match(connection.textContent, /Ao vivo · Deribit/);
  assert.match(connection.title, /^Ao vivo · Deribit — Última atualização recebida: .* UTC$/);
  const periods = [...window.document.querySelectorAll('.period-list button')];
  assert.deepEqual(periods.map(button => button.textContent), ['15m', '30m', '1h', '2h', '4h', '8h', '12h', '1d', '1w']);
  await act(async () => periods[5].click());
  assert.equal(requests.at(-1).resolution, '8H');
  assert.equal(periods[5].getAttribute('aria-pressed'), 'true');
  await act(async () => periods[2].click());
  assert.equal(requests.at(-1).resolution, '1H');
  await act(async () => { flushLayout(); await new Promise(resolve => window.setTimeout(resolve, 0)); });
  assert.equal(persisted.resolution, '1H');
  assert.equal(persisted.drawings.length, 4);
  assert.equal(persisted.revision, 5);
  assert.equal(batches.at(-1).at(-1).time, hourly);
  range = { from: 10, to: 50 };
  await act(async () => listener());
  assert.deepEqual(requests.at(-1), { resolution: '1H', before: String(hourly - 3600) });
  assert.deepEqual(batches.at(-1).map(item => item.time), [hourly - 10800, hourly - 7200, hourly - 3600, hourly]);
  assert.deepEqual(range, { from: 12, to: 52 });
  const realTimeout = window.setTimeout;
  let reconnect;
  window.setTimeout = fn => { reconnect = fn; return 999; };
  await act(async () => sockets.at(-1).onclose());
  assert.match(window.document.body.textContent, /Desconectado/);
  assert.match(connection.title, /^Desconectado · tentando reconectar — Referência: .* UTC$/);
  assert.equal(typeof reconnect, 'function');
  const previousRequests = requests.length;
  await act(async () => { reconnect(); await Promise.resolve(); });
  assert.equal(requests.length, previousRequests + 1);
  assert.deepEqual(requests.at(-1), { resolution: '1H', before: null });
  assert.match(window.document.body.textContent, /Conectando/);
  window.setTimeout = realTimeout;
  await act(async () => root.unmount());
  const restoredRoot = createRoot(window.document.getElementById('root'));
  await act(async () => { restoredRoot.render(React.createElement(appModule.exports.default)); await new Promise(resolve => window.setTimeout(resolve, 30)); });
  assert.equal(window.document.querySelector('.period-list button[aria-pressed="true"]').textContent, '1h');
  await act(async () => { await new Promise(resolve => window.setTimeout(resolve, 40)); });
  assert.equal(window.document.querySelectorAll('.drawing-layer > g').length, 4);
  await act(async () => pointer(window.document.querySelector('.drawing-hit'), 'pointerdown', 10, 10));
  await act(async () => window.document.querySelector('[aria-label="Cor do desenho"]').click());
  const opacityInput = window.document.querySelector('[aria-label="Opacidade em porcentagem"]');
  await act(async () => { const event = new window.KeyboardEvent('keydown', { key: 'Delete', bubbles: true }); Object.defineProperty(event, 'target', { value: opacityInput }); window.dispatchEvent(event); });
  assert.ok(window.document.querySelector('.drawing-settings'));
  assert.equal(persisted.drawings.length, 4);
  await act(async () => window.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Delete', bubbles: true })));
  await act(async () => { await new Promise(resolve => window.setTimeout(resolve, 350)); });
  assert.equal(persisted.drawings.length, 3);
  assert.equal(window.document.querySelector('.drawing-settings'), null);
  await act(async () => window.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Delete', bubbles: true })));
  assert.equal(persisted.drawings.length, 3);
  await act(async () => pointer(window.document.querySelector('.drawing-hit'), 'pointerdown', 10, 10));
  await act(async () => window.document.querySelector('[aria-label="Excluir desenho"]').click());
  await act(async () => { await new Promise(resolve => window.setTimeout(resolve, 350)); });
  assert.equal(persisted.drawings.length, 2);
  await act(async () => restoredRoot.unmount());
  dom.window.close();
  delete globalThis.__chartTest;
});
