"""Continental activity: hourly observations against the preceding 30 daily peers."""

import json
import math
import statistics
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
HISTORY_DAYS = 365
HISTORY_HOURS = HISTORY_DAYS * 24
PERIODS = (1, 7, 30, 90, 186, HISTORY_DAYS)
PERIOD_HOURS = (1, 4, 8, 12, 24, 168, 720, 2160, 4464, HISTORY_HOURS)
CONTINENTS = (
    ("NA", "América do Norte", "#29dcff"),
    ("SA", "América do Sul", "#ff67ce"),
    ("EU", "Europa", "#b3f45d"),
    ("AF", "África", "#ffb347"),
    ("AS", "Ásia", "#aa91ff"),
    ("OC", "Oceania", "#ffe45c"),
)
SOURCES = {"netflows": "bytes", "http": "requests"}


def stamp(value):
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def date(value):
    if not isinstance(value, str):
        raise ValueError("Continentes: horário ausente")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Continentes: horário sem fuso")
    return parsed.astimezone(UTC)


def initialize(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS continental_series (
        source TEXT NOT NULL, continent TEXT NOT NULL, attempted_at TEXT NOT NULL,
        retrieved_at TEXT, queried_end TEXT, source_updated_at TEXT, last_hour TEXT,
        params_json TEXT, response_json TEXT, points_json TEXT NOT NULL DEFAULT '[]',
        error TEXT, PRIMARY KEY(source,continent)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS continental_history (
        source TEXT NOT NULL, continent TEXT NOT NULL, hour TEXT NOT NULL,
        score REAL NOT NULL, delta_pct REAL NOT NULL,
        PRIMARY KEY(source,continent,hour)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS continental_alert_episodes (
        episode_id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL,
        continent TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT,
        level INTEGER NOT NULL, delta_pct REAL NOT NULL,
        UNIQUE(source,continent,started_at)
    )""")


def parameters(source, continent, end):
    if source not in SOURCES or continent not in {c[0] for c in CONTINENTS}:
        raise ValueError("Continentes: fonte ou continente inválido")
    params = [("aggInterval", "1h"), ("normalization", "MIN0_MAX")]
    # Equal 31-day windows, overlapping by one day. The API truncates older
    # comparison windows to match its live-data delay; overlap fills those edges.
    for index in range(4):
        params.extend((("name", f"p{index}"),
                       ("dateStart", stamp(end - (30 * (index + 1) + 1) * DAY)),
                       ("dateEnd", stamp(end - 30 * index * DAY)),
                       ("continent", continent),
                       ("product", "ALL") if source == "netflows"
                       else ("botClass", "LIKELY_HUMAN")))
    return params


def parse_result(result, source, end):
    meta = result.get("meta", {})
    if (not isinstance(meta, dict) or meta.get("normalization") != "MIN0_MAX"
            or meta.get("aggInterval") != "ONE_HOUR"):
        raise ValueError("Continentes: normalização ou granularidade inesperada")
    units = meta.get("units")
    if not isinstance(units, list) or not any(isinstance(unit, dict) and unit.get("value") == SOURCES[source] for unit in units):
        raise ValueError("Continentes: unidade inesperada")
    updated = date(meta.get("lastUpdated"))
    ranges = meta.get("dateRange")
    if not isinstance(ranges, list) or len(ranges) != 4:
        raise ValueError("Continentes: períodos incompletos")
    values = {}
    for index in range(4):
        start, stop = end - (30 * (index + 1) + 1) * DAY, end - 30 * index * DAY
        returned = ranges[index]
        if not isinstance(returned, dict) or date(returned.get("startTime")) != start or date(returned.get("endTime")) != stop:
            raise ValueError("Continentes: API ajustou os períodos solicitados")
        series = result.get(f"p{index}", {})
        if not isinstance(series, dict):
            raise ValueError("Continentes: série ausente")
        times, raw = series.get("timestamps"), series.get("values")
        if not isinstance(times, list) or not isinstance(raw, list) or len(times) != len(raw):
            raise ValueError("Continentes: série incompleta")
        previous = None
        for timestamp, value in zip(times, raw):
            hour = date(timestamp)
            if (hour < start or hour > stop or hour.minute or hour.second or hour.microsecond
                    or (previous is not None and hour <= previous)):
                raise ValueError("Continentes: horários inválidos ou duplicados")
            previous = hour
            if hour == stop:
                continue  # Inclusive dateEnd belongs to the following window.
            if value is not None:
                try:
                    value = float(value)
                except (ValueError, TypeError, OverflowError):
                    raise ValueError("Continentes: valor não numérico") from None
                if not math.isfinite(value) or not 0 <= value <= 1:
                    raise ValueError("Continentes: valor normalizado inválido")
            key = int(hour.timestamp() // 3600)
            existing = values.get(key)
            if existing is not None and value is not None and abs(existing - value) > .000001:
                raise ValueError("Continentes: sobreposição com valores divergentes")
            if existing is None:
                values[key] = value
    return values, updated


def measurements(values, end, updated):
    end_hour = int(end.timestamp() // 3600)
    complete_until = min(end_hour, int(updated.timestamp() // 3600))
    points = []
    # One extra day keeps the full 90-day view available when its end is anchored
    # to the latest published hour rather than the current wall-clock hour.
    for hour in range(end_hour - 91 * 24, end_hour):
        current = values.get(hour)
        controls = [values.get(hour - days * 24) for days in range(1, 31)]
        if current is None or hour + 1 > complete_until or any(v is None for v in controls):
            continue
        baseline = statistics.median(controls)
        if baseline <= 0:
            continue
        points.append([stamp(datetime.fromtimestamp(hour * 3600, UTC)),
                       100 * current / (current + baseline),
                       100 * (current - baseline) / baseline])
    return points


def save_history(conn, source, continent, points, start, end):
    # Replace the queried interval so withdrawn/invalid source observations become
    # real gaps. Older calculated indices remain intact across normal refreshes.
    conn.execute("""DELETE FROM continental_history
        WHERE source=? AND continent=? AND hour>=? AND hour<?""",
        (source, continent, stamp(start), stamp(end)))
    conn.executemany("""INSERT INTO continental_history(source,continent,hour,score,delta_pct)
        VALUES (?,?,?,?,?)""", [(source, continent, *point) for point in points])


def collect_series(client, source, continent, now):
    end = now.replace(minute=0, second=0, microsecond=0)
    params = parameters(source, continent, end)
    result = client.get(f"/radar/{source}/timeseries", params)
    values, updated = parse_result(result, source, end)
    points = measurements(values, end, updated)
    if not points or now - (date(points[-1][0]) + HOUR) > 3 * HOUR:
        raise ValueError("Continentes: última hora válida defasada mais de 3 horas")
    with client.conn:
        save_history(client.conn, source, continent, points, end - 91 * DAY, end)
        client.conn.execute("""INSERT INTO continental_series
            (source,continent,attempted_at,retrieved_at,queried_end,source_updated_at,
             last_hour,params_json,response_json,points_json,error)
            VALUES (?,?,?,?,?,?,?,?,?,?,NULL)
            ON CONFLICT(source,continent) DO UPDATE SET
            attempted_at=excluded.attempted_at,retrieved_at=excluded.retrieved_at,
            queried_end=excluded.queried_end,source_updated_at=excluded.source_updated_at,
            last_hour=excluded.last_hour,params_json=excluded.params_json,
            response_json=excluded.response_json,points_json=excluded.points_json,error=NULL""",
            (source, continent, stamp(now), stamp(now), stamp(end), stamp(updated),
             points[-1][0], json.dumps(params), json.dumps(result, separators=(",", ":")),
             json.dumps(points, separators=(",", ":"))))


def record_alert(conn, source, continent, now):
    """Alert on historically unusual continental drops, once per episode/level."""
    current = conn.execute("""SELECT hour,delta_pct FROM continental_history
        WHERE source=? AND continent=? ORDER BY hour DESC LIMIT 1""",
        (source, continent)).fetchone()
    if not current:
        return []
    history = conn.execute("""SELECT delta_pct FROM continental_history
        WHERE source=? AND continent=? AND hour<? AND hour>=?
        ORDER BY hour""", (source, continent, current["hour"],
        stamp(date(current["hour"]) - 91 * DAY))).fetchall()
    drops = sorted(max(0.0, -row["delta_pct"]) for row in history)
    if len(drops) < 600:
        return []
    relevant = max(5.0, drops[math.ceil(.99 * len(drops)) - 1])
    critical = min(100.0, relevant * 1.2)
    drop = max(0.0, -current["delta_pct"])
    level = (2 if drop >= critical and drop > 0 else
             1 if drop > relevant else 0)
    created = []
    with conn:
        active = conn.execute("""SELECT * FROM continental_alert_episodes
            WHERE source=? AND continent=? AND ended_at IS NULL""",
            (source, continent)).fetchone()
        if not level:
            if active:
                conn.execute("UPDATE continental_alert_episodes SET ended_at=? WHERE episode_id=?",
                             (stamp(now), active["episode_id"]))
        elif active and level <= active["level"]:
            conn.execute("UPDATE continental_alert_episodes SET delta_pct=? WHERE episode_id=?",
                         (current["delta_pct"], active["episode_id"]))
            return []
        else:
            if active:
                episode_id = active["episode_id"]
                conn.execute("UPDATE continental_alert_episodes SET level=?,delta_pct=? WHERE episode_id=?",
                             (level, current["delta_pct"], episode_id))
            else:
                episode_id = conn.execute("""INSERT INTO continental_alert_episodes
                    (source,continent,started_at,level,delta_pct) VALUES (?,?,?,?,?)""",
                    (source, continent, current["hour"], level, current["delta_pct"])).lastrowid
            notification_id = conn.execute("""INSERT OR IGNORE INTO alert_notifications
                (source,event_key,level,created_at) VALUES ('continent',?,?,?)""",
                (str(episode_id), level, stamp(now))).lastrowid
            if notification_id:
                created.append(notification_id)
    return created


def backfill_series(client, source, continent, now):
    """Keep the same hourly/30-peer calculation in every historical window."""
    collect_series(client, source, continent, now)
    anchor = now.replace(minute=0, second=0, microsecond=0)
    last_offset = HISTORY_DAYS - 90
    offsets = sorted(set(range(90, last_offset, 90)) | {last_offset})
    for offset in offsets:
        end = anchor - offset * DAY
        result = client.get(f"/radar/{source}/timeseries", parameters(source, continent, end))
        values, updated = parse_result(result, source, end)
        points = measurements(values, end, updated)
        if not points:
            raise ValueError(f"Continentes: histórico indisponível em {stamp(end)}")
        # Missing trailing timestamps are API truncation, not withdrawals. Preserve
        # the overlapping hours already observed by a neighboring query.
        observed_end = min(end, datetime.fromtimestamp((max(values) + 1) * 3600, UTC))
        with client.conn:
            save_history(client.conn, source, continent, points, end - 91 * DAY, observed_end)
    row = client.conn.execute("""SELECT COUNT(*) AS points,MIN(hour) AS oldest,MAX(hour) AS latest
        FROM continental_history WHERE source=? AND continent=?""", (source, continent)).fetchone()
    return {"source": source, "continent": continent, **dict(row)}


def record_error(conn, source, continent, now, error):
    with conn:
        conn.execute("""INSERT INTO continental_series(source,continent,attempted_at,error)
            VALUES (?,?,?,?) ON CONFLICT(source,continent) DO UPDATE SET
            attempted_at=excluded.attempted_at,error=excluded.error""",
            (source, continent, stamp(now), str(error)))


def row_error(row, now, interval):
    if not row or not row["last_hour"]:
        return "Aguardando coleta"
    if row["error"]:
        return row["error"]
    if now - date(row["retrieved_at"]) > timedelta(seconds=interval * 1.5):
        return "Coleta atrasada"
    if now - (date(row["last_hour"]) + HOUR) > 3 * HOUR:
        return "Dados da fonte atrasados"
    return None


def summary(conn, now, interval=900):
    rows = {(r["source"], r["continent"]): r for r in conn.execute("SELECT * FROM continental_series")}
    ready = {source: [code for code, _, _ in CONTINENTS
                      if not row_error(rows.get((source, code)), now, interval)] for source in SOURCES}
    latest = [date(rows[source, code]["last_hour"]) + HOUR
              for source, codes in ready.items() for code in codes]
    updates = [date(rows[source, code]["source_updated_at"])
               for source, codes in ready.items() for code in codes]
    return {"sources": {source: {"ready": len(codes), "total": len(CONTINENTS)}
                        for source, codes in ready.items()},
            "regions_required": [c[0] for c in CONTINENTS],
            "regions_complete": [c[0] for c in CONTINENTS if all(c[0] in ready[s] for s in SOURCES)],
            "reference_at": stamp(min(latest)) if latest else None,
            "source_last_updated_at": stamp(min(updates)) if updates else None}


def status(conn, days, now, interval=900, *, hours=None):
    if hours is None and days not in PERIODS:
        raise ValueError("Período inválido")
    hours = days * 24 if hours is None else hours
    if hours not in PERIOD_HOURS:
        raise ValueError("Período inválido")
    rows = {(r["source"], r["continent"]): r for r in conn.execute("SELECT * FROM continental_series")}
    known = [date(r["last_hour"]) for r in rows.values() if r["last_hour"]]
    current = [date(r["last_hour"]) for r in rows.values() if not row_error(r, now, interval)]
    end = min(current or known) if known else now.replace(minute=0, second=0, microsecond=0) - HOUR
    # Include both endpoints: the one-hour view has two genuine hourly samples.
    times = [stamp(end - (hours - i) * HOUR) for i in range(hours + 1)]
    history = {}
    for point in conn.execute("""SELECT source,continent,hour,score,delta_pct FROM continental_history
        WHERE hour>=? AND hour<=?""", (times[0], times[-1])):
        history.setdefault((point["source"], point["continent"]), {})[point["hour"]] = [
            round(point["score"], 6), round(point["delta_pct"], 4)]
    sources = {}
    for source in SOURCES:
        series = []
        for code, label, color in CONTINENTS:
            row = rows.get((source, code))
            points = history.get((source, code), {})
            if row:
                points.update({p[0]: [round(p[1], 6), round(p[2], 4)]
                               for p in json.loads(row["points_json"])})
            series.append({"code": code, "label": label, "color": color,
                           "points": [points.get(hour) for hour in times],
                           "error": row_error(row, now, interval),
                           "last_hour": row["last_hour"] if row else None,
                           "source_updated_at": row["source_updated_at"] if row else None})
        sources[source] = {"series": series, "ready": sum(s["error"] is None for s in series)}
    return {"days": hours / 24, "hours": hours, "times": times,
            "sources": sources, "baseline_samples": 30}
