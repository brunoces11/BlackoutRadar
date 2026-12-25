import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { build } from 'esbuild';

test('consulta uma vez por contrato e dia, respeitando o fuso', async () => {
  const bundle = await build({ entryPoints: ['src/api.ts'], bundle: true, write: false, platform: 'node', format: 'cjs' });
  const require = createRequire(import.meta.url);
  const Module = require('node:module');
  const compiled = new Module(import.meta.filename);
  compiled.filename = import.meta.filename;
  compiled.paths = Module._nodeModulePaths(process.cwd());
  compiled._compile(bundle.outputFiles[0].text, import.meta.filename);
  const calls = [];
  globalThis.fetch = async url => {
    calls.push(new URL(url, 'http://localhost'));
    return { ok: true, json: async () => ({ status: 'ok', start: 1, end: 2, high: 0.4, low: 0.2 }) };
  };
  const a = Date.UTC(2025, 0, 1, 12) / 1000;
  const b = Date.UTC(2025, 0, 1, 18) / 1000;
  const first = await compiled.exports.optionCandle('BTC-1JAN27-30000-C', a, 'UTC');
  const second = await compiled.exports.optionCandle('BTC-1JAN27-30000-C', b, 'UTC');
  assert.equal(first.high, 0.4);
  assert.equal(second.low, 0.2);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].pathname, '/api/opcoes/diario');
  assert.equal(calls[0].searchParams.get('fuso'), 'UTC');
  await compiled.exports.optionCandle('BTC-1JAN27-30000-C', b, 'America/Sao_Paulo');
  assert.equal(calls.length, 2);
  assert.equal(calls[1].searchParams.get('fuso'), 'America/Sao_Paulo');
});
