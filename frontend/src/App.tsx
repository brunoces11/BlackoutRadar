import { useCallback, useEffect, useRef, useState } from 'react';
import type { CandlestickData, UTCTimestamp } from 'lightweight-charts';
import BtcChart from './BtcChart';
import { candles, DataChanged, type Page, type Resolution } from './api';

const stamp = (timestamp: number) => new Intl.DateTimeFormat('pt-BR', { timeZone: 'UTC', dateStyle: 'short', timeStyle: 'short' }).format(new Date(timestamp * 1000));

export default function App() {
  const [resolution, setResolution] = useState<Resolution>('1D');
  const [page, setPage] = useState<Page | null>(null);
  const [data, setData] = useState<CandlestickData<UTCTimestamp>[]>([]);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  const pageRef = useRef<Page | null>(null);
  const controllerRef = useRef<AbortController | null>(null);
  const pendingRef = useRef(false);
  const generation = useRef(0);

  useEffect(() => {
    const controller = new AbortController();
    controllerRef.current = controller;
    const current = ++generation.current;
    pendingRef.current = false;
    pageRef.current = null;
    setPage(null);
    setData([]);
    setError('');
    setLoading(true);
    candles(resolution, controller.signal).then((result) => {
      if (generation.current !== current) return;
      pageRef.current = result;
      setPage(result);
      setData(result.candles);
    }).catch((err: unknown) => {
      if (!controller.signal.aborted && generation.current === current) setError(err instanceof Error ? err.message : 'Erro ao carregar o gráfico.');
    }).finally(() => { if (!controller.signal.aborted && generation.current === current) setLoading(false); });
    return () => { controller.abort(); ++generation.current; };
  }, [resolution, retry]);

  const older = useCallback(() => {
    const currentPage = pageRef.current;
    const controller = controllerRef.current;
    if (!currentPage || currentPage.next_before === null || !controller || pendingRef.current || error) return;
    const current = generation.current;
    pendingRef.current = true;
    candles(resolution, controller.signal, currentPage.next_before, currentPage.version).then((result) => {
      if (generation.current !== current) return;
      pageRef.current = result;
      setPage(result);
      setData((previous) => [...result.candles, ...previous]);
    }).catch((err: unknown) => {
      if (!controller.signal.aborted && generation.current === current) {
        if (err instanceof DataChanged) {
          pageRef.current = null;
          setPage(null);
          setData([]);
        }
        setError(err instanceof Error ? err.message : 'Erro ao carregar histórico.');
      }
    }).finally(() => { if (generation.current === current) pendingRef.current = false; });
  }, [resolution, error]);

  return <main>
    <header>
      <div className="identity"><strong>BTC-PERPETUAL</strong><span>Deribit</span><span className="separator">·</span><span>UTC</span></div>
      <div className="periods" aria-label="Período do gráfico">
        <select aria-label="Período do gráfico" value={resolution} onChange={(event) => setResolution(event.target.value as Resolution)} title="15 e 30 minutos: consulta à Deribit; demais períodos: histórico local">
          <option value="15M">15 minutos</option><option value="30M">30 minutos</option>
          <option value="1H">1 hora</option><option value="2H">2 horas</option>
          <option value="4H">4 horas</option><option value="12H">12 horas</option>
          <option value="1D">1 dia</option><option value="1W">1 semana</option>
        </select>
      </div>
    </header>
    <section className="chart-area">
      <BtcChart data={data} resolution={resolution} onOlder={older} />
      {(loading || error) && <div className="overlay" role="status">{loading ? 'Carregando histórico…' : <><span>{error}</span><button onClick={() => setRetry((value) => value + 1)}>Tentar novamente</button></>}</div>}
    </section>
    <footer><span>{page ? `Última sessão fechada: ${stamp(page.last_closed_end)} UTC${page.incomplete_excluded ? ' · registro incompleto excluído' : ''}` : 'Histórico local'}</span><span>Histórico local · sem atualização em tempo real</span></footer>
  </main>;
}
