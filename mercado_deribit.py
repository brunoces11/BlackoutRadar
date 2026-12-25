"""Consultas públicas explícitas, somente leitura, sem alterar os CSVs."""
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode
from urllib.request import urlopen

from instrumentos_deribit import Cadastro, Instrumento, _utc


class ErroMercado(ValueError):
    """Dados inválidos, desatualizados ou falha de consulta."""


def chamada_publica(metodo, parametros):
    if metodo not in {"get_instruments", "get_book_summary_by_currency", "get_instrument", "ticker", "get_order_book"}:
        raise ErroMercado("Método não permitido")
    url = "https://www.deribit.com/api/v2/public/" + metodo + "?" + urlencode(parametros)
    try:
        with urlopen(url, timeout=10) as resposta:
            dados = json.load(resposta, parse_float=Decimal)
    except (OSError, ValueError) as exc:
        raise ErroMercado(f"Falha na API {metodo}: {exc}") from exc
    if not isinstance(dados, dict) or dados.get("error") is not None or "result" not in dados:
        raise ErroMercado(f"Erro ou resposta incompleta da API {metodo}: {dados.get('error') if isinstance(dados, dict) else 'formato inválido'}")
    return dados["result"]


def _numero(valor, campo, *, positivo=False):
    if valor is None:
        return None
    if isinstance(valor, bool) or not isinstance(valor, (int, float, Decimal)):
        raise ErroMercado(f"{campo}: número inválido")
    try:
        numero = Decimal(str(valor))
    except InvalidOperation as exc:
        raise ErroMercado(f"{campo}: número inválido") from exc
    if not numero.is_finite() or numero < 0 or (positivo and numero == 0):
        raise ErroMercado(f"{campo}: valor fora do domínio")
    return numero


def _tempo(valor, campo):
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise ErroMercado(f"{campo}: timestamp inválido")
    try:
        return datetime.fromtimestamp(valor / 1000, timezone.utc)
    except (ValueError, OverflowError, OSError) as exc:
        raise ErroMercado(f"{campo}: timestamp inválido") from exc


def _nome(nome):
    if not isinstance(nome, str) or not re.fullmatch(r"BTC-\d{1,2}[A-Z]{3}\d{2}-\d+(?:\.\d+)?-P", nome):
        raise ErroMercado("Nome deve identificar uma PUT inversa BTC")
    return nome


def _instrumento(item, agora):
    if not isinstance(item, dict):
        raise ErroMercado("Instrumento inválido")
    nome = _nome(item.get("instrument_name"))
    if item.get("kind") != "option" or item.get("option_type") != "put" or type(item.get("is_active")) is not bool:
        raise ErroMercado(f"{nome}: tipo ou estado inválido")
    strike = _numero(item.get("strike"), "strike", positivo=True)
    vencimento = _tempo(item.get("expiration_timestamp"), "expiration_timestamp")
    partes = nome.split("-")
    try:
        meses = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
        token = partes[1]
        data_nome = datetime(2000 + int(token[-2:]), meses.index(token[-5:-2]) + 1, int(token[:-5]), tzinfo=timezone.utc).date()
    except (ValueError, IndexError) as exc:
        raise ErroMercado(f"{nome}: data inválida") from exc
    if strike is None or strike != Decimal(partes[2]) or data_nome != vencimento.date():
        raise ErroMercado(f"{nome}: strike ou vencimento inconsistente")
    return Instrumento(nome, vencimento, strike, item["is_active"], (vencimento - agora).total_seconds() / 86400)


def atualizar_cadastro(*, consultar=chamada_publica, agora=None):
    """Atualiza somente em memória; PUT inválida invalida todo o lote."""
    agora = _utc(agora or datetime.now(timezone.utc), "agora")
    dados = consultar("get_instruments", {"currency": "BTC", "kind": "option", "expired": "false"})
    if not isinstance(dados, list) or not dados:
        raise ErroMercado("Cadastro remoto vazio ou inválido")
    puts, nomes = [], set()
    for item in dados:
        if not isinstance(item, dict) or item.get("kind") != "option" or item.get("option_type") not in ("put", "call"):
            raise ErroMercado("Cadastro remoto contém instrumento inválido")
        nome = item.get("instrument_name")
        if not isinstance(nome, str) or not nome or nome in nomes:
            raise ErroMercado("Cadastro remoto contém nome ausente ou duplicado")
        nomes.add(nome)
        if item["option_type"] == "put":
            puts.append(_instrumento(item, agora))
    if not puts:
        raise ErroMercado("Cadastro remoto não contém PUTs")
    elegiveis = tuple(i for i in puts if i.ativo_registrado and i.dias_restantes > 0)
    return Cadastro("atual", tuple(puts), elegiveis, completo_verificado=True, coletado_em=agora)


def selecionar_cadastro(cadastro, nome, *, consultar=chamada_publica, agora=None, validade=timedelta(hours=24)):
    """Prioriza cadastro comprovadamente atual; atualiza se indeterminado/ausente."""
    _nome(nome)
    if not isinstance(cadastro, Cadastro):
        raise ValueError("cadastro inválido")
    agora = _utc(agora or datetime.now(timezone.utc), "agora")
    if not isinstance(validade, timedelta) or validade <= timedelta(0):
        raise ValueError("validade inválida")
    recente = (cadastro.coletado_em is not None and
               timedelta(0) <= agora - _utc(cadastro.coletado_em, "coletado_em") <= validade)
    item = next((i for i in cadastro.instrumentos if i.nome == nome), None)
    if recente and item is not None and item.vencimento_utc > agora and cadastro.consultar(nome) in ("ativo", "inativo"):
        return cadastro
    return atualizar_cadastro(consultar=consultar, agora=agora)


def obter_metadados(nome, *, consultar=chamada_publica, relogio=None):
    """Metadados de um instrumento, identificados e sem inferir valores ausentes."""
    _nome(nome)
    relogio = relogio or (lambda: datetime.now(timezone.utc))
    item = consultar("get_instrument", {"instrument_name": nome})
    coletado = _utc(relogio(), "coletado_em")
    if not isinstance(item, dict) or item.get("instrument_name") != nome:
        raise ErroMercado("Metadados: instrumento inesperado")
    instrumento = _instrumento(item, coletado)
    if (item.get("base_currency") != "BTC" or item.get("settlement_currency") != "BTC"
            or item.get("quote_currency") != "BTC" or item.get("counter_currency") != "USD"):
        raise ErroMercado("Moedas do contrato não identificam opção inversa BTC/USD")
    valores = {campo: _numero(item.get(campo), campo, positivo=True) for campo in
               ("contract_size", "min_trade_amount", "tick_size")}
    estado = item.get("state")
    if estado is not None and (not isinstance(estado, str) or not estado):
        raise ErroMercado("state inválido")
    valores["state"] = estado  # is_active não significa livro negociável
    for campo in ("maker_commission", "taker_commission"):
        # A comissão maker pode ser negativa: não inventar nem validar como taxa positiva.
        valor = item.get(campo)
        if valor is None:
            valores[campo] = None
        elif isinstance(valor, bool) or not isinstance(valor, (int, float, Decimal)) or not Decimal(str(valor)).is_finite():
            raise ErroMercado(f"{campo}: taxa inválida")
        else:
            valores[campo] = Decimal(str(valor))
    return instrumento, coletado, valores


@dataclass(frozen=True)
class Observacao:
    fonte: str
    instrumento: str
    instante_origem: datetime
    coletado_em: datetime
    valores: dict
    observacoes: tuple[str, ...] = ()


def _observacao(item, nome, fonte, coletado, validade):
    if not isinstance(item, dict) or item.get("instrument_name") != nome:
        raise ErroMercado(f"{fonte}: instrumento inesperado")
    timestamp = _tempo(item.get("creation_timestamp" if fonte == "resumo" else "timestamp"), "timestamp")
    if timestamp > coletado or coletado - timestamp > validade:
        raise ErroMercado(f"{fonte}: timestamp futuro ou obsoleto")
    pares = {"bid_btc": "bid_price" if fonte == "resumo" else "best_bid_price", "ask_btc": "ask_price" if fonte == "resumo" else "best_ask_price", "mark_btc": "mark_price", "iv_percentual": "mark_iv", "indice_usd": "index_price", "underlying_usd": "underlying_price", "volume_btc_24h": "volume", "oi_btc": "open_interest"}
    stats = item.get("stats") if fonte in ("ticker", "livro") else item
    if stats is None:
        stats = {}
    if not isinstance(stats, dict):
        raise ErroMercado("stats inválido")
    valores = {}
    for destino, origem in pares.items():
        obj = stats if destino == "volume_btc_24h" else item
        valores[destino] = _numero(obj.get(origem), origem, positivo=destino in ("indice_usd", "underlying_usd"))
    if fonte in ("ticker", "livro"):
        for lado in ("bid", "ask"):
            valores[f"{lado}_quantidade_btc"] = _numero(item.get(f"best_{lado}_amount"), f"best_{lado}_amount")
    if fonte in ("ticker", "livro"):
        for lado in ("bid_btc", "ask_btc"):
            if valores[lado] == 0:
                valores[lado] = None
    if valores["bid_btc"] is not None and valores["ask_btc"] is not None and valores["bid_btc"] > valores["ask_btc"]:
        raise ErroMercado(f"{fonte}: bid acima de ask")
    underlying = item.get("underlying_index")
    if underlying is not None and (not isinstance(underlying, str) or not underlying):
        raise ErroMercado("underlying_index inválido")
    valores["underlying_index"] = underlying
    estado = item.get("state")
    if estado is not None and (not isinstance(estado, str) or not estado):
        raise ErroMercado("state inválido")
    valores["state"] = estado
    return Observacao(fonte, nome, timestamp, coletado, valores, ("OI reportado com atraso de 8 horas", "volume pode incluir negócios reportados com atraso"))


def coletar_resumo_agregado(*, consultar=chamada_publica, relogio=None):
    """Obtém uma única cadeia para reutilização, sem inventar simultaneidade."""
    relogio = relogio or (lambda: datetime.now(timezone.utc))
    resumo = consultar("get_book_summary_by_currency", {"currency": "BTC", "kind": "option"})
    coletado = _utc(relogio(), "coletado_em")
    if not isinstance(resumo, list):
        raise ErroMercado("Resumo inválido")
    return resumo, coletado


def selecionar_resumo(nome, lote, *, validade=timedelta(minutes=5)):
    """Valida a observação individual e preserva horários de origem e coleta."""
    _nome(nome)
    if not isinstance(validade, timedelta) or validade <= timedelta(0):
        raise ValueError("validade inválida")
    resumo, coletado = lote
    encontrados = [x for x in resumo if isinstance(x, dict) and x.get("instrument_name") == nome]
    if len(encontrados) != 1:
        raise ErroMercado("Instrumento ausente ou duplicado no resumo")
    return _observacao(encontrados[0], nome, "resumo", coletado, validade)


def coletar_cotacao(nome, *, consultar=chamada_publica, relogio=None, validade=timedelta(minutes=5), ticker=False):
    """Consulta agregada e ticker opcional; não é chamada por cenários."""
    _nome(nome)
    if not isinstance(validade, timedelta) or validade <= timedelta(0) or type(ticker) is not bool:
        raise ValueError("validade ou opção ticker inválida")
    relogio = relogio or (lambda: datetime.now(timezone.utc))
    lote = coletar_resumo_agregado(consultar=consultar, relogio=relogio)
    observacoes = [selecionar_resumo(nome, lote, validade=validade)]
    if ticker:
        dado = consultar("ticker", {"instrument_name": nome})
        observacoes.append(_observacao(dado, nome, "ticker", _utc(relogio(), "coletado_em"), validade))
    return tuple(observacoes)


def coletar_livro(nome, *, consultar=chamada_publica, relogio=None, validade=timedelta(minutes=5), profundidade=10):
    """Livro individual opcional; a API compartilha limite com ticker (1/s, burst 5)."""
    _nome(nome)
    if type(profundidade) is not int or profundidade not in (1, 5, 10, 20, 50, 100, 1000, 10000):
        raise ValueError("Profundidade inválida")
    if not isinstance(validade, timedelta) or validade <= timedelta(0):
        raise ValueError("validade inválida")
    relogio = relogio or (lambda: datetime.now(timezone.utc))
    item = consultar("get_order_book", {"instrument_name": nome, "depth": profundidade})
    coletado = _utc(relogio(), "coletado_em")
    observacao = _observacao(item, nome, "livro", coletado, validade)
    valores = dict(observacao.valores)
    for lado in ("bids", "asks"):
        niveis = item.get(lado)
        if not isinstance(niveis, list):
            raise ErroMercado(f"Livro: {lado} ausente ou inválido")
        convertidos = []
        for nivel in niveis:
            if not isinstance(nivel, list) or len(nivel) != 2:
                raise ErroMercado(f"Livro: nível de {lado} inválido")
            preco = _numero(nivel[0], "preço", positivo=True)
            quantidade = _numero(nivel[1], "quantidade", positivo=True)
            if preco is None or quantidade is None:
                raise ErroMercado(f"Livro: nível de {lado} incompleto")
            convertidos.append((preco, quantidade))
        precos = [x[0] for x in convertidos]
        if precos != sorted(precos, reverse=lado == "bids") or len(set(precos)) != len(precos):
            raise ErroMercado(f"Livro: ordem ou preços de {lado} inválidos")
        valores[lado] = tuple(convertidos)
        melhor = valores["bid_btc" if lado == "bids" else "ask_btc"]
        if melhor is not None and (not convertidos or melhor != convertidos[0][0]):
            raise ErroMercado(f"Livro: melhor preço de {lado} inconsistente")
    if valores["bids"] and valores["asks"] and valores["bids"][0][0] > valores["asks"][0][0]:
        raise ErroMercado("Livro cruzado")
    return Observacao(observacao.fonte, nome, observacao.instante_origem, coletado, valores, observacao.observacoes)
