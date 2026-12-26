import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import process from 'node:process';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';

test('recupera layout pendente após recarregar e preserva conflitos', async () => {
  const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/' });
  globalThis.window = dom.window;
  globalThis.document = dom.window.document;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  let server = { schema_version: 2, id: 'default', revision: 3, resolution: '1D', time_zone: 'UTC', drawings: [] };
  globalThis.__layoutSessionTest = {
    get: async () => ({ ...server }),
    put: async value => { server = { ...value, revision: value.revision + 1 }; return server; },
  };
  const bundle = await build({ entryPoints: ['src/useLayout.ts'], bundle: true, write: false, platform: 'node', format: 'cjs', external: ['react'], plugins: [{
    name: 'api-mock', setup(builder) {
      builder.onResolve({ filter: /^\.\/api$/ }, () => ({ path: 'api', namespace: 'mock' }));
      builder.onLoad({ filter: /.*/, namespace: 'mock' }, () => ({ contents: 'export class DataChanged extends Error {}\nexport const getLayout = () => globalThis.__layoutSessionTest.get();\nexport const putLayout = value => globalThis.__layoutSessionTest.put(value);', loader: 'js' }));
    },
  }] });
  const require = createRequire(import.meta.url);
  const Module = require('node:module');
  const compiled = new Module(import.meta.filename);
  compiled.filename = import.meta.filename;
  compiled.paths = Module._nodeModulePaths(process.cwd());
  compiled._compile(bundle.outputFiles[0].text, import.meta.filename);
  let state;
  function Harness() { state = compiled.exports.useLayout(); return null; }
  const mount = async () => {
    const root = createRoot(dom.window.document.getElementById('root'));
    await act(async () => { root.render(React.createElement(React.StrictMode, null, React.createElement(Harness))); });
    return root;
  };
  let root = await mount();
  await act(async () => state.update({ resolution: '1H' }));
  assert.equal(server.resolution, '1D');
  await act(async () => root.unmount());
  root = await mount();
  assert.equal(state.layout.resolution, '1H');
  assert.equal(server.resolution, '1H');
  await act(async () => state.update({ resolution: '4H' }));
  await act(async () => root.unmount());
  server = { ...server, revision: server.revision + 1, resolution: '12H' };
  root = await mount();
  assert.equal(state.layout.resolution, '4H');
  assert.equal(server.resolution, '12H');
  assert.match(state.message, /outra sessão/);
  await act(async () => root.unmount());
  const inFlight = { ...server, resolution: '8H' };
  const latest = { ...inFlight, resolution: '2H' };
  dom.window.sessionStorage.setItem('btc-graph:layout-draft-v1', JSON.stringify({ layout: latest, inFlight }));
  server = { ...inFlight, revision: inFlight.revision + 1 };
  root = await mount();
  assert.equal(state.layout.resolution, '2H');
  assert.equal(server.resolution, '2H');
  await act(async () => root.unmount());
  let release;
  globalThis.__layoutSessionTest.get = () => new Promise(resolve => { release = resolve; });
  root = await mount();
  assert.equal(state.layout.resolution, '2H');
  await act(async () => release({ ...server }));
  await act(async () => root.unmount());
  dom.window.close();
  delete globalThis.__layoutSessionTest;
});
