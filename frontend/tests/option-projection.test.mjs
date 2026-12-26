import test from 'node:test';
import assert from 'node:assert/strict';
import { build } from 'esbuild';
import { Buffer } from 'node:buffer';

const bundle = await build({ entryPoints: ['src/optionPoints.ts'], bundle: true, write: false, platform: 'node', format: 'esm' });
const { restoreOptionPoints, validateProjectionResult } = await import(`data:text/javascript;base64,${Buffer.from(bundle.outputFiles[0].text).toString('base64')}`);
const contract = { instrument_name: 'BTC-1FEB30-50000-C', option_type: 'call', strike: 50000, quote_currency: 'BTC' };
const reference = { time: 1800000000, index: 50000, perpetual: 50500, forward: 51000, iv_decimal: 0.6, basis: 0.01,
  scenario_index: 54000, scenario_forward: 54100, summary_timestamp: 1800000000000, ticker_timestamp: 1800000000000, contract_size: 1 };
const projected = { ...contract, state: 'ok', expiration_timestamp: 1900000000000, estimate_btc: 0.123456, reason: null, reference };
const result = { model_version: 1, time: 1800100000, price: 55000, contracts: [projected] };

test('resposta de cenário exige identidade, resultado e referências válidos', () => {
  assert.deepEqual(validateProjectionResult(result, result.time, result.price, [contract.instrument_name]), result);
  for (const invalid of [{ ...result, time: result.time + 1 }, { ...result, contracts: [projected, projected] },
    { ...result, contracts: [{ ...projected, estimate_btc: NaN }] },
    { ...result, contracts: [{ ...projected, reference: { ...reference, iv_decimal: 60 } }] }]) {
    assert.throws(() => validateProjectionResult(invalid, result.time, result.price, [contract.instrument_name]));
  }
});

test('migração conserva históricos, congela estimativas e encerra carregamentos interrompidos', () => {
  const base = { id: 'point', time: result.time, price: result.price, resolution: '1H', placement: 'above' };
  const historical = restoreOptionPoints([{ ...base, candleEdge: 50000, contracts: [{ ...contract, state: 'ok', high: 0.2, low: 0.1 }] }]);
  assert.equal(historical[0].kind, 'historical');
  assert.equal(historical[0].contracts[0].state, 'loading');
  const saved = { ...base, kind: 'projection', model_version: 1, contracts: [projected] };
  assert.deepEqual(restoreOptionPoints([saved]), [saved]);
  const interrupted = restoreOptionPoints([{ ...saved, contracts: [{ ...projected, state: 'loading', estimate_btc: null, reference: null }] }]);
  assert.equal(interrupted[0].contracts[0].state, 'error');
  assert.equal(restoreOptionPoints([{ ...saved, price: Infinity }]).length, 0);
  assert.equal(restoreOptionPoints([saved, saved]).length, 1);
});
