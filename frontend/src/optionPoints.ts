import type { Resolution } from './api';

type Contract = { instrument_name: string; option_type: 'call' | 'put'; strike: number; quote_currency: string };
export type HistoricalContract = Contract & { state: 'loading' | 'ok' | 'no_data' | 'error'; high: number | null; low: number | null; candle_version?: 1 };
export type ScenarioReference = {
  time: number; index: number; perpetual: number; forward: number; iv_decimal: number; basis: number;
  scenario_index: number; scenario_forward: number; summary_timestamp: number; ticker_timestamp: number;
  underlying_index?: string | null; contract_size: number; current_mark_btc?: number | null;
};
export type ProjectionContract = Contract & {
  expiration_timestamp?: number; state: 'loading' | 'ok' | 'unavailable' | 'unsupported' | 'out_of_range' | 'error';
  estimate_btc: number | null; reason: string | null; reference: ScenarioReference | null;
};
type Anchor = { time: number; price: number; placement: 'above' | 'below' };
export type OptionPointDraft = (Anchor & { kind: 'historical'; candleEdge: number }) | (Anchor & { kind: 'projection' });
export type HistoricalPoint = Anchor & { kind: 'historical'; id: string; resolution: Resolution; candleEdge: number; contracts: HistoricalContract[] };
export type ProjectionPoint = Anchor & { kind: 'projection'; id: string; resolution: Resolution; model_version: 1; contracts: ProjectionContract[] };
export type OptionPoint = HistoricalPoint | ProjectionPoint;
export type ProjectionResult = { time: number; price: number; model_version: 1; contracts: ProjectionContract[] };

const resolutions = new Set(['15M', '30M', '1H', '2H', '4H', '8H', '12H', '1D', '1W']);
const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);
const positive = (value: unknown): value is number => finite(value) && value > 0;
const nonnegative = (value: unknown): value is number => finite(value) && value >= 0;
const record = (value: unknown): value is Record<string, unknown> => Boolean(value) && typeof value === 'object' && !Array.isArray(value);
const contractValid = (row: unknown): row is Contract & Record<string, unknown> => record(row) && typeof row.instrument_name === 'string'
  && row.instrument_name.length <= 100 && /^BTC(?:_USDC)?-\d{1,2}[A-Z]{3}\d{2}-\d+(?:[d.]\d+)?-[PC]$/.test(row.instrument_name)
  && (row.option_type === 'put' || row.option_type === 'call') && positive(row.strike)
  && (row.quote_currency === 'BTC' || row.quote_currency === 'USDC');
const referenceValid = (value: unknown): value is ScenarioReference => record(value)
  && ['time', 'index', 'perpetual', 'forward', 'scenario_index', 'scenario_forward', 'summary_timestamp', 'ticker_timestamp'].every(key => positive(value[key]))
  && nonnegative(value.iv_decimal) && value.iv_decimal <= 10 && finite(value.basis) && value.contract_size === 1
  && (value.current_mark_btc === undefined || value.current_mark_btc === null || nonnegative(value.current_mark_btc));

export function validateProjectionResult(value: unknown, time: number, price: number, names: string[]): ProjectionResult {
  if (!record(value) || value.time !== time || value.price !== price || value.model_version !== 1 || !Array.isArray(value.contracts)
    || value.contracts.length !== names.length) throw new Error('Resposta de projeção incompatível');
  const expected = new Set(names);
  for (const row of value.contracts) {
    if (!record(row) || typeof row.instrument_name !== 'string' || !expected.delete(row.instrument_name)
      || !['ok', 'unavailable', 'unsupported', 'out_of_range'].includes(String(row.state))
      || (row.reason !== null && typeof row.reason !== 'string')) throw new Error('Contrato da projeção incompatível');
    if (row.state === 'ok' && (!contractValid(row) || row.quote_currency !== 'BTC' || !positive(row.expiration_timestamp)
      || row.expiration_timestamp <= time * 1000 || !nonnegative(row.estimate_btc) || !referenceValid(row.reference)
      || row.reference.time >= time)) {
      throw new Error('Estimativa ou referência inválida');
    }
    if (row.state !== 'ok' && (row.estimate_btc !== null || row.reference !== null)) throw new Error('Estado de projeção inválido');
  }
  return value as unknown as ProjectionResult;
}

export function restoreOptionPoints(value: unknown): OptionPoint[] {
  if (!Array.isArray(value)) return [];
  const ids = new Set<string>();
  return value.flatMap((point): OptionPoint[] => {
    if (!record(point) || typeof point.id !== 'string' || ids.has(point.id) || !positive(point.time) || !positive(point.price)
      || typeof point.resolution !== 'string' || !resolutions.has(point.resolution)
      || !['above', 'below'].includes(String(point.placement)) || !Array.isArray(point.contracts)
      || !point.contracts.length || !point.contracts.every(contractValid)
      || new Set(point.contracts.map(row => row.instrument_name)).size !== point.contracts.length) return [];
    ids.add(point.id);
    const anchor = { id: point.id, time: point.time, price: point.price, resolution: point.resolution as Resolution, placement: point.placement as 'above' | 'below' };
    if (point.kind === 'projection') {
      if (point.model_version !== 1) return [];
      const names = point.contracts.map(row => row.instrument_name);
      const contracts: ProjectionContract[] = point.contracts.map(row => {
        if (row.state === 'error' && typeof row.reason === 'string' && row.estimate_btc === null && row.reference === null) return row as ProjectionContract;
        try {
          validateProjectionResult({ time: point.time, price: point.price, model_version: 1, contracts: [row] }, point.time as number, point.price as number, [row.instrument_name]);
          return row as ProjectionContract;
        } catch {
          return { ...row, state: 'error', estimate_btc: null, reference: null, reason: 'Projeção interrompida ou inválida; adicione um novo ponto para calcular.' };
        }
      });
      if (names.length > 100) return [];
      return [{ ...anchor, kind: 'projection', model_version: 1, contracts }];
    }
    if ((point.kind !== undefined && point.kind !== 'historical') || !finite(point.candleEdge)) return [];
    const contracts: HistoricalContract[] = point.contracts.map(row => {
      const saved = row as HistoricalContract;
      const valid = saved.candle_version === 1 && (saved.state === 'no_data' || saved.state === 'ok'
        && nonnegative(saved.high) && nonnegative(saved.low) && saved.high >= saved.low);
      return { ...saved, quote_currency: saved.instrument_name.startsWith('BTC_USDC-') ? 'USDC' : 'BTC',
        state: valid ? saved.state : 'loading', high: valid ? saved.high : null, low: valid ? saved.low : null };
    });
    return [{ ...anchor, kind: 'historical', candleEdge: point.candleEdge, contracts }];
  });
}
