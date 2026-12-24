import { useEffect, useState } from 'react';

type Status = {
  monitor: { negocios_conectado: boolean; cotacoes_ms: number | null; resumos_ausentes: number | null; recuperacao: string; erro: string | null;
    historico_completo: boolean; autenticacao_necessaria: boolean; lacunas_sequencia: number | null; lacunas_livros: number | null };
  livros: { conectado: boolean; esperados: number | null; validos: number; coletado_ms: number | null; erro: string | null };
};

export default function OptionsStatus() {
  const [status, setStatus] = useState<Status | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    let controller: AbortController | undefined;
    const poll = async () => {
      controller = new AbortController();
      const timeout = window.setTimeout(() => controller?.abort(), 10000);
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
        window.clearTimeout(timeout);
        if (active) timer = window.setTimeout(() => { void poll(); }, 15000);
      }
    };
    void poll();
    return () => { active = false; controller?.abort(); window.clearTimeout(timer); };
  }, []);
  if (!status && !unavailable) return <span tabIndex={0} className="options-status waiting" title="Opções: iniciando" role="status"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="5" width="16" height="14" rx="2"/><path d="M8 9h8M8 12h8M8 15h5"/></svg><span className="status-text">Opções: iniciando</span></span>;
  const livros = status?.livros;
  const monitor = status?.monitor;
  const recente = (ms: number | null | undefined) => typeof ms === 'number' && Date.now() - ms < 45000 && ms <= Date.now() + 5000;
  const ok = !unavailable && !!monitor?.negocios_conectado && !!livros?.conectado &&
    !!livros.esperados && livros.validos === livros.esperados && recente(livros.coletado_ms) &&
    recente(monitor.cotacoes_ms) && monitor.resumos_ausentes === 0 && monitor.historico_completo === true &&
    monitor.autenticacao_necessaria === false && monitor.lacunas_sequencia === 0 && monitor.lacunas_livros === 0;
  const detail = unavailable ? 'Não foi possível consultar o monitor de opções.' :
    `Livros válidos: ${livros?.validos ?? 0}/${livros?.esperados ?? '?'}; lacunas de negócios: ${monitor?.lacunas_sequencia ?? '?'}; ` +
    `interrupções do livro: ${monitor?.lacunas_livros ?? '?'}. Histórico completo: ${monitor?.historico_completo === true ? 'sim' : 'não comprovado'}. ` +
    `${monitor?.autenticacao_necessaria ? 'Configure a autenticação Deribit para coletar na maior resolução disponível. ' : ''}` +
    `Recuperação: ${monitor?.recuperacao ?? 'desconhecida'}. ${livros?.erro || monitor?.erro || ''}`;
  return <span tabIndex={0} className={`options-status ${ok ? 'live' : 'offline'}`} title={`${ok ? 'Opções: coletando' : 'Opções: verificar coleta'} — ${detail}`} role="status">
    <svg viewBox="0 0 24 24" aria-hidden="true"><rect x="4" y="5" width="16" height="14" rx="2"/><path d="M8 9h8M8 12h8M8 15h5"/></svg><span className="status-text">{ok ? 'Opções: coletando' : 'Opções: verificar coleta'}</span>
  </span>;
}
