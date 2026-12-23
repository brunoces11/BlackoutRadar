import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import process from 'node:process';
import { setInterval, clearInterval } from 'node:timers';
import { build } from 'esbuild';

const bundle = await build({ entryPoints: ['src/live.ts'], bundle: true, write: false, platform: 'node', format: 'cjs' });
const require = createRequire(import.meta.url);
const Module = require('node:module');
const compiled = new Module(import.meta.filename);
compiled.filename = import.meta.filename;
compiled.paths = Module._nodeModulePaths(process.cwd());
compiled._compile(bundle.outputFiles[0].text, import.meta.filename);
const { mergeMinute, subscribeCandles } = compiled.exports;

test('agrega candles de minuto e recusa lacunas e dados inválidos', () => {
  const last = { time: 1704096000, open: 100, high: 110, low: 90, close: 105 };
  const minute = { tick: (last.time + 60) * 1000, open: 105, high: 112, low: 101, close: 111 };
  assert.deepEqual(mergeMinute(last, minute, '1D'), { ...last, high: 112, close: 111 });
  const nextDay = { ...minute, tick: (last.time + 86400) * 1000 };
  assert.deepEqual(mergeMinute(last, nextDay, '1D'), { time: last.time + 86400, open: 105, high: 112, low: 101, close: 111 });
  assert.equal(mergeMinute(last, { ...nextDay, tick: nextDay.tick + 60000 }, '1D'), null);
  assert.equal(mergeMinute(last, { ...minute, high: 1 }, '1D'), null);
});

test('agrupa minutos em intervalos de oito horas alinhados em UTC', () => {
  const time = 1704067200;
  const last = { time, open: 100, high: 110, low: 90, close: 105 };
  const minute = { tick: (time + 60) * 1000, open: 105, high: 112, low: 101, close: 111 };
  assert.deepEqual(mergeMinute(last, minute, '8H'), { ...last, high: 112, close: 111 });
  assert.deepEqual(mergeMinute(last, { ...minute, tick: (time + 28800) * 1000 }, '8H'), { time: time + 28800, open: 105, high: 112, low: 101, close: 111 });
});

test('assina canal público, responde heartbeat e trata desconexão', () => {
  const instances = [];
  const sent = [];
  const statuses = [];
  let reconnected = 0;
  let candleCount = 0;
  globalThis.window = { setInterval, clearInterval };
  globalThis.WebSocket = class {
    constructor(url) { assert.equal(url, 'wss://www.deribit.com/ws/api/v2'); instances.push(this); }
    send(value) { sent.push(JSON.parse(value)); }
    close() { this.onclose?.(); }
  };
  const stop = subscribeCandles({ onCandle: () => { candleCount++; return true; }, onStatus: value => statuses.push(value), onReconnect: () => reconnected++ });
  const instance = instances[0];
  instance.onopen();
  assert.equal(sent[0].method, 'public/set_heartbeat');
  assert.deepEqual(sent[1].params.channels, ['chart.trades.BTC-PERPETUAL.1']);
  instance.onmessage({ data: JSON.stringify({ method: 'heartbeat', params: { type: 'test_request' } }) });
  assert.equal(sent[2].method, 'public/test');
  instance.onmessage({ data: JSON.stringify({ method: 'subscription', params: { channel: 'chart.trades.BTC-PERPETUAL.1', data: { tick: Math.floor(Date.now() / 60000) * 60000 } } }) });
  assert.equal(candleCount, 1);
  assert.equal(statuses.at(-1), 'live');
  instance.onclose();
  assert.equal(statuses.at(-1), 'offline');
  assert.equal(reconnected, 1);
  stop();
});
