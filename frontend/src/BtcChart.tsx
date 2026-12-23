import { useEffect, useRef, useState } from 'react';
import { CandlestickSeries, ColorType, createChart, CrosshairMode, TickMarkType, type CandlestickData, type ISeriesApi, type Time, type UTCTimestamp } from 'lightweight-charts';
import type { Drawing, DrawingTool } from './api';

const priceFormatter = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 0 });

type Anchor = { time: number; price: number };
type Projection = { tool: DrawingTool; x1: number; y1: number; x2: number; y2: number; width: number; height: number; change: number | null };
type Props = { data: CandlestickData<UTCTimestamp>[]; resolution: string; timeZone: string; onOlder: () => void; drawingTool: DrawingTool | null; onDrawingComplete: () => void; drawings: Drawing[]; onDrawingsChange: (drawings: Drawing[]) => void };

export default function BtcChart({ data, resolution, timeZone, onOlder, drawingTool, onDrawingComplete, drawings, onDrawingsChange }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const toolRef = useRef(drawingTool);
  const completeRef = useRef(onDrawingComplete);
  const draft = useRef<Anchor | null>(null);
  const drawingsRef = useRef(drawings);
  const onDrawingsChangeRef = useRef(onDrawingsChange);
  const dataForDrawings = useRef(data);
  const [projected, setProjected] = useState<Projection[]>([]);
  toolRef.current = drawingTool;
  drawingsRef.current = drawings;
  onDrawingsChangeRef.current = onDrawingsChange;
  completeRef.current = onDrawingComplete;
  dataForDrawings.current = data;
  useEffect(() => { draft.current = null; }, [drawingTool]);
  useEffect(() => {
    const cancel = (event: KeyboardEvent) => { if (event.key === 'Escape' && toolRef.current) { draft.current = null; completeRef.current(); } };
    window.addEventListener('keydown', cancel);
    return () => window.removeEventListener('keydown', cancel);
  }, []);
  const chartRef = useRef<ReturnType<typeof createChart> | null>(null);
  const seriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null);
  const onOlderRef = useRef(onOlder);
  const previous = useRef<{ resolution: string; first: number; length: number; firstItem?: CandlestickData<UTCTimestamp>; lastItem?: CandlestickData<UTCTimestamp>; penultimateItem?: CandlestickData<UTCTimestamp> }>({ resolution: '', first: 0, length: 0 });
  onOlderRef.current = onOlder;

  useEffect(() => {
    if (!container.current) return;
    const element = container.current;
    const chart = createChart(element, {
      autoSize: true,
      crosshair: { mode: CrosshairMode.Normal },
      layout: { background: { type: ColorType.Solid, color: '#0c1016' }, textColor: '#8e9aaa', attributionLogo: true },
      grid: { vertLines: { color: '#151d28' }, horzLines: { color: '#151d28' } },
      rightPriceScale: { borderColor: '#26303d' },
      timeScale: { borderColor: '#26303d', timeVisible: true },
      localization: { locale: 'pt-BR', priceFormatter: (price: number) => priceFormatter.format(price) },
    });
    const series = chart.addSeries(CandlestickSeries, { upColor: '#26a69a', downColor: '#ef5350', borderVisible: false, wickUpColor: '#26a69a', wickDownColor: '#ef5350' });
    chartRef.current = chart;
    seriesRef.current = series;
    let altPressed = false;
    const setAltPressed = (pressed: boolean) => {
      if (pressed === altPressed) return;
      altPressed = pressed;
      chart.applyOptions({ crosshair: { mode: pressed ? CrosshairMode.Magnet : CrosshairMode.Normal } });
    };
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === 'Alt') setAltPressed(true); };
    const onKeyUp = (event: KeyboardEvent) => { if (event.key === 'Alt') setAltPressed(false); };
    const onPointerMove = (event: PointerEvent) => setAltPressed(event.altKey);
    const onBlur = () => setAltPressed(false);
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    window.addEventListener('blur', onBlur);
    element.addEventListener('pointermove', onPointerMove);
    const onRange = () => {
      const range = chart.timeScale().getVisibleLogicalRange();
      if (range && range.from < 250) onOlderRef.current();
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);
    const onClick: Parameters<typeof chart.subscribeClick>[0] = (event) => {
      const tool = toolRef.current;
      if (!tool || !event.point) return;
      const { width, height } = chart.paneSize();
      if (event.point.x < 0 || event.point.x >= width || event.point.y < 0 || event.point.y >= height) return;
      const candles = dataForDrawings.current;
      let time: number | null = typeof event.time === 'number' ? event.time : null;
      if (time === null && candles.length >= 2) {
        const logical = chart.timeScale().coordinateToLogical(event.point.x);
        if (logical !== null) {
          const index = Math.round(logical);
          const left = Math.max(0, Math.min(index, candles.length - 2));
          time = candles[left].time + (index - left) * (candles[left + 1].time - candles[left].time);
        }
      }
      const price = series.coordinateToPrice(event.point.y);
      if (time === null || price === null || !Number.isFinite(price) || price <= 0) return;
      const anchor = { time, price };
      if (tool !== 'horizontal' && !draft.current) { draft.current = anchor; return; }
      const next = [...drawingsRef.current, { tool, first: draft.current ?? anchor, second: anchor }];
      drawingsRef.current = next;
      onDrawingsChangeRef.current(next);
      draft.current = null;
      completeRef.current();
    };
    chart.subscribeClick(onClick);
    let frame: number;
    let previousProjection = '';
    const project = () => {
      const candles = dataForDrawings.current;
      const timeCoordinate = (time: number) => {
        if (candles.length < 2) return null;
        let low = 0, high = candles.length - 1;
        while (low < high) { const mid = Math.floor((low + high) / 2); if (candles[mid].time < time) low = mid + 1; else high = mid; }
        const right = Math.max(1, low), left = right - 1;
        const logical = left + (time - candles[left].time) / (candles[right].time - candles[left].time);
        return chart.timeScale().logicalToCoordinate(logical as import('lightweight-charts').Logical);
      };
      const next: Projection[] = [];
      if (drawingsRef.current.length && candles.length > 1) {
        const { width, height } = chart.paneSize();
        for (const item of drawingsRef.current) {
          const x1 = timeCoordinate(item.first.time), x2 = timeCoordinate(item.second.time);
          const y1 = series.priceToCoordinate(item.first.price), y2 = series.priceToCoordinate(item.second.price);
          if (x1 === null || x2 === null || y1 === null || y2 === null) continue;
          next.push({ tool: item.tool, x1, y1, x2, y2, width, height, change: item.first.price ? (item.second.price / item.first.price - 1) * 100 : null });
        }
      }
      const serialized = JSON.stringify(next);
      if (serialized !== previousProjection) { previousProjection = serialized; setProjected(next); }
      frame = window.requestAnimationFrame(project);
    };
    frame = window.requestAnimationFrame(project);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
      window.removeEventListener('blur', onBlur);
      element.removeEventListener('pointermove', onPointerMove);
      window.cancelAnimationFrame(frame);
      chart.unsubscribeClick(onClick);
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange);
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
      previous.current = { resolution: '', first: 0, length: 0 };
    };
  }, []);

  useEffect(() => {
    chartRef.current?.applyOptions({
      localization: { timeFormatter: (time: Time) => typeof time === 'number' ? new Intl.DateTimeFormat('pt-BR', { timeZone, dateStyle: 'short', timeStyle: 'short' }).format(new Date(time * 1000)) : String(time) },
      timeScale: { tickMarkFormatter: (time: Time, type: TickMarkType) => {
        if (typeof time !== 'number') return null;
        const options: Intl.DateTimeFormatOptions = type === TickMarkType.Year ? { year: 'numeric' } : type === TickMarkType.Month ? { month: 'short' } : type === TickMarkType.DayOfMonth ? { day: '2-digit', month: '2-digit' } : { hour: '2-digit', minute: '2-digit', ...(type === TickMarkType.TimeWithSeconds ? { second: '2-digit' } : {}) };
        return new Intl.DateTimeFormat('pt-BR', { timeZone, ...options }).format(new Date(time * 1000));
      } },
    });
  }, [timeZone]);

  useEffect(() => {
    const chart = chartRef.current;
    const series = seriesRef.current;
    if (!chart || !series || !data.length) return;
    const old = previous.current;
    const range = chart.timeScale().getVisibleLogicalRange();
    const isPrepend = old.resolution === resolution && data[0].time !== old.first && data.length > old.length;
    const last = data[data.length - 1];
    const incremental = old.resolution === resolution && old.length > 1 && data[0] === old.firstItem && (
      (data.length === old.length && data[data.length - 2] === old.penultimateItem && last.time === old.lastItem?.time) ||
      (data.length === old.length + 1 && !!old.lastItem && data[data.length - 2] === old.lastItem && last.time > old.lastItem.time)
    );
    previous.current = { resolution, first: data[0].time, length: data.length, firstItem: data[0], lastItem: last, penultimateItem: data[data.length - 2] };
    if (incremental) series.update(last);
    else series.setData(data);
    if (isPrepend && range) {
      const added = data.length - old.length;
      chart.timeScale().setVisibleLogicalRange({ from: range.from + added, to: range.to + added });
    } else if (old.resolution !== resolution || !old.length) {
      chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, data.length - 100), to: data.length + 5 });
    }
  }, [data, resolution]);

  return <div className="chart" aria-label="Gráfico de candles BTC perpetual">
    <div className={`chart-inner${drawingTool ? ' drawing-active' : ''}`} ref={container} />
    <svg className="drawing-layer" aria-hidden="true">
      {projected.map((item, index) => <g key={index} stroke="#7db5ff" strokeWidth="1.5" clipPath={`url(#drawing-clip-${index})`}>
        <clipPath id={`drawing-clip-${index}`}><rect x="0" y="0" width={item.width} height={item.height} /></clipPath>
        {item.tool === 'trend' && <line x1={item.x1} y1={item.y1} x2={item.x2} y2={item.y2} />}
        {item.tool === 'horizontal' && <line x1={0} y1={item.y1} x2={item.width} y2={item.y1} />}
        {item.tool === 'rectangle' && <><rect x={Math.min(item.x1, item.x2)} y={Math.min(item.y1, item.y2)} width={Math.abs(item.x2 - item.x1)} height={Math.abs(item.y2 - item.y1)} fill="#7db5ff" fillOpacity="0.12" /><text x={Math.min(item.x1, item.x2) + 4} y={Math.min(item.y1, item.y2) + 14} stroke="none">{item.change === null ? '—' : `${item.change >= 0 ? '+' : ''}${item.change.toFixed(2)}%`}</text></>}
        {item.tool === 'fibonacci' && [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1].map(level => { const y = item.y1 + (item.y2 - item.y1) * level; return <g key={level}><line x1={Math.min(item.x1, item.x2)} y1={y} x2={Math.max(item.x1, item.x2)} y2={y} /><text x={Math.min(item.x1, item.x2) + 3} y={y - 3} stroke="none">{(level * 100).toFixed(1)}%</text></g>; })}
      </g>)}
    </svg>
  </div>;
}
