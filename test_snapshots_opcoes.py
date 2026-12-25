import csv
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from mercado_deribit import coletar_cotacao, coletar_livro
from snapshots_opcoes import salvar_snapshots
from test_mercado_deribit import AGORA, NOME, MS, resumo


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "snapshots.csv"
        self.obs = coletar_cotacao(NOME, consultar=lambda *x: [resumo()], relogio=lambda: AGORA)[0]

    def test_reexecucao_instantes_distintos_e_conflicto(self):
        self.assertEqual(salvar_snapshots([self.obs], self.path), 1)
        inicial = self.path.read_bytes()
        self.assertTrue(inicial.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(salvar_snapshots([self.obs], self.path), 1)
        self.assertEqual(inicial, self.path.read_bytes())
        outra = replace(self.obs, coletado_em=AGORA + timedelta(seconds=1))
        self.assertEqual(salvar_snapshots([outra], self.path), 2)
        inicial = self.path.read_bytes()
        conflito = replace(self.obs, valores={**self.obs.valores, "mark_btc": 0.04})
        with self.assertRaises(ValueError):
            salvar_snapshots([conflito], self.path)
        self.assertEqual(inicial, self.path.read_bytes())

    def test_lote_invalido_e_falha_de_escrita_preservam_anterior(self):
        salvar_snapshots([self.obs], self.path)
        inicial = self.path.read_bytes()
        invalido = replace(self.obs, valores={**self.obs.valores, "desconhecido": 3})
        with self.assertRaises(ValueError):
            salvar_snapshots([self.obs, invalido], self.path)
        with patch("volume_deribit.os.replace", side_effect=OSError("falha simulada")):
            with self.assertRaises(OSError):
                salvar_snapshots([replace(self.obs, coletado_em=AGORA + timedelta(seconds=1))], self.path)
        self.assertEqual(inicial, self.path.read_bytes())
        self.assertEqual([self.path], list(Path(self.temp.name).iterdir()))

    def test_arquivo_corrompido_e_unidades_desconhecidas(self):
        salvar_snapshots([self.obs], self.path)
        with self.path.open(encoding="utf-8-sig", newline="") as f:
            leitor = csv.DictReader(f)
            campos, linhas = leitor.fieldnames, list(leitor)
        for campo, valor in (("moeda_premio", "USD"), ("valores_json", '{"bid_btc": "NaN"}'), ("versao", "2")):
            alterada = dict(linhas[0], **{campo: valor})
            with self.path.open("w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=campos)
                w.writeheader()
                w.writerow(alterada)
            anterior = self.path.read_bytes()
            with self.assertRaises(ValueError):
                salvar_snapshots([self.obs], self.path)
            self.assertEqual(anterior, self.path.read_bytes())

    def test_livro_e_ticker_sao_serializados(self):
        livro = {"instrument_name": NOME, "timestamp": MS, "bids": [[0.01, 1]], "asks": [[0.02, 2]]}
        obs = coletar_livro(NOME, consultar=lambda *x: livro, relogio=lambda: AGORA)
        self.assertEqual(salvar_snapshots([obs], self.path), 1)
        self.assertEqual(salvar_snapshots([obs], self.path), 1)

    def test_decimal_preservado_sem_arredondamento_do_contexto(self):
        preciso = Decimal("0.123456789012345678901234567890123456789")
        obs = replace(self.obs, valores={**self.obs.valores, "mark_btc": preciso})
        self.assertEqual(salvar_snapshots([obs], self.path), 1)
        self.assertIn(str(preciso).encode(), self.path.read_bytes())
        self.assertEqual(salvar_snapshots([obs], self.path), 1)


if __name__ == "__main__":
    unittest.main()
