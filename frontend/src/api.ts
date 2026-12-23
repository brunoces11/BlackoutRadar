import type { CandlestickData, UTCTimestamp } from 'lightweight-charts';

export type Resolution = '15M' | '30M' | '1H' | '2H' | '4H' | '12H' | '1D' | '1W';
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
