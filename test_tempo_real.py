import json
from io import BytesIO
from urllib.parse import parse_qs, urlparse
import unittest

from tempo_real import pagina_atual


def resposta(url, timeout):
    query = parse_qs(urlparse(url).query)
    step = {'15': 900, '30': 1800, '60': 3600, '120': 7200, '1D': 86400}[query['resolution'][0]]
    start = int(query['start_timestamp'][0]) // 1000
    end = int(query['end_timestamp'][0]) // 1000
    ticks = list(range(start, end + 1, step))
    result = {'status': 'ok', 'ticks': [t * 1000 for t in ticks],
              'open': [100] * len(ticks), 'high': [110] * len(ticks),
              'low': [90] * len(ticks), 'close': [105] * len(ticks)}
    return BytesIO(json.dumps({'result': result}).encode())


class TempoRealTests(unittest.TestCase):
    def test_pagina_4h_e_continuidade(self):
        now = 1704110400 + 1300  # alinhado para 4h, mais 21 minutos
        page = pagina_atual('4H', 3, now=now, fetch=resposta)
        self.assertEqual(len(page['candles']), 3)
        self.assertEqual(page['candles'][-1]['time'], now - now % 14400)
        older = pagina_atual('4H', 3, before=page['next_before'], version=page['version'], now=now, fetch=resposta)
        self.assertEqual(older['candles'][-1]['time'] + 14400, page['candles'][0]['time'])
        self.assertEqual(page['as_of'], now)

    def test_12h_respeita_limites_do_grafico(self):
        now = 1704110400 + 1800
        page = pagina_atual('12H', 2, now=now, fetch=resposta)
        self.assertEqual(len(page['candles']), 2)
        self.assertEqual(page['candles'][-1]['time'] % 43200, 0)
        self.assertEqual(page['candles'][-1]['high'], 110)

    def test_versao_invalida_ou_futura_e_recusada(self):
        for version in ('deribit:1D:1700000000', 'deribit:4H:1800000000', 'x'):
            with self.assertRaises(ValueError):
                pagina_atual('4H', version=version, now=1700000000, fetch=resposta)

    def test_dados_invalidos_sao_recusados(self):
        def bad(url, timeout):
            result = {'status': 'ok', 'ticks': [1704096000000], 'open': [100], 'high': [90], 'low': [80], 'close': [105]}
            return BytesIO(json.dumps({'result': result}).encode())
        with self.assertRaises(ValueError):
            pagina_atual('1H', 2, now=1704096100, fetch=bad)


if __name__ == '__main__':
    unittest.main()
