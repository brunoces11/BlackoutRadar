"""Persistência explícita de observações Deribit; não coleta nem cria histórico passado.

Chave: fonte, instrumento, instante de origem e instante da coleta em UTC.
Uma mesma cotação coletada novamente em outro instante é outra observação.
Não há controle de concorrência entre escritores: executar uma gravação por vez.
"""
import csv
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from instrumentos_deribit import _utc
from mercado_deribit import Observacao, _nome
from volume_deribit import atomic_csv

CAMPOS = ("versao", "provedor", "fonte", "instrumento", "instante_origem_utc",
          "coletado_em_utc", "moeda_premio", "moeda_referencia", "valores_json", "observacoes_json")
_NUMERICOS = {"bid_btc", "ask_btc", "mark_btc", "iv_percentual", "indice_usd",
              "underlying_usd", "volume_btc_24h", "oi_btc", "bid_quantidade_btc", "ask_quantidade_btc"}
_TEXTOS = {"underlying_index", "state"}
_BASE = _NUMERICOS - {"bid_quantidade_btc", "ask_quantidade_btc"} | _TEXTOS
_PADRAO_NUMERO = re.compile(r"(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?\Z")


def _decimal(valor, campo, *, arquivo=False, positivo=False):
    if valor is None:
        return None
    if arquivo:
        if not isinstance(valor, str) or not _PADRAO_NUMERO.fullmatch(valor):
            raise ValueError(f"{campo}: representação numérica inválida")
    elif isinstance(valor, bool) or not isinstance(valor, (int, float, Decimal)):
        raise ValueError(f"{campo}: número inválido")
    try:
        valor = Decimal(str(valor))
    except InvalidOperation as exc:
        raise ValueError(f"{campo}: número inválido") from exc
    if not valor.is_finite() or valor < 0 or (positivo and valor == 0):
        raise ValueError(f"{campo}: valor fora do domínio")
    return valor


def _canonico(numero):
    if not numero:
        return "0"
    sinal, digitos, expoente = numero.as_tuple()
    while digitos[-1] == 0:
        digitos = digitos[:-1]
        expoente += 1
    return str(Decimal((sinal, digitos, expoente)))


def _valores(valores, fonte, *, arquivo=False):
    if not isinstance(valores, dict):
        raise ValueError("Valores inválidos")
    campos = set(_BASE)
    if fonte in ("ticker", "livro"):
        campos |= {"bid_quantidade_btc", "ask_quantidade_btc"}
    if fonte == "livro":
        campos |= {"bids", "asks"}
    if set(valores) != campos:
        raise ValueError("Campos de valores ausentes ou desconhecidos")
    resultado = {}
    for campo in campos & _NUMERICOS:
        numero = _decimal(valores[campo], campo, arquivo=arquivo, positivo=campo in {"indice_usd", "underlying_usd"})
        resultado[campo] = None if numero is None else _canonico(numero)
    for campo in _TEXTOS:
        valor = valores[campo]
        if valor is not None and (not isinstance(valor, str) or not valor.strip()):
            raise ValueError(f"{campo}: texto inválido")
        resultado[campo] = valor
    if resultado["bid_btc"] is not None and resultado["ask_btc"] is not None and Decimal(resultado["bid_btc"]) > Decimal(resultado["ask_btc"]):
        raise ValueError("Bid acima de ask")
    if fonte == "livro":
        for lado in ("bids", "asks"):
            niveis = valores[lado]
            if not isinstance(niveis, (list, tuple)):
                raise ValueError(f"{lado}: níveis inválidos")
            saida = []
            for nivel in niveis:
                if not isinstance(nivel, (list, tuple)) or len(nivel) != 2:
                    raise ValueError(f"{lado}: nível inválido")
                pares = [_decimal(v, lado, arquivo=arquivo, positivo=True) for v in nivel]
                if any(v is None for v in pares):
                    raise ValueError(f"{lado}: nível incompleto")
                saida.append([_canonico(v) for v in pares])
            precos = [Decimal(n[0]) for n in saida]
            if precos != sorted(precos, reverse=lado == "bids") or len(set(precos)) != len(precos):
                raise ValueError(f"{lado}: ordem inválida")
            melhor = resultado["bid_btc" if lado == "bids" else "ask_btc"]
            if melhor is not None and (not saida or Decimal(melhor) != precos[0]):
                raise ValueError(f"{lado}: melhor preço inconsistente")
            resultado[lado] = saida
        if resultado["bids"] and resultado["asks"] and Decimal(resultado["bids"][0][0]) > Decimal(resultado["asks"][0][0]):
            raise ValueError("Livro cruzado")
    return resultado


def _linha(observacao, *, arquivo=False):
    if not isinstance(observacao, Observacao) or observacao.fonte not in ("resumo", "ticker", "livro"):
        raise ValueError("Observação ou fonte inválida")
    _nome(observacao.instrumento)
    origem = _utc(observacao.instante_origem, "instante_origem")
    coleta = _utc(observacao.coletado_em, "coletado_em")
    if origem > coleta:
        raise ValueError("Origem posterior à coleta")
    if not isinstance(observacao.observacoes, (list, tuple)) or any(not isinstance(x, str) or not x.strip() for x in observacao.observacoes):
        raise ValueError("Observações inválidas")
    valores = _valores(observacao.valores, observacao.fonte, arquivo=arquivo)
    return {"versao": "1", "provedor": "Deribit", "fonte": observacao.fonte,
            "instrumento": observacao.instrumento, "instante_origem_utc": origem.isoformat(timespec="microseconds"),
            "coletado_em_utc": coleta.isoformat(timespec="microseconds"), "moeda_premio": "BTC", "moeda_referencia": "USD",
            "valores_json": json.dumps(valores, sort_keys=True, separators=(",", ":"), ensure_ascii=False),
            "observacoes_json": json.dumps(list(observacao.observacoes), separators=(",", ":"), ensure_ascii=False)}


def _ler(caminho):
    if not caminho.exists():
        return []
    with caminho.open(encoding="utf-8-sig", newline="") as stream:
        leitor = csv.DictReader(stream, strict=True)
        if leitor.fieldnames != list(CAMPOS):
            raise ValueError("Schema de snapshots inválido")
        linhas = []
        for linha in leitor:
            if None in linha or any(v is None for v in linha.values()):
                raise ValueError("Linha incompleta ou com campos excedentes")
            if (linha["versao"], linha["provedor"], linha["moeda_premio"], linha["moeda_referencia"]) != ("1", "Deribit", "BTC", "USD"):
                raise ValueError("Versão, provedor ou moedas desconhecidos")
            try:
                origem = datetime.fromisoformat(linha["instante_origem_utc"])
                coleta = datetime.fromisoformat(linha["coletado_em_utc"])
                valores = json.loads(linha["valores_json"], object_pairs_hook=_sem_duplicados)
                observacoes = json.loads(linha["observacoes_json"])
                obs = Observacao(linha["fonte"], linha["instrumento"], origem, coleta, valores, observacoes)
                linhas.append(_linha(obs, arquivo=True))
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Snapshot existente inválido: {exc}") from exc
        return linhas


def _sem_duplicados(pares):
    obj = {}
    for chave, valor in pares:
        if chave in obj:
            raise ValueError("Campo JSON duplicado")
        obj[chave] = valor
    return obj


def salvar_snapshots(observacoes, caminho="opcoes_btc_snapshots.csv"):
    """Mescla um lote completo e publica atomicamente; chamada é uma ação explícita."""
    caminho = Path(caminho)
    novas = [_linha(obs) for obs in observacoes]
    if not novas:
        raise ValueError("Lote vazio")
    registros = {}
    for linha in _ler(caminho) + novas:
        chave = tuple(linha[campo] for campo in ("fonte", "instrumento", "instante_origem_utc", "coletado_em_utc"))
        if chave in registros and registros[chave] != linha:
            raise ValueError("Conflito de snapshot para a mesma chave")
        registros[chave] = linha
    atomic_csv(caminho, CAMPOS, [registros[chave] for chave in sorted(registros)])
    return len(registros)
