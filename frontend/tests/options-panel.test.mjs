import test from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { createRequire } from 'node:module';
import process from 'node:process';

test('painel não exibe botão nem consulta dados sem abertura', async () => {
  const dom = new JSDOM('<div id="root"></div>', { url: 'http://127.0.0.1:5173/' });
  globalThis.window = dom.window; globalThis.document = dom.window.document; globalThis.location = dom.window.location;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  const requests = []; const sockets = [];
  const name = 'BTC-26DEC26-44000-P';
  globalThis.fetch = async url => {
    requests.push(String(url));
    if (String(url).includes('catalogo')) return { ok: true, json: async () => ({ instrumentos: [{ instrument_name: name, settlement_currency: 'BTC', option_type: 'put', expiration_timestamp: 1798272000000, strike: 44000, quote_currency: 'BTC', contract_size: 1 }] }) };
    if (String(url).includes('resumos')) return { ok: true, json: async () => ({ resumos: [] }) };
    return { ok: true, json: async () => ({ negocios: [], proximo_antes: null }) };
  };
  globalThis.WebSocket = class { constructor(url) { this.url = url; sockets.push(this); } close() { this.closed = true; this.onclose?.(); } };
  const bundle = await build({ entryPoints: ['src/OptionsPanel.tsx'], bundle: true, write: false, platform: 'node', format: 'cjs', external: ['react'] });
  const require = createRequire(import.meta.url); const Module = require('node:module'); const component = new Module(import.meta.filename);
  component.filename = import.meta.filename; component.paths = Module._nodeModulePaths(process.cwd()); component._compile(bundle.outputFiles[0].text, import.meta.filename);
  const root = createRoot(dom.window.document.getElementById('root'));
  await act(async () => root.render(React.createElement(component.exports.default)));
  assert.equal(requests.length, 0);
  assert.equal(dom.window.document.querySelector('.options-trigger'), null);
  assert.equal(sockets.length, 0);
  await act(async () => root.unmount());
  dom.window.close();
});
