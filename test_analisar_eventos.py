"""Testes do catálogo experimental, sem acessar Neo4j ou atualizar a coleta."""

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

import analisar_eventos as analyzer


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "btc_ohlc_10_anos.csv"


class EventCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.candles, cls.digest = analyzer.load_candles(SOURCE)
        cls.consolidations, cls.breakouts, cls.impulses, cls.manifest = analyzer.build_catalog(SOURCE)

    def test_reference_counts_and_source_boundary(self):
        self.assertEqual(len(self.candles), 3649)
        self.assertEqual(len(self.consolidations), 73)
        self.assertEqual(len(self.breakouts), 73)
        self.assertEqual(len(self.impulses), 248)
        self.assertEqual(sum(bool(row["impulso_anterior_id"]) for row in self.consolidations), 43)
        self.assertEqual(sum(row["fonte"].startswith("Deribit") for row in self.consolidations), 61)
        atr = analyzer.prior_atr(self.candles)
        first_deribit = next(i for i, row in enumerate(self.candles) if row["source"].startswith("Deribit"))
        self.assertIsNone(atr[first_deribit])
        self.assertIsNotNone(atr[first_deribit + 20])

    def test_events_are_ordered_disjoint_and_traceable(self):
        breakout_by_id = {row["id"]: row for row in self.breakouts}
        impulse_by_id = {row["id"]: row for row in self.impulses}
        last_occupied = -1
        for row in self.consolidations:
            start = row["indice_inicio"]
            end = row["indice_fim"]
            self.assertGreater(start, last_occupied)
            self.assertEqual(row["duracao_dias"], end - start + 1)
            self.assertEqual(self.candles[start]["source"], row["fonte"])
            self.assertEqual(self.candles[end]["source"], row["fonte"])
            self.assertGreaterEqual(row["duracao_dias"], row["janela_inicial_dias"])
            self.assertEqual(row["deteccao_utc"], self.candles[start + row["janela_inicial_dias"] - 1]["end"])
            if row["rompimento_id"]:
                breakout = breakout_by_id[row["rompimento_id"]]
                self.assertEqual(breakout["consolidacao_id"], row["id"])
                self.assertEqual(breakout["indice_candle"], end + 1)
                last_occupied = breakout["indice_candle"]
            else:
                self.assertEqual(row["estado"], "censurada")
                last_occupied = end
            if row["impulso_anterior_id"]:
                impulse = impulse_by_id[row["impulso_anterior_id"]]
                gap = start - impulse["indice_fim"] - 1
                self.assertEqual(gap, row["intervalo_apos_impulso_dias"])
                self.assertGreaterEqual(gap, 0)
                self.assertLessEqual(gap, 7)
                self.assertEqual(impulse["fonte"], row["fonte"])

        occupied = set()
        for row in self.impulses:
            movement = set(range(row["indice_inicio"], row["indice_fim"] + 1))
            self.assertTrue(occupied.isdisjoint(movement))
            occupied.update(movement)
            self.assertGreaterEqual(row["z_volatilidade"], 1.5)
            self.assertGreaterEqual(row["eficiencia_direcional"], 0.65)
            self.assertIn(row["duracao_dias"], range(3, 11))

    def test_input_validation_rejects_bad_candles(self):
        with SOURCE.open(encoding="utf-8-sig", newline="") as stream:
            original = list(csv.DictReader(stream))
            fields = list(original[0])
        for field, value in (("high", "1"), ("timestamp_ms", original[99]["timestamp_ms"]), ("candle_closed", "false")):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                rows = [row.copy() for row in original]
                rows[100][field] = value
                path = Path(temporary) / "invalid.csv"
                with path.open("w", encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(rows)
                with self.assertRaises(ValueError):
                    analyzer.load_candles(path)

    def test_output_does_not_overwrite_without_explicit_flag(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "catalogo"
            analyzer.save_catalog(output, self.consolidations, self.breakouts, self.impulses, self.manifest)
            self.assertTrue(all((output / name).exists() for name in analyzer.OUTPUT_FILES))
            with self.assertRaises(FileExistsError):
                analyzer.save_catalog(output, self.consolidations, self.breakouts, self.impulses, self.manifest)

    def test_censoring_and_false_breakout_without_future_leakage(self):
        origin = datetime(2020, 1, 1, tzinfo=timezone.utc)
        candles = []
        for index in range(80):
            start = origin + timedelta(days=index)
            candles.append({
                "source": "Deribit BTC-PERPETUAL", "timestamp": int(start.timestamp() * 1000),
                "start": start.isoformat(), "end": (start + timedelta(days=1)).isoformat(),
                "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0,
            })
        atr = [2.0] * len(candles)
        consolidations, breakouts = analyzer.detect_consolidations(candles, atr)
        self.assertTrue(consolidations)
        self.assertFalse(breakouts)
        self.assertEqual(consolidations[0]["estado"], "censurada")
        self.assertEqual(consolidations[0]["duracao_dias"], 45)

        candles[31]["high"] = 104.0
        candles[31]["close"] = 103.0
        consolidations, breakouts = analyzer.detect_consolidations(candles, atr)
        self.assertEqual(breakouts[0]["indice_candle"], 31)
        self.assertEqual(breakouts[0]["retorno_ao_intervalo_3d"], True)
        self.assertEqual(consolidations[0]["deteccao_utc"], candles[30]["end"])


if __name__ == "__main__":
    unittest.main()
