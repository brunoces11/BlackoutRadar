import type { CandlestickData, UTCTimestamp } from 'lightweight-charts';
import { validateProjectionResult, type OptionPoint, type ProjectionResult } from './optionPoints';

export type Resolution = '15M' | '30M' | '1H' | '2H' | '4H' | '8H' | '12H' | '1D' | '1W';
const resolutionSeconds: Record<Resolution, number> = { '15M': 900, '30M': 1800, '1H': 3600, '2H': 7200, '4H': 14400, '8H': 28800, '12H': 43200, '1D': 86400, '1W': 604800 };
export function optionCandleEnd(start: number, resolution: string): number | null {
  return Object.prototype.hasOwnProperty.call(resolutionSeconds, resolution) && Number.isFinite(start) ? start + resolutionSeconds[resolution as Resolution] : null;
}
export type TimeZone = 'UTC' | 'America/Sao_Paulo';
export type DrawingTool = 'trend' | 'horizontal' | 'rectangle' | 'fibonacci';
export type Drawing = { id: string; tool: DrawingTool; first: { time: number; price: number }; second: { time: number; price: number }; color: string; opacity: number; line_width: number; line_style: 'solid' | 'dashed' | 'dotted' | 'long-dashed' };
export type OptionSession = { selectedStrikes: Record<string, string[]>; compactDates: string[]; markingOptions: boolean; optionPoints: OptionPoint[]; openExpiry: string | null };
export type Layout = { schema_version: 1 | 2; id: 'default'; revision: number; resolution: Resolution; time_zone: TimeZone; drawings: Drawing[]; options?: OptionSession | null };
export type OptionInstrument = { instrument_name: string; expiration_timestamp: number; strike: number; option_type: 'call' | 'put'; settlement_currency: 'BTC' | 'USDC'; quote_currency: string };
export type OptionSummary = { instrument_name: string; bid_price: number | null; ask_price: number | null; creation_timestamp: number };
export type OptionCandle = { instrument_name: string; start: number; end: number; status: 'ok' | 'no_data'; high: number | null; low: number | null };

export async function optionProjection(instruments: string[], time: number, price: number, signal: AbortSignal): Promise<ProjectionResult> {
  const response = await fetch('/api/opcoes/projecao', { method: 'POST', signal,
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ instrumentos: instruments, instante: time, preco_btc: price }) });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === 'string' ? body.detail : 'Não foi possível obter a projeção; verifique a data e a conexão.');
  }
  return validateProjectionResult(await response.json(), time, price, instruments);
}

export async function optionCatalog(signal: AbortSignal): Promise<OptionInstrument[]> {
  const response = await fetch('/api/opcoes/catalogo', { signal });
  if (!response.ok) throw new Error('Não foi possível carregar os vencimentos das opções.');
  const result = await response.json() as { instrumentos: OptionInstrument[] };
  return result.instrumentos;
}

export async function optionSummaries(currency: 'BTC' | 'USDC', signal: AbortSignal): Promise<OptionSummary[]> {
  const response = await fetch(`/api/opcoes/resumos?moeda=${currency}`, { signal });
  if (!response.ok) throw new Error(`Não foi possível carregar bid/ask de ${currency}.`);
  const result = await response.json() as { resumos: OptionSummary[] };
  return result.resumos;
}

const optionCandleCache = new Map<string, Promise<OptionCandle>>();
const optionCandleRequests = new Map<string, Promise<OptionCandle>>();
const optionCandleQueue: Array<() => Promise<void>> = [];
let activeOptionCandleRequests = 0;
function pumpOptionCandleQueue() {
  while (activeOptionCandleRequests < 5 && optionCandleQueue.length) {
    activeOptionCandleRequests += 1;
    const task = optionCandleQueue.shift()!;
    void task().finally(() => { activeOptionCandleRequests -= 1; pumpOptionCandleQueue(); });
  }
}
export function optionCandle(instrument: string, instant: number, resolution: string): Promise<OptionCandle> {
  const end = optionCandleEnd(instant, resolution);
  if (end === null) return Promise.reject(new Error('Período do candle inválido'));
  const key = `${instrument}|${instant}|${resolution}`;
  const old = optionCandleCache.get(key);
  if (old) return old;
  const pending = optionCandleRequests.get(key);
  if (pending) return pending;
  const params = new URLSearchParams({ instrumento: instrument, inicio: String(instant), resolucao: resolution });
  const request = new Promise<OptionCandle>((resolve, reject) => {
    optionCandleQueue.push(async () => {
      try {
        const response = await fetch(`/api/opcoes/candle?${params}`);
        if (!response.ok) throw new Error('Máxima/mínima indisponível');
        const result = await response.json() as OptionCandle;
        if (result.instrument_name !== instrument || result.start !== instant || result.end !== end || !['ok', 'no_data'].includes(result.status)) throw new Error('Intervalo da opção incompatível');
        resolve(result);
      } catch (error) { reject(error); }
    });
    pumpOptionCandleQueue();
  }).then(result => {
    if (result.end <= Math.floor(Date.now() / 1000)) {
      optionCandleCache.set(key, Promise.resolve(result));
      if (optionCandleCache.size > 500) optionCandleCache.delete(optionCandleCache.keys().next().value!);
    }
    return result;
  }).finally(() => { optionCandleRequests.delete(key); });
  optionCandleRequests.set(key, request);
  return request;
}

export async function getLayout(signal: AbortSignal): Promise<Layout> {
  const response = await fetch('/api/layout', { signal });
  if (!response.ok) throw new Error('Não foi possível carregar o layout.');
  return response.json() as Promise<Layout>;
}

export async function putLayout(layout: Layout): Promise<Layout> {
  const response = await fetch('/api/layout', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(layout) });
  if (response.status === 409) throw new DataChanged('O layout foi alterado em outra sessão. Recarregue após preservar suas alterações.');
  if (!response.ok) throw new Error('Não foi possível salvar o layout. Tentaremos novamente.');
  return response.json() as Promise<Layout>;
}
export interface Page {
  candles: CandlestickData<UTCTimestamp>[];
  version: string;
  resolution: Resolution;
  source: string;
  first_time: number | null;
  last_closed_end: number;
  as_of?: number;
  incomplete_excluded: boolean;
  next_before: number | null;
}
export class DataChanged extends Error {}

export async function candles(resolution: Resolution, signal: AbortSignal, before?: number, version?: string): Promise<Page> {
  const params = new URLSearchParams({ resolution, limit: '2000' });
  if (before !== undefined) params.set('before', String(before));
  if (version !== undefined) params.set('version', version);
  const endpoint = version && !version.startsWith('deribit:') ? 'candles' : 'live-candles';
  const response = await fetch(`/api/${endpoint}?${params}`, { signal });
  if (response.status === 409) throw new DataChanged('Histórico atualizado. Recarregue o gráfico.');
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === 'string' ? body.detail : 'Não foi possível carregar os dados.');
  }
  return response.json() as Promise<Page>;
}

export async function localCandles(resolution: Resolution, signal: AbortSignal): Promise<Page> {
  const params = new URLSearchParams({ resolution, limit: '2000' });
  const response = await fetch(`/api/candles?${params}`, { signal });
  if (!response.ok) throw new Error('Histórico local indisponível.');
  return response.json() as Promise<Page>;
}
