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
        self.assertEqual(len(notices), 1)
        self.assertEqual(self.conn.execute("SELECT source FROM alert_notifications").fetchone()[0], "region")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM regional_samples").fetchone()[0], 66)
        status = rm.status(self.conn, NOW)
        self.assertEqual((status["ready"], status["targets"]), (11, 11))
        self.assertEqual(status["episode"]["level"], 2)
        self.assertEqual(rm.collect(FixtureClient(self.conn, end), NOW, radar.RadarError), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alert_notifications").fetchone()[0], 1)

    def test_collection_aligns_ripe_bgp_with_cloudflare_and_reports_three_feeds(self):
        client = FixtureClient(self.conn, NOW)
        calls = []

        def fetch(code, requested_start):
            calls.append(code)
            return ripe_fixture(requested_start, NOW)

        notices = rm.collect(client, NOW, radar.RadarError, bgp_fetcher=fetch)
        self.assertEqual(len(calls), len(rm.TARGETS))
        self.assertEqual(client.external_used, len(rm.TARGETS))
        self.assertEqual(len(notices), 1)
        status = rm.status(self.conn, NOW)
        self.assertEqual((status["ready"], status["targets"], status["feeds"]), (11, 11, 3))
        episode = status["episode"]
        self.assertIn("http", episode["sources"])
        self.assertIn("netflows", episode["sources"])

    def test_episode_closes_after_three_new_clear_windows_and_escalates_once(self):
        bucket = NOW

        def analysis(target, states, at):
            samples = [{"bucket_at": stamp(at - (2 - index) * rm.UTC_INTERVAL), "status": state}
                       for index, state in enumerate(states)]
            samples[-1]["bucket_at"] = stamp(at)
            return {"latest": at, "samples": samples}

        metrics = {("http", "CN"): analysis("CN", ["normal", "relevant", "critical"], bucket),
                   ("http", "IN"): analysis("IN", ["relevant", "normal", "relevant"], bucket)}
        self.assertEqual(len(rm._evaluate_alert(self.conn, bucket, metrics)), 1)
        self.assertEqual(len(rm._evaluate_alert(self.conn, bucket, metrics)), 0)
        critical = {("http", "JP"): analysis("JP", ["relevant", "critical", "critical"], bucket + rm.UTC_INTERVAL),
                    ("netflows", "JP"): analysis("JP", ["normal", "critical", "critical"], bucket + rm.UTC_INTERVAL)}
        self.assertEqual(len(rm._evaluate_alert(self.conn, bucket + rm.UTC_INTERVAL, critical)), 1)
        for offset in (2, 3, 4):
            at = bucket + offset * rm.UTC_INTERVAL
            self.assertEqual(rm._evaluate_alert(self.conn, at, {}), [])
        self.assertIsNone(self.conn.execute("SELECT active_episode_id FROM regional_alert_state").fetchone()[0])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM regional_episodes WHERE ended_at IS NOT NULL").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM alert_notifications WHERE source='region'").fetchone()[0], 2)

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
                (started_at,last_seen_at,level,targets_json,sources_json)
                VALUES (?,?,?,?,?)""", (stamp(NOW), stamp(NOW), 2, '["JP","CN"]', '["http","netflows"]')).lastrowid
            self.conn.execute("INSERT INTO alert_notifications(source,event_key,level,created_at) VALUES ('region',?,?,?)",
                              (str(episode), 2, stamp(NOW)))
        page = notification_feed.notification_page(self.conn)
        self.assertIn("JP, CN", page["items"][0]["body"])
        self.assertIn("crítico", page["items"][0]["title"])

        class Settings:
            def target(self): return ("ntfy", "topic")
            def send(self, provider, credentials, title, message, priority):
                self.result = (title, message, priority)

        sender = PushNotifications(self.path, "test-topic")
        sender.settings = Settings()
        sender._send({"source": "region", "level": 2, "region_targets": '["JP","CN"]'})
        self.assertEqual(sender.settings.result[2], "5")
        self.assertIn("JP, CN", sender.settings.result[1])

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
                conn.execute("INSERT INTO alert_notifications(source,event_key,level,created_at) VALUES ('region','test',1,?)",
                             (stamp(NOW),))
            request = Request(base + "/api/alerts/region/acknowledge", method="POST",
                              headers={"X-Requested-With": "internet-radar"})
            with urlopen(request) as response:
                self.assertEqual(json.load(response)["acknowledged"], 1)
        finally:
            server.shutdown(); server.server_close(); worker.join()


if __name__ == "__main__":
    unittest.main()
