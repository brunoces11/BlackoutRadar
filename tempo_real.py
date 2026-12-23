"""Candles públicos atuais da Deribit, sem alterar os históricos locais."""
from datetime import datetime, timezone
import json
import math
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from volume_deribit import DERIBIT_SOURCE

# Resolução Deribit, segundos por candle de origem, quantidade por candle,
# alinhamento UTC. A sessão diária da Deribit começa às 08:00 UTC.
CONFIG = {
    '15M': ('15', 900, 1, 0), '30M': ('30', 1800, 1, 0),
    '1H': ('60', 3600, 1, 0), '2H': ('120', 7200, 1, 0),
    '4H': ('60', 3600, 4, 0), '8H': ('60', 3600, 8, 0), '12H': ('60', 3600, 12, 0),
    '1D': ('1D', 86400, 1, 28800), '1W': ('1D', 86400, 7, 374400),
}
MAX_BASE_CANDLES = 1995


def pagina_atual(resolution, limit=2000, before=None, version=None, *, now=None, fetch=urlopen):
    if resolution not in CONFIG or not 1 <= limit <= 2000:
        raise ValueError('Resolução ou limite inválido')
    origin_resolution, base_step, group_size, offset = CONFIG[resolution]
    group_step = base_step * group_size
    now = int(datetime.now(timezone.utc).timestamp()) if now is None else now
    if version is None:
        anchor = now
        version = f'deribit:{resolution}:{anchor}'
    else:
        parts = version.split(':')
        if len(parts) != 3 or parts[:2] != ['deribit', resolution] or not parts[2].isdigit():
            raise ValueError('Versão de histórico inválida')
        anchor = int(parts[2])
        if anchor > now + 5:
            raise ValueError('Referência de histórico futura')
    end = min(before if before is not None else anchor + 1, anchor + 1)
    # Uma página é limitada em candles de origem, não em duração do intervalo.
    count = min(MAX_BASE_CANDLES, limit * group_size + group_size)
    start = max(0, end - count * base_step)
    start = ((start - offset + group_step - 1) // group_step) * group_step + offset
    if start >= end:
        return _response([], resolution, version, anchor, None)
    query = urlencode({'instrument_name': 'BTC-PERPETUAL', 'resolution': origin_resolution,
                       'start_timestamp': start * 1000, 'end_timestamp': end * 1000 - 1})
    try:
        with fetch('https://www.deribit.com/api/v2/public/get_tradingview_chart_data?' + query, timeout=15) as response:
            result = json.load(response)['result']
        if result.get('status') == 'no_data' and before is not None:
            return _response([], resolution, version, anchor, None)
        if result.get('status') != 'ok':
            raise ValueError('Deribit não retornou candles')
        arrays = [result[name] for name in ('ticks', 'open', 'high', 'low', 'close')]
        if any(not isinstance(values, list) for values in arrays) or len({len(values) for values in arrays}) != 1:
            raise ValueError('Resposta de candles inválida')
        base = []
        for tick, opening, high, low, close in zip(*arrays):
            if isinstance(tick, bool) or not isinstance(tick, int) or tick % 1000:
                raise ValueError('Timestamp inválido')
            timestamp = tick // 1000
            if timestamp < start or timestamp >= end or (timestamp - offset) % base_step:
                raise ValueError('Candle fora do intervalo ou desalinhado')
            values = tuple(float(v) for v in (opening, high, low, close))
            if not all(math.isfinite(v) and v > 0 for v in values) or not values[2] <= min(values[0], values[3]) <= max(values[0], values[3]) <= values[1]:
                raise ValueError('OHLC inválido')
            if base and timestamp != base[-1]['time'] + base_step:
                raise ValueError('Histórico retornado com lacuna ou duplicata')
            base.append({'time': timestamp, 'open': values[0], 'high': values[1], 'low': values[2], 'close': values[3]})
        if not base:
            if before is not None:
                return _response([], resolution, version, anchor, None)
            raise ValueError('Histórico atual vazio')
    except (OSError, URLError, TimeoutError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f'Deribit indisponível: {exc}') from exc
    groups = []
    for candle in base:
        bucket = ((candle['time'] - offset) // group_step) * group_step + offset
        if not groups or groups[-1]['time'] != bucket:
            # Não publicar o primeiro grupo se faltar seu início.
            if candle['time'] != bucket:
                continue
            groups.append({**candle, 'time': bucket})
        else:
            previous = groups[-1]
            previous['high'] = max(previous['high'], candle['high'])
            previous['low'] = min(previous['low'], candle['low'])
            previous['close'] = candle['close']
    if before is None:
        expected = ((anchor - offset) // group_step) * group_step + offset
        if not groups or groups[-1]['time'] != expected:
            raise ValueError('Deribit não retornou o candle atual')
    groups = groups[-limit:]
    next_before = groups[0]['time'] if groups and start > 0 and len(base) >= count - group_size else None
    return _response(groups, resolution, version, anchor, next_before)


def _response(candles, resolution, version, anchor, next_before):
    return {'candles': candles, 'version': version, 'resolution': resolution,
            'source': DERIBIT_SOURCE, 'first_time': candles[0]['time'] if candles else None,
            'last_closed_end': anchor, 'as_of': anchor, 'incomplete_excluded': False, 'next_before': next_before}
