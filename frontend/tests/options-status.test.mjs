import test from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { createRequire } from 'node:module';
import process from 'node:process';

test('estado da coleta indica cobertura completa, lacuna e indisponibilidade', async () => {
  const dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/' });
  globalThis.window = dom.window;
  globalThis.document = dom.window.document;
  globalThis.IS_REACT_ACT_ENVIRONMENT = true;
  const bundle = await build({ entryPoints: ['src/OptionsStatus.tsx'], bundle: true, write: false,
    platform: 'node', format: 'cjs', external: ['react'] });
  const require = createRequire(import.meta.url);
  const Module = require('node:module');
  const component = new Module(import.meta.filename);
  component.filename = import.meta.filename;
  component.paths = Module._nodeModulePaths(process.cwd());
  component._compile(bundle.outputFiles[0].text, import.meta.filename);
  const status = { monitor: { negocios_conectado: true, cotacoes_ms: Date.now(), resumos_ausentes: 0,
    recuperacao: 'sequências verificadas', erro: null, historico_completo: true,
    autenticacao_necessaria: false, lacunas_sequencia: 0, lacunas_livros: 0 },
  livros: { conectado: true, esperados: 2, validos: 2, coletado_ms: Date.now(), erro: null } };
  for (const [response, expected] of [
    [{ ok: true, json: async () => status }, 'Opções: coletando'],
    ...[
      { historico_completo: false }, { autenticacao_necessaria: true },
      { lacunas_sequencia: 1 }, { lacunas_livros: 1 },
    ].map(change => [{ ok: true, json: async () => ({ ...status, monitor: { ...status.monitor, ...change } }) }, 'Opções: verificar coleta']),
    [{ ok: true, json: async () => ({ ...status, livros: { ...status.livros, validos: 1 } }) }, 'Opções: verificar coleta'],
    [{ ok: false }, 'Opções: verificar coleta'],
  ]) {
    globalThis.fetch = async () => response;
    const root = createRoot(dom.window.document.getElementById('root'));
    await act(async () => root.render(React.createElement(component.exports.default)));
    assert.match(dom.window.document.body.textContent, new RegExp(expected));
    const indicator = dom.window.document.querySelector('.options-status');
    assert.equal(indicator.classList.contains(expected === 'Opções: coletando' ? 'live' : 'offline'), true);
    assert.match(indicator.title, new RegExp(expected));
    await act(async () => root.unmount());
  }
  dom.window.close();
});
