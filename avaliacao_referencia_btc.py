"""Protocolo fixo de avaliação temporal da referência diária, sem persistir resultados."""
import csv
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path

from referencia_btc import calcular_referencia
from volume_deribit import DAY_MS, SESSION_MS, DERIBIT_SOURCE, iso

UTC = timezone.utc
TREINO = datetime(2019, 1, 1, 8, tzinfo=UTC)
SELECAO = datetime(2023, 1, 1, 8, tzinfo=UTC)
TESTE = datetime(2025, 1, 1, 8, tzinfo=UTC)
HORIZONTE = 10
QUANTIS = (0.05, 0.5, 0.95)
ALFA = 0.10


def _fechamentos(path):
    path = Path(path)
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        required = {'timestamp_ms', 'candle_start_utc', 'candle_end_utc', 'candle_closed', 'close'}
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames) or not required.issubset(reader.fieldnames):
            raise ValueError('Cabeçalho da série diária incompatível')
        if 'source' not in reader.fieldnames and path.name != 'btc_ohlc_deribit_puro.csv':
            raise ValueError('Origem não declarada')
        result = []
        for row in reader:
            try:
                ts = int(row['timestamp_ms'])
                if ts % DAY_MS != SESSION_MS or row['candle_start_utc'] != iso(ts) or row['candle_end_utc'] != iso(ts + DAY_MS):
                    raise ValueError('Intervalo diário inválido')
                if row.get('source', DERIBIT_SOURCE) != DERIBIT_SOURCE:
                    raise ValueError('Origem incompatível')
                if row['candle_closed'] not in ('true', 'false'):
                    raise ValueError('Indicador de fechamento inválido')
                if row['candle_closed'] == 'false':
                    continue
                price = float(row['close'])
                if not math.isfinite(price) or price <= 0:
                    raise ValueError('Preço inválido')
                if result and ts != result[-1][0] + DAY_MS:
                    raise ValueError('Lacuna, duplicata ou ordem inválida')
                result.append((ts, price))
            except (KeyError, TypeError) as exc:
                raise ValueError('Linha diária inválida') from exc
    if not result:
        raise ValueError('Série diária vazia')
    return {datetime.fromtimestamp((ts + DAY_MS) / 1000, UTC): price for ts, price in result}


def avaliar(path):
    """Parâmetros congelados no treino; avalia somente retornos sem sobreposição.

    Seleção é diagnóstica: nenhum ajuste é realizado. Um resultado só supera a
    referência histórica se o MAE for estritamente menor; empate não supera.
    Direção é acerto dos sinais de variação; previsão neutra acerta apenas
    preço inalterado, não equivale a uma aposta direcional.
    """
    modelo = calcular_referencia(path, TREINO, SELECAO - timedelta(microseconds=1), HORIZONTE, QUANTIS)
    if modelo.ultimo_retorno_fim_utc >= SELECAO:
        raise ValueError('Vazamento na fronteira de treino')
    precos = _fechamentos(path)
    fatores = [v / modelo.preco_referencia_usd for _, v in modelo.quantis]
    def periodo(inicio, fim):
        instantes = []
        t = inicio
        ultimo = max(precos)
        while t + timedelta(days=HORIZONTE) <= ultimo and (fim is None or t + timedelta(days=HORIZONTE) < fim):
            destino = t + timedelta(days=HORIZONTE)
            if t not in precos or destino not in precos:
                raise ValueError('Fechamento ausente na avaliação')
            instantes.append((t, destino, precos[t], precos[destino]))
            t = destino
        if not instantes:
            raise ValueError('Período de avaliação sem observações completas')
        metricas = []
        for t, destino, atual, real in instantes:
            inferior, centro, superior = (atual * f for f in fatores)
            baseline = atual * math.exp(modelo.mediana_log)
            largura = superior - inferior
            score = largura + (2 / ALFA) * max(inferior - real, 0) + (2 / ALFA) * max(real - superior, 0)
            sentido = lambda x: (x > 0) - (x < 0)
            metricas.append((abs(centro-real), abs(baseline-real), sentido(centro-atual) == sentido(real-atual),
                             sentido(baseline-atual) == sentido(real-atual), inferior <= real <= superior,
                             largura, score))
        medias = [sum(row[i] for row in metricas) / len(metricas) for i in range(7)]
        return {'n': len(instantes), 'primeiro': instantes[0][0].isoformat(), 'ultimo_fim': instantes[-1][1].isoformat(),
                'mae_centro_usd': medias[0], 'mae_mediana_usd': medias[1], 'direcao_centro': medias[2],
                'direcao_mediana': medias[3], 'cobertura': medias[4], 'largura_media_usd': medias[5],
                'interval_score_usd': medias[6], 'supera_mediana': medias[0] < medias[1],
                'instantes': tuple((a.isoformat(), b.isoformat()) for a, b, _, _ in instantes)}
    return {'treino_inicio': modelo.primeiro_retorno_inicio_utc.isoformat(),
            'treino_ultimo_fim': modelo.ultimo_retorno_fim_utc.isoformat(), 'n_treino': modelo.tamanho_amostra,
            'mediana_log_treino': modelo.mediana_log, 'fatores': tuple(fatores), 'horizonte_dias': HORIZONTE,
            'quantis': QUANTIS, 'selecao': periodo(SELECAO, TESTE), 'teste_final': periodo(TESTE, None),
            'limitacoes': 'Retornos de avaliação não se sobrepõem, mas podem ter dependência serial; n não é tamanho efetivo independente. Retornos de treino são sobrepostos. Dados diários Deribit; sem garantias futuras.'}


if __name__ == '__main__':
    import json
    print(json.dumps(avaliar(Path(__file__).with_name('btc_ohlc_deribit_puro.csv')), indent=2, ensure_ascii=False))
