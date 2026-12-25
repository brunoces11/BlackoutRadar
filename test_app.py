"""Fluxos offline da interface; requer Streamlit instalado."""
import unittest
from time import perf_counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest
from instrumentos_deribit import Cadastro, Instrumento
from mercado_deribit import ErroMercado, Observacao


def widget(lista, label):
    return next(x for x in lista if x.label == label)


class AppTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.app = AppTest.from_file('app.py', default_timeout=30).run()
        self.assertFalse(self.app.exception)

    def preencher(self):
        a = self.app
        widget(a.text_input, 'Instante de entrada (UTC)').set_value(self.now.isoformat())
        widget(a.text_input, 'Instante de revenda (UTC)').set_value((self.now + timedelta(days=1)).isoformat())
        valores = {'Índice inicial USD': 100000.0, 'Forward inicial USD': 101000.0,
                   'Índice BTC no cenário USD': 80000.0, 'IV inicial (%)': 60.0,
                   'IV no cenário (%)': 70.0, 'Orçamento por contrato comparado': 10000.0,
                   'Quantidade mínima de contratos': 0.1, 'Incremento de contratos': 0.1,
                   'Tamanho do contrato em BTC': 1.0, 'Prêmio manual de compra BTC por contrato': 0.02}
        for nome, valor in valores.items():
            widget(a.number_input, nome).set_value(valor)
        widget(a.number_input, 'Strike USD').set_value(100000.0)
        widget(a.text_input, 'Vencimento UTC').set_value((self.now + timedelta(days=2)).isoformat())
        a.run()

    def test_manual_e_slider_sem_rede(self):
        with patch('mercado_deribit.urlopen', side_effect=AssertionError('rede')):
            self.preencher()
            self.assertFalse(self.app.exception)
            self.assertFalse(self.app.error)
            self.assertTrue(any('valor teórico' in x.value for x in self.app.markdown))
            self.assertTrue(self.app.slider)
            inicio = perf_counter()
            self.app.slider[0].set_value(90).run()
            print(f'Latência AppTest de slider: {perf_counter() - inicio:.3f} s (Python/Streamlit local, um contrato)')
            self.assertFalse(self.app.exception)
            self.assertFalse(self.app.error)

    def test_entrada_invalida_e_api_offline(self):
        widget(self.app.text_input, 'Instante de entrada (UTC)').set_value('sem fuso')
        self.app.run()
        self.assertFalse(self.app.exception)
        with patch('mercado_deribit.atualizar_cadastro', side_effect=ErroMercado('offline')):
            widget(self.app.button, 'Atualizar cadastro na Deribit').click().run()
        self.assertTrue(any('offline' in x.value for x in self.app.error))

    def test_comparacao_dois_contratos(self):
        self.preencher()
        widget(self.app.number_input, 'Número de contratos a comparar').set_value(2).run()
        self.app.number_input(key='strike1').set_value(90000.0)
        self.app.text_input(key='fim1').set_value((self.now + timedelta(days=2)).isoformat())
        for key, valor in [('min1', 0.1), ('inc1', 0.1), ('tam1', 1.0), ('preco1', 0.01)]:
            self.app.number_input(key=key).set_value(valor)
        self.app.run()
        self.assertFalse(self.app.exception)
        self.assertFalse(self.app.error, [x.value for x in self.app.error])
        self.assertEqual(sum('valor teórico' in x.value for x in self.app.markdown), 2)
        tabela = self.app.dataframe[0].value
        self.assertEqual(list(tabela['Contrato']), ['Manual 1', 'Manual 2'])
        self.assertEqual(len(tabela), 2)

    def test_elegibilidade_e_livro_fechado(self):
        expiry = self.now + timedelta(days=30)
        ativo = Instrumento('BTC-1JAN30-100000-P', expiry, Decimal('100000'), True, 30)
        inativo = Instrumento('BTC-1JAN30-90000-P', expiry, Decimal('90000'), False, 30)
        expirado = Instrumento('BTC-1JAN30-80000-P', self.now - timedelta(seconds=1), Decimal('80000'), True, 0)
        for cadastro in (Cadastro('desconhecido', (ativo,), ()),
                         Cadastro('atual', (ativo,), (ativo,), coletado_em=self.now-timedelta(hours=25)),
                         Cadastro('atual', (ativo,), (ativo,), coletado_em=self.now+timedelta(hours=1))):
            self.app.session_state['cadastro'] = cadastro
            self.app.radio[0].set_value('Cadastro Deribit').run()
            self.assertFalse(any(x.label == 'PUT' for x in self.app.selectbox))
            self.assertTrue(any('Nenhuma PUT elegível' in x.value for x in self.app.warning))
        self.app.session_state['cadastro'] = Cadastro('atual', (ativo, inativo, expirado), (ativo, inativo, expirado), coletado_em=self.now)
        self.app.run()
        self.assertEqual(widget(self.app.selectbox, 'PUT').options, [ativo.nome])
        meta = {'state': 'open', 'contract_size': Decimal(1), 'min_trade_amount': Decimal('0.1')}
        for state in ('locked', None):
            livro = Observacao('livro', ativo.nome, self.now, self.now,
                               {'asks': ((Decimal('0.02'), Decimal(2)),), 'state': state})
            with patch('mercado_deribit.obter_metadados', return_value=(ativo, self.now, meta)), patch('mercado_deribit.coletar_livro', return_value=livro):
                widget(self.app.button, 'Consultar metadados e livro').click().run()
            self.assertTrue(widget(self.app.checkbox, 'Usar profundidade de asks observada').disabled)
            self.assertTrue(any('profundidade indisponível' in x.value for x in self.app.warning))
        livro = Observacao('livro', ativo.nome, self.now, self.now,
                           {'asks': ((Decimal('0.02'), Decimal(2)),), 'state': 'open'})
        with patch('mercado_deribit.obter_metadados', return_value=(ativo, self.now, dict(meta, state='locked'))), patch('mercado_deribit.coletar_livro', return_value=livro):
            widget(self.app.button, 'Consultar metadados e livro').click().run()
        self.assertTrue(widget(self.app.checkbox, 'Usar profundidade de asks observada').disabled)
        self.app.radio[0].set_value('Manual').run()
        self.assertTrue(any(x.label == 'Strike USD' for x in self.app.number_input))

    def test_cenario_premio_muito_pequeno(self):
        self.preencher()
        widget(self.app.number_input, 'Forward inicial USD').set_value(100000.0)
        widget(self.app.number_input, 'Índice BTC no cenário USD').set_value(100000.0)
        widget(self.app.number_input, 'Strike USD').set_value(90000.0)
        widget(self.app.number_input, 'IV no cenário (%)').set_value(20.0)
        self.app.run()
        self.assertFalse(self.app.exception)
        self.assertFalse(self.app.error, [x.value for x in self.app.error])
        self.assertTrue(any('valor teórico' in x.value for x in self.app.markdown))

    def test_premio_usd_equivale_btc_e_retorno_aparece(self):
        self.preencher()
        antes = self.app.dataframe[0].value.iloc[0]
        widget(self.app.selectbox, 'Moeda do prêmio manual').set_value('USD').run()
        widget(self.app.number_input, 'Prêmio manual de compra USD por contrato').set_value(2000.0).run()
        depois = self.app.dataframe[0].value.iloc[0]
        self.assertEqual(antes['Prêmio BTC'], depois['Prêmio BTC'])
        self.assertEqual(antes['P&L bruto USD'], depois['P&L bruto USD'])
        self.assertEqual(antes['Retorno bruto BTC'], depois['Retorno bruto BTC'])
        self.assertEqual(depois['Retorno líquido BTC'], 'indisponível')
        self.assertFalse(self.app.error)

    def test_cadastro_e_livro_simulados(self):
        expiry = self.now + timedelta(days=30)
        item = Instrumento('BTC-1JAN30-100000-P', expiry, Decimal('100000'), True, 30)
        cadastro = Cadastro('atual', (item,), (item,), completo_verificado=True, coletado_em=self.now)
        meta = {'state': 'open', 'contract_size': Decimal('1'), 'min_trade_amount': Decimal('0.1')}
        livro = Observacao('livro', item.nome, self.now, self.now,
                          {'asks': ((Decimal('0.02'), Decimal('2')),), 'bids': (), 'indice_usd': Decimal('100000'),
                           'iv_percentual': Decimal('60'), 'state': 'open'})
        with patch('mercado_deribit.atualizar_cadastro', return_value=cadastro):
            widget(self.app.button, 'Atualizar cadastro na Deribit').click().run()
        self.app.radio[0].set_value('Cadastro Deribit').run()
        resumo = {'instrument_name': item.nome, 'creation_timestamp': int(self.now.timestamp() * 1000), 'mark_price': 0.02}
        with patch('mercado_deribit.coletar_resumo_agregado', return_value=([resumo], self.now)) as coletar:
            widget(self.app.button, 'Atualizar resumo agregado de opções').click().run()
            self.assertEqual(coletar.call_count, 1)
            self.app.run()
            self.assertEqual(coletar.call_count, 1)
        self.assertTrue(any('Resumo observado' in str(x.value) for x in self.app.markdown))
        with patch('mercado_deribit.coletar_resumo_agregado', side_effect=ErroMercado('offline')):
            widget(self.app.button, 'Atualizar resumo agregado de opções').click().run()
        self.assertTrue(any('offline' in x.value for x in self.app.error))
        with patch('mercado_deribit.obter_metadados', return_value=(item, self.now, meta)), patch('mercado_deribit.coletar_livro', return_value=livro):
            widget(self.app.button, 'Consultar metadados e livro').click().run()
        self.assertFalse(self.app.exception)
        self.assertTrue(any('Metadados observados' in str(x.value) for x in self.app.markdown))
        self.assertFalse(self.app.checkbox[0].disabled)
        widget(self.app.button, 'Aplicar dados observados').click().run()
        self.assertEqual(widget(self.app.number_input, 'Índice inicial USD').value, 100000.0)
        self.assertEqual(widget(self.app.number_input, 'IV inicial (%)').value, 60.0)
        self.assertEqual(self.app.number_input(key='min0').value, 0.1)
        self.assertEqual(self.app.number_input(key='tam0').value, 1.0)
        self.assertIsNone(widget(self.app.number_input, 'Forward inicial USD').value)
        self.assertEqual(self.app.number_input(key='inc0').value, 0.1)
        with patch('snapshots_opcoes.salvar_snapshots', return_value=1) as salvar:
            widget(self.app.button, 'Salvar snapshot observado').click().run()
        salvar.assert_called_once()
        with patch('snapshots_opcoes.salvar_snapshots', side_effect=OSError('disco indisponível')):
            widget(self.app.button, 'Salvar snapshot observado').click().run()
        self.assertTrue(any('disco indisponível' in x.value for x in self.app.error))
        a = self.app
        widget(a.text_input, 'Instante de entrada (UTC)').set_value(self.now.isoformat())
        widget(a.text_input, 'Instante de revenda (UTC)').set_value((self.now + timedelta(days=1)).isoformat())
        for nome, valor in {'Índice inicial USD': 100000.0, 'Forward inicial USD': 101000.0,
                            'Índice BTC no cenário USD': 80000.0, 'IV inicial (%)': 60.0,
                            'IV no cenário (%)': 70.0, 'Orçamento por contrato comparado': 10000.0,
                            'Quantidade mínima de contratos': 0.1, 'Incremento de contratos': 0.1,
                            'Tamanho do contrato em BTC': 1.0}.items():
            widget(a.number_input, nome).set_value(valor)
        a.checkbox[0].check().run()
        self.assertFalse(a.exception)
        self.assertFalse(a.error)
        self.assertTrue(any('valor teórico' in x.value for x in a.markdown))

    def test_projecao_transferencia_explicita_e_slider_sem_calibracao(self):
        ref = SimpleNamespace(origem='Deribit BTC-PERPETUAL', resolucao='diária',
            referencia_utc=self.now, preco_referencia_usd=100000.0,
            tamanho_amostra=100, quantis=((0.05, 80000.0), (0.5, 100000.0), (0.95, 120000.0)), avisos=())
        with patch('referencia_btc.calcular_referencia', return_value=ref) as calibrar:
            widget(self.app.button, 'Calibrar projeção com dados locais').click().run()
            self.assertEqual(calibrar.call_count, 1)
            widget(self.app.button, 'Enviar cenário e horário ao simulador').click().run()
            self.assertTrue(any('explicitamente' in e.value for e in self.app.error))
            widget(self.app.number_input, 'Hipótese explícita: índice menos perpétuo (USD)').set_value(-1000.0)
            widget(self.app.button, 'Enviar cenário e horário ao simulador').click().run()
            self.assertEqual(widget(self.app.number_input, 'Índice BTC no cenário USD').value, 79000.0)
            self.assertEqual(widget(self.app.text_input, 'Instante de revenda (UTC)').value,
                             (self.now + timedelta(days=10)).isoformat())
            with patch('mercado_deribit.urlopen', side_effect=AssertionError('rede')), \
                 patch('avaliacao_referencia_btc.avaliar', side_effect=AssertionError('backtest')):
                widget(self.app.slider, 'Ajuste do índice de cenário (%)').set_value(90).run()
            self.assertEqual(calibrar.call_count, 1)
            self.assertFalse(self.app.exception)

    def test_projecao_falha_e_referencia_defasada(self):
        with patch('referencia_btc.calcular_referencia', side_effect=FileNotFoundError('sem dados')):
            widget(self.app.button, 'Calibrar projeção com dados locais').click().run()
        self.assertTrue(any('sem dados' in e.value for e in self.app.error))
        ref = SimpleNamespace(origem='Deribit BTC-PERPETUAL', resolucao='diária',
            referencia_utc=self.now-timedelta(days=2), preco_referencia_usd=100000.0,
            tamanho_amostra=100, quantis=((0.05, 80000.0), (0.5, 100000.0), (0.95, 120000.0)), avisos=())
        with patch('referencia_btc.calcular_referencia', return_value=ref):
            widget(self.app.button, 'Calibrar projeção com dados locais').click().run()
        widget(self.app.number_input, 'Hipótese explícita: índice menos perpétuo (USD)').set_value(0.0)
        widget(self.app.button, 'Enviar cenário e horário ao simulador').click().run()
        self.assertTrue(any('defasada' in e.value for e in self.app.error))
        self.assertIsNone(widget(self.app.number_input, 'Índice BTC no cenário USD').value)
        self.assertFalse(self.app.exception)

    def test_projecao_oculta_quando_resolucao_muda(self):
        ref = SimpleNamespace(origem='Deribit BTC-PERPETUAL', resolucao='diária',
            referencia_utc=self.now, preco_referencia_usd=100000.0, tamanho_amostra=100,
            quantis=((0.05, 80000.0), (0.5, 100000.0), (0.95, 120000.0)), avisos=())
        with patch('referencia_btc.calcular_referencia', return_value=ref):
            widget(self.app.button, 'Calibrar projeção com dados locais').click().run()
        widget(self.app.selectbox, 'Resolução da projeção').set_value('Horária — 240 horas').run()
        self.assertFalse(any(b.label == 'Enviar cenário e horário ao simulador' for b in self.app.button))
        self.assertFalse(self.app.exception)

    def test_atualizacao_explicita_e_falha(self):
        a = self.app
        ref = SimpleNamespace(origem='Deribit BTC-PERPETUAL', resolucao='diária',
            referencia_utc=self.now, preco_referencia_usd=100000.0, tamanho_amostra=100,
            quantis=((0.05, 80000.0), (0.5, 100000.0), (0.95, 120000.0)), avisos=())
        with patch('referencia_btc.calcular_referencia', return_value=ref):
            widget(a.button, 'Calibrar projeção com dados locais').click().run()
        self.assertTrue(any(b.label == 'Enviar cenário e horário ao simulador' for b in a.button))
        with patch('coletar_dados.atualizar_precos_diarios', return_value=3000) as atualizar:
            widget(a.button, 'Atualizar dados da resolução selecionada').click().run()
            self.assertEqual(atualizar.call_count, 1)
            self.assertTrue(any('3000 registros' in x.value for x in a.success))
            self.assertFalse(any(b.label == 'Enviar cenário e horário ao simulador' for b in a.button))
            a.run()
            self.assertEqual(atualizar.call_count, 1)
        with patch('coletar_dados.atualizar_precos_diarios', side_effect=RuntimeError('offline')):
            widget(a.button, 'Atualizar dados da resolução selecionada').click().run()
        self.assertTrue(any('offline' in x.value for x in a.error))
        widget(a.selectbox, 'Resolução da projeção').set_value('Horária — 240 horas').run()
        with patch('coletar_horario_deribit.atualizar_horario', return_value=1000) as atualizar:
            widget(a.button, 'Atualizar dados da resolução selecionada').click().run()
            self.assertEqual(atualizar.call_count, 1)
            self.assertTrue(any('1000 registros' in x.value for x in a.success))
        with patch('coletar_horario_deribit.atualizar_horario', side_effect=RuntimeError('página incompleta')):
            widget(a.button, 'Atualizar dados da resolução selecionada').click().run()
        self.assertTrue(any('página incompleta' in x.value for x in a.error))
        self.assertFalse(a.exception)


if __name__ == '__main__':
    unittest.main()
