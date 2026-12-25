import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import coletar_horario_deribit as c
from volume_deribit import HOUR_MS

START = 1_534_240_800_000  # 2018-08-14 10:00 UTC


def fake(url):
    q = parse_qs(urlparse(url).query)
    a, b = (int(q[k][0]) for k in ('start_timestamp', 'end_timestamp'))
    ts = list(range(a, b + 1, HOUR_MS))
    return {'result': {'status': 'ok', 'ticks': ts, 'open': [100]*len(ts),
                       'high': [110]*len(ts), 'low': [90]*len(ts), 'close': [105]*len(ts),
                       'volume': [2]*len(ts), 'cost': [210]*len(ts)}}


class TestHorario(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'horario.csv'

    def test_nova_serie_reexecucao_e_aberto(self):
        now = START + 3*HOUR_MS + 100
        self.assertEqual(c.atualizar_horario(self.path, START, now, fake), 4)
        original = self.path.read_bytes()
        self.assertTrue(original.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(c.atualizar_horario(self.path, START, now, fake), 4)
        self.assertEqual(original, self.path.read_bytes())
        with self.path.open(encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([x['candle_closed'] for x in rows], ['true']*3+['false'])
        self.assertEqual(c.atualizar_horario(self.path, START, now+HOUR_MS, fake), 5)

    def test_paginacao_e_falha_preservam_original(self):
        c.atualizar_horario(self.path, START, START+HOUR_MS, fake)
        original = self.path.read_bytes()
        count = 0
        def partial(url):
            nonlocal count
            count += 1
            if count == 2:
                raise RuntimeError('falha API')
            return fake(url)
        with patch.object(c, 'PAGE_SIZE', 2):
            with self.assertRaises(RuntimeError):
                c.atualizar_horario(self.path, START, START+5*HOUR_MS, partial)
        self.assertEqual(original, self.path.read_bytes())
        self.assertEqual(count, 2)
        with patch.object(c, 'atomic_csv', side_effect=OSError('falha escrita')):
            with self.assertRaises(OSError):
                c.atualizar_horario(self.path, START, START+3*HOUR_MS, fake)
        self.assertEqual(original, self.path.read_bytes())

    def test_lacuna_duplicata_erro_e_ohlc_invalidos(self):
        c.atualizar_horario(self.path, START, START+HOUR_MS, fake)
        original = self.path.read_bytes()
        for mode in ('gap','duplicate','error','ohlc','arrays'):
            def bad(url):
                if mode == 'error': return {'error': 'erro'}
                result = fake(url)
                data = result['result']
                if mode == 'gap':
                    for values in data.values():
                        if isinstance(values, list): values.pop(0)
                if mode == 'duplicate':
                    for values in data.values():
                        if isinstance(values, list): values.append(values[-1])
                if mode == 'ohlc': data['low'][0] = 999
                if mode == 'arrays': data['open'].pop()
                return result
            with self.subTest(mode=mode), self.assertRaises((ValueError, RuntimeError)):
                c.atualizar_horario(self.path, START, START+3*HOUR_MS, bad)
            self.assertEqual(original, self.path.read_bytes())

    def test_candle_fechado_divergente_nao_publica(self):
        c.atualizar_horario(self.path, START, START+HOUR_MS, fake)
        original = self.path.read_bytes()
        def changed(url):
            data = fake(url)
            data['result']['close'][0] = 106
            return data
        with self.assertRaises(RuntimeError):
            c.atualizar_horario(self.path, START, START+2*HOUR_MS, changed)
        self.assertEqual(original, self.path.read_bytes())


if __name__ == '__main__':
    unittest.main()
