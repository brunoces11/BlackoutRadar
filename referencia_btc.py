"""Referência empírica diária do BTC-PERPETUAL, sem direção prevista.

Cada observação é conhecida somente no fim da sessão. Os quantis são
interpolados linearmente sobre retornos logarítmicos e centrados pela mediana
calculada na mesma amostra; não representam probabilidades implícitas.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import csv
import math
from pathlib import Path

from volume_deribit import DAY_MS, SESSION_MS, DERIBIT_SOURCE, iso


@dataclass(frozen=True)
class ReferenciaDiaria:
    origem: str
    inicio_treino_utc: datetime
    corte_utc: datetime
    referencia_utc: datetime
    preco_referencia_usd: float
    horizonte_dias: int
    resolucao: str
    tamanho_amostra: int
    primeiro_retorno_inicio_utc: datetime
    ultimo_retorno_fim_utc: datetime
    mediana_log: float
    quantis: tuple
    avisos: tuple


def _utc(value, nome):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{nome} deve ter fuso horário explícito")
    return value.astimezone(timezone.utc)


def _quantil(ordered, p):
    position = (len(ordered) - 1) * p
    lo = math.floor(position)
    hi = math.ceil(position)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo)


def calcular_referencia(path, inicio_treino_utc, corte_utc, horizonte_dias,
                         probabilidades=(0.05, 0.5, 0.95), minimo_amostra=30):
    """Treina em retornos cujo início e fim estejam em [início, corte].

    O fechamento de referência é o último disponível até o corte. O horizonte
    é inteiro em sessões de 24 horas; nenhuma precisão intradiária é oferecida.
    A origem implícita é permitida apenas para o arquivo Deribit puro canônico.
    """
    start = _utc(inicio_treino_utc, "Início de treino")
    cutoff = _utc(corte_utc, "Corte")
    if start >= cutoff:
        raise ValueError("Início de treino deve anteceder o corte")
    if isinstance(horizonte_dias, bool) or not isinstance(horizonte_dias, int) or horizonte_dias < 1:
        raise ValueError("Horizonte deve ser um número inteiro positivo de dias")
    if isinstance(minimo_amostra, bool) or not isinstance(minimo_amostra, int) or minimo_amostra < 2:
        raise ValueError("Amostra mínima deve ser um inteiro de pelo menos 2")
    try:
        ps = tuple(float(p) for p in probabilidades)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Quantis inválidos") from exc
    if not ps or any(not math.isfinite(p) or not 0 < p < 1 for p in ps) or tuple(sorted(set(ps))) != ps:
        raise ValueError("Quantis devem ser distintos, crescentes e estritamente entre 0 e 1")

    path = Path(path)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames
        required = {"timestamp_ms", "candle_start_utc", "candle_end_utc", "candle_closed", "close"}
        if not fields or len(fields) != len(set(fields)) or not required.issubset(fields):
            raise ValueError("Cabeçalho da série diária incompatível")
        if "source" not in fields and path.name != "btc_ohlc_deribit_puro.csv":
            raise ValueError("Origem não declarada em arquivo que não é a série Deribit pura")
        rows = list(reader)
    if not rows:
        raise ValueError("Série diária vazia")

    # Não examinar preços de candles futuros: somente períodos conhecidos no corte.
    candles = []
    cutoff_ms = cutoff.timestamp() * 1000
    for row in rows:
        try:
            ts = int(row["timestamp_ms"])
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError("Timestamp inválido") from exc
        if ts + DAY_MS > cutoff_ms:
            continue
        if ts % DAY_MS != SESSION_MS or row["candle_start_utc"] != iso(ts) or row["candle_end_utc"] != iso(ts + DAY_MS):
            raise ValueError("Intervalo diário inválido")
        if row.get("source", DERIBIT_SOURCE) != DERIBIT_SOURCE:
            raise ValueError("Origem incompatível com Deribit BTC-PERPETUAL")
        if row["candle_closed"] not in ("true", "false"):
            raise ValueError("Indicador de fechamento inválido")
        if row["candle_closed"] == "false":
            # Mesmo que o relógio tenha avançado, um candle marcado aberto não é treino.
            continue
        try:
            price = float(row["close"])
        except (ValueError, TypeError) as exc:
            raise ValueError("Preço de fechamento inválido") from exc
        if not math.isfinite(price) or price <= 0:
            raise ValueError("Preço de fechamento inválido")
        end = datetime.fromtimestamp((ts + DAY_MS) / 1000, timezone.utc)
        if end >= start:
            if candles and ts != candles[-1][0] + DAY_MS:
                raise ValueError("Lacuna, duplicata ou ordem inválida na janela de treino")
            candles.append((ts, end, price))
    if len(candles) <= horizonte_dias:
        raise ValueError("Histórico insuficiente para o horizonte solicitado")
    returns = [math.log(candles[i + horizonte_dias][2]) - math.log(candles[i][2])
               for i in range(len(candles) - horizonte_dias)]
    if len(returns) < minimo_amostra:
        raise ValueError(f"Amostra insuficiente: {len(returns)} retornos; mínimo {minimo_amostra}")
    ordered = sorted(returns)
    median = _quantil(ordered, 0.5)
    reference = candles[-1]
    try:
        bands = tuple((p, reference[2] * math.exp(_quantil(ordered, p) - median)) for p in ps)
    except OverflowError as exc:
        raise ValueError("Faixa fora dos limites numéricos") from exc
    if any(not math.isfinite(price) or price <= 0 for _, price in bands):
        raise ValueError("Faixa fora dos limites numéricos")
    warnings = ["Resolução diária de 24 horas; não fornece precisão intradiária.",
                "Faixas históricas não são probabilidades implícitas nem garantia de resultados futuros.",
                "O horizonte futuro não é observado; movimentos fora da experiência histórica são possíveis."]
    if cutoff_ms - (reference[0] + DAY_MS) >= DAY_MS:
        warnings.append("Referência defasada: há pelo menos uma sessão completa sem fechamento disponível.")
    if min(ps[0], 1 - ps[-1]) * (len(returns) - 1) < 1:
        warnings.append("Quantil extremo com suporte histórico escasso.")
    return ReferenciaDiaria(
        DERIBIT_SOURCE, start, cutoff, reference[1], reference[2], horizonte_dias,
        "diária (24 horas; fechamento às 08:00 UTC)", len(returns), candles[0][1],
        candles[-1][1], median, bands, tuple(warnings),
    )
