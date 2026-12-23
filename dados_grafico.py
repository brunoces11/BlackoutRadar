"""Leitura validada e somente local de candles Deribit para o gráfico."""
from bisect import bisect_left
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
from threading import RLock
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from volume_deribit import DAY_MS, HOUR_MS, SESSION_MS, DERIBIT_SOURCE

ROOT = Path(__file__).resolve().parent
SOURCES = {
    '1D': (ROOT / 'btc_ohlc_deribit_puro.csv', DAY_MS, SESSION_MS),
    '1H': (ROOT / 'btc_ohlc_deribit_1h.csv', HOUR_MS, 0),
}
AGGREGATES = {'2H': ('1H', 2, 0), '4H': ('1H', 4, 0), '8H': ('1H', 8, 0), '12H': ('1H', 12, 0),
              '1W': ('1D', 7, 374400)}  # segunda-feira às 08:00 UTC
SHORT = {'15M': (15, 900), '30M': (30, 1800)}


@dataclass(frozen=True)
class Series:
    candles: tuple
    times: tuple
    version: str
    incomplete: bool


def _signature(stat):
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


def ler_serie(path, step, offset):
    """Valida toda a série em uma única leitura; preserva registros incompletos no CSV."""
    candles = []
    previous = None
    incomplete = False
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        before = _signature(os.fstat(stream.fileno()))
        reader = csv.DictReader(stream)
        required = {'timestamp_ms', 'candle_start_utc', 'candle_end_utc', 'candle_closed', 'open', 'high', 'low', 'close'}
        if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)) or not required.issubset(reader.fieldnames):
            raise ValueError('Cabeçalho de candles inválido')
        for line, row in enumerate(reader, 2):
            try:
                ts = int(row['timestamp_ms'])
                if str(ts) != row['timestamp_ms'] or ts < 0 or ts % step != offset:
                    raise ValueError('timestamp desalinhado')
                start = datetime.fromisoformat(row['candle_start_utc'].replace('Z', '+00:00'))
                end = datetime.fromisoformat(row['candle_end_utc'].replace('Z', '+00:00'))
                if (start.utcoffset() is None or end.utcoffset() is None or
                    start.utcoffset().total_seconds() != 0 or end.utcoffset().total_seconds() != 0 or
                    int(start.timestamp() * 1000) != ts or int(end.timestamp() * 1000) != ts + step):
                    raise ValueError('intervalo UTC inválido')
                if previous is not None and ts != previous + step:
                    raise ValueError('lacuna, duplicata ou ordem inválida')
                if row['candle_closed'] not in ('true', 'false') or incomplete:
                    raise ValueError('indicador de fechamento inválido')
                if row.get('source', DERIBIT_SOURCE) != DERIBIT_SOURCE or row.get('instrument_name', 'BTC-PERPETUAL') != 'BTC-PERPETUAL':
                    raise ValueError('origem inválida')
                values = {key: float(row[key]) for key in ('open', 'high', 'low', 'close')}
                if (not all(math.isfinite(v) and v > 0 for v in values.values()) or
                    not values['low'] <= min(values['open'], values['close']) <= max(values['open'], values['close']) <= values['high']):
                    raise ValueError('OHLC inválido')
                if ts > now_ms or (row['candle_closed'] == 'true' and ts + step > now_ms):
                    raise ValueError('candle futuro')
                incomplete = row['candle_closed'] == 'false'
                if not incomplete:
                    candles.append({'time': ts // 1000, **values})
                previous = ts
            except (KeyError, ValueError, TypeError, OverflowError, OSError) as exc:
                raise ValueError(f'Linha {line}: {exc}') from exc
        after = _signature(os.fstat(stream.fileno()))
    if before != after or before != _signature(Path(path).stat()):
        raise ValueError('Arquivo alterado durante a leitura; tente novamente')
    if not candles:
        raise ValueError('Não há candles fechados disponíveis')
    return Series(tuple(candles), tuple(c['time'] for c in candles), '-'.join(map(str, before)), incomplete)


class CandleStore:
    def __init__(self, sources=None):
        self.sources = sources if sources is not None else SOURCES
        self.cache = {}
        self.lock = RLock()

    def pagina(self, resolution, limit=2000, before=None, version=None):
        if resolution in SHORT:
            if not 1 <= limit <= 2000:
                raise ValueError('Limite inválido')
            return self._pagina_curta(resolution, limit, before, version)
        if resolution in AGGREGATES:
            if not 1 <= limit <= 2000:
                raise ValueError('Limite inválido')
            return self._pagina_agregada(resolution, limit, before, version)
        if resolution not in self.sources or not 1 <= limit <= 2000:
            raise ValueError('Resolução ou limite inválido')
        path, step, offset = self.sources[resolution]
        with self.lock:
            signature = _signature(Path(path).stat())
            cached = self.cache.get(resolution)
            if cached is None or cached[0] != signature:
                series = ler_serie(path, step, offset)
                signature = tuple(int(x) for x in series.version.split('-'))
                self.cache[resolution] = (signature, series)
            else:
                series = cached[1]
            if version is not None and version != series.version:
                raise DadosAlterados('Dados atualizados; recarregue o gráfico')
            end = bisect_left(series.times, before) if before is not None else len(series.times)
            start = max(0, end - limit)
            page = series.candles[start:end]
            return {'candles': page, 'version': series.version, 'resolution': resolution,
                    'source': DERIBIT_SOURCE, 'first_time': series.times[0],
                    'last_closed_end': series.times[-1] + step // 1000,
                    'incomplete_excluded': series.incomplete,
                    'next_before': page[0]['time'] if start > 0 and page else None}

    def _pagina_agregada(self, resolution, limit, before, version):
        base, count, offset = AGGREGATES[resolution]
        _, base_step, _ = self.sources[base]
        # A validação e o cache da série de origem são compartilhados com os períodos básicos.
        self.pagina(base, 1)
        with self.lock:
            series = self.cache[base][1]
            cache_key = 'aggregate:' + resolution
            cached = self.cache.get(cache_key)
            if cached is None or cached[0] != series.version:
                step = base_step // 1000 * count
                groups = []
                current = []
                group_start = None
                for candle in series.candles:
                    start = ((candle['time'] - offset) // step) * step + offset
                    if start != group_start:
                        if len(current) == count and current[0]['time'] == group_start:
                            groups.append({'time': group_start, 'open': current[0]['open'],
                                           'high': max(c['high'] for c in current),
                                           'low': min(c['low'] for c in current), 'close': current[-1]['close']})
                        group_start, current = start, []
                    current.append(candle)
                if len(current) == count and current[0]['time'] == group_start:
                    groups.append({'time': group_start, 'open': current[0]['open'],
                                   'high': max(c['high'] for c in current),
                                   'low': min(c['low'] for c in current), 'close': current[-1]['close']})
                if not groups:
                    raise ValueError('Histórico insuficiente para esse intervalo')
                aggregated = Series(tuple(groups), tuple(c['time'] for c in groups), series.version,
                                    series.incomplete or bool(current and len(current) != count))
                self.cache[cache_key] = (series.version, aggregated)
            else:
                aggregated = cached[1]
            if version is not None and version != aggregated.version:
                raise DadosAlterados('Dados atualizados; recarregue o gráfico')
            end = bisect_left(aggregated.times, before) if before is not None else len(aggregated.times)
            start = max(0, end - limit)
            page = aggregated.candles[start:end]
            return {'candles': page, 'version': aggregated.version, 'resolution': resolution,
                    'source': DERIBIT_SOURCE, 'first_time': aggregated.times[0],
                    'last_closed_end': aggregated.times[-1] + base_step // 1000 * count,
                    'incomplete_excluded': aggregated.incomplete,
                    'next_before': page[0]['time'] if start > 0 and page else None}

    def _pagina_curta(self, resolution, limit, before, version):
        minutes, step = SHORT[resolution]
        hourly = self.pagina('1H', 1)
        current_version = 'short:' + hourly['version']
        if version is not None and version != current_version:
            raise DadosAlterados('Dados atualizados; recarregue o gráfico')
        anchor = hourly['last_closed_end']
        end = min(before if before is not None else anchor, anchor)
        end -= end % step
        start = max(0, end - limit * step)
        query = urlencode({'instrument_name': 'BTC-PERPETUAL', 'resolution': str(minutes),
                           'start_timestamp': start * 1000, 'end_timestamp': end * 1000 - 1})
        try:
            with urlopen('https://www.deribit.com/api/v2/public/get_tradingview_chart_data?' + query, timeout=15) as response:
                result = json.load(response)['result']
            if result.get('status') == 'no_data':
                if before is not None:
                    return {'candles': [], 'version': current_version, 'resolution': resolution,
                            'source': DERIBIT_SOURCE, 'first_time': end,
                            'last_closed_end': anchor, 'incomplete_excluded': hourly['incomplete_excluded'],
                            'next_before': None}
                raise ValueError('Sem candles disponíveis nesse intervalo')
            fields = ('ticks', 'open', 'high', 'low', 'close')
            arrays = [result[key] for key in fields]
            if result.get('status') != 'ok' or any(not isinstance(a, list) for a in arrays) or len({len(a) for a in arrays}) != 1:
                raise ValueError('Resposta de candles inválida')
            candles = []
            for tick, o, h, l, c in zip(*arrays):
                if isinstance(tick, bool) or not isinstance(tick, int) or tick % (step * 1000) or not start * 1000 <= tick < end * 1000:
                    raise ValueError('Horário de candle inválido')
                values = tuple(float(v) for v in (o, h, l, c))
                if not all(math.isfinite(v) and v > 0 for v in values) or not values[2] <= min(values[0], values[3]) <= max(values[0], values[3]) <= values[1]:
                    raise ValueError('OHLC inválido recebido da Deribit')
                if candles and tick // 1000 != candles[-1]['time'] + step:
                    raise ValueError('Resposta da Deribit com lacuna ou duplicata')
                candles.append(dict(time=tick // 1000, open=values[0], high=values[1], low=values[2], close=values[3]))
            if not candles:
                raise ValueError('Sem candles disponíveis nesse intervalo')
        except (URLError, TimeoutError, OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ValueError(f'Consulta à Deribit indisponível: {exc}') from exc
        return {'candles': candles, 'version': current_version, 'resolution': resolution,
                'source': DERIBIT_SOURCE, 'first_time': candles[0]['time'],
                'last_closed_end': anchor, 'incomplete_excluded': hourly['incomplete_excluded'],
                'next_before': candles[0]['time'] if len(candles) == limit and start > 0 else None}


class DadosAlterados(Exception):
    pass
