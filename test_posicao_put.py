import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from motor import cenario_put_inversa
from posicao_put import comprar_put, resultado_put

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def compra(**kwargs):
    args = dict(orcamento="10000", moeda_orcamento="USD",
                referencia_entrada_usd="100000", quantidade_minima="0.1",
                incremento="0.1", tamanho_contrato_btc="1",
                strike_usd=100000, instante_entrada=NOW, vencimento=NOW + timedelta(days=2),
                quantidade="1", asks=[("0.02", "0.4"), ("0.03", "0.6")],
                taxa_entrada_btc_por_contrato="0.001")
    args.update(kwargs)
    return comprar_put(**args)


class PosicaoTests(unittest.TestCase):
    def test_livro_reconciliacao_e_fluxos(self):
        p = compra()
        self.assertEqual(p.quantidade, D("1"))
        self.assertEqual(p.custo_premio_btc, D("0.026"))
        self.assertEqual(p.taxa_entrada_btc, D("0.001"))
        self.assertEqual(p.saldo_orcamento, D("7300"))
        r = resultado_put(p, instante=NOW + timedelta(days=2), vencimento=NOW + timedelta(days=2), strike_usd=100000,
                          preco_liquidacao_usd=80000, liquidacao_observada=True,
                          taxa_saida_btc_por_contrato="0.0001")
        self.assertEqual(r.valor_bruto_btc, D("0.25"))
        self.assertEqual(r.valor_bruto_usd, D("20000"))
        self.assertEqual(r.pnl_bruto_btc, D("0.224"))
        self.assertEqual(r.pnl_fluxos_usd, D("17400"))
        self.assertEqual(r.pnl_liquido_btc, D("0.2229"))
        self.assertEqual(r.pnl_liquido_usd, D("17292"))
        self.assertAlmostEqual(r.retorno_bruto_usd, D("17400") / D("2600"), places=24)
        self.assertAlmostEqual(r.retorno_liquido_btc, D("0.2229") / D("0.027"), places=24)
        self.assertEqual(r.tipo, "liquidação oficial informada")

    def test_limites_orcamento_e_liquidez(self):
        p = compra(orcamento="0.010999", moeda_orcamento="BTC",
                   asks=[("0.02", "1")])
        self.assertEqual(p.quantidade, D("0.5"))
        self.assertGreaterEqual(p.saldo_orcamento, 0)
        self.assertTrue(p.limitada_por_orcamento)
        self.assertFalse(p.liquidez_insuficiente)
        p = compra(asks=[("0.02", "0.35")])
        self.assertEqual(p.quantidade, D("0.3"))
        self.assertTrue(p.liquidez_insuficiente)
        self.assertFalse(p.limitada_por_orcamento)
        self.assertEqual(compra(orcamento="0", moeda_orcamento="BTC").quantidade, 0)
        self.assertEqual(compra(orcamento="0.0021", moeda_orcamento="BTC",
                                asks=[("0.02", "1")]).quantidade, D("0.1"))
        self.assertEqual(compra(orcamento="0.002099999", moeda_orcamento="BTC",
                                asks=[("0.02", "1")]).quantidade, 0)

    def test_manual_taxas_desconhecidas(self):
        p = compra(quantidade=None, asks=None, preco_manual_btc="0.01",
                   taxa_entrada_btc_por_contrato=None)
        self.assertEqual(p.quantidade, D("10"))
        self.assertIn("hipotético", p.origem_entrada)
        r = resultado_put(p, instante=NOW + timedelta(days=3), vencimento=NOW + timedelta(days=2),
                          strike_usd=100000, preco_liquidacao_usd=100000,
                          taxa_saida_btc_por_contrato="0")
        self.assertEqual(r.valor_bruto_btc, 0)
        self.assertIsNone(r.pnl_liquido_btc)
        self.assertIn("hipotético", r.tipo)

    def test_saida_teorica_e_bordas_vencimento(self):
        p = compra()
        args = dict(indice_inicial_usd=100000, forward_inicial_usd=100000,
                    indice_cenario_usd=80000, strike_usd=100000, iv_inicial_decimal=0.5,
                    instante_inicial=NOW, instante_cenario=NOW + timedelta(days=1),
                    vencimento=NOW + timedelta(days=2))
        c = cenario_put_inversa(**args)
        r = resultado_put(p, cenario=c, taxa_saida_btc_por_contrato="0.002")
        self.assertEqual(r.valor_bruto_btc, D(str(c.valor.btc)))
        self.assertIn("teórico", r.tipo)
        self.assertEqual(r.valor_bruto_usd, r.valor_bruto_btc * D("80000"))
        with self.assertRaises(ValueError):
            resultado_put(p, cenario=cenario_put_inversa(**{**args, "instante_cenario": args["vencimento"]}))
        with self.assertRaises(ValueError):
            resultado_put(p, cenario=cenario_put_inversa(**{**args, "strike_usd": 90000}))
        with self.assertRaises(ValueError):
            resultado_put(p, instante=args["vencimento"], vencimento=args["vencimento"],
                          strike_usd=90000, preco_liquidacao_usd=80000)
        with self.assertRaises(ValueError):
            resultado_put(p, instante=NOW, vencimento=NOW + timedelta(seconds=1),
                          strike_usd=100000, preco_liquidacao_usd=80000)

    def test_valor_teorico_muito_pequeno_preservado(self):
        p = compra(strike_usd=90000)
        c = cenario_put_inversa(indice_inicial_usd=100000, forward_inicial_usd=100000,
                               indice_cenario_usd=100000, strike_usd=90000,
                               iv_inicial_decimal=0.6, iv_cenario_decimal=0.2,
                               instante_inicial=NOW, instante_cenario=NOW + timedelta(days=1),
                               vencimento=NOW + timedelta(days=2))
        self.assertGreater(c.valor.btc, 0)
        self.assertLess(c.valor.btc, 1e-18)
        r = resultado_put(p, cenario=c)
        self.assertEqual(r.valor_bruto_btc, D(str(c.valor.btc)) * p.quantidade)
        with self.assertRaises(ValueError):
            compra(preco_manual_btc='0.0000000000000000001', asks=None)

    def test_validacoes(self):
        cases = [dict(incremento=0), dict(quantidade="0.15"),
                 dict(quantidade_minima="0.15"), dict(tamanho_contrato_btc=2),
                 dict(moeda_orcamento="EUR"), dict(preco_manual_btc="0.1"),
                 dict(asks=[("0.03", 1), ("0.02", 1)]),
                 dict(asks=[("0.02", 1), ("0.02", 1)]),
                 dict(asks=[("0.02", 0)]), dict(orcamento=float("nan")),
                 dict(taxa_entrada_btc_por_contrato=-1)]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(ValueError):
                compra(**case)


if __name__ == "__main__":
    unittest.main()
