"""Regressões de perda silenciosa, replay e confirmação durável de eventos."""

import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from coleta_opcoes import (abrir_banco, salvar_negocios, consultar_integridade, recuperar_sequencia,
                           auditar_sequencias, salvar_cotacoes, registrar_sessao_livros)
from fluxo_deribit import Autenticacao
from livros_opcoes import Livro, LivroInvalido
from monitor_livros import MonitorLivros
from monitor_opcoes import MonitorOpcoes

NOME = 'BTC-1JAN30-100000-P'


def negocio(seq, **outros):
    return dict(instrument_name=NOME, trade_id=str(seq), trade_seq=seq, timestamp=100 + seq,
                direction='buy', price=0.01, amount=1, **outros)


def snapshot():
    return dict(instrument_name=NOME, type='snapshot', timestamp=100, change_id=10,
                bids=[['new', 0.01, 1]], asks=[['new', 0.03, 2]])


def alteracao(**outros):
    valor = dict(instrument_name=NOME, type='change', timestamp=101, prev_change_id=10,
                 change_id=12, bids=[['change', 0.01, 3]], asks=[])
    return {**valor, **outros}


class IntegridadeTests(unittest.TestCase):
    def setUp(self):
        self.db = abrir_banco(':memory:')

    def tearDown(self):
        self.db.close()

    def test_salto_fica_pendente_ate_chegar_negocio_ausente(self):
        salvar_negocios(self.db, [negocio(10), negocio(13)], 200)
        self.assertEqual(consultar_integridade(self.db)['negocios_faltantes'], 2)
        salvar_negocios(self.db, [negocio(12), negocio(11), negocio(10)], 201)
        self.assertEqual(consultar_integridade(self.db)['negocios_faltantes'], 0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM negocios').fetchone()[0], 4)

    def test_atrasados_antes_da_primeira_observacao_tambem_detectam_faixa(self):
        salvar_negocios(self.db, [negocio(15), negocio(11)], 200)
        self.assertEqual(self.db.execute('SELECT inicio,fim FROM lacunas_sequencia').fetchone(), (12, 14))
        salvar_negocios(self.db, [negocio(13)], 201)
        self.assertEqual(self.db.execute('SELECT inicio,fim FROM lacunas_sequencia ORDER BY inicio').fetchall(), [(12, 12), (14, 14)])

    def test_sequencia_ausente_e_duplicatas_conflitantes_nao_passam(self):
        salvar_negocios(self.db, [negocio(10)], 200)
        for ruim in ({**negocio(11), 'trade_seq': None}, {**negocio(10), 'price': 99},
                     {**negocio(10), 'trade_id': 'outro'}, {**negocio(11), 'timestamp': True}):
            with self.assertRaises(ValueError):
                salvar_negocios(self.db, [negocio(11), ruim], 200)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM negocios').fetchone()[0], 1)

    @patch('coleta_opcoes.time.sleep')
    def test_pagina_sem_has_more_nao_prova_recuperacao(self, _):
        salvar_negocios(self.db, [negocio(10), negocio(13)], 200)
        with self.assertRaisesRegex(RuntimeError, 'ainda ausentes'):
            recuperar_sequencia(self.db, NOME, 11, 12,
                                fetch=lambda p: {'trades': [negocio(11)], 'has_more': False})
        self.assertEqual(self.db.execute('SELECT inicio,fim FROM lacunas_sequencia').fetchone(), (12, 12))
        recuperar_sequencia(self.db, NOME, 12, 12,
                            fetch=lambda p: {'trades': [negocio(12)], 'has_more': False})
        self.assertEqual(consultar_integridade(self.db)['lacunas_sequencia'], 0)

    @patch('coleta_opcoes.time.sleep')
    def test_recuperacao_pagina_por_sequencia_e_rejeita_outro_instrumento(self, _):
        salvar_negocios(self.db, [negocio(1), negocio(1003)], 2000)
        chamadas = []
        def fetch(p):
            chamadas.append((p['start_seq'], p['end_seq']))
            return {'trades': [negocio(s) for s in reversed(range(p['start_seq'], p['end_seq'] + 1))], 'has_more': False}
        recuperar_sequencia(self.db, NOME, 2, 1002, fetch=fetch)
        self.assertEqual(chamadas, [(2, 1001), (1002, 1002)])
        self.assertEqual(consultar_integridade(self.db)['lacunas_sequencia'], 0)
        with self.assertRaises(ValueError):
            recuperar_sequencia(self.db, NOME, 2, 2,
                                fetch=lambda p: {'trades': [{**negocio(2), 'instrument_name': 'BTC-OUTRO'}]})

    def test_auditoria_de_dados_anteriores_preserva_lacunas_no_restart(self):
        for s in (10, 12):
            n = negocio(s)
            self.db.execute('INSERT INTO negocios VALUES (?,?,?,?,?,?)', (NOME, str(s), s, n['timestamp'], 200, json.dumps(n)))
        self.db.commit()
        auditar_sequencias(self.db)
        auditar_sequencias(self.db)
        self.assertEqual(consultar_integridade(self.db)['negocios_faltantes'], 1)

    def test_cotacoes_antigas_futuras_ou_cruzadas_nao_sao_publicadas(self):
        base = dict(instrument_name=NOME, creation_timestamp=100000, bid_price=0.01, ask_price=0.02, last=None)
        for ruim in ({**base, 'creation_timestamp': 1}, {**base, 'creation_timestamp': 110000}, {**base, 'bid_price': 0.03}):
            with self.assertRaises(ValueError):
                salvar_cotacoes(self.db, [ruim], {NOME}, 100000)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM cotacoes').fetchone()[0], 0)

    def test_sessao_sem_encerramento_nao_some_apos_restart(self):
        registrar_sessao_livros(self.db, 'antes')
        registrar_sessao_livros(self.db, 'depois')
        self.assertEqual(consultar_integridade(self.db)['lacunas_livros'], 1)
        self.assertIsNotNone(self.db.execute("SELECT fim_ms FROM sessoes_livros WHERE sessao='antes'").fetchone()[0])

    def test_livro_recusa_nivel_inexistente_cruzamento_e_regressao_sem_mutacao(self):
        ruins = [alteracao(bids=[['change', 0.02, 1]]), alteracao(bids=[['delete', 0.02, 0]]),
                 alteracao(bids=[['new', 0.01, 2]]), alteracao(bids=[['new', 0.04, 1]]),
                 alteracao(change_id=9)]
        for evento in ruins:
            livro = Livro(NOME)
            livro.aplicar(snapshot())
            antes = livro.bids.copy(), livro.asks.copy()
            with self.assertRaises(LivroInvalido):
                livro.aplicar(evento)
            self.assertEqual((livro.bids, livro.asks), antes)
            self.assertFalse(livro.valido)

    def test_horario_regressivo_nao_invalida_sequencia_continua(self):
        livro = Livro(NOME)
        livro.aplicar(snapshot())
        livro.aplicar(alteracao(timestamp=99))
        self.assertTrue(livro.valido)


class FluxoTests(unittest.IsolatedAsyncioTestCase):
    async def test_lote_preserva_cada_evento_e_so_publica_depois_do_commit(self):
        with tempfile.TemporaryDirectory() as pasta, patch.dict(os.environ, {}, clear=True):
            principal = MonitorOpcoes(Path(pasta) / 'db.sqlite3')
            monitor = principal.livros
            monitor.sessao = 'lote'
            eventos = [(NOME, 'book.teste.100ms', snapshot(), json.dumps(snapshot()), 100)]
            for i in range(11, 511):
                dados = alteracao(prev_change_id=i - 1, change_id=i, timestamp=i + 100,
                                  bids=[['change', 0.01, i]])
                eventos.append((NOME, 'book.teste.100ms', dados, json.dumps(dados), i + 100))
            original = principal._executar
            def verificar_commit(funcao, *args):
                self.assertNotIn(NOME, monitor.livros)
                return original(funcao, *args)
            with patch.object(principal, '_executar', side_effect=verificar_commit):
                await monitor._receber_lote(eventos)
            db = abrir_banco(principal.banco)
            try:
                self.assertEqual(db.execute('SELECT mensagem FROM mensagens_mercado ORDER BY id').fetchall(),
                                 [(e[3],) for e in eventos])
                self.assertEqual(monitor.livros[NOME].change_id, 510)
                self.assertEqual(consultar_integridade(db)['lacunas_livros'], 0)
            finally:
                db.close()

    async def test_consumidor_websocket_persiste_fila_e_encerra_sem_travar(self):
        with tempfile.TemporaryDirectory() as pasta, patch.dict(os.environ, {}, clear=True):
            principal = MonitorOpcoes(Path(pasta) / 'db.sqlite3')
            principal.catalogo = [dict(instrument_name=NOME, is_active=True,
                                       expiration_timestamp=9999999999999)]
            monitor = principal.livros
            fila = asyncio.Queue()
            class Socket:
                async def send(self, raw):
                    mensagem = json.loads(raw)
                    await fila.put(json.dumps(dict(id=mensagem['id'], result=mensagem['params']['channels'])))
                    for dados in [snapshot()] + [alteracao(prev_change_id=i-1, change_id=i,
                                                          timestamp=i+100, bids=[['change', 0.01, i]])
                                                  for i in range(11, 111)]:
                        await fila.put(json.dumps(dict(method='subscription', params=dict(
                            channel=f'book.{NOME}.100ms', data=dados))))
                def __aiter__(self):
                    return self
                async def __anext__(self):
                    return await fila.get()
                async def __aenter__(self):
                    return self
                async def __aexit__(self, *args):
                    pass
                async def close(self):
                    pass
            with patch('monitor_livros.websockets.connect', return_value=Socket()):
                tarefa = asyncio.create_task(monitor.executar())
                try:
                    async with asyncio.timeout(5):
                        while monitor.status['eventos_persistidos'] < 101:
                            await asyncio.sleep(0.01)
                    self.assertEqual(monitor.livros[NOME].change_id, 110)
                finally:
                    tarefa.cancel()
                    await asyncio.wait_for(asyncio.gather(tarefa, return_exceptions=True), 3)
            db = abrir_banco(principal.banco)
            try:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM mensagens_mercado').fetchone()[0], 101)
                self.assertEqual(consultar_integridade(db)['lacunas_livros'], 1)
            finally:
                db.close()

    async def test_eventos_intermediarios_duraveis_e_replay(self):
        with tempfile.TemporaryDirectory() as pasta, patch.dict(os.environ, {}, clear=True):
            principal = MonitorOpcoes(Path(pasta) / 'db.sqlite3')
            monitor = principal.livros
            monitor.sessao = 'teste'
            for dados in (snapshot(), alteracao(), alteracao(prev_change_id=12, change_id=13,
                                                           bids=[['delete', 0.01, 0]])):
                raw = json.dumps({'params': {'data': dados}})
                await monitor._receber(NOME, 'book.teste.100ms', dados, raw)
            db = abrir_banco(principal.banco)
            try:
                eventos = db.execute('SELECT mensagem,erro FROM mensagens_mercado ORDER BY id').fetchall()
                self.assertEqual(len(eventos), 3)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM livros').fetchone()[0], 0)
                replay = Livro(NOME)
                for raw, erro in eventos:
                    self.assertIsNone(erro)
                    replay.aplicar(json.loads(raw)['params']['data'])
                self.assertEqual(replay.retrato(), monitor.livros[NOME].retrato())
                dados = alteracao(prev_change_id=11, change_id=14)
                await monitor._receber(NOME, 'book.teste.100ms', dados, json.dumps(dados))
                self.assertFalse(monitor.livros[NOME].valido)
                self.assertEqual(consultar_integridade(db)['lacunas_livros'], 1)
                await monitor._receber(NOME, 'book.teste.100ms', snapshot(), json.dumps(snapshot()))
                self.assertTrue(monitor.livros[NOME].valido)
                self.assertEqual(consultar_integridade(db)['lacunas_livros'], 1)
            finally:
                db.close()

    async def test_falha_de_persistencia_nao_disponibiliza_livro(self):
        principal = SimpleNamespace(_executar=lambda *args: (_ for _ in ()).throw(OSError('disco cheio')))
        with patch.dict(os.environ, {}, clear=True):
            monitor = MonitorLivros(principal)
        with self.assertRaises(OSError):
            await monitor._receber(NOME, 'book.teste.100ms', snapshot(), '{}')
        self.assertNotIn(NOME, monitor.livros)

    async def test_assinatura_sem_ack_e_snapshot_sem_confirmacao_tem_prazo(self):
        principal = SimpleNamespace(catalogo=[])
        with patch.dict(os.environ, {}, clear=True):
            monitor = MonitorLivros(principal)
        monitor.prazos[1] = time.monotonic() - 1
        with self.assertRaisesRegex(TimeoutError, 'sem confirmação'):
            await monitor._sincronizar(AsyncMock())
        monitor.prazos.clear()
        monitor.aguardando_snapshot[NOME] = time.monotonic() - 1
        with self.assertRaisesRegex(TimeoutError, 'Snapshot inicial'):
            await monitor._sincronizar(AsyncMock())

    async def test_auth_sem_fallback_silencioso_e_renovacao(self):
        with patch.dict(os.environ, {'DERIBIT_CLIENT_ID': 'id', 'DERIBIT_CLIENT_SECRET': 'segredo'}, clear=True):
            auth = Autenticacao()
        ws = AsyncMock()
        ws.recv.return_value = json.dumps({'id': -1, 'result': {'expires_in': 900}})
        await auth.iniciar(ws)
        self.assertEqual(auth.intervalo, 'raw')
        self.assertIn('trade:none', json.loads(ws.send.call_args.args[0])['params']['scope'])
        auth.renovar_em = time.monotonic() - 1
        await auth.verificar(ws)
        self.assertIsNotNone(auth.prazo)
        auth.prazo = time.monotonic() - 1
        with self.assertRaises(TimeoutError):
            await auth.verificar(ws)
        ws.recv.return_value = json.dumps({'id': -1, 'error': {'message': 'segredo'}})
        with self.assertRaisesRegex(RuntimeError, '^Autenticação Deribit recusada ou inválida$'):
            await auth.iniciar(ws)


if __name__ == '__main__':
    unittest.main()
