import { useEffect, useRef, useState } from 'react';
import { CandlestickSeries, LineSeries, ColorType, createChart, CrosshairMode, TickMarkType, type CandlestickData, type ISeriesApi, type Time, type UTCTimestamp } from 'lightweight-charts';
import type { Drawing, DrawingTool, Resolution } from './api';
import type { OptionPoint, OptionPointDraft } from './optionPoints';
import { BUCKETS } from './live';
import { formatBtc } from './formatBtc';

const priceFormatter = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 0 });
const optionPriceFormatter = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 8 });

type Anchor = { time: number; price: number };
type Projection = { id: string; tool: DrawingTool; x1: number; y1: number; x2: number; y2: number; width: number; height: number; change: number | null };
type Props = { onDeleteOptionPoint: (id: string) => void; markingOptions: boolean; optionPoints: OptionPoint[]; onOptionPoint: (point: OptionPointDraft) => void; data: CandlestickData<UTCTimestamp>[]; resolution: Resolution; timeZone: string; onOlder: () => void; drawingTool: DrawingTool | null; onDrawingComplete: () => void; drawings: Drawing[]; onDrawingsChange: (update: (drawings: Drawing[]) => Drawing[]) => void; selectedId: string | null; onSelect: (id: string | null) => void; historyAction?: number };

function timeCoordinate(scale: ReturnType<ReturnType<typeof createChart>['timeScale']>, candles: CandlestickData<UTCTimestamp>[], time: number, futureStep?: number): number | null {
  if (candles.length < 2) return null;
  let low = 0, high = candles.length - 1;
  while (low < high) { const mid = Math.floor((low + high) / 2); if (candles[mid].time < time) low = mid + 1; else high = mid; }
  const right = Math.max(1, low), left = right - 1;
  const last = candles[candles.length - 1];
  const logical = futureStep && time > last.time ? candles.length - 1 + (time - last.time) / futureStep
    : left + (time - candles[left].time) / (candles[right].time - candles[left].time);
  const index = Math.floor(logical), fraction = logical - index;
  const x = scale.logicalToCoordinate(index as import('lightweight-charts').Logical);
  if (x === null || fraction === 0) return x;
  const next = scale.logicalToCoordinate((index + 1) as import('lightweight-charts').Logical);
  return next === null ? null : x + fraction * (next - x);
}

export default function BtcChart({ onDeleteOptionPoint, markingOptions, optionPoints = [], onOptionPoint, data, resolution, timeZone, onOlder, drawingTool, onDrawingComplete, drawings, onDrawingsChange, selectedId, onSelect, historyAction }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const pointBoxes = useRef(new Map<string, HTMLDivElement>());
  const [spacePan, setSpacePan] = useState(false);
  const [panDragging, setPanDragging] = useState(false);
  const panGesture = useRef<{ pointer: number; x: number; y: number; width: number; height: number; time: { from: number; to: number }; price: { from: number; to: number } } | null>(null);
  const toolRef = useRef(drawingTool);
  const completeRef = useRef(onDrawingComplete);
  const draft = useRef<Anchor | null>(null);
  const [preview, setPreview] = useState<Drawing | null>(null);
  const [moving, setMoving] = useState<Drawing | null>(null);
  const movingRef = useRef<Drawing | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const gesture = useRef<{ pointer: number; startX: number; startY: number; original: Drawing; handle: string } | null>(null);
  const createGesture = useRef<{ pointer: number; x: number; y: number } | null>(null);
  const drawingsRef = useRef(drawings);
  const dataForDrawings = useRef(data);
  const resolutionRef = useRef(resolution);
  resolutionRef.current = resolution;
  const futureSeriesRef = useRef<ISeriesApi<'Line'> | null>(null);
  const futureEnd = useRef(0);
  const extendFuture = useRef<(to?: number) => void>(() => {});
  const lastPriceRange = useRef<{ from: number; to: number } | null>(null);
  const frozeFuturePrice = useRef(false);
  const [projected, setProjected] = useState<Projection[]>([]);
  const pointsRef = useRef(optionPoints);
  const [projectedPoints, setProjectedPoints] = useState<{ id: string; x: number; y: number; left: number; top: number }[]>([]);
  const [pointOrder, setPointOrder] = useState<Record<string, number>>({});
  pointsRef.current = optionPoints;
  toolRef.current = drawingTool;
  drawingsRef.current = drawings;
  completeRef.current = onDrawingComplete;
  dataForDrawings.current = data;
  useEffect(() => { draft.current = null; setPreview(null); createGesture.current = null; }, [drawingTool]);
  useEffect(() => { draft.current = null; setPreview(null); createGesture.current = null; gesture.current = null; movingRef.current = null; setMoving(null); }, [historyAction]);
  useEffect(() => {
    const down = (event: KeyboardEvent) => {
      if (event.code !== 'Space' || event.ctrlKey || event.altKey || event.metaKey) return;
      const target = event.target;
      if (target instanceof window.HTMLElement && (target.isContentEditable || target.closest('input, textarea, select, [contenteditable="true"], .option-point-content'))) return;
      event.preventDefault();
      setSpacePan(true);
    };
    const up = (event: KeyboardEvent) => { if (event.code === 'Space') setSpacePan(false); };
    const blur = () => { setSpacePan(false); panGesture.current = null; setPanDragging(false); };
    window.addEventListener('keydown', down);
    window.addEventListener('keyup', up);
    window.addEventListener('blur', blur);
    return () => { window.removeEventListener('keydown', down); window.removeEventListener('keyup', up); window.removeEventListener('blur', blur); };
  }, []);
  useEffect(() => {
    const cancel = (event: KeyboardEvent) => { if (event.key === 'Escape') { draft.current = null; setPreview(null); movingRef.current = null; setMoving(null); gesture.current = null; createGesture.current = null; if (toolRef.current) completeRef.current(); else onSelect(null); } };
    window.addEventListener('keydown', cancel);
    return () => window.removeEventListener('keydown', cancel);
  }, [onSelect]);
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
      layout: { background: { type: ColorType.Solid, color: '#0c1016' }, textColor: '#8e9aaa', attributionLogo: false },
      grid: { vertLines: { color: '#151d28' }, horzLines: { color: '#151d28' } },
      rightPriceScale: { borderColor: '#26303d' },
      timeScale: { borderColor: '#26303d', timeVisible: true },
      localization: { locale: 'pt-BR', priceFormatter: (price: number) => priceFormatter.format(price) },
    });
    const series = chart.addSeries(CandlestickSeries, { upColor: '#26a69a', downColor: '#ef5350', borderVisible: false, wickUpColor: '#26a69a', wickDownColor: '#ef5350' });
    // Only times: no prices or OHLC are manufactured for future navigation.
    const future = chart.addSeries(LineSeries, { visible: false, priceScaleId: 'future-time', lastValueVisible: false, priceLineVisible: false, autoscaleInfoProvider: () => null });
    futureSeriesRef.current = future;
    extendFuture.current = (to = 0) => {
      const candles = dataForDrawings.current;
      if (!candles.length) return;
      const last = candles[candles.length - 1].time;
      const step = BUCKETS[resolutionRef.current][0];
      // Bound allocation while allowing the time scale itself to keep scrolling.
      const needed = last + Math.min(100000, Math.max(512, Math.ceil(to - (candles.length - 1)) + 256)) * step;
      if (needed <= futureEnd.current) return;
      futureEnd.current = needed;
      const count = Math.ceil((needed - last) / step);
      future.setData(Array.from({ length: count }, (_, index) => ({ time: (last + (index + 1) * step) as UTCTimestamp })));
    };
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
      if (range) {
        extendFuture.current(range.to);
        const scale = chart.priceScale('right');
        if (range.from > dataForDrawings.current.length - 1 && lastPriceRange.current) {
          if (scale.options().autoScale) { frozeFuturePrice.current = true; scale.setAutoScale(false); scale.setVisibleRange(lastPriceRange.current); }
        } else if (frozeFuturePrice.current) { frozeFuturePrice.current = false; scale.setAutoScale(true); }
      }
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);
    let frame: number;
    let previousProjection = '';
    let previousPoints = '';
    const project = () => {
      const candles = dataForDrawings.current;
      const next: Projection[] = [];
      if (candles.length > 1) {
        const { width, height } = chart.paneSize();
        for (const item of drawingsRef.current) {
          const x1 = timeCoordinate(chart.timeScale(), candles, item.first.time), x2 = timeCoordinate(chart.timeScale(), candles, item.second.time);
          const y1 = series.priceToCoordinate(item.first.price), y2 = series.priceToCoordinate(item.second.price);
          if (x1 === null || x2 === null || y1 === null || y2 === null) continue;
          next.push({ id: item.id, tool: item.tool, x1, y1, x2, y2, width, height, change: item.first.price ? (item.second.price / item.first.price - 1) * 100 : null });
        }
      }
      const serialized = JSON.stringify(next);
      if (serialized !== previousProjection) { previousProjection = serialized; setProjected(next); }
      const pane = chart.paneSize();
      const priceRange = chart.priceScale('right').getVisibleRange();
      if (priceRange) lastPriceRange.current = priceRange;
      const points = pointsRef.current.flatMap(point => {
        const x = timeCoordinate(chart.timeScale(), candles, point.time, point.kind === 'projection' ? BUCKETS[resolutionRef.current][0] : undefined), y = series.priceToCoordinate(point.price);
        const edge = point.kind === 'projection' ? y : series.priceToCoordinate(point.candleEdge);
        if (x === null || y === null || edge === null || x < 0 || x >= pane.width || y < 0 || y >= pane.height) return [];
        const gap = Math.max(5, (point.placement === 'above' ? y - edge : edge - y) + 5);
        const box = pointBoxes.current.get(point.id);
        const width = box?.offsetWidth ?? 0, height = box?.offsetHeight ?? 0;
        const margin = 10;
        const left = Math.max(margin, Math.min(x - width / 2, pane.width - margin - width)) - x;
        const desiredTop = point.placement === 'above' ? y - gap - height : y + gap;
        const top = Math.max(margin, Math.min(desiredTop, pane.height - margin - height)) - y;
        return [{ id: point.id, x, y, left, top }];
      });
      const serializedPoints = JSON.stringify(points);
      if (serializedPoints !== previousPoints) { previousPoints = serializedPoints; setProjectedPoints(points); }
      frame = window.requestAnimationFrame(project);
    };
    frame = window.requestAnimationFrame(project);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
      window.removeEventListener('blur', onBlur);
      element.removeEventListener('pointermove', onPointerMove);
      window.cancelAnimationFrame(frame);
      chart.timeScale().unsubscribeVisibleLogicalRangeChange(onRange);
      chart.remove();
      chartRef.current = null;
      seriesRef.current = null;
      futureSeriesRef.current = null;
      futureEnd.current = 0;
      lastPriceRange.current = null;
      frozeFuturePrice.current = false;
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
    if (old.resolution !== resolution || !old.length) {
      futureEnd.current = 0;
      futureSeriesRef.current?.setData([]);
      if (frozeFuturePrice.current) chart.priceScale('right').setAutoScale(true);
      frozeFuturePrice.current = false;
    }
    if (incremental) series.update(last);
    else series.setData(data);
    // Rebuild the time-only suffix as real bars arrive; keep indices aligned.
    if (!incremental || old.lastItem?.time !== last.time) {
      futureEnd.current = 0;
      extendFuture.current(range?.to);
    }
    if (isPrepend && range) {
      const added = data.length - old.length;
      chart.timeScale().setVisibleLogicalRange({ from: range.from + added, to: range.to + added });
    } else if (old.resolution !== resolution || !old.length) {
      chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, data.length - 100), to: data.length + 5 });
    }
  }, [data, resolution]);

  const toAnchor = (event: React.PointerEvent<SVGSVGElement>): Anchor | null => {
    const chart = chartRef.current, series = seriesRef.current, svg = svgRef.current;
    if (!chart || !series || !svg) return null;
    const bounds = svg.getBoundingClientRect(), pane = chart.paneSize();
    const x = Math.max(0, Math.min(pane.width - 0.001, event.clientX - bounds.left));
    const y = Math.max(0, Math.min(pane.height - 0.001, event.clientY - bounds.top));
    const logical = chart.timeScale().coordinateToLogical(x), price = series.coordinateToPrice(y), candles = dataForDrawings.current;
    if (logical === null || price === null || price <= 0 || candles.length < 2) return null;
    const left = Math.max(0, Math.min(Math.floor(logical), candles.length - 2));
    const time = Math.round(candles[left].time + (logical - left) * (candles[left + 1].time - candles[left].time));
    return Number.isFinite(time) && Number.isFinite(price) ? { time, price } : null;
  };
  const placeOptionPoint = (event: React.PointerEvent<SVGRectElement>) => {
    if (event.button !== 0 || !chartRef.current || !seriesRef.current || !svgRef.current) return;
    const bounds = svgRef.current.getBoundingClientRect();
    const x = event.clientX - bounds.left, y = event.clientY - bounds.top;
    const logical = chartRef.current.timeScale().coordinateToLogical(x);
    const candles = dataForDrawings.current;
    if (logical === null || !Number.isFinite(logical) || !candles.length) return;
    const index = Math.max(0, Math.min(candles.length - 1, Math.round(logical)));
    event.preventDefault(); event.stopPropagation();
    const candle = candles[index];
    const convertedPrice = seriesRef.current.coordinateToPrice(y);
    const scale = chartRef.current.timeScale();
    const here = scale.logicalToCoordinate(logical), before = scale.logicalToCoordinate((logical - 1) as import('lightweight-charts').Logical);
    const fraction = here !== null && before !== null && here !== before ? logical + (x - here) / (here - before) : logical;
    const futureTime = candles[candles.length - 1].time + (fraction - (candles.length - 1)) * BUCKETS[resolution][0];
    if (fraction > candles.length - 1 && futureTime > Date.now() / 1000) {
      if (convertedPrice === null || !Number.isFinite(convertedPrice) || convertedPrice <= 0) return;
      onSelect(null);
      onOptionPoint({ kind: 'projection', time: Math.round(futureTime), price: convertedPrice, placement: y < chartRef.current.paneSize().height / 2 ? 'below' : 'above' });
      return;
    }
    if (fraction > candles.length - 0.5) return;
    const price = convertedPrice !== null && Number.isFinite(convertedPrice) && convertedPrice > 0 ? convertedPrice : (candle.high + candle.low) / 2;
    const placement = convertedPrice !== null && Number.isFinite(convertedPrice)
      ? (convertedPrice >= (candle.high + candle.low) / 2 ? 'above' : 'below')
      : (y <= chartRef.current.paneSize().height / 2 ? 'above' : 'below');
    onSelect(null);
    onOptionPoint({ kind: 'historical', time: candle.time, price, placement, candleEdge: placement === 'above' ? candle.high : candle.low });
  };
  const createDrawing = (tool: DrawingTool, first: Anchor, second: Anchor): Drawing => ({ id: crypto.randomUUID(), tool, first, second, color: '#7db5ff', opacity: 100, line_width: 1, line_style: 'solid' });
  const commit = (item: Drawing) => { onDrawingsChange(current => [...current, item]); draft.current = null; setPreview(null); completeRef.current(); };
  const updatePreview = (event: React.PointerEvent<SVGSVGElement>) => {
    const anchor = toAnchor(event), tool = toolRef.current;
    if (tool && anchor && (draft.current || tool === 'horizontal')) setPreview({ id: 'preview', tool, first: draft.current ?? anchor, second: anchor, color: '#7db5ff', opacity: 100, line_width: 1, line_style: 'solid' });
  };
  const startCreate = (event: React.PointerEvent<SVGSVGElement>) => {
    if (event.button !== 0 || !toolRef.current) return;
    const anchor = toAnchor(event); if (!anchor) return;
    event.stopPropagation(); event.preventDefault(); onSelect(null);
    if (toolRef.current === 'horizontal') { commit(createDrawing('horizontal', anchor, anchor)); return; }
    if (draft.current) { commit(createDrawing(toolRef.current, draft.current, anchor)); return; }
    draft.current = anchor; createGesture.current = { pointer: event.pointerId, x: event.clientX, y: event.clientY };
    event.currentTarget.setPointerCapture(event.pointerId); updatePreview(event);
  };
  const startMove = (event: React.PointerEvent<SVGElement>, item: Drawing, handle: string) => {
    if (event.button !== 0) return;
    event.stopPropagation(); event.preventDefault();
    if (toolRef.current) completeRef.current();
    draft.current = null; setPreview(null); onSelect(item.id);
    gesture.current = { pointer: event.pointerId, startX: event.clientX, startY: event.clientY, original: item, handle };
    svgRef.current?.setPointerCapture(event.pointerId);
  };
  const onMove = (event: React.PointerEvent<SVGSVGElement>) => {
    const active = gesture.current;
    if (!active) { updatePreview(event); return; }
    if (event.pointerId !== active.pointer) return;
    const chart = chartRef.current, series = seriesRef.current; if (!chart || !series) return;
    const candles = dataForDrawings.current; if (candles.length < 2) return;
    const scale = chart.timeScale();
    const shift = (anchor: Anchor, dx: number, dy: number): Anchor | null => {
      const x = timeCoordinate(scale, candles, anchor.time), y = series.priceToCoordinate(anchor.price);
      if (x === null || y === null) return null;
      const nextLogical = scale.coordinateToLogical(x + dx), price = series.coordinateToPrice(y + dy);
      if (nextLogical === null || price === null || price <= 0) return null;
      const index = Math.max(0, Math.min(Math.floor(nextLogical), candles.length - 2));
      const time = Math.round(candles[index].time + (nextLogical - index) * (candles[index + 1].time - candles[index].time));
      return Number.isFinite(time) && Number.isFinite(price) ? { time, price } : null;
    };
    const dx = event.clientX - active.startX, dy = event.clientY - active.startY, original = active.original;
    let first = original.first, second = original.second;
    if (active.handle === 'body') { first = shift(first, original.tool === 'horizontal' ? 0 : dx, dy) ?? first; second = shift(second, original.tool === 'horizontal' ? 0 : dx, dy) ?? second; }
    else if (active.handle === 'first') first = shift(first, dx, dy) ?? first;
    else if (active.handle === 'second') second = shift(second, dx, dy) ?? second;
    else { const a = shift(first, dx, dy), b = shift(second, dx, dy); if (a && b) { if (active.handle === 'top-right') { first = { ...first, price: a.price }; second = { ...second, time: b.time }; } else { first = { ...first, time: a.time }; second = { ...second, price: b.price }; } } }
    movingRef.current = { ...original, first, second };
    setMoving(movingRef.current);
  };
  const onUp = (event: React.PointerEvent<SVGSVGElement>) => {
    if (gesture.current?.pointer === event.pointerId) { const item = movingRef.current; gesture.current = null; movingRef.current = null; setMoving(null); if (item) onDrawingsChange(current => current.map(d => d.id === item.id ? { ...d, first: item.first, second: item.second } : d)); }
    const created = createGesture.current;
    if (created?.pointer === event.pointerId) { createGesture.current = null; const anchor = toAnchor(event); const tool = toolRef.current; if (anchor && draft.current && tool && (tool === 'rectangle' || tool === 'fibonacci') && Math.hypot(event.clientX - created.x, event.clientY - created.y) > 4) commit(createDrawing(tool, draft.current, anchor)); }
  };
  const projections = [...projected];
  const temporary = moving ?? preview;
  if (temporary && chartRef.current && seriesRef.current && data.length > 1) {
    const scale = chartRef.current.timeScale();
    const x = (time: number) => timeCoordinate(scale, data, time);
    const x1 = x(temporary.first.time), x2 = x(temporary.second.time), y1 = seriesRef.current.priceToCoordinate(temporary.first.price), y2 = seriesRef.current.priceToCoordinate(temporary.second.price);
    if (x1 !== null && x2 !== null && y1 !== null && y2 !== null) { const pane = chartRef.current.paneSize(); const p = { id: temporary.id, tool: temporary.tool, x1, y1, x2, y2, width: pane.width, height: pane.height, change: (temporary.second.price / temporary.first.price - 1) * 100 }; const index = projections.findIndex(item => item.id === temporary.id); if (index < 0) projections.push(p); else projections[index] = p; }
  }
  const pane = chartRef.current?.paneSize();
  const selectPoint = (id: string) => {
    setPointOrder(current => {
      const next = Object.fromEntries(Object.entries(current).filter(([item]) => optionPoints.some(point => point.id === item)));
      next[id] = Object.values(current).reduce((highest, value) => Math.max(highest, value), 0) + 1;
      return next;
    });
    onSelect(id);
  };
  return <div className="chart" aria-label="Gráfico de candles BTC perpetual">
    <div className={`chart-inner${drawingTool || markingOptions ? ' drawing-active' : ''}`} ref={container} onPointerDown={() => { if (!drawingTool) onSelect(null); }} />
    <svg ref={svgRef} className="drawing-layer" onPointerDown={startCreate} onPointerMove={onMove} onPointerUp={onUp} onPointerCancel={() => { gesture.current = null; createGesture.current = null; movingRef.current = null; setMoving(null); }}>
      {drawingTool && pane && <rect className="drawing-input" x="0" y="0" width={pane.width} height={pane.height} fill="transparent" />}
      {projections.map((item) => { const drawing = moving?.id === item.id ? moving : item.id === 'preview' ? preview : drawings.find(d => d.id === item.id); if (!drawing) return null;
        const dash = drawing.line_style === 'dashed' ? '6 4' : drawing.line_style === 'dotted' ? '2 3' : drawing.line_style === 'long-dashed' ? '12 5' : undefined;
        const selected = selectedId === item.id, hit = (handle = 'body') => (event: React.PointerEvent<SVGElement>) => startMove(event, drawing, handle);
        const line = (x1: number, y1: number, x2: number, y2: number, key: string) => <g key={key}><line x1={x1} y1={y1} x2={x2} y2={y2} /><line className="drawing-hit" x1={x1} y1={y1} x2={x2} y2={y2} onPointerDown={hit()} /></g>;
        const alpha = (drawing.opacity ?? 100) / 100 * (item.id === 'preview' ? 0.7 : 1);
        return <g key={item.id} className={item.id === 'preview' ? 'drawing-preview' : undefined} stroke={drawing.color} strokeWidth={drawing.line_width} strokeDasharray={dash} clipPath={`url(#drawing-clip-${item.id})`} strokeOpacity={alpha} fillOpacity={alpha}>
          <clipPath id={`drawing-clip-${item.id}`}><rect x="0" y="0" width={item.width} height={item.height} /></clipPath>
          {item.tool === 'trend' && line(item.x1, item.y1, item.x2, item.y2, 'trend')}
          {item.tool === 'horizontal' && line(0, item.y1, item.width, item.y1, 'horizontal')}
          {item.tool === 'rectangle' && <><rect className="drawing-rect" x={Math.min(item.x1, item.x2)} y={Math.min(item.y1, item.y2)} width={Math.abs(item.x2 - item.x1)} height={Math.abs(item.y2 - item.y1)} fill={drawing.color} fillOpacity={0.12 * alpha} onPointerDown={hit()} /><text x={Math.min(item.x1, item.x2) + 4} y={Math.min(item.y1, item.y2) + 14} stroke="none">{item.change === null ? '—' : `${item.change >= 0 ? '+' : ''}${item.change.toFixed(2)}%`}</text></>}
          {item.tool === 'fibonacci' && [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1].map(level => { const y = item.y1 + (item.y2 - item.y1) * level; return <g key={level}>{line(Math.min(item.x1, item.x2), y, Math.max(item.x1, item.x2), y, String(level))}<text x={Math.min(item.x1, item.x2) + 3} y={y - 3} stroke="none">{(level * 100).toFixed(1)}%</text></g>; })}
          {selected && item.tool !== 'horizontal' && [[item.x1,item.y1,'first'],[item.x2,item.y2,'second'], ...(item.tool === 'rectangle' ? [[item.x2,item.y1,'top-right'],[item.x1,item.y2,'bottom-left']] : [])].map(([x,y,handle]) => <circle key={String(handle)} className="drawing-handle" cx={Number(x)} cy={Number(y)} r="5" strokeOpacity="1" fillOpacity="1" strokeDasharray="none" onPointerDown={hit(String(handle))} />)}
        </g>;
      })}
      {markingOptions && pane && <rect className="drawing-input option-point-input" x="0" y="0" width={pane.width} height={pane.height} fill="transparent" onPointerDown={placeOptionPoint} />}
    </svg>
    <div className="option-point-layer">{projectedPoints.map(position => {
      const point = optionPoints.find(item => item.id === position.id); if (!point) return null;
      return <div className="option-point" key={point.id} style={{ left: position.x, top: position.y, zIndex: pointOrder[point.id] ?? 0 }}>
        <span className="option-point-dot" />
        <div ref={element => { if (element) pointBoxes.current.set(point.id, element); else pointBoxes.current.delete(point.id); }} className={`option-point-box${selectedId === point.id ? ' selected' : ''}`} onPointerDown={event => { if (event.button === 0) { event.stopPropagation(); if (toolRef.current) completeRef.current(); selectPoint(point.id); } }} style={{ left: position.left, top: position.top, maxWidth: Math.max(0, (pane?.width ?? 0) - 20) }}>
          <div className="option-point-content" style={{ maxHeight: Math.max(0, Math.min(190, (pane?.height ?? 0) - 22)) }} role="button" tabIndex={0} aria-label="Selecionar card de contratos" aria-pressed={selectedId === point.id} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); if (toolRef.current) completeRef.current(); selectPoint(point.id); } }}>
            {point.kind === 'projection' ? <>
              <div className="option-scenario-heading"><strong>Estimativa · BTC</strong><span>{new Intl.DateTimeFormat('pt-BR', { timeZone, dateStyle: 'short', timeStyle: 'medium' }).format(new Date(point.time * 1000))}</span><span>BTC hipotético: {new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 2 }).format(point.price)}</span></div>
              <table aria-label="Estimativas dos contratos em BTC"><tbody>{point.contracts.map(contract => {
                const ref = contract.reference;
                const title = ref ? `${contract.instrument_name} · IV ${(ref.iv_decimal * 100).toFixed(2)}% mantida · referência ${new Intl.DateTimeFormat('pt-BR', { timeZone, dateStyle: 'short', timeStyle: 'medium' }).format(new Date(ref.time * 1000))} · base forward/índice constante` : contract.reason ?? 'Calculando com referências da Deribit';
                return <tr key={contract.instrument_name} title={title}><td>{contract.option_type === 'put' ? 'P' : 'C'}</td><td>{priceFormatter.format(contract.strike)}</td><td aria-label="Valor estimado em BTC">{contract.state === 'ok' && contract.estimate_btc !== null ? formatBtc(contract.estimate_btc) : contract.state === 'loading' ? '…' : '—'}</td><td className="option-scenario-state">{contract.state === 'loading' ? 'Calculando' : contract.state === 'ok' ? `IV ${((ref?.iv_decimal ?? 0) * 100).toFixed(1)}%` : contract.reason ?? 'Indisponível'}</td></tr>;
              })}</tbody></table>
            </> : <table aria-label="Máximas e mínimas dos contratos"><tbody>{point.contracts.map(contract => {
              const fallback = contract.state === 'no_data' ? 's/d' : contract.state === 'error' ? 'erro' : '…';
              const format = (value: number) => contract.quote_currency === 'BTC' ? formatBtc(value) : optionPriceFormatter.format(value);
              const high = contract.state === 'ok' && contract.high !== null ? format(contract.high) : fallback;
              const low = contract.state === 'ok' && contract.low !== null ? format(contract.low) : fallback;
              const status = contract.state === 'loading' ? 'Carregando' : contract.state === 'error' ? 'Dados indisponíveis' : contract.state === 'no_data' ? 'Sem dados históricos para este candle' : `Máxima e mínima do candle em ${contract.quote_currency}`;
              return <tr key={contract.instrument_name} title={`${contract.instrument_name} · ${status}`}><td>{contract.option_type === 'put' ? 'P' : 'C'}</td><td>{priceFormatter.format(contract.strike)}</td><td aria-label={`Máxima ${high}`}><span className="option-high" aria-hidden="true">▲</span> {high}</td><td aria-label={`Mínima ${low}`}><span className="option-low" aria-hidden="true">▼</span> {low}</td></tr>;
            })}</tbody></table>}
          </div>
          {selectedId === point.id && <button type="button" className="option-point-close" aria-label="Excluir card" title="Excluir card" onPointerDown={event => event.stopPropagation()} onClick={event => { event.stopPropagation(); onDeleteOptionPoint(point.id); }}>×</button>}
        </div>
      </div>;
    })}</div>
    {(spacePan || panDragging) && pane && <div className={`pan-layer${panDragging ? ' dragging' : ''}`} style={{ width: pane.width, height: pane.height }}
      onPointerDown={event => {
        if (!spacePan || event.button !== 0 || !chartRef.current) return;
        const time = chartRef.current.timeScale().getVisibleLogicalRange();
        const price = chartRef.current.priceScale('right').getVisibleRange();
        if (!time || !price || !pane.width || !pane.height) return;
        event.preventDefault(); event.stopPropagation();
        panGesture.current = { pointer: event.pointerId, x: event.clientX, y: event.clientY, width: pane.width, height: pane.height, time, price };
        event.currentTarget.setPointerCapture(event.pointerId);
        setPanDragging(true);
      }}
      onPointerMove={event => {
        const active = panGesture.current, chart = chartRef.current;
        if (!spacePan || !active || active.pointer !== event.pointerId || !chart) return;
        const dx = event.clientX - active.x, dy = event.clientY - active.y;
        if (dx) { const shift = dx * (active.time.to - active.time.from) / active.width; chart.timeScale().setVisibleLogicalRange({ from: active.time.from - shift, to: active.time.to - shift }); }
        if (dy) { const shift = dy * (active.price.to - active.price.from) / active.height; const scale = chart.priceScale('right'); frozeFuturePrice.current = false; scale.setAutoScale(false); scale.setVisibleRange({ from: active.price.from + shift, to: active.price.to + shift }); }
      }}
      onPointerUp={event => { if (panGesture.current?.pointer === event.pointerId) { panGesture.current = null; setPanDragging(false); } }}
      onPointerCancel={() => { panGesture.current = null; setPanDragging(false); }} />}
  </div>;
}
