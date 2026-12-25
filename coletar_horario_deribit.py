"""Coleta explícita e incremental de candles horários do BTC-PERPETUAL."""
import csv
from pathlib import Path
from urllib.parse import urlencode

from coletar_dados import fetch_json
from volume_deribit import HOUR_MS, DERIBIT_SOURCE, PUBLIC_URL, atomic_csv, iso, number

FIELDS = ['timestamp_ms', 'candle_start_utc', 'candle_end_utc', 'candle_closed',
          'source', 'instrument_name', 'open', 'high', 'low', 'close', 'volume_btc', 'volume_usd']
NUMERIC = ('open', 'high', 'low', 'close', 'volume_btc', 'volume_usd')
PAGE_SIZE = 1000


def _validate(row, now_ms):
    try:
        raw_ts = row['timestamp_ms']
        if isinstance(raw_ts, bool) or str(raw_ts) != str(int(raw_ts)):
            raise ValueError('Timestamp inválido')
        ts = int(raw_ts)
        if ts < 0 or ts % HOUR_MS or ts > (now_ms // HOUR_MS) * HOUR_MS:
            raise ValueError('Timestamp fora de intervalo')
        if row['candle_start_utc'] != iso(ts) or row['candle_end_utc'] != iso(ts + HOUR_MS):
            raise ValueError('Intervalo horário inválido')
        if row['source'] != DERIBIT_SOURCE or row['instrument_name'] != 'BTC-PERPETUAL':
            raise ValueError('Origem inválida')
        closed = row['candle_closed']
        if closed not in ('true', 'false') or (closed == 'true' and ts + HOUR_MS > now_ms):
            raise ValueError('Fechamento inválido')
        o, h, l, c, v, cost = (number(row[k]) for k in NUMERIC)
        if min(o, h, l, c) <= 0 or not (l <= min(o, c) <= max(o, c) <= h) or min(v, cost) < 0:
            raise ValueError('OHLCV inválido')
        return ts
    except (KeyError, TypeError, ArithmeticError) as exc:
        raise ValueError('Candle horário inválido') from exc


def _page(start, last, now_ms, fetch=fetch_json):
    query = urlencode({'instrument_name': 'BTC-PERPETUAL', 'start_timestamp': start,
                       'end_timestamp': min(last + HOUR_MS - 1, now_ms), 'resolution': '60'})
    payload = fetch(f'{PUBLIC_URL}/get_tradingview_chart_data?{query}')
    if not isinstance(payload, dict) or 'error' in payload or not isinstance(payload.get('result'), dict):
        raise RuntimeError('Resposta inválida da Deribit')
    data = payload['result']
    keys = ('ticks', 'open', 'high', 'low', 'close', 'volume', 'cost')
    if data.get('status') != 'ok' or any(not isinstance(data.get(k), list) for k in keys):
        raise RuntimeError('Página horária indisponível')
    size = len(data['ticks'])
    if any(len(data[k]) != size for k in keys):
        raise RuntimeError('Arrays horários incompatíveis')
    rows = []
    for i, ts in enumerate(data['ticks']):
        if isinstance(ts, bool) or not isinstance(ts, int):
            raise ValueError('Timestamp inválido')
        row = {'timestamp_ms': ts, 'candle_start_utc': iso(ts), 'candle_end_utc': iso(ts + HOUR_MS),
               'candle_closed': 'true' if ts + HOUR_MS <= now_ms else 'false',
               'source': DERIBIT_SOURCE, 'instrument_name': 'BTC-PERPETUAL',
               **{k: data[k][i] for k in ('open', 'high', 'low', 'close')},
               'volume_btc': data['volume'][i], 'volume_usd': data['cost'][i]}
        if start <= ts <= last:
            _validate(row, now_ms)
            rows.append(row)
    if [r['timestamp_ms'] for r in rows] != list(range(start, last + 1, HOUR_MS)):
        raise RuntimeError('Página horária com lacunas, duplicatas ou fora de ordem')
    return rows


def atualizar_horario(path, inicio_ms, now_ms, fetch=fetch_json):
    """Publica apenas se todas as horas desde inicio_ms estiverem íntegras.

    inicio_ms é o início exigido, alinhado em hora UTC; lacunas impedem a publicação.
    A reexecução revalida o último candle fechado e o candle aberto, quando houver.
    """
    if any(isinstance(x, bool) or not isinstance(x, int) for x in (inicio_ms, now_ms)):
        raise ValueError('Timestamps devem ser inteiros em milissegundos')
    if inicio_ms < 0 or inicio_ms % HOUR_MS or inicio_ms > now_ms:
        raise ValueError('Início inválido')
    path = Path(path)
    rows = []
    if path.exists():
        with path.open(encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != FIELDS:
                raise ValueError('Cabeçalho horário inválido')
            rows = list(reader)
        if not rows:
            raise ValueError('Série horária vazia')
        for i, row in enumerate(rows):
            ts = _validate(row, now_ms)
            if (i == 0 and ts != inicio_ms) or (i and ts != int(rows[i-1]['timestamp_ms']) + HOUR_MS):
                raise ValueError('Histórico horário descontínuo')
            if row['candle_closed'] == 'false' and i != len(rows)-1:
                raise ValueError('Candle aberto fora do fim da série')
    current = now_ms // HOUR_MS * HOUR_MS
    start = int(rows[max(0, len(rows)-2)]['timestamp_ms']) if rows else inicio_ms
    old = {int(r['timestamp_ms']): r for r in rows}
    fresh = []
    while start <= current:
        last = min(start + (PAGE_SIZE - 1) * HOUR_MS, current)
        fresh.extend(_page(start, last, now_ms, fetch))
        start = last + HOUR_MS
    for row in fresh:
        ts = row['timestamp_ms']
        existing = old.get(ts)
        if existing and existing['candle_closed'] == 'true' and any(number(existing[k]) != number(row[k]) for k in NUMERIC):
            raise RuntimeError('Candle fechado divergente; publicação cancelada')
        old[ts] = existing if existing and existing['candle_closed'] == 'true' else row
    output = [old[ts] for ts in sorted(old)]
    atomic_csv(path, FIELDS, output)
    return len(output)
