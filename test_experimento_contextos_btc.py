import math
from datetime import timedelta
import unittest
from unittest.mock import patch

from avaliacao_referencia_btc import TREINO, SELECAO, TESTE, HORIZONTE
from experimento_contextos_btc import atributos, treinar, prever, periodo, avaliar_experimento, INTERNO, KS


class ContextosTests(unittest.TestCase):
    def setUp(self):
        self.p = {TREINO + timedelta(days=i): 100 * math.exp(.0001*i + .03*math.sin(i/19))
                  for i in range((TESTE-TREINO).days + 31)}

    def test_atributos_ignoram_futuro(self):
        t = SELECAO
        original = atributos(self.p, t)
        futuro = {k: v * 3 if k > t else v for k, v in self.p.items()}
        self.assertEqual(original, atributos(futuro, t))
        with self.assertRaises(ValueError):
            atributos(self.p, TREINO + timedelta(days=10))

    def test_treino_purga_e_invariancia_ao_futuro(self):
        modelo = treinar(self.p, INTERNO)
        futuro = {k: v * 3 if k >= INTERNO else v for k, v in self.p.items()}
        self.assertEqual(modelo, treinar(futuro, INTERNO))
        tempos = [c[0] for c in modelo[0]]
        self.assertLess(tempos[-1] + timedelta(days=HORIZONTE), INTERNO)
        self.assertTrue(all(b-a == timedelta(days=HORIZONTE) for a, b in zip(tempos, tempos[1:])))
        self.assertEqual(len(prever(modelo, atributos(self.p, INTERNO), self.p[INTERNO], KS[0])), 3)
        with self.assertRaises(ValueError):
            prever(modelo, atributos(self.p, INTERNO), self.p[INTERNO], 999)

    def test_metricas_conhecidas(self):
        modelo = treinar(self.p, INTERNO)
        t = INTERNO
        instantes = ((t.isoformat(), (t+timedelta(days=HORIZONTE)).isoformat()),)
        p = periodo(self.p, modelo, instantes, KS[0])
        baixo, centro, alto = prever(modelo, atributos(self.p, t), self.p[t], KS[0])
        real = self.p[t+timedelta(days=HORIZONTE)]
        self.assertAlmostEqual(p['mae_centro_usd'], abs(centro-real))
        self.assertAlmostEqual(p['interval_score_usd'], alto-baixo+20*(max(baixo-real, 0)+max(real-alto, 0)))
        self.assertEqual(p['cobertura'], baixo <= real <= alto)

    def test_teste_final_nao_altera_selecao_ou_k(self):
        def benchmark(*_):
            def ponto(t):
                return {'instantes': ((t.isoformat(), (t+timedelta(days=HORIZONTE)).isoformat()),),
                        'mae_centro_usd': 1000, 'interval_score_usd': 1000}
            return {'selecao': ponto(SELECAO), 'teste_final': ponto(TESTE)}
        with patch('experimento_contextos_btc._fechamentos', return_value=self.p), patch('experimento_contextos_btc.avaliar', side_effect=benchmark):
            original = avaliar_experimento('ignorado')
        alterado = {k: v * 2 if k >= TESTE else v for k, v in self.p.items()}
        with patch('experimento_contextos_btc._fechamentos', return_value=alterado), patch('experimento_contextos_btc.avaliar', side_effect=benchmark):
            novo = avaliar_experimento('ignorado')
        self.assertEqual(original['k'], novo['k'])
        self.assertEqual(original['validacao_interna'], novo['validacao_interna'])
        self.assertEqual(original['selecao'], novo['selecao'])
        self.assertEqual(original['selecao']['instantes'], benchmark()['selecao']['instantes'])
        self.assertEqual(original['teste_final']['instantes'], benchmark()['teste_final']['instantes'])

if __name__ == '__main__':
    unittest.main()
