import unittest
from datetime import datetime, timezone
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

    def test_candle_opcao_usa_ohlc_oficial_e_agrega_intervalo_de_oito_horas(self):
        nome = 'BTC-26DEC26-20000-C'
        inicio = 1_800_000_000
        resultado = {'status': 'ok', 'ticks': [inicio * 1000, (inicio + 3600) * 1000, (inicio + 8 * 3600) * 1000],
                     'high': [0.2, 0.5, 8.0], 'low': [0.1, 0.05, 0.01]}
        with patch.object(opcoes, 'publico', return_value=resultado) as consultar:
            candle = opcoes.candle_opcao(nome, inicio, '8H')
        self.assertEqual(candle, {'instrument_name': nome, 'start': inicio, 'end': inicio + 28800,
                                  'status': 'ok', 'high': 0.5, 'low': 0.05})
        self.assertEqual(consultar.call_args.args[0], 'get_tradingview_chart_data')
        self.assertEqual(consultar.call_args.args[1]['resolution'], '60')
        self.assertEqual(consultar.call_args.args[1]['start_timestamp'], inicio * 1000)

    def test_candle_opcao_retorna_sem_dados_e_recusa_ohlc_invalido(self):
        nome = 'BTC-26DEC26-20000-P'
        with patch.object(opcoes, 'publico', return_value={'status': 'no_data'}):
            self.assertEqual(opcoes.candle_opcao(nome, 1800000000, '1D')['status'], 'no_data')
        with patch.object(opcoes, 'publico', return_value={'status': 'ok', 'ticks': [1800000000000], 'high': [1], 'low': [2]}):
            with self.assertRaises(RuntimeError):
                opcoes.candle_opcao(nome, 1800000000, '1H')

    def test_candle_diario_usa_dia_civil_no_fuso_e_agrega_somente_aquele_dia(self):
        nome = 'BTC-26DEC26-20000-C'
        instante = int(datetime(2026, 12, 25, 2, 30, tzinfo=timezone.utc).timestamp())
        inicio = int(datetime(2026, 12, 24, 3, tzinfo=timezone.utc).timestamp())
        fim = inicio + 86400
        resultado = {'status': 'ok', 'ticks': [inicio * 1000, (inicio + 3600) * 1000, fim * 1000],
                     'high': [0.2, 0.5, 8.0], 'low': [0.1, 0.05, 0.01]}
        with patch.object(opcoes, 'publico', return_value=resultado) as consultar:
            candle = opcoes.candle_diario_opcao(nome, instante, 'America/Sao_Paulo')
        self.assertEqual((candle['start'], candle['end'], candle['high'], candle['low']), (inicio, fim, 0.5, 0.05))
        self.assertEqual(consultar.call_args.args[1]['resolution'], '60')
        self.assertEqual(consultar.call_args.args[1]['start_timestamp'], inicio * 1000)

    def test_candle_diario_trata_dia_sem_dados_e_fuso_invalido(self):
        nome = 'BTC-26DEC26-20000-P'
        with patch.object(opcoes, 'publico', return_value={'status': 'no_data'}):
            self.assertEqual(opcoes.candle_diario_opcao(nome, 1800000000, 'UTC')['status'], 'no_data')
        with self.assertRaises(ValueError):
            opcoes.candle_diario_opcao(nome, 1800000000, 'desconhecido')


if __name__ == '__main__':
    unittest.main()
