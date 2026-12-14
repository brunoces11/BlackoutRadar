"""Country HTTP request shares and independently measured traffic variations."""

import json
import math
import re
import statistics
from datetime import timedelta

from continental_monitor import HOUR, DAY, date, stamp

TOP_ENDPOINT = "/radar/http/top/locations"
SERIES_ENDPOINT = "/radar/http/timeseries"
REFERENCE_DAYS = 90
COUNTRY_LIMIT = 30
PER_CYCLE = 15
MAX_AGE = 3 * HOUR
WINDOW_COUNT = 3


def initialize(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS country_traffic_rank (
            id INTEGER PRIMARY KEY CHECK(id=1), reference_start TEXT, reference_end TEXT, rank_requested_end TEXT,
            rank_json TEXT NOT NULL DEFAULT '[]', current_hour TEXT,
            current_json TEXT, attempted_at TEXT, error TEXT
        );
        INSERT OR IGNORE INTO country_traffic_rank(id) VALUES (1);
        CREATE TABLE IF NOT EXISTS country_traffic_measurements (
            country TEXT PRIMARY KEY, hour TEXT NOT NULL, attempted_at TEXT NOT NULL,
            variation REAL, relevant_drop REAL, critical_drop REAL,
            source_updated_at TEXT, error TEXT
        );
        CREATE TABLE IF NOT EXISTS country_alert_episodes (
            episode_id INTEGER PRIMARY KEY AUTOINCREMENT, country TEXT NOT NULL,
            started_at TEXT NOT NULL, ended_at TEXT, level INTEGER NOT NULL,
            variation REAL NOT NULL,
            UNIQUE(country, started_at)
        );
    """)
    columns = {r[1] for r in conn.execute("PRAGMA table_info(country_traffic_rank)")}
    for column in ("reference_start", "rank_requested_end"):
        if column not in columns:
            conn.execute(f"ALTER TABLE country_traffic_rank ADD COLUMN {column} TEXT")


def _meta(result, normalization):
    meta = result.get("meta")
    if not isinstance(meta, dict) or meta.get("normalization") != normalization:
        raise ValueError("Países: normalização inesperada")
    units = meta.get("units")
    if not isinstance(units, list) or not any(isinstance(u, dict) and u.get("value") == "requests" for u in units):
        raise ValueError("Países: unidade diferente de requisições")
    return meta


def _actual_range(meta, index):
    ranges = meta.get("dateRange")
    if not isinstance(ranges, list) or index >= len(ranges) or not isinstance(ranges[index], dict):
        raise ValueError("Países: período ausente")
    actual_start = date(ranges[index].get("startTime"))
    actual_end = date(ranges[index].get("endTime"))
    if actual_start >= actual_end:
        raise ValueError("Países: período retornado inválido")
    return actual_start, actual_end


def _range(meta, index, start, end, tolerance=timedelta(0)):
    actual_start, actual_end = _actual_range(meta, index)
    if abs(actual_start - start) > tolerance or abs(actual_end - end) > tolerance:
        raise ValueError(f"Países: período solicitado {stamp(start)} a {stamp(end)}; API retornou {stamp(actual_start)} a {stamp(actual_end)}")
    return actual_start, actual_end


def top_locations(client, start, end, limit, *, historical=False):
    response = client.get(TOP_ENDPOINT, [("dateStart", stamp(start)),
                          ("dateEnd", stamp(end)), ("limit", str(limit))])
    meta = _meta(response, "PERCENTAGE")
    # Long geographic summaries may be aligned to a daily boundary by Radar.
    # Accept a shift of at most one day at each boundary only for the ranking;
    # the current hourly share must still describe exactly the selected hour.
    actual_start, actual_end = _range(meta, 0, start, end, DAY if historical else timedelta(0))
    if date(meta.get("lastUpdated")) < actual_end:
        raise ValueError("Países: distribuição geográfica ainda incompleta")
    raw = response.get("top_0")
    if not isinstance(raw, list) or not raw:
        raise ValueError("Países: distribuição geográfica vazia")
    rows = {}
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Países: localização inválida")
        code = item.get("clientCountryAlpha2", "")
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z]{2}", code) or code in ("XX", "ZZ", "EU", "UN"):
            continue
        try:
            share = float(item["value"])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError("Países: participação inválida") from None
        if not math.isfinite(share) or not 0 <= share <= 100 or code in rows:
            raise ValueError("Países: participação inválida ou duplicada")
        rows[code] = {"code": code, "name": item.get("clientCountryName") or code, "share": share}
    if not rows or sum(row["share"] for row in rows.values()) > 100.5:
        raise ValueError("Países: total percentual inválido")
    return sorted(rows.values(), key=lambda row: (-row["share"], row["code"])), actual_start, actual_end


def series_parameters(code, end):
    params = [("aggInterval", "1h"), ("normalization", "MIN0_MAX")]
    # All three overlapping 31-day windows use one common normalization scale.
    for index in range(WINDOW_COUNT):
        params.extend((("name", f"p{index}"), ("location", code),
                       ("dateStart", stamp(end - (30 * (index + 1) + 1) * DAY)),
                       ("dateEnd", stamp(end - 30 * index * DAY))))
    return params


def parse_series(response, end):
    meta = _meta(response, "MIN0_MAX")
    if meta.get("aggInterval") != "ONE_HOUR":
        raise ValueError("Países: intervalo diferente de uma hora")
    updated = date(meta.get("lastUpdated"))
    values = {}
    for index in range(WINDOW_COUNT):
        start, stop = end - (30 * (index + 1) + 1) * DAY, end - 30 * index * DAY
        _range(meta, index, start, stop)
        series = response.get(f"p{index}", {})
        if not isinstance(series, dict):
            raise ValueError("Países: série ausente")
        times, raw = series.get("timestamps"), series.get("values")
        if not isinstance(times, list) or not isinstance(raw, list) or len(times) != len(raw):
            raise ValueError("Países: série incompleta")
        previous = None
        for t, v in zip(times, raw):
            hour = date(t)
            if hour < start or hour > stop or hour.minute or hour.second or hour.microsecond or (previous is not None and hour <= previous):
                raise ValueError("Países: horários inválidos ou duplicados")
            previous = hour
            if hour == stop or v is None:
                continue
            try:
                value = float(v)
            except (TypeError, ValueError, OverflowError):
                raise ValueError("Países: valor não numérico") from None
            if not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError("Países: valor normalizado inválido")
            if hour in values and abs(values[hour] - value) > .000001:
                raise ValueError("Países: escalas divergentes na sobreposição")
            values[hour] = value
    return values, updated


def measurement(values, hour):
    """Compare the complete hour with 90 days of matching weekday/hour peers.

    Calibrate the P99 drop from historical leave-one-out peer medians, never
    including the observation being classified. Missing samples are not zero.
    """
    groups = {}
    for day_hour, value in values.items():
        if hour - REFERENCE_DAYS * DAY <= day_hour < hour:
            groups.setdefault((day_hour.weekday(), day_hour.hour), []).append(value)
    if sum(map(len, groups.values())) < REFERENCE_DAYS * 24 * .9:
        raise ValueError("Países: histórico de 90 dias insuficiente")
    peers = groups.get((hour.weekday(), hour.hour), [])
    if len(peers) < 10 or hour not in values:
        raise ValueError("Países: referência ou hora atual ausente")
    baseline = statistics.median(peers)
    if baseline <= 0:
        raise ValueError("Países: referência de tráfego nula")
    drops = []
    for group in groups.values():
        if len(group) < 10:
            continue
        for i, value in enumerate(group):
            peer_median = statistics.median(group[:i] + group[i + 1:])
            if peer_median > 0:
                drops.append(max(0, 100 * (peer_median - value) / peer_median))
    if len(drops) < REFERENCE_DAYS * 24 * .85:
        raise ValueError("Países: amostra de calibração insuficiente")
    # Nearest-rank P99. A small floor prevents a constant series from alarming
    # on rounding noise; 100% remains the physical maximum possible decrease.
    relevant = max(5.0, sorted(drops)[math.ceil(.99 * len(drops)) - 1])
    critical = min(100.0, relevant * 1.2)
    return 100 * (values[hour] - baseline) / baseline, relevant, critical


def classify(variation, relevant, critical):
    drop = -variation
    if drop > 0 and drop >= critical:
        return "critical"
    if drop > relevant:
        return "relevant"
    return "normal"


def collect(client, now, reference_end, request_error=RuntimeError):
    """Refresh ranking daily, shares hourly and rotate up to 15 country calls per cycle."""
    conn = client.conn
    end = now.replace(minute=0, second=0, microsecond=0)
    hour = reference_end - HOUR if reference_end else end - 2 * HOUR
    if hour + HOUR > end or now - (hour + HOUR) > MAX_AGE:
        raise ValueError("Países: hora de referência indisponível")
    rank = conn.execute("SELECT * FROM country_traffic_rank WHERE id=1").fetchone()
    errors = []
    ranked = json.loads(rank["rank_json"])
    rank_end = hour.replace(hour=0, minute=0, second=0, microsecond=0)
    if rank["rank_requested_end"] != stamp(rank_end):
        try:
            # Request extra locations to allow non-country entries to be discarded.
            new_rank, actual_start, actual_end = top_locations(client, rank_end - REFERENCE_DAYS * DAY, rank_end, 50, historical=True)
            new_rank = new_rank[:COUNTRY_LIMIT]
            if len(new_rank) != COUNTRY_LIMIT:
                raise ValueError("Países: ranking incompleto (menos de 30 países)")
            ranked = new_rank
            with conn:
                conn.execute("UPDATE country_traffic_rank SET reference_start=?,reference_end=?,rank_requested_end=?,rank_json=? WHERE id=1",
                             (stamp(actual_start), stamp(actual_end), stamp(rank_end), json.dumps(ranked, ensure_ascii=False)))
        except (ValueError, request_error) as exc:
            errors.append(str(exc))
            if not ranked:
                record_error(conn, now, exc)
                return
    if rank["current_hour"] != stamp(hour) or rank["current_json"] is None:
        # An omitted country is unknown, never assumed to have zero requests.
        try:
            actual, _, _ = top_locations(client, hour, hour + HOUR, 250)
            current_json = json.dumps({r["code"]: r["share"] for r in actual})
        except (ValueError, request_error) as exc:
            current_json = None
            errors.append(str(exc))
        with conn:
            conn.execute("UPDATE country_traffic_rank SET current_hour=?,current_json=?,attempted_at=?,error=NULL WHERE id=1",
                         (stamp(hour), current_json, stamp(now)))
    saved = {r["country"]: r for r in conn.execute("SELECT * FROM country_traffic_measurements")}
    pending = [r for r in ranked if r["code"] not in saved or saved[r["code"]]["hour"] != stamp(hour)
               or saved[r["code"]]["error"]]
    # Keep the default Top 10 visible: on each new hour collect in ranking order.
    # Retrying failed requests comes after countries not yet attempted this hour,
    # so a persistently failing country cannot starve the remaining locations.
    positions = {row["code"]: index for index, row in enumerate(ranked)}
    def priority(row):
        previous = saved.get(row["code"])
        attempted_this_hour = previous is not None and previous["hour"] == stamp(hour)
        return (attempted_this_hour,
                previous["attempted_at"] if attempted_this_hour else "",
                positions[row["code"]])
    pending.sort(key=priority)
    for row in pending[:PER_CYCLE]:
        if client.used >= client.budget:
            break
        code = row["code"]
        try:
            response = client.get(SERIES_ENDPOINT, series_parameters(code, end))
            values, updated = parse_series(response, end)
            if updated < hour + HOUR:
                raise ValueError("Países: hora ainda incompleta")
            variation, relevant, critical = measurement(values, hour)
            entry = (code, stamp(hour), stamp(now), variation, relevant, critical, stamp(updated), None)
        except (ValueError, request_error) as exc:
            entry = (code, stamp(hour), stamp(now), None, None, None, None, str(exc))
            errors.append(f"{code}: {exc}")
        with conn:
            conn.execute("""INSERT INTO country_traffic_measurements
                (country,hour,attempted_at,variation,relevant_drop,critical_drop,source_updated_at,error)
                VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(country) DO UPDATE SET
                hour=excluded.hour,attempted_at=excluded.attempted_at,variation=excluded.variation,
                relevant_drop=excluded.relevant_drop,critical_drop=excluded.critical_drop,
                source_updated_at=excluded.source_updated_at,error=excluded.error""", entry)
    with conn:
        conn.execute("UPDATE country_traffic_rank SET attempted_at=?,error=? WHERE id=1",
                     (stamp(now), "; ".join(errors) or None))
    return record_alerts(conn, now)


def record_alerts(conn, now):
    """Notify once per country episode, and again only when it turns critical."""
    rank = conn.execute("SELECT current_hour FROM country_traffic_rank WHERE id=1").fetchone()
    if not rank or not rank[0]:
        return []
    current_hour = rank[0]
    rows = conn.execute("""SELECT * FROM country_traffic_measurements
        WHERE hour=? AND error IS NULL AND variation IS NOT NULL""", (current_hour,)).fetchall()
    created = []
    with conn:
        for row in rows:
            level = (2 if -row["variation"] >= row["critical_drop"] and row["variation"] < 0 else
                     1 if -row["variation"] > row["relevant_drop"] else 0)
            active = conn.execute("SELECT * FROM country_alert_episodes WHERE country=? AND ended_at IS NULL",
                                  (row["country"],)).fetchone()
            if not level:
                if active:
                    conn.execute("UPDATE country_alert_episodes SET ended_at=? WHERE episode_id=?",
                                 (stamp(now), active["episode_id"]))
                continue
            if active and level <= active["level"]:
                conn.execute("UPDATE country_alert_episodes SET variation=? WHERE episode_id=?",
                             (row["variation"], active["episode_id"]))
                continue
            if active:
                episode_id = active["episode_id"]
                conn.execute("UPDATE country_alert_episodes SET level=?,variation=? WHERE episode_id=?",
                             (level, row["variation"], episode_id))
            else:
                episode_id = conn.execute("""INSERT INTO country_alert_episodes
                    (country,started_at,level,variation) VALUES (?,?,?,?)""",
                    (row["country"], row["hour"], level, row["variation"])).lastrowid
            notification_id = conn.execute("""INSERT OR IGNORE INTO alert_notifications
                (source,event_key,level,created_at) VALUES ('country',?,?,?)""",
                (str(episode_id), level, stamp(now))).lastrowid
            if notification_id:
                created.append(notification_id)
    return created


def record_error(conn, now, error):
    with conn:
        conn.execute("UPDATE country_traffic_rank SET attempted_at=?,error=? WHERE id=1", (stamp(now), str(error)))


def status(conn, now):
    rank = conn.execute("SELECT * FROM country_traffic_rank WHERE id=1").fetchone()
    rows = json.loads(rank["rank_json"])
    current_hour = rank["current_hour"]
    fresh = bool(current_hour and now - (date(current_hour) + HOUR) <= MAX_AGE)
    shares = json.loads(rank["current_json"] or "{}") if fresh else {}
    metrics = {r["country"]: r for r in conn.execute("SELECT * FROM country_traffic_measurements")}
    countries = []
    for row in rows:
        code = row["code"]
        metric = metrics.get(code)
        valid = fresh and metric and metric["hour"] == current_hour and not metric["error"] and metric["variation"] is not None
        variation = metric["variation"] if valid else None
        countries.append({"code": code, "name": row["name"], "reference_share": row["share"],
                          "current_share": shares.get(code), "variation": variation,
                          "status": classify(variation, metric["relevant_drop"], metric["critical_drop"]) if valid else "unknown",
                          "error": (metric["error"] if metric else None) if fresh else "Dados atrasados"})
    return {"countries": countries, "reference_days": REFERENCE_DAYS, "reference_start": rank["reference_start"] if "reference_start" in rank.keys() else None, "reference_end": rank["reference_end"],
            "current_hour": current_hour, "fresh": fresh, "error": rank["error"],
            "ready": sum(c["variation"] is not None and c["current_share"] is not None for c in countries),
            "total": len(countries)}
