"""Livros completos: assinatura em lotes e retratos periódicos."""

import asyncio
import json
import logging
import time
import uuid
from copy import copy

import websockets

from coleta_opcoes import agora_ms, salvar_livros, salvar_eventos_livros, registrar_sessao_livros
from livros_opcoes import Livro, LivroInvalido
from fluxo_deribit import Autenticacao

LOG = logging.getLogger(__name__)
URL = 'wss://www.deribit.com/ws/api/v2'


class MonitorLivros:
    def __init__(self, principal):
        self.principal = principal
        self.livros = {}
        self.conectado = False
        self.assinados = set()
        self.alvo = set()
        self.renovar = set()
        self.pedidos = {}
        self.em_transito = set()
        self.identificador = 0
        self.ultimo_envio = 0.0
        self.prazos = {}
        self.aguardando_snapshot = {}
        self.sessao = None
        self.autenticacao = Autenticacao()
        self.envio = asyncio.Lock()
        self.status = {'conectado': False, 'esperados': None, 'validos': 0,
                       'coletado_ms': None, 'erro': None, 'intervalo_feed': self.autenticacao.intervalo,
                       'eventos_persistidos': 0, 'ultimo_evento_ms': None,
                       'eventos_em_fila': 0, 'atraso_fila_ms': 0}

    def desejados(self):
        return {i['instrument_name'] for i in self.principal.catalogo
                if i.get('is_active') is True and i.get('expiration_timestamp', 0) > agora_ms()}

    async def executar(self):
        while True:
            sincronizador = None
            leitor = None
            try:
                async with websockets.connect(URL, open_timeout=15, ping_interval=30, ping_timeout=20,
                                              max_queue=128, max_size=4 * 1024 * 1024) as ws:
                    await self.autenticacao.iniciar(ws)
                    self.sessao = uuid.uuid4().hex
                    await asyncio.to_thread(self.principal._executar, registrar_sessao_livros, self.sessao)
                    sincronizador = asyncio.create_task(self._sincronizar(ws))
                    def fechar_se_falhar(tarefa):
                        if not tarefa.cancelled() and tarefa.exception() is not None:
                            asyncio.create_task(ws.close())
                    sincronizador.add_done_callback(fechar_se_falhar)
                    fila = asyncio.Queue(maxsize=4096)
                    async def ler():
                        try:
                            async for raw in ws:
                                await fila.put((raw, agora_ms()))
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            await fila.put(exc)
                        else:
                            await fila.put(None)
                    leitor = asyncio.create_task(ler())
                    fim = False
                    while not fim:
                        primeiro = await fila.get()
                        lote = [primeiro]
                        while len(lote) < 256 and not fila.empty():
                            lote.append(fila.get_nowait())
                        eventos = []
                        for item in lote:
                            if item is None:
                                fim = True
                                break
                            if isinstance(item, Exception):
                                if eventos:
                                    await self._receber_lote(eventos)
                                raise item
                            raw, recebido = item
                            mensagem = json.loads(raw)
                            if 'id' in mensagem:
                                if eventos:
                                    await self._receber_lote(eventos)
                                    eventos = []
                                if not self.autenticacao.resposta(mensagem):
                                    self._resposta(mensagem)
                            elif mensagem.get('method') == 'subscription':
                                params = mensagem.get('params', {})
                                canal = params.get('channel', '')
                                sufixo = '.' + self.autenticacao.intervalo
                                if not canal.startswith('book.') or not canal.endswith(sufixo):
                                    continue
                                nome = canal[5:-len(sufixo)]
                                if nome in self.alvo or nome in self.assinados or nome in self.livros:
                                    eventos.append((nome, canal, params.get('data'), raw, recebido))
                        if eventos:
                            await self._receber_lote(eventos)
                        self.status['eventos_em_fila'] = fila.qsize()
                    await leitor
                raise ConnectionError('Conexão dos livros encerrada')
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.conectado = self.status['conectado'] = False
                for livro in self.livros.values():
                    livro.valido = False
                self.status['erro'] = f'{type(exc).__name__}: {exc}'
                await self.principal._evento('lacuna_livros', self.status['erro'])
                await asyncio.sleep(5)
            finally:
                if leitor is not None:
                    leitor.cancel()
                    await asyncio.gather(leitor, return_exceptions=True)
                if sincronizador is not None:
                    sincronizador.cancel()
                    await asyncio.gather(sincronizador, return_exceptions=True)
                    if not sincronizador.cancelled() and sincronizador.exception() is not None:
                        self.status['erro'] = str(sincronizador.exception())
                self.conectado = self.status['conectado'] = False
                self.assinados.clear()
                self.renovar.clear()
                self.pedidos.clear()
                self.em_transito.clear()
                self.prazos.clear()
                self.aguardando_snapshot.clear()
                for livro in self.livros.values():
                    livro.valido = False
                if self.sessao is not None:
                    await asyncio.to_thread(self.principal._executar, registrar_sessao_livros,
                                            self.sessao, 'Fluxo encerrado; snapshot posterior não recupera eventos perdidos')
                    self.sessao = None

    async def _receber(self, nome, canal, dados, raw):
        await self._receber_lote([(nome, canal, dados, raw, agora_ms())])

    async def _receber_lote(self, eventos):
        novos, registros, renovar = {}, [], set()
        for nome, canal, dados, raw, recebido in eventos:
            anterior = novos.get(nome, self.livros.get(nome))
            livro = copy(anterior) if anterior is not None else Livro(nome)
            erro = None
            try:
                if anterior is not None and anterior.valido and isinstance(dados, dict) and dados.get('type') == 'snapshot':
                    raise LivroInvalido('Snapshot inesperado interrompe a continuidade')
                livro.aplicar(dados)
            except LivroInvalido as exc:
                erro = f'{nome}: {exc}'
                renovar.add(nome)
                livro.valido = False
            novos[nome] = livro
            registros.append((self.sessao, nome, canal, raw, recebido, erro))
        # Estados anteriores ficam indisponíveis enquanto o lote aguarda COMMIT.
        for nome in novos:
            if nome in self.livros:
                self.livros[nome].valido = False
        await asyncio.to_thread(self.principal._executar, salvar_eventos_livros, registros)
        self.livros.update(novos)
        self.renovar.update(renovar)
        self.status['eventos_persistidos'] += len(registros)
        self.status['ultimo_evento_ms'] = registros[-1][4]
        self.status['atraso_fila_ms'] = max(0, agora_ms() - registros[0][4])
        for registro in registros:
            if registro[-1]:
                self.status['erro'] = registro[-1]
        for nome, livro in novos.items():
            if livro.valido:
                self.aguardando_snapshot.pop(nome, None)

    async def _enviar(self, ws, metodo, nomes):
        async with self.envio:
            espera = 0.35 - (time.monotonic() - self.ultimo_envio)
            if espera > 0:
                await asyncio.sleep(espera)
            self.identificador += 1
            ident = self.identificador
            self.em_transito.update(nomes)
            self.pedidos[ident] = (metodo, set(nomes))
            self.prazos[ident] = time.monotonic() + 15
            canais = [f'book.{nome}.{self.autenticacao.intervalo}' for nome in sorted(nomes)]
            await ws.send(json.dumps({'jsonrpc': '2.0', 'id': ident, 'method': metodo,
                                      'params': {'channels': canais}}))
            self.ultimo_envio = time.monotonic()

    def _resposta(self, mensagem):
        pedido = self.pedidos.pop(mensagem['id'], None)
        self.prazos.pop(mensagem['id'], None)
        if pedido is None:
            return
        metodo, nomes = pedido
        self.em_transito.difference_update(nomes)
        canais = {f'book.{nome}.{self.autenticacao.intervalo}' for nome in nomes}
        if mensagem.get('error') or set(mensagem.get('result', [])) != canais:
            raise RuntimeError(f'Assinatura de livros incompleta: {mensagem.get("error")}')
        if metodo == 'public/subscribe':
            self.assinados.update(nomes)
            self.conectado = self.status['conectado'] = True
            for nome in nomes:
                if nome not in self.livros or not self.livros[nome].valido:
                    self.aguardando_snapshot[nome] = time.monotonic() + 30
        else:
            self.assinados.difference_update(nomes)
            self.renovar.difference_update(nomes)
            for nome in nomes:
                self.livros.pop(nome, None)
                self.aguardando_snapshot.pop(nome, None)

    async def _sincronizar(self, ws):
        while True:
            if any(time.monotonic() >= prazo for prazo in self.prazos.values()):
                raise TimeoutError('Assinatura de livros sem confirmação em 15 segundos')
            if any(time.monotonic() >= prazo for prazo in self.aguardando_snapshot.values()):
                raise TimeoutError('Snapshot inicial do livro ausente após 30 segundos')
            await self.autenticacao.verificar(ws)
            desejados = self.desejados()
            self.alvo = desejados
            remover = ((self.assinados - desejados) | self.renovar) - self.em_transito
            adicionar = desejados - self.assinados - self.em_transito - self.renovar
            for metodo, nomes in (('public/unsubscribe', remover), ('public/subscribe', adicionar)):
                lista = sorted(nomes)
                for pos in range(0, len(lista), 500):
                    await self._enviar(ws, metodo, lista[pos:pos + 500])
            await asyncio.sleep(2)

    async def fotografar(self):
        while True:
            inicio = time.monotonic()
            try:
                if not self.principal.catalogo:
                    await asyncio.sleep(1)
                    continue
                esperados = self.desejados()
                validos = [self.livros[nome].retrato() for nome in sorted(esperados)
                           if self.conectado and nome in self.livros and self.livros[nome].valido]
                instante = agora_ms()
                await asyncio.to_thread(self.principal._executar, salvar_livros,
                                        validos, len(esperados), instante)
                self.status.update(esperados=len(esperados), validos=len(validos), coletado_ms=instante)
            except Exception as exc:
                self.status['erro'] = f'{type(exc).__name__}: {exc}'
                await self.principal._evento('falha_snapshot_livros', self.status['erro'])
            await asyncio.sleep(max(0.1, self.principal.intervalo - (time.monotonic() - inicio)))
