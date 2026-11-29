"""Gera um catálogo experimental de eventos BTC sem alterar os CSVs de origem.

As regras operacionais estão em criterios_analise.txt. O catálogo é retrospectivo:
o instante de detecção de cada consolidação é guardado separadamente do início.
"""

from __future__ import annotations

import argparse
import csv
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import statistics


VERSION = "1.0"
SOURCE_FILE = "btc_ohlc_10_anos.csv"
OUTPUT_FILES = ("consolidacoes.csv", "rompimentos.csv", "impulsos.csv", "manifesto.json")

CONSOLIDATION_FIELDS = (
    "id", "versao_criterios", "fonte", "indice_inicio", "indice_fim",
    "inicio_utc", "deteccao_utc", "fim_utc", "estado", "janela_inicial_dias",
    "duracao_dias", "atr20_inicio", "limite_superior", "limite_inferior",
    "amplitude_inicial_pct", "amplitude_total_pct", "eficiencia_inicial",
    "inclinacao_inicial_normalizada", "rompimento_id", "impulso_anterior_id",
    "intervalo_apos_impulso_dias",
)
BREAKOUT_FIELDS = (
    "id", "versao_criterios", "consolidacao_id", "fonte", "indice_candle",
    "inicio_utc", "fim_utc", "direcao", "preco_fechamento", "limite_rompido",
    "margem_atr", "retorno_ao_intervalo_3d", "retorno_direcional_5d_pct",
)
IMPULSE_FIELDS = (
    "id", "versao_criterios", "fonte", "indice_base", "indice_inicio",
    "indice_fim", "inicio_utc", "fim_utc", "direcao", "preco_inicial",
    "preco_final", "amplitude_pct", "duracao_dias", "z_volatilidade",
    "eficiencia_direcional", "metodo_selecao",
)


def load_candles(path: Path) -> tuple[list[dict], str]:
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {
            "datetime", "open", "high", "low", "close", "volume", "source",
            "timestamp_ms", "candle_start_utc", "candle_end_utc", "candle_closed",
        }
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"Colunas obrigatórias ausentes: {sorted(required - set(reader.fieldnames or []))}")
        candles = []
        previous_timestamp = None
        previous_source = None
        for line, row in enumerate(reader, start=2):
            try:
                candle = {
                    "date": row["datetime"], "source": row["source"],
                    "timestamp": int(row["timestamp_ms"]),
                    "start": row["candle_start_utc"], "end": row["candle_end_utc"],
                    "closed": row["candle_closed"].strip().lower() == "true",
                    **{name: float(row[name]) for name in ("open", "high", "low", "close", "volume")},
                }
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Linha {line}: valor inválido") from exc
            if row["candle_closed"].strip().lower() not in ("true", "false"):
                raise ValueError(f"Linha {line}: candle_closed inválido")
            if any(not math.isfinite(candle[name]) for name in ("open", "high", "low", "close", "volume")):
                raise ValueError(f"Linha {line}: valor não finito")
            if min(candle[name] for name in ("open", "high", "low", "close")) <= 0 or candle["volume"] < 0:
                raise ValueError(f"Linha {line}: preço ou volume inválido")
            if candle["high"] < max(candle["open"], candle["close"], candle["low"]) or candle["low"] > min(candle["open"], candle["close"]):
                raise ValueError(f"Linha {line}: OHLC inconsistente")
            try:
                start = datetime.fromisoformat(candle["start"].replace("Z", "+00:00"))
                end = datetime.fromisoformat(candle["end"].replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError(f"Linha {line}: horário UTC inválido") from exc
            if start.tzinfo is None or end.tzinfo is None or start.utcoffset() != timedelta(0) or end.utcoffset() != timedelta(0):
                raise ValueError(f"Linha {line}: horário fora de UTC")
            if int(start.timestamp() * 1000) != candle["timestamp"] or end - start != timedelta(days=1):
                raise ValueError(f"Linha {line}: timestamp ou duração do candle inconsistente")
            if previous_timestamp is not None:
                if candle["timestamp"] <= previous_timestamp:
                    raise ValueError(f"Linha {line}: timestamp duplicado ou fora de ordem")
                if candle["source"] == previous_source and candle["timestamp"] - previous_timestamp != 86_400_000:
                    raise ValueError(f"Linha {line}: lacuna na fonte {candle['source']}")
            candles.append(candle)
            previous_timestamp, previous_source = candle["timestamp"], candle["source"]
    if not candles:
        raise ValueError("CSV vazio")
    # Candles abertos devem ocupar apenas o fim do arquivo.
    first_open = next((i for i, candle in enumerate(candles) if not candle["closed"]), len(candles))
    if any(candle["closed"] for candle in candles[first_open:]):
        raise ValueError("Candle aberto no meio da série")
    closed = candles[:first_open]
    if len(closed) < 30:
        raise ValueError("Histórico fechado insuficiente")
    return closed, digest


def prior_atr(candles: list[dict]) -> list[float | None]:
    result: list[float | None] = []
    previous_close = None
    previous_source = None
    ranges: list[float] = []
    for candle in candles:
        if candle["source"] != previous_source:
            ranges = []
            previous_close = None
        result.append(sum(ranges[-20:]) / 20 if len(ranges) >= 20 else None)
        tr = candle["high"] - candle["low"]
        if previous_close is not None:
            tr = max(tr, abs(candle["high"] - previous_close), abs(candle["low"] - previous_close))
        ranges.append(tr)
        previous_close, previous_source = candle["close"], candle["source"]
    return result


def directional_efficiency(prices: list[float]) -> float:
    travel = sum(abs(right - left) for left, right in zip(prices, prices[1:]))
    return abs(prices[-1] - prices[0]) / travel if travel else 0.0


def initial_slope(prices: list[float], width: float) -> float:
    n = len(prices)
    mean_x = (n - 1) / 2
    mean_y = sum(prices) / n
    slope = sum((i - mean_x) * (price - mean_y) for i, price in enumerate(prices)) / sum((i - mean_x) ** 2 for i in range(n))
    return slope * (n - 1) / width if width else 0.0


def source_code(source: str) -> str:
    if source.startswith("Bitfinex"):
        return "BFX"
    if source.startswith("Deribit"):
        return "DER"
    return hashlib.sha1(source.encode("utf-8")).hexdigest()[:6].upper()


def detect_consolidations(candles: list[dict], atr: list[float | None]) -> tuple[list[dict], list[dict]]:
    consolidations = []
    breakouts = []
    index = 30
    last_occupied = -1
    count = len(candles)
    while index < count:
        candidate = None
        for window, limit in ((5, 1.0), (7, 1.35)):
            start = index - window + 1
            if start < 25 or start <= last_occupied or atr[start] is None:
                continue
            if candles[start]["source"] != candles[index]["source"]:
                continue
            segment = candles[start:index + 1]
            upper = max(c["high"] for c in segment)
            lower = min(c["low"] for c in segment)
            efficiency = directional_efficiency([c["close"] for c in segment])
            if upper - lower <= limit * atr[start] and efficiency <= 0.70:
                candidate = (start, window, upper, lower, efficiency)
                break
        if candidate is None:
            index += 1
            continue

        start, window, upper, lower, efficiency = candidate
        margin = 0.25 * atr[start]
        breakout_index = None
        direction = None
        source = candles[start]["source"]
        for probe in range(index + 1, min(start + 45, count)):
            if candles[probe]["source"] != source:
                break
            close = candles[probe]["close"]
            if close > upper + margin:
                breakout_index, direction = probe, "alta"
                break
            if close < lower - margin:
                breakout_index, direction = probe, "baixa"
                break

        source_end = next((j - 1 for j in range(index + 1, min(start + 45, count)) if candles[j]["source"] != source), count - 1)
        end = breakout_index - 1 if breakout_index is not None else min(start + 44, source_end)
        if end < index:
            index += 1
            continue
        code = source_code(source)
        consolidation_id = f"CON-{VERSION}-{code}-{candles[start]['timestamp']}"
        breakout_id = f"ROM-{VERSION}-{code}-{candles[breakout_index]['timestamp']}" if breakout_index is not None else ""
        initial_segment = candles[start:index + 1]
        full_segment = candles[start:end + 1]
        consolidations.append({
            "id": consolidation_id, "versao_criterios": VERSION, "fonte": source,
            "indice_inicio": start, "indice_fim": end,
            "inicio_utc": candles[start]["start"], "deteccao_utc": candles[index]["end"],
            "fim_utc": candles[end]["end"],
            "estado": "rompida" if breakout_index is not None else "censurada",
            "janela_inicial_dias": window, "duracao_dias": end - start + 1,
            "atr20_inicio": atr[start], "limite_superior": upper, "limite_inferior": lower,
            "amplitude_inicial_pct": 100 * (upper / lower - 1),
            "amplitude_total_pct": 100 * (max(c["high"] for c in full_segment) / min(c["low"] for c in full_segment) - 1),
            "eficiencia_inicial": efficiency,
            "inclinacao_inicial_normalizada": initial_slope([c["close"] for c in initial_segment], upper - lower),
            "rompimento_id": breakout_id, "impulso_anterior_id": "", "intervalo_apos_impulso_dias": "",
        })
        if breakout_index is not None:
            future3 = candles[breakout_index + 1:breakout_index + 4]
            known3 = len(future3) == 3 and all(c["source"] == source for c in future3)
            returned = any(lower <= c["close"] <= upper for c in future3) if known3 else ""
            future5_index = breakout_index + 5
            known5 = future5_index < count and candles[future5_index]["source"] == source
            future5_return = (100 * (candles[future5_index]["close"] / candles[breakout_index]["close"] - 1) * (1 if direction == "alta" else -1)) if known5 else ""
            breakouts.append({
                "id": breakout_id, "versao_criterios": VERSION,
                "consolidacao_id": consolidation_id, "fonte": source,
                "indice_candle": breakout_index,
                "inicio_utc": candles[breakout_index]["start"],
                "fim_utc": candles[breakout_index]["end"], "direcao": direction,
                "preco_fechamento": candles[breakout_index]["close"],
                "limite_rompido": upper if direction == "alta" else lower,
                "margem_atr": 0.25, "retorno_ao_intervalo_3d": returned,
                "retorno_direcional_5d_pct": future5_return,
            })
        last_occupied = breakout_index if breakout_index is not None else end
        index = (last_occupied + 1) + 4
    return consolidations, breakouts


def detect_impulses(candles: list[dict]) -> list[dict]:
    """Detecta janelas direcionais de 3–10 dias; seleção retrospectiva sem sobreposição."""
    candidates = []
    count = len(candles)
    for base in range(20, count - 3):
        source = candles[base]["source"]
        if candles[base - 20]["source"] != source:
            continue
        returns = [math.log(candles[j]["close"] / candles[j - 1]["close"]) for j in range(base - 19, base + 1)]
        sigma = statistics.stdev(returns)
        if sigma <= 0:
            continue
        for duration in range(3, 11):
            end = base + duration
            if end >= count or candles[end]["source"] != source:
                break
            prices = [candles[j]["close"] for j in range(base, end + 1)]
            log_prices = [math.log(price) for price in prices]
            displacement = log_prices[-1] - log_prices[0]
            travel = sum(abs(right - left) for left, right in zip(log_prices, log_prices[1:]))
            efficiency = abs(displacement) / travel if travel else 0.0
            z = abs(displacement) / (sigma * math.sqrt(duration))
            if z >= 1.5 and efficiency >= 0.65:
                candidates.append((z, base, end, efficiency))

    # Priorizar deslocamentos mais fortes. As janelas escolhidas nunca compartilham
    # candles de movimento; a base é somente o preço de referência anterior.
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    occupied = set()
    selected = []
    for z, base, end, efficiency in candidates:
        movement = set(range(base + 1, end + 1))
        if occupied.isdisjoint(movement):
            occupied.update(movement)
            selected.append((base, end, z, efficiency))
    selected.sort(key=lambda item: (item[0], item[1]))

    impulses = []
    for base, end, z, efficiency in selected:
        source = candles[base]["source"]
        start = base + 1
        first_price = candles[base]["close"]
        last_price = candles[end]["close"]
        impulses.append({
            "id": f"IMP-{VERSION}-{source_code(source)}-{candles[start]['timestamp']}",
            "versao_criterios": VERSION, "fonte": source,
            "indice_base": base, "indice_inicio": start, "indice_fim": end,
            "inicio_utc": candles[start]["start"], "fim_utc": candles[end]["end"],
            "direcao": "alta" if last_price > first_price else "baixa",
            "preco_inicial": first_price, "preco_final": last_price,
            "amplitude_pct": 100 * (last_price / first_price - 1),
            "duracao_dias": end - base, "z_volatilidade": z,
            "eficiencia_direcional": efficiency,
            "metodo_selecao": "maior_z_sem_sobreposicao_retrospectivo",
        })
    return impulses


def link_prior_impulses(consolidations: list[dict], impulses: list[dict]) -> None:
    for consolidation in consolidations:
        prior = [impulse for impulse in impulses if impulse["fonte"] == consolidation["fonte"] and impulse["indice_fim"] < consolidation["indice_inicio"]]
        if not prior:
            continue
        nearest = max(prior, key=lambda impulse: impulse["indice_fim"])
        gap = consolidation["indice_inicio"] - nearest["indice_fim"] - 1
        if gap <= 7:
            consolidation["impulso_anterior_id"] = nearest["id"]
            consolidation["intervalo_apos_impulso_dias"] = gap


def build_catalog(path: Path) -> tuple[list[dict], list[dict], list[dict], dict]:
    candles, digest = load_candles(path)
    atr = prior_atr(candles)
    consolidations, breakouts = detect_consolidations(candles, atr)
    impulses = detect_impulses(candles)
    link_prior_impulses(consolidations, impulses)
    manifest = {
        "versao_criterios": VERSION,
        "arquivo_origem": path.name,
        "sha256_origem": digest,
        "candles_fechados": len(candles),
        "primeiro_candle_utc": candles[0]["start"],
        "ultimo_candle_utc": candles[-1]["start"],
        "consolidacoes": len(consolidations),
        "rompimentos": len(breakouts),
        "impulsos": len(impulses),
        "observacao": "Catálogo experimental retrospectivo; não é sinal de negociação.",
    }
    return consolidations, breakouts, impulses, manifest


def save_catalog(output_dir: Path, consolidations: list[dict], breakouts: list[dict], impulses: list[dict], manifest: dict, replace: bool = False) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = [output_dir / filename for filename in OUTPUT_FILES]
    existing = [path for path in paths if path.exists()]
    if existing and not replace:
        raise FileExistsError(f"Catálogo já existe: {', '.join(str(path) for path in existing)}. Use --substituir para atualizar apenas os arquivos derivados.")
    for path, fields, records in (
        (paths[0], CONSOLIDATION_FIELDS, consolidations),
        (paths[1], BREAKOUT_FIELDS, breakouts),
        (paths[2], IMPULSE_FIELDS, impulses),
    ):
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(records)
    paths[3].write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origem", type=Path, default=Path(__file__).with_name(SOURCE_FILE))
    parser.add_argument("--saida", type=Path, default=Path(__file__).with_name("catalogo"))
    parser.add_argument("--substituir", action="store_true", help="Atualiza apenas os arquivos derivados do catálogo")
    args = parser.parse_args()
    catalog = build_catalog(args.origem)
    save_catalog(args.saida, *catalog, replace=args.substituir)
    print(json.dumps(catalog[3], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
