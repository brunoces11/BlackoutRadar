import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { formatBtc } from './formatBtc';

type Instrument = { instrument_name: string; settlement_currency: 'BTC' | 'USDC'; option_type: 'call' | 'put'; expiration_timestamp: number; strike: number; quote_currency: string; contract_size: number };
type Trade = { instrument_name: string; trade_id: string; trade_seq: number; timestamp: number; direction: string; price: number; amount: number };
type Book = { origem_ms: number; bids: string[][]; asks: string[][] };
type Summary = { instrument_name: string; bid_price: number | null; ask_price: number | null; last: number | null };
const fmtTime = (ms: number) => new Date(ms).toLocaleString('pt-BR', { timeZone: 'UTC', timeZoneName: 'short' });
const fmt = (value: number | string | null | undefined) => value == null ? '—' : String(value);
const fmtPrice = (value: number | string | null | undefined, currency: 'BTC' | 'USDC') => currency === 'BTC' ? formatBtc(value) : fmt(value);

export default function OptionsPanel() {
  const [open, setOpen] = useState(false);
  const [instruments, setInstruments] = useState<Instrument[]>([]);
  const [summaries, setSummaries] = useState<Summary[]>([]);
  const [currency, setCurrency] = useState<'BTC' | 'USDC'>('BTC');
  const [expiry, setExpiry] = useState('');
  const [selected, setSelected] = useState('');
  const [book, setBook] = useState<Book | null>(null);
  const [ticker, setTicker] = useState<Record<string, unknown> | null>(null);
  const [trades, setTrades] = useState<Trade[]>([]);
  const [before, setBefore] = useState<number | null>(null);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const [catalogVersion, setCatalogVersion] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);
  const selectionRef = useRef('');
  const olderRef = useRef<AbortController | null>(null);
  selectionRef.current = open ? selected : '';

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    fetch(`/api/opcoes/catalogo${catalogVersion ? '?atualizar=true' : ''}`, { signal: controller.signal }).then(async r => {
      if (!r.ok) throw new Error('Catálogo indisponível');
      return r.json() as Promise<{ instrumentos: Instrument[] }>;
    }).then(data => { setInstruments(data.instrumentos); setError(''); }).catch(e => { if (!controller.signal.aborted) setError(String(e)); });
    return () => controller.abort();
  }, [open, catalogVersion]);
  useEffect(() => {
    if (!open) return;
    const timer = window.setInterval(() => setCatalogVersion(v => v + 1), 60000);
    return () => window.clearInterval(timer);
  }, [open]);
  useEffect(() => {
    if (!open) return;
    let active = true; let timer: number; let controller: AbortController;
    const refresh = async () => {
      controller = new AbortController();
      try {
        const r = await fetch(`/api/opcoes/resumos?moeda=${currency}`, { signal: controller.signal });
        if (!r.ok) throw new Error('Cotações indisponíveis');
        const data = await r.json() as { resumos: Summary[] };
        if (active) setSummaries(data.resumos);
      } catch (e) { if (active && !controller.signal.aborted) setError(String(e)); }
      if (active) timer = window.setTimeout(() => { void refresh(); }, 15000);
    };
    void refresh();
    return () => { active = false; controller?.abort(); window.clearTimeout(timer); };
  }, [open, currency]);
  const expiries = useMemo(() => [...new Set(instruments.filter(i => i.settlement_currency === currency).map(i => i.expiration_timestamp))].sort((a, b) => a - b), [instruments, currency]);
  useEffect(() => { if (!expiries.includes(Number(expiry))) setExpiry(expiries.length ? String(expiries[0]) : ''); }, [expiries, expiry]);
  const rows = useMemo(() => instruments.filter(i => i.settlement_currency === currency && i.expiration_timestamp === Number(expiry)).sort((a, b) => a.strike - b.strike || a.option_type.localeCompare(b.option_type)), [instruments, currency, expiry]);
  const summaryMap = useMemo(() => new Map(summaries.map(s => [s.instrument_name, s])), [summaries]);
  const current = instruments.find(i => i.instrument_name === selected);
  useEffect(() => { if (selected && !rows.some(i => i.instrument_name === selected)) setSelected(''); }, [rows, selected]);

  useEffect(() => {
    if (!open || !selected) return;
    let active = true; let socket: WebSocket | undefined; let timer: number; let attempts = 0;
    const controller = new AbortController();
    setBook(null); setTicker(null); setTrades([]); setBefore(null); setError(''); setStatus('Conectando');
    const loadRecent = () => fetch(`/api/opcoes/negocios?instrumento=${encodeURIComponent(selected)}`, { signal: controller.signal }).then(async r => {
      if (!r.ok) throw new Error('Histórico de negócios indisponível');
      return r.json() as Promise<{ negocios: Trade[]; proximo_antes: number | null }>;
    }).then(data => {
      if (!active) return;
      setTrades(old => { const all = new Map(old.map(t => [t.trade_id, t])); for (const t of data.negocios) if (!all.has(t.trade_id)) all.set(t.trade_id, t); return [...all.values()].sort((a, b) => b.trade_seq - a.trade_seq).slice(0, 500); });
      setBefore(data.proximo_antes);
    }).catch(e => { if (active && !controller.signal.aborted) setError(String(e)); });
    const connect = () => {
      socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/opcoes/ao-vivo?instrumento=${encodeURIComponent(selected)}`);
      socket.onmessage = event => {
        if (!active) return;
        try {
          const msg = JSON.parse(String(event.data));
          if (msg.tipo === 'conectado') { setStatus('Conectado'); attempts = 0; void loadRecent(); }
          if (msg.tipo === 'livro') setBook(msg.dados as Book);
          if (msg.tipo === 'ticker') setTicker(msg.dados as Record<string, unknown>);
          if (msg.tipo === 'catalogo_alterado') setCatalogVersion(v => v + 1);
          if (msg.tipo === 'negocios' && Array.isArray(msg.dados)) setTrades(old => {
            const all = new Map(old.map(t => [t.trade_id, t]));
            for (const trade of msg.dados as Trade[]) if (trade.instrument_name === selected) all.set(trade.trade_id, trade);
            return [...all.values()].sort((a, b) => b.trade_seq - a.trade_seq).slice(0, 500);
          });
        } catch { socket?.close(); }
      };
      socket.onerror = () => socket?.close();
      socket.onclose = () => {
        if (!active) return;
        setBook(null); setTicker(null); setStatus('Conexão interrompida; reconectando');
        timer = window.setTimeout(connect, Math.min(30000, 1000 * 2 ** Math.min(attempts++, 5)));
      };
    };
    connect();
    return () => { active = false; controller.abort(); olderRef.current?.abort(); olderRef.current = null; window.clearTimeout(timer); socket?.close(); };
  }, [open, selected]);

  const more = useCallback(async () => {
    if (!selected || before === null || loadingMore) return;
    const name = selected; setLoadingMore(true);
    const controller = new AbortController(); olderRef.current = controller;
    try {
      const r = await fetch(`/api/opcoes/negocios?instrumento=${encodeURIComponent(name)}&antes=${before}`, { signal: controller.signal });
      if (!r.ok) throw new Error('Histórico indisponível');
      const data = await r.json() as { negocios: Trade[]; proximo_antes: number | null };
      if (controller.signal.aborted || name !== selectionRef.current) return;
      setTrades(old => { const all = new Map(old.map(t => [t.trade_id, t])); for (const t of data.negocios) all.set(t.trade_id, t); return [...all.values()].sort((a, b) => b.trade_seq - a.trade_seq).slice(-500); });
      setBefore(data.proximo_antes);
    } catch (e) { if (!controller.signal.aborted && name === selectionRef.current) setError(String(e)); } finally { setLoadingMore(false); }
  }, [selected, before, loadingMore]);

  return <>
    {open && <div className="options-overlay" role="dialog" aria-modal="true" aria-label="Opções BTC">
      <div className="options-panel">
        <header><strong>Opções BTC · Deribit</strong><button type="button" onClick={() => { setOpen(false); setSelected(''); }}>Fechar</button></header>
        <div className="options-content">
          <div className="options-filters"><label>Liquidação <select value={currency} onChange={e => { setCurrency(e.target.value as 'BTC' | 'USDC'); setSelected(''); }}>{['BTC', 'USDC'].map(c => <option key={c}>{c}</option>)}</select></label>
          <label>Vencimento <select value={expiry} onChange={e => { setExpiry(e.target.value); setSelected(''); }}>{expiries.map(x => <option key={x} value={x}>{fmtTime(x)}</option>)}</select></label>
          <button type="button" onClick={() => setCatalogVersion(v => v + 1)}>Atualizar catálogo</button></div>
          {error && <p role="alert">{error}</p>}
          <div className="options-columns"><section className="options-chain"><table><thead><tr><th>Strike</th><th>Tipo</th><th>Bid</th><th>Ask</th><th>Último</th></tr></thead><tbody>{rows.map(i => { const s = summaryMap.get(i.instrument_name); return <tr key={i.instrument_name} onClick={() => setSelected(i.instrument_name)} className={selected === i.instrument_name ? 'selected' : ''}><td><button type="button" onClick={() => setSelected(i.instrument_name)}>{i.strike}</button></td><td>{i.option_type}</td><td>{fmtPrice(s?.bid_price, i.settlement_currency)}</td><td>{fmtPrice(s?.ask_price, i.settlement_currency)}</td><td>{fmtPrice(s?.last, i.settlement_currency)}</td></tr>; })}</tbody></table></section>
          <section className="options-detail">{!current ? <p>Selecione um contrato para acompanhar o livro e os negócios.</p> : <><h3>{current.instrument_name}</h3><p>{status} · Preço em {current.settlement_currency} · Tamanho {formatBtc(current.contract_size)} BTC</p>
            <p>Bid {fmtPrice(book?.bids[0]?.[0], current.settlement_currency)} · Ask {fmtPrice(book?.asks[0]?.[0], current.settlement_currency)} · Último {fmtPrice(ticker?.last_price as number | undefined, current.settlement_currency)}</p>
            <p>Livro: {book ? fmtTime(book.origem_ms) : 'aguardando estado atual'}</p>
            <div className="options-books">{(['bids', 'asks'] as const).map(side => <div key={side}><strong>{side === 'bids' ? 'Compra' : 'Venda'}</strong><table><thead><tr><th>Preço</th><th>Quantidade BTC</th></tr></thead><tbody>{book?.[side].map(([p, q]) => <tr key={p}><td>{fmtPrice(p, current.settlement_currency)}</td><td>{formatBtc(q)}</td></tr>)}</tbody></table></div>)}</div>
            <h4>Negócios</h4><p>O histórico depende da disponibilidade da Deribit e pode conter publicações atrasadas.</p><table><thead><tr><th>Horário UTC</th><th>Lado</th><th>Preço</th><th>Quantidade BTC</th></tr></thead><tbody>{trades.map(t => <tr key={t.trade_id}><td>{fmtTime(t.timestamp)}</td><td>{t.direction}</td><td>{fmtPrice(t.price, current.settlement_currency)}</td><td>{formatBtc(t.amount)}</td></tr>)}</tbody></table>
            {before !== null && <button type="button" disabled={loadingMore} onClick={() => { void more(); }}>Carregar negócios anteriores</button>}</>}</section></div>
        </div>
      </div>
    </div>}
  </>;
}
