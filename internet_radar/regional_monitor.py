"""Focused Asia-Pacific traffic monitoring from Cloudflare Radar."""

import json
import math
import statistics
from datetime import timedelta

from continental_monitor import date, stamp

UTC_INTERVAL = timedelta(minutes=15)
WEEK = timedelta(days=7)
MAX_AGE = timedelta(hours=3)
HISTORY_DAYS = 30
MIN_CALIBRATION = 200
PERSISTENCE_SAMPLES = 3
PERSISTENCE_REQUIRED = 2
GROUP_ENDPOINTS = {
    "http": "/radar/http/timeseries_groups/LOCATION",
    "netflows": "/radar/netflows/timeseries_groups/LOCATION",
}
SOURCES = {"http": "requests", "netflows": "bytes"}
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
            targets_json TEXT NOT NULL, sources_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS regional_alert_state (
            id INTEGER PRIMARY KEY CHECK(id=1), active_episode_id INTEGER,
            last_evaluated_at TEXT, clear_streak INTEGER NOT NULL DEFAULT 0
        );
        INSERT OR IGNORE INTO regional_alert_state(id) VALUES (1);
    """)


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


def _evaluate_alert(conn, bucket, metrics):
    state = conn.execute("SELECT * FROM regional_alert_state WHERE id=1").fetchone()
    bucket_text = stamp(bucket)
    if state["last_evaluated_at"] and bucket_text <= state["last_evaluated_at"]:
        return []
    targets, sources, dual_critical = set(), set(), False
    for code in TARGET_CODES:
        active_sources = []
        current = {}
        for source in SOURCES:
            analysis = metrics.get((source, code), {})
            samples = analysis.get("samples", [])
            aligned = analysis.get("latest") is not None and stamp(analysis["latest"]) == bucket_text
            persistent = aligned and is_persistent(samples)
            if persistent:
                active_sources.append(source)
            matching = next((row for row in reversed(samples) if row["bucket_at"] == bucket_text), None)
            current[source] = matching
        if active_sources:
            targets.add(code)
            sources.update(active_sources)
        http, flows = current.get("http"), current.get("netflows")
        if (http and flows and http["status"] == flows["status"] == "critical"
                and http["bucket_at"] == flows["bucket_at"]):
            dual_critical = True
            targets.add(code)
            sources.update(("http", "netflows"))
    triggered = len(targets) >= 2 or dual_critical
    level = 2 if dual_critical else 1
    created = []
    with conn:
        if triggered:
            episode_id = state["active_episode_id"]
            if episode_id is None:
                episode_id = conn.execute("""INSERT INTO regional_episodes
                    (started_at,last_seen_at,level,targets_json,sources_json)
                    VALUES (?,?,?,?,?)""", (bucket_text, bucket_text, level,
                    json.dumps(sorted(targets)), json.dumps(sorted(sources)))).lastrowid
                notification = conn.execute("""INSERT INTO alert_notifications
                    (source,event_key,level,created_at) VALUES ('region',?,?,?)""",
                    (str(episode_id), level, bucket_text)).lastrowid
                created.append(notification)
                conn.execute("UPDATE regional_alert_state SET active_episode_id=?,last_evaluated_at=?,clear_streak=0 WHERE id=1",
                             (episode_id, bucket_text))
            else:
                episode = conn.execute("SELECT * FROM regional_episodes WHERE episode_id=?",
                                        (episode_id,)).fetchone()
                old_targets = set(json.loads(episode["targets_json"]))
                old_sources = set(json.loads(episode["sources_json"]))
                highest = max(level, episode["level"])
                conn.execute("""UPDATE regional_episodes SET last_seen_at=?,level=?,
                    targets_json=?,sources_json=? WHERE episode_id=?""",
                    (bucket_text, highest, json.dumps(sorted(old_targets | targets)),
                     json.dumps(sorted(old_sources | sources)), episode_id))
                if level > episode["level"]:
                    notification = conn.execute("""INSERT OR IGNORE INTO alert_notifications
                        (source,event_key,level,created_at) VALUES ('region',?,?,?)""",
                        (str(episode_id), level, bucket_text)).lastrowid
                    if notification:
                        created.append(notification)
                conn.execute("UPDATE regional_alert_state SET last_evaluated_at=?,clear_streak=0 WHERE id=1",
                             (bucket_text,))
        elif state["active_episode_id"] is not None:
            clear_streak = state["clear_streak"] + 1
            if clear_streak >= PERSISTENCE_SAMPLES:
                conn.execute("UPDATE regional_episodes SET ended_at=? WHERE episode_id=? AND ended_at IS NULL",
                             (bucket_text, state["active_episode_id"]))
                conn.execute("UPDATE regional_alert_state SET active_episode_id=NULL,last_evaluated_at=?,clear_streak=0 WHERE id=1",
                             (bucket_text,))
            else:
                conn.execute("UPDATE regional_alert_state SET last_evaluated_at=?,clear_streak=? WHERE id=1",
                             (bucket_text, clear_streak))
        else:
            conn.execute("UPDATE regional_alert_state SET last_evaluated_at=?,clear_streak=0 WHERE id=1",
                         (bucket_text,))
    return created


def collect(client, now, request_error=RuntimeError):
    """Fetch two grouped feeds and only use direct calls for omitted island proxies."""
    conn = client.conn
    budget, used = getattr(client, "budget", None), getattr(client, "used", None)
    if type(budget) is not int or type(used) is not int:
        return []
    if budget - used < 6:
        message = "Orçamento insuficiente para as seis consultas regionais"
        for source in SOURCES:
            record_error(conn, source, now, message)
        return []
    collected, errors = {}, {}
    for source, endpoint in GROUP_ENDPOINTS.items():
        try:
            result = client.get(endpoint, group_parameters(source))
            series, updated, date_range = parse_group(result, source)
            collected[source] = {"series": series, "updated": updated, "range": date_range}
        except (ValueError, request_error) as exc:
            errors[source] = str(exc)
            collected[source] = {"series": {}, "updated": None, "range": None}
    if all(collected[source]["updated"] is not None for source in SOURCES) and budget - client.used >= 4:
        for source in SOURCES:
            for code in FALLBACK_CODES:
                if code in collected[source]["series"]:
                    continue
                try:
                    result = client.get(f"/radar/{source}/timeseries", direct_parameters(source, code))
                    series, updated, date_range = parse_direct(result, source, code)
                    collected[source]["series"][code] = series
                    collected[source]["updated"] = min(collected[source]["updated"], updated)
                    collected[source]["range"] = date_range
                except (ValueError, request_error) as exc:
                    errors[f"{source}:{code}"] = str(exc)
    available = {source: item for source, item in collected.items() if item["updated"] is not None}
    latest_by_source = {
        source: max((t for series in item["series"].values() for t in series
                     if t + UTC_INTERVAL <= item["updated"]), default=None)
        for source, item in available.items()
    }
    shared_latest = (min(latest_by_source.values())
                     if len(latest_by_source) == len(SOURCES)
                     and all(latest_by_source.values()) else None)
    metrics = {}
    with conn:
        for source, item in collected.items():
            latest_for_source = max((t for series in item["series"].values() for t in series
                                     if item["updated"] is not None and t + UTC_INTERVAL <= item["updated"]),
                                    default=None)
            source_metrics = {}
            for target in TARGETS:
                code = target["code"]
                series = item["series"].get(code, {})
                if series and item["updated"]:
                    analysis = analyze(series, item["updated"], now)
                elif item["updated"] and latest_for_source:
                    analysis = {"latest": latest_for_source, "fresh": False, "error": errors.get(
                        f"{source}:{code}", f"{code}: série omitida"), "samples": [{
                            "bucket_at": stamp(latest_for_source), "value": None, "baseline": None,
                            "score": None, "delta_pct": None, "drop_pct": None,
                            "relevant_drop": None, "critical_drop": None, "status": "unknown",
                            "source_updated_at": stamp(item["updated"])}]}
                else:
                    analysis = {"latest": None, "samples": [], "fresh": False,
                                "error": errors.get(source, "Sem dados")}
                if shared_latest is not None and series and item["updated"]:
                    clipped = {t: value for t, value in series.items() if t <= shared_latest}
                    analysis = analyze(clipped, min(item["updated"], shared_latest + UTC_INTERVAL), now)
                source_metrics[code] = analysis
                _save_samples(conn, source, code, analysis)
            metrics.update({(source, code): analysis for code, analysis in source_metrics.items()})
            missing = [code for code in TARGET_CODES if code not in item["series"]]
            detail = [errors[source]] if source in errors else []
            detail.extend(errors.get(f"{source}:{code}", f"{code}: série omitida") for code in missing)
            params = group_parameters(source)
            conn.execute("""INSERT INTO regional_collection
                (source,attempted_at,retrieved_at,source_updated_at,last_bucket,params_json,error)
                VALUES (?,?,?,?,?,?,?) ON CONFLICT(source) DO UPDATE SET
                attempted_at=excluded.attempted_at,retrieved_at=excluded.retrieved_at,
                source_updated_at=excluded.source_updated_at,last_bucket=excluded.last_bucket,
                params_json=excluded.params_json,error=excluded.error""",
                (source, stamp(now), stamp(now) if item["updated"] else None,
                 stamp(item["updated"]) if item["updated"] else None,
                 stamp(latest_for_source) if latest_for_source else None,
                 json.dumps(params), "; ".join(detail) or None))
        conn.execute("DELETE FROM regional_samples WHERE bucket_at < ?",
                     (stamp(now - timedelta(days=HISTORY_DAYS + 2)),))
    if shared_latest is None or now - (shared_latest + UTC_INTERVAL) > MAX_AGE:
        return []
    return _evaluate_alert(conn, shared_latest, metrics)


def record_error(conn, source, now, error):
    with conn:
        conn.execute("""INSERT INTO regional_collection(source,attempted_at,error)
            VALUES (?,?,?) ON CONFLICT(source) DO UPDATE SET
            attempted_at=excluded.attempted_at,error=excluded.error""",
            (source, stamp(now), str(error)))


def status(conn, now):
    collections = {row["source"]: row for row in conn.execute("SELECT * FROM regional_collection")}
    rows = {(row["source"], row["location"]): row for row in conn.execute("""
        SELECT s.* FROM regional_samples s JOIN (
            SELECT source,location,MAX(bucket_at) AS bucket_at FROM regional_samples
            GROUP BY source,location) latest
        USING(source,location,bucket_at)""")}
    locations, fresh_count, latest_times = [], 0, []
    for target in TARGETS:
        entry = dict(target)
        ready_sources = 0
        for source in SOURCES:
            sample = rows.get((source, target["code"]))
            collection = collections.get(source)
            recent = conn.execute("""SELECT bucket_at,status FROM regional_samples
                WHERE source=? AND location=? ORDER BY bucket_at DESC LIMIT ?""",
                (source, target["code"], PERSISTENCE_SAMPLES)).fetchall()
            persistent = is_persistent(recent)
            fresh = bool(sample and sample["status"] != "unknown"
                         and now - (date(sample["bucket_at"]) + UTC_INTERVAL) <= MAX_AGE
                         and collection and collection["source_updated_at"])
            if fresh:
                ready_sources += 1
                latest_times.append(date(sample["bucket_at"]) + UTC_INTERVAL)
            entry[source] = ({"bucket_at": sample["bucket_at"], "score": sample["score"],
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
        if ready_sources == len(SOURCES):
            fresh_count += 1
        locations.append(entry)
    state = conn.execute("SELECT active_episode_id FROM regional_alert_state WHERE id=1").fetchone()
    active = conn.execute("SELECT * FROM regional_episodes WHERE episode_id=?", (state[0],)).fetchone() if state[0] else None
    counts = conn.execute("""SELECT COUNT(*) AS total,
        COUNT(CASE WHEN n.acknowledged_at IS NULL THEN 1 END) AS pending
        FROM alert_notifications n WHERE n.source='region'""").fetchone()
    return {"locations": locations, "targets": len(TARGETS), "ready": fresh_count,
            "reference_at": stamp(min(latest_times)) if latest_times else None,
            "last_updated_at": min((row["source_updated_at"] for row in collections.values()
                                     if row["source_updated_at"]), default=None),
            "errors": {source: row["error"] for source, row in collections.items() if row["error"]},
            "episode": ({"id": active["episode_id"], "started_at": active["started_at"],
                         "last_seen_at": active["last_seen_at"], "level": active["level"],
                         "targets": json.loads(active["targets_json"]),
                         "sources": json.loads(active["sources_json"])} if active else None),
            "alerts": {"total": counts["total"], "pending": counts["pending"]}}
