import { useEffect, useState } from 'react';

type Status = {
  monitor: { negocios_conectado: boolean; cotacoes_ms: number | null; resumos_ausentes: number | null; recuperacao: string; erro: string | null };
  livros: { conectado: boolean; esperados: number | null; validos: number; coletado_ms: number | null; erro: string | null };
};

export default function OptionsStatus() {
  const [status, setStatus] = useState<Status | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    const controller = new AbortController();
    const poll = async () => {
      try {
        const response = await fetch('/api/monitor-opcoes/status', { signal: controller.signal });
        if (!response.ok) throw new Error('Monitor indisponível');
        const value = await response.json() as Status;
        if (!active) return;
        setStatus(value);
        setUnavailable(false);
      } catch {
        if (active) setUnavailable(true);
      } finally {
        if (active) timer = window.setTimeout(() => { void poll(); }, 15000);
      }
    };
    void poll();
    return () => { active = false; controller.abort(); window.clearTimeout(timer); };
  }, []);
  if (!status && !unavailable) return <span className="options-status waiting">● Opções: iniciando</span>;
  const livros = status?.livros;
  const monitor = status?.monitor;
  const recente = (ms: number | null | undefined) => typeof ms === 'number' && Date.now() - ms < 45000 && ms <= Date.now() + 5000;
  const ok = !unavailable && !!monitor?.negocios_conectado && !!livros?.conectado &&
    !!livros.esperados && livros.validos === livros.esperados && recente(livros.coletado_ms) &&
    recente(monitor.cotacoes_ms) && monitor.resumos_ausentes === 0 && monitor.recuperacao?.startsWith('nenhuma lacuna');
  const detail = unavailable ? 'Não foi possível consultar o monitor de opções.' :
    `Livros válidos: ${livros?.validos ?? 0}/${livros?.esperados ?? '?'}; recuperação: ${monitor?.recuperacao ?? 'desconhecida'}. ${livros?.erro || monitor?.erro || ''}`;
  return <span tabIndex={0} className={`options-status ${ok ? 'live' : 'offline'}`} title={detail} role="status">
    {ok ? '● Opções: coletando' : '● Opções: verificar coleta'}
  </span>;
}
