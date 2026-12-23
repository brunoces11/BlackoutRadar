"""Cloudflare Radar traffic monitoring and interruption alerts.

All calculations and timestamps use UTC. Web Push uses pywebpush.
"""

from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import math
import os
import queue
import re
import signal
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, time as datetime_time, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import os_monitor
import continental_monitor
import country_monitor
import regional_monitor
import event_details
from push_notifications import PushNotifications, PushSettings
from notification_feed import notification_page
import web_push


UTC = timezone.utc
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent
BASE_URL = "https://api.cloudflare.com/client/v4"
SCHEMA_VERSION = 7
METHOD_VERSION = "RADAR_CONTINENTS_V1"
INCIDENCE_HISTORY_DAYS = 365
STOP = False


def utc_now() -> datetime:
    return datetime.now(UTC)


def stamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_date(value: str | None) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return result.astimezone(UTC) if result.tzinfo else None


def env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip("\"'")
    return values


def config_value(name: str, default: str | None = None) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    for path in (PROJECT / ".env", PROJECT / "env.txt", ROOT / ".env"):
        value = env_file(path).get(name)
        if value:
            return value
    return default


def config_int(name: str, default: int, minimum: int, maximum: int) -> int:
    value = int(config_value(name, str(default)))
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} deve estar entre {minimum} e {maximum}")
    return value


def path_setting(name: str, default: Path) -> Path:
    raw = config_value(name)
    if not raw:
        return default
    path = Path(raw)
    return path if path.is_absolute() else PROJECT / path


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS schema_meta (version INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS events (
            source TEXT NOT NULL, event_id TEXT NOT NULL, start_at TEXT,
            end_at TEXT, status TEXT, event_type TEXT, country_codes TEXT NOT NULL,
            linked_outage_id TEXT, payload_hash TEXT NOT NULL, raw_json TEXT NOT NULL,
            first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
            PRIMARY KEY (source, event_id)
        );
        CREATE INDEX IF NOT EXISTS events_start ON events(source, start_at);
        CREATE TABLE IF NOT EXISTS event_revisions (
            revision_id INTEGER PRIMARY KEY, source TEXT NOT NULL, event_id TEXT NOT NULL,
            observed_at TEXT NOT NULL, payload_hash TEXT NOT NULL, raw_json TEXT NOT NULL,
            FOREIGN KEY (source, event_id) REFERENCES events(source, event_id)
        );
        CREATE TABLE IF NOT EXISTS api_calls (
            call_id INTEGER PRIMARY KEY, endpoint TEXT NOT NULL, params_json TEXT NOT NULL,
            retrieved_at TEXT NOT NULL, http_status INTEGER, success INTEGER NOT NULL,
            error TEXT, row_count INTEGER
        );
        CREATE TABLE IF NOT EXISTS index_runs (
            run_id INTEGER PRIMARY KEY, calculated_at TEXT NOT NULL, reference_at TEXT,
            state TEXT NOT NULL, score REAL, components_json TEXT NOT NULL,
            coverage_json TEXT NOT NULL, method_version TEXT NOT NULL
        );
    """)
    versions = [row[0] for row in conn.execute("SELECT version FROM schema_meta")]
    if versions and versions not in ([1], [2], [3], [4], [5], [6], [SCHEMA_VERSION]):
        raise RuntimeError("Versao de schema desconhecida; banco preservado sem migracao")
    os_monitor.initialize(conn)
    continental_monitor.initialize(conn)
    country_monitor.initialize(conn)
    regional_monitor.initialize(conn)
    with conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS feature_votes (
            feature TEXT NOT NULL, email TEXT NOT NULL COLLATE NOCASE,
            created_at TEXT NOT NULL, PRIMARY KEY(feature,email))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS outage_alerts (
            outage_id TEXT PRIMARY KEY, start_at TEXT, location TEXT NOT NULL,
            alerted_at TEXT, acknowledged_at TEXT,
            is_simulation INTEGER NOT NULL DEFAULT 0
        )""")
        columns = {row[1] for row in conn.execute("PRAGMA table_info(outage_alerts)")}
        if "is_simulation" not in columns:
            conn.execute("ALTER TABLE outage_alerts ADD COLUMN is_simulation INTEGER NOT NULL DEFAULT 0")
        conn.execute("""CREATE TABLE IF NOT EXISTS alert_state (
            id INTEGER PRIMARY KEY CHECK(id=1), initialized INTEGER NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS anomaly_alert_state (
            id INTEGER PRIMARY KEY CHECK(id=1), initialized INTEGER NOT NULL DEFAULT 0
        )""")
        conn.execute("INSERT OR IGNORE INTO anomaly_alert_state(id,initialized) VALUES (1,0)")
        conn.execute("""CREATE TABLE IF NOT EXISTS alert_notifications (
            notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL CHECK(source IN ('outage','os','region','country','continent','anomaly')),
            event_key TEXT NOT NULL, level INTEGER NOT NULL,
            created_at TEXT NOT NULL, acknowledged_at TEXT,
            UNIQUE(source,event_key,level)
        )""")
        notification_schema = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='alert_notifications'"
        ).fetchone()[0]
        if any(f"'{source}'" not in notification_schema
               for source in ("region", "country", "continent", "anomaly")):
            conn.execute("ALTER TABLE alert_notifications RENAME TO alert_notifications_legacy")
            conn.execute("""CREATE TABLE alert_notifications (
                notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL CHECK(source IN ('outage','os','region','country','continent','anomaly')),
                event_key TEXT NOT NULL, level INTEGER NOT NULL,
                created_at TEXT NOT NULL, acknowledged_at TEXT,
                UNIQUE(source,event_key,level)
            )""")
            conn.execute("""INSERT INTO alert_notifications
                (notification_id,source,event_key,level,created_at,acknowledged_at)
                SELECT notification_id,source,event_key,level,created_at,acknowledged_at
                FROM alert_notifications_legacy""")
            conn.execute("DROP TABLE alert_notifications_legacy")
        conn.execute("""INSERT OR IGNORE INTO alert_notifications
            (source,event_key,level,created_at,acknowledged_at)
            SELECT 'outage',outage_id,1,alerted_at,acknowledged_at FROM outage_alerts
            WHERE alerted_at IS NOT NULL ORDER BY alerted_at,rowid""")
        regional_monitor.migrate_groups(conn)
        PushSettings.initialize(conn)
        web_push.initialize(conn)
        if not versions:
            conn.execute("INSERT INTO schema_meta(version) VALUES (?)", (SCHEMA_VERSION,))
        elif versions != [SCHEMA_VERSION]:
            conn.execute("UPDATE schema_meta SET version=?", (SCHEMA_VERSION,))
        if not conn.execute("SELECT 1 FROM alert_state WHERE id=1").fetchone():
            conn.execute("""
                INSERT OR IGNORE INTO outage_alerts(outage_id,start_at,location)
                SELECT event_id,start_at,'Local não informado' FROM events
                WHERE source='outages' AND event_type='OUTAGE'
            """)
            existing = conn.execute("SELECT EXISTS(SELECT 1 FROM outage_alerts)").fetchone()[0]
            conn.execute("INSERT INTO alert_state(id,initialized) VALUES (1,?)", (existing,))
    return conn


class RadarError(Exception):
    pass


class BudgetError(RadarError):
    pass


class RadarClient:
    def __init__(self, token: str, conn: sqlite3.Connection, timeout: int, budget: int):
        self.token = token
        self.conn = conn
        self.timeout = timeout
        self.budget = budget
        self.used = 0
        self.external_used = 0

    def get(self, endpoint: str, params: list[tuple[str, str]]) -> dict:
        last_error = ""
        for attempt in range(3):
            if self.used >= self.budget:
                raise BudgetError("Orcamento de requisicoes esgotado")
            self.used += 1
            status = None
            try:
                url = BASE_URL + endpoint + "?" + urllib.parse.urlencode(params)
                request = urllib.request.Request(url, headers={
                    "Authorization": "Bearer " + self.token,
                    "Accept": "application/json",
                    "User-Agent": "internet-anomaly-radar/1.0",
                })
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    status = response.status
                    payload = json.load(response)
                if not isinstance(payload, dict) or payload.get("success") is not True:
                    raise RadarError("Resposta JSON sem success=true")
                result = payload.get("result")
                if not isinstance(result, dict):
                    raise RadarError("result ausente ou invalido")
                self._record(endpoint, params, status, True, None, None)
                return result
            except urllib.error.HTTPError as exc:
                status = exc.code
                last_error = f"HTTP {status}"
                retry_after = exc.headers.get("Retry-After")
                self._record(endpoint, params, status, False, last_error, None)
                if status == 429:
                    raise RadarError(f"HTTP 429; Retry-After={retry_after or 'nao informado'}") from None
                if status not in (500, 502, 503, 504) or attempt == 2:
                    raise RadarError(last_error) from None
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = type(exc).__name__
                self._record(endpoint, params, status, False, last_error, None)
                if attempt == 2:
                    raise RadarError(last_error) from None
            except (ValueError, RadarError) as exc:
                last_error = str(exc)
                self._record(endpoint, params, status, False, last_error, None)
                raise RadarError(last_error) from None
            time.sleep(min(2 ** attempt, 4))
        raise RadarError(last_error)

    def _record(self, endpoint, params, status, success, error, row_count):
        self.conn.execute(
            "INSERT INTO api_calls(endpoint,params_json,retrieved_at,http_status,success,error,row_count) "
            "VALUES (?,?,?,?,?,?,?)",
            (endpoint, json.dumps(params), stamp(utc_now()), status, int(success), error, row_count),
        )
        self.conn.commit()


def event_pages(client: RadarClient, source: str, start: datetime, end: datetime) -> list[dict]:
    endpoint, field = (
        ("/radar/traffic_anomalies", "trafficAnomalies") if source == "anomalies"
        else ("/radar/annotations/outages", "annotations")
    )
    rows: list[dict] = []
    ids: set[str] = set()
    limit = 200  # Validated with authenticated calls; not claimed to be an API maximum.
    first_page = None
    for page in range(30):
        params = [("dateStart", stamp(start)), ("dateEnd", stamp(end)),
                  ("limit", str(limit)), ("offset", str(page * limit))]
        result = client.get(endpoint, params)
        batch = result.get(field)
        if not isinstance(batch, list):
            raise RadarError(f"{source}: lista ausente")
        if page == 0:
            first_page = batch
        for item in batch:
            if not isinstance(item, dict):
                raise RadarError(f"{source}: registro invalido")
            event_id = item.get("uuid" if source == "anomalies" else "id")
            if not isinstance(event_id, str) or not event_id:
                raise RadarError(f"{source}: ID ausente")
            if parse_date(item.get("startDate")) is None:
                raise RadarError(f"{source}: startDate invalido")
            if item.get("endDate") is not None and parse_date(item.get("endDate")) is None:
                raise RadarError(f"{source}: endDate invalido")
            if (item.get("endDate") is not None
                    and parse_date(item["endDate"]) < parse_date(item["startDate"])):
                raise RadarError(f"{source}: endDate anterior a startDate")
            if source == "anomalies" and item.get("status") not in {"UNVERIFIED", "TP", "VERIFIED"}:
                raise RadarError("anomalies: status novo ou desconhecido")
            if event_id in ids:
                raise RadarError(f"{source}: ID duplicado entre paginas")
            ids.add(event_id)
            rows.append(item)
        if len(batch) < limit:
            # Confirm that the page was not silently truncated.
            check = client.get(endpoint, [("dateStart", stamp(start)), ("dateEnd", stamp(end)),
                                          ("limit", str(limit)),
                                          ("offset", str(page * limit + len(batch)))])
            if check.get(field) != []:
                raise RadarError(f"{source}: paginacao nao confirmada")
            repeated = client.get(endpoint, [("dateStart", stamp(start)),
                                             ("dateEnd", stamp(end)),
                                             ("limit", str(limit)), ("offset", "0")])
            if repeated.get(field) != first_page:
                raise RadarError(f"{source}: primeira pagina mudou durante a coleta")
            return rows
    raise RadarError(f"{source}: limite local de paginas atingido")


def countries(source: str, item: dict) -> list[str]:
    if source == "anomalies":
        details = item.get("locationDetails") if item.get("type") == "LOCATION" else None
        code = details.get("code") if isinstance(details, dict) else None
        return [code] if isinstance(code, str) and len(code) == 2 else []
    return sorted({code for code in (item.get("locations") or [])
                   if isinstance(code, str) and len(code) == 2})


def candidate_countries(source: str, item: dict) -> list[str]:
    """ASN home countries guide queries; they do not prove geographic impact."""
    codes = set(countries(source, item))
    details = item.get("asnDetails") if source == "anomalies" else None
    asns = [details] if isinstance(details, dict) else item.get("asnsDetails") or []
    for asn in asns:
        location = asn.get("location") if isinstance(asn, dict) else None
        code = location.get("code") if isinstance(location, dict) else None
        if isinstance(code, str) and len(code) == 2:
            codes.add(code)
    return sorted(codes)


def save_events(conn: sqlite3.Connection, source: str, rows: list[dict]) -> list[str]:
    observed = stamp(utc_now())
    new_ids = []
    with conn:
        for item in rows:
            event_id = item["uuid" if source == "anomalies" else "id"]
            raw = json.dumps(item, sort_keys=True, separators=(",", ":"))
            digest = hashlib.sha256(raw.encode()).hexdigest()
            previous = conn.execute(
                "SELECT payload_hash FROM events WHERE source=? AND event_id=?", (source, event_id)
            ).fetchone()
            if previous is None:
                new_ids.append(event_id)
            conn.execute("""
                INSERT INTO events(source,event_id,start_at,end_at,status,event_type,country_codes,
                    linked_outage_id,payload_hash,raw_json,first_seen_at,last_seen_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(source,event_id) DO UPDATE SET
                    start_at=excluded.start_at,end_at=excluded.end_at,status=excluded.status,
                    event_type=excluded.event_type,country_codes=excluded.country_codes,
                    linked_outage_id=excluded.linked_outage_id,payload_hash=excluded.payload_hash,
                    raw_json=excluded.raw_json,last_seen_at=excluded.last_seen_at
            """, (source, event_id, item.get("startDate"), item.get("endDate"),
                  item.get("status"), item.get("type") or item.get("eventType"),
                  json.dumps(countries(source, item)), item.get("outageId"),
                  digest, raw, observed, observed))
            if previous is None or previous["payload_hash"] != digest:
                conn.execute(
                    "INSERT INTO event_revisions(source,event_id,observed_at,payload_hash,raw_json) "
                    "VALUES (?,?,?,?,?)", (source, event_id, observed, digest, raw)
                )
    return new_ids


def record_anomaly_alerts(conn: sqlite3.Connection, event_ids: list[str]) -> list[int]:
    """Alert on newly observed traffic anomalies without replaying old history."""
    observed = stamp(utc_now())
    created = []
    with conn:
        state = conn.execute("SELECT initialized FROM anomaly_alert_state WHERE id=1").fetchone()
        if not state or not state[0]:
            conn.execute("UPDATE anomaly_alert_state SET initialized=1 WHERE id=1")
            return []
        for event_id in sorted(set(event_ids)):
            cursor = conn.execute("""INSERT OR IGNORE INTO alert_notifications
                (source,event_key,level,created_at) VALUES ('anomaly',?,1,?)""",
                (event_id, observed))
            if cursor.rowcount:
                created.append(cursor.lastrowid)
    return created


def backfill_events(client: RadarClient, start: datetime, end: datetime) -> dict:
    """Import source history without creating retroactive notifications or alert counts."""
    if not start < end or end - start > 366 * DAY:
        raise ValueError("Janela historica invalida")
    report = {"start": stamp(start), "end": stamp(end), "sources": {}}
    for source in ("outages", "anomalies"):
        rows = event_pages(client, source, start, end)
        if source == "outages":
            rows = [item for item in rows if item.get("eventType") == "OUTAGE"]
        before = client.conn.execute("SELECT COUNT(*) FROM events WHERE source=?", (source,)).fetchone()[0]
        save_events(client.conn, source, rows)
        after = client.conn.execute("SELECT COUNT(*) FROM events WHERE source=?", (source,)).fetchone()[0]
        report["sources"][source] = {"received": len(rows), "added": after - before}
    return report


def outage_location(item: dict) -> str:
    for key in ("locationsDetails", "geoIds"):
        details = item.get(key) or []
        for location in ([details] if isinstance(details, dict) else details):
            if isinstance(location, dict):
                name = location.get("name") or location.get("code")
            else:
                name = location
            if isinstance(name, str) and name:
                return name
    codes = countries("outages", item)
    return ", ".join(codes) if codes else "Local não informado"


def record_outage_alerts(conn: sqlite3.Connection, outages: list[dict],
                         simulation: bool = False) -> list[int]:
    """Register each unique outage; the first successful collection is a baseline."""
    observed = stamp(utc_now())
    new_ids = []
    with conn:
        initialized = conn.execute("SELECT initialized FROM alert_state WHERE id=1").fetchone()[0]
        for item in sorted(outages, key=lambda item: (item.get("startDate") or "", item["id"])):
            event_id = item["id"]
            cursor = conn.execute("""
                INSERT OR IGNORE INTO outage_alerts
                    (outage_id,start_at,location,alerted_at,is_simulation)
                VALUES (?,?,?,?,?)
            """, (event_id, item.get("startDate"), outage_location(item),
                  observed if initialized else None, int(simulation)))
            if initialized and cursor.rowcount:
                notification = conn.execute("""INSERT INTO alert_notifications
                    (source,event_key,level,created_at) VALUES ('outage',?,1,?)""",
                    (event_id, observed)).lastrowid
                new_ids.append(notification)
        if not initialized:
            conn.execute("UPDATE alert_state SET initialized=1 WHERE id=1")
    return new_ids


def alert_counts(conn: sqlite3.Connection) -> dict:
    row = conn.execute("""
        SELECT COUNT(CASE WHEN alerted_at IS NOT NULL THEN 1 END) AS total,
               COUNT(CASE WHEN alerted_at IS NOT NULL AND acknowledged_at IS NULL THEN 1 END)
                   AS pending,
               COUNT(CASE WHEN is_simulation=1 AND alerted_at IS NOT NULL
                   AND acknowledged_at IS NULL THEN 1 END) AS simulation_pending
        FROM outage_alerts
    """).fetchone()
    return {"total": row["total"], "pending": row["pending"],
            "simulation_pending": row["simulation_pending"]}


def pending_alerts(conn: sqlite3.Connection) -> list[dict]:
    return [dict(row) for row in conn.execute("""
        SELECT o.outage_id,o.start_at,o.location,o.alerted_at,o.is_simulation,
               n.notification_id FROM outage_alerts o
        JOIN alert_notifications n ON n.source='outage' AND n.event_key=o.outage_id
        WHERE o.alerted_at IS NOT NULL AND o.acknowledged_at IS NULL
          AND n.acknowledged_at IS NULL ORDER BY n.notification_id
    """)]


def pending_notifications(conn: sqlite3.Connection) -> list[dict]:
    return [dict(row) for row in conn.execute("""SELECT * FROM alert_notifications
        WHERE acknowledged_at IS NULL ORDER BY notification_id""")]


def acknowledge_alerts(conn: sqlite3.Connection, source: str = "outage",
                       through_id: int | None = None, group_key: str | None = None) -> int:
    if source not in ("outage", "os", "region", "country", "continent", "anomaly", "signal"):
        raise ValueError("Fonte de alerta invalida")
    with conn:
        observed = stamp(utc_now())
        through_id = through_id if through_id is not None else 2**63 - 1
        if not 0 <= through_id <= 2**63 - 1:
            raise ValueError("Limite de notificacao invalido")
        if group_key is not None:
            if source != "region" or group_key not in (*regional_monitor.GROUPS, "legacy"):
                raise ValueError("Grupo regional invalido")
            return conn.execute("""UPDATE alert_notifications SET acknowledged_at=?
                WHERE source='region' AND acknowledged_at IS NULL AND notification_id<=?
                AND event_key IN (SELECT CAST(episode_id AS TEXT) FROM regional_episodes WHERE group_key=?)""",
                (observed, through_id, group_key)).rowcount
        sources = ("country", "continent", "anomaly") if source == "signal" else (source,)
        if "outage" in sources:
            conn.execute("""UPDATE outage_alerts SET acknowledged_at=?
                WHERE alerted_at IS NOT NULL AND acknowledged_at IS NULL AND outage_id IN (
                    SELECT event_key FROM alert_notifications WHERE source='outage'
                    AND acknowledged_at IS NULL AND notification_id<=?)""", (observed, through_id))
        placeholders = ",".join("?" for _ in sources)
        cursor = conn.execute(f"""UPDATE alert_notifications SET acknowledged_at=?
            WHERE source IN ({placeholders}) AND acknowledged_at IS NULL AND notification_id<=?""",
            (observed, *sources, through_id))
    return cursor.rowcount


class AlertSound:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.queue: queue.Queue[list[int] | None] = queue.Queue()
        self.stopped = threading.Event()
        self.last_beep_end = 0.0
        self.announced: set[int] = set()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self.thread.start()

    def notify(self, ids: list[int]) -> None:
        if ids:
            self.queue.put(ids)

    def stop(self) -> None:
        self.stopped.set()
        self.queue.put(None)
        self.thread.join(timeout=2)

    def _run(self) -> None:
        try:
            import winsound
        except ImportError:
            logging.error("Audio indisponivel: winsound requer Windows")
            return
        # One audio owner per database and Windows session, including manual launches.
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)
        kernel.CreateMutexW.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
        kernel.ReleaseMutex.argtypes = (ctypes.c_void_p,)
        kernel.CloseHandle.argtypes = (ctypes.c_void_p,)
        key = hashlib.sha256(str(self.db_path.resolve()).casefold().encode()).hexdigest()[:24]
        handle = kernel.CreateMutexW(None, False, "Local\\InternetRadarAudio_" + key)
        if not handle:
            logging.error("Falha ao reservar a sessao de audio: %s", ctypes.get_last_error())
            return
        acquired = False
        try:
            while not self.stopped.is_set():
                result = kernel.WaitForSingleObject(handle, 0)
                if result in (0, 0x80):
                    acquired = True
                    self._run_player(winsound)
                    break
                if result != 0x102:
                    logging.error("Falha no mutex de audio: %s", result)
                    break
                self.stopped.wait(1)
        finally:
            if acquired:
                kernel.ReleaseMutex(handle)
            kernel.CloseHandle(handle)

    def _run_player(self, winsound) -> None:
        with closing(sqlite3.connect(self.db_path, timeout=10)) as conn:
            conn.row_factory = sqlite3.Row
            next_replay = time.monotonic() + 60
            while not self.stopped.is_set():
                try:
                    ids = self.queue.get(timeout=max(0, next_replay - time.monotonic()))
                except queue.Empty:
                    ids = None
                if self.stopped.is_set():
                    break
                if ids:
                    self._play_pending(conn, ids, winsound, only_new=True)
                if time.monotonic() >= next_replay:
                    try:
                        pending = [row["notification_id"] for row in pending_notifications(conn)]
                        self._play_pending(conn, pending, winsound)
                    except sqlite3.Error:
                        logging.exception("Falha ao consultar alertas para o apito")
                    next_replay += 60
                    if next_replay <= time.monotonic():
                        # A long queue must not create overlapping or catch-up replay loops.
                        next_replay = time.monotonic() + 60

    def _play_pending(self, conn: sqlite3.Connection, ids: list[int], winsound,
                      only_new: bool = False) -> None:
        for event_id in sorted(set(ids)):
            if self.stopped.is_set():
                break
            if only_new and event_id in self.announced:
                continue
            try:
                gap = max(0.0, self.last_beep_end + 0.5 - time.monotonic())
                if self.stopped.wait(gap):
                    break
                pending = conn.execute("""
                    SELECT source,level FROM alert_notifications WHERE notification_id=?
                    AND acknowledged_at IS NULL
                """, (event_id,)).fetchone()
                if not pending:
                    continue
                name = ("apito_04_subida.wav" if pending["source"] == "outage" else
                        "apito_09_harmonico.wav" if pending["level"] == 2 else "apito_03_grave.wav")
                sound_path = ROOT / "sounds" / name
                if not sound_path.is_file():
                    raise OSError("Arquivo de som ausente: " + name)
                winsound.PlaySound(str(sound_path), winsound.SND_FILENAME | winsound.SND_NODEFAULT)
                self.last_beep_end = time.monotonic()
                self.announced.add(event_id)
                logging.info("Som %s emitido para notificacao %s", name, event_id)
            except (OSError, RuntimeError, sqlite3.Error):
                logging.exception("Falha ao tocar notificacao %s", event_id)
                continue


def event_metrics(anomalies: list[dict], outages: list[dict], end: datetime,
                  *, active_at: datetime | None = None) -> dict:
    start = end - DAY
    new_anomalies = [item for item in anomalies if (date := parse_date(item.get("startDate")))
                     and start <= date < end]
    geographic = {code for item in new_anomalies for code in countries("anomalies", item)}
    # Event status follows the latest poll, independently of delayed traffic charts.
    active_at = end if active_at is None else active_at
    def is_active(item):
        begin = parse_date(item.get("startDate"))
        if begin is None or begin > active_at:
            return False
        if item.get("endDate") is None:
            return True
        finish = parse_date(item["endDate"])
        return finish is not None and active_at < finish
    active_outages = [item for item in outages
                      if item.get("eventType") == "OUTAGE" and is_active(item)]
    outage_ids = {item.get("id") for item in active_outages}
    active_anomalies = [item for item in anomalies
                        if is_active(item) and item.get("outageId") not in outage_ids]
    active_by_country: dict[str, int] = {}
    for source, items in (("outages", active_outages), ("anomalies", active_anomalies)):
        for item in items:
            for code in countries(source, item):
                active_by_country[code] = active_by_country.get(code, 0) + 1
    return {"new": len(new_anomalies), "countries": len(geographic),
            "active": len(active_outages) + len(active_anomalies),
            "active_outages": len(active_outages),
            "active_by_country": active_by_country}


def display_time(value: datetime, tz_name: str) -> str:
    try:
        return value.astimezone(ZoneInfo(tz_name)).isoformat(timespec="minutes")
    except ZoneInfoNotFoundError:
        return stamp(value) + " (fuso configurado indisponivel)"


def diagnostic_report(conn: sqlite3.Connection, first_call_id: int,
                      requested_start: datetime | None, requested_end: datetime,
                      reference: datetime | None, anomalies: list[dict] | None,
                      annotations: list[dict] | None) -> dict:
    """Report observed capabilities without inferring retention from empty ranges."""
    calls = conn.execute(
        "SELECT endpoint,http_status,success FROM api_calls WHERE call_id>? ORDER BY call_id",
        (first_call_id,),
    ).fetchall()
    endpoints = {}
    for label, path, rows in (
        ("traffic_anomalies", "/radar/traffic_anomalies", anomalies),
        ("internet_outages", "/radar/annotations/outages", annotations),
    ):
        observed = [row for row in calls if row["endpoint"] == path]
        dates = [parse_date(row.get("startDate")) for row in (rows or [])]
        dates = [date for date in dates if date is not None]
        endpoints[label] = {
            "status": "SUPPORTED" if rows is not None else (
                "UNSUPPORTED" if any(row["http_status"] in (401, 403) for row in observed)
                else "NOT_VALIDATED"),
            "http_statuses": sorted({row["http_status"] for row in observed
                                     if row["http_status"] is not None}),
            "records": len(rows) if rows is not None else None,
            "oldest_record_at": stamp(min(dates)) if dates else None,
            "latest_record_at": stamp(max(dates)) if dates else None,
            "fields_observed": sorted({key for row in (rows or []) for key in row}),
            "pagination": ("SUPPORTED" if len(rows) > 200 else "PARTIALLY_SUPPORTED")
            if rows is not None else "NOT_VALIDATED",
            "historical_retention": "NOT_VALIDATED",
        }
    for source in continental_monitor.SOURCES:
        observed = [row for row in calls if row["endpoint"] == f"/radar/{source}/timeseries"]
        rows = conn.execute("SELECT response_json,error FROM continental_series WHERE source=?", (source,)).fetchall()
        valid = [row for row in rows if row["response_json"] and not row["error"]]
        meta = json.loads(valid[0]["response_json"]).get("meta", {}) if valid else {}
        endpoints[source + "_timeseries"] = {
            "status": "SUPPORTED" if len(valid) == len(continental_monitor.CONTINENTS) else
                      "PARTIALLY_SUPPORTED" if valid else "NOT_VALIDATED",
            "http_statuses": sorted({row["http_status"] for row in observed if row["http_status"] is not None}),
            "continents_validated": len(valid),
            "aggregation_interval": meta.get("aggInterval"),
            "normalization": meta.get("normalization"), "units": meta.get("units"),
            "source_last_updated_at": meta.get("lastUpdated"),
            "historical_retention": "NOT_VALIDATED",
        }
    return {
        "authentication": "SUPPORTED" if any(row["success"] for row in calls) else (
            "UNSUPPORTED" if any(row["http_status"] in (401, 403) for row in calls)
            else "NOT_VALIDATED"),
        "requested_start_at": stamp(requested_start) if requested_start else None,
        "requested_end_at": stamp(requested_end),
        "reference_at": stamp(reference) if reference else None,
        "endpoints": endpoints,
        "limitation": "A janela consultada nao comprova retencao total nem ausencia de eventos fora da cobertura.",
    }


def run_cycle(conn: sqlite3.Connection, token: str, args, sound: AlertSound | None = None) -> bool:
    started = utc_now()
    client = RadarClient(token, conn, args.timeout, args.request_budget)
    first_call_id = conn.execute("SELECT COALESCE(MAX(call_id), 0) FROM api_calls").fetchone()[0]
    first_run = not conn.execute("SELECT 1 FROM index_runs WHERE method_version=? LIMIT 1", (METHOD_VERSION,)).fetchone()
    start = started - 93 * DAY
    anomalies, annotations, outages = None, None, []
    errors = []
    try:
        annotations = event_pages(client, "outages", start, started)
        outages = [item for item in annotations if item.get("eventType") == "OUTAGE"]
        save_events(conn, "outages", outages)
        new_ids = record_outage_alerts(conn, outages)
        if new_ids and sound:
            sound.notify(new_ids)
    except (RadarError, ValueError, sqlite3.Error) as exc:
        errors.append("Outages: " + str(exc))
        logging.warning("Outages indisponivel: %s", exc)
    try:
        os_ids = os_monitor.collect(client, started)
        if os_ids and sound:
            sound.notify(os_ids)
    except (RadarError, ValueError, sqlite3.Error) as exc:
        os_monitor.record_error(conn, started, str(exc))
        errors.append("OS: " + str(exc))
        logging.warning("Monitoramento OS indisponivel: %s", exc)
    try:
        anomalies = event_pages(client, "anomalies", start, started)
        new_anomalies = save_events(conn, "anomalies", anomalies)
        anomaly_ids = record_anomaly_alerts(conn, new_anomalies)
        if anomaly_ids and sound:
            sound.notify(anomaly_ids)
    except (RadarError, ValueError, sqlite3.Error) as exc:
        errors.append("Anomalias: " + str(exc))
        logging.warning("Anomalias indisponiveis: %s", exc)
    for source in continental_monitor.SOURCES:
        for code, _, _ in continental_monitor.CONTINENTS:
            try:
                continental_monitor.collect_series(client, source, code, started)
                continent_ids = continental_monitor.record_alert(conn, source, code, started)
                if continent_ids and sound:
                    sound.notify(continent_ids)
            except (RadarError, ValueError, sqlite3.Error) as exc:
                continental_monitor.record_error(conn, source, code, started, exc)
                errors.append(f"{source} {code}: {exc}")
                logging.warning("Continentes %s %s: %s", source, code, exc)
    coverage = continental_monitor.summary(conn, utc_now(), args.interval)
    reference = parse_date(coverage.pop("reference_at"))
    try:
        region_ids = regional_monitor.collect(
            client, started, RadarError, bgp_fetcher=regional_monitor.fetch_ripe_country)
        if region_ids and sound:
            sound.notify(region_ids)
    except (RadarError, ValueError, sqlite3.Error) as exc:
        for source in regional_monitor.REGIONAL_SOURCES:
            regional_monitor.record_error(conn, source, started, exc)
        logging.warning("Radar regional indisponível: %s", exc)
    try:
        regional = regional_monitor.status(conn, utc_now())
    except sqlite3.Error as exc:
        logging.warning("Status do radar regional indisponível: %s", exc)
        regional = {"ready": 0, "targets": len(regional_monitor.TARGETS),
                    "feeds": len(regional_monitor.REGIONAL_SOURCES),
                    "alerts": {"pending": 0}}
    # The country panel has its own coverage and must not invalidate existing monitors.
    try:
        country_ids = country_monitor.collect(client, started, reference, RadarError)
        if country_ids and sound:
            sound.notify(country_ids)
    except (RadarError, ValueError, sqlite3.Error) as exc:
        country_monitor.record_error(conn, started, exc)
        logging.warning("Países indisponíveis: %s", exc)
    external_requests = getattr(client, "external_used", 0)
    if not isinstance(external_requests, int):
        external_requests = 0
    complete = len(coverage["regions_complete"]) == len(continental_monitor.CONTINENTS)
    state = "OK" if complete and not errors else "PARCIAL" if any(
        source["ready"] for source in coverage["sources"].values()) else "INDISPONIVEL"
    coverage.update({"errors": errors, "outages_available": annotations is not None,
                     "anomalies_collected": len(anomalies) if anomalies is not None else None,
                     "outages_collected": len(outages) if annotations is not None else None,
                     "observation_age_minutes": round((started - reference).total_seconds() / 60, 1) if reference else None,
                     "regional_ready": regional["ready"], "regional_targets": regional["targets"],
                     "regional_alerts_pending": regional["alerts"]["pending"],
                     "requests_used": client.used,
                     "regional_external_requests": external_requests,
                     "cycle_duration_seconds": round((utc_now() - started).total_seconds(), 1)})
    events = event_metrics(anomalies or [], outages, reference or started, active_at=started)
    if anomalies is None:
        events.update(new=None, countries=None)
    if anomalies is None or annotations is None:
        events.update(active=None, active_outages=None, active_by_country={})
    components = {"events_24h": events}
    if first_run or args.diagnose:
        report = diagnostic_report(conn, first_call_id, start, started, reference, anomalies, annotations)
        coverage["diagnostic"] = report
        print("Diagnostico:", json.dumps(report, ensure_ascii=False, sort_keys=True))
    # Preserve existing history/schema; the retired index is never calculated or exposed.
    with conn:
        conn.execute("""INSERT INTO index_runs(calculated_at,reference_at,state,score,components_json,
            coverage_json,method_version) VALUES (?,?,?,NULL,?,?,?)""",
            (stamp(started), stamp(reference) if reference else None, state,
             json.dumps(components), json.dumps(coverage), METHOD_VERSION))
    logging.info("Ciclo concluido: estado=%s referencia=%s requisicoes=%s erros=%s",
                 state, stamp(reference) if reference else "indisponivel", client.used, len(errors))
    print(f"Coleta {state} | referencia {display_time(reference, args.display_timezone) if reference else 'indisponivel'}")
    print("Cobertura:", json.dumps(coverage, ensure_ascii=False, sort_keys=True))
    return state != "INDISPONIVEL"


def stop_signal(_signal, _frame):
    global STOP
    STOP = True


def dashboard_status(conn: sqlite3.Connection, interval: int, tz_name: str) -> dict:
    row = conn.execute(
        "SELECT calculated_at,reference_at,state,components_json,coverage_json "
        "FROM index_runs ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    totals = dict(conn.execute(
        "SELECT source,COUNT(*) FROM events GROUP BY source"
    ).fetchall())
    alerts = alert_counts(conn)
    alerts["pending_items"] = pending_alerts(conn)
    signal_alerts = conn.execute("""SELECT COUNT(*) FROM alert_notifications
        WHERE source IN ('country','continent','anomaly') AND acknowledged_at IS NULL""").fetchone()[0]
    operating_systems = os_monitor.status(conn, utc_now(), interval)
    if row is None:
        return {"last_run": None, "totals": totals, "interval_seconds": interval,
                "timezone": tz_name, "alerts": alerts, "signal_alerts_pending": signal_alerts,
                "os": operating_systems}
    return {"last_run": {
        "calculated_at": row["calculated_at"], "reference_at": row["reference_at"],
        "state": row["state"],
        "components": json.loads(row["components_json"]),
        "coverage": json.loads(row["coverage_json"]),
    }, "totals": totals, "alerts": alerts, "signal_alerts_pending": signal_alerts,
        "os": operating_systems,
        "interval_seconds": interval, "timezone": tz_name,
        "server_time": stamp(utc_now())}


def dashboard_timeline(conn: sqlite3.Connection, days: int, tz_name: str,
                       hourly_history: bool = False) -> dict:
    if days == 1 or hourly_history:
        last_hour = utc_now().replace(minute=0, second=0, microsecond=0)
        count = INCIDENCE_HISTORY_DAYS * 24 if hourly_history else 24
        buckets = [last_hour - (count - 1 - index) * HOUR for index in range(count)]
        first = buckets[0]
        key = lambda value: value.replace(minute=0, second=0, microsecond=0)
        labels = [value.astimezone(ZoneInfo(tz_name)).strftime("%d/%m/%y %Hh" if hourly_history else "%d/%m %Hh")
                  for value in buckets]
    else:
        zone = ZoneInfo(tz_name)
        today = utc_now().astimezone(zone).date()
        buckets = [today - timedelta(days=days - 1 - index) for index in range(days)]
        first = datetime.combine(buckets[0], datetime_time.min, zone).astimezone(UTC)
        key = lambda value: value.astimezone(zone).date()
        labels = [value.strftime("%d/%m/%y" if days >= 365 else "%d/%m") for value in buckets]
    counts = {bucket: {"anomalies": 0, "outages": 0} for bucket in buckets}
    for row in conn.execute(
        "SELECT source,start_at FROM events WHERE start_at>=? AND source IN ('anomalies','outages')",
        (stamp(first),),
    ):
        value = parse_date(row["start_at"])
        bucket = key(value) if value else None
        if bucket in counts:
            counts[bucket][row["source"]] += 1
    return {"days": days, "labels": labels, "buckets": [value.isoformat() for value in buckets],
            "anomalies": [counts[bucket]["anomalies"] for bucket in buckets],
            "outages": [counts[bucket]["outages"] for bucket in buckets]}


def dashboard_runs(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT calculated_at,reference_at,state,coverage_json "
        "FROM index_runs ORDER BY run_id DESC LIMIT 20"
    ).fetchall()
    result = []
    for row in rows:
        coverage = json.loads(row["coverage_json"])
        result.append({"calculated_at": row["calculated_at"],
                       "reference_at": row["reference_at"], "state": row["state"],
                       "requests": (coverage.get("requests_used") or 0)
                                   + (coverage.get("regional_external_requests") or 0),
                       "errors": coverage.get("errors", []),
                       "regions": coverage.get("regions_complete", [])})
    return result


def dashboard_handler(db_path: Path, interval: int, tz_name: str,
                      sound: AlertSound | None = None, push_settings: PushSettings | None = None,
                      web_push_service=None):
    push_settings = push_settings or PushSettings(db_path, config_value)
    web_push_service = web_push_service or web_push.WebPushService(db_path, config_value)

    class Handler(BaseHTTPRequestHandler):
        def _browser_post_allowed(self):
            public_url = config_value("RADAR_PUBLIC_URL")
            expected = {public_url.rstrip("/")} if public_url else {
                f"http://127.0.0.1:{self.server.server_port}",
                f"http://localhost:{self.server.server_port}",
            }
            return (self.headers.get("Origin") in expected
                    and self.headers.get("X-Requested-With") == "blackout-radar")

        def _push_post(self):
            if not self._browser_post_allowed():
                return self._error(403, "Requisição não autorizada")
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 8192 or self.headers.get_content_type() != "application/json":
                    return self._error(400, "Inscrição inválida")
                self.connection.settimeout(10)
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Inscrição inválida")
                token = data.get("token")
                if self.path == "/api/push/subscribe":
                    payload = web_push_service.subscribe(token, data.get("subscription"))
                elif self.path == "/api/push/unsubscribe":
                    payload = web_push_service.unsubscribe(token)
                else:
                    payload = web_push_service.test(token)
                self._json(200, payload)
            except web_push.TestRateLimitError:
                self._error(429, "Aguarde 30 segundos entre testes neste dispositivo.")
            except (ValueError, TypeError):
                self._error(400, "Inscrição inválida. Reative as notificações neste dispositivo.")
            except (OSError, sqlite3.Error):
                self._error(503, "Notificações temporariamente indisponíveis")

        def _local_admin(self):
            port = self.server.server_port
            return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _admin_post(self):
            if not self._local_admin() or self.headers.get("X-Requested-With") != "internet-radar":
                return self._error(403, "Requisicao nao autorizada")
            try:
                if self.path == "/api/adm/notifications/test":
                    payload = push_settings.send_test()
                else:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 1024 or self.headers.get_content_type() != "application/json":
                        return self._error(400, "Configuracao invalida")
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict) or not isinstance(data.get("provider"), str):
                        return self._error(400, "Provedor invalido")
                    payload = push_settings.select(data["provider"])
                self._json(200, payload)
            except ValueError:
                self._error(400, "Provedor invalido ou credenciais ausentes no .env")
            except (OSError, sqlite3.Error):
                # Never expose provider response bodies, URLs, topics or keys.
                logging.warning("Falha na operacao de notificacoes administrativas")
                self._error(502, "Falha na operacao. Verifique as credenciais e a conexao com o provedor.")

        def do_POST(self):
            if self.path == "/api/votes/macos":
                if not self._browser_post_allowed():
                    return self._error(403, "Requisição não autorizada")
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 1024 or self.headers.get_content_type() != "application/json":
                        raise ValueError("Voto inválido")
                    self.connection.settimeout(10)
                    data = json.loads(self.rfile.read(size))
                    email = data.get("email") if isinstance(data, dict) else None
                    if not isinstance(email, str):
                        raise ValueError("E-mail inválido")
                    email = email.strip().lower()
                    if len(email) > 254 or not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,63}", email):
                        raise ValueError("E-mail inválido")
                    with closing(sqlite3.connect(db_path, timeout=10)) as conn, conn:
                        conn.execute("BEGIN IMMEDIATE")
                        existing = conn.execute("SELECT 1 FROM feature_votes WHERE feature='macos' AND email=?", (email,)).fetchone()
                        if not existing and conn.execute("SELECT COUNT(*) FROM feature_votes WHERE feature='macos'").fetchone()[0] >= 10000:
                            return self._error(503, "Votação temporariamente indisponível")
                        inserted = conn.execute("INSERT OR IGNORE INTO feature_votes(feature,email,created_at) VALUES ('macos',?,?)", (email, stamp(utc_now()))).rowcount
                        count = conn.execute("SELECT COUNT(*) FROM feature_votes WHERE feature='macos'").fetchone()[0]
                    return self._json(200, {"count": count, "created": bool(inserted)})
                except (ValueError, TypeError, json.JSONDecodeError):
                    return self._error(400, "Informe um e-mail válido")
                except (OSError, sqlite3.Error):
                    return self._error(503, "Votação temporariamente indisponível")
            if self.path in ("/api/push/subscribe", "/api/push/unsubscribe", "/api/push/test"):
                return self._push_post()
            if self.path in ("/api/adm/notifications", "/api/adm/notifications/test"):
                return self._admin_post()
            if self.path not in ("/api/alerts/acknowledge", "/api/alerts/os/acknowledge",
                                 "/api/alerts/region/acknowledge", "/api/alerts/region/asia_pacific/acknowledge",
                                 "/api/alerts/region/pacific_islands/acknowledge", "/api/alerts/region/legacy/acknowledge", "/api/alerts/signal/acknowledge",
                                 "/api/alerts/simulate"):
                return self._error(404, "Nao encontrado")
            if self.headers.get("X-Requested-With") != "internet-radar":
                return self._error(403, "Requisicao nao autorizada")
            try:
                if self.path == "/api/alerts/simulate":
                    item = json.loads((ROOT / "simulated_outage.json").read_text(encoding="utf-8"))
                    if not isinstance(item, dict) or item.get("eventType") != "OUTAGE" or item.get("id") != "SIMULATED-OUTAGE":
                        return self._error(400, "Arquivo de simulacao invalido")
                    item["id"] += "-" + uuid.uuid4().hex
                    item["startDate"] = stamp(utc_now())
                with closing(sqlite3.connect(db_path, timeout=10)) as conn:
                    conn.row_factory = sqlite3.Row
                    if self.path == "/api/alerts/simulate":
                        initialized = conn.execute("SELECT initialized FROM alert_state WHERE id=1").fetchone()[0]
                        if not initialized:
                            return self._error(409, "Aguarde a primeira coleta")
                        new_ids = record_outage_alerts(conn, [item], simulation=True)
                        payload = {"id": item["id"], "alerts": alert_counts(conn)}
                    else:
                        source = ("os" if self.path == "/api/alerts/os/acknowledge" else
                                  "region" if self.path.startswith("/api/alerts/region/") else
                                  "signal" if self.path == "/api/alerts/signal/acknowledge" else "outage")
                        through = self.headers.get("X-Alert-Through")
                        group = self.path.split("/")[4] if self.path in (
                            "/api/alerts/region/asia_pacific/acknowledge",
                            "/api/alerts/region/pacific_islands/acknowledge", "/api/alerts/region/legacy/acknowledge") else (
                            "asia_pacific" if source == "region" else None)
                        acknowledged = acknowledge_alerts(conn, source,
                            int(through) if through is not None else None, group)
                        payload = {"acknowledged": acknowledged}
                if self.path == "/api/alerts/simulate":
                    if sound is not None:
                        sound.notify(new_ids)
                    logging.info("Outage de teste disparado: %s", item["id"])
                else:
                    logging.info("Avisos de %s reconhecidos: %s", source, acknowledged)
                body = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except (OSError, sqlite3.Error, ValueError, TypeError):
                logging.exception("Falha na operacao de alertas")
                self._error(503, "Falha na operacao de alertas")

        def do_GET(self):
            parsed = urllib.parse.urlsplit(self.path)
            try:
                static = {"/i18n.js": ("i18n.js", "text/javascript; charset=utf-8"),
                          "/i18n-init.js": ("i18n-init.js", "text/javascript; charset=utf-8"),
                          "/icons/flag-brazil.svg": ("icons/flag-brazil.svg", "image/svg+xml"),
                          "/icons/flag-usa.svg": ("icons/flag-usa.svg", "image/svg+xml"),
                          "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
                          "/web_push.js": ("web_push.js", "text/javascript; charset=utf-8"),
                          "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
                          "/icons/radar-192.png": ("icons/radar-192.png", "image/png"),
                          "/icons/radar-512.png": ("icons/radar-512.png", "image/png")}
                if parsed.path == "/api/votes/macos":
                    with closing(sqlite3.connect(db_path, timeout=5)) as conn:
                        count = conn.execute("SELECT COUNT(*) FROM feature_votes WHERE feature='macos'").fetchone()[0]
                    return self._json(200, {"count": count})
                elif parsed.path == "/api/adm/votes":
                    if not self._local_admin() or self.client_address[0] not in ('127.0.0.1', '::1'):
                        return self._error(403, "Requisicao nao autorizada")
                    with closing(sqlite3.connect(db_path, timeout=5)) as conn:
                        rows = conn.execute("SELECT email,created_at FROM feature_votes WHERE feature='macos' ORDER BY created_at DESC").fetchall()
                    return self._json(200, {"votes": [{"email": row[0], "created_at": row[1]} for row in rows]})
                elif parsed.path == "/api/push/status":
                    return self._json(200, web_push_service.status())
                elif parsed.path == "/api/notifications/feed":
                    query = urllib.parse.parse_qs(parsed.query)
                    try:
                        after = int(query["after"][0]) if "after" in query else None
                        limit = int(query.get("limit", ["100"])[0])
                        with closing(sqlite3.connect(db_path, timeout=5)) as conn:
                            conn.row_factory = sqlite3.Row
                            conn.execute("BEGIN")
                            payload = notification_page(conn, after, limit)
                        return self._json(200, payload)
                    except ValueError:
                        return self._error(400, "Cursor ou limite inválido")
                elif parsed.path in ("/downloads/BlackoutRadar.exe", "/downloads/BlackoutRadar.exe.sha256"):
                    path = path_setting("RADAR_WINDOWS_CLIENT_PATH", ROOT / "downloads" / "BlackoutRadar.exe")
                    if not path.is_file():
                        return self._error(404, "Cliente Windows ainda não publicado")
                    body = path.read_bytes()
                    content_type = "application/octet-stream"
                    if parsed.path.endswith(".sha256"):
                        body = (hashlib.sha256(body).hexdigest() + "  BlackoutRadar.exe\n").encode()
                        content_type = "text/plain; charset=utf-8"
                    else:
                        self.send_response(200)
                        self.send_header("Content-Type", content_type)
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("Content-Disposition", 'attachment; filename="BlackoutRadar.exe"')
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.send_header("Cache-Control", "no-cache")
                        self.end_headers()
                        self.wfile.write(body)
                        return
                elif parsed.path in static:
                    filename, content_type = static[parsed.path]
                    body = (ROOT / filename).read_bytes()
                elif parsed.path == "/":
                    body = (ROOT / "dashboard.html").read_bytes()
                    content_type = "text/html; charset=utf-8"
                elif parsed.path in ("/adm", "/adm/", "/api/adm/notifications"):
                    if not self._local_admin():
                        return self._error(403, "Requisicao nao autorizada")
                    if parsed.path == "/api/adm/notifications":
                        return self._json(200, push_settings.status())
                    body = (ROOT / "adm.html").read_bytes()
                    content_type = "text/html; charset=utf-8"
                elif parsed.path == "/continental_charts.js":
                    body = (ROOT / "continental_charts.js").read_bytes()
                    content_type = "text/javascript; charset=utf-8"
                elif parsed.path == "/country_traffic.js":
                    body = (ROOT / "country_traffic.js").read_bytes()
                    content_type = "text/javascript; charset=utf-8"
                elif parsed.path == "/regional_radar.js":
                    body = (ROOT / "regional_radar.js").read_bytes()
                    content_type = "text/javascript; charset=utf-8"
                elif parsed.path == "/event_details.js":
                    body = (ROOT / "event_details.js").read_bytes()
                    content_type = "text/javascript; charset=utf-8"
                elif parsed.path == "/target-mode/target-mode.js":
                    body = (ROOT / "target-mode" / "target-mode.js").read_bytes()
                    content_type = "text/javascript; charset=utf-8"
                elif parsed.path == "/target-mode/target-mode.css":
                    body = (ROOT / "target-mode" / "target-mode.css").read_bytes()
                    content_type = "text/css; charset=utf-8"
                elif parsed.path in ("/api/status", "/api/timeline", "/api/runs", "/api/continents",
                                     "/api/events", "/api/countries", "/api/regional"):
                    with closing(sqlite3.connect(db_path, timeout=5)) as conn:
                        conn.row_factory = sqlite3.Row
                        conn.execute("PRAGMA query_only=ON")
                        conn.execute("BEGIN")  # Counts and items must share the same read snapshot.
                        if parsed.path == "/api/status":
                            payload = dashboard_status(conn, interval, tz_name)
                        elif parsed.path == "/api/runs":
                            payload = dashboard_runs(conn)
                        elif parsed.path == "/api/countries":
                            payload = country_monitor.status(conn, utc_now())
                            payload["timezone"] = tz_name
                        elif parsed.path == "/api/regional":
                            payload = regional_monitor.status(conn, utc_now())
                            payload["timezone"] = tz_name
                        elif parsed.path == "/api/events":
                            query = urllib.parse.parse_qs(parsed.query)
                            try:
                                payload = event_details.page(conn, query.get("kind", ["outage"])[0],
                                    int(query.get("offset", ["0"])[0]))
                            except ValueError:
                                return self._error(400, "Consulta de detalhes invalida")
                        else:
                            query = urllib.parse.parse_qs(parsed.query)
                            try:
                                days = int(query.get("days", ["30"])[0])
                                hours = int(query["hours"][0]) if parsed.path == "/api/continents" and "hours" in query else None
                            except ValueError:
                                return self._error(400, "Periodo invalido")
                            if parsed.path == "/api/continents":
                                if (hours is None and days not in continental_monitor.PERIODS
                                        or hours is not None and hours not in continental_monitor.PERIOD_HOURS):
                                    return self._error(400, "Periodo invalido")
                                payload = continental_monitor.status(conn, days, utc_now(), interval, hours=hours)
                                payload["timezone"] = tz_name
                            else:
                                if days not in (1, 7, 30, 90, 186, INCIDENCE_HISTORY_DAYS):
                                    return self._error(400, "Periodo invalido")
                                history = query.get("hourly_history", ["0"])
                                if history not in (["0"], ["1"]) or history == ["1"] and days != 1:
                                    return self._error(400, "Periodo invalido")
                                payload = dashboard_timeline(conn, days, tz_name, hourly_history=history == ["1"])
                    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                    content_type = "application/json; charset=utf-8"
                else:
                    return self._error(404, "Nao encontrado")
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'none'; "
                                 "script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                                 "connect-src 'self'; worker-src 'self'; manifest-src 'self'; img-src 'self' data:; "
                                 "base-uri 'none'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(body)
            except (OSError, sqlite3.Error, ValueError, ZoneInfoNotFoundError):
                logging.exception("Falha ao responder dashboard")
                self._error(503, "Dashboard indisponivel")

        def _error(self, status: int, message: str):
            self._json(status, {"error": message})

        def _json(self, status: int, payload: dict):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            pass

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor de trafego e interrupcoes do Cloudflare Radar")
    parser.add_argument("--once", action="store_true", help="Executa um ciclo e encerra")
    parser.add_argument("--backfill-days", type=int,
                        help="Importa de 1 a 366 dias de eventos sem emitir alertas retroativos e encerra")
    parser.add_argument("--backfill-continents", action="store_true",
                        help="Importa um ano dos índices horários de NetFlows e HTTP e encerra")
    parser.add_argument("--no-audio", action="store_true",
                        help="Executa monitoramento e dashboard sem tocar audio nesta sessao")
    parser.add_argument("--diagnose", action="store_true",
                        help="Exibe diagnostico das capacidades observadas neste ciclo")
    parser.add_argument("--interval", type=int, default=config_int("RADAR_INTERVAL_SECONDS", 900, 60, 86400))
    parser.add_argument("--timeout", type=int, default=config_int("RADAR_REQUEST_TIMEOUT_SECONDS", 30, 5, 120))
    parser.add_argument("--request-budget", type=int, default=config_int("RADAR_REQUEST_BUDGET", 48, 3, 200))
    parser.add_argument("--max-regions", type=int, help=argparse.SUPPRESS)  # Legacy launch compatibility.
    parser.add_argument("--display-timezone", default=config_value("RADAR_DISPLAY_TIMEZONE", "America/Sao_Paulo"))
    parser.add_argument("--dashboard-port", type=int,
                        default=config_int("RADAR_DASHBOARD_PORT", 8765, 1, 65535))
    args = parser.parse_args()
    if args.backfill_days is not None and not 1 <= args.backfill_days <= 366:
        parser.error("--backfill-days deve estar entre 1 e 366")
    token = config_value("CLOUDFLARE_API_TOKEN") or config_value("CLOUDFLARE_RADAR_API_TOKEN")
    if not token:
        print("Token ausente: configure CLOUDFLARE_API_TOKEN ou CLOUDFLARE_RADAR_API_TOKEN", file=sys.stderr)
        return 2
    log_path = path_setting("RADAR_LOG_PATH", ROOT / "logs" / "radar.log")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(handlers=[RotatingFileHandler(log_path, maxBytes=2_000_000,
                                                       backupCount=3, encoding="utf-8")],
                        level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    db_path = path_setting("RADAR_DATABASE_PATH", ROOT / "data" / "radar.sqlite3")
    conn = connect(db_path)
    if args.backfill_days is not None or args.backfill_continents:
        try:
            end = utc_now()
            client = RadarClient(token, conn, args.timeout, args.request_budget)
            report = {}
            if args.backfill_days is not None:
                report = backfill_events(client, end - args.backfill_days * DAY, end)
            if args.backfill_continents:
                report["continental_history"] = []
                for source in continental_monitor.SOURCES:
                    for code, _, _ in continental_monitor.CONTINENTS:
                        item = continental_monitor.backfill_series(client, source, code, end)
                        report["continental_history"].append(item)
                        print(json.dumps(item, ensure_ascii=False), flush=True)
            print(json.dumps(report, ensure_ascii=False), flush=True)
            return 0
        except (RadarError, ValueError, sqlite3.Error) as exc:
            logging.error("Importacao historica falhou: %s", exc)
            print("Importacao historica falhou: " + str(exc), file=sys.stderr)
            return 1
        finally:
            conn.close()
    push = None
    push_settings = PushSettings(db_path, config_value)
    browser_push = web_push.WebPushService(db_path, config_value)
    browser_push.start()
    try:
        push = PushNotifications(db_path, settings=push_settings)
        push.start()
        logging.info("Notificacoes push iniciadas")
    except (ValueError, sqlite3.Error, OSError):
        push = None
        logging.exception("Falha ao iniciar notificacoes push")
    signal.signal(signal.SIGINT, stop_signal)
    signal.signal(signal.SIGTERM, stop_signal)
    server = None
    sound = None
    if not args.once:
        if not args.no_audio:
            sound = AlertSound(db_path)
            sound.start()
        try:
            server = ThreadingHTTPServer(
                ("127.0.0.1", args.dashboard_port),
                dashboard_handler(db_path, args.interval, args.display_timezone, sound, push_settings, browser_push),
            )
            threading.Thread(target=server.serve_forever, daemon=True).start()
            print(f"Dashboard: http://127.0.0.1:{args.dashboard_port}", flush=True)
            logging.info("Dashboard iniciado em 127.0.0.1:%s", args.dashboard_port)
        except OSError as exc:
            logging.warning("Dashboard indisponivel: %s", exc)
            print(f"Dashboard indisponivel: {exc}", file=sys.stderr)
    try:
        while not STOP:
            cycle_started = time.time()
            successful = run_cycle(conn, token, args, sound)
            if args.once:
                return 0 if successful else 1
            if time.time() - cycle_started > args.interval:
                logging.warning("Ciclo excedeu o intervalo configurado")
            now = time.time()
            next_start = (math.floor(now / args.interval) + 1) * args.interval
            while not STOP and time.time() < next_start:
                time.sleep(min(1, next_start - time.time()))
    finally:
        browser_push.stop()
        if push is not None:
            push.stop()
        if sound is not None:
            sound.stop()
        if server is not None:
            server.shutdown()
            server.server_close()
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
