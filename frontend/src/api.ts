import type { CandlestickData, UTCTimestamp } from 'lightweight-charts';

export type Resolution = '15M' | '30M' | '1H' | '2H' | '4H' | '8H' | '12H' | '1D' | '1W';
export type TimeZone = 'UTC' | 'America/Sao_Paulo';
export type DrawingTool = 'trend' | 'horizontal' | 'rectangle' | 'fibonacci';
export type Drawing = { id: string; tool: DrawingTool; first: { time: number; price: number }; second: { time: number; price: number }; color: string; opacity: number; line_width: number; line_style: 'solid' | 'dashed' | 'dotted' | 'long-dashed' };
export type Layout = { schema_version: 1 | 2; id: 'default'; revision: number; resolution: Resolution; time_zone: TimeZone; drawings: Drawing[] };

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
