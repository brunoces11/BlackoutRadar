import json
import io
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import country_monitor as cm
import radar


NOW = datetime(2026, 11, 29, 5, 15, tzinfo=timezone.utc)
END = NOW.replace(minute=0)
HOUR = END - 2 * cm.HOUR
CODES = "US IN BR DE JP GB FR NL ID CA CN SG KR MX PH TR ES AU VN IT PL RU TH TW MY AR CO ZA SA SE".split()


def series_fixture(end, current_hour, current=.4):
    payload = {"meta": {"normalization": "MIN0_MAX", "aggInterval": "ONE_HOUR", "lastUpdated": cm.stamp(end),
                        "units": [{"name": "*", "value": "requests"}], "dateRange": []}}
    for i in range(cm.WINDOW_COUNT):
        start, stop = end - (30 * (i + 1) + 1) * cm.DAY, end - 30 * i * cm.DAY
        times = [start + h * cm.HOUR for h in range(int((stop - start) / cm.HOUR))]
        payload["meta"]["dateRange"].append({"startTime": cm.stamp(start), "endTime": cm.stamp(stop)})
        payload[f"p{i}"] = {"timestamps": [cm.stamp(t) for t in times],
                            "values": [str(current if t == current_hour else (.5 if t.weekday() < 5 else .65)) for t in times]}
    return payload


def top_fixture(start, stop, codes=CODES):
    return {"meta": {"normalization": "PERCENTAGE", "lastUpdated": cm.stamp(END),
                     "units": [{"name": "*", "value": "requests"}],
                     "dateRange": [{"startTime": cm.stamp(start), "endTime": cm.stamp(stop)}]},
            "top_0": [{"clientCountryAlpha2": code, "clientCountryName": code, "value": str(4 - i * .08)}
                      for i, code in enumerate(codes)]}


class FixtureClient:
    def __init__(self, conn, budget=48, used=20, missing=None):
        self.conn, self.budget, self.used, self.missing = conn, budget, used, missing
        self.calls = []

    def get(self, endpoint, params):
        if self.used >= self.budget:
            raise radar.BudgetError("budget")
        self.used += 1
        self.calls.append((endpoint, params))
        if endpoint == cm.TOP_ENDPOINT:
            p = dict(params)
            codes = CODES if p["limit"] == "50" else [c for c in CODES if c != self.missing]
            return top_fixture(cm.date(p["dateStart"]), cm.date(p["dateEnd"]), codes)
        return series_fixture(END, HOUR, .4)


class CountryTests(unittest.TestCase):
    def setUp(self):
        self.conn = radar.connect(Path(":memory:"))

    def tearDown(self):
        self.conn.close()

    def test_normalization_weekday_peers_and_sign(self):
        for current, expected in ((.325, -50), (.65, 0), (.975, 50), (0, -100)):
            values, updated = cm.parse_series(series_fixture(END, HOUR, current), END)
            variation, relevant, critical = cm.measurement(values, HOUR)
            self.assertAlmostEqual(variation, expected)
            self.assertEqual((relevant, critical), (5, 6))
            self.assertEqual(updated, END)
        self.assertEqual(cm.classify(5, 20, 24), "normal")
        self.assertEqual(cm.classify(-20, 20, 24), "normal")
        self.assertEqual(cm.classify(-21, 20, 24), "relevant")
        self.assertEqual(cm.classify(-24, 20, 24), "critical")
        self.assertEqual(cm.classify(-100, 95, 100), "critical")

    def test_no_current_or_incomplete_history_is_not_zero(self):
        values, _ = cm.parse_series(series_fixture(END, HOUR), END)
        del values[HOUR]
        with self.assertRaises(ValueError):
            cm.measurement(values, HOUR)
        with self.assertRaises(ValueError):
            cm.measurement({HOUR: 0}, HOUR)

    def test_invalid_scale_and_duplicate_overlap_rejected(self):
        payload = series_fixture(END, HOUR)
        payload["meta"]["normalization"] = "MIN_MAX"
        with self.assertRaises(ValueError):
            cm.parse_series(payload, END)
        payload = series_fixture(END, HOUR)
        # Last 24 hours in p1 overlap the first 24 in p0.
        payload["p1"]["values"][-1] = "0.1"
        with self.assertRaises(ValueError):
            cm.parse_series(payload, END)

    def test_two_cycles_collect_top_30_and_do_not_requery_complete_hour(self):
        first = FixtureClient(self.conn, missing="BR")
        cm.collect(first, NOW, HOUR + cm.HOUR, radar.RadarError)
        initial = cm.status(self.conn, NOW)
        self.assertEqual(initial["total"], 30)
        self.assertEqual(len(first.calls), 17)
        self.assertEqual(initial["ready"], 14)
        self.assertEqual(initial["countries"][0]["code"], "US")
        brazil = next(r for r in initial["countries"] if r["code"] == "BR")
        self.assertIsNone(brazil["current_share"])
        self.assertLess(brazil["variation"], 0)
        second = FixtureClient(self.conn)
        cm.collect(second, NOW + timedelta(minutes=15), HOUR + cm.HOUR, radar.RadarError)
        self.assertEqual(len(second.calls), 15)
        snapshot = cm.status(self.conn, NOW + timedelta(minutes=15))
        self.assertEqual(snapshot["ready"], 29)
        self.assertTrue(all(r["variation"] is not None for r in snapshot["countries"]))
        third = FixtureClient(self.conn)
        cm.collect(third, NOW + timedelta(minutes=30), HOUR + cm.HOUR, radar.RadarError)
        self.assertEqual(len(third.calls), 0)
        stale = cm.status(self.conn, NOW + 4 * cm.HOUR)
        self.assertFalse(stale["fresh"])
        self.assertTrue(all(r["status"] == "unknown" and r["variation"] is None and r["current_share"] is None for r in stale["countries"]))

    def test_budget_and_per_country_error_do_not_prevent_other_rows(self):
        client = FixtureClient(self.conn, budget=26)
        original = client.get
        def get(endpoint, params):
            if endpoint == cm.SERIES_ENDPOINT and dict(params).get("location") == "US":
                client.used += 1
                raise radar.RadarError("HTTP 503")
            return original(endpoint, params)
        client.get = get
        cm.collect(client, NOW, HOUR + cm.HOUR, radar.RadarError)
        self.assertEqual(client.used, 26)
        snapshot = cm.status(self.conn, NOW)
        self.assertEqual(snapshot["ready"], 3)
        self.assertEqual(snapshot["countries"][0]["status"], "unknown")
        self.assertIn("HTTP 503", snapshot["countries"][0]["error"])
        self.assertEqual(snapshot["countries"][1]["status"], "critical")
        self.assertNotIn("token", json.dumps(snapshot))

    def test_initial_state(self):
        result = cm.status(self.conn, NOW)
        self.assertEqual(result["countries"], [])
        self.assertFalse(result["fresh"])

    def test_country_alert_episode_notifies_once_and_escalates(self):
        with self.conn:
            self.conn.execute("UPDATE country_traffic_rank SET current_hour=? WHERE id=1", (cm.stamp(HOUR),))
            self.conn.execute("""INSERT INTO country_traffic_measurements
                (country,hour,attempted_at,variation,relevant_drop,critical_drop,error)
                VALUES ('BE',?,?, -5.5,5,6,NULL)""", (cm.stamp(HOUR), cm.stamp(NOW)))
        first = cm.record_alerts(self.conn, NOW)
        self.assertEqual(len(first), 1)
        self.assertEqual(self.conn.execute("SELECT source FROM alert_notifications").fetchone()[0], "country")
        self.assertEqual(cm.record_alerts(self.conn, NOW + timedelta(minutes=15)), [])
        with self.conn:
            self.conn.execute("UPDATE country_traffic_measurements SET variation=-8 WHERE country='BE'")
        self.assertEqual(len(cm.record_alerts(self.conn, NOW + timedelta(minutes=30))), 1)
        self.assertEqual(self.conn.execute("SELECT level FROM alert_notifications ORDER BY notification_id DESC LIMIT 1").fetchone()[0], 2)
        with self.conn:
            self.conn.execute("UPDATE country_traffic_measurements SET variation=0 WHERE country='BE'")
        self.assertEqual(cm.record_alerts(self.conn, NOW + timedelta(minutes=45)), [])
        self.assertIsNotNone(self.conn.execute("SELECT ended_at FROM country_alert_episodes").fetchone()[0])

    def test_new_hour_prioritizes_visible_top_ten_over_older_bottom_rows(self):
        # A previous hour may have collected the lower-ranked countries first.
        # Their old attempt timestamps must not leave the default table empty.
        with self.conn:
            for index, code in enumerate(CODES):
                attempted = NOW - timedelta(minutes=15 if index < 15 else 30)
                self.conn.execute("""INSERT INTO country_traffic_measurements
                    (country,hour,attempted_at,variation,relevant_drop,critical_drop)
                    VALUES (?,?,?,?,?,?)""",
                    (code, cm.stamp(HOUR - cm.HOUR), cm.stamp(attempted), -5, 10, 12))
        cm.collect(FixtureClient(self.conn), NOW, HOUR + cm.HOUR, radar.RadarError)
        first = cm.status(self.conn, NOW)
        self.assertEqual(first['ready'], 15)
        self.assertTrue(all(row['variation'] is not None for row in first['countries'][:10]))
        self.assertTrue(all(row['variation'] is None for row in first['countries'][15:]))
        cm.collect(FixtureClient(self.conn), NOW + timedelta(minutes=15), HOUR + cm.HOUR, radar.RadarError)
        self.assertEqual(cm.status(self.conn, NOW + timedelta(minutes=15))['ready'], 30)

    def test_daily_rank_alignment_allowed_but_current_hour_must_match(self):
        client = FixtureClient(self.conn)
        original = client.get
        def shifted(endpoint, params):
            payload = original(endpoint, params)
            if endpoint == cm.TOP_ENDPOINT:
                period = payload['meta']['dateRange'][0]
                period['startTime'] = cm.stamp(cm.date(period['startTime']) - cm.HOUR)
                period['endTime'] = cm.stamp(cm.date(period['endTime']) - cm.HOUR)
            return payload
        client.get = shifted
        cm.collect(client, NOW, HOUR + cm.HOUR, radar.RadarError)
        snapshot = cm.status(self.conn, NOW)
        self.assertEqual(snapshot['total'], 30)
        self.assertEqual(snapshot['reference_end'], cm.stamp(HOUR.replace(hour=0) - cm.HOUR))
        self.assertTrue(all(c['current_share'] is None for c in snapshot['countries']))
        self.assertIsNotNone(snapshot['countries'][0]['variation'])
        self.assertIn('API retornou', snapshot['error'])

    def test_dashboard_route_returns_json_and_serves_script(self):
        # Exercise the real handler without requiring a local TCP connection.
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "radar.sqlite3"
            conn = radar.connect(db)
            try:
                cm.collect(FixtureClient(conn), NOW, HOUR + cm.HOUR, radar.RadarError)
            finally:
                conn.close()
            Handler = radar.dashboard_handler(db, 900, "America/Sao_Paulo")
            for path in ("/api/countries", "/country_traffic.js"):
                handler = Handler.__new__(Handler)
                handler.path, handler.wfile = path, io.BytesIO()
                handler.send_response, handler.send_header, handler.end_headers = Mock(), Mock(), Mock()
                with patch.object(radar, "utc_now", return_value=NOW):
                    handler.do_GET()
                handler.send_response.assert_called_once_with(200)
                body = handler.wfile.getvalue()
                if path == "/api/countries":
                    result = json.loads(body)
                    self.assertEqual(result["timezone"], "America/Sao_Paulo")
                    self.assertEqual(result["ready"], 15)
                    self.assertEqual(result["total"], 30)
                else:
                    self.assertIn(b"CountryTraffic", body)


if __name__ == "__main__":
    unittest.main()
