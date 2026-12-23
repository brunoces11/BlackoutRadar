import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.request import Request, urlopen

import notification_feed
import radar
import regional_monitor as rm
from push_notifications import PushNotifications


UTC = timezone.utc
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def stamp(value):
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def history_fixture(end, codes, *, grouped=True, source="http"):
    start = end - timedelta(days=30)
    times = [start + i * rm.UTC_INTERVAL for i in range(30 * 24 * 4)]
    raw = ["0.5"] * len(times)
    raw[-3:] = ["0.35"] * 3
    meta = {"normalization": "MIN0_MAX", "aggInterval": "FIFTEEN_MINUTES",
            "lastUpdated": stamp(end), "units": [{"name": "*", "value": rm.SOURCES[source]}],
            "dateRange": [{"startTime": stamp(start), "endTime": stamp(end)}]}
    if grouped:
        serie = {"timestamps": [stamp(t) for t in times]}
        serie.update({code: list(raw) for code in codes})
        return {"meta": meta, "serie_0": serie}
    return {"meta": meta, "serie_0": {"timestamps": [stamp(t) for t in times], "values": raw}}


def ripe_fixture(start, end, *, missing_bucket=None):
    last = end - rm.RIPE_INTERVAL
    intervals = []
    if missing_bucket is None:
        intervals.append({"starttime": stamp(start), "endtime": stamp(last)})
    else:
        intervals.extend((
            {"starttime": stamp(start), "endtime": stamp(missing_bucket - rm.RIPE_INTERVAL)},
            {"starttime": stamp(missing_bucket + rm.RIPE_INTERVAL), "endtime": stamp(last)},
        ))
    return {"status": "ok", "status_code": 200, "data": {
        "resolution": "5m", "query_starttime": stamp(start),
        "query_endtime": stamp(end - timedelta(seconds=1)),
        "stats": [{"timeline": intervals, "v4_prefixes_ris": 100,
                   "v6_prefixes_ris": 20, "asns_ris": 7}],
    }}


class FixtureClient:
    def __init__(self, conn, end, *, budget=48, used=0):
        self.conn, self.end = conn, end
        self.budget, self.used = budget, used
        self.calls = []
        self.group_codes = [code for code in rm.TARGET_CODES if code not in rm.FALLBACK_CODES]

    def get(self, endpoint, params):
        if self.used >= self.budget:
            raise radar.BudgetError("budget")
        self.used += 1
        self.calls.append((endpoint, params))
        source = "netflows" if "netflows" in endpoint else "http"
        if "timeseries_groups" in endpoint:
            return history_fixture(self.end, self.group_codes, source=source)
        return history_fixture(self.end, [dict(params)["location"]], grouped=False, source=source)


class RegionalMonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "radar.sqlite3"
        self.conn = radar.connect(self.path)

    def tearDown(self):
        self.conn.close()
        self.temp.cleanup()

    def test_target_set_and_api_parameters_are_fixed_and_small(self):
        self.assertEqual(len(rm.TARGETS), 11)
        self.assertEqual(rm.FALLBACK_CODES, ("WS", "KI"))
        self.assertEqual(dict(rm.group_parameters("http"))["aggInterval"], "15m")
        self.assertEqual(dict(rm.group_parameters("http"))["dateRange"], "30d")
        self.assertEqual(dict(rm.group_parameters("http"))["botClass"], "LIKELY_HUMAN")
        self.assertEqual(dict(rm.group_parameters("netflows"))["product"], "ALL")
        with self.assertRaises(ValueError):
            rm.direct_parameters("http", "CN")

    def test_existing_regional_database_migrates_alert_type_without_losing_episodes(self):
        path = Path(self.temp.name) / "legacy-regional.sqlite3"
        with closing(sqlite3.connect(path)) as legacy, legacy:
            legacy.execute("""CREATE TABLE regional_episodes (
                episode_id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,last_seen_at TEXT NOT NULL,ended_at TEXT,
                level INTEGER NOT NULL,targets_json TEXT NOT NULL,sources_json TEXT NOT NULL)""")
            legacy.execute("""INSERT INTO regional_episodes
                (started_at,last_seen_at,level,targets_json,sources_json)
                VALUES (?,?,?,?,?)""", (stamp(NOW), stamp(NOW), 1, '["JP"]', '["http"]'))
        migrated = radar.connect(path)
        try:
            episode = migrated.execute("SELECT * FROM regional_episodes").fetchone()
            self.assertEqual(episode["targets_json"], '["JP"]')
            self.assertEqual(episode["alert_type"], "regional")
            self.assertIsNotNone(migrated.execute("""SELECT 1 FROM sqlite_master
                WHERE type='table' AND name='regional_location_alert_state'""").fetchone())
        finally:
            migrated.close()

    def test_group_migration_preserves_notifications_and_closes_island_and_mixed_history(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        try:
            rm.initialize(conn)
            conn.execute("CREATE TABLE alert_notifications (notification_id INTEGER PRIMARY KEY, source TEXT, event_key TEXT, level INTEGER, created_at TEXT, acknowledged_at TEXT)")
            for number, targets in enumerate((['JP'], ['GU'], ['JP', 'GU']), 1):
                conn.execute("INSERT INTO regional_episodes (episode_id,started_at,last_seen_at,level,targets_json,sources_json) VALUES (?,?,?,?,?,?)",
                             (number, stamp(NOW), stamp(NOW), 1, json.dumps(targets), '[]'))
                conn.execute("INSERT INTO alert_notifications VALUES (?, 'region', ?, 1, ?, ?)",
                             (number, str(number), stamp(NOW), stamp(NOW) if number == 2 else None))
            rm.migrate_groups(conn)
            episodes = conn.execute("SELECT group_key,ended_at FROM regional_episodes ORDER BY episode_id").fetchall()
            self.assertEqual([row['group_key'] for row in episodes], ['asia_pacific', 'pacific_islands', 'legacy'])
            self.assertIsNone(episodes[0]['ended_at'])
            self.assertTrue(all(row['ended_at'] for row in episodes[1:]))
            self.assertEqual([row['acknowledged_at'] for row in conn.execute('SELECT * FROM alert_notifications ORDER BY notification_id')],
                             [None, stamp(NOW), None])
            rm.migrate_groups(conn)
        finally:
            conn.close()

    def test_group_and_direct_response_parsers_validate_real_shapes(self):
        end = NOW.replace(minute=0)
        codes = [code for code in rm.TARGET_CODES if code not in rm.FALLBACK_CODES]
        series, updated, _ = rm.parse_group(history_fixture(end, codes), "http")
        self.assertEqual(updated, end)
        self.assertEqual(set(series), set(codes))
        direct, direct_updated, _ = rm.parse_direct(history_fixture(end, ["WS"], grouped=False), "http", "WS")
        self.assertEqual(direct_updated, end)
        self.assertEqual(len(direct), 30 * 24 * 4)

    def test_analysis_uses_weekly_median_p99_floor_and_current_three_buckets(self):
        end = NOW.replace(minute=0)
        fixture = history_fixture(end, ["JP"], grouped=False)
        points = rm.parse_direct(fixture, "http", "JP")[0]
        result = rm.analyze(points, end, end + timedelta(hours=1))
        self.assertTrue(result["fresh"])
        self.assertEqual(len(result["samples"]), 3)
        self.assertTrue(all(row["status"] == "critical" for row in result["samples"]))
        self.assertEqual(result["samples"][-1]["relevant_drop"], 5.0)
        self.assertAlmostEqual(result["samples"][-1]["score"], 41.1764705882)
        gap = [dict(row) for row in result["samples"]]
        gap[-1]["bucket_at"] = stamp(NOW + timedelta(minutes=15))
        self.assertFalse(rm.is_persistent(gap))

    def test_ripe_parser_expands_compressed_utc_ranges_and_combines_prefix_families(self):
        end = NOW.replace(minute=0)
        start = end - timedelta(days=30)
        series, updated = rm.parse_ripe(ripe_fixture(start, end), start)
        self.assertEqual(updated, end)
        self.assertEqual(len(series), 30 * 24 * 4)
        self.assertTrue(all(value == 120 for value in series.values()))
        self.assertEqual(series[end - rm.UTC_INTERVAL], 120)

    def test_ripe_parser_keeps_missing_five_minute_slots_as_gaps(self):
        end = NOW.replace(minute=0)
        start = end - timedelta(days=30)
        gap = start + rm.UTC_INTERVAL
        series, _ = rm.parse_ripe(ripe_fixture(start, end, missing_bucket=gap), start)
        self.assertIn(start, series)
        self.assertNotIn(gap, series)
        self.assertIn(gap + rm.UTC_INTERVAL, series)

    def test_ripe_collection_uses_all_targets_and_throttles_to_thirty_minutes(self):
        start = NOW - timedelta(days=30)
        calls = []

        def fetch(code, requested_start):
            calls.append((code, requested_start))
            return ripe_fixture(requested_start, NOW)

        metrics, requests = rm._collect_bgp(self.conn, NOW, fetch)
        self.assertEqual(requests, len(rm.TARGETS))
        self.assertEqual(len(calls), len(rm.TARGETS))
        self.assertEqual(set(code for source, code in metrics if source == "bgp"), set(rm.TARGET_CODES))
        self.assertEqual(rm.status(self.conn, NOW)["feeds"], 3)
        self.assertEqual(rm._collect_bgp(self.conn, NOW + timedelta(minutes=15), fetch)[1], 0)
        self.assertEqual(len(calls), len(rm.TARGETS))

    def test_collection_uses_two_group_calls_and_four_direct_fallbacks(self):
        end = NOW.replace(minute=0) - timedelta(hours=1)
        client = FixtureClient(self.conn, end)
        notices = rm.collect(client, NOW, radar.RadarError)
        self.assertEqual(client.used, 6)
        self.assertEqual(len(notices), len(rm.GROUPS["asia_pacific"]) + 2)
        self.assertEqual(self.conn.execute("SELECT source FROM alert_notifications").fetchone()[0], "region")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM regional_samples").fetchone()[0], 66)
        status = rm.status(self.conn, NOW)
        self.assertEqual((status["ready"], status["targets"]), (11, 11))
        self.assertEqual(status["episode"]["level"], 2)
        self.assertEqual(status["episode"]["type"], "threshold")
        self.assertEqual(rm.collect(FixtureClient(self.conn, end), NOW, radar.RadarError), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alert_notifications").fetchone()[0], len(rm.GROUPS["asia_pacific"]) + 2)

    def test_collection_aligns_ripe_bgp_with_cloudflare_and_reports_three_feeds(self):
        client = FixtureClient(self.conn, NOW)
        calls = []

        def fetch(code, requested_start):
            calls.append(code)
            return ripe_fixture(requested_start, NOW)

        notices = rm.collect(client, NOW, radar.RadarError, bgp_fetcher=fetch)
        self.assertEqual(len(calls), len(rm.TARGETS))
        self.assertEqual(client.external_used, len(rm.TARGETS))
        self.assertEqual(len(notices), len(rm.GROUPS["asia_pacific"]) + 2)
        status = rm.status(self.conn, NOW)
        self.assertEqual((status["ready"], status["targets"], status["feeds"]), (11, 11, 3))
        episode = status["episode"]
        self.assertIn("http", episode["sources"])
        self.assertIn("netflows", episode["sources"])

    def test_islands_threshold_is_independent_and_requires_simultaneous_locations(self):
        def metrics(at, affected, unknown=()):
            return {(source, code): {"latest": at, "samples": [{"bucket_at": stamp(at),
                    "status": "unknown" if code in unknown else "critical" if code in affected else "normal"}]}
                    for code in rm.TARGET_CODES for source in rm.REGIONAL_SOURCES}
        at = NOW
        self.assertEqual(rm._evaluate_alert(self.conn, at, metrics(at, set())), [])
        at += rm.UTC_INTERVAL
        self.assertEqual(rm._evaluate_alert(self.conn, at, metrics(at, {"GU"})), [])
        at += rm.UTC_INTERVAL
        self.assertEqual(rm._evaluate_alert(self.conn, at, metrics(at, {"GU", "FJ"})), [])
        at += rm.UTC_INTERVAL
        ids = rm._evaluate_alert(self.conn, at, metrics(at, {"GU", "FJ", "NC"}))
        self.assertEqual(len(ids), 1)
        status = rm.status(self.conn, at)
        self.assertIsNone(status["groups"]["asia_pacific"]["episode"])
        self.assertEqual(status["groups"]["pacific_islands"]["evaluation"], "active")
        at += rm.UTC_INTERVAL
        self.assertEqual(rm._evaluate_alert(self.conn, at, metrics(at, {"GU", "FJ", "NC"})), [])
        at += rm.UTC_INTERVAL
        self.assertEqual(rm._evaluate_alert(self.conn, at, metrics(at, {"GU"}, {"FJ", "NC"})), [])
        self.assertEqual(rm.status(self.conn, at)["groups"]["pacific_islands"]["evaluation"], "unknown")
        self.assertIsNone(rm.status(self.conn, at)["groups"]["pacific_islands"]["episode"])
        at += rm.UTC_INTERVAL
        rm._evaluate_alert(self.conn, at, metrics(at, {"GU"}))
        self.assertIsNone(rm.status(self.conn, at)["groups"]["pacific_islands"]["episode"])
        at += rm.UTC_INTERVAL
        self.assertEqual(len(rm._evaluate_alert(self.conn, at, metrics(at, {"GU", "FJ", "NC"}))), 1)

    def test_group_acknowledgement_does_not_clear_other_group_or_newer_alert(self):
        with self.conn:
            for group in ("asia_pacific", "pacific_islands"):
                episode = self.conn.execute("""INSERT INTO regional_episodes
                    (started_at,last_seen_at,level,targets_json,sources_json,group_key)
                    VALUES (?,?,1,'[]','[]',?)""", (stamp(NOW), stamp(NOW), group)).lastrowid
                self.conn.execute("INSERT INTO alert_notifications(source,event_key,level,created_at) VALUES ('region',?,1,?)", (str(episode), stamp(NOW)))
        self.assertEqual(radar.acknowledge_alerts(self.conn, "region", None, "asia_pacific"), 1)
        self.assertEqual(rm.status(self.conn, NOW)["groups"]["pacific_islands"]["alerts"]["pending"], 1)
        self.assertEqual(rm.status(self.conn, NOW)["groups"]["asia_pacific"]["alerts"]["pending"], 0)

    def test_legacy_acknowledgement_is_independent_and_respects_cursor(self):
        with self.conn:
            episode = self.conn.execute("INSERT INTO regional_episodes(started_at,last_seen_at,level,targets_json,sources_json,group_key) VALUES (?,?,1,'[]','[]','legacy')", (stamp(NOW), stamp(NOW))).lastrowid
            for level in (1, 2):
                self.conn.execute("INSERT INTO alert_notifications(source,event_key,level,created_at) VALUES ('region',?,?,?)", (str(episode), level, stamp(NOW)))
        legacy = rm.status(self.conn, NOW)['legacy_alerts']
        self.assertEqual(legacy['pending'], 2)
        self.assertEqual(radar.acknowledge_alerts(self.conn, 'region', legacy['through_id'] - 1, 'legacy'), 1)
        self.assertEqual(rm.status(self.conn, NOW)['legacy_alerts']['pending'], 1)

    def test_single_location_alerts_immediately_and_two_within_thirty_minutes_add_threshold_alert(self):
        def metrics(at, **states):
            output = {}
            for key, current in states.items():
                source, code = key.split("_")
                samples = [{"bucket_at": stamp(at - (2 - index) * rm.UTC_INTERVAL),
                            "status": "normal" if index < 2 else current}
                           for index in range(3)]
                output[(source, code)] = {"latest": at, "samples": samples}
            return output

        bucket = NOW
        self.assertEqual(len(rm._evaluate_alert(self.conn, bucket,
                                                metrics(bucket, http_CN="relevant"))), 1)
        first = self.conn.execute("""SELECT e.alert_type,e.targets_json FROM alert_notifications n
            JOIN regional_episodes e ON CAST(n.event_key AS INTEGER)=e.episode_id
            WHERE n.source='region'""").fetchone()
        self.assertEqual((first["alert_type"], json.loads(first["targets_json"])), ("location", ["CN"]))
        self.assertIsNone(rm.status(self.conn, bucket)["episode"])

        next_bucket = bucket + rm.REGIONAL_ALERT_WINDOW
        second = rm._evaluate_alert(self.conn, next_bucket,
                                    metrics(next_bucket, http_CN="relevant", http_IN="relevant"))
        self.assertEqual(len(second), 2)  # second locality, then cumulative threshold
        self.assertEqual(rm._evaluate_alert(self.conn, next_bucket,
                                            metrics(next_bucket, http_CN="relevant", http_IN="relevant")), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alert_notifications WHERE source='region'").fetchone()[0], 3)
        notifications = notification_feed.notification_page(self.conn)["items"]
        self.assertEqual([(item["region_alert_type"], item["level"]) for item in notifications],
                         [("location", 1), ("location", 1), ("threshold", 2)])
        episode = rm.status(self.conn, next_bucket)["episode"]
        self.assertEqual(episode["type"], "threshold")
        self.assertEqual(set(episode["targets"]), {"CN", "IN"})

    def test_location_alert_rearms_after_three_normal_windows_and_threshold_closes_after_window(self):
        def metrics(at, status):
            return {("http", "CN"): {"latest": at, "samples": [
                {"bucket_at": stamp(at - (2 - index) * rm.UTC_INTERVAL), "status": status}
                for index in range(3)]},
                ("http", "IN"): {"latest": at, "samples": [
                {"bucket_at": stamp(at - (2 - index) * rm.UTC_INTERVAL), "status": status}
                for index in range(3)]}}

        bucket = NOW
        rm._evaluate_alert(self.conn, bucket, metrics(bucket, "relevant"))
        for offset in (1, 2):
            at = bucket + offset * rm.UTC_INTERVAL
            self.assertEqual(len(rm._evaluate_alert(self.conn, at, metrics(at, "normal"))), 0)
        at = bucket + 3 * rm.UTC_INTERVAL
        self.assertEqual(len(rm._evaluate_alert(self.conn, at, metrics(at, "normal"))), 0)
        self.assertIsNone(rm.status(self.conn, at)["episode"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM regional_episodes WHERE alert_type='location' AND ended_at IS NOT NULL").fetchone()[0], 2)
        at = bucket + 4 * rm.UTC_INTERVAL
        sample = {"latest": at, "samples": [
            {"bucket_at": stamp(at - (2 - index) * rm.UTC_INTERVAL), "status": "relevant"}
            for index in range(3)]}
        self.assertEqual(len(rm._evaluate_alert(self.conn, at, {("http", "CN"): sample})), 1)

    def test_location_alert_escalates_once_when_status_becomes_critical(self):
        def metrics(at, status):
            samples = [{"bucket_at": stamp(at - (2 - index) * rm.UTC_INTERVAL), "status": status}
                       for index in range(3)]
            return {("http", "JP"): {"latest": at, "samples": samples}}

        bucket = NOW
        self.assertEqual(len(rm._evaluate_alert(self.conn, bucket, metrics(bucket, "relevant"))), 1)
        critical_bucket = bucket + rm.UTC_INTERVAL
        self.assertEqual(len(rm._evaluate_alert(self.conn, critical_bucket,
                                                metrics(critical_bucket, "critical"))), 1)
        self.assertEqual([row[0] for row in self.conn.execute("""SELECT level FROM alert_notifications
            WHERE source='region' ORDER BY notification_id""")], [1, 2])
        self.assertEqual(rm._evaluate_alert(self.conn, critical_bucket,
                                            metrics(critical_bucket, "critical")), [])

    def test_alert_queue_migration_preserves_ids_acknowledgements_and_push_cursor(self):
        path = Path(self.temp.name) / "legacy.sqlite3"
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.executescript("""CREATE TABLE schema_meta(version INTEGER NOT NULL);
                INSERT INTO schema_meta VALUES (5);
                CREATE TABLE alert_notifications (
                    notification_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL CHECK(source IN ('outage','os')),
                    event_key TEXT NOT NULL, level INTEGER NOT NULL, created_at TEXT NOT NULL,
                    acknowledged_at TEXT, UNIQUE(source,event_key,level));
                INSERT INTO alert_notifications VALUES (5,'os','legacy',1,'2026-12-01',NULL);
                INSERT INTO alert_notifications VALUES (9,'outage','old',1,'2026-12-02','2026-12-03');
                CREATE TABLE push_cursor(id INTEGER PRIMARY KEY CHECK(id=1),last_id INTEGER NOT NULL);
                INSERT INTO push_cursor VALUES (1,7);""")
        conn = radar.connect(path)
        try:
            before = [tuple(row) for row in conn.execute("SELECT * FROM alert_notifications ORDER BY notification_id")]
            self.assertEqual([row[0] for row in before], [5, 9])
            self.assertEqual(before[1][-1], "2026-12-03")
            self.assertEqual(conn.execute("SELECT last_id FROM push_cursor WHERE id=1").fetchone()[0], 7)
            conn.execute("INSERT INTO alert_notifications(source,event_key,level,created_at) VALUES ('region','1',1,'2026-12-04')")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM alert_notifications").fetchone()[0], 3)
        finally:
            conn.close()

    def test_notification_feed_and_native_push_format_regional_episode(self):
        with self.conn:
            episode = self.conn.execute("""INSERT INTO regional_episodes
                (started_at,last_seen_at,level,targets_json,sources_json,alert_type)
                VALUES (?,?,?,?,?,'threshold')""", (stamp(NOW), stamp(NOW), 2, '["JP","CN"]', '["http","netflows"]')).lastrowid
            self.conn.execute("INSERT INTO alert_notifications(source,event_key,level,created_at) VALUES ('region',?,?,?)",
                              (str(episode), 2, stamp(NOW)))
            local_episode = self.conn.execute("""INSERT INTO regional_episodes
                (started_at,last_seen_at,level,targets_json,sources_json,alert_type)
                VALUES (?,?,?,?,?,'location')""", (stamp(NOW), stamp(NOW), 1, '["JP"]', '["http"]')).lastrowid
            self.conn.execute("INSERT INTO alert_notifications(source,event_key,level,created_at) VALUES ('region',?,?,?)",
                              (str(local_episode), 1, stamp(NOW)))
            self.conn.execute("UPDATE regional_episodes SET group_key='asia_pacific' WHERE episode_id IN (?,?)", (episode, local_episode))
        page = notification_feed.notification_page(self.conn)
        threshold = next(item for item in page["items"] if item["region_alert_type"] == "threshold")
        local = next(item for item in page["items"] if item["region_alert_type"] == "location")
        self.assertIn("JP, CN", threshold["body"])
        self.assertIn("Ásia-Pacífico", threshold["body"])
        self.assertIn("múltiplas localidades", threshold["title"])
        self.assertIn("Interrupção regional identificada", local["title"])

        class Settings:
            def target(self): return ("ntfy", "topic")
            def send(self, provider, credentials, title, message, priority):
                self.result = (title, message, priority)

        sender = PushNotifications(self.path, "test-topic")
        sender.settings = Settings()
        sender._send({"source": "region", "level": 2, "region_targets": '["JP","CN"]',
                      "region_alert_type": "threshold", "region_sources": '["http","netflows"]', "region_group": "asia_pacific"})
        self.assertEqual(sender.settings.result[2], "5")
        self.assertIn("JP, CN", sender.settings.result[1])
        self.assertIn("Asia-Pacifico", sender.settings.result[1])
        self.assertIn("HTTP/NETFLOWS", sender.settings.result[1])
        sender._send({"source": "region", "level": 1, "region_targets": '["JP"]',
                      "region_alert_type": "location", "region_sources": '["http"]'})
        self.assertEqual(sender.settings.result[0], "Interrupcao regional identificada")
        self.assertEqual(sender.settings.result[2], "3")
        self.assertIn("HTTP", sender.settings.result[1])

    def test_notification_feed_and_push_cover_country_continent_and_source_anomaly(self):
        with self.conn:
            country = self.conn.execute("""INSERT INTO country_alert_episodes
                (country,started_at,level,variation) VALUES ('BE',?,1,-31.7)""",
                (stamp(NOW),)).lastrowid
            continent = self.conn.execute("""INSERT INTO continental_alert_episodes
                (source,continent,started_at,level,delta_pct) VALUES ('http','EU',?,2,-18.2)""",
                (stamp(NOW),)).lastrowid
            for source, key, level in (("country", country, 1), ("continent", continent, 2)):
                self.conn.execute("INSERT INTO alert_notifications(source,event_key,level,created_at) VALUES (?,?,?,?)",
                                  (source, str(key), level, stamp(NOW)))
        anomaly = {"uuid": "traffic-anomaly", "startDate": stamp(NOW), "status": "VERIFIED",
                   "type": "LOCATION", "locationDetails": {"code": "BE"}}
        new_ids = radar.save_events(self.conn, "anomalies", [anomaly])
        with self.conn:
            self.conn.execute("INSERT INTO alert_notifications(source,event_key,level,created_at) VALUES ('anomaly',?,1,?)",
                              (new_ids[0], stamp(NOW)))
        items = notification_feed.notification_page(self.conn)["items"]
        self.assertEqual([item["source"] for item in items], ["country", "continent", "anomaly"])
        self.assertIn("BE", items[0]["body"])
        self.assertIn("−31,7%", items[0]["body"])
        self.assertIn("HTTP", items[1]["body"])
        self.assertIn("BE", items[2]["body"])

        class Settings:
            def target(self): return ("ntfy", "topic")
            def send(self, provider, credentials, title, message, priority):
                self.result = (title, message, priority)

        sender = PushNotifications(self.path, "test-topic")
        sender.settings = Settings()
        sender._send({"source": "country", "level": 1, "country_code": "BE", "country_variation": -31.7})
        self.assertIn("BE", sender.settings.result[1])
        self.assertEqual(sender.settings.result[2], "3")
        self.assertEqual(radar.acknowledge_alerts(self.conn, "signal"), 3)

    def test_regional_http_endpoints_and_acknowledgement(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), radar.dashboard_handler(self.path, 900, "UTC"))
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base + "/api/regional") as response:
                payload = json.load(response)
            self.assertEqual(payload["targets"], 11)
            self.assertEqual(len(payload["locations"]), 11)
            with urlopen(base + "/regional_radar.js") as response:
                self.assertIn(b"RegionalRadar", response.read())
            with closing(sqlite3.connect(self.path)) as conn, conn:
                for group in ('asia_pacific', 'pacific_islands'):
                    episode = conn.execute("INSERT INTO regional_episodes(started_at,last_seen_at,level,targets_json,sources_json,group_key) VALUES (?,?,1,'[]','[]',?)", (stamp(NOW), stamp(NOW), group)).lastrowid
                    conn.execute("INSERT INTO alert_notifications(source,event_key,level,created_at) VALUES ('region',?,1,?)", (str(episode), stamp(NOW)))
            request = Request(base + "/api/alerts/region/acknowledge", method="POST",
                              headers={"X-Requested-With": "internet-radar"})
            with urlopen(request) as response:
                self.assertEqual(json.load(response)["acknowledged"], 1)
            with closing(sqlite3.connect(self.path)) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM alert_notifications WHERE acknowledged_at IS NULL").fetchone()[0], 1)
        finally:
            server.shutdown(); server.server_close(); worker.join()


if __name__ == "__main__":
    unittest.main()
