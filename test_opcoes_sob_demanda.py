import unittest
from unittest.mock import patch

import opcoes_sob_demanda as opcoes


class ConsultasSobDemandaTests(unittest.TestCase):
    def test_historico_combina_fontes_sem_duplicar_e_pagina_por_sequencia(self):
        nome = 'BTC_USDC-26DEC26-44000-P'
        def trade(seq):
            return {'instrument_name': nome, 'trade_id': str(seq), 'trade_seq': seq}
        chamadas = []
        def consultar(metodo, params, *, historico=False):
            chamadas.append((historico, dict(params)))
            return {'trades': [trade(8), trade(7)] if historico else [trade(10), trade(8)], 'has_more': historico}
        with patch.object(opcoes, 'publico', side_effect=consultar):
            pagina = opcoes.negocios(nome, limite=2)
            self.assertEqual([i['trade_seq'] for i in pagina['negocios']], [10, 8])
            self.assertEqual(pagina['proximo_antes'], 8)
            self.assertEqual([i[0] for i in chamadas], [False, True])

    def test_nome_e_dados_de_outro_instrumento_sao_recusados(self):
        with self.assertRaises(ValueError):
            opcoes.negocios('ETH-PERPETUAL')
        with patch.object(opcoes, 'publico', return_value={'trades': [{'instrument_name': 'outro', 'trade_id': '1', 'trade_seq': 1}], 'has_more': False}):
            with self.assertRaises(RuntimeError):
                opcoes.negocios('BTC-26DEC26-44000-P')

    def test_catalogo_preserva_os_dois_tipos_e_moedas_sem_banco(self):
        itens = [dict(instrument_name=f'{prefixo}-26DEC26-44000-{tipo}', base_currency='BTC',
                      settlement_currency=moeda, option_type=opt, is_active=True, expiration_timestamp=9999999999999)
                 for prefixo, moeda in [('BTC', 'BTC'), ('BTC_USDC', 'USDC')]
                 for tipo, opt in [('C', 'call'), ('P', 'put')]]
        with patch.object(opcoes, 'consultar_catalogo', return_value=itens), patch.object(opcoes, '_cache_catalogo', (0.0, None, None)):
            self.assertEqual(len(opcoes.catalogo()['instrumentos']), 4)


if __name__ == '__main__':
    unittest.main()
