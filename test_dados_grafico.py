import csv
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import json

from dados_grafico import CandleStore, DadosAlterados, ler_serie


class GraficoTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'test.csv'
        self.base = 1704096000000  # 08:00 UTC
        self.step = 86400000
        self.write()

    def write(self, change=None):
        rows = []
        for i in range(4):
            ts = self.base + i * self.step
            iso = lambda x: datetime.fromtimestamp(x / 1000, timezone.utc).isoformat(timespec='milliseconds')
            rows.append({'timestamp_ms': ts, 'candle_start_utc': iso(ts), 'candle_end_utc': iso(ts + self.step),
                         'candle_closed': 'false' if i == 3 else 'true', 'open': '10', 'high': '12', 'low': '9', 'close': '11'})
        if change:
            change(rows)
        with self.path.open('w', encoding='utf-8', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)

    def test_paginacao_e_exclusao_incompleto(self):
        store = CandleStore({'1D': (self.path, self.step, 8 * 3600000)})
        newest = store.pagina('1D', 2)
        self.assertEqual(len(newest['candles']), 2)
        self.assertTrue(newest['incomplete_excluded'])
        old = store.pagina('1D', 2, newest['next_before'], newest['version'])
        self.assertEqual(len(old['candles']), 1)
        self.assertIsNone(old['next_before'])
        self.assertLess(old['candles'][-1]['time'], newest['candles'][0]['time'])
        self.assertEqual(newest['last_closed_end'], (self.base + 3*self.step)//1000)

    def test_detecta_alteracao_de_versao(self):
        store = CandleStore({'1D': (self.path, self.step, 8 * 3600000)})
        version = store.pagina('1D')['version']
        self.write(lambda rows: rows[0].update(open='10.5'))
        with self.assertRaises(DadosAlterados):
            store.pagina('1D', version=version)

    def test_rejeita_ohlc_invalido(self):
        self.write(lambda rows: rows[0].update(high='8'))
        with self.assertRaisesRegex(ValueError, 'OHLC'):
            ler_serie(self.path, self.step, 8 * 3600000)

    def test_rejeita_lacuna_e_candle_aberto_no_meio(self):
        self.write(lambda rows: rows.__delitem__(1))
        with self.assertRaisesRegex(ValueError, 'lacuna'):
            ler_serie(self.path, self.step, 8 * 3600000)
        self.write(lambda rows: rows[0].update(candle_closed='false'))
        with self.assertRaisesRegex(ValueError, 'fechamento'):
            ler_serie(self.path, self.step, 8 * 3600000)

    def test_rejeita_timestamp_duplicado(self):
        self.write(lambda rows: rows[1].update(rows[0]))
        with self.assertRaisesRegex(ValueError, 'duplicata'):
            ler_serie(self.path, self.step, 8 * 3600000)

    def test_agregacao_oito_horas(self):
        self.step = 3600000
        with self.path.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=['timestamp_ms', 'candle_start_utc', 'candle_end_utc', 'candle_closed', 'open', 'high', 'low', 'close'])
            writer.writeheader()
            for i in range(16):
                ts = self.base + i * self.step
                iso = lambda value: datetime.fromtimestamp(value / 1000, timezone.utc).isoformat(timespec='milliseconds')
                writer.writerow(dict(timestamp_ms=ts, candle_start_utc=iso(ts), candle_end_utc=iso(ts+self.step), candle_closed='true', open=100+i, high=102+i, low=99+i, close=101+i))
        page = CandleStore({'1H': (self.path, self.step, 0)}).pagina('8H')
        self.assertEqual(page['candles'], (dict(time=self.base//1000, open=100., high=109., low=99., close=108.), dict(time=self.base//1000+28800, open=108., high=117., low=107., close=116.)))

    def test_agregacao_semanal_requer_semana_completa(self):
        store = CandleStore({'1D': (self.path, self.step, 8 * 3600000)})
        with self.assertRaisesRegex(ValueError, 'insuficiente'):
            store.pagina('1W')

    def test_agregacao_semanal_ohlc_e_limites(self):
        self.base = 1704096000000  # segunda-feira, 08:00 UTC
        with self.path.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=['timestamp_ms', 'candle_start_utc', 'candle_end_utc', 'candle_closed', 'open', 'high', 'low', 'close'])
            writer.writeheader()
            for i in range(9):
                ts = self.base + i * self.step
                iso = lambda value: datetime.fromtimestamp(value / 1000, timezone.utc).isoformat(timespec='milliseconds')
                writer.writerow(dict(timestamp_ms=ts, candle_start_utc=iso(ts), candle_end_utc=iso(ts+self.step),
                                     candle_closed='true', open=100+i, high=102+i, low=99+i, close=101+i))
        store = CandleStore({'1D': (self.path, self.step, 8 * 3600000)})
        page = store.pagina('1W')
        self.assertEqual(page['candles'], (dict(time=self.base//1000, open=100., high=108., low=99., close=107.),))
        self.assertTrue(page['incomplete_excluded'])
        self.assertEqual(page['last_closed_end'], self.base//1000 + 7*86400)

    def test_candles_menores_recebidos_da_deribit(self):
        store = CandleStore({'1H': (self.path, self.step, 8 * 3600000)})
        anchor = (self.base + 3*self.step)//1000
        def mock_response(url, timeout):
            from io import BytesIO
            self.assertIn('resolution=15', url)
            data = {'result': {'status': 'ok', 'ticks': [(anchor-1800)*1000, (anchor-900)*1000],
                               'open': [10, 11], 'high': [12, 13], 'low': [9, 10], 'close': [11, 12]}}
            return BytesIO(json.dumps(data).encode())
        with patch('dados_grafico.urlopen', mock_response):
            page = store.pagina('15M', 2)
        self.assertEqual([c['time'] for c in page['candles']], [anchor-1800, anchor-900])
        self.assertEqual(page['last_closed_end'], anchor)
        self.assertEqual(page['next_before'], anchor-1800)

    def test_fim_de_historico_remoto_nao_e_erro(self):
        from io import BytesIO
        store = CandleStore({'1H': (self.path, self.step, 8 * 3600000)})
        anchor = (self.base + 3*self.step)//1000
        with patch('dados_grafico.urlopen', return_value=BytesIO(b'{"result":{"status":"no_data"}}')):
            page = store.pagina('15M', 2, before=anchor-1800)
        self.assertEqual(page['candles'], [])
        self.assertIsNone(page['next_before'])


if __name__ == '__main__':
    unittest.main()
