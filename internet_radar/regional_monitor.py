"""Focused Asia-Pacific monitoring from Cloudflare Radar and RIPEstat BGP data."""

import json
import math
import statistics
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from continental_monitor import date, stamp

UTC_INTERVAL = timedelta(minutes=15)
WEEK = timedelta(days=7)
MAX_AGE = timedelta(hours=3)
HISTORY_DAYS = 30
MIN_CALIBRATION = 200
PERSISTENCE_SAMPLES = 3
PERSISTENCE_REQUIRED = 2
REGIONAL_ALERT_WINDOW = timedelta(minutes=30)
RIPE_INTERVAL = timedelta(minutes=5)
RIPE_POLL_INTERVAL = timedelta(minutes=30)
RIPE_REQUEST_TIMEOUT = 10
RIPE_API_URL = "https://stat.ripe.net/data/country-resource-stats/data.json"
GROUP_ENDPOINTS = {
    "http": "/radar/http/timeseries_groups/LOCATION",
    "netflows": "/radar/netflows/timeseries_groups/LOCATION",
}
SOURCES = {"http": "requests", "netflows": "bytes"}
REGIONAL_SOURCES = (*SOURCES, "bgp")
TARGETS = (
    {"code": "CN", "name": "China", "kind": "country"},
    {"code": "IN", "name": "Índia", "kind": "country"},
    {"code": "AU", "name": "Austrália", "kind": "country"},
    {"code": "NZ", "name": "Nova Zelândia", "kind": "country"},
    {"code": "JP", "name": "Japão", "kind": "country"},
    {"code": "GU", "name": "Guam", "kind": "territory"},
    {"code": "FJ", "name": "Fiji · proxy de Viti Levu", "kind": "island_proxy"},
    {"code": "NC", "name": "Nova Caledônia", "kind": "territory"},
    {"code": "SB", "name": "Ilhas Salomão · proxy de Guadalcanal", "kind": "island_proxy"},
    {"code": "WS", "name": "Samoa · proxy de Upolu", "kind": "island_proxy"},
    {"code": "KI", "name": "Kiribati · proxy de Tarawa", "kind": "island_proxy"},
)
TARGET_CODES = tuple(target["code"] for target in TARGETS)
FALLBACK_CODES = ("WS", "KI")
GROUPS = {"asia_pacific": ("CN", "IN", "AU", "NZ", "JP"),
          "pacific_islands": ("GU", "FJ", "NC", "SB", "WS", "KI")}



def initialize(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS regional_samples (
            source TEXT NOT NULL, location TEXT NOT NULL, bucket_at TEXT NOT NULL,
            value REAL, baseline REAL, score REAL, delta_pct REAL, drop_pct REAL,
            relevant_drop REAL, critical_drop REAL, status TEXT NOT NULL,
            source_updated_at TEXT NOT NULL,
            PRIMARY KEY(source,location,bucket_at)
        );
        CREATE INDEX IF NOT EXISTS regional_samples_bucket
            ON regional_samples(bucket_at);
        CREATE TABLE IF NOT EXISTS regional_collection (
            source TEXT PRIMARY KEY, attempted_at TEXT NOT NULL, retrieved_at TEXT,
            source_updated_at TEXT, last_bucket TEXT, params_json TEXT,
            error TEXT
        );
        CREATE TABLE IF NOT EXISTS regional_episodes (
            episode_id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
            ended_at TEXT, level INTEGER NOT NULL,
            targets_json TEXT NOT NULL, sources_json TEXT NOT NULL,
            alert_type TEXT NOT NULL DEFAULT 'regional'
        );
        CREATE TABLE IF NOT EXISTS regional_alert_state (
            id INTEGER PRIMARY KEY CHECK(id=1), active_episode_id INTEGER,
            last_evaluated_at TEXT, clear_streak INTEGER NOT NULL DEFAULT 0
        );
        INSERT OR IGNORE INTO regional_alert_state(id) VALUES (1);
        CREATE TABLE IF NOT EXISTS regional_location_alert_state (
            location TEXT PRIMARY KEY, active_episode_id INTEGER,
            current_status TEXT NOT NULL DEFAULT 'normal',
            clear_streak INTEGER NOT NULL DEFAULT 0
        );
    """)
    episode_columns = {row[1] for row in conn.execute("PRAGMA table_info(regional_episodes)")}
    if "alert_type" not in episode_columns:
        conn.execute("ALTER TABLE regional_episodes ADD COLUMN alert_type TEXT NOT NULL DEFAULT 'regional'")



def migrate_groups(conn):
    """Migrate legacy regional state without deleting alerts or changing their IDs."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(regional_episodes)")}
    if "group_key" in columns:
        return
    conn.execute("ALTER TABLE regional_episodes ADD COLUMN group_key TEXT")
    conn.execute("""CREATE TABLE regional_group_state (
        group_key TEXT PRIMARY KEY, active_episode_id INTEGER, last_evaluated_at TEXT,
        evaluation TEXT NOT NULL DEFAULT 'unknown', targets_json TEXT NOT NULL DEFAULT '[]')""")
    legacy = conn.execute("SELECT * FROM regional_alert_state WHERE id=1").fetchone()
    for row in conn.execute("SELECT episode_id,targets_json,ended_at FROM regional_episodes").fetchall():
        targets = set(json.loads(row["targets_json"]))
        group = ("asia_pacific" if targets and targets <= set(GROUPS["asia_pacific"]) else
                 "pacific_islands" if targets and targets <= set(GROUPS["pacific_islands"]) else "legacy")
        conn.execute("UPDATE regional_episodes SET group_key=? WHERE episode_id=?", (group, row["episode_id"]))
        if group != "asia_pacific" and row["ended_at"] is None:
            conn.execute("UPDATE regional_episodes SET ended_at=last_seen_at WHERE episode_id=?", (row["episode_id"],))
    for code in GROUPS["pacific_islands"]:
        conn.execute("UPDATE regional_location_alert_state SET active_episode_id=NULL,current_status='normal',clear_streak=0 WHERE location=?", (code,))
    asia_episode = legacy["active_episode_id"] if legacy else None
    if asia_episode is not None:
        episode = conn.execute("SELECT group_key,ended_at FROM regional_episodes WHERE episode_id=?", (asia_episode,)).fetchone()
        if not episode or episode["group_key"] != "asia_pacific" or episode["ended_at"] is not None:
            asia_episode = None
    for group in GROUPS:
        conn.execute("INSERT INTO regional_group_state(group_key,active_episode_id,last_evaluated_at) VALUES (?,?,?)",
                     (group, asia_episode if group == "asia_pacific" else None,
                      legacy["last_evaluated_at"] if legacy else None))


def group_parameters(source):
    if source not in SOURCES:
        raise ValueError("Radar regional: fonte desconhecida")
    params = [
        ("aggInterval", "15m"),
        ("dateRange", "30d"),
        ("normalization", "MIN0_MAX"),
        ("location", ",".join(TARGET_CODES)),
    ]
    params.append(("botClass", "LIKELY_HUMAN") if source == "http" else ("product", "ALL"))
    return params


def direct_parameters(source, code):
    if source not in SOURCES or code not in FALLBACK_CODES:
        raise ValueError("Radar regional: contingência geográfica inválida")
    params = [
        ("aggInterval", "15m"),
        ("dateRange", "30d"),
        ("normalization", "MIN0_MAX"),
        ("location", code),
    ]
    params.append(("botClass", "LIKELY_HUMAN") if source == "http" else ("product", "ALL"))
    return params


def _meta(result, source):
    meta = result.get("meta")
    if (not isinstance(meta, dict) or meta.get("normalization") != "MIN0_MAX"
            or meta.get("aggInterval") != "FIFTEEN_MINUTES"):
        raise ValueError("Radar regional: granularidade ou normalização inesperada")
    units = meta.get("units")
    if not isinstance(units, list) or not any(
            isinstance(unit, dict) and unit.get("value") == SOURCES[source] for unit in units):
        raise ValueError("Radar regional: unidade inesperada")
    ranges = meta.get("dateRange")
    if not isinstance(ranges, list) or len(ranges) != 1 or not isinstance(ranges[0], dict):
        raise ValueError("Radar regional: período ausente")
    start, end = date(ranges[0].get("startTime")), date(ranges[0].get("endTime"))
    if not timedelta(days=29) <= end - start <= timedelta(days=31):
        raise ValueError("Radar regional: histórico menor que 29 dias")
    updated = date(meta.get("lastUpdated"))
    return start, end, updated


def _series_points(series, start, end):
    if not isinstance(series, dict):
        raise ValueError("Radar regional: série ausente")
    times, raw = series.get("timestamps"), series.get("values")
    if not isinstance(times, list) or not isinstance(raw, list) or len(times) != len(raw):
        raise ValueError("Radar regional: série incompleta")
    points, previous = {}, None
    for timestamp, value in zip(times, raw):
        current = date(timestamp)
        if (current < start or current >= end or current.minute not in (0, 15, 30, 45)
                or current.second or current.microsecond or (previous is not None and current <= previous)):
            raise ValueError("Radar regional: horários inválidos ou duplicados")
        previous = current
        if value is None:
            points[current] = None
            continue
        try:
            value = float(value)
        except (ValueError, TypeError, OverflowError):
            raise ValueError("Radar regional: valor não numérico") from None
        if not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError("Radar regional: valor normalizado inválido")
        points[current] = value
    return points


def parse_group(result, source):
    start, end, updated = _meta(result, source)
    grouped = result.get("serie_0")
    if not isinstance(grouped, dict):
        raise ValueError("Radar regional: série agrupada ausente")
    timestamps = grouped.get("timestamps")
    if not isinstance(timestamps, list):
        raise ValueError("Radar regional: timestamps ausentes")
    series = {}
    for code in TARGET_CODES:
        values = grouped.get(code)
        if values is None:
            continue
        series[code] = _series_points({"timestamps": timestamps, "values": values}, start, end)
    return series, updated, (start, end)


def parse_direct(result, source, code):
    start, end, updated = _meta(result, source)
    series = result.get("serie_0")
    return _series_points(series, start, end), updated, (start, end)


def _ripe_date(value):
    if not isinstance(value, str):
        raise ValueError("RIPEstat: horário ausente")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("RIPEstat: horário inválido") from None
    # RIPEstat returns API timestamps without an offset; its time series are UTC.
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_ripe(result, requested_start):
    """Expand RIPEstat's compressed validity ranges into 15-minute BGP samples."""
    if (not isinstance(result, dict) or result.get("status") != "ok"
            or result.get("status_code") != 200):
        raise ValueError("RIPEstat: resposta indisponível")
    data = result.get("data")
    if not isinstance(data, dict) or data.get("resolution") != "5m":
        raise ValueError("RIPEstat: resolução de 5 minutos ausente")
    query_start = _ripe_date(data.get("query_starttime"))
    updated = _ripe_date(data.get("query_endtime") or data.get("latest_time"))
    if updated.second == 59 and updated.microsecond == 0:
        updated += timedelta(seconds=1)
    if (query_start > requested_start + RIPE_INTERVAL
            or updated - query_start < timedelta(days=29)):
        raise ValueError("RIPEstat: histórico menor que 29 dias")
    stats = data.get("stats")
    if not isinstance(stats, list):
        raise ValueError("RIPEstat: série de prefixos ausente")

    five_minute = {}
    for item in stats:
        if not isinstance(item, dict):
            raise ValueError("RIPEstat: amostra inválida")
        try:
            ipv4, ipv6 = float(item["v4_prefixes_ris"]), float(item["v6_prefixes_ris"])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError("RIPEstat: contagem de prefixos inválida") from None
        if not math.isfinite(ipv4) or not math.isfinite(ipv6) or ipv4 < 0 or ipv6 < 0:
            continue
        value = ipv4 + ipv6
        intervals = item.get("timeline")
        if not isinstance(intervals, list):
            raise ValueError("RIPEstat: intervalo de validade ausente")
        for interval in intervals:
            if not isinstance(interval, dict):
                raise ValueError("RIPEstat: intervalo de validade inválido")
            start, end = _ripe_date(interval.get("starttime")), _ripe_date(interval.get("endtime"))
            if (end < start or start.minute % 5 or start.second or start.microsecond
                    or end.minute % 5 or end.second or end.microsecond
                    or (end - start) % RIPE_INTERVAL):
                raise ValueError("RIPEstat: intervalo de 5 minutos inválido")
            current = start
            while current <= end and current + RIPE_INTERVAL <= updated:
                if current >= requested_start:
                    previous = five_minute.get(current)
                    if previous is not None and previous != value:
                        raise ValueError("RIPEstat: intervalos de prefixos conflitantes")
                    five_minute[current] = value
                current += RIPE_INTERVAL

    if not five_minute:
        raise ValueError("RIPEstat: sem amostras de roteamento")
    first = min(five_minute)
    bucket = first.replace(minute=first.minute - first.minute % 15, second=0, microsecond=0)
    series = {}
    while bucket + UTC_INTERVAL <= updated:
        slots = [five_minute.get(bucket + RIPE_INTERVAL * offset) for offset in range(3)]
        if all(value is not None for value in slots):
            series[bucket] = slots[-1]
        bucket += UTC_INTERVAL
    if not series:
        raise ValueError("RIPEstat: nenhuma janela completa de 15 minutos")
    return series, updated


def fetch_ripe_country(code, start, timeout=RIPE_REQUEST_TIMEOUT):
    params = urlencode({"resource": code.lower(), "starttime": stamp(start), "resolution": "5m"})
    request = Request(f"{RIPE_API_URL}?{params}", headers={"Accept": "application/json"})
    with urlopen(request, timeout=timeout) as response:
        if response.status != 200:
            raise ValueError(f"RIPEstat: HTTP {response.status}")
        body = response.read(8 * 1024 * 1024 + 1)
    if len(body) > 8 * 1024 * 1024:
        raise ValueError("RIPEstat: resposta excede 8 MiB")
    try:
        return json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError("RIPEstat: JSON inválido") from None


def _baseline(series, bucket):
    controls = [series.get(bucket - week * WEEK) for week in range(1, 5)]
    controls = [value for value in controls if value is not None]
    if len(controls) < 3:
        return None
    baseline = statistics.median(controls)
    return baseline if baseline > 0 else None


def _drop(series, bucket):
    value = series.get(bucket)
    baseline = _baseline(series, bucket)
    if value is None or baseline is None:
        return None
    return max(0.0, 100 * (baseline - value) / baseline)


def _threshold(series, before):
    drops = []
    for bucket, value in series.items():
        if bucket >= before or value is None:
            continue
        drop = _drop(series, bucket)
        if drop is not None:
            drops.append(drop)
    if len(drops) < MIN_CALIBRATION:
        return None, None
    relevant = max(5.0, sorted(drops)[math.ceil(.99 * len(drops)) - 1])
    return relevant, min(100.0, relevant * 1.2)


def analyze(series, updated, now):
    """Score the latest three complete 15-minute buckets against weekly peers."""
    eligible = sorted(bucket for bucket in series if bucket + UTC_INTERVAL <= updated)
    if not eligible:
        return {"latest": None, "samples": [], "fresh": False, "error": "Aguardando intervalo completo"}
    latest = eligible[-1]
    if now - (latest + UTC_INTERVAL) > MAX_AGE:
        return {"latest": latest, "samples": [], "fresh": False, "error": "Dados publicados atrasados"}
    selected = eligible[-PERSISTENCE_SAMPLES:]
    threshold_at = selected[0] if selected else latest
    relevant, critical = _threshold(series, threshold_at)
    samples = []
    for bucket in selected:
        value = series.get(bucket)
        baseline = _baseline(series, bucket)
        if value is None or baseline is None or relevant is None:
            samples.append({"bucket_at": stamp(bucket), "value": value, "baseline": baseline,
                            "score": None, "delta_pct": None, "drop_pct": None,
                            "relevant_drop": relevant, "critical_drop": critical,
                            "status": "unknown", "source_updated_at": stamp(updated)})
            continue
        delta = 100 * (value - baseline) / baseline
        drop = max(0.0, -delta)
        state = "critical" if drop >= critical and drop > 0 else "relevant" if drop > relevant else "normal"
        samples.append({"bucket_at": stamp(bucket), "value": value, "baseline": baseline,
                        "score": 100 * value / (value + baseline), "delta_pct": delta,
                        "drop_pct": drop, "relevant_drop": relevant,
                        "critical_drop": critical, "status": state,
                        "source_updated_at": stamp(updated)})
    return {"latest": latest, "samples": samples, "fresh": True, "error": None}


def is_persistent(samples):
    if len(samples) != PERSISTENCE_SAMPLES or any(row["status"] == "unknown" for row in samples):
        return False
    ordered = sorted(samples, key=lambda row: row["bucket_at"])
    buckets = [date(row["bucket_at"]) for row in ordered]
    if any(right - left != UTC_INTERVAL for left, right in zip(buckets, buckets[1:])):
        return False
    return sum(row["status"] in ("relevant", "critical") for row in ordered) >= PERSISTENCE_REQUIRED


def _save_samples(conn, source, code, analysis):
    conn.executemany("""INSERT INTO regional_samples
        (source,location,bucket_at,value,baseline,score,delta_pct,drop_pct,
         relevant_drop,critical_drop,status,source_updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(source,location,bucket_at) DO UPDATE SET
        value=excluded.value,baseline=excluded.baseline,score=excluded.score,
        delta_pct=excluded.delta_pct,drop_pct=excluded.drop_pct,
        relevant_drop=excluded.relevant_drop,critical_drop=excluded.critical_drop,
        status=excluded.status,source_updated_at=excluded.source_updated_at""",
        [(source, code, row["bucket_at"], row["value"], row["baseline"], row["score"],
          row["delta_pct"], row["drop_pct"], row["relevant_drop"], row["critical_drop"],
          row["status"], row["source_updated_at"]) for row in analysis["samples"]])


def _stored_bgp_metrics(conn, now):
    collection = conn.execute("SELECT * FROM regional_collection WHERE source='bgp'").fetchone()
    if (not collection or not collection["source_updated_at"]
            or now - date(collection["source_updated_at"]) > MAX_AGE):
        return {}
    metrics = {}
    failed = set(json.loads(collection["params_json"] or "{}").get("failed", []))
    for target in TARGETS:
        if target["code"] in failed:
            continue
        rows = conn.execute("""SELECT bucket_at,status,value,baseline,score,delta_pct,drop_pct,
            relevant_drop,critical_drop,source_updated_at FROM regional_samples
            WHERE source='bgp' AND location=? ORDER BY bucket_at DESC LIMIT ?""",
            (target["code"], PERSISTENCE_SAMPLES)).fetchall()
        samples = [dict(row) for row in reversed(rows)]
        if samples:
            metrics[("bgp", target["code"])] = {
                "latest": date(samples[-1]["bucket_at"]), "samples": samples,
            }
    return metrics


def _collect_bgp(conn, now, fetcher):
    collection = conn.execute("SELECT attempted_at FROM regional_collection WHERE source='bgp'").fetchone()
    if collection and now - date(collection["attempted_at"]) < RIPE_POLL_INTERVAL:
        return _stored_bgp_metrics(conn, now), 0

    requested_start = now - timedelta(days=HISTORY_DAYS)
    analyses, updated_times, latest_times, errors, failed = {}, [], [], [], []
    for target in TARGETS:
        code = target["code"]
        try:
            result = fetcher(code, requested_start)
            series, updated = parse_ripe(result, requested_start)
            analysis = analyze(series, updated, now)
            analyses[code] = analysis
            updated_times.append(updated)
            if analysis.get("latest"):
                latest_times.append(analysis["latest"])
        except (OSError, ValueError, TypeError, KeyError) as exc:
            errors.append(f"{code}: {exc}")
            failed.append(code)

    params = json.dumps({"resolution": "5m", "history_days": HISTORY_DAYS,
                         "locations": list(TARGET_CODES), "requests": len(TARGETS), "failed": failed})
    error = "; ".join(errors) or None
    with conn:
        for code, analysis in analyses.items():
            _save_samples(conn, "bgp", code, analysis)
        conn.execute("""INSERT INTO regional_collection
            (source,attempted_at,retrieved_at,source_updated_at,last_bucket,params_json,error)
            VALUES ('bgp',?,?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET
            attempted_at=excluded.attempted_at,retrieved_at=excluded.retrieved_at,
            source_updated_at=excluded.source_updated_at,last_bucket=excluded.last_bucket,
            params_json=excluded.params_json,error=excluded.error""",
            (stamp(now), stamp(now) if updated_times else None,
             stamp(min(updated_times)) if updated_times else None,
             stamp(min(latest_times)) if latest_times else None, params, error))
    return _stored_bgp_metrics(conn, now), len(TARGETS)


def _evaluate_asia(conn, bucket, metrics):
    state = conn.execute("SELECT * FROM regional_group_state WHERE group_key='asia_pacific'").fetchone()
    bucket_text = stamp(bucket)
    if state["last_evaluated_at"] and bucket_text <= state["last_evaluated_at"]:
        return []
    created = []
    active_sources = set()
    for code in GROUPS["asia_pacific"]:
        current = {}
        for source in REGIONAL_SOURCES:
            analysis = metrics.get((source, code), {})
            samples = analysis.get("samples", [])
            aligned = analysis.get("latest") is not None and stamp(analysis["latest"]) == bucket_text
            matching = next((row for row in reversed(samples) if row["bucket_at"] == bucket_text), None)
            current[source] = matching if aligned else None
        observed = {source: sample for source, sample in current.items()
                    if sample and sample["status"] in ("normal", "relevant", "critical")}
        if not observed:
            status = "unknown"
        elif any(sample["status"] == "critical" for sample in observed.values()):
            status = "critical"
        elif any(sample["status"] == "relevant" for sample in observed.values()):
            status = "relevant"
        else:
            status = "normal"
        sources = {source for source, sample in observed.items()
                   if sample["status"] in ("relevant", "critical")}
        location = conn.execute("SELECT * FROM regional_location_alert_state WHERE location=?",
                                (code,)).fetchone()
        active_episode_id = location["active_episode_id"] if location else None
        previous_status = location["current_status"] if location else "normal"
        clear_streak = location["clear_streak"] if location else 0
        if status in ("relevant", "critical"):
            active_sources.update(sources)
            level = 2 if status == "critical" else 1
            if active_episode_id is None:
                active_episode_id = conn.execute("""INSERT INTO regional_episodes
                    (started_at,last_seen_at,level,targets_json,sources_json,alert_type)
                    VALUES (?,?,?,?,?,'location')""",
                    (bucket_text, bucket_text, level, json.dumps([code]),
                     json.dumps(sorted(sources)))).lastrowid
                conn.execute("UPDATE regional_episodes SET group_key='asia_pacific' WHERE episode_id=?", (active_episode_id,))
                notification = conn.execute("""INSERT INTO alert_notifications
                    (source,event_key,level,created_at) VALUES ('region',?,?,?)""",
                    (str(active_episode_id), level, bucket_text)).lastrowid
                created.append(notification)
            else:
                episode = conn.execute("SELECT level,sources_json FROM regional_episodes WHERE episode_id=?",
                                       (active_episode_id,)).fetchone()
                all_sources = set(json.loads(episode["sources_json"])) | sources
                conn.execute("""UPDATE regional_episodes SET last_seen_at=?,level=?,sources_json=?
                    WHERE episode_id=?""",
                    (bucket_text, max(level, episode["level"]), json.dumps(sorted(all_sources)), active_episode_id))
                if status == "critical" and previous_status != "critical":
                    notification = conn.execute("""INSERT OR IGNORE INTO alert_notifications
                        (source,event_key,level,created_at) VALUES ('region',?,?,?)""",
                        (str(active_episode_id), 2, bucket_text)).lastrowid
                    if notification:
                        created.append(notification)
            conn.execute("""INSERT INTO regional_location_alert_state
                (location,active_episode_id,current_status,clear_streak) VALUES (?,?,?,0)
                ON CONFLICT(location) DO UPDATE SET active_episode_id=excluded.active_episode_id,
                current_status=excluded.current_status,clear_streak=0""",
                (code, active_episode_id, status))
        elif status == "normal":
            if active_episode_id is not None:
                clear_streak += 1
                if clear_streak >= PERSISTENCE_SAMPLES:
                    conn.execute("UPDATE regional_episodes SET ended_at=? WHERE episode_id=? AND ended_at IS NULL",
                                 (bucket_text, active_episode_id))
                    active_episode_id, previous_status, clear_streak = None, "normal", 0
                conn.execute("""INSERT INTO regional_location_alert_state
                    (location,active_episode_id,current_status,clear_streak) VALUES (?,?,?,?)
                    ON CONFLICT(location) DO UPDATE SET active_episode_id=excluded.active_episode_id,
                    current_status=excluded.current_status,clear_streak=excluded.clear_streak""",
                    (code, active_episode_id, previous_status if active_episode_id else "normal", clear_streak))
            else:
                conn.execute("""INSERT OR IGNORE INTO regional_location_alert_state
                    (location,active_episode_id,current_status,clear_streak) VALUES (?,NULL,'normal',0)""",
                    (code,))

    window_start = stamp(bucket - REGIONAL_ALERT_WINDOW)
    recent_targets, recent_sources = set(), set()
    recent_rows = conn.execute("""SELECT targets_json,sources_json FROM regional_episodes
        WHERE alert_type='location' AND group_key='asia_pacific' AND started_at>=? AND started_at<=?""",
        (window_start, bucket_text)).fetchall()
    for row in recent_rows:
        recent_targets.update(json.loads(row["targets_json"]))
        recent_sources.update(json.loads(row["sources_json"]))
    current_active = {row["location"] for row in conn.execute("""SELECT location
        FROM regional_location_alert_state WHERE active_episode_id IS NOT NULL""") if row["location"] in GROUPS["asia_pacific"]}
    target_count_met = len(recent_targets) >= 2 or len(current_active) >= 2
    targets = recent_targets | current_active
    sources = recent_sources | active_sources
    episode_id = state["active_episode_id"]
    if episode_id is not None:
        active_episode = conn.execute("SELECT alert_type FROM regional_episodes WHERE episode_id=?",
                                      (episode_id,)).fetchone()
        if active_episode and active_episode["alert_type"] != "threshold":
            conn.execute("UPDATE regional_episodes SET ended_at=? WHERE episode_id=? AND ended_at IS NULL",
                         (bucket_text, episode_id))
            episode_id = None
        if episode_id is None:
            conn.execute("UPDATE regional_group_state SET active_episode_id=NULL WHERE group_key='asia_pacific'")
    if target_count_met:
        if episode_id is None:
            episode_id = conn.execute("""INSERT INTO regional_episodes
                (started_at,last_seen_at,level,targets_json,sources_json,alert_type)
                VALUES (?,?,?,?,?,'threshold')""", (bucket_text, bucket_text, 2,
                json.dumps(sorted(targets)), json.dumps(sorted(sources)))).lastrowid
            conn.execute("UPDATE regional_episodes SET group_key='asia_pacific' WHERE episode_id=?", (episode_id,))
            notification = conn.execute("""INSERT INTO alert_notifications
                (source,event_key,level,created_at) VALUES ('region',?,?,?)""",
                (str(episode_id), 2, bucket_text)).lastrowid
            created.append(notification)
            conn.execute("UPDATE regional_group_state SET active_episode_id=?,last_evaluated_at=? WHERE group_key='asia_pacific'",
                         (episode_id, bucket_text))
        else:
            episode = conn.execute("SELECT * FROM regional_episodes WHERE episode_id=?",
                                    (episode_id,)).fetchone()
            old_targets = set(json.loads(episode["targets_json"]))
            old_sources = set(json.loads(episode["sources_json"]))
            conn.execute("""UPDATE regional_episodes SET last_seen_at=?,level=?,
                targets_json=?,sources_json=?,alert_type='threshold' WHERE episode_id=?""",
                (bucket_text, 2, json.dumps(sorted(old_targets | targets)),
                 json.dumps(sorted(old_sources | sources)), episode_id))
            conn.execute("UPDATE regional_group_state SET last_evaluated_at=? WHERE group_key='asia_pacific'",
                         (bucket_text,))
    elif episode_id is not None:
        conn.execute("UPDATE regional_episodes SET ended_at=? WHERE episode_id=? AND ended_at IS NULL",
                     (bucket_text, episode_id))
        conn.execute("UPDATE regional_group_state SET active_episode_id=NULL,last_evaluated_at=? WHERE group_key='asia_pacific'",
                     (bucket_text,))
    else:
        conn.execute("UPDATE regional_group_state SET last_evaluated_at=? WHERE group_key='asia_pacific'",
                     (bucket_text,))
    return created



def _evaluate_islands(conn, bucket, metrics):
    state = conn.execute("SELECT * FROM regional_group_state WHERE group_key='pacific_islands'").fetchone()
    when = stamp(bucket)
    if state["last_evaluated_at"] and when <= state["last_evaluated_at"]:
        return []
    affected, unknown, sources = [], 0, set()
    for code in GROUPS["pacific_islands"]:
        observed = {}
        for source in REGIONAL_SOURCES:
            analysis = metrics.get((source, code), {})
            samples = analysis.get("samples", [])
            if analysis.get("latest") == bucket:
                observed[source] = next((row for row in reversed(samples) if row["bucket_at"] == when), None)
            else:
                observed[source] = None
        abnormal = {source for source, sample in observed.items()
                    if sample and sample["status"] in ("relevant", "critical")}
        if abnormal:
            affected.append(code)
            sources.update(abnormal)
        elif any(not sample or sample["status"] not in ("normal", "relevant", "critical") for sample in observed.values()):
            unknown += 1
    count = len(affected)
    evaluation = "active" if count >= 3 else "normal" if count + unknown < 3 else "unknown"
    episode = state["active_episode_id"]
    created = []
    if evaluation == "active":
        if episode is None:
            episode = conn.execute("""INSERT INTO regional_episodes
                (started_at,last_seen_at,level,targets_json,sources_json,alert_type,group_key)
                VALUES (?,?,?,?,?,'islands_threshold','pacific_islands')""",
                (when, when, 2, json.dumps(affected), json.dumps(sorted(sources)))).lastrowid
            created.append(conn.execute("""INSERT INTO alert_notifications(source,event_key,level,created_at)
                VALUES ('region',?,2,?)""", (str(episode), when)).lastrowid)
        else:
            old = conn.execute("SELECT targets_json,sources_json FROM regional_episodes WHERE episode_id=?", (episode,)).fetchone()
            conn.execute("UPDATE regional_episodes SET last_seen_at=?,targets_json=?,sources_json=? WHERE episode_id=?",
                (when, json.dumps(sorted(set(json.loads(old["targets_json"])) | set(affected))),
                 json.dumps(sorted(set(json.loads(old["sources_json"])) | sources)), episode))
    elif episode is not None:
        conn.execute("UPDATE regional_episodes SET ended_at=? WHERE episode_id=? AND ended_at IS NULL", (when, episode))
        episode = None
    conn.execute("""UPDATE regional_group_state SET active_episode_id=?,last_evaluated_at=?,evaluation=?,targets_json=?
        WHERE group_key='pacific_islands'""", (episode, when, evaluation, json.dumps(affected)))
    return created


def _evaluate_alert(conn, bucket, metrics):
    # Savepoints protect both group evaluations, including notifications and cursors.
    conn.execute("SAVEPOINT regional_evaluation")
    try:
        result = _evaluate_asia(conn, bucket, metrics) + _evaluate_islands(conn, bucket, metrics)
        conn.execute("RELEASE SAVEPOINT regional_evaluation")
        return result
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT regional_evaluation")
        conn.execute("RELEASE SAVEPOINT regional_evaluation")
        raise


def collect(client, now, request_error=RuntimeError, bgp_fetcher=None):
    """Fetch two Cloudflare feeds and the throttled RIPEstat route-count feed."""
    conn = client.conn
    budget, used = getattr(client, "budget", None), getattr(client, "used", None)
    if type(budget) is not int or type(used) is not int:
        return []
    if budget - used < 6:
        message = "Orçamento insuficiente para as seis consultas regionais"
        for source in SOURCES:
            record_error(conn, source, now, message)
        if bgp_fetcher is not None:
            _, external_requests = _collect_bgp(conn, now, bgp_fetcher)
            client.external_used = getattr(client, "external_used", 0) + external_requests
        return []
    collected, errors = {}, {}
    for source, endpoint in GROUP_ENDPOINTS.items():
        try:
            result = client.get(endpoint, group_parameters(source))
            series, updated, date_range = parse_group(result, source)
            collected[source] = {"series": series, "updated": updated, "updates": {code: updated for code in series}, "range": date_range}
        except (ValueError, request_error) as exc:
            errors[source] = str(exc)
            collected[source] = {"series": {}, "updated": None, "updates": {}, "range": None}
    if all(collected[source]["updated"] is not None for source in SOURCES) and budget - client.used >= 4:
        for source in SOURCES:
            for code in FALLBACK_CODES:
                if code in collected[source]["series"]:
                    continue
                try:
                    result = client.get(f"/radar/{source}/timeseries", direct_parameters(source, code))
                    series, updated, date_range = parse_direct(result, source, code)
                    collected[source]["series"][code] = series
                    collected[source]["updates"][code] = updated
                    collected[source]["range"] = date_range
                except (ValueError, request_error) as exc:
                    errors[f"{source}:{code}"] = str(exc)
    metrics = {}
    with conn:
        for source, item in collected.items():
            for code in TARGET_CODES:
                series = item["series"].get(code, {})
                updated = item["updates"].get(code)
                analysis = analyze(series, updated, now) if series and updated else {"latest": None, "samples": [], "fresh": False}
                metrics[(source, code)] = analysis
                _save_samples(conn, source, code, analysis)
            missing = [code for code in TARGET_CODES if code not in item["series"]]
            detail = [errors[source]] if source in errors else []
            detail.extend(errors.get(f"{source}:{code}", f"{code}: série omitida") for code in missing)
            latest = [m["latest"] for (src, _), m in metrics.items() if src == source and m.get("latest")]
            conn.execute("""INSERT INTO regional_collection
                (source,attempted_at,retrieved_at,source_updated_at,last_bucket,params_json,error)
                VALUES (?,?,?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET
                attempted_at=excluded.attempted_at,retrieved_at=excluded.retrieved_at,
                source_updated_at=excluded.source_updated_at,last_bucket=excluded.last_bucket,
                params_json=excluded.params_json,error=excluded.error""",
                (source, stamp(now), stamp(now) if item["updated"] else None,
                 stamp(item["updated"]) if item["updated"] else None,
                 stamp(max(latest)) if latest else None, json.dumps(group_parameters(source)), "; ".join(detail) or None))
        conn.execute("DELETE FROM regional_samples WHERE bucket_at < ?", (stamp(now - timedelta(days=HISTORY_DAYS + 2)),))
    if bgp_fetcher is not None:
        bgp_metrics, external_requests = _collect_bgp(conn, now, bgp_fetcher)
        client.external_used = getattr(client, "external_used", 0) + external_requests
        metrics.update(bgp_metrics)
    result = []
    for group, codes in GROUPS.items():
        # Use newest valid interval independently; older or missing samples remain unknown.
        latest = [m["latest"] for (source, code), m in metrics.items()
                  if code in codes and m.get("latest") and m.get("fresh", True)
                  and now - (m["latest"] + UTC_INTERVAL) <= MAX_AGE]
        if not latest:
            continue
        bucket = max(latest)
        filtered = {(source, code): value for (source, code), value in metrics.items() if code in codes}
        conn.execute("SAVEPOINT regional_group_evaluation")
        try:
            result.extend((_evaluate_asia if group == "asia_pacific" else _evaluate_islands)(conn, bucket, filtered))
            conn.execute("RELEASE SAVEPOINT regional_group_evaluation")
        except Exception:
            conn.execute("ROLLBACK TO SAVEPOINT regional_group_evaluation")
            conn.execute("RELEASE SAVEPOINT regional_group_evaluation")
            raise
    return result


def record_error(conn, source, now, error):
    with conn:
        conn.execute("""INSERT INTO regional_collection(source,attempted_at,error)
            VALUES (?,?,?) ON CONFLICT(source) DO UPDATE SET
            attempted_at=excluded.attempted_at,error=excluded.error""",
            (source, stamp(now), str(error)))


def status(conn, now):
    collections = {row["source"]: row for row in conn.execute("SELECT * FROM regional_collection")}
    required_sources = tuple(SOURCES) + (("bgp",) if "bgp" in collections else ())
    rows = {(row["source"], row["location"]): row for row in conn.execute("""
        SELECT s.* FROM regional_samples s JOIN (
            SELECT source,location,MAX(bucket_at) AS bucket_at FROM regional_samples
            GROUP BY source,location) latest
        USING(source,location,bucket_at)""")}
    locations, fresh_count, latest_times = [], 0, []
    for target in TARGETS:
        entry = dict(target)
        entry["group_key"] = next(group for group, codes in GROUPS.items() if target["code"] in codes)
        ready_sources = 0
        for source in required_sources:
            sample = rows.get((source, target["code"]))
            collection = collections.get(source)
            recent = conn.execute("""SELECT bucket_at,status FROM regional_samples
                WHERE source=? AND location=? ORDER BY bucket_at DESC LIMIT ?""",
                (source, target["code"], PERSISTENCE_SAMPLES)).fetchall()
            persistent = is_persistent(recent)
            fresh = bool(sample and sample["status"] != "unknown"
                         and now - (date(sample["bucket_at"]) + UTC_INTERVAL) <= MAX_AGE
                         and collection and collection["source_updated_at"]
                         and (source != "bgp" or target["code"] not in json.loads(collection["params_json"] or "{}").get("failed", [])))
            if fresh:
                ready_sources += 1
                latest_times.append(date(sample["bucket_at"]) + UTC_INTERVAL)
            entry[source] = ({"bucket_at": sample["bucket_at"], "value": sample["value"],
                              "score": sample["score"],
                              "delta_pct": sample["delta_pct"], "drop_pct": sample["drop_pct"],
                              "relevant_drop": sample["relevant_drop"],
                              "critical_drop": sample["critical_drop"], "status": sample["status"],
                              "fresh": fresh, "persistent": persistent,
                              "error": collection["error"] if collection else "Aguardando coleta"}
                             if sample else {"bucket_at": None, "score": None, "delta_pct": None,
                                             "drop_pct": None, "relevant_drop": None,
                                             "critical_drop": None, "status": "unknown", "fresh": False,
                                             "persistent": False,
                                             "error": collection["error"] if collection else "Aguardando coleta"})
        entry["ready_sources"] = ready_sources
        if ready_sources == len(required_sources):
            fresh_count += 1
        locations.append(entry)
    state = conn.execute("SELECT active_episode_id FROM regional_group_state WHERE group_key='asia_pacific'").fetchone()
    active = conn.execute("SELECT * FROM regional_episodes WHERE episode_id=?", (state[0],)).fetchone() if state[0] else None
    counts = conn.execute("""SELECT COUNT(*) AS total,
        COUNT(CASE WHEN n.acknowledged_at IS NULL THEN 1 END) AS pending
        FROM alert_notifications n WHERE n.source='region'""").fetchone()
    source_updates = [date(row["source_updated_at"]) for row in collections.values()
                      if row["source_updated_at"]]
    last_updated = min(source_updates) if source_updates else None
    source_age = max(0, round((now - last_updated).total_seconds() / 60)) if last_updated else None
    groups = {}
    for group, codes in GROUPS.items():
        group_state = conn.execute("SELECT * FROM regional_group_state WHERE group_key=?", (group,)).fetchone()
        group_active = conn.execute("SELECT * FROM regional_episodes WHERE episode_id=?", (group_state["active_episode_id"],)).fetchone() if group_state["active_episode_id"] else None
        group_counts = conn.execute("""SELECT COUNT(*) AS total,
            COUNT(CASE WHEN n.acknowledged_at IS NULL THEN 1 END) AS pending,
            MAX(CASE WHEN n.acknowledged_at IS NULL THEN n.notification_id END) AS through_id
            FROM alert_notifications n JOIN regional_episodes e ON CAST(e.episode_id AS TEXT)=n.event_key
            WHERE n.source='region' AND e.group_key=?""", (group,)).fetchone()
        subset = [entry for entry in locations if entry["group_key"] == group]
        groups[group] = {"locations": list(codes), "ready": sum(entry["ready_sources"] == len(required_sources) for entry in subset),
            "targets": len(codes), "evaluation": group_state["evaluation"],
            "reference_at": group_state["last_evaluated_at"], "affected": json.loads(group_state["targets_json"]),
            "episode": ({"id": group_active["episode_id"], "level": group_active["level"],
                         "targets": json.loads(group_active["targets_json"])} if group_active else None),
            "alerts": dict(group_counts)}
    legacy = conn.execute("""SELECT COUNT(*) AS pending, MAX(n.notification_id) AS through_id
        FROM alert_notifications n JOIN regional_episodes e ON CAST(e.episode_id AS TEXT)=n.event_key
        WHERE n.source='region' AND n.acknowledged_at IS NULL AND e.group_key='legacy'""").fetchone()
    return {"locations": locations, "targets": len(TARGETS), "feeds": len(required_sources),
            "legacy_alerts": dict(legacy),
            "groups": groups, "ready": fresh_count,
            "reference_at": stamp(min(latest_times)) if latest_times else None,
            "last_updated_at": stamp(last_updated) if last_updated else None,
            "source_age_minutes": source_age,
            "errors": {source: row["error"] for source, row in collections.items() if row["error"]},
            "episode": ({"id": active["episode_id"], "started_at": active["started_at"],
                         "last_seen_at": active["last_seen_at"], "level": active["level"],
                         "type": active["alert_type"],
                         "targets": json.loads(active["targets_json"]),
                         "sources": json.loads(active["sources_json"])} if active else None),
            "alerts": {"total": counts["total"], "pending": counts["pending"]}}
