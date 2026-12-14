import copy
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import urlopen

import continental_monitor as cm
import radar

NOW = datetime(2026, 11, 28, 4, tzinfo=timezone.utc)


def fixture(source="netflows", end=NOW):
    result = {"meta": {"normalization": "MIN0_MAX", "aggInterval": "ONE_HOUR",
                      "lastUpdated": cm.stamp(end - cm.HOUR), "dateRange": [],
                      "units": [{"name": "*", "value": cm.SOURCES[source]}]}}
    for index in range(4):
        start, stop = end - (30 * (index + 1) + 1) * cm.DAY, end - 30 * index * cm.DAY
        result["meta"]["dateRange"].append({"startTime": cm.stamp(start), "endTime": cm.stamp(stop)})
        # Reproduce the API's truncation of all comparison windows.
        times = [start + i * cm.HOUR for i in range(31 * 24 - 2)]
        result[f"p{index}"] = {"timestamps": [cm.stamp(t) for t in times],
                               "values": [.3 + t.hour / 100 for t in times]}
    return result


class ContinentalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.conn = radar.connect(Path(self.temp.name) / "radar.sqlite3")
        self.client = Mock(conn=self.conn, get=Mock(return_value=fixture()))

    def tearDown(self):
        self.conn.close()
        self.temp.cleanup()

    def test_all_comparisons_share_normalization_and_repeat_filters(self):
        for source in cm.SOURCES:
            params = cm.parameters(source, "SA", NOW)
            self.assertEqual([v for k, v in params if k == "continent"], ["SA"] * 4)
            key = "product" if source == "netflows" else "botClass"
            expected = "ALL" if source == "netflows" else "LIKELY_HUMAN"
            self.assertEqual([v for k, v in params if k == key], [expected] * 4)
            self.assertEqual([v for k, v in params if k == "normalization"], ["MIN0_MAX"])

    def test_overlap_fills_truncated_boundaries_and_baselines_use_daily_peers(self):
        values, updated = cm.parse_result(fixture(), "netflows", NOW)
        hours = sorted(values)
        self.assertTrue(all(b - a == 1 for a, b in zip(hours, hours[1:])))
        points = cm.measurements(values, NOW, updated)
        self.assertEqual(len(points), 91 * 24 - 2)
        self.assertTrue(all(abs(p[1] - 50) < 1e-9 and abs(p[2]) < 1e-9 for p in points))

    def test_continent_alert_uses_historical_drop_threshold_and_deduplicates(self):
        current = NOW - cm.HOUR
        with self.conn:
            for index in range(700):
                hour = current - (index + 1) * cm.HOUR
                self.conn.execute("""INSERT INTO continental_history
                    (source,continent,hour,score,delta_pct) VALUES ('http','EU',?,?,0)""",
                    (cm.stamp(hour), 50))
            self.conn.execute("""INSERT INTO continental_history
                (source,continent,hour,score,delta_pct) VALUES ('http','EU',?,?, -10)""",
                (cm.stamp(current), 45))
        notices = cm.record_alert(self.conn, "http", "EU", NOW)
        self.assertEqual(len(notices), 1)
        self.assertEqual(self.conn.execute("SELECT source FROM alert_notifications").fetchone()[0], "continent")
        self.assertEqual(self.conn.execute("SELECT level FROM alert_notifications").fetchone()[0], 2)
        self.assertEqual(cm.record_alert(self.conn, "http", "EU", NOW + cm.HOUR), [])

    def test_median_excludes_current_and_requires_exactly_thirty_valid_peers(self):
        hour = int((NOW - cm.HOUR).timestamp() // 3600)
        values = {hour - d * 24: .2 if d <= 15 else .8 for d in range(1, 31)}
        values[hour] = .6
        point = cm.measurements(values, NOW, NOW)[0]
        self.assertAlmostEqual(point[1], 100 * .6 / 1.1)
        self.assertAlmostEqual(point[2], 20)
        values[hour - 30 * 24] = None
        self.assertEqual(cm.measurements(values, NOW, NOW), [])

    def test_missing_is_not_zero_and_incomplete_hours_are_excluded(self):
        hour = int((NOW - cm.HOUR).timestamp() // 3600)
        values = {hour - d * 24: .5 for d in range(31)}
        values[hour] = 0
        self.assertEqual(cm.measurements(values, NOW, NOW)[0][1:], [0, -100])
        values[hour] = None
        self.assertEqual(cm.measurements(values, NOW, NOW), [])
        values[hour] = .5
        self.assertEqual(cm.measurements(values, NOW, NOW - timedelta(minutes=1)), [])
        values.update({hour - d * 24: 0 for d in range(1, 31)})
        self.assertEqual(cm.measurements(values, NOW, NOW), [])

    def test_parser_rejects_wrong_units_normalization_ranges_and_overlap(self):
        original = fixture()
        bad = copy.deepcopy(original); bad["meta"]["units"][0]["value"] = "requests"
        with self.assertRaises(ValueError): cm.parse_result(bad, "netflows", NOW)
        bad = copy.deepcopy(original); bad["meta"]["normalization"] = "MIN_MAX"
        with self.assertRaises(ValueError): cm.parse_result(bad, "netflows", NOW)
        bad = copy.deepcopy(original); bad["meta"]["dateRange"][0]["startTime"] = cm.stamp(NOW)
        with self.assertRaises(ValueError): cm.parse_result(bad, "netflows", NOW)
        bad = copy.deepcopy(original); bad["p0"]["values"][0] = .99
        with self.assertRaises(ValueError): cm.parse_result(bad, "netflows", NOW)
        for value in (float("nan"), -1, 2, {}):
            bad = copy.deepcopy(original); bad["p0"]["values"][-1] = value
            with self.assertRaises(ValueError): cm.parse_result(bad, "netflows", NOW)

    def test_inclusive_end_and_missing_overlap_are_handled(self):
        data = fixture()
        boundary = data["p1"]["timestamps"][-1]
        data["p1"]["values"][-1] = None  # p0 has the valid overlapping point.
        stop = data["meta"]["dateRange"][1]["endTime"]
        data["p1"]["timestamps"].append(stop); data["p1"]["values"].append(.99)
        values, _ = cm.parse_result(data, "netflows", NOW)
        self.assertIsNotNone(values[int(cm.date(boundary).timestamp() // 3600)])
        self.assertNotEqual(values[int(cm.date(stop).timestamp() // 3600)], .99)

    def test_failure_preserves_history_and_marks_staleness(self):
        cm.collect_series(self.client, "netflows", "EU", NOW)
        saved = self.conn.execute("SELECT points_json FROM continental_series").fetchone()[0]
        cm.record_error(self.conn, "netflows", "EU", NOW, "HTTP 503")
        series = cm.status(self.conn, 7, NOW)["sources"]["netflows"]["series"][2]
        self.assertEqual(series["error"], "HTTP 503")
        self.assertTrue(any(p is not None for p in series["points"]))
        self.assertEqual(self.conn.execute("SELECT points_json FROM continental_series").fetchone()[0], saved)
        cm.collect_series(self.client, "netflows", "EU", NOW)
        self.assertEqual(cm.summary(self.conn, NOW)["sources"]["netflows"]["ready"], 1)
        self.assertEqual(cm.summary(self.conn, NOW + cm.HOUR)["sources"]["netflows"]["ready"], 0)

    def test_display_period_only_changes_crop_and_never_reference(self):
        cm.collect_series(self.client, "netflows", "EU", NOW)
        views = [cm.status(self.conn, days, NOW) for days in (7, 30, 90)]
        self.assertEqual([len(v["times"]) for v in views], [169, 721, 2161])
        points = [v["sources"]["netflows"]["series"][2]["points"] for v in views]
        self.assertEqual(points[0], points[1][-169:])
        self.assertEqual(points[0], points[2][-169:])
        self.assertTrue(all(p is not None for p in points[0]))
        with self.assertRaises(ValueError): cm.status(self.conn, 2, NOW)

    def historical_client(self):
        def get(endpoint, params):
            end = cm.date(next(value for key, value in params if key == "dateEnd"))
            return fixture("http" if "/http/" in endpoint else "netflows", end)
        self.client.get.side_effect = get
        return self.client

    def test_year_backfill_is_continuous_and_regular_refresh_preserves_old_indices(self):
        client = self.historical_client()
        report = cm.backfill_series(client, "netflows", "EU", NOW)
        self.assertEqual(client.get.call_count, 5)
        year = cm.status(self.conn, 365, NOW)
        values = year["sources"]["netflows"]["series"][2]["points"]
        self.assertEqual(len(year["times"]), 8761)
        self.assertTrue(all(value == [50, 0] for value in values))
        self.assertLessEqual(cm.date(report["oldest"]), NOW - 365 * cm.DAY)
        old_hour = year["times"][0]
        cm.collect_series(client, "netflows", "EU", NOW + cm.HOUR)
        self.assertEqual(client.get.call_count, 6)  # Live collection still makes just one API call.
        old = self.conn.execute("SELECT score,delta_pct FROM continental_history WHERE hour=?", (old_hour,)).fetchone()
        self.assertEqual(tuple(old), (50, 0))
        week = cm.status(self.conn, 7, NOW + cm.HOUR)
        refreshed = cm.status(self.conn, 365, NOW + cm.HOUR)
        self.assertEqual(week["sources"]["netflows"]["series"][2]["points"],
                         refreshed["sources"]["netflows"]["series"][2]["points"][-169:])

    def test_withdrawn_hours_become_gaps_in_both_live_and_retained_history(self):
        cm.backfill_series(self.historical_client(), "http", "EU", NOW)
        data = fixture("http")
        missing = cm.stamp(NOW - 10 * cm.HOUR)
        index = data["p0"]["timestamps"].index(missing)
        data["p0"]["values"][index] = None
        self.client.get.side_effect = None
        self.client.get.return_value = data
        cm.collect_series(self.client, "http", "EU", NOW)
        self.assertIsNone(self.conn.execute("SELECT score FROM continental_history WHERE source='http' AND hour=?", (missing,)).fetchone())
        year = cm.status(self.conn, 365, NOW)
        values = year["sources"]["http"]["series"][2]["points"]
        self.assertIsNone(values[year["times"].index(missing)])
        self.assertEqual(values[0], [50, 0])
        self.assertEqual(sum(value is None for value in values), 1)

    def test_year_history_survives_restart_and_source_failure(self):
        cm.backfill_series(self.historical_client(), "netflows", "EU", NOW)
        self.conn.close()
        self.conn = radar.connect(Path(self.temp.name) / "radar.sqlite3")
        cm.record_error(self.conn, "netflows", "EU", NOW, "HTTP 503")
        year = cm.status(self.conn, 365, NOW)
        series = year["sources"]["netflows"]["series"][2]
        self.assertEqual(series["error"], "HTTP 503")
        self.assertTrue(all(point is not None for point in series["points"]))

    def test_short_periods_end_at_published_data_and_share_the_same_values(self):
        cm.collect_series(self.client, "netflows", "EU", NOW)
        views = [cm.status(self.conn, None, NOW, hours=hours) for hours in cm.PERIOD_HOURS]
        last = cm.stamp(NOW - 3 * cm.HOUR)
        for hours, view in zip(cm.PERIOD_HOURS, views):
            self.assertEqual(len(view["times"]), hours + 1)
            self.assertEqual(view["hours"], hours)
            self.assertEqual(view["times"][-1], last)
            self.assertEqual(cm.date(view["times"][-1]) - cm.date(view["times"][0]), hours * cm.HOUR)
            self.assertEqual(view["sources"]["netflows"]["series"][2]["points"][-2:],
                             views[0]["sources"]["netflows"]["series"][2]["points"])
        self.assertTrue(all(p is not None for p in views[0]["sources"]["netflows"]["series"][2]["points"]))
        with self.assertRaises(ValueError): cm.status(self.conn, None, NOW, hours=2)

    def test_collection_isolated_failures_and_retired_index_stays_null(self):
        client = Mock(conn=self.conn, used=0)
        client.get.side_effect = lambda endpoint, params: fixture("http" if "/http/" in endpoint else "netflows")
        args = Mock(timeout=30, request_budget=48, interval=900, diagnose=False, display_timezone="UTC")
        def events(client, source, start, end):
            if source == "outages": raise radar.RadarError("HTTP 503")
            return []
        def regional_collect(client, *args, **kwargs):
            client.external_used = len(radar.regional_monitor.TARGETS)
            return []
        with patch.object(radar, "utc_now", return_value=NOW), patch.object(radar, "RadarClient", return_value=client), \
                patch.object(radar, "event_pages", side_effect=events), \
                patch.object(radar.os_monitor, "collect", return_value=[]), \
                patch.object(radar.regional_monitor, "collect", side_effect=regional_collect), \
                redirect_stdout(io.StringIO()):
            self.assertTrue(radar.run_cycle(self.conn, "not-a-real-token", args))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM continental_series").fetchone()[0], 12)
        row = self.conn.execute("SELECT * FROM index_runs").fetchone()
        self.assertEqual(json.loads(row["coverage_json"])["regional_external_requests"],
                         len(radar.regional_monitor.TARGETS))
        self.assertIsNone(row["score"])
        self.assertEqual(row["state"], "PARCIAL")
        self.assertFalse(hasattr(radar, "calculate"))
        self.assertNotIn("score", radar.dashboard_status(self.conn, 900, "UTC")["last_run"])
        self.assertIsNone(json.loads(row["components_json"])["events_24h"]["active"])

    def test_http_periods_serve_aligned_series_and_reject_unsupported_period(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), radar.dashboard_handler(
            Path(self.temp.name) / "radar.sqlite3", 900, "UTC"))
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = "http://127.0.0.1:" + str(server.server_port)
        try:
            for hours in cm.PERIOD_HOURS:
                with urlopen(base + f"/api/continents?hours={hours}") as response:
                    data = json.load(response)
                self.assertEqual(len(data["times"]), hours + 1)
                self.assertEqual(data["hours"], hours)
                self.assertEqual(data["timezone"], "UTC")
                for source in cm.SOURCES:
                    self.assertEqual(len(data["sources"][source]["series"]), 6)
                    self.assertTrue(all(p is None for s in data["sources"][source]["series"] for p in s["points"]))
            with self.assertRaises(HTTPError) as error:
                urlopen(base + "/api/continents?hours=2")
            self.assertEqual(error.exception.code, 400)
            error.exception.close()
            with urlopen(base + "/continental_charts.js") as response:
                self.assertIn(b"Monotone cubic", response.read())
        finally:
            server.shutdown(); server.server_close(); worker.join()


if __name__ == "__main__":
    unittest.main()
