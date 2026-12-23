"""Monitor público de opções BTC; mantém amostras e negócios em SQLite."""

import asyncio
import json
import logging
import shutil
import threading
import time
import uuid
from pathlib import Path

import websockets

from coleta_opcoes import (DATABASE, abrir_banco, agora_ms, consultar_catalogo,
                           consultar_resumos, registrar_evento, salvar_cotacoes,
                           salvar_instrumentos, salvar_negocios, recuperar_intervalo, salvar_livros,
                           salvar_eventos_livros, registrar_sessao_livros, auditar_sequencias,
                           consultar_integridade, recuperar_sequencia)
from monitor_livros import MonitorLivros
from fluxo_deribit import Autenticacao

LOG = logging.getLogger(__name__)
WEBSOCKET = 'wss://www.deribit.com/ws/api/v2'


class MonitorOpcoes:
    def __init__(self, banco=DATABASE, intervalo=15):
        self.banco = Path(banco)
        self._banco_iniciado = False
        self.intervalo = intervalo
        self.catalogo = []
        self.pendentes_catalogo = {}
        self.tarefas = []
        self.situacao = {'catalogo_ms': None, 'cotacoes_ms': None,
                         'negocios_conectado': False, 'erro': None,
                         'historico_completo': False, 'recuperacao': 'não iniciada',
                         'resumos_ausentes': None, 'ultimo_negocio_recebido_ms': None}
        self.checkpoint = None
        self.recuperacao = None
        self.interromper = threading.Event()
        self.dono = uuid.uuid4().hex
        self.livros = MonitorLivros(self)
        self.situacao.update(intervalo_feed=self.livros.autenticacao.intervalo,
                            autenticacao_necessaria=self.livros.autenticacao.intervalo != 'raw',
                            lacunas_sequencia=None, negocios_faltantes=None, lacunas_livros=None,
                            negocios_sem_sequencia=None,
                            limite='Cobertura anterior desconhecida; interrupções do livro não são recuperáveis pela API pública')

    def _executar(self, funcao, *args, **kwargs):
        db = abrir_banco(self.banco, inicializar=not self._banco_iniciado)
        self._banco_iniciado = True
        try:
            if funcao in (salvar_cotacoes, salvar_negocios, salvar_instrumentos, recuperar_intervalo, salvar_livros,
                           salvar_eventos_livros, registrar_sessao_livros, recuperar_sequencia):
                self._verificar_espaco()
            if funcao in (recuperar_intervalo, recuperar_sequencia):
                kwargs['verificar_espaco'] = self._verificar_espaco
            return funcao(db, *args, **kwargs)
        finally:
            db.close()

    def _verificar_espaco(self):
        if shutil.disk_usage(self.banco.parent).free < 5 * 1024 * 1024 * 1024:
            raise OSError('Espaço livre inferior a 5 GiB; coleta suspensa')

    async def iniciar(self):
        self.interromper.clear()
        def obter_lease(db):
            instante = agora_ms()
            with db:
                db.execute('''INSERT INTO monitor_lease(id, dono, expira_ms) VALUES (1, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET dono=excluded.dono, expira_ms=excluded.expira_ms
                    WHERE monitor_lease.expira_ms < ? OR monitor_lease.dono=excluded.dono''',
                           (self.dono, instante + 60000, instante))
                row = db.execute('SELECT dono FROM monitor_lease WHERE id=1').fetchone()
                if row is None or row[0] != self.dono:
                    raise RuntimeError('Outro monitor já está usando este banco')
        self.obter_lease = obter_lease
        await asyncio.to_thread(self._executar, obter_lease)
        await asyncio.to_thread(self._executar, auditar_sequencias)
        self.situacao.update(await asyncio.to_thread(self._executar, consultar_integridade))
        def ultimo(db):
            row = db.execute("SELECT MAX(timestamp_ms) FROM eventos WHERE tipo='checkpoint_feed'").fetchone()
            return row[0]
        self.checkpoint = await asyncio.to_thread(self._executar, ultimo)
        await asyncio.to_thread(self._executar, registrar_evento, 'inicio', 'Monitor iniciado; cobertura anterior não comprovada')
        self.tarefas = [asyncio.create_task(self._amostrar()), asyncio.create_task(self._negocios()),
                        asyncio.create_task(self.livros.executar()), asyncio.create_task(self.livros.fotografar()),
                        asyncio.create_task(self._renovar_lease())]

    async def parar(self):
        self.interromper.set()
        for tarefa in self.tarefas:
            tarefa.cancel()
        await asyncio.gather(*self.tarefas, return_exceptions=True)
        if self.recuperacao is not None:
            await asyncio.gather(self.recuperacao, return_exceptions=True)
        self.situacao['negocios_conectado'] = False
        await asyncio.to_thread(self._executar, registrar_evento, 'fim', 'Monitor encerrado; intervalo seguinte não é coletado')
        def liberar(db):
            with db:
                db.execute('DELETE FROM monitor_lease WHERE id=1 AND dono=?', (self.dono,))
        await asyncio.to_thread(self._executar, liberar)

    async def _renovar_lease(self):
        while True:
            await asyncio.sleep(15)
            try:
                await asyncio.to_thread(self._executar, self.obter_lease)
                self.situacao.update(await asyncio.to_thread(self._executar, consultar_integridade))
                if self.recuperacao is None and self.situacao['negocios_conectado']:
                    def ha_lacunas(db):
                        return (db.execute('SELECT 1 FROM lacunas WHERE recuperada=0 LIMIT 1').fetchone() is not None
                                or db.execute('SELECT 1 FROM lacunas_sequencia LIMIT 1').fetchone() is not None)
                    if await asyncio.to_thread(self._executar, ha_lacunas):
                        self.recuperacao = asyncio.create_task(self._recuperar())
            except Exception as exc:
                self.interromper.set()
                self.situacao['negocios_conectado'] = False
                await self._evento('falha_lease', f'{type(exc).__name__}: {exc}')
                for tarefa in self.tarefas:
                    if tarefa is not asyncio.current_task():
                        tarefa.cancel()
                return

    async def _evento(self, tipo, detalhe):
        LOG.warning('%s: %s', tipo, detalhe)
        self.situacao['erro'] = str(detalhe)
        try:
            await asyncio.to_thread(self._executar, registrar_evento, tipo, detalhe)
        except Exception:
            LOG.exception('Falha ao registrar evento do coletor')

    async def _amostrar(self):
        proximo_catalogo = 0
        while True:
            inicio = time.monotonic()
            try:
                if inicio >= proximo_catalogo or not self.catalogo:
                    catalogo = await asyncio.to_thread(consultar_catalogo)
                    # Eventos de criação podem chegar enquanto a API REST estiver em cache.
                    atuais = {item['instrument_name']: item for item in catalogo}
                    self.pendentes_catalogo = {nome: item for nome, item in self.pendentes_catalogo.items()
                                               if nome not in atuais and item['expiration_timestamp'] > agora_ms()}
                    catalogo = list({**atuais, **self.pendentes_catalogo}.values())
                    instante = agora_ms()
                    await asyncio.to_thread(self._executar, salvar_instrumentos, catalogo, instante)
                    self.catalogo = list({**{item['instrument_name']: item for item in catalogo},
                                          **self.pendentes_catalogo}.values())
                    self.situacao['catalogo_ms'] = instante
                    proximo_catalogo = time.monotonic() + 60
                catalogo = self.catalogo
                resumos = await asyncio.to_thread(consultar_resumos, catalogo)
                nomes = {item['instrument_name'] for item in catalogo}
                instante = agora_ms()
                vistos = await asyncio.to_thread(self._executar, salvar_cotacoes, resumos, nomes, instante)
                self.situacao['resumos_ausentes'] = len(nomes - vistos)
                self.situacao['cotacoes_ms'] = instante
            except Exception as exc:
                await self._evento('falha_amostragem', f'{type(exc).__name__}: {exc}')
            await asyncio.sleep(max(0.1, self.intervalo - (time.monotonic() - inicio)))

    async def _negocios(self):
        autenticacao = Autenticacao()
        canais = [f'trades.option.any.{autenticacao.intervalo}',
                  f'trades.BTC-PERPETUAL.{autenticacao.intervalo}',
                  'instrument.creation.option.any']
        while True:
            try:
                async with websockets.connect(WEBSOCKET, open_timeout=15, ping_interval=20, ping_timeout=20) as ws:
                    await autenticacao.iniciar(ws)
                    await ws.send(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'public/subscribe',
                                              'params': {'channels': canais}}))
                    prazo_assinatura = time.monotonic() + 15
                    while True:
                        await autenticacao.verificar(ws)
                        if prazo_assinatura is not None and time.monotonic() >= prazo_assinatura:
                            raise TimeoutError('Assinatura de negócios sem confirmação em 15 segundos')
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 1)
                        except TimeoutError:
                            continue
                        mensagem = json.loads(raw)
                        if autenticacao.resposta(mensagem):
                            continue
                        if mensagem.get('id') == 1:
                            if mensagem.get('error') or set(mensagem.get('result', [])) != set(canais):
                                raise RuntimeError(f'Subscrição incompleta: {mensagem}')
                            self.situacao['negocios_conectado'] = True
                            prazo_assinatura = None
                            instante = agora_ms()
                            if self.checkpoint is not None:
                                def inserir_lacuna(db):
                                    with db:
                                        db.execute('INSERT INTO lacunas(inicio_ms, fim_ms) VALUES (?, ?)',
                                                   (max(0, self.checkpoint - 60000), instante))
                                await asyncio.to_thread(self._executar, inserir_lacuna)
                            if self.recuperacao is None:
                                self.recuperacao = asyncio.create_task(self._recuperar())
                            self.checkpoint = instante
                            await asyncio.to_thread(self._executar, registrar_evento, 'checkpoint_feed', 'Assinatura estabelecida')
                            continue
                        if mensagem.get('method') != 'subscription':
                            continue
                        params = mensagem.get('params', {})
                        canal, dados = params.get('channel', ''), params.get('data')
                        if canal.startswith(('trades.option.', 'trades.BTC-PERPETUAL.')):
                            if (not isinstance(dados, list) or any(not isinstance(item, dict)
                                    or not isinstance(item.get('instrument_name'), str) for item in dados)):
                                raise ValueError('Evento de negócios inválido')
                            instante = agora_ms()
                            relevantes = [item for item in dados if isinstance(item, dict)
                                          and isinstance(item.get('instrument_name'), str)
                                          and item['instrument_name'].startswith(('BTC-', 'BTC_'))]
                            if relevantes:
                                await asyncio.to_thread(self._executar, salvar_negocios, relevantes, instante,
                                                        mensagem=raw, sessao=self.dono)
                                self.situacao.update(await asyncio.to_thread(self._executar, consultar_integridade))
                                if self.situacao['lacunas_sequencia'] and self.recuperacao is None:
                                    self.recuperacao = asyncio.create_task(self._recuperar())
                                self.situacao['ultimo_negocio_recebido_ms'] = instante
                            if self.checkpoint is None or instante - self.checkpoint >= 15000:
                                await asyncio.to_thread(self._executar, registrar_evento, 'checkpoint_feed', 'Negócios gravados')
                                self.checkpoint = instante
                        elif canal == 'instrument.creation.option.any' and isinstance(dados, dict) and dados.get('base_currency') == 'BTC':
                            await asyncio.to_thread(self._executar, salvar_instrumentos, [dados], agora_ms())
                            self.pendentes_catalogo[dados['instrument_name']] = dados
                            self.catalogo = [item for item in self.catalogo
                                             if item['instrument_name'] != dados['instrument_name']] + [dados]
                raise ConnectionError('WebSocket encerrado')
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.situacao['negocios_conectado'] = False
                await self._evento('lacuna_negocios', f'{type(exc).__name__}: {exc}; recuperação não comprovada')
                await asyncio.sleep(5)

    async def _recuperar(self):
        self.situacao['recuperacao'] = 'em andamento'
        try:
            erros = []
            def proxima(db):
                return db.execute('SELECT id, inicio_ms, fim_ms FROM lacunas WHERE recuperada=0 ORDER BY id LIMIT 1').fetchone()
            while not self.interromper.is_set():
                lacuna = await asyncio.to_thread(self._executar, proxima)
                if lacuna is None:
                    break
                identificador, inicio, fim = lacuna
                moedas = {'BTC', 'USDC'} | {item.get('settlement_currency') for item in self.catalogo}
                try:
                    for moeda in sorted(x for x in moedas if isinstance(x, str) and x):
                        await asyncio.to_thread(self._executar, recuperar_intervalo, moeda, inicio, fim,
                                                interromper=self.interromper)
                except Exception as exc:
                    erros.append(f'Intervalo temporal: {type(exc).__name__}: {exc}')
                    def falhar(db):
                        with db:
                            db.execute('UPDATE lacunas SET erro=? WHERE id=?', (erros[-1], identificador))
                    await asyncio.to_thread(self._executar, falhar)
                    break  # A falha temporal não impede recuperar sequências conhecidas.
                def concluir(db):
                    with db:
                        db.execute('UPDATE lacunas SET recuperada=1, erro=NULL WHERE id=?', (identificador,))
                await asyncio.to_thread(self._executar, concluir)
            # Reconsulta cada faixa pendente, inclusive negócios com publicação tardia.
            # Uma página vazia jamais elimina a faixa faltante.
            def sequencias(db):
                return db.execute('SELECT instrumento,inicio,fim FROM lacunas_sequencia ORDER BY instrumento,inicio').fetchall()
            for nome, inicio, fim in await asyncio.to_thread(self._executar, sequencias):
                if self.interromper.is_set():
                    break
                try:
                    await asyncio.to_thread(self._executar, recuperar_sequencia, nome, inicio, fim,
                                            interromper=self.interromper)
                except Exception as exc:
                    erros.append(f'{nome}: {type(exc).__name__}: {exc}')
            self.situacao.update(await asyncio.to_thread(self._executar, consultar_integridade))
            if erros:
                raise RuntimeError('; '.join(erros[:5]))
            self.situacao['recuperacao'] = ('sequências verificadas no intervalo observado; histórico anterior desconhecido'
                                           if not self.situacao['lacunas_sequencia'] else 'sequências pendentes')
        except Exception as exc:
            self.situacao['recuperacao'] = 'falhou; lacuna não resolvida'
            await self._evento('falha_recuperacao', f'{type(exc).__name__}: {exc}')
        finally:
            self.recuperacao = None
