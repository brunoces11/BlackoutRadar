import { useEffect, useRef } from 'react';
import { CandlestickSeries, ColorType, createChart, type CandlestickData, type Time, type UTCTimestamp } from 'lightweight-charts';

type Props = { data: CandlestickData<UTCTimestamp>[]; resolution: string; onOlder: () => void };

export default function BtcChart({ data, resolution, onOlder }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const chartRef = useRef<ReturnType<typeof createChart> | null>(null);
  const seriesRef = useRef<ReturnType<ReturnType<typeof createChart>['addSeries']> | null>(null);
  const onOlderRef = useRef(onOlder);
  const previous = useRef({ resolution: '', first: 0, length: 0 });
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
      localization: { locale: 'pt-BR', timeFormatter: (time: Time) => {
        if (typeof time !== 'number') return String(time);
        return new Intl.DateTimeFormat('pt-BR', { timeZone: 'UTC', dateStyle: 'short', timeStyle: 'short' }).format(new Date(time * 1000)) + ' UTC';
      } },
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
    const chart = chartRef.current;
    const series = seriesRef.current;
    if (!chart || !series || !data.length) return;
    const old = previous.current;
    const range = chart.timeScale().getVisibleLogicalRange();
    const isPrepend = old.resolution === resolution && data[0].time !== old.first && data.length > old.length;
    previous.current = { resolution, first: data[0].time, length: data.length };
    series.setData(data);
    if (isPrepend && range) {
      const added = data.length - old.length;
      chart.timeScale().setVisibleLogicalRange({ from: range.from + added, to: range.to + added });
    } else if (old.resolution !== resolution || !old.length) {
      chart.timeScale().setVisibleLogicalRange({ from: Math.max(0, data.length - 100), to: data.length + 5 });
    }
  }, [data, resolution]);

  return <div className="chart" ref={container} aria-label="Gráfico de candles BTC perpetual" />;
}
