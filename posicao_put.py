"""Simulação de compra e resultado de PUT inversa, sem rede ou execução real.

Quantidades e níveis do livro são expressos em contratos de 1 BTC; prêmios e
taxas unitárias são em BTC por contrato. Taxas são valores informados pelo
chamador, não inferidos da comissão da API (que não expressa todos os limites).
O orçamento cobre prêmio e taxa de entrada conhecida; se esta for desconhecida,
o saldo é apenas estimativa antes dessa taxa. Não modela câmbio, spread futuro,
funding, impostos, tarifas de conversão nem compensação com posições em futuros.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_DOWN, localcontext

from motor import CenarioPut


def _d(value, name, *, positive=False, allow_small=False):
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, float, str)):
        raise ValueError(f"{name}: número inválido")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{name}: número inválido") from exc
    if not result.is_finite() or result < 0 or (positive and result == 0):
        raise ValueError(f"{name}: valor fora do domínio")
    if (len(result.as_tuple().digits) > 20 or result.adjusted() > 18
            or (result.adjusted() < -18 and not allow_small)):
        raise ValueError(f"{name}: precisão ou magnitude fora do intervalo suportado")
    return result


def _utc(value, name):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name}: datetime com fuso obrigatório")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class Posicao:
    strike_usd: Decimal
    instante_entrada: datetime
    vencimento: datetime
    quantidade: Decimal
    solicitada: Decimal | None
    custo_premio_btc: Decimal
    taxa_entrada_btc: Decimal | None
    saldo_orcamento: Decimal
    moeda_orcamento: str
    referencia_entrada_usd: Decimal
    origem_entrada: str
    niveis_executados: tuple
    limitada_por_orcamento: bool
    liquidez_insuficiente: bool
    observacoes: tuple[str, ...]


@dataclass(frozen=True)
class ResultadoPosicao:
    tipo: str
    valor_bruto_btc: Decimal
    valor_bruto_usd: Decimal
    custo_premio_btc: Decimal
    custo_premio_usd: Decimal
    taxa_entrada_btc: Decimal | None
    taxa_saida_btc: Decimal | None
    pnl_bruto_btc: Decimal
    pnl_fluxos_usd: Decimal
    pnl_liquido_btc: Decimal | None
    pnl_liquido_usd: Decimal | None
    retorno_bruto_btc: Decimal | None
    retorno_bruto_usd: Decimal | None
    retorno_liquido_btc: Decimal | None
    retorno_liquido_usd: Decimal | None
    referencia_saida_usd: Decimal
    observacoes: tuple[str, ...]


def comprar_put(*, orcamento, moeda_orcamento, referencia_entrada_usd,
                quantidade_minima, incremento, tamanho_contrato_btc,
                strike_usd, instante_entrada, vencimento,
                quantidade=None, preco_manual_btc=None, asks=None,
                taxa_entrada_btc_por_contrato=None):
    """Compra hipotética por livro observado OU preço manual.

    A taxa unitária é custo BTC efetivo informado, constante entre níveis;
    use valor apropriado às condições da conta ou None quando desconhecido.
    O orçamento em USD é convertido pela referência de entrada, sem executar
    câmbio. Quantidade omitida maximiza contratos dentro do orçamento e livro.
    """
    with localcontext() as ctx:
        ctx.prec = 80
        ctx.rounding = ROUND_DOWN
        budget = _d(orcamento, "orcamento")
        ref = _d(referencia_entrada_usd, "referencia_entrada_usd", positive=True)
        minimo = _d(quantidade_minima, "quantidade_minima", positive=True)
        passo = _d(incremento, "incremento", positive=True)
        tamanho = _d(tamanho_contrato_btc, "tamanho_contrato_btc", positive=True)
        strike = _d(strike_usd, "strike_usd", positive=True)
        entrada = _utc(instante_entrada, "instante_entrada")
        expiry = _utc(vencimento, "vencimento")
        if entrada >= expiry:
            raise ValueError("entrada exige opção viva")
        if tamanho != 1:
            raise ValueError("somente contrato inverso comprovado de 1 BTC é suportado")
        if minimo % passo:
            raise ValueError("quantidade mínima deve ser múltipla do incremento")
        if moeda_orcamento not in ("BTC", "USD"):
            raise ValueError("moeda_orcamento deve ser BTC ou USD")
        requested = None if quantidade is None else _d(quantidade, "quantidade", positive=True)
        if requested is not None and (requested < minimo or requested % passo):
            raise ValueError("quantidade solicitada deve respeitar mínimo e incremento")
        if (preco_manual_btc is None) == (asks is None):
            raise ValueError("informe exatamente um preço manual ou livro de asks")
        fee = None if taxa_entrada_btc_por_contrato is None else _d(taxa_entrada_btc_por_contrato, "taxa_entrada")
        budget_btc = budget if moeda_orcamento == "BTC" else budget / ref
        if asks is None:
            price = _d(preco_manual_btc, "preco_manual_btc", positive=True)
            # A quantidade máxima é limitada pelo orçamento, não há liquidez comprovada.
            levels = ((price, budget_btc / (price + (fee or 0))),)
            source = "preço manual hipotético"
        else:
            if not isinstance(asks, (list, tuple)):
                raise ValueError("asks deve conter níveis de preço e quantidade")
            levels = []
            for level in asks:
                if not isinstance(level, (tuple, list)) or len(level) != 2:
                    raise ValueError("nível de ask inválido")
                levels.append((_d(level[0], "preço ask", positive=True),
                               _d(level[1], "quantidade ask", positive=True)))
            if any(levels[i][0] >= levels[i+1][0] for i in range(len(levels)-1)):
                raise ValueError("asks devem ter preços crescentes sem duplicatas")
            source = "livro observado; execução não garantida"
        available = sum((q for _, q in levels), Decimal(0))
        remaining = budget_btc
        affordable = Decimal(0)
        for price, qty in levels:
            take = min(qty, remaining / (price + (fee or 0)))
            affordable += take
            remaining -= take * (price + (fee or 0))
        target = min(affordable, requested) if requested is not None else affordable
        filled = (target / passo).to_integral_value(rounding=ROUND_DOWN) * passo
        if filled < minimo:
            filled = Decimal(0)
        remainder = filled
        executions = []
        premium = Decimal(0)
        for price, qty in levels:
            take = min(qty, remainder)
            if take:
                executions.append((price, take))
                premium += price * take
                remainder -= take
        entry_fee = None if fee is None else fee * filled
        spent_btc = premium + (entry_fee or 0)
        saldo = budget - (spent_btc if moeda_orcamento == "BTC" else spent_btc * ref)
        notes = ["Câmbio BTC/USD de entrada é referência, sem custo de conversão modelado."]
        if fee is None:
            notes.append("Taxa de entrada desconhecida: orçamento e saldo não a incluem.")
        if asks is None:
            notes.append("Preço manual é hipótese; liquidez não verificada.")
        elif requested is None:
            notes.append("Quantidade máxima limitada à profundidade observada; não há garantia de liquidez adicional.")
        return Posicao(strike, entrada, expiry, filled, requested, premium, entry_fee, saldo, moeda_orcamento,
                       ref, source, tuple(executions),
                       requested is not None and (affordable < requested if asks is None
                                                   else affordable < min(requested, available)),
                       asks is not None and requested is not None and available < requested,
                       tuple(notes))


def resultado_put(posicao, *, cenario=None, instante=None, vencimento=None,
                  strike_usd=None, preco_liquidacao_usd=None,
                  liquidacao_observada=False, taxa_saida_btc_por_contrato=None):
    """Valor teórico vivo ou payoff no vencimento; nunca presume execução futura.

    Para liquidação, informar o preço TWAP oficial observado ou cenário e seu
    tipo; após o vencimento representa o resultado no vencimento, não uma venda.
    A taxa é informada por contrato, incluindo eventuais descontos/limites e
    compensação com futuros; None mantém o resultado líquido desconhecido.
    P&L USD é soma dos fluxos convertidos na referência de cada instante.
    """
    if not isinstance(posicao, Posicao) or type(liquidacao_observada) is not bool:
        raise ValueError("posição ou identificação de liquidação inválida")
    with localcontext() as ctx:
        ctx.prec = 80
        if cenario is not None:
            if not isinstance(cenario, CenarioPut) or any(x is not None for x in (instante, vencimento, strike_usd, preco_liquidacao_usd)) or liquidacao_observada:
                raise ValueError("cenário de saída incompatível com entradas de liquidação")
            if cenario.instante_cenario >= cenario.vencimento:
                raise ValueError("no vencimento use liquidação explícita")
            if (cenario.vencimento != posicao.vencimento or
                    cenario.instante_inicial != posicao.instante_entrada or
                    Decimal(str(cenario.strike_usd)) != posicao.strike_usd or
                    Decimal(str(cenario.indice_inicial_usd)) != posicao.referencia_entrada_usd):
                raise ValueError("cenário não corresponde à posição e referência inicial")
            ref = _d(cenario.indice_cenario_usd, "índice de saída", positive=True)
            # O motor pode produzir prêmios positivos menores que 10⁻¹⁸ BTC.
            # A exceção é restrita ao resultado interno, não às entradas manuais.
            unit = _d(cenario.valor.btc, "valor teórico", allow_small=True)
            tipo = "valor teórico de opção viva; venda não garantida"
            notes = ["Taxa e preço futuros não representam execução garantida."]
        else:
            now = _utc(instante, "instante")
            expiry = _utc(vencimento, "vencimento")
            if now < expiry:
                raise ValueError("liquidação somente no ou após o vencimento")
            ref = _d(preco_liquidacao_usd, "preco_liquidacao_usd", positive=True)
            strike = _d(strike_usd, "strike_usd", positive=True)
            if strike != posicao.strike_usd or expiry != posicao.vencimento:
                raise ValueError("liquidação não corresponde ao contrato da posição")
            unit = max(strike - ref, Decimal(0)) / ref
            tipo = "liquidação oficial informada" if liquidacao_observada else "payoff hipotético no vencimento"
            notes = ["Resultado financeiro no vencimento; não é venda após vencimento.",
                     "A origem oficial do preço de liquidação deve ser verificada pelo chamador."]
        fee_unit = None if taxa_saida_btc_por_contrato is None else _d(taxa_saida_btc_por_contrato, "taxa_saida")
        amount = posicao.quantidade
        gross = unit * amount
        exit_fee = None if fee_unit is None else fee_unit * amount
        cost_usd = posicao.custo_premio_btc * posicao.referencia_entrada_usd
        gross_usd = gross * ref
        pnl_btc = gross - posicao.custo_premio_btc
        pnl_usd = gross_usd - cost_usd
        net_btc = net_usd = None
        net_return_btc = net_return_usd = None
        if posicao.taxa_entrada_btc is not None and exit_fee is not None:
            net_btc = pnl_btc - posicao.taxa_entrada_btc - exit_fee
            net_usd = pnl_usd - posicao.taxa_entrada_btc * posicao.referencia_entrada_usd - exit_fee * ref
            investimento = cost_usd + posicao.taxa_entrada_btc * posicao.referencia_entrada_usd
            if investimento:
                net_return_usd = net_usd / investimento
            investimento_btc = posicao.custo_premio_btc + posicao.taxa_entrada_btc
            if investimento_btc:
                net_return_btc = net_btc / investimento_btc
        else:
            notes.append("Resultado líquido desconhecido: taxa de entrada ou saída não informada.")
        notes.append("P&L em USD soma fluxos convertidos em cada instante; P&L em BTC usa moeda de liquidação.")
        notes.append("Impostos, câmbio, spread futuro e outros custos não informados não são modelados.")
        return ResultadoPosicao(tipo, gross, gross_usd, posicao.custo_premio_btc,
                                cost_usd, posicao.taxa_entrada_btc, exit_fee,
                                pnl_btc, pnl_usd, net_btc, net_usd,
                                pnl_btc / posicao.custo_premio_btc if posicao.custo_premio_btc else None,
                                pnl_usd / cost_usd if cost_usd else None,
                                net_return_btc, net_return_usd, ref,
                                posicao.observacoes + tuple(notes))
