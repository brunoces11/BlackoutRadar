import { useEffect, useRef } from 'react';
import { CandlestickSeries, ColorType, createChart, TickMarkType, type CandlestickData, type ISeriesApi, type Time, type UTCTimestamp } from 'lightweight-charts';

type Props = { data: CandlestickData<UTCTimestamp>[]; resolution: string; timeZone: string; onOlder: () => void };

export default function BtcChart({ data, resolution, timeZone, onOlder }: Props) {
  const container = useRef<HTMLDivElement>(null);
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
      layout: { background: { type: ColorType.Solid, color: '#0c1016' }, textColor: '#8e9aaa', attributionLogo: true },
      grid: { vertLines: { color: '#151d28' }, horzLines: { color: '#151d28' } },
      rightPriceScale: { borderColor: '#26303d' },
      timeScale: { borderColor: '#26303d', timeVisible: true },
      localization: { locale: 'pt-BR' },
    });
    const series = chart.addSeries(CandlestickSeries, { upColor: '#26a69a', downColor: '#ef5350', borderVisible: false, wickUpColor: '#26a69a', wickDownColor: '#ef5350' });
    chartRef.current = chart;
    seriesRef.current = series;
    const onRange = () => {
      const range = chart.timeScale().getVisibleLogicalRange();
      if (range && range.from < 250) onOlderRef.current();
    };
    chart.timeScale().subscribeVisibleLogicalRangeChange(onRange);
    return () => {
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

  return <div className="chart" ref={container} aria-label="Gráfico de candles BTC perpetual" />;
}
