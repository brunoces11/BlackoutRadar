import csv
from datetime import timedelta
import math
from pathlib import Path
import tempfile
import unittest

from avaliacao_referencia_btc import avaliar, TREINO, SELECAO, TESTE, HORIZONTE
from volume_deribit import DAY_MS, DERIBIT_SOURCE, iso

FIELDS = ['timestamp_ms', 'candle_start_utc', 'candle_end_utc', 'candle_closed', 'close', 'source']


class AvaliacaoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'dados.csv'
        self.write()

    def write(self, alteracao_futura=False):
        with self.path.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            end = TREINO
            i = 0
            while end <= TESTE + timedelta(days=61):
                ts = int(end.timestamp() * 1000) - DAY_MS
                price = 100 * math.exp(i * 0.0001)
                if alteracao_futura and end >= SELECAO:
                    price *= 1.5
                w.writerow(dict(timestamp_ms=ts, candle_start_utc=iso(ts), candle_end_utc=iso(ts + DAY_MS),
                                candle_closed='true', close=price, source=DERIBIT_SOURCE))
                end += timedelta(days=1)
                i += 1

    def test_congelamento_e_purga(self):
        a = avaliar(self.path)
        self.write(True)
        b = avaliar(self.path)
        self.assertEqual(a['mediana_log_treino'], b['mediana_log_treino'])
        self.assertEqual(a['fatores'], b['fatores'])
        self.assertLess(a['treino_ultimo_fim'], SELECAO.isoformat())
        self.assertLess(a['selecao']['ultimo_fim'], TESTE.isoformat())
        self.assertEqual(a['teste_final']['primeiro'], TESTE.isoformat())
        self.assertEqual(a['teste_final']['instantes'], b['teste_final']['instantes'])

    def test_metricas_e_retornos_disjuntos(self):
        a = avaliar(self.path)
        for name in ('selecao', 'teste_final'):
            p = a[name]
            self.assertGreater(p['mae_centro_usd'], 0)
            self.assertLess(p['mae_mediana_usd'], 1e-8)
            self.assertEqual(p['direcao_centro'], 0)
            self.assertEqual(p['direcao_mediana'], 1)
            self.assertFalse(p['supera_mediana'])
            self.assertLessEqual(p['largura_media_usd'], p['interval_score_usd'])
            self.assertEqual(p['n'], len(p['instantes']))
            for previous, current in zip(p['instantes'], p['instantes'][1:]):
                self.assertEqual(previous[1], current[0])

if __name__ == '__main__':
    unittest.main()
