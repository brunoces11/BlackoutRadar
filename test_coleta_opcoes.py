import sqlite3
import asyncio
import tempfile
import unittest
from pathlib import Path

from coleta_opcoes import (abrir_banco, salvar_instrumentos, salvar_cotacoes, salvar_negocios,
                           consultar_catalogo, consultar_resumos, recuperar_intervalo)
from unittest.mock import patch
from monitor_opcoes import MonitorOpcoes
from livros_opcoes import Livro, LivroInvalido
from coleta_opcoes import salvar_livros
from api_grafico import app, ciclo_vida, status_monitor_opcoes
from types import SimpleNamespace


class ColetaOpcoesTests(unittest.TestCase):
    def setUp(self):
        self.db = abrir_banco(':memory:')
        self.item = {'instrument_name': 'BTC-1JAN30-100000-P', 'base_currency': 'BTC',
                     'kind': 'option', 'option_type': 'put', 'expiration_timestamp': 1893484800000,
                     'creation_timestamp': 1, 'is_active': True, 'settlement_currency': 'BTC', 'strike': 100000}

    def tearDown(self):
        self.db.close()

    def test_cadastro_preserva_primeira_observacao(self):
        salvar_instrumentos(self.db, [self.item], 10)
        salvar_instrumentos(self.db, [dict(self.item, is_active=False)], 20)
        linha = self.db.execute('SELECT primeira_observacao_ms, observacao_ms, dados_json FROM instrumentos').fetchone()
        self.assertEqual(linha[:2], (10, 20))
        self.assertIn('false', linha[2])

    def test_lote_invalido_nao_e_publicado(self):
        with self.assertRaises(ValueError):
            salvar_instrumentos(self.db, [self.item, dict(self.item, strike=-1)], 10)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM instrumentos').fetchone()[0], 0)

    def test_cotacao_preserva_nulos_e_negocio_e_deduplicado(self):
        salvar_cotacoes(self.db, [{'instrument_name': self.item['instrument_name'],
                                   'bid_price': None, 'ask_price': 0.01, 'last': None,
                                   'creation_timestamp': 9}],
                        {self.item['instrument_name']}, 10)
        negocio = {'instrument_name': self.item['instrument_name'], 'trade_id': '1',
                   'timestamp': 12, 'trade_seq': 1, 'direction': 'buy', 'price': 0.01, 'amount': 0.1}
        salvar_negocios(self.db, [negocio, negocio], 20)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM cotacoes').fetchone()[0], 1)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM negocios').fetchone()[0], 1)

    def test_catalogo_filtra_btc_e_consulta_moedas(self):
        btc = dict(self.item, settlement_currency='BTC')
        usdc = dict(self.item, instrument_name='BTC_USDC-1JAN30-100000-C',
                    option_type='call', settlement_currency='USDC')
        eth = dict(btc, base_currency='ETH', instrument_name='ETH-1JAN30-100000-P')
        chamadas = []
        def consultar(metodo, parametros):
            chamadas.append((metodo, parametros))
            if metodo == 'get_instruments':
                return [btc, usdc, eth]
            return [{'instrument_name': parametros['currency']}]
        catalogo = consultar_catalogo(consultar)
        self.assertEqual(catalogo, [btc, usdc])
        self.assertEqual(len(consultar_resumos(catalogo, consultar)), 2)
        self.assertEqual({p['currency'] for m, p in chamadas if m == 'get_book_summary_by_currency'}, {'BTC', 'USDC'})

    def test_catalogo_rejeita_resposta_invalida(self):
        for resultado in ([], [None], [self.item, self.item]):
            with self.assertRaises(ValueError):
                consultar_catalogo(lambda *args: resultado)

    @patch('coleta_opcoes.time.sleep')
    def test_recuperacao_subdivide_intervalo_sem_pular_timestamp(self, _sleep):
        negocio = {'instrument_name': self.item['instrument_name'], 'trade_id': '1',
                   'timestamp': 11, 'trade_seq': 1, 'direction': 'buy', 'price': 0.01, 'amount': 0.1}
        def fetch(p):
            if p['start_timestamp'] == 10 and p['end_timestamp'] == 13:
                return {'trades': [negocio], 'has_more': True}
            return {'trades': [negocio] if p['start_timestamp'] <= 11 <= p['end_timestamp'] else [], 'has_more': False}
        recuperar_intervalo(self.db, 'BTC', 10, 14, fetch=fetch)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM negocios').fetchone()[0], 1)
        with self.assertRaises(RuntimeError):
            recuperar_intervalo(self.db, 'BTC', 10, 11,
                                fetch=lambda p: {'trades': [], 'has_more': True})

    def test_cotacoes_incompletas_ou_duplicadas_cancelam_lote(self):
        bom = {'instrument_name': self.item['instrument_name'], 'creation_timestamp': 5,
               'bid_price': 0.01, 'ask_price': 0.02, 'last': None}
        for lote in ([bom, bom], [bom, dict(bom, ask_price=float('nan'))],
                     [bom, {'instrument_name': self.item['instrument_name']}]):
            with self.assertRaises(ValueError):
                salvar_cotacoes(self.db, lote, {self.item['instrument_name']}, 10)
            self.assertEqual(self.db.execute('SELECT COUNT(*) FROM cotacoes').fetchone()[0], 0)


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    async def test_um_monitor_por_banco_e_liberacao_no_encerramento(self):
        with tempfile.TemporaryDirectory() as diretorio:
            caminho = Path(diretorio) / 'dados.sqlite3'
            primeiro, segundo = MonitorOpcoes(caminho), MonitorOpcoes(caminho)
            async def aguardar():
                await asyncio.Event().wait()
            primeiro._amostrar = aguardar
            primeiro._negocios = aguardar
            primeiro.livros.executar = aguardar
            primeiro.livros.fotografar = aguardar
            segundo._amostrar = aguardar
            segundo._negocios = aguardar
            segundo.livros.executar = aguardar
            segundo.livros.fotografar = aguardar
            await primeiro.iniciar()
            try:
                with self.assertRaisesRegex(RuntimeError, 'Outro monitor'):
                    await segundo.iniciar()
            finally:
                await primeiro.parar()
            await segundo.iniciar()
            await segundo.parar()

    async def test_ciclo_da_api_inicia_e_encerra_monitor(self):
        class Simulado:
            def __init__(self):
                self.situacao = {'negocios_conectado': True}
                self.livros = SimpleNamespace(status={'validos': 2, 'esperados': 2})
                self.encerrou = False
            async def iniciar(self):
                pass
            async def parar(self):
                self.encerrou = True
        simulador = Simulado()
        with patch('monitor_opcoes.MonitorOpcoes', return_value=simulador):
            async with ciclo_vida(app):
                estado = status_monitor_opcoes(SimpleNamespace(app=app))
                self.assertEqual(estado['livros']['validos'], 2)
                self.assertTrue(estado['monitor']['negocios_conectado'])
            self.assertTrue(simulador.encerrou)


class LivroTests(unittest.TestCase):
    def test_snapshot_alteracoes_e_lacuna(self):
        livro = Livro('BTC-PUT')
        livro.aplicar({'instrument_name': 'BTC-PUT', 'type': 'snapshot', 'timestamp': 10,
                       'change_id': 1, 'bids': [['new', '0.02', '1'], ['new', '0.01', '2']],
                       'asks': [['new', '0.03', '4']]})
        livro.aplicar({'instrument_name': 'BTC-PUT', 'type': 'change', 'timestamp': 11,
                       'prev_change_id': 1, 'change_id': 2, 'bids': [['delete', '0.02', 0]],
                       'asks': [['change', '0.03', '5'], ['new', '0.04', '3']]})
        retrato = livro.retrato()
        self.assertEqual(retrato['bids'], [['0.01', '2']])
        self.assertEqual(retrato['asks'], [['0.03', '5'], ['0.04', '3']])
        with self.assertRaises(LivroInvalido):
            livro.aplicar({'instrument_name': 'BTC-PUT', 'type': 'change', 'timestamp': 12,
                           'prev_change_id': 1, 'change_id': 3, 'bids': [], 'asks': []})
        with self.assertRaises(LivroInvalido):
            livro.retrato()

    def test_ciclo_livros_registra_cobertura_e_rejeita_duplicatas(self):
        db = abrir_banco(':memory:')
        self.addCleanup(db.close)
        item = {'instrumento': 'BTC-PUT', 'origem_ms': 10, 'change_id': 1, 'bids': [], 'asks': []}
        salvar_livros(db, [item], 2, 20)
        self.assertEqual(db.execute('SELECT esperados,validos FROM ciclos_livros').fetchone(), (2, 1))
        with self.assertRaises(ValueError):
            salvar_livros(db, [item, item], 2, 21)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM ciclos_livros').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
