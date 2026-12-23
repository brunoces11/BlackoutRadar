"""Livros completos: assinatura em lotes e retratos periódicos."""

import asyncio
import json
import logging
import time

import websockets

from coleta_opcoes import agora_ms, salvar_livros
from livros_opcoes import Livro, LivroInvalido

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
        self.envio = asyncio.Lock()
        self.status = {'conectado': False, 'esperados': None, 'validos': 0,
                       'coletado_ms': None, 'erro': None}

    def desejados(self):
        return {i['instrument_name'] for i in self.principal.catalogo
                if i.get('is_active') is True and i.get('expiration_timestamp', 0) > agora_ms()}

    async def executar(self):
        while True:
            sincronizador = None
            try:
                async with websockets.connect(URL, open_timeout=15, ping_interval=30, ping_timeout=20,
                                              max_queue=128, max_size=4 * 1024 * 1024) as ws:
                    self.conectado = self.status['conectado'] = True
                    sincronizador = asyncio.create_task(self._sincronizar(ws))
                    def fechar_se_falhar(tarefa):
                        if not tarefa.cancelled() and tarefa.exception() is not None:
                            asyncio.create_task(ws.close())
                    sincronizador.add_done_callback(fechar_se_falhar)
                    async for raw in ws:
                        mensagem = json.loads(raw)
                        if 'id' in mensagem:
                            self._resposta(mensagem)
                        elif mensagem.get('method') == 'subscription':
                            params = mensagem.get('params', {})
                            canal = params.get('channel', '')
                            if not canal.startswith('book.') or not canal.endswith('.agg2'):
                                continue
                            nome = canal[5:-5]
                            if nome not in self.alvo:
                                continue
                            livro = self.livros.setdefault(nome, Livro(nome))
                            try:
                                livro.aplicar(params.get('data'))
                            except LivroInvalido as exc:
                                self.renovar.add(nome)
                                self.status['erro'] = f'{nome}: {exc}'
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
                if sincronizador is not None:
                    sincronizador.cancel()
                    await asyncio.gather(sincronizador, return_exceptions=True)
                self.conectado = self.status['conectado'] = False
                self.assinados.clear()
                self.renovar.clear()
                self.pedidos.clear()
                self.em_transito.clear()
                for livro in self.livros.values():
                    livro.valido = False

    async def _enviar(self, ws, metodo, nomes):
        async with self.envio:
            espera = 0.35 - (time.monotonic() - self.ultimo_envio)
            if espera > 0:
                await asyncio.sleep(espera)
            self.identificador += 1
            ident = self.identificador
            self.em_transito.update(nomes)
            self.pedidos[ident] = (metodo, set(nomes))
            canais = [f'book.{nome}.agg2' for nome in sorted(nomes)]
            await ws.send(json.dumps({'jsonrpc': '2.0', 'id': ident, 'method': metodo,
                                      'params': {'channels': canais}}))
            self.ultimo_envio = time.monotonic()

    def _resposta(self, mensagem):
        pedido = self.pedidos.pop(mensagem['id'], None)
        if pedido is None:
            return
        metodo, nomes = pedido
        self.em_transito.difference_update(nomes)
        canais = {f'book.{nome}.agg2' for nome in nomes}
        if mensagem.get('error') or set(mensagem.get('result', [])) != canais:
            raise RuntimeError(f'Assinatura de livros incompleta: {mensagem.get("error")}')
        if metodo == 'public/subscribe':
            self.assinados.update(nomes)
        else:
            self.assinados.difference_update(nomes)
            self.renovar.difference_update(nomes)
            for nome in nomes:
                self.livros.pop(nome, None)

    async def _sincronizar(self, ws):
        while True:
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
