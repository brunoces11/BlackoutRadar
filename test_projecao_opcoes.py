import asyncio
import json
import math
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import api_grafico
import opcoes_sob_demanda as opcoes
from motor import preco_call_inversa, preco_put_inversa

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
MS = int(NOW.timestamp() * 1000)
NAMES = ['BTC-1FEB30-50000-C', 'BTC-1FEB30-50000-P']


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.instruments = [dict(instrument_name=name, option_type=side, strike=50000,
                                 settlement_currency='BTC', quote_currency='BTC', contract_size=1,
                                 expiration_timestamp=MS + 30 * 86400000)
                            for name, side in zip(NAMES, ('call', 'put'))]
        self.summaries = [dict(instrument_name=name, mark_iv=60, mark_price=0.005, underlying_price=51000,
                               underlying_index='BTC-1FEB30', creation_timestamp=MS) for name in NAMES]
        self.ticker = dict(instrument_name='BTC-PERPETUAL', index_price=50000,
                           last_price=50500, timestamp=MS)
        self.catalog_patch = patch.object(opcoes, 'catalogo', return_value={'instrumentos': self.instruments})
        self.summary_patch = patch.object(opcoes, 'consultar_resumos', return_value=self.summaries)
        self.ticker_patch = patch.object(opcoes, '_ticker_projecao', return_value=self.ticker)
        self.clock_patch = patch.object(opcoes.time, 'time', return_value=NOW.timestamp())
        for context in (self.catalog_patch, self.summary_patch, self.ticker_patch, self.clock_patch):
            context.start()
            self.addCleanup(context.stop)

    def project(self, **changes):
        return opcoes.projetar_opcoes(changes.get('names', NAMES), changes.get('time', NOW.timestamp() + 2 * 86400), changes.get('price', 55000))

    def test_snapshot_reproducivel_em_btc_converte_perpetual_e_nao_altera_iv(self):
        result = self.project(names=NAMES + NAMES)
        self.assertEqual(len(result['contracts']), 2)
        for row in result['contracts']:
            self.assertEqual(row['state'], 'ok')
            ref = row['reference']
            self.assertEqual(ref['current_mark_btc'], 0.005)
            self.assertEqual(ref['iv_decimal'], 0.6)
            self.assertAlmostEqual(ref['scenario_index'], 55000 * 50000 / 50500)
            self.assertAlmostEqual(ref['basis'], math.log(51000 / 50000) / (30 / 365))
            self.assertAlmostEqual(ref['scenario_forward'], ref['scenario_index'] * math.exp(ref['basis'] * 28 / 365))
            fn = preco_call_inversa if row['option_type'] == 'call' else preco_put_inversa
            expected = fn(indice_usd=ref['scenario_index'], forward_usd=ref['scenario_forward'], strike_usd=50000,
                          iv_decimal=0.6, instante=NOW + timedelta(days=2), vencimento=NOW + timedelta(days=30))
            self.assertEqual(row['estimate_btc'], expected.btc)
        self.assertEqual(result, self.project())

    def test_mark_price_ausente_nao_invalida_projecao(self):
        self.summaries[0].pop('mark_price')
        row = self.project()['contracts'][0]
        self.assertEqual(row['state'], 'ok')
        self.assertIsNone(row['reference']['current_mark_btc'])

    def test_erros_por_contrato_e_vencimento_estritamente_anterior(self):
        self.instruments[1]['expiration_timestamp'] = MS + 86400000
        result = self.project()['contracts']
        self.assertEqual([row['state'] for row in result], ['ok', 'out_of_range'])
        self.instruments[1]['expiration_timestamp'] = MS + 2 * 86400000
        self.assertEqual(self.project()['contracts'][1]['state'], 'out_of_range')
        self.summaries[0]['mark_iv'] = None
        self.assertEqual(self.project()['contracts'][0]['state'], 'unavailable')

    def test_referencias_antigas_divergentes_e_campos_ausentes(self):
        for field, value in [('creation_timestamp', MS - 31000), ('creation_timestamp', MS - 16000),
                             ('creation_timestamp', MS + 6000), ('underlying_price', None), ('mark_iv', 6000)]:
            with self.subTest(field=field, value=value):
                before = self.summaries[0][field]
                self.summaries[0][field] = value
                self.assertEqual(self.project()['contracts'][0]['state'], 'unavailable')
                self.assertEqual(self.project()['contracts'][1]['state'], 'ok')
                self.summaries[0][field] = before
        self.instruments[0]['contract_size'] = 2
        self.assertEqual(self.project()['contracts'][0]['state'], 'unavailable')

    def test_incompatibilidade_desconhecido_e_falha_da_rede(self):
        self.instruments[0]['quote_currency'] = 'USD'
        self.assertEqual(self.project()['contracts'][0]['state'], 'unsupported')
        self.assertEqual(self.project(names=['BTC-1FEB30-1-P'])['contracts'][0]['state'], 'unavailable')
        with patch.object(opcoes, '_ticker_projecao', side_effect=OSError('sem rede')):
            self.assertEqual(self.project()['contracts'][1]['reason'], 'sem rede')

    def test_entradas_invalidas(self):
        for fields in ({'price': 0}, {'price': True}, {'price': float('nan')}, {'time': NOW.timestamp()},
                       {'names': []}, {'names': ['BTC-PERPETUAL']}, {'names': NAMES * 51}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.project(**fields)

    def test_asgi_rota_validacao_e_resposta_parcial(self):
        async def request(body):
            sent = []
            async def receive():
                return {'type': 'http.request', 'body': json.dumps(body).encode(), 'more_body': False}
            async def send(message):
                sent.append(message)
            scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST',
                     'scheme': 'http', 'path': '/api/opcoes/projecao', 'raw_path': b'/api/opcoes/projecao',
                     'query_string': b'', 'root_path': '', 'headers': [(b'content-type', b'application/json')],
                     'server': ('test', 80), 'client': ('test', 1)}
            await api_grafico.app(scope, receive, send)
            status = next(message['status'] for message in sent if message['type'] == 'http.response.start')
            data = b''.join(message.get('body', b'') for message in sent if message['type'] == 'http.response.body')
            return status, json.loads(data)
        body = {'instrumentos': NAMES, 'instante': NOW.timestamp() + 86400, 'preco_btc': 55000}
        status, data = asyncio.run(request(body))
        self.assertEqual(status, 200)
        self.assertTrue(all(row['state'] == 'ok' for row in data['contracts']))
        for changes in ({'preco_btc': True}, {'instante': 'amanhã'}, {'instrumentos': []}, {'iv': 0.5}):
            self.assertEqual(asyncio.run(request({**body, **changes}))[0], 422)
        self.assertEqual(asyncio.run(request({**body, 'instante': NOW.timestamp() - 1}))[0], 400)


class CallsTests(unittest.TestCase):
    def test_paridade_limites_iv_zero_e_extremos(self):
        for forward in (80, 100, 120):
            for strike in (50, 100, 150):
                for iv in (0, 1e-12, 0.2, 2):
                    for seconds in (0.000001, 3600, 365 * 86400):
                        args = dict(indice_usd=100, forward_usd=forward, strike_usd=strike, iv_decimal=iv,
                                    instante=NOW, vencimento=NOW + timedelta(seconds=seconds))
                        call, put = preco_call_inversa(**args).btc, preco_put_inversa(**args).btc
                        with self.subTest(forward=forward, strike=strike, iv=iv, seconds=seconds):
                            self.assertGreaterEqual(call, 0)
                            self.assertLessEqual(call, 1 + 1e-14)
                            self.assertAlmostEqual(call - put, 1 - strike / forward, delta=2e-14)
        args = dict(indice_usd=100, forward_usd=100, strike_usd=100, iv_decimal=0.2,
                    instante=NOW, vencimento=NOW + timedelta(days=365))
        self.assertAlmostEqual(preco_call_inversa(**args).usd, 7.965567455405804, places=12)


if __name__ == '__main__':
    unittest.main()
