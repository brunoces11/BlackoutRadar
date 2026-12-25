"""Referência horária e avaliação temporal congelada de BTC-PERPETUAL."""
import csv
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path

from coletar_horario_deribit import FIELDS, _validate
from referencia_btc import _quantil, _utc
from volume_deribit import HOUR_MS, DERIBIT_SOURCE

UTC = timezone.utc
TREINO = datetime(2019, 1, 1, 8, tzinfo=UTC)
SELECAO = datetime(2023, 1, 1, 8, tzinfo=UTC)
TESTE = datetime(2025, 1, 1, 8, tzinfo=UTC)
HORIZONTE_HORAS = 240
QUANTIS = (0.05, 0.5, 0.95)


def _fechamentos(path, cutoff):
    cutoff = _utc(cutoff, 'Corte')
    cutoff_ms = int(cutoff.timestamp() * 1000)
    result = []
    previous = None
    open_seen = False
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != FIELDS:
            raise ValueError('Cabeçalho horário inválido')
        for row in reader:
            try:
                ts = int(row['timestamp_ms'])
            except (ValueError, TypeError, KeyError) as exc:
                raise ValueError('Timestamp horário inválido') from exc
            if ts + HOUR_MS > cutoff_ms:
                continue
            _validate(row, cutoff_ms)
            if previous is not None and ts != previous + HOUR_MS:
                raise ValueError('Série horária descontínua')
            if open_seen:
                raise ValueError('Candle aberto fora do fim da série')
            previous = ts
            if row['candle_closed'] != 'true':
                open_seen = True
                continue
            price = float(row['close'])
            if not math.isfinite(price) or price <= 0:
                raise ValueError('Fechamento fora dos limites numéricos')
            result.append((ts, price))
    if not result:
        raise ValueError('Série horária sem fechamentos disponíveis')
    return result


def calcular_referencia_horaria(path, inicio_treino_utc, corte_utc, horizonte_horas=240,
                                 probabilidades=QUANTIS, minimo_amostra=30):
    start = _utc(inicio_treino_utc, 'Início de treino')
    cutoff = _utc(corte_utc, 'Corte')
    if start >= cutoff:
        raise ValueError('Início de treino deve anteceder o corte')
    if isinstance(horizonte_horas, bool) or not isinstance(horizonte_horas, int) or horizonte_horas < 1:
        raise ValueError('Horizonte deve ser inteiro positivo em horas')
    if isinstance(minimo_amostra, bool) or not isinstance(minimo_amostra, int) or minimo_amostra < 2:
        raise ValueError('Amostra mínima inválida')
    try:
        ps = tuple(float(p) for p in probabilidades)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError('Quantis inválidos') from exc
    if not ps or any(not math.isfinite(p) or not 0 < p < 1 for p in ps) or tuple(sorted(set(ps))) != ps:
        raise ValueError('Quantis devem ser distintos e crescentes entre 0 e 1')
    points = [(ts, value) for ts, value in _fechamentos(path, cutoff)
              if datetime.fromtimestamp((ts + HOUR_MS)/1000, UTC) >= start]
    if len(points) <= horizonte_horas:
        raise ValueError('Histórico insuficiente')
    returns = [math.log(points[i+horizonte_horas][1]) - math.log(points[i][1])
               for i in range(len(points)-horizonte_horas)]
    if len(returns) < minimo_amostra:
        raise ValueError('Amostra insuficiente')
    ordered = sorted(returns)
    median = _quantil(ordered, 0.5)
    price = points[-1][1]
    try:
        bands = tuple((p, price * math.exp(_quantil(ordered, p) - median)) for p in ps)
    except OverflowError as exc:
        raise ValueError('Faixa fora dos limites numéricos') from exc
    if any(not math.isfinite(v) or v <= 0 for _, v in bands):
        raise ValueError('Faixa fora dos limites numéricos')
    ref = datetime.fromtimestamp((points[-1][0]+HOUR_MS)/1000, UTC)
    warnings = ['Faixas históricas não são probabilidades implícitas nem garantia.',
                'Horizonte e referência têm resolução de uma hora, não minutos.']
    if cutoff - ref >= timedelta(hours=1):
        warnings.append('Referência defasada: falta pelo menos um fechamento horário.')
    if min(ps[0], 1 - ps[-1]) * (len(returns) - 1) < 1:
        warnings.append('Quantil extremo com suporte histórico escasso.')
    return {'origem': DERIBIT_SOURCE, 'inicio_treino_utc': start, 'corte_utc': cutoff,
            'referencia_utc': ref, 'preco_referencia_usd': price,
            'horizonte_horas': horizonte_horas, 'resolucao': 'horária (1 hora UTC)',
            'tamanho_amostra': len(returns), 'primeiro_retorno_inicio_utc': datetime.fromtimestamp((points[0][0]+HOUR_MS)/1000, UTC),
            'ultimo_retorno_fim_utc': ref, 'mediana_log': median, 'quantis': bands,
            'avisos': tuple(warnings)}


def avaliar_horario(path):
    """Protocolo pré-fixado: 240 horas, treino até seleção, sem sobreposição na avaliação."""
    model = calcular_referencia_horaria(path, TREINO, SELECAO-timedelta(microseconds=1), HORIZONTE_HORAS)
    if model['ultimo_retorno_fim_utc'] >= SELECAO:
        raise ValueError('Vazamento na fronteira de treino')
    # Usa relógio distante apenas para validar que candles declarados fechados são possíveis;
    # não insere nenhum candle marcado aberto na avaliação.
    points = _fechamentos(path, datetime.max.replace(tzinfo=UTC) - timedelta(days=1))
    prices = {datetime.fromtimestamp((ts+HOUR_MS)/1000, UTC): p for ts,p in points}
    factors = [v/model['preco_referencia_usd'] for _,v in model['quantis']]
    def period(start, end):
        t, last, stats, times = start, max(prices), [], []
        horizon = timedelta(hours=HORIZONTE_HORAS)
        while t+horizon <= last and (end is None or t+horizon < end):
            dest = t+horizon
            if t not in prices or dest not in prices:
                raise ValueError('Fechamento ausente na avaliação')
            actual, real = prices[t], prices[dest]
            lower, center, upper = (actual*f for f in factors)
            baseline = actual*math.exp(model['mediana_log'])
            width = upper-lower
            score = width + 20*max(lower-real,0) + 20*max(real-upper,0)
            sign = lambda x: (x > 0) - (x < 0)
            stats.append((abs(center-real), abs(baseline-real), sign(center-actual)==sign(real-actual),
                          sign(baseline-actual)==sign(real-actual), lower<=real<=upper, width, score))
            times.append((t.isoformat(),dest.isoformat()))
            t = dest
        if not stats:
            raise ValueError('Período de avaliação sem observações completas')
        avg = [sum(x[i] for x in stats)/len(stats) for i in range(7)]
        return {'n':len(stats),'primeiro':times[0][0],'ultimo_fim':times[-1][1],
                'mae_centro_usd':avg[0], 'mae_mediana_usd':avg[1], 'direcao_centro':avg[2],
                'direcao_mediana':avg[3], 'cobertura':avg[4], 'largura_media_usd':avg[5],
                'interval_score_usd':avg[6], 'supera_mediana':avg[0]<avg[1], 'instantes':tuple(times)}
    return {'treino_inicio':model['primeiro_retorno_inicio_utc'].isoformat(),
            'treino_ultimo_fim':model['ultimo_retorno_fim_utc'].isoformat(), 'n_treino':model['tamanho_amostra'],
            'mediana_log_treino':model['mediana_log'], 'fatores':tuple(factors), 'horizonte_horas':HORIZONTE_HORAS,
            'quantis':QUANTIS, 'selecao':period(SELECAO,TESTE), 'teste_final':period(TESTE,None),
            'limitacoes':'Avaliação sem sobreposição pode ter dependência serial; treino com retornos sobrepostos. Resolução horária, sem garantia futura.'}
