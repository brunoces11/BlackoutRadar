import csv
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import coletar_dados as coleta
from volume_deribit import DAY_MS, PRICE_FIELDS, SESSION_MS, atomic_csv, enriquecer_precos


FIELDS = ["datetime", "open", "high", "low", "close", "volume", "cost_btc"] + PRICE_FIELDS
START = 1_534_233_600_000  # 2018-08-14 08:00 UTC


def candle(ts):
    return {"timestamp_ms": ts, "datetime": coleta.ms_to_date_only(ts),
            "open": 100, "high": 110, "low": 90, "close": 105,
            "volume": 2, "cost": 210, "source": "Deribit BTC-PERPETUAL"}


def seed(path, count=3):
    candles = [candle(START + i * DAY_MS) for i in range(count)]
    rows = enriquecer_precos(candles, {}, START + (count - 1) * DAY_MS)
    for row in rows:
        row["cost_btc"] = row["cost"]
    rows[0].update(buy_volume_usd="100", flow_coverage_complete="true")
    atomic_csv(path, FIELDS, rows)


def read(path):
    with open(path, newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def pages(start, end):
    return [candle(ts) for ts in range(start, end + 1, DAY_MS)]


class AtualizacaoDiaria(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "precos.csv"
        seed(self.path)

    def test_reexecucao_preserva_historico_fluxo_e_candle_aberto(self):
        now = START + 5 * DAY_MS + 1000
        before = read(self.path)
        with patch.object(coleta, "coletar_historico_deribit", side_effect=pages):
            self.assertEqual(coleta.atualizar_precos_diarios(self.path, now), 6)
            first = read(self.path)
            self.assertEqual(coleta.atualizar_precos_diarios(self.path, now), 6)
        self.assertEqual(first, read(self.path))
        self.assertEqual(first[:2], before[:2])
        self.assertEqual(first[0]["buy_volume_usd"], "100")
        self.assertEqual(first[-1]["candle_closed"], "false")
        self.assertTrue(all(r["candle_closed"] == "true" for r in first[:-1]))

    def test_lacunas_duplicatas_e_api_falha_nao_publicam(self):
        now = START + 5 * DAY_MS
        for replacement in (lambda s, e: pages(s, e)[1:],
                            lambda s, e: pages(s, e) + pages(s, e)[:1],
                            lambda s, e: (_ for _ in ()).throw(RuntimeError("API"))):
            before = self.path.read_bytes()
            with patch.object(coleta, "coletar_historico_deribit", side_effect=replacement):
                with self.assertRaises((ValueError, RuntimeError)):
                    coleta.atualizar_precos_diarios(self.path, now)
            self.assertEqual(self.path.read_bytes(), before)

    def test_historico_com_lacuna_ou_duplicata_cancelado(self):
        for mutated in ([0, 2], [0, 1, 1, 2]):
            seed(self.path)
            original = read(self.path)
            atomic_csv(self.path, FIELDS, [original[i] for i in mutated])
            before = self.path.read_bytes()
            with patch.object(coleta, "coletar_historico_deribit") as mock:
                with self.assertRaises(ValueError):
                    coleta.atualizar_precos_diarios(self.path, START + 5 * DAY_MS)
                mock.assert_not_called()
            self.assertEqual(before, self.path.read_bytes())

    def test_paginacao_verifica_todas_as_janelas_antes_de_gravar(self):
        now = START + 205 * DAY_MS
        with patch.object(coleta, "coletar_historico_deribit", side_effect=pages) as mock:
            self.assertEqual(coleta.atualizar_precos_diarios(self.path, now), 206)
            self.assertEqual(mock.call_count, 3)
        self.assertEqual(len(read(self.path)), 206)

    def test_erro_pagina_posterior_e_substituicao_nao_publicam(self):
        before = self.path.read_bytes()
        calls = 0
        def failing_later(start, end):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("Falha na segunda página")
            return pages(start, end)
        with patch.object(coleta, "coletar_historico_deribit", side_effect=failing_later):
            with self.assertRaises(RuntimeError):
                coleta.atualizar_precos_diarios(self.path, START + 205 * DAY_MS)
        self.assertEqual(before, self.path.read_bytes())
        with patch.object(coleta, "coletar_historico_deribit", side_effect=pages), \
             patch("volume_deribit.os.replace", side_effect=OSError("Falha de gravação")):
            with self.assertRaises(OSError):
                coleta.atualizar_precos_diarios(self.path, START + 5 * DAY_MS)
        self.assertEqual(before, self.path.read_bytes())

    def test_divergencia_candle_fechado_nao_publica(self):
        before = self.path.read_bytes()
        def divergent(s, e):
            result = pages(s, e)
            result[0]["close"] = 101
            return result
        with patch.object(coleta, "coletar_historico_deribit", side_effect=divergent):
            with self.assertRaises(RuntimeError):
                coleta.atualizar_precos_diarios(self.path, START + 5 * DAY_MS)
        self.assertEqual(before, self.path.read_bytes())

    def test_intervalo_ohlc_e_candle_futuro_invalidos(self):
        for field, value in (("candle_end_utc", "errado"), ("high", "1"), ("candle_closed", "true")):
            seed(self.path)
            rows = read(self.path)
            rows[-1][field] = value
            atomic_csv(self.path, FIELDS, rows)
            before = self.path.read_bytes()
            with self.assertRaises(ValueError):
                coleta.atualizar_precos_diarios(self.path, START + 2 * DAY_MS)
            self.assertEqual(before, self.path.read_bytes())


if __name__ == "__main__":
    unittest.main()
