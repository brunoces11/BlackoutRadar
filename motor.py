"""Precificação teórica de opções inversas BTC e payoff de PUT no vencimento.

Convenções Deribit: https://support.deribit.com/hc/en-us/articles/31424939096093-Inverse-Options
O forward determina o desconto implícito: exp(-r*T) = índice/forward.
IV é anual e decimal (0,80 = 80%), ano de 365 dias e tempos com fuso.
Valores são por contrato de 1 BTC; não incluem taxas nem execução.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import math

SEGUNDOS_ANO = 365 * 24 * 60 * 60
MULTIPLICADOR_BTC_POR_CONTRATO = 1.0


@dataclass(frozen=True)
class ValorPut:
    usd: float
    btc: float


@dataclass(frozen=True)
class CenarioPut:
    """Hipóteses e valor por contrato; preços de referência são índice USD."""
    indice_inicial_usd: float
    forward_inicial_usd: float
    indice_cenario_usd: float
    forward_cenario_usd: float
    strike_usd: float
    iv_inicial_decimal: float
    iv_cenario_decimal: float
    instante_inicial: datetime
    instante_cenario: datetime
    vencimento: datetime
    prazo_inicial_anos: float
    prazo_cenario_anos: float
    base_continua_anual: float
    desconto_cenario: float
    valor: ValorPut
    tipo_valor: str


def _positivo(valor, nome):
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise ValueError(f"{nome} deve ser número positivo finito")
    try:
        valor = float(valor)
    except OverflowError as exc:
        raise ValueError(f"{nome} fora do intervalo suportado") from exc
    if not math.isfinite(valor) or valor <= 0:
        raise ValueError(f"{nome} deve ser número positivo finito")
    return valor


def _instante(valor, nome):
    if not isinstance(valor, datetime) or valor.tzinfo is None or valor.utcoffset() is None:
        raise ValueError(f"{nome} deve ser datetime com fuso horário")
    return valor


def preco_put_inversa(*, indice_usd, forward_usd, strike_usd, iv_decimal,
                       instante, vencimento):
    """Valor teórico de uma PUT viva, por contrato, sem arredondamento de tick.

    Não aceita data no ou após vencimento: use payoff_put_vencimento com o
    preço de liquidação oficial ou um cenário explicitamente identificado.
    O limite de IV de 10 (1000%) rejeita percentuais inseridos como decimais.
    """
    indice = _positivo(indice_usd, "indice_usd")
    forward = _positivo(forward_usd, "forward_usd")
    strike = _positivo(strike_usd, "strike_usd")
    instante = _instante(instante, "instante")
    vencimento = _instante(vencimento, "vencimento")
    if isinstance(iv_decimal, bool) or not isinstance(iv_decimal, (int, float)):
        raise ValueError("iv_decimal deve ser número entre 0 e 10, em unidade decimal")
    try:
        iv = float(iv_decimal)
    except OverflowError as exc:
        raise ValueError("iv_decimal fora do intervalo suportado") from exc
    if not math.isfinite(iv) or not 0 <= iv <= 10:
        raise ValueError("iv_decimal deve ser número entre 0 e 10, em unidade decimal")
    segundos = (vencimento.astimezone(timezone.utc) - instante.astimezone(timezone.utc)).total_seconds()
    if segundos <= 0:
        raise ValueError("a opção não está viva; informe preço de liquidação no payoff")
    raiz_t = math.sqrt(segundos / SEGUNDOS_ANO)
    volatilidade = iv * raiz_t
    razao = strike / forward
    if not math.isfinite(razao) or razao == 0:
        raise ValueError("relação entre strike e forward fora do intervalo suportado")
    if volatilidade == 0:
        btc = max(razao - 1, 0.0)
    elif razao == 1:
        # Evita cancelamento de dois valores próximos a 0,5 quando IV ou T é pequeno.
        btc = math.erf(volatilidade / (2 * math.sqrt(2)))
    else:
        d1 = (-math.log(razao) / volatilidade) + volatilidade / 2
        d2 = d1 - volatilidade
        n1 = math.erfc(d1 / math.sqrt(2)) / 2
        n2 = math.erfc(d2 / math.sqrt(2)) / 2
        if volatilidade < 1e-5 and abs(d1) < 8:
            # Diferença de CDFs por integral local: evita cancelamento próximo do ATM.
            meio = d1 - volatilidade / 2
            diferenca = (math.exp(-meio * meio / 2) / math.sqrt(2 * math.pi)
                         * volatilidade * (1 + (meio * meio - 1) * volatilidade**2 / 24))
            btc = max((razao - 1) * n2 + diferenca, 0.0)
        else:
            btc = max(razao * n2 - n1, 0.0)
    usd = btc * indice
    if not math.isfinite(btc) or not math.isfinite(usd):
        raise ValueError("resultado fora do intervalo numérico suportado")
    return ValorPut(usd=usd, btc=btc)


def payoff_put_vencimento(*, strike_usd, preco_liquidacao_usd):
    """Payoff bruto por contrato de 1 BTC ao vencimento.

    O preço deve ser o índice TWAP oficial para liquidação observada; um
    preço hipotético produz apenas um cenário, nunca liquidação comprovada.
    """
    strike = _positivo(strike_usd, "strike_usd")
    liquidacao = _positivo(preco_liquidacao_usd, "preco_liquidacao_usd")
    usd = max(strike - liquidacao, 0.0)
    btc = usd / liquidacao
    if not math.isfinite(btc):
        raise ValueError("resultado fora do intervalo numérico suportado")
    return ValorPut(usd=usd, btc=btc)


def preco_call_inversa(*, indice_usd, forward_usd, strike_usd, iv_decimal,
                        instante, vencimento):
    """Black inverso por contrato de 1 BTC, com a mesma convenção da PUT.

    A simetria C(q) = q P(1/q) reaproveita a avaliação estável das caudas
    e do limite de IV zero, sem subtrair uma PUT grande de seu intrínseco.
    ValorPut é mantido como contêiner por compatibilidade com o motor atual.
    """
    indice = _positivo(indice_usd, 'indice_usd')
    forward = _positivo(forward_usd, 'forward_usd')
    strike = _positivo(strike_usd, 'strike_usd')
    simetrica = preco_put_inversa(
        indice_usd=indice, forward_usd=strike, strike_usd=forward,
        iv_decimal=iv_decimal, instante=instante, vencimento=vencimento)
    btc = (strike / forward) * simetrica.btc
    usd = btc * indice
    if not math.isfinite(btc) or not math.isfinite(usd):
        raise ValueError('resultado fora do intervalo numérico suportado')
    return ValorPut(usd=usd, btc=btc)


def cenario_put_inversa(*, indice_inicial_usd, forward_inicial_usd,
                         indice_cenario_usd, strike_usd, iv_inicial_decimal,
                         instante_inicial, instante_cenario, vencimento,
                         iv_cenario_decimal=None):
    """Cenário determinístico sem rede, com índice USD e base contínua constante.

    Ano de 365 dias; desconto implícito S*/F*. IV decimal inicial é mantida
    quando não ajustada. Prazo inicial mínimo: 1 segundo, para não inferir
    uma taxa anualizada de um intervalo menor. No vencimento o valor é um
    payoff hipotético pelo índice do cenário, não uma liquidação observada.
    Não admite instante posterior ao vencimento nem anterior à referência.
    """
    indice0 = _positivo(indice_inicial_usd, "indice_inicial_usd")
    forward0 = _positivo(forward_inicial_usd, "forward_inicial_usd")
    indice = _positivo(indice_cenario_usd, "indice_cenario_usd")
    strike = _positivo(strike_usd, "strike_usd")
    inicio = _instante(instante_inicial, "instante_inicial").astimezone(timezone.utc)
    momento = _instante(instante_cenario, "instante_cenario").astimezone(timezone.utc)
    fim = _instante(vencimento, "vencimento").astimezone(timezone.utc)
    segundos0 = (fim - inicio).total_seconds()
    if segundos0 < 1:
        raise ValueError("prazo inicial deve ser de pelo menos 1 segundo")
    if not inicio <= momento <= fim:
        raise ValueError("instante_cenario deve estar entre instante_inicial e vencimento")
    # Reutiliza a validação da IV, inclusive para o cenário no vencimento.
    preco_put_inversa(indice_usd=indice0, forward_usd=forward0, strike_usd=strike,
                      iv_decimal=iv_inicial_decimal, instante=inicio, vencimento=fim)
    iv = iv_inicial_decimal if iv_cenario_decimal is None else iv_cenario_decimal
    preco_put_inversa(indice_usd=indice0, forward_usd=forward0, strike_usd=strike,
                      iv_decimal=iv, instante=inicio, vencimento=fim)
    tau0 = segundos0 / SEGUNDOS_ANO
    tau = (fim - momento).total_seconds() / SEGUNDOS_ANO
    base = (math.log(forward0) - math.log(indice0)) / tau0
    try:
        forward = indice * math.exp(base * tau)
        desconto = indice / forward
    except (OverflowError, ZeroDivisionError) as exc:
        raise ValueError("forward ou desconto fora do intervalo suportado") from exc
    if not math.isfinite(base) or not math.isfinite(forward) or forward <= 0 or not math.isfinite(desconto) or desconto <= 0:
        raise ValueError("forward ou desconto fora do intervalo suportado")
    if momento == fim:
        valor = payoff_put_vencimento(strike_usd=strike, preco_liquidacao_usd=indice)
        tipo = "payoff hipotético no vencimento"
    else:
        valor = preco_put_inversa(indice_usd=indice, forward_usd=forward, strike_usd=strike,
                                  iv_decimal=iv, instante=momento, vencimento=fim)
        tipo = "valor teórico de opção viva"
    return CenarioPut(indice0, forward0, indice, forward, strike,
                      float(iv_inicial_decimal), float(iv), inicio, momento, fim,
                      tau0, tau, base, desconto, valor, tipo)
