import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from instrumentos_deribit import Cadastro
from mercado_deribit import (ErroMercado, atualizar_cadastro, chamada_publica,
                             coletar_cotacao, coletar_livro, obter_metadados,
                             selecionar_cadastro, coletar_resumo_agregado, selecionar_resumo)

AGORA = datetime(2026, 1, 1, tzinfo=timezone.utc)
NOME = "BTC-25DEC26-100000-P"
MS = int(AGORA.timestamp() * 1000)


def instrumento():
    return {"instrument_name": NOME, "kind": "option", "option_type": "put", "is_active": True,
            "strike": 100000, "expiration_timestamp": int(datetime(2026, 12, 25, 8, tzinfo=timezone.utc).timestamp() * 1000),
            "base_currency": "BTC", "settlement_currency": "BTC", "quote_currency": "BTC", "counter_currency": "USD",
            "contract_size": 1, "min_trade_amount": 0.1, "tick_size": 0.0001}


def resumo():
    return {"instrument_name": NOME, "creation_timestamp": MS, "bid_price": 0.01,
            "ask_price": 0.02, "mark_price": 0.015, "mark_iv": 65,
            "underlying_price": 110000, "underlying_index": "index_price", "volume": 1, "open_interest": 2}


class MercadoTests(unittest.TestCase):
    def test_cadastro_atual_e_local_sem_rede(self):
        local = atualizar_cadastro(consultar=lambda *args: [instrumento()], agora=AGORA)
        self.assertEqual(local.consultar(NOME), "ativo")
        self.assertIs(selecionar_cadastro(local, NOME, consultar=lambda *x: self.fail("rede"), agora=AGORA), local)
        self.assertIsNot(selecionar_cadastro(local, NOME, consultar=lambda *x: [instrumento()], agora=AGORA + timedelta(days=2)), local)

    def test_cadastro_falhas_e_atualizacao(self):
        local = Cadastro("desconhecido")
        novo = selecionar_cadastro(local, NOME, consultar=lambda *x: [instrumento()], agora=AGORA)
        self.assertEqual(novo.consultar(NOME), "ativo")
        for lote in ([], [instrumento(), instrumento()], [dict(instrumento(), strike=5)], [dict(instrumento(), is_active=None)], [{}]):
            with self.subTest(lote=lote), self.assertRaises(ErroMercado):
                atualizar_cadastro(consultar=lambda *x: lote, agora=AGORA)
        self.assertEqual(local.estado, "desconhecido")

    def test_resumo_e_ticker_separados_com_lacunas(self):
        ticker = {"instrument_name": NOME, "timestamp": MS, "best_bid_price": 0, "best_ask_price": None,
                  "index_price": 100000, "stats": {"volume": 0}}
        def api(metodo, params):
            return [resumo()] if metodo == "get_book_summary_by_currency" else ticker
        r, t = coletar_cotacao(NOME, consultar=api, relogio=lambda: AGORA, ticker=True)
        self.assertEqual(r.valores["iv_percentual"], Decimal(65))
        self.assertIsNone(r.valores["indice_usd"])
        self.assertIsNone(t.valores["bid_btc"])
        self.assertEqual(t.valores["volume_btc_24h"], 0)
        self.assertIn("8 horas", t.observacoes[0])

    def test_resumo_agregado_reutiliza_lote_e_preserva_timestamps(self):
        outro = 'BTC-25DEC26-90000-P'
        segundo = dict(resumo(), instrument_name=outro, creation_timestamp=MS-1000)
        chamadas = []
        def api(*args):
            chamadas.append(args)
            return [resumo(), segundo]
        lote = coletar_resumo_agregado(consultar=api, relogio=lambda: AGORA)
        a = selecionar_resumo(NOME, lote)
        b = selecionar_resumo(outro, lote)
        self.assertEqual(len(chamadas), 1)
        self.assertEqual(a.instante_origem, AGORA)
        self.assertEqual(b.instante_origem, AGORA - timedelta(seconds=1))
        self.assertEqual(b.coletado_em, AGORA)
        with self.assertRaises(ErroMercado):
            selecionar_resumo(NOME, ([resumo(), resumo()], AGORA))

    def test_inconsistencias(self):
        for valor in (dict(resumo(), creation_timestamp=MS-600000), dict(resumo(), creation_timestamp=MS+1000),
                      dict(resumo(), bid_price=0.03), dict(resumo(), mark_iv=float('nan'))):
            with self.subTest(valor=valor), self.assertRaises(ErroMercado):
                coletar_cotacao(NOME, consultar=lambda *x: [valor], relogio=lambda: AGORA)
        for resposta in ([], [resumo(), resumo()], [dict(resumo(), instrument_name="OUTRO")]):
            with self.assertRaises(ErroMercado):
                coletar_cotacao(NOME, consultar=lambda *x: resposta, relogio=lambda: AGORA)

    def test_metadados_e_livro(self):
        inst, momento, meta = obter_metadados(NOME, consultar=lambda *x: instrumento(), relogio=lambda: AGORA)
        self.assertEqual(inst.nome, NOME)
        self.assertEqual(meta["min_trade_amount"], Decimal("0.1"))
        self.assertIsNone(meta["taker_commission"])
        livro = {"instrument_name": NOME, "timestamp": MS, "bids": [[0.01, 1]], "asks": [[0.02, 2]]}
        l = coletar_livro(NOME, consultar=lambda *x: livro, relogio=lambda: AGORA)
        self.assertEqual(l.valores["asks"][0], (Decimal("0.02"), Decimal(2)))
        with self.assertRaises(ErroMercado):
            coletar_livro(NOME, consultar=lambda *x: dict(livro, bids=[[0.03, 1]]), relogio=lambda: AGORA)

    def test_erro_api_e_parametros(self):
        with patch("mercado_deribit.urlopen", side_effect=OSError("erro de rede")):
            with self.assertRaises(ErroMercado):
                chamada_publica("ticker", {})
        with self.assertRaises(ErroMercado):
            coletar_cotacao("BTC-PERPETUAL")
        with self.assertRaises(ValueError):
            coletar_livro(NOME, profundidade=2)


if __name__ == "__main__":
    unittest.main()
