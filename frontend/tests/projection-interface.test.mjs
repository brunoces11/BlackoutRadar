import test from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { createRequire } from 'node:module';
import process from 'node:process';
import { URL } from 'node:url';
import { JSDOM } from 'jsdom';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';

test('clique futuro projeta os contratos, cancela exclusões e restaura resultado congelado', async context => {
  const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/', pretendToBeVisual: true });
  const { window } = dom;
  let root;
  context.after(async () => { if (root) await act(async () => root.unmount()); dom.window.close(); });
  globalThis.window = window;
  globalThis.document = window.document;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  globalThis.WebSocket = class { send() {} close() {} };
  const base = Math.floor(Date.now() / 3600000) * 3600;
  const expiry = (base + 30 * 86400) * 1000;
  const names = ['BTC-1FEB30-50000-C', 'BTC-1FEB30-50000-P'];
  const instruments = names.map((name, i) => ({ instrument_name: name, option_type: i === 0 ? 'call' : 'put',
    strike: 50000, expiration_timestamp: expiry, settlement_currency: 'BTC', quote_currency: 'BTC' }));
  const pending = [];
  let historicalRequests = 0;
  globalThis.fetch = async (url, options) => {
    if (url === '/api/layout') return { ok: true, json: async () => ({ schema_version: 2, id: 'default', revision: 0, resolution: '1H', time_zone: 'UTC', drawings: [] }) };
    if (url === '/api/opcoes/catalogo') return { ok: true, json: async () => ({ instrumentos: instruments }) };
    if (url === '/api/opcoes/projecao') {
      const body = JSON.parse(options.body);
      return new Promise(resolve => pending.push({ body, signal: options.signal, finish() {
        resolve({ ok: true, json: async () => ({ time: body.instante, price: body.preco_btc, model_version: 1,
          contracts: instruments.map((item, i) => ({ ...item, quote_currency: 'BTC', state: 'ok', estimate_btc: i ? 0.0123456 : 0.0045678, reason: null,
            reference: { time: base, index: 50000, perpetual: 50500, forward: 51000, iv_decimal: 0.6, basis: 0.01,
              current_mark_btc: i ? 0.01 : 0.006,
              scenario_index: 54000, scenario_forward: 54100, summary_timestamp: base * 1000, ticker_timestamp: base * 1000, contract_size: 1 } })) }) });
      } }));
    }
    if (url.startsWith('/api/opcoes/candle?')) { historicalRequests++; throw new Error('Projeção entrou no fluxo histórico'); }
    const params = new URL(url, 'http://localhost').searchParams;
    return { ok: true, json: async () => ({ resolution: params.get('resolution'), version: 'test', source: 'Deribit BTC-PERPETUAL', as_of: base,
      candles: [base - 3600, base].map(time => ({ time, open: 50000, high: 51000, low: 49000, close: 50500 })),
      first_time: base - 3600, last_closed_end: base, next_before: null, incomplete_excluded: false }) };
  };
  const chartMock = `export const ColorType={Solid:'solid'}, CrosshairMode={Normal:0,Magnet:1},TickMarkType={Year:0,Month:1,DayOfMonth:2,Time:3,TimeWithSeconds:4},CandlestickSeries={},LineSeries={};
    export function createChart(){return {applyOptions(){},paneSize(){return {width:500,height:300}},priceScale(){return {getVisibleRange(){return {from:40000,to:60000}}}},
      addSeries(){return {setData(){},update(){},priceToCoordinate(p){return (p-40000)/1000},coordinateToPrice(y){return 40000+y*1000}}},
      timeScale(){return {coordinateToLogical(x){return Math.ceil(x/10)},logicalToCoordinate(q){return q*10},getVisibleLogicalRange(){return {from:0,to:50}},setVisibleLogicalRange(){},subscribeVisibleLogicalRangeChange(){},unsubscribeVisibleLogicalRangeChange(){}}},remove(){}}}`;
  const bundle = await build({ entryPoints: ['src/App.tsx'], bundle: true, write: false, platform: 'node', format: 'cjs', external: ['react'], plugins: [{
    name: 'chart-mock', setup(builder) {
      builder.onResolve({ filter: /^lightweight-charts$/ }, () => ({ path: 'chart', namespace: 'mock' }));
      builder.onLoad({ filter: /.*/, namespace: 'mock' }, () => ({ contents: chartMock }));
    },
  }] });
  const Module = createRequire(import.meta.url)('node:module');
  const compiled = new Module(import.meta.filename);
  compiled.filename = import.meta.filename;
  compiled.paths = Module._nodeModulePaths(process.cwd());
  compiled._compile(bundle.outputFiles[0].text, import.meta.filename);
  root = createRoot(window.document.getElementById('root'));
  const wait = () => new Promise(resolve => window.setTimeout(resolve, 60));
  const until = async condition => {
    for (let attempt = 0; attempt < 20 && !condition(); attempt++) await act(async () => { await wait(); });
    assert.ok(condition(), 'A interface não concluiu a atualização esperada');
  };
  await act(async () => { root.render(React.createElement(compiled.exports.default)); await wait(); });
  const menu = window.document.querySelector('.expiry-tabs details');
  await act(async () => { for (const checkbox of menu.querySelectorAll('input')) checkbox.click(); });
  await act(async () => menu.querySelector('.strike-menu-actions button').click());
  const click = x => window.document.querySelector('.option-point-input').dispatchEvent(new window.MouseEvent('pointerdown', { bubbles: true, button: 0, clientX: x, clientY: 15 }));
  await act(async () => { click(30); await wait(); });
  assert.equal(pending.length, 1);
  assert.equal(pending[0].body.instante, base + 2 * 3600);
  assert.equal(pending[0].body.preco_btc, 55000);
  assert.deepEqual(pending[0].body.instrumentos, names);
  assert.equal(historicalRequests, 0);
  await act(async () => { pending[0].finish(); await wait(); });
  await until(() => window.document.querySelectorAll('[aria-label="Valor estimado em BTC"]').length === 2);
  const projectionCards = [...window.document.querySelectorAll('.option-point-box')];
  assert.ok(projectionCards.every(card => card.classList.contains('projection')));
  assert.ok(projectionCards.every(card => !card.querySelector('.option-scenario-heading')));
  assert.ok(projectionCards.every(card => !card.textContent.includes('BTC hipotético:')));
  assert.ok(projectionCards.every(card => !card.textContent.includes('IV')));
  assert.ok(projectionCards.every(card => [...card.querySelectorAll('tr')].every(row => !row.title.includes('IV'))));
  assert.ok(projectionCards.every(card => [...card.querySelectorAll('tr')].every(row => row.cells.length === 3)));
  const values = [...window.document.querySelectorAll('[aria-label="Valor estimado em BTC"]')];
  assert.deepEqual(values.map(cell => cell.textContent), ['▼ 0,0045', '▲ 0,0123']);
  assert.deepEqual(values.map(cell => cell.className), ['option-projection-down', 'option-projection-up']);
  const firstSaved = JSON.parse(window.sessionStorage.getItem('btc-graph:options-session-v1')).optionPoints[0];
  await act(async () => { click(40); await wait(); });
  assert.equal(pending.length, 2);
  await until(() => window.document.querySelectorAll('.option-point-box').length === 2);
  const second = window.document.querySelectorAll('.option-point-box')[1];
  await act(async () => second.dispatchEvent(new window.MouseEvent('pointerdown', { bubbles: true, button: 0 })));
  await act(async () => window.document.querySelector('[aria-label="Excluir card"]').click());
  assert.equal(pending[1].signal.aborted, true);
  await act(async () => { pending[1].finish(); await wait(); });
  assert.equal(window.document.querySelectorAll('.option-point').length, 1);
  await act(async () => root.unmount());
  root = createRoot(window.document.getElementById('root'));
  await act(async () => { root.render(React.createElement(compiled.exports.default)); await wait(); });
  await act(async () => { await wait(); });
  await until(() => window.document.querySelectorAll('.option-point-box').length === 1);
  assert.equal(pending.length, 2);
  assert.equal(historicalRequests, 0);
  assert.deepEqual(JSON.parse(window.sessionStorage.getItem('btc-graph:options-session-v1')).optionPoints[0], firstSaved);
  assert.deepEqual([...window.document.querySelectorAll('[aria-label="Valor estimado em BTC"]')].map(cell => cell.textContent), ['▼ 0,0045', '▲ 0,0123']);
});
