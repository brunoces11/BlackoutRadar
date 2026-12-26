import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import process from 'node:process';
import { build } from 'esbuild';

const bundle = await build({ entryPoints: ['src/formatBtc.ts'], bundle: true, write: false, platform: 'node', format: 'cjs' });
const require = createRequire(import.meta.url);
const Module = require('node:module');
const compiled = new Module(import.meta.filename);
compiled.filename = import.meta.filename;
compiled.paths = Module._nodeModulePaths(process.cwd());
compiled._compile(bundle.outputFiles[0].text, import.meta.filename);
const { formatBtc } = compiled.exports;

test('BTC mantém quatro casas sem arredondar', () => {
  assert.equal(formatBtc(0.001), '0,0010');
  assert.equal(formatBtc(0.00199), '0,0019');
  assert.equal(formatBtc('0.99999'), '0,9999');
  assert.equal(formatBtc(1), '1,0000');
  assert.equal(formatBtc(1234.5), '1.234,5000');
  assert.equal(formatBtc(0), '0,0000');
  assert.equal(formatBtc(0.00001), '<0,0001');
  assert.equal(formatBtc('1e-7'), '<0,0001');
  assert.equal(formatBtc(-0.00199), '-0,0019');
  assert.equal(formatBtc(null), '—');
});

test('conversão para BTC trunca sem imprecisão do cálculo binário', () => {
  assert.equal(formatBtc(0.3, 3), '0,1000');
  assert.equal(formatBtc(20000, 50000), '0,4000');
  assert.equal(formatBtc(1, 3), '0,3333');
  assert.equal(formatBtc(1, 0), '—');
});
