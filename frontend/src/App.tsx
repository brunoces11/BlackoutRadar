import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { CandlestickData, UTCTimestamp } from 'lightweight-charts';
import BtcChart from './BtcChart';
import OptionsPanel from './OptionsPanel';
import { candles, localCandles, DataChanged, optionCatalog, optionCandle, optionCandleEnd, optionProjection, type OptionInstrument, type OptionSummary, type OptionSession, type Page, type Resolution, type DrawingTool, type Drawing } from './api';
import { restoreOptionPoints, type OptionPoint, type OptionPointDraft } from './optionPoints';
import { mergeMinute, subscribeCandles } from './live';
import { useLayout } from './useLayout';
import { formatBtc } from './formatBtc';

const stamp = (timestamp: number, timeZone: string) => new Intl.DateTimeFormat('pt-BR', { timeZone, dateStyle: 'short', timeStyle: 'medium' }).format(new Date(timestamp * 1000));
const lineStyles: { value: Drawing['line_style']; label: string; dash?: string }[] = [
  { value: 'solid', label: 'Linha contínua' },
  { value: 'dashed', label: 'Linha tracejada', dash: '6 4' },
  { value: 'dotted', label: 'Linha pontilhada', dash: '2 3' },
  { value: 'long-dashed', label: 'Linha com tracejado longo', dash: '12 5' },
];
const drawingColors = ['#ff0000', '#ff8000', '#ffff00', '#80ff00', '#00ff00', '#00ff80', '#00ffff', '#0080ff', '#0000ff', '#8000ff', '#ff00ff', '#ff0080'];
const grayColors = ['#000000', '#333333', '#666666', '#999999', '#cccccc', '#ffffff'];
const formatExpiry = (timestamp: number) => {
  const parts = new Intl.DateTimeFormat('pt-BR', { timeZone: 'UTC', day: 'numeric', month: 'short', year: '2-digit' }).formatToParts(new Date(timestamp));
  const part = (type: Intl.DateTimeFormatPartTypes) => parts.find(item => item.type === type)?.value ?? '';
  return `${part('day')} ${part('month').replace('.', '')} ${part('year')}`;
};
const formatOptionValue = (value: number | null | undefined, settlement: OptionInstrument['settlement_currency'] | undefined, btcUsd: number | null) => {
  if (value == null) return '—';
  if (settlement === 'USDC') return btcUsd ? formatBtc(value, btcUsd) : '—';
  return formatBtc(value);
};
type OptionSnapshot = { instruments: OptionInstrument[]; summaries: Record<string, OptionSummary>; btcUsdIndex: number | null };
const optionSessionKey = 'btc-graph:options-session-v1';
const optionSnapshotKey = 'btc-graph:option-quotes-v1';
const readOptionSnapshot = (): OptionSnapshot | null => {
  try {
    const value = JSON.parse(window.sessionStorage.getItem(optionSnapshotKey) ?? 'null');
    if (!value || !Array.isArray(value.instruments) || !value.summaries || typeof value.summaries !== 'object' || (value.btcUsdIndex !== null && (typeof value.btcUsdIndex !== 'number' || !Number.isFinite(value.btcUsdIndex) || value.btcUsdIndex <= 0))) return null;
    return value as OptionSnapshot;
  } catch { return null; }
};
const readOptionSession = (): OptionSession | null => {
  try {
    const value = JSON.parse(window.sessionStorage.getItem(optionSessionKey) ?? 'null');
    if (!value || typeof value.selectedStrikes !== 'object' || !value.selectedStrikes || !Array.isArray(value.compactDates) || !Array.isArray(value.optionPoints) || typeof value.markingOptions !== 'boolean' || (value.openExpiry !== null && typeof value.openExpiry !== 'string')) return null;
    return { ...value, optionPoints: restoreOptionPoints(value.optionPoints) } as OptionSession;
  } catch { return null; }
};
const positionStrikeMenu = (menu: HTMLElement, summary: HTMLElement) => {
  const width = Math.min(440, window.innerWidth - 12);
  menu.style.left = `${Math.max(6, Math.min(summary.getBoundingClientRect().left, window.innerWidth - width - 6))}px`;
};

function BitcoinQuote() {
  const [quote, setQuote] = useState<{ price: number; change: number | null } | null>(null);
  useEffect(() => {
    let active = true, attempts = 0;
    let socket: WebSocket | undefined;
    let retryTimer: number | undefined;
    let watchdog: number | undefined;
    const connect = () => {
      let lastMessage = Date.now();
      socket = new WebSocket('wss://www.deribit.com/ws/api/v2');
      socket.onopen = () => {
        lastMessage = Date.now();
        socket?.send(JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'public/set_heartbeat', params: { interval: 30 } }));
        socket?.send(JSON.stringify({ jsonrpc: '2.0', id: 2, method: 'public/subscribe', params: { channels: ['ticker.BTC-PERPETUAL.100ms'] } }));
      };
      socket.onmessage = event => {
        try {
          const message = JSON.parse(String(event.data));
          if (message.error) { socket?.close(); return; }
          if (message.method === 'heartbeat' && message.params?.type === 'test_request') {
            socket?.send(JSON.stringify({ jsonrpc: '2.0', id: 3, method: 'public/test', params: {} }));
            return;
          }
          if (message.method !== 'subscription' || message.params?.channel !== 'ticker.BTC-PERPETUAL.100ms') return;
          const data = message.params.data;
          if (typeof data?.last_price !== 'number' || !Number.isFinite(data.last_price) || data.last_price <= 0) return;
          const change = data.stats?.price_change;
          lastMessage = Date.now();
          attempts = 0;
          setQuote({ price: data.last_price, change: typeof change === 'number' && Number.isFinite(change) ? change : null });
        } catch { socket?.close(); }
      };
      socket.onerror = () => socket?.close();
      socket.onclose = () => {
        window.clearInterval(watchdog);
        if (!active) return;
        setQuote(null);
        retryTimer = window.setTimeout(connect, Math.min(30000, 2000 * 2 ** Math.min(attempts++, 4)));
      };
      watchdog = window.setInterval(() => { if (Date.now() - lastMessage > 60000) socket?.close(); }, 5000);
    };
    connect();
    return () => { active = false; window.clearTimeout(retryTimer); window.clearInterval(watchdog); socket?.close(); };
  }, []);
  const change = quote?.change;
  const direction = change == null || change === 0 ? 'neutral' : change > 0 ? 'up' : 'down';
  return <span className="bitcoin-quote" title="BTC-PERPETUAL · Deribit · variação nas últimas 24 horas" aria-label={quote ? `BTC perpetual, ${new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 2 }).format(quote.price)} dólares, variação em 24 horas ${change == null ? 'indisponível' : `${change.toFixed(2)} por cento`}` : 'Cotação BTC perpetual indisponível'}>
    <span className={`bitcoin-change ${direction}`}><span aria-hidden="true">{direction === 'up' ? '▲' : direction === 'down' ? '▼' : '–'}</span> {change == null ? '—' : `${new Intl.NumberFormat('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: 'exceptZero' }).format(change)}%`}</span>
    <span className="bitcoin-price">{quote ? new Intl.NumberFormat('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(quote.price) : '—'}</span>
  </span>;
}

export default function App() {
  const [initialOptions] = useState(readOptionSession);
  const [initialSnapshot] = useState(readOptionSnapshot);
  const [selectedStrikes, setSelectedStrikes] = useState<Record<string, string[]>>(initialOptions?.selectedStrikes ?? {});
  const [compactDates, setCompactDates] = useState<string[]>(initialOptions?.compactDates ?? []);
  const [markingOptions, setMarkingOptions] = useState(initialOptions?.markingOptions ?? false);
  const [optionPoints, setOptionPoints] = useState<OptionPoint[]>(initialOptions?.optionPoints ?? []);
  const projectionRequests = useRef(new Map<string, AbortController>());
  const [optionInstruments, setOptionInstruments] = useState<OptionInstrument[]>(initialSnapshot?.instruments ?? []);
  const [optionSummariesByName, setOptionSummariesByName] = useState<Record<string, OptionSummary>>(initialSnapshot?.summaries ?? {});
  const [btcUsdIndex, setBtcUsdIndex] = useState<number | null>(initialSnapshot?.btcUsdIndex ?? null);
  const [freshOptionNames, setFreshOptionNames] = useState<Set<string>>(() => new Set());
  const optionSnapshot = useRef<OptionSnapshot>({ instruments: optionInstruments, summaries: optionSummariesByName, btcUsdIndex });
  const [optionCatalogError, setOptionCatalogError] = useState('');
  const [optionSummaryError, setOptionSummaryError] = useState('');
  const [catalogRetry, setCatalogRetry] = useState(0);
  const [openExpiry, setOpenExpiry] = useState<string | null>(initialOptions?.openExpiry ?? null);
  const { layout, ready: layoutLoaded, update: updateLayout, updateDrawings, navigateDrawings, message: layoutMessage, retryLoad } = useLayout();
  const layoutReady = Boolean(layout);
  const timeZone = layout?.time_zone ?? 'UTC';
  const [optionsHydrated, setOptionsHydrated] = useState(false);
  useEffect(() => {
    if (!layoutLoaded || !layout || optionsHydrated) return;
    const saved = layout.options ?? initialOptions;
    if (saved) {
      setSelectedStrikes(saved.selectedStrikes);
      setCompactDates(saved.compactDates);
      setMarkingOptions(saved.markingOptions);
      setOptionPoints(restoreOptionPoints(saved.optionPoints));
      setOpenExpiry(saved.openExpiry);
    }
    setOptionsHydrated(true);
  }, [layoutLoaded, layout, optionsHydrated, initialOptions]);
  useEffect(() => {
    if (!optionsHydrated) return;
    const options = { selectedStrikes, compactDates, markingOptions, optionPoints, openExpiry };
    updateLayout(current => JSON.stringify(current.options ?? null) === JSON.stringify(options) ? {} : { options });
  }, [optionsHydrated, selectedStrikes, compactDates, markingOptions, optionPoints, openExpiry, updateLayout]);
  useLayoutEffect(() => {
    try { window.sessionStorage.setItem(optionSessionKey, JSON.stringify({ selectedStrikes, compactDates, markingOptions, optionPoints, openExpiry })); } catch { /* Storage may be unavailable. */ }
  }, [selectedStrikes, compactDates, markingOptions, optionPoints, openExpiry]);
  useLayoutEffect(() => { optionSnapshot.current = { instruments: optionInstruments, summaries: optionSummariesByName, btcUsdIndex }; }, [optionInstruments, optionSummariesByName, btcUsdIndex]);
  useEffect(() => {
    let saved: OptionSnapshot | undefined;
    const save = () => {
      if (saved === optionSnapshot.current) return;
      try { window.sessionStorage.setItem(optionSnapshotKey, JSON.stringify(optionSnapshot.current)); saved = optionSnapshot.current; } catch { /* Storage may be unavailable. */ }
    };
    const timer = window.setInterval(save, 1000);
    window.addEventListener('pagehide', save);
    return () => { window.clearInterval(timer); window.removeEventListener('pagehide', save); save(); };
  }, []);
  const [optionRefreshTick, setOptionRefreshTick] = useState(0);
  const lastOptionRefreshTick = useRef(0);
  const toggleStrike = (date: string, strike: string) => setSelectedStrikes(current => {
    const choices = current[date] ?? [];
    return { ...current, [date]: choices.includes(strike) ? choices.filter(item => item !== strike) : [...choices, strike] };
  });
  useEffect(() => {
    const controller = new AbortController();
    optionCatalog(controller.signal).then(setOptionInstruments).catch(error => { if (!controller.signal.aborted) setOptionCatalogError(error instanceof Error ? error.message : String(error)); });
    return () => controller.abort();
  }, [catalogRetry]);
  useEffect(() => {
    if (!openExpiry) return;
    let active = true; let socket: WebSocket | undefined; let timer: number | undefined; let attempts = 0;
    setFreshOptionNames(new Set()); setOptionSummaryError('Conectando às cotações da Deribit…');
    const connect = () => {
      socket = new WebSocket(`${window.location.protocol === 'https:' ? 'wss' : 'ws'}://${window.location.host}/api/opcoes/cadeia-ao-vivo?vencimento=${encodeURIComponent(openExpiry)}`);
      socket.onmessage = event => {
        if (!active) return;
        try {
          const message = JSON.parse(String(event.data));
          if (message.tipo === 'conectado') { attempts = 0; setOptionSummaryError(''); }
          if (message.tipo === 'indice' && Number.isFinite(message.preco) && message.preco > 0) setBtcUsdIndex(message.preco);
          if (message.tipo === 'cotacao' && typeof message.instrument_name === 'string') {
            setFreshOptionNames(current => current.has(message.instrument_name) ? current : new Set(current).add(message.instrument_name));
            setOptionSummariesByName(current => {
              const bid = message.bid_price ?? null, ask = message.ask_price ?? null;
              const previous = current[message.instrument_name];
              if (previous && previous.bid_price === bid && previous.ask_price === ask) return current;
              return { ...current, [message.instrument_name]: {
                instrument_name: message.instrument_name, bid_price: bid,
                ask_price: ask, creation_timestamp: Date.now(),
              } };
            });
          }
        } catch { socket?.close(); }
      };
      socket.onerror = () => socket?.close();
      socket.onclose = () => {
        if (!active) return;
        setFreshOptionNames(new Set());
        setOptionSummaryError('Conexão interrompida; reconectando às cotações…');
        timer = window.setTimeout(connect, Math.min(30000, 1000 * 2 ** Math.min(attempts++, 5)));
      };
    };
    connect();
    return () => { active = false; window.clearTimeout(timer); socket?.close(); };
  }, [openExpiry]);
  useEffect(() => {
    const now = Date.now() / 1000;
    const hasOpenPoint = optionPoints.some(point => point.kind === 'historical' && ((optionCandleEnd(point.time, point.resolution) ?? 0) > now || point.contracts.some(contract => contract.state === 'error')));
    if (!hasOpenPoint) return;
    const timer = window.setInterval(() => setOptionRefreshTick(value => value + 1), 15000);
    return () => window.clearInterval(timer);
  }, [optionPoints]);
  useEffect(() => {
    if (!layoutReady) return;
    let active = true;
    const refreshOpenPoints = optionRefreshTick > lastOptionRefreshTick.current;
    if (refreshOpenPoints) lastOptionRefreshTick.current = optionRefreshTick;
    const now = Date.now() / 1000;
    for (const point of optionPoints) {
      if (point.kind !== 'historical') continue;
      for (const contract of point.contracts) {
        const candleIsOpen = (optionCandleEnd(point.time, point.resolution) ?? 0) > now;
        if (contract.state !== 'loading' && contract.candle_version === 1 && !((candleIsOpen || contract.state === 'error') && refreshOpenPoints)) continue;
        void optionCandle(contract.instrument_name, point.time, point.resolution).then(result => {
          if (!active) return;
          setOptionPoints(current => current.map(item => item.kind !== 'historical' || item.id !== point.id ? item : { ...item, contracts: item.contracts.map(row => row.instrument_name === contract.instrument_name ? { ...row, state: result.status, high: result.high, low: result.low, candle_version: 1 } : row) }));
        }).catch(() => {
          if (!active) return;
          setOptionPoints(current => current.map(item => item.kind !== 'historical' || item.id !== point.id ? item : { ...item, contracts: item.contracts.map(row => row.instrument_name === contract.instrument_name ? { ...row, state: 'error', high: null, low: null, candle_version: 1 } : row) }));
        });
      }
    }
    return () => { active = false; };
  }, [optionPoints, optionRefreshTick, layoutReady]);
  useEffect(() => {
    const requests = projectionRequests.current;
    for (const [id, controller] of requests) {
      if (!optionPoints.some(point => point.id === id && point.kind === 'projection')) { controller.abort(); requests.delete(id); }
    }
    if (!layoutReady) return;
    for (const point of optionPoints) {
      if (point.kind !== 'projection' || !point.contracts.some(row => row.state === 'loading') || requests.has(point.id)) continue;
      const controller = new AbortController();
      requests.set(point.id, controller);
      void optionProjection(point.contracts.map(row => row.instrument_name), point.time, point.price, controller.signal).then(result => {
        if (controller.signal.aborted) return;
        setOptionPoints(current => current.map(item => item.kind !== 'projection' || item.id !== point.id
          || item.time !== point.time || item.price !== point.price ? item : { ...item,
          contracts: item.contracts.map(row => ({ ...row, ...result.contracts.find(value => value.instrument_name === row.instrument_name)! })) }));
      }).catch(error => {
        if (controller.signal.aborted) return;
        setOptionPoints(current => current.map(item => item.kind !== 'projection' || item.id !== point.id ? item : { ...item,
          contracts: item.contracts.map(row => ({ ...row, state: 'error', estimate_btc: null, reference: null,
            reason: error instanceof Error ? error.message : 'Projeção indisponível' })) }));
      }).finally(() => { if (requests.get(point.id) === controller) requests.delete(point.id); });
    }
  }, [optionPoints, layoutReady]);
  useEffect(() => {
    const requests = projectionRequests.current;
    return () => { for (const controller of requests.values()) controller.abort(); requests.clear(); };
  }, []);
  useEffect(() => {
    const cancel = (event: KeyboardEvent) => { if (event.key === 'Escape') setMarkingOptions(false); };
    window.addEventListener('keydown', cancel);
    return () => window.removeEventListener('keydown', cancel);
  }, []);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [lineMenuOpen, setLineMenuOpen] = useState(false);
  const [colorMenuOpen, setColorMenuOpen] = useState(false);
  const [drawingTool, setDrawingTool] = useState<DrawingTool | null>(null);
  const [toolbarOffset, setToolbarOffset] = useState({ x: 0, y: 0 });
  const [historyAction, setHistoryAction] = useState(0);
  const opacityGroup = useRef<string | undefined>(undefined);
  const toolbarDrag = useRef<{ pointerId: number; x: number; y: number; offsetX: number; offsetY: number } | null>(null);
  useEffect(() => { setLineMenuOpen(false); setColorMenuOpen(false); }, [selectedId]);
  const deleteSelected = useCallback(() => {
    if (!selectedId) return;
    if (optionPoints.some(point => point.id === selectedId)) setOptionPoints(points => points.filter(point => point.id !== selectedId));
    else updateDrawings(drawings => drawings.filter(item => item.id !== selectedId));
    setSelectedId(null);
  }, [selectedId, optionPoints, updateDrawings]);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!event.ctrlKey || event.altKey || event.metaKey || event.shiftKey || event.isComposing || event.defaultPrevented || document.body.classList.contains('target-mode-enabled') || document.querySelector('dialog[open]')) return;
      const key = event.key.toLowerCase();
      if (key !== 'z' && key !== 'y') return;
      const target = event.target;
      if (target instanceof window.Element && (target.closest('input:not([type="range"]):not([type="checkbox"]):not([type="radio"]), textarea, [contenteditable]:not([contenteditable="false"])') || (target instanceof window.HTMLElement && target.isContentEditable))) return;
      if (!navigateDrawings(key === 'z' ? 'undo' : 'redo')) return;
      event.preventDefault();
      opacityGroup.current = undefined;
      setDrawingTool(null);
      setSelectedId(null);
      setHistoryAction(value => value + 1);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [navigateDrawings]);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Delete' || !selectedId || event.repeat || event.isComposing || event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey || document.body.classList.contains('target-mode-enabled') || document.querySelector('dialog[open]')) return;
      const target = event.target;
      if (target instanceof window.Element && (target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"])') || (target instanceof window.HTMLElement && target.isContentEditable))) return;
      event.preventDefault();
      deleteSelected();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [selectedId, deleteSelected]);
  const resolution = layout?.resolution ?? '1D';
  const expiryDates = [...new Set(optionInstruments.map(item => item.expiration_timestamp))].sort((a, b) => a - b);
  const timezoneDialog = useRef<HTMLDialogElement>(null);
  const [page, setPage] = useState<Page | null>(null);
  const [data, setData] = useState<CandlestickData<UTCTimestamp>[]>([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  const [connection, setConnection] = useState<'waiting' | 'live' | 'offline'>('waiting');
  const [lastUpdate, setLastUpdate] = useState<number | null>(null);
  const dataRef = useRef<CandlestickData<UTCTimestamp>[]>([]);
  const pageRef = useRef<Page | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const pendingRef = useRef(false);
  const generation = useRef(0);
  const snapshotGeneration = useRef(0);

  useEffect(() => {
    if (!layout) return;
    const controller = new AbortController();
    controllerRef.current = controller;
    const current = ++generation.current;
    let unsubscribe: (() => void) | null = null;
    let retryTimer: number | undefined;
    let attempts = 0;
    pendingRef.current = false;
    pageRef.current = null;
    setPage(null);
    dataRef.current = [];
    setData([]);
    setError('');
    setLoading(true);
    setConnection('waiting');
    setLastUpdate(null);
    const schedule = () => {
      if (controller.signal.aborted) return;
      attempts += 1;
      retryTimer = window.setTimeout(() => { void connect(); }, Math.min(30000, 2000 * 2 ** Math.min(attempts - 1, 4)));
    };
    const connect = async () => {
      try {
        setConnection('waiting');
        ++snapshotGeneration.current;
        pendingRef.current = false;
        const result = await candles(resolution, controller.signal);
        if (generation.current !== current || controller.signal.aborted) return;
        if (!result.candles.length) throw new Error('Histórico atual vazio.');
        pageRef.current = result;
        setPage(result);
        dataRef.current = result.candles;
        setData(result.candles);
        setError('');
        setLoading(false);
        if (!result.as_of || !Number.isFinite(result.as_of)) throw new Error('Horário da referência indisponível.');
        let lastMinute = Math.floor(result.as_of / 60) * 60000;
        unsubscribe = subscribeCandles({
          onCandle: (minute) => {
            const last = dataRef.current[dataRef.current.length - 1];
            if (!last || (lastMinute && (minute.tick < lastMinute || minute.tick > lastMinute + 60000))) return false;
            const updated = mergeMinute(last, minute, resolution);
            if (!updated) return false;
            lastMinute = minute.tick;
            const next = updated.time === last.time ? [...dataRef.current.slice(0, -1), updated] : [...dataRef.current, updated];
            dataRef.current = next;
            setData(next);
            setLastUpdate(Date.now());
            attempts = 0;
            return true;
          },
          onStatus: setConnection,
          onReconnect: () => { unsubscribe = null; schedule(); },
        });
      } catch (err: unknown) {
        if (controller.signal.aborted || generation.current !== current) return;
        setConnection('offline');
        if (!dataRef.current.length) {
          try {
            const local = await localCandles(resolution, controller.signal);
            if (controller.signal.aborted || generation.current !== current) return;
            pageRef.current = local;
            setPage(local);
            dataRef.current = local.candles;
            setData(local.candles);
          } catch {
            if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Dados indisponíveis.');
          }
        }
        setLoading(false);
        schedule();
      }
    };
    void connect();
    return () => { controller.abort(); ++generation.current; window.clearTimeout(retryTimer); unsubscribe?.(); };
  }, [resolution, retry, !!layout]);

  const older = useCallback(() => {
    const currentPage = pageRef.current;
    const controller = controllerRef.current;
    if (!currentPage || currentPage.next_before === null || !controller || pendingRef.current || error) return;
    const current = generation.current;
    const snapshot = snapshotGeneration.current;
    pendingRef.current = true;
    candles(resolution, controller.signal, currentPage.next_before, currentPage.version).then((result) => {
      if (generation.current !== current || snapshotGeneration.current !== snapshot) return;
      pageRef.current = result;
      setPage(result);
      const next = [...result.candles, ...dataRef.current];
      dataRef.current = next;
      setData(next);
    }).catch((err: unknown) => {
      if (!controller.signal.aborted && generation.current === current && snapshotGeneration.current === snapshot) {
        if (err instanceof DataChanged) {
          pageRef.current = null;
          setPage(null);
          setData([]);
        }
        setError(err instanceof Error ? err.message : 'Erro ao carregar histórico.');
      }
    }).finally(() => { if (generation.current === current && snapshotGeneration.current === snapshot) pendingRef.current = false; });
  }, [resolution, error]);

  if (!layout) return <main><div className="layout-loading" role="status">{layoutMessage}{layoutMessage !== 'Carregando layout…' && <button type="button" onClick={retryLoad}>Tentar novamente</button>}</div></main>;

  const addOptionPoint = (point: OptionPointDraft) => {
    const names = [...new Set(compactDates.flatMap(date => selectedStrikes[date] ?? []))];
    const instruments = names.map(name => optionInstruments.find(item => item.instrument_name === name))
      .filter((item): item is OptionInstrument => Boolean(item));
    if (!instruments.length) return;
    const contracts = instruments.map(item => ({ instrument_name: item.instrument_name, option_type: item.option_type,
      strike: item.strike, quote_currency: item.settlement_currency, expiration_timestamp: item.expiration_timestamp }));
    const common = { id: crypto.randomUUID(), resolution };
    if (point.kind === 'projection') {
      setOptionPoints(current => [...current, { ...point, ...common, model_version: 1,
        contracts: contracts.map(row => ({ ...row, state: 'loading', estimate_btc: null, reason: null, reference: null })) }]);
    } else {
      setOptionPoints(current => [...current, { ...point, ...common,
        contracts: contracts.map(row => ({ ...row, state: 'loading', high: null, low: null })) }]);
    }
  };

  return <main onPointerDown={(event) => { const target = event.target; if (selectedId && target instanceof window.Element && !target.closest('.drawing-settings, .drawing-hit, .drawing-rect, .drawing-handle')) setSelectedId(null); }}>
    <header>
      <div className="identity"><strong>BITBOM</strong><span className="identity-separator" aria-hidden="true" /><BitcoinQuote /></div>
      <nav className="expiry-tabs" aria-label="Datas de vencimento">
        {optionCatalogError && <button type="button" className="expiry-error" onClick={() => { setOptionCatalogError(''); setCatalogRetry(value => value + 1); }}>Opções indisponíveis · tentar novamente</button>}
        {expiryDates.map(timestamp => {
          const date = String(timestamp), label = formatExpiry(timestamp), choices = selectedStrikes[date] ?? [];
          const compact = compactDates.includes(date);
          const instruments = optionInstruments.filter(item => item.expiration_timestamp === timestamp).sort((a, b) => a.strike - b.strike || a.option_type.localeCompare(b.option_type));
          const strikes = [...new Set(instruments.map(item => item.strike))];
          const bySide = new Map<string, OptionInstrument>();
          for (const item of instruments) {
            const key = `${item.option_type}:${item.strike}`;
            if (!bySide.has(key) || item.settlement_currency === 'BTC') bySide.set(key, item);
          }
          const displayContract = (name: string) => { const item = optionInstruments.find(candidate => candidate.instrument_name === name); return item ? `${item.option_type === 'call' ? 'Call' : 'Put'} ${new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 8 }).format(item.strike)}` : name; };
          return <details key={date} open={openExpiry === date} className="expiry-tab expiry-tab-menu" onToggle={event => { const details = event.currentTarget; if (details.open) { details.parentElement?.querySelectorAll('details[open]').forEach(other => { if (other instanceof window.HTMLDetailsElement && other !== details) other.open = false; }); setOpenExpiry(date); } else setOpenExpiry(current => current === date ? null : current); }}>
            <summary onClick={event => { const menu = event.currentTarget.nextElementSibling; if (menu instanceof window.HTMLElement) positionStrikeMenu(menu, event.currentTarget); if (compact && event.currentTarget.parentElement?.hasAttribute('open')) { event.preventDefault(); setCompactDates(current => current.filter(item => item !== date)); } }}>{label}</summary>
            <div ref={element => { const summary = element?.previousElementSibling; if (element && openExpiry === date && summary instanceof window.HTMLElement) positionStrikeMenu(element, summary); }} className={`strike-menu${compact ? ' strike-menu-compact' : ''}`} aria-label={`Strikes de ${label}`}>
              {compact ? <div className="strike-selection" aria-label="Strikes selecionados">
                {choices.map(name => <span key={name} className="strike-selection-item"><span aria-hidden="true">✓</span> {displayContract(name)}</span>)}
                <button type="button" className="strike-add" aria-label="Adicionar pontos ao gráfico" aria-pressed={markingOptions} title="Adicionar pontos ao gráfico" onClick={() => { setDrawingTool(null); setSelectedId(null); setMarkingOptions(true); }}>+</button>
                <button type="button" className="strike-clear" aria-label="Limpar seleção de strikes" title="Limpar seleção" onClick={event => { setSelectedStrikes(current => ({ ...current, [date]: [] })); setCompactDates(current => current.filter(item => item !== date)); setMarkingOptions(false); if (optionPoints.some(point => point.id === selectedId)) setSelectedId(null); setOptionPoints([]); const details = event.currentTarget.closest('details'); if (details) details.open = false; }}>×</button>
              </div> : <>
              {optionCatalogError && <div className="strike-error" role="alert">{optionCatalogError}</div>}
              {optionSummaryError && <div className="strike-error" role="status">{optionSummaryError}</div>}
              <div className="strike-menu-table"><table>
                <thead><tr><th scope="col">C</th><th scope="col" className="quote-bid" aria-label="Bid da call em BTC">Bid</th><th scope="col" className="quote-ask" aria-label="Ask da call em BTC">Ask</th><th scope="col">Price</th><th scope="col" className="quote-bid" aria-label="Bid da put em BTC">Bid</th><th scope="col" className="quote-ask" aria-label="Ask da put em BTC">Ask</th><th scope="col">P</th></tr></thead>
                <tbody>{strikes.map((strike, index) => {
                  const call = bySide.get(`call:${strike}`), put = bySide.get(`put:${strike}`);
                  const callQuote = call ? optionSummariesByName[call.instrument_name] : undefined, putQuote = put ? optionSummariesByName[put.instrument_name] : undefined;
                  const quoteClass = (side: 'bid' | 'ask', instrument: OptionInstrument | undefined, quote: OptionSummary | undefined) => `quote-${side}${instrument && quote && !freshOptionNames.has(instrument.instrument_name) ? ' quote-cached' : ''}`;
                  const quoteTitle = (instrument: OptionInstrument | undefined, quote: OptionSummary | undefined) => instrument && quote && !freshOptionNames.has(instrument.instrument_name) ? 'Última cotação armazenada; aguardando atualização.' : undefined;
                  const price = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 8 }).format(strike);
                  const nextStrike = strikes[index + 1];
                  const showIndex = btcUsdIndex !== null && (index === 0 && btcUsdIndex < strike || nextStrike !== undefined && btcUsdIndex >= strike && btcUsdIndex < nextStrike || nextStrike === undefined && btcUsdIndex >= strike);
                  const markerTop = btcUsdIndex !== null && index === 0 && btcUsdIndex < strike ? '0%' : '100%';
                  const outside = btcUsdIndex !== null && (btcUsdIndex < strikes[0] || btcUsdIndex > strikes[strikes.length - 1]);
                  return <tr key={strike}>
                  <td>{call && <input type="checkbox" aria-label={`Call ${price}`} checked={choices.includes(call.instrument_name)} onChange={() => toggleStrike(date, call.instrument_name)} />}</td>
                  <td className={quoteClass('bid', call, callQuote)} title={quoteTitle(call, callQuote)}>{formatOptionValue(callQuote?.bid_price, call?.settlement_currency, btcUsdIndex)}</td><td className={quoteClass('ask', call, callQuote)} title={quoteTitle(call, callQuote)}>{formatOptionValue(callQuote?.ask_price, call?.settlement_currency, btcUsdIndex)}</td>
                  <td>{price}{showIndex && <span className="strike-index-line" style={{ top: markerTop }} aria-label={`Índice BTC/USD: ${new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 2 }).format(btcUsdIndex)}${outside ? ', fora da faixa de strikes' : ''}`} title={`Último índice BTC/USD disponível${outside ? ' · fora da faixa de strikes' : ''}`}><span className="strike-index-value">{outside ? (btcUsdIndex < strikes[0] ? '‹ ' : '› ') : ''}{new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 2 }).format(btcUsdIndex)}</span></span>}</td>
                  <td className={quoteClass('bid', put, putQuote)} title={quoteTitle(put, putQuote)}>{formatOptionValue(putQuote?.bid_price, put?.settlement_currency, btcUsdIndex)}</td><td className={quoteClass('ask', put, putQuote)} title={quoteTitle(put, putQuote)}>{formatOptionValue(putQuote?.ask_price, put?.settlement_currency, btcUsdIndex)}</td>
                  <td>{put && <input type="checkbox" aria-label={`Put ${price}`} checked={choices.includes(put.instrument_name)} onChange={() => toggleStrike(date, put.instrument_name)} />}</td>
                </tr>; })}</tbody>
              </table></div>
              <div className="strike-menu-actions"><button type="button" onClick={event => { if (choices.length) { setCompactDates(current => [...current.filter(item => item !== date), date]); setDrawingTool(null); setSelectedId(null); setMarkingOptions(true); } else { const details = event.currentTarget.closest('details'); if (details) details.open = false; } }}>OK</button></div>
              </>}
            </div>
          </details>;
        })}
      </nav>
      {layoutMessage && <span className="layout-status" role="status">{layoutMessage}{layoutMessage === 'Não foi possível carregar o layout.' && <button type="button" onClick={retryLoad}>Tentar novamente</button>}</span>}
      <OptionsPanel />
    </header>
    <section className="chart-area">
      <aside className="drawing-toolbar" aria-label="Ferramentas de desenho">
        <div className="period-list" role="group" aria-label="Período do gráfico">
          {([['15M', '15m'], ['30M', '30m'], ['1H', '1h'], ['2H', '2h'], ['4H', '4h'], ['8H', '8h'], ['12H', '12h'], ['1D', '1d'], ['1W', '1w']] as [Resolution, string][]).map(([value, label]) => <button key={value} type="button" aria-pressed={resolution === value} onClick={() => updateLayout({ resolution: value })}>{label}</button>)}
        </div>
        <div className="toolbar-separator" aria-hidden="true" />
        <div className="drawing-tools">
        <button type="button" aria-label="Linha de tendência" title="Linha de tendência: clique em dois pontos do gráfico" aria-pressed={drawingTool === 'trend'} onClick={() => { setMarkingOptions(false); setSelectedId(null); setDrawingTool((current) => current === 'trend' ? null : 'trend'); }}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19 20 5"/><circle cx="4" cy="19" r="1.5"/><circle cx="20" cy="5" r="1.5"/></svg></button>
        <button type="button" aria-label="Suporte e resistência" title="Linha horizontal: clique no preço desejado" aria-pressed={drawingTool === 'horizontal'} onClick={() => { setMarkingOptions(false); setSelectedId(null); setDrawingTool((current) => current === 'horizontal' ? null : 'horizontal'); }}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 12h18"/><circle cx="12" cy="12" r="1.5"/></svg></button>
        <button type="button" aria-label="Retângulo com variação percentual" title="Retângulo: clique em dois pontos do gráfico" aria-pressed={drawingTool === 'rectangle'} onClick={() => { setMarkingOptions(false); setSelectedId(null); setDrawingTool((current) => current === 'rectangle' ? null : 'rectangle'); }}><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="6" width="16" height="12" rx="1"/><path d="m9 15 6-6"/><circle cx="9" cy="9" r=".8"/><circle cx="15" cy="15" r=".8"/></svg></button>
        <button type="button" aria-label="Retração de Fibonacci" title="Retração de Fibonacci: clique em dois pontos do gráfico" aria-pressed={drawingTool === 'fibonacci'} onClick={() => { setMarkingOptions(false); setSelectedId(null); setDrawingTool((current) => current === 'fibonacci' ? null : 'fibonacci'); }}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16M7 9h13M4 12h16M7 15h13M4 19h16"/></svg></button>
        </div>
        <button type="button" className="timezone-trigger" aria-label="Escolher fuso horário" title={timeZone === 'UTC' ? 'Deribit · UTC' : 'Brasil · Brasília / Rio de Janeiro'} onClick={() => timezoneDialog.current?.showModal()}><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg></button>
      </aside>
      {layout.drawings.find(item => item.id === selectedId) && (() => {
        const selected = layout.drawings.find(item => item.id === selectedId)!;
        const change = (patch: Partial<Drawing>, group?: string) => { setSelectedId(selected.id); updateDrawings(drawings => drawings.map(item => item.id === selected.id ? { ...item, ...patch } : item), group); };
        return <div className="drawing-settings" role="toolbar" aria-label="Configurações do desenho" style={{ transform: `translate(calc(-50% + ${toolbarOffset.x}px), ${toolbarOffset.y}px)` }} onPointerDown={event => event.stopPropagation()} onKeyDown={event => { if (event.key === 'Escape') { event.stopPropagation(); setLineMenuOpen(false); setColorMenuOpen(false); } }}>
          <span className="drawing-settings-drag" aria-label="Arrastar barra de configurações" title="Arrastar barra de configurações" onPointerDown={event => { if (event.button !== 0) return; event.preventDefault(); toolbarDrag.current = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, offsetX: toolbarOffset.x, offsetY: toolbarOffset.y }; event.currentTarget.setPointerCapture(event.pointerId); }} onPointerMove={event => { const drag = toolbarDrag.current; if (drag?.pointerId === event.pointerId) setToolbarOffset({ x: drag.offsetX + event.clientX - drag.x, y: drag.offsetY + event.clientY - drag.y }); }} onPointerUp={event => { if (toolbarDrag.current?.pointerId === event.pointerId) toolbarDrag.current = null; }} onPointerCancel={() => { toolbarDrag.current = null; }}><svg viewBox="0 0 8 16" aria-hidden="true"><circle cx="2" cy="3" r="1"/><circle cx="6" cy="3" r="1"/><circle cx="2" cy="8" r="1"/><circle cx="6" cy="8" r="1"/><circle cx="2" cy="13" r="1"/><circle cx="6" cy="13" r="1"/></svg></span>
          <div className="drawing-color-menu">
            <button type="button" className="drawing-color-trigger" aria-label="Cor do desenho" title="Cor do desenho" aria-haspopup="dialog" aria-expanded={colorMenuOpen} onClick={() => { setColorMenuOpen(open => !open); setLineMenuOpen(false); }}><span style={{ backgroundColor: selected.color }} /></button>
            {colorMenuOpen && <div className="drawing-color-panel" role="dialog" aria-label="Paleta de cores">
              <div className="drawing-color-swatches" aria-label="Cores">{drawingColors.map(color => <button key={color} type="button" aria-label={`Cor ${color}`} aria-pressed={selected.color.toLowerCase() === color} title={color} style={{ backgroundColor: color }} onClick={() => change({ color })} />)}</div>
              <div className="drawing-gray-swatches" aria-label="Tons de cinza">{grayColors.map(color => <button key={color} type="button" aria-label={`Cor ${color}`} aria-pressed={selected.color.toLowerCase() === color} title={color} style={{ backgroundColor: color }} onClick={() => change({ color })} />)}</div>
              <label className="drawing-opacity"><span>Opacidade</span><input type="range" aria-label="Opacidade do desenho" min="0" max="100" step="1" value={selected.opacity ?? 100} onPointerDown={() => { opacityGroup.current = crypto.randomUUID(); }} onPointerUp={() => { opacityGroup.current = undefined; }} onPointerCancel={() => { opacityGroup.current = undefined; }} onBlur={() => { opacityGroup.current = undefined; }} onChange={event => change({ opacity: Number(event.target.value) }, opacityGroup.current)} /><input type="number" aria-label="Opacidade em porcentagem" min="0" max="100" step="1" value={selected.opacity ?? 100} onChange={event => { const value = event.target.valueAsNumber; if (Number.isFinite(value)) change({ opacity: Math.min(100, Math.max(0, Math.round(value))) }); }} /><span>%</span></label>
            </div>}
          </div>
          <label className="drawing-select" title={`Espessura: ${selected.line_width} px`}><svg viewBox="0 0 20 18" aria-hidden="true"><path d="M2 3h16" strokeWidth="1"/><path d="M2 9h16" strokeWidth="2"/><path d="M2 15h16" strokeWidth="3"/></svg><select aria-label="Espessura da linha" value={selected.line_width} onChange={event => change({ line_width: Number(event.target.value) })}>{[0.5,1,2,3,4,5,6].map(width => <option key={width} value={width}>{width === 0.5 ? '0,5' : width} px</option>)}</select></label>
          <div className="drawing-line-menu">
            <button type="button" className="drawing-line-trigger" aria-label="Tipo de linha" aria-haspopup="menu" aria-expanded={lineMenuOpen} title="Tipo de linha" onClick={() => { setLineMenuOpen(open => !open); setColorMenuOpen(false); }}><svg viewBox="0 0 20 18" aria-hidden="true"><path d="M2 6h16"/><path d="M2 12h16" strokeDasharray="3 2"/></svg></button>
            {lineMenuOpen && <div className="drawing-line-options" role="menu" aria-label="Tipos de linha">{lineStyles.map(style => <button key={style.value} type="button" role="menuitemradio" aria-checked={selected.line_style === style.value} aria-label={style.label} title={style.label} onClick={() => { change({ line_style: style.value }); setLineMenuOpen(false); }}><svg viewBox="0 0 64 12" aria-hidden="true"><path d="M3 6h58" strokeDasharray={style.dash}/></svg></button>)}</div>}
          </div>
          <button type="button" aria-label="Excluir desenho" title="Excluir desenho" onClick={deleteSelected}><svg className="drawing-delete-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m4 3v7m4-7v7"/></svg></button>
        </div>;
      })()}
      <BtcChart onDeleteOptionPoint={(id) => { setOptionPoints(points => points.filter(point => point.id !== id)); setSelectedId(current => current === id ? null : current); }} markingOptions={markingOptions} optionPoints={optionPoints} onOptionPoint={addOptionPoint} selectedId={selectedId} onSelect={setSelectedId} data={data} resolution={resolution} timeZone={timeZone} onOlder={older} drawingTool={drawingTool} onDrawingComplete={() => setDrawingTool(null)} drawings={layout.drawings} onDrawingsChange={updateDrawings} historyAction={historyAction} />
      <div className="status-indicators" aria-label="Status das conexões">
      <span tabIndex={0} className={`connection ${connection}`} title={`${connection === 'live' ? 'Ao vivo · Deribit' : connection === 'waiting' ? 'Conectando à Deribit' : 'Desconectado · tentando reconectar'} — ${connection === 'live' && lastUpdate ? `Última atualização recebida: ${stamp(lastUpdate / 1000, timeZone)} ${timeZone === 'UTC' ? 'UTC' : 'Brasília'}` : page ? `Referência: ${stamp(page.last_closed_end, timeZone)} ${timeZone === 'UTC' ? 'UTC' : 'Brasília'}` : 'Aguardando dados'}`}><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 18V6m0 12h18M6 14l4-4 3 3 6-7"/></svg><span className="status-text">{connection === 'live' ? 'Ao vivo · Deribit' : connection === 'waiting' ? 'Conectando à Deribit' : 'Desconectado · tentando reconectar'}</span></span>
      </div>
      {(loading || error) && <div className="overlay" role="status">{loading ? 'Carregando histórico…' : <><span>{error}</span><button onClick={() => setRetry((value) => value + 1)}>Tentar novamente</button></>}</div>}
    </section>
    <dialog ref={timezoneDialog} className="timezone-dialog" aria-labelledby="timezone-title">
      <h2 id="timezone-title">Fuso horário</h2>
      <button type="button" aria-pressed={timeZone === 'UTC'} onClick={() => { updateLayout({ time_zone: 'UTC' }); timezoneDialog.current?.close(); }}>Deribit · UTC</button>
      <button type="button" aria-pressed={timeZone === 'America/Sao_Paulo'} onClick={() => { updateLayout({ time_zone: 'America/Sao_Paulo' }); timezoneDialog.current?.close(); }}>Brasil · Brasília / Rio de Janeiro</button>
      <form method="dialog"><button type="submit">Fechar</button></form>
    </dialog>
  </main>;
}
