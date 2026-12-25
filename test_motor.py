import math
import unittest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from motor import preco_put_inversa, payoff_put_vencimento, cenario_put_inversa

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def price(indice=100, forward=100, strike=100, iv=0.2, seconds=365 * 86400):
    return preco_put_inversa(indice_usd=indice, forward_usd=forward,
                             strike_usd=strike, iv_decimal=iv,
                             instante=NOW, vencimento=NOW + timedelta(seconds=seconds))


class MotorTests(unittest.TestCase):
    def test_referencia_black_scholes_independente(self):
        # BSM europeu S=K=100, r=5%, T=1, sigma=20%: put 5.57352602225697.
        # Federal Reserve Bank of Atlanta, Economic Review 2000 Q1, p. 30:
        # https://fraser.stlouisfed.org/files/docs/publications/frbatlreview/rev_frbatl_2000_v85no1.pdf
        value = price(forward=100 * math.exp(0.05))
        self.assertAlmostEqual(value.usd, 5.57352602225697, places=12)
        self.assertAlmostEqual(value.btc, 0.0557352602225697, places=14)

    def test_quadratura_independente(self):
        # Integra diretamente o payoff lognormal sob a distribuição do forward,
        # sem usar a função cumulativa normal ou a fórmula do motor.
        forward, strike, indice, iv = 105.0, 115.0, 100.0, 0.4
        h, count = 0.001, 16000
        def integrand(z):
            future = forward * math.exp(-iv * iv / 2 + iv * z)
            return max(strike - future, 0) * math.exp(-z*z/2) / math.sqrt(2*math.pi)
        total = integrand(-8) + integrand(8)
        total += 4 * sum(integrand(-8 + i*h) for i in range(1, count, 2))
        total += 2 * sum(integrand(-8 + i*h) for i in range(2, count, 2))
        valor_usd = (total * h / 3) * indice / forward
        self.assertAlmostEqual(price(indice, forward, strike, iv).usd, valor_usd, delta=0.00001)

    def test_limites_e_payoff(self):
        self.assertAlmostEqual(price(forward=120, strike=150, iv=0).btc, 0.25)
        self.assertEqual(price(forward=120, strike=100, iv=0).btc, 0)
        self.assertAlmostEqual(price(iv=1e-12).btc, 1e-12 / math.sqrt(2 * math.pi), delta=1e-25)
        self.assertGreater(price(iv=0.2, seconds=0.000001).btc, 0)
        self.assertEqual(payoff_put_vencimento(strike_usd=100, preco_liquidacao_usd=80).usd, 20)
        self.assertEqual(payoff_put_vencimento(strike_usd=100, preco_liquidacao_usd=80).btc, 0.25)
        self.assertEqual(payoff_put_vencimento(strike_usd=100, preco_liquidacao_usd=100).btc, 0)
        self.assertEqual(payoff_put_vencimento(strike_usd=100, preco_liquidacao_usd=120).usd, 0)

    def test_fusos_e_horario_verao(self):
        zone = ZoneInfo("America/New_York")
        start = datetime(2026, 3, 8, 1, 30, tzinfo=zone)
        end = datetime(2026, 3, 8, 3, 30, tzinfo=zone)
        actual = preco_put_inversa(indice_usd=100, forward_usd=100, strike_usd=100,
                                   iv_decimal=0.2, instante=start, vencimento=end)
        self.assertEqual(actual, price(seconds=3600))

    def test_validacao_entradas(self):
        args = dict(indice_usd=100, forward_usd=100, strike_usd=100, iv_decimal=0.2,
                    instante=NOW, vencimento=NOW + timedelta(days=1))
        for field in ("indice_usd", "forward_usd", "strike_usd"):
            for invalid in (0, -1, float('nan'), float('inf'), True, '100'):
                with self.subTest(field=field, invalid=invalid), self.assertRaises(ValueError):
                    preco_put_inversa(**{**args, field: invalid})
        for invalid in (-1, 80, float('nan'), float('inf'), True, '0.8'):
            with self.subTest(iv=invalid), self.assertRaises(ValueError):
                preco_put_inversa(**{**args, 'iv_decimal': invalid})
        for invalid in (NOW, NOW - timedelta(seconds=1), datetime(2027, 1, 1), 'tomorrow'):
            with self.subTest(vencimento=invalid), self.assertRaises(ValueError):
                preco_put_inversa(**{**args, 'vencimento': invalid})
        for invalid in (0, -1, float('nan'), float('inf')):
            with self.assertRaises(ValueError):
                payoff_put_vencimento(strike_usd=100, preco_liquidacao_usd=invalid)


class CenarioTests(unittest.TestCase):
    def cenario(self, **overrides):
        args = dict(indice_inicial_usd=100, forward_inicial_usd=110,
                    indice_cenario_usd=90, strike_usd=100, iv_inicial_decimal=0.4,
                    instante_inicial=NOW, instante_cenario=NOW + timedelta(days=182.5),
                    vencimento=NOW + timedelta(days=365))
        return cenario_put_inversa(**{**args, **overrides})

    def test_base_forward_desconto_e_reproducao(self):
        result = self.cenario()
        self.assertAlmostEqual(result.base_continua_anual, math.log(1.1))
        self.assertAlmostEqual(result.forward_cenario_usd, 90 * math.sqrt(1.1))
        self.assertAlmostEqual(result.desconto_cenario, 1 / math.sqrt(1.1))
        self.assertEqual(result.iv_inicial_decimal, result.iv_cenario_decimal)
        self.assertEqual(result, self.cenario())
        self.assertEqual(result.valor, preco_put_inversa(
            indice_usd=90, forward_usd=result.forward_cenario_usd, strike_usd=100,
            iv_decimal=0.4, instante=result.instante_cenario, vencimento=result.vencimento))

    def test_sensibilidades_com_hipoteses_fixas(self):
        base = self.cenario(forward_inicial_usd=100, indice_cenario_usd=120)
        iv = self.cenario(forward_inicial_usd=100, indice_cenario_usd=120, iv_cenario_decimal=0.8)
        self.assertGreater(iv.valor.usd, base.valor.usd)  # PUT OTM
        baixa = self.cenario(forward_inicial_usd=100, indice_cenario_usd=80)
        self.assertGreater(baixa.valor.usd, base.valor.usd)
        self.assertLess(self.cenario(forward_inicial_usd=120).valor.usd,
                        self.cenario(forward_inicial_usd=100).valor.usd)
        self.assertGreater(self.cenario(forward_inicial_usd=100, instante_cenario=NOW).valor.usd,
                           self.cenario(forward_inicial_usd=100).valor.usd)
        self.assertAlmostEqual(self.cenario(indice_cenario_usd=180).forward_cenario_usd,
                               2 * self.cenario().forward_cenario_usd)

    def test_vencimento_e_prazo_inicial_minimo(self):
        fim = NOW + timedelta(seconds=1)
        result = self.cenario(instante_cenario=fim, vencimento=fim)
        self.assertEqual(result.forward_cenario_usd, 90)
        self.assertEqual(result.valor.usd, 10)
        self.assertEqual(result.tipo_valor, "payoff hipotético no vencimento")
        with self.assertRaises(ValueError):
            self.cenario(instante_cenario=NOW, vencimento=NOW + timedelta(microseconds=999999))
        with self.assertRaises(ValueError):
            self.cenario(instante_cenario=fim + timedelta(microseconds=1), vencimento=fim)

    def test_entradas_invalidas(self):
        for field, invalid in (("indice_inicial_usd", 0), ("forward_inicial_usd", None),
                               ("indice_cenario_usd", float('nan')), ("strike_usd", -1),
                               ("iv_inicial_decimal", 80), ("iv_cenario_decimal", -1),
                               ("instante_inicial", datetime(2026, 1, 1)),
                               ("instante_cenario", NOW - timedelta(seconds=1))):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.cenario(**{field: invalid})


if __name__ == '__main__':
    unittest.main()
