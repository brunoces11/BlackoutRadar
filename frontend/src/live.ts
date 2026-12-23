import type { CandlestickData, UTCTimestamp } from 'lightweight-charts';
import type { Resolution } from './api';

export const BUCKETS: Record<Resolution, [number, number]> = {
  '15M': [900, 0], '30M': [1800, 0], '1H': [3600, 0], '2H': [7200, 0],
  '4H': [14400, 0], '8H': [28800, 0], '12H': [43200, 0], '1D': [86400, 28800], '1W': [604800, 374400],
};
type Candle = CandlestickData<UTCTimestamp>;
export type Minute = { tick: number; open: number; high: number; low: number; close: number };
type Callbacks = { onCandle: (candle: Minute) => boolean; onStatus: (status: 'waiting' | 'live' | 'offline') => void; onReconnect: () => void };

export function mergeMinute(last: Candle, data: Minute, resolution: Resolution): Candle | null {
  const values = [data.open, data.high, data.low, data.close];
  if (!Number.isSafeInteger(data.tick) || data.tick % 60000 !== 0 ||
      values.some(value => typeof value !== 'number' || !Number.isFinite(value) || value <= 0) ||
      data.low > Math.min(data.open, data.close) || data.high < Math.max(data.open, data.close)) return null;
  const minute = data.tick / 1000;
  const [step, offset] = BUCKETS[resolution];
  const bucket = Math.floor((minute - offset) / step) * step + offset;
  if (bucket < last.time || bucket > last.time + step) return null;
  if (bucket > last.time) {
    // Se perdemos o início do candle novo, a carga inicial deve ser refeita.
    if (minute !== bucket) return null;
    return { time: bucket as UTCTimestamp, open: data.open, high: data.high, low: data.low, close: data.close };
  }
  return { ...last, high: Math.max(last.high, data.high), low: Math.min(last.low, data.low), close: data.close };
}

export function subscribeCandles(callbacks: Callbacks): () => void {
  const channel = 'chart.trades.BTC-PERPETUAL.1';
  let closed = false;
  let receivedAt = 0;
  let subscribedAt = 0;
  const createdAt = Date.now();
  const socket = new WebSocket('wss://www.deribit.com/ws/api/v2');
  const send = (id: number, method: string, params: object = {}) => socket.send(JSON.stringify({ jsonrpc: '2.0', id, method, params }));
  callbacks.onStatus('waiting');
  socket.onopen = () => {
    subscribedAt = Date.now();
    send(1, 'public/set_heartbeat', { interval: 30 });
    send(2, 'public/subscribe', { channels: [channel] });
  };
  socket.onmessage = (event) => {
    try {
      const message = JSON.parse(String(event.data));
      if (message.error) { socket.close(); return; }
      if (message.method === 'heartbeat' && message.params?.type === 'test_request') {
        send(3, 'public/test');
        return;
      }
      if (message.method !== 'subscription' || message.params?.channel !== channel) return;
      const data = message.params.data as Minute;
      if (!data || typeof data.tick !== 'number' || Math.abs(Date.now() - data.tick) > 120000 || !callbacks.onCandle(data)) {
        socket.close();
        return;
      }
      receivedAt = Date.now();
      callbacks.onStatus('live');
    } catch { socket.close(); }
  };
  const timer = window.setInterval(() => {
    const last = receivedAt || subscribedAt || createdAt;
    if (last && Date.now() - last > 30000) socket.close();
  }, 5000);
  socket.onerror = () => socket.close();
  socket.onclose = () => {
    window.clearInterval(timer);
    if (!closed) { callbacks.onStatus('offline'); callbacks.onReconnect(); }
  };
  return () => { closed = true; window.clearInterval(timer); socket.close(); };
}
