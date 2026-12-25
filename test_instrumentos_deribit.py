import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest

from instrumentos_deribit import ler_cadastro


NOW = datetime(2026, 10, 25, 8, tzinfo=timezone.utc)
FIELDS = ["instrument_name", "kind", "data_vencimento_utc", "strike", "option_type", "ativo", "dias_restantes"]


def row(nome="BTC-26OCT26-70000-P", vencimento="2026-10-26 08:00:00 UTC", tipo="put", ativo="True"):
    return [nome, "option", vencimento, "70000.0", tipo, ativo, "9999"]


class CadastroTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "cadastro.csv"

    def write(self, rows, fields=FIELDS):
        with self.path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(fields)
            writer.writerows(rows)

    def read(self, **kwargs):
        return ler_cadastro(self.path, agora=NOW, **kwargs)

    def test_ausente_vazio_e_cabecalho_invalido(self):
        self.assertEqual(self.read().estado, "ausente")
        self.path.write_text("", encoding="utf-8")
        self.assertEqual(self.read().estado, "invalido")
        self.write([])
        self.assertEqual(self.read().estado, "invalido")
        self.write([row()], FIELDS + ["ativo"])
        self.assertEqual(self.read().estado, "invalido")

    def test_frescor_e_evidencia_de_ativo_sao_independentes(self):
        self.write([row()])
        self.assertEqual(self.read().estado, "desconhecido")
        self.assertEqual(self.read(coletado_em=NOW).elegiveis, ())
        self.assertEqual(self.read(estado_ativo_verificado=True).elegiveis, ())
        velho = self.read(coletado_em=NOW - timedelta(days=2), estado_ativo_verificado=True)
        self.assertEqual(velho.estado, "desatualizado")
        self.assertEqual(velho.consultar("nao existe"), "indeterminado")
        atual = self.read(coletado_em=NOW, estado_ativo_verificado=True)
        self.assertEqual(atual.estado, "atual")
        self.assertEqual(atual.consultar("BTC-26OCT26-70000-P"), "ativo")
        self.assertEqual(atual.consultar("nao existe"), "indeterminado")
        completo = self.read(coletado_em=NOW, estado_ativo_verificado=True, cadastro_completo_verificado=True)
        self.assertEqual(completo.consultar("nao existe"), "ausente")
        self.assertEqual(atual.elegiveis[0].dias_restantes, 1)

    def test_expiracao_exata_inativos_calls_e_utc(self):
        self.write([row("BTC-25OCT26-70000-P", "2026-10-25 08:00:00 UTC"),
                    row("BTC-26OCT26-70000-P", ativo="False"),
                    row("BTC-26OCT26-70000-C", tipo="call")])
        result = self.read(coletado_em=NOW, estado_ativo_verificado=True)
        self.assertEqual(result.elegiveis, ())
        self.assertEqual(result.consultar("BTC-25OCT26-70000-P"), "expirado")
        self.assertEqual(result.consultar("BTC-26OCT26-70000-P"), "inativo")
        self.assertEqual(result.instrumentos[0].vencimento_utc.tzinfo, timezone.utc)

    def test_entradas_invalidas_invalidam_lote(self):
        for bad in (row(ativo="unknown"), row(vencimento="inválido"), row(tipo="call"),
                    row(nome="BTC-26OCT26-80000-P"), row(nome="ETH-26OCT26-70000-P"),
                    [*row()[:-1], "999", "extra"], row(nome="")):
            with self.subTest(bad=bad):
                self.write([row(), bad])
                result = self.read(coletado_em=NOW, estado_ativo_verificado=True)
                self.assertEqual(result.estado, "invalido")
                self.assertEqual(result.elegiveis, ())
                self.assertTrue(result.erros)
        for strike in ("NaN", "Infinity", "0", "-1"):
            bad = row(); bad[3] = strike
            self.write([bad])
            self.assertEqual(self.read().estado, "invalido")

    def test_validacao_de_parametros_e_datas(self):
        self.write([row()])
        for kwargs in ({"coletado_em": NOW + timedelta(seconds=1)}, {"validade": timedelta(0)},
                       {"coletado_em": datetime(2026, 1, 1)}, {"estado_ativo_verificado": "true"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.read(**kwargs)

    def test_cadastro_real_inalterado_e_sem_atualidade_inventada(self):
        path = Path(__file__).parent / "deribit_todos_contratos.csv"
        before = path.read_bytes()
        result = ler_cadastro(path, agora=NOW)
        self.assertEqual(result.estado, "desconhecido", result.erros)
        self.assertGreater(len(result.instrumentos), 0)
        self.assertEqual(result.elegiveis, ())
        self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
