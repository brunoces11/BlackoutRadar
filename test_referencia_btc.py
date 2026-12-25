import csv
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import tempfile
import unittest

from referencia_btc import calcular_referencia
from volume_deribit import DAY_MS, DERIBIT_SOURCE, iso

START_MS = 1534233600000
BASE = datetime.fromtimestamp((START_MS + DAY_MS) / 1000, timezone.utc)
FIELDS = ["timestamp_ms", "candle_start_utc", "candle_end_utc", "candle_closed", "close", "source"]


def rows(prices):
    return [{"timestamp_ms": START_MS + i * DAY_MS,
             "candle_start_utc": iso(START_MS + i * DAY_MS),
             "candle_end_utc": iso(START_MS + (i + 1) * DAY_MS),
             "candle_closed": "true", "close": p, "source": DERIBIT_SOURCE}
            for i, p in enumerate(prices)]


class ReferenciaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "teste.csv"

    def write(self, data):
        with self.path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(data)

    def calc(self, cutoff, **kw):
        return calcular_referencia(self.path, BASE, cutoff, 1, minimo_amostra=2, **kw)

    def test_quantis_e_centralizacao_exemplos_independentes(self):
        # Retornos log: ln(2), ln(3), ln(4); mediana ln(3).
        self.write(rows([1, 2, 6, 24]))
        result = self.calc(BASE + timedelta(days=3), probabilidades=(0.25, 0.5, 0.75))
        self.assertEqual(result.tamanho_amostra, 3)
        self.assertAlmostEqual(result.mediana_log, math.log(3))
        self.assertAlmostEqual(result.quantis[0][1], 24 * math.sqrt(6) / 3)
        self.assertAlmostEqual(result.quantis[1][1], 24)
        self.assertAlmostEqual(result.quantis[2][1], 24 * math.sqrt(12) / 3)
        self.assertEqual(result.referencia_utc, BASE + timedelta(days=3))
        self.assertEqual(result.ultimo_retorno_fim_utc, result.referencia_utc)

    def test_corte_usa_fim_real_e_ignora_futuro_e_aberto(self):
        data = rows([1, 2, 6, 24, 9999])
        data[-1]["candle_closed"] = "false"
        self.write(data)
        result = self.calc(BASE + timedelta(days=4, hours=-1))
        self.assertEqual(result.preco_referencia_usd, 24)
        data[-1]["close"] = 0
        self.write(data)
        self.assertEqual(result, self.calc(BASE + timedelta(days=4, hours=-1)))
        self.assertEqual(self.calc(BASE + timedelta(days=4)).preco_referencia_usd, 24)

    def test_janela_horizonte_e_amostra(self):
        self.write(rows([1, 2, 4, 8, 16, 32]))
        result = calcular_referencia(self.path, BASE + timedelta(days=1), BASE + timedelta(days=5), 2,
                                     probabilidades=(0.5,), minimo_amostra=2)
        self.assertEqual(result.tamanho_amostra, 3)
        self.assertEqual(result.primeiro_retorno_inicio_utc, BASE + timedelta(days=1))
        self.assertAlmostEqual(result.quantis[0][1], 32)
        with self.assertRaisesRegex(ValueError, "insuficiente"):
            calcular_referencia(self.path, BASE, BASE + timedelta(days=5), 4, minimo_amostra=3)

    def test_lacunas_duplicatas_aberto_e_fonte(self):
        data = rows([1, 2, 3, 4, 5])
        for invalid in (data[:2] + data[3:], data[:2] + data[1:],
                        [{**r, "candle_closed": "false"} if i == 1 else r for i, r in enumerate(data)],
                        [{**r, "source": "Bitfinex"} if i == 1 else r for i, r in enumerate(data)]):
            self.write(invalid)
            with self.assertRaises(ValueError):
                self.calc(BASE + timedelta(days=4))

    def test_entradas_invalidas(self):
        self.write(rows([1, 2, 3, 4]))
        for kwargs in ({"horizonte_dias": 0}, {"horizonte_dias": 1.5}, {"horizonte_dias": 1, "probabilidades": (0, 1)},
                       {"horizonte_dias": 1, "probabilidades": (0.8, 0.2)}, {"horizonte_dias": 1, "minimo_amostra": 1}):
            with self.assertRaises(ValueError):
                calcular_referencia(self.path, BASE, BASE + timedelta(days=3), **kwargs)
        with self.assertRaises(ValueError):
            calcular_referencia(self.path, BASE.replace(tzinfo=None), BASE + timedelta(days=3), 1)

    def test_dados_reais_somente_leitura(self):
        real = Path(__file__).with_name("btc_ohlc_deribit_puro.csv")
        if not real.exists():
            self.skipTest("Série Deribit não disponível")
        result = calcular_referencia(real, datetime(2019, 1, 1, tzinfo=timezone.utc),
                                     datetime(2026, 12, 6, 7, tzinfo=timezone.utc), 10)
        self.assertGreater(result.tamanho_amostra, 2000)
        self.assertEqual(result.referencia_utc, datetime(2026, 12, 5, 8, tzinfo=timezone.utc))
        self.assertEqual(result.origem, DERIBIT_SOURCE)


if __name__ == "__main__":
    unittest.main()
