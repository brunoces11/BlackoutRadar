import copy
from contextlib import closing
import json
from pathlib import Path
import queue
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from unittest.mock import MagicMock, Mock, patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import os_monitor as osmon
import radar
import event_details
from push_notifications import PushNotifications

NOW = datetime(2026, 11, 26, 19, tzinfo=timezone.utc)
LIMITS = {"medium_pct": 11.5, "critical_pct": 17.25}


def fixture(end_at=NOW):
    result = {"meta": {"normalization": "MIN0_MAX", "aggInterval": "ONE_HOUR",
                       "lastUpdated": osmon.stamp(end_at), "dateRange": []}}
    for index, name in enumerate(("recent", "prior")):
        start, end = end_at - (index + 1) * 28 * osmon.DAY, end_at - index * 28 * osmon.DAY
        times = [start + i * osmon.HOUR for i in range(671)]
        result["meta"]["dateRange"].append({"startTime": osmon.stamp(start), "endTime": osmon.stamp(end)})
        result[name] = {"timestamps": [osmon.stamp(t) for t in times]}
        for system in osmon.SYSTEMS:
            result[name][system] = [.45 if t == end_at - 2 * osmon.DAY else .5 for t in times]
    return result


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.conn = radar.connect(Path(":memory:"))
        self.addCleanup(self.conn.close)

    def test_timeline_uses_brasilia_timezone_in_all_periods(self):
        before_midnight = datetime(2026, 11, 26, 2, 59, tzinfo=timezone.utc)
        after_midnight = datetime(2026, 11, 26, 3, 0, tzinfo=timezone.utc)
        radar.save_events(self.conn, "outages", [
            {"id": "before-midnight", "startDate": radar.stamp(before_midnight)}])
        radar.save_events(self.conn, "anomalies", [
            {"uuid": "after-midnight", "startDate": radar.stamp(after_midnight)}])
        with patch.object(radar, "utc_now", return_value=NOW):
            for days in (1, 7, 30, 90, 186, radar.INCIDENCE_HISTORY_DAYS):
                with self.subTest(days=days):
                    timeline = radar.dashboard_timeline(self.conn, days, "America/Sao_Paulo")
                    self.assertEqual(sum(timeline["outages"]), 1)
                    self.assertEqual(sum(timeline["anomalies"]), 1)
                    if days == 1:
                        self.assertEqual(timeline["labels"][-1], "26/11 16h")
                        self.assertEqual(len(timeline["labels"]), 24)
                    else:
                        self.assertEqual(timeline["labels"][-2:], ["25/11/26", "26/11/26"] if days >= 365 else ["25/11", "26/11"])
                        self.assertEqual(timeline["outages"][-2:], [1, 0])
                        self.assertEqual(timeline["anomalies"][-2:], [0, 1])

    def test_hourly_history_covers_a_year_and_retains_hourly_counts(self):
        old = NOW - timedelta(days=364, hours=3)
        radar.save_events(self.conn, "anomalies", [
            {"uuid": "historical", "startDate": radar.stamp(old)}])
        with patch.object(radar, "utc_now", return_value=NOW):
            history = radar.dashboard_timeline(self.conn, 1, "America/Sao_Paulo", hourly_history=True)
            recent = radar.dashboard_timeline(self.conn, 1, "America/Sao_Paulo")
        self.assertEqual(len(history["buckets"]), radar.INCIDENCE_HISTORY_DAYS*24)
        self.assertEqual(history["buckets"][-24:], recent["buckets"])
        self.assertEqual(history["anomalies"][-8740], 1)
        self.assertEqual(sum(recent["anomalies"]), 0)

    def test_daily_history_includes_year_old_events_without_changing_recent_views(self):
        old = NOW - timedelta(days=364)
        radar.save_events(self.conn, "outages", [{"id":"six-month-old", "startDate":radar.stamp(old)}])
        with patch.object(radar, "utc_now", return_value=NOW):
            history = radar.dashboard_timeline(self.conn, radar.INCIDENCE_HISTORY_DAYS, "America/Sao_Paulo")
            recent = radar.dashboard_timeline(self.conn, 90, "America/Sao_Paulo")
        self.assertEqual(len(history["labels"]), 365)
        self.assertEqual(sum(history["outages"]), 1)
        self.assertEqual(sum(recent["outages"]), 0)
        self.assertEqual(history["outages"][-90:], recent["outages"])


class HistoricalImportTests(unittest.TestCase):
    def setUp(self):
        self.conn = radar.connect(Path(":memory:"))
        self.addCleanup(self.conn.close)
        self.conn.execute("UPDATE alert_state SET initialized=1")
        self.conn.commit()

    def test_source_anomaly_alerts_start_after_baseline_and_deduplicate(self):
        self.assertEqual(radar.record_anomaly_alerts(self.conn, []), [])
        self.assertEqual(radar.record_anomaly_alerts(self.conn, ["existing-anomaly"]), [1])
        first = radar.record_anomaly_alerts(self.conn, ["new-anomaly"])
        self.assertEqual(len(first), 1)
        self.assertEqual(self.conn.execute("SELECT source FROM alert_notifications ORDER BY notification_id DESC LIMIT 1").fetchone()[0], "anomaly")
        self.assertEqual(radar.record_anomaly_alerts(self.conn, ["new-anomaly"]), [])

    def test_paginated_backfill_is_idempotent_and_does_not_create_old_alerts(self):
        radar.record_outage_alerts(self.conn, [{"id":"existing-pending", "startDate":radar.stamp(NOW)}])
        notifications = radar.pending_notifications(self.conn)
        counts = radar.alert_counts(self.conn)
        records = {
            "/radar/annotations/outages": ("annotations", [{"id":"old-outage-"+str(i),
                "eventType":"OUTAGE", "startDate":radar.stamp(NOW-150*radar.DAY-i*radar.HOUR)} for i in range(300)]),
            "/radar/traffic_anomalies": ("trafficAnomalies", [{"uuid":"old-anomaly-"+str(i),
                "status":"VERIFIED", "startDate":radar.stamp(NOW-150*radar.DAY-i*radar.HOUR)} for i in range(320)])}
        def get(endpoint, params):
            p = dict(params)
            field, rows = records[endpoint]
            offset, limit = int(p["offset"]), int(p["limit"])
            return {field:rows[offset:offset+limit]}
        client = Mock(conn=self.conn, get=Mock(side_effect=get))
        for days in (190, 365):
            result = radar.backfill_events(client, NOW-days*radar.DAY, NOW)
            self.assertEqual(result["sources"]["outages"]["received"], 300)
            self.assertEqual(result["sources"]["anomalies"]["received"], 320)
            self.assertEqual(radar.pending_notifications(self.conn), notifications)
            self.assertEqual(radar.alert_counts(self.conn), counts)
        self.assertEqual(result["sources"]["outages"]["added"], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 620)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_revisions").fetchone()[0], 620)
        self.assertEqual(client.get.call_count, 16)

    def test_invalid_backfill_window_does_not_call_the_api(self):
        client = Mock(conn=self.conn)
        for start in (NOW, NOW+radar.DAY, NOW-367*radar.DAY):
            with self.assertRaises(ValueError): radar.backfill_events(client, start, NOW)
        client.get.assert_not_called()


class EventDetailsTests(unittest.TestCase):
    def setUp(self):
        self.conn = radar.connect(Path(":memory:"))
        self.addCleanup(self.conn.close)
        self.conn.execute("UPDATE alert_state SET initialized=1")
        self.conn.commit()

    def test_full_outage_and_linked_anomaly_are_both_accessible(self):
        outage = {"id": "same-id", "eventType": "OUTAGE", "startDate": radar.stamp(NOW),
                  "endDate": radar.stamp(NOW+radar.HOUR), "description": "Real description",
                  "outage": {"outageCause": "POWER_OUTAGE"}, "locationsDetails": [{"name": "Brasil"}]}
        anomaly = {"uuid": "same-id", "startDate": radar.stamp(NOW), "status": "VERIFIED",
                   "outageId": "same-id", "type": "AS", "asnDetails": {"asn": "123", "name": "Network"}}
        radar.save_events(self.conn, "outages", [outage])
        radar.save_events(self.conn, "anomalies", [anomaly])
        radar.record_outage_alerts(self.conn, [outage])
        before = self.conn.total_changes
        result = event_details.page(self.conn, "outage")
        self.assertEqual(result["total"], 2)
        self.assertEqual(len({item["key"] for item in result["items"]}), 2)
        self.assertEqual(result["items"][0]["raw"], outage)
        self.assertEqual(result["items"][1]["raw"], anomaly)
        self.assertEqual(result["items"][1]["source_status"], "VERIFIED")
        self.assertEqual(self.conn.total_changes, before)
        self.assertEqual(radar.alert_counts(self.conn)["pending"], 1)
        radar.acknowledge_alerts(self.conn)
        self.assertEqual(event_details.page(self.conn, "outage")["total"], 2)
        self.assertTrue(all(not item["pending"] for item in event_details.page(self.conn, "outage")["items"]))

    def test_baseline_and_simulated_or_legacy_alerts_without_payload_remain_visible(self):
        self.conn.execute("UPDATE alert_state SET initialized=0")
        radar.record_outage_alerts(self.conn, [{"id": "baseline", "startDate": radar.stamp(NOW)}])
        radar.record_outage_alerts(self.conn, [{"id": "simulation", "startDate": radar.stamp(NOW-radar.DAY)}], simulation=True)
        result = event_details.page(self.conn, "outage")
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["items"][0]["event_id"], "simulation")
        self.assertEqual(result["items"][0]["is_simulation"], 1)
        self.assertEqual(result["items"][0]["pending"], 1)
        self.assertIsNone(result["items"][0]["raw"])
        self.assertEqual(result["items"][1]["event_id"], "baseline")
        self.assertEqual(result["items"][1]["pending"], 0)

    def test_pagination_reaches_every_stored_anomaly_without_silent_truncation(self):
        radar.save_events(self.conn, "anomalies", [{"uuid": str(i), "startDate": radar.stamp(NOW-i*radar.HOUR)}
                                                   for i in range(115)])
        keys, sizes, offset = [], [], 0
        while offset is not None:
            result = event_details.page(self.conn, "outage", offset)
            self.assertEqual(result["total"], 115)
            keys.extend(item["key"] for item in result["items"])
            sizes.append(len(result["items"]))
            offset = result["next_offset"]
        self.assertEqual(sizes, [50, 50, 15])
        self.assertEqual(len(set(keys)), 115)
        self.assertEqual(keys[0], "anomalies:0")

    def test_os_details_keep_each_escalation_measurement_and_closed_episode(self):
        limits = {"medium_pct": 11.5, "critical_pct": 17.25}
        def sample(hour, drop):
            with self.conn:
                osmon.record_sample(self.conn, "IOS", hour,
                    {"current": 1-drop/100, "baseline": 1, "drop_pct": drop,
                     "controls": [{"hour": radar.stamp(hour-7*radar.DAY), "value": 1}]}, limits, hour, hour)
        sample(NOW, 12)
        sample(NOW+radar.HOUR, 19)
        sample(NOW+2*radar.HOUR, 0)
        sample(NOW+3*radar.HOUR, 0)
        before = self.conn.total_changes
        item = event_details.page(self.conn, "os")["items"][0]
        self.assertEqual(item["os"], "IOS")
        self.assertEqual(item["ended_at"], radar.stamp(NOW+4*radar.HOUR))
        self.assertEqual([n["sample"]["drop_pct"] for n in item["notices"]], [12, 19])
        self.assertEqual([n["level"] for n in item["notices"]], [1, 2])
        self.assertEqual(item["notices"][0]["sample"]["controls"][0]["value"], 1)
        self.assertEqual(self.conn.total_changes, before)
        radar.acknowledge_alerts(self.conn, "os")
        historical = event_details.page(self.conn, "os")["items"][0]
        self.assertEqual(historical["pending"], 0)
        self.assertTrue(all(n["acknowledged_at"] for n in historical["notices"]))
        # A later episode for the same OS must not supply the old episode's sample.
        sample(NOW+5*radar.HOUR, 20)
        result = event_details.page(self.conn, "os")
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["items"][0]["notices"][0]["sample"]["drop_pct"], 20)
        self.assertEqual(result["items"][1]["notices"][0]["sample"]["drop_pct"], 12)

    def test_os_missing_measurement_is_explicit_and_queries_are_validated(self):
        self.conn.execute("INSERT INTO os_episodes(os,started_at,detected_at,highest_level) VALUES ('IOS',?,?,1)",
                          (radar.stamp(NOW), radar.stamp(NOW)))
        self.conn.execute("INSERT INTO alert_notifications(source,event_key,level,created_at) VALUES ('os','1',1,?)", (radar.stamp(NOW),))
        item = event_details.page(self.conn, "os")["items"][0]
        self.assertIsNone(item["notices"][0]["sample"])
        for kind, offset in (("unknown", 0), ("os", -1), ("outage", 2**64)):
            with self.assertRaises(ValueError): event_details.page(self.conn, kind, offset)
        self.assertEqual(event_details.page(self.conn, "outage")["items"], [])


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "radar.sqlite3"
        self.conn = radar.connect(self.path)
        self.conn.execute("UPDATE alert_state SET initialized=1")
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.temp.cleanup()

    def sample(self, hour, drop, system="WINDOWS"):
        value = {"current": (100-drop)/100, "baseline": 1, "drop_pct": drop, "controls": []}
        with self.conn:
            return osmon.record_sample(self.conn, system, hour, value, LIMITS, NOW, NOW)

    def outage(self, identifier="outage"):
        return radar.record_outage_alerts(self.conn, [{"id": identifier, "startDate": radar.stamp(NOW)}])

    def test_active_events_include_open_and_exclude_closed_or_future_events(self):
        def outage(identifier, start, finish):
            return {"id": identifier, "eventType": "OUTAGE",
                    "startDate": radar.stamp(start), "endDate": finish}
        outages = [
            outage("open", NOW-radar.HOUR, None),
            outage("finishes-later", NOW-radar.HOUR, radar.stamp(NOW+radar.HOUR)),
            outage("closed", NOW-2*radar.HOUR, radar.stamp(NOW-radar.HOUR)),
            outage("ends-now", NOW-radar.HOUR, radar.stamp(NOW)),
            outage("future", NOW+radar.HOUR, None),
            outage("invalid-end", NOW-radar.HOUR, "not-a-date"),
        ]
        anomalies = [{"uuid": "open-anomaly", "startDate": radar.stamp(NOW-radar.HOUR),
                      "endDate": None}]
        metrics = radar.event_metrics(anomalies, outages, NOW)
        self.assertEqual(metrics["active_outages"], 2)
        self.assertEqual(metrics["active"], 3)

    def test_active_events_do_not_duplicate_anomalies_linked_to_an_outage(self):
        outage = {"id": "published", "eventType": "OUTAGE", "locations": ["BR"],
                  "startDate": radar.stamp(NOW-radar.HOUR), "endDate": None}
        anomalies = [{"uuid": identifier, "outageId": "published",
                      "startDate": outage["startDate"], "endDate": None}
                     for identifier in ("linked-a", "linked-b")]
        anomalies.append({"uuid": "independent", "type": "LOCATION",
                          "locationDetails": {"code": "BR"},
                          "startDate": outage["startDate"], "endDate": None})
        metrics = radar.event_metrics(anomalies, [outage], NOW)
        self.assertEqual(metrics["active"], 2)
        self.assertEqual(metrics["active_outages"], 1)
        self.assertEqual(metrics["active_by_country"], {"BR": 2})

    def test_active_events_use_collection_time_without_moving_the_24h_window(self):
        reference = NOW-2*radar.HOUR
        anomaly = {"uuid": "after-traffic-reference", "type": "LOCATION",
                   "locationDetails": {"code": "BR"},
                   "startDate": radar.stamp(NOW-radar.HOUR), "endDate": None}
        metrics = radar.event_metrics([anomaly], [], reference, active_at=NOW)
        self.assertEqual(metrics["active"], 1)
        self.assertEqual((metrics["new"], metrics["countries"]), (0, 0))
        anomaly["startDate"] = radar.stamp(reference-radar.HOUR)
        anomaly["endDate"] = radar.stamp(NOW-radar.HOUR)
        metrics = radar.event_metrics([anomaly], [], reference, active_at=NOW)
        self.assertEqual(metrics["active"], 0)
        self.assertEqual((metrics["new"], metrics["countries"]), (1, 1))

    def test_same_event_closes_on_source_update_and_not_on_acknowledgment(self):
        outage = {"id": "tracked", "eventType": "OUTAGE",
                  "startDate": radar.stamp(NOW-radar.HOUR), "endDate": None}
        radar.save_events(self.conn, "outages", [outage])
        radar.record_outage_alerts(self.conn, [outage])
        def active():
            saved = [json.loads(row[0]) for row in self.conn.execute(
                "SELECT raw_json FROM events WHERE source='outages'")]
            return radar.event_metrics([], saved, NOW)["active"]
        self.assertEqual(active(), 1)
        radar.acknowledge_alerts(self.conn)
        self.assertEqual(active(), 1)
        outage["endDate"] = radar.stamp(NOW)
        radar.save_events(self.conn, "outages", [outage])
        self.assertEqual(active(), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM event_revisions").fetchone()[0], 2)
        self.assertEqual(radar.alert_counts(self.conn)["total"], 1)

    def test_collection_counts_active_events_at_poll_time(self):
        codes = [code for code, _, _ in radar.continental_monitor.CONTINENTS]
        coverage = {"regions_required": codes, "regions_complete": codes,
                    "reference_at": radar.stamp(NOW-2*radar.HOUR),
                    "source_last_updated_at": radar.stamp(NOW-2*radar.HOUR),
                    "sources": {source: {"ready": 6, "total": 6}
                                for source in radar.continental_monitor.SOURCES}}
        outage = {"id": "started-after-reference", "eventType": "OUTAGE",
                  "startDate": radar.stamp(NOW-radar.HOUR), "endDate": None}
        client = Mock(conn=self.conn, used=0)
        args = Mock(timeout=30, request_budget=48, interval=900, diagnose=False,
                    display_timezone="UTC")
        with patch.object(radar, "utc_now", return_value=NOW), \
                patch.object(radar, "RadarClient", return_value=client), \
                patch.object(radar, "event_pages", side_effect=lambda client, source, start, end:
                             [outage] if source == "outages" else []), \
                patch.object(radar.os_monitor, "collect", return_value=[]), \
                patch.object(radar.continental_monitor, "collect_series"), \
                patch.object(radar.continental_monitor, "summary", return_value=coverage), \
                patch.object(radar, "diagnostic_report", return_value={}), patch("builtins.print"):
            self.assertTrue(radar.run_cycle(self.conn, "not-a-real-token", args))
        row = self.conn.execute("SELECT components_json FROM index_runs").fetchone()
        self.assertEqual(json.loads(row[0])["events_24h"]["active"], 1)

    def test_episode_escalation_ack_and_recovery(self):
        first = self.sample(NOW, 12)
        self.assertEqual(len(first), 1)
        self.assertEqual(self.sample(NOW, 25), [])  # Same completed hour never alerts twice.
        self.assertEqual(self.sample(NOW + osmon.HOUR, 14), [])
        self.outage()
        radar.acknowledge_alerts(self.conn, "os")
        escalated = self.sample(NOW + 2*osmon.HOUR, 18)
        self.assertEqual(len(escalated), 1)
        state = osmon.status(self.conn, NOW)
        self.assertEqual((state["total"], state["pending"], state["pending_sounds"]), (1, 1, 1))
        self.assertEqual(radar.alert_counts(self.conn)["pending"], 1)
        self.sample(NOW + 3*osmon.HOUR, 0)
        self.sample(NOW + 4*osmon.HOUR, 13)  # One normal hour does not create another episode.
        self.sample(NOW + 5*osmon.HOUR, 0)
        self.sample(NOW + 6*osmon.HOUR, 0)
        self.assertEqual(len(self.sample(NOW + 7*osmon.HOUR, 13)), 1)
        self.assertEqual(osmon.status(self.conn, NOW)["total"], 2)

    def test_queue_order_sounds_and_independent_ack(self):
        ids = self.outage() + self.sample(NOW, 12) + self.sample(NOW+osmon.HOUR, 19)
        self.assertEqual([r["notification_id"] for r in radar.pending_notifications(self.conn)], ids)
        self.assertEqual(osmon.status(self.conn, NOW)["pending_sounds"], 2)
        self.assertEqual(osmon.status(self.conn, NOW)["pending"], 1)
        player = radar.AlertSound(self.path)
        player.stopped = Mock(is_set=Mock(return_value=False), wait=Mock(return_value=False))
        audio = Mock(SND_FILENAME=1, SND_NODEFAULT=2)
        player._play_pending(self.conn, list(reversed(ids)), audio)
        self.assertEqual([Path(call.args[0]).name for call in audio.PlaySound.call_args_list],
                         ["apito_04_subida.wav", "apito_03_grave.wav", "apito_09_harmonico.wav"])
        self.assertTrue(all(call.args[0] >= .49 for call in player.stopped.wait.call_args_list[1:]))
        player._play_pending(self.conn, ids, audio, only_new=True)
        self.assertEqual(audio.PlaySound.call_count, 3)
        radar.acknowledge_alerts(self.conn)
        self.assertEqual(osmon.status(self.conn, NOW)["pending"], 1)
        radar.acknowledge_alerts(self.conn, "os")
        player._play_pending(self.conn, ids, audio)
        self.assertEqual(audio.PlaySound.call_count, 3)

    def test_replay_every_minute_without_real_audio_or_sleep(self):
        ids = self.outage() + self.sample(NOW, 12)
        clock = [100.0]
        player = radar.AlertSound(self.path)
        done = [False]
        class Stop:
            def is_set(self): return done[0]
            def wait(self, seconds): clock[0] += seconds; return done[0]
        class Inbox:
            initial = True
            def get(self, timeout):
                if self.initial:
                    self.initial = False
                    return ids
                clock[0] += timeout
                raise queue.Empty
        calls = []
        def play(path, flags):
            calls.append((clock[0], Path(path).name))
            if len(calls) == 4: done[0] = True
        player.queue, player.stopped = Inbox(), Stop()
        audio = Mock(SND_FILENAME=1, SND_NODEFAULT=2, PlaySound=play)
        with patch.object(radar.time, "monotonic", side_effect=lambda: clock[0]):
            player._run_player(audio)
        self.assertEqual([c[1] for c in calls[:2]], [c[1] for c in calls[2:]])
        self.assertEqual(calls[2][0] - calls[0][0], 60)
        self.assertEqual(calls[1][0] - calls[0][0], .5)

    def test_one_failed_sound_does_not_block_following_notifications(self):
        ids = self.outage() + self.sample(NOW, 12)
        player = radar.AlertSound(self.path)
        player.stopped = Mock(is_set=Mock(return_value=False), wait=Mock(return_value=False))
        audio = Mock(SND_FILENAME=1, SND_NODEFAULT=2)
        audio.PlaySound.side_effect = [RuntimeError("audio failure"), None]
        with self.assertLogs(level="ERROR"):
            player._play_pending(self.conn, ids, audio)
        self.assertEqual(audio.PlaySound.call_count, 2)
        self.assertIn(ids[1], player.announced)

    def test_calibration_is_frozen_auditable_and_excludes_live_hour(self):
        data = fixture()
        data["recent"]["WINDOWS"][-1] = .3
        client = Mock(conn=self.conn, get=Mock(return_value=data))
        ids = osmon.collect(client, NOW)
        self.assertEqual(len(ids), 1)
        stored = self.conn.execute("SELECT * FROM os_calibration").fetchone()
        limits = json.loads(stored["limits_json"])
        self.assertAlmostEqual(limits["WINDOWS"]["peak_pct"], 10)
        self.assertEqual(limits["WINDOWS"]["medium_pct"], 15.0)
        self.assertEqual(limits["WINDOWS"]["critical_pct"], 22.0)
        self.assertTrue(all(item["medium_pct"] == 15.0 and item["critical_pct"] == 22.0
                            for item in limits.values()))
        self.assertEqual(json.loads(stored["response_json"]), data)
        self.assertEqual(osmon.collect(client, NOW), [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM os_samples").fetchone()[0], 5)
        self.assertEqual(self.conn.execute("SELECT limits_json FROM os_calibration").fetchone()[0], stored["limits_json"])
        self.assertEqual([v for k,v in client.get.call_args.args[1] if k=="botClass"], ["LIKELY_HUMAN"]*2)

    def test_invalid_missing_zero_and_stale_data(self):
        data = fixture()
        data["recent"]["WINDOWS"][-1] = None
        client = Mock(conn=self.conn, get=Mock(return_value=data))
        osmon.collect(client, NOW)
        self.assertEqual(osmon.status(self.conn, NOW)["total"], 0)
        self.assertIn("WINDOWS", osmon.status(self.conn, NOW)["error"])
        self.assertTrue(osmon.status(self.conn, NOW)["systems"][1]["available"])
        data["recent"]["WINDOWS"][-1] = 0
        self.assertEqual(len(osmon.collect(client, NOW)), 1)  # A real zero is a valid 100% drop.
        self.assertEqual(osmon.status(self.conn, NOW)["total"], 1)
        self.assertFalse(osmon.status(self.conn, NOW + 4*osmon.HOUR)["systems"][0]["available"])
        invalid = copy.deepcopy(data)
        invalid["meta"]["normalization"] = "PERCENTAGE"
        with self.assertRaises(ValueError): osmon.parse_series(invalid, NOW)
        invalid["recent"]["WINDOWS"][-1] = float("nan")
        with self.assertRaises(ValueError): osmon.parse_series(invalid, NOW)
        invalid["recent"]["WINDOWS"][-1] = {}
        with self.assertRaises(ValueError): osmon.parse_series(invalid, NOW)

    def test_fixed_threshold_migration_preserves_existing_alert_history(self):
        initial = fixture()
        initial["recent"]["WINDOWS"][-1] = .42
        client = Mock(conn=self.conn, get=Mock(return_value=initial))
        osmon.collect(client, NOW)
        existing = radar.pending_notifications(self.conn)
        self.assertEqual(len(existing), 1)
        episodes_before = [tuple(row) for row in self.conn.execute('SELECT * FROM os_episodes')]
        samples_before = [tuple(row) for row in self.conn.execute('SELECT * FROM os_samples')]
        old_limits = json.loads(self.conn.execute('SELECT limits_json FROM os_calibration').fetchone()[0])
        for item in old_limits.values():
            item['medium_pct'] = 11.0
        self.conn.execute("UPDATE os_calibration SET method=?,limits_json=?", ('OS_WEEKLY_MEDIAN_4_CAL_20261126_19Z_FIXED_11_22PCT_V1', json.dumps(old_limits)))
        self.conn.commit()
        self.assertEqual(osmon.collect(client, NOW), [])
        self.assertEqual(radar.pending_notifications(self.conn), existing)
        self.assertEqual([tuple(row) for row in self.conn.execute('SELECT * FROM os_episodes')], episodes_before)
        self.assertEqual([tuple(row) for row in self.conn.execute('SELECT * FROM os_samples')], samples_before)
        status = osmon.status(self.conn, NOW)
        self.assertEqual(status["method"], osmon.METHOD)
        self.assertTrue(all(item["limits"]["medium_pct"] == 15.0 and
                            item["limits"]["critical_pct"] == 22.0
                            for item in status["systems"]))

    def test_os_new_thresholds_apply_to_all_systems(self):
        limits = {'medium_pct': osmon.MEDIUM_DROP_PCT, 'critical_pct': osmon.CRITICAL_DROP_PCT}
        for system in osmon.SYSTEMS:
            for index, (drop, level) in enumerate(((12.87, 0), (14.99, 0), (15, 1), (21.99, 1), (22, 2))):
                hour = NOW + index * osmon.HOUR
                sample = {'current': 1-drop/100, 'baseline': 1, 'drop_pct': drop, 'controls': []}
                osmon.record_sample(self.conn, system, hour, sample, limits, hour, hour)
                actual = self.conn.execute('SELECT level FROM os_samples WHERE os=? AND hour=?', (system, osmon.stamp(hour))).fetchone()[0]
                self.assertEqual(actual, level, (system, drop))

    def test_existing_latest_sample_becomes_unavailable_if_api_withdraws_it(self):
        data = fixture()
        client = Mock(conn=self.conn, get=Mock(return_value=data))
        osmon.collect(client, NOW)
        self.assertTrue(osmon.status(self.conn, NOW)["systems"][0]["available"])
        data["recent"]["WINDOWS"][-1] = None
        osmon.collect(client, NOW)
        state = osmon.status(self.conn, NOW)
        self.assertFalse(state["systems"][0]["available"])
        self.assertTrue(state["systems"][1]["available"])
        self.assertIn("WINDOWS", state["error"])

    def test_os_cards_become_unavailable_when_collection_stops(self):
        client = Mock(conn=self.conn, get=Mock(return_value=fixture()))
        osmon.collect(client, NOW)
        self.assertTrue(osmon.status(self.conn, NOW)["systems"][0]["available"])
        self.assertFalse(osmon.status(self.conn, NOW + timedelta(minutes=30))["systems"][0]["available"])

    def test_withdrawing_the_entire_latest_hour_invalidates_saved_values(self):
        data = fixture()
        client = Mock(conn=self.conn, get=Mock(return_value=data))
        osmon.collect(client, NOW)
        for values in data["recent"].values():
            values.pop()
        osmon.collect(client, NOW)
        state = osmon.status(self.conn, NOW)
        self.assertFalse(state["systems"][0]["available"])
        self.assertEqual(state["total"], 0)

    def test_pending_items_show_each_os_notice_in_queue_order(self):
        self.sample(NOW, 12)
        self.sample(NOW + osmon.HOUR, 19)
        items = osmon.status(self.conn, NOW)["pending_items"]
        self.assertEqual([(item["os"], item["level"]) for item in items],
                         [("WINDOWS", 1), ("WINDOWS", 2)])
        self.assertEqual(items[0]["episode_id"], items[1]["episode_id"])
        radar.acknowledge_alerts(self.conn, "os")
        self.assertEqual(osmon.status(self.conn, NOW)["pending_items"], [])

    def test_acknowledging_seen_items_keeps_new_outage_and_escalation(self):
        outage_first = self.outage("first")[0]
        os_first = self.sample(NOW, 12)[0]
        outage_second = self.outage("second")[0]
        os_second = self.sample(NOW + osmon.HOUR, 19)[0]
        radar.acknowledge_alerts(self.conn, "outage", outage_first)
        radar.acknowledge_alerts(self.conn, "os", os_first)
        self.assertEqual([item["notification_id"] for item in radar.pending_notifications(self.conn)],
                         [outage_second, os_second])
        self.assertEqual([item["outage_id"] for item in radar.pending_alerts(self.conn)], ["second"])
        self.assertEqual(osmon.status(self.conn, NOW)["pending"], 1)

    def test_inclusive_cloudflare_end_does_not_mix_two_series(self):
        data = fixture()
        for name, stop in (("recent", NOW), ("prior", NOW - 28*osmon.DAY)):
            data[name]["timestamps"].append(osmon.stamp(stop))
            for system in osmon.SYSTEMS:
                data[name][system].append(.99)
        values, recent, _ = osmon.parse_series(data, NOW)
        self.assertNotIn(NOW, values["WINDOWS"])
        self.assertNotIn(NOW, recent)
        self.assertEqual(values["WINDOWS"][NOW-28*osmon.DAY], .5)

    def test_corrects_initial_calibration_and_replays_subsequent_hours(self):
        initial = fixture()
        client = Mock(conn=self.conn, get=Mock(return_value=initial))
        osmon.collect(client, NOW)
        self.conn.execute("UPDATE os_calibration SET method='OS_WEEKLY_MEDIAN_4_V1'")
        self.conn.commit()
        later = fixture(NOW + 3*osmon.HOUR)
        later["recent"]["WINDOWS"][-2:] = [.42, .38]
        client.get.side_effect = [initial, later]
        ids = osmon.collect(client, NOW + 3*osmon.HOUR)
        self.assertEqual(len(ids), 2)
        self.assertEqual([row["level"] for row in radar.pending_notifications(self.conn)], [1, 2])
        self.assertEqual(osmon.status(self.conn, NOW+3*osmon.HOUR)["total"], 1)
        self.assertEqual(self.conn.execute("SELECT method FROM os_calibration").fetchone()[0], osmon.METHOD)
        self.assertEqual(self.conn.execute("SELECT level FROM os_samples WHERE os='WINDOWS' ORDER BY hour DESC LIMIT 1").fetchone()[0], 2)

    def test_fixing_calibration_preserves_existing_episodes_and_queue(self):
        initial = fixture()
        initial["recent"]["WINDOWS"][-1] = .42
        client = Mock(conn=self.conn, get=Mock(return_value=initial))
        osmon.collect(client, NOW)
        self.conn.execute("UPDATE os_calibration SET method='OS_WEEKLY_MEDIAN_4_CAL_20261126_19Z_V1'")
        self.conn.commit()
        existing = radar.pending_notifications(self.conn)
        self.assertEqual(len(existing), 1)
        self.assertEqual(osmon.collect(client, NOW), [])
        self.assertEqual(radar.pending_notifications(self.conn), existing)
        self.assertEqual(osmon.status(self.conn, NOW)["method"], osmon.METHOD)

    def test_restart_preserves_pending_and_never_replays_history_as_new(self):
        self.outage()
        self.sample(NOW, 19)
        self.conn.close()
        self.conn = radar.connect(self.path)
        self.assertEqual(len(radar.pending_notifications(self.conn)), 2)
        self.assertEqual(self.sample(NOW+osmon.HOUR, 25), [])
        self.assertEqual(osmon.status(self.conn, NOW)["total"], 1)

    def test_push_sends_new_alerts_in_order_and_keeps_cursor_on_restart(self):
        self.outage("old")
        sender = PushNotifications(self.path, "test-topic")
        delivered = []
        done = threading.Event()
        def send(row):
            delivered.append((row["source"], row["level"], row["os"], row["location"]))
            if len(delivered) == 2:
                done.set()
        sender._send = send
        sender.start()
        try:
            self.sample(NOW, 12)
            self.outage("new")
            self.assertTrue(done.wait(8))
        finally:
            sender.stop()
        self.assertEqual([row[0] for row in delivered], ["os", "outage"])
        self.assertEqual(delivered[0][2], "WINDOWS")
        self.assertEqual(self.conn.execute("SELECT last_id FROM push_cursor").fetchone()[0], 3)
        restarted = PushNotifications(self.path, "test-topic")
        restarted._send = Mock()
        restarted.start()
        try:
            self.assertFalse(threading.Event().wait(2.5))
            restarted._send.assert_not_called()
        finally:
            restarted.stop()

    def test_push_formats_priority_and_utf8(self):
        sender = PushNotifications(self.path, "test-topic")
        response = MagicMock(status=200)
        response.__enter__.return_value = response
        with patch("push_notifications.urllib.request.urlopen", return_value=response) as request:
            sender._send({"source":"os", "os":"WINDOWS", "level":2})
            sent = request.call_args.args[0]
            self.assertIn("WINDOWS", sent.data.decode("utf-8"))
            self.assertEqual(sent.get_header("Priority"), "5")
            sender._send({"source":"outage", "is_simulation":1, "location":"Simulação local"})
            sent = request.call_args.args[0]
            self.assertIn("Simulação local", sent.data.decode("utf-8"))
            self.assertTrue(sent.get_header("Title").startswith("TESTE"))

    def test_migration_preserves_legacy_outage_counts_and_ack(self):
        path = Path(self.temp.name)/"legacy.sqlite3"
        with closing(sqlite3.connect(path)) as conn:
            conn.executescript("""CREATE TABLE schema_meta(version INTEGER NOT NULL);
                INSERT INTO schema_meta VALUES (3);
                CREATE TABLE outage_alerts(outage_id TEXT PRIMARY KEY,start_at TEXT,location TEXT NOT NULL,
                    alerted_at TEXT,acknowledged_at TEXT,is_simulation INTEGER NOT NULL DEFAULT 0);
                INSERT INTO outage_alerts VALUES ('a',NULL,'A','2026-01-01',NULL,0);
                INSERT INTO outage_alerts VALUES ('b',NULL,'B','2026-01-02','2026-01-03',0);
                INSERT INTO outage_alerts VALUES ('baseline',NULL,'C',NULL,NULL,0);""")
        conn = radar.connect(path)
        self.assertEqual(radar.alert_counts(conn), {"total":2,"pending":1,"simulation_pending":0})
        self.assertEqual([r["event_key"] for r in radar.pending_notifications(conn)], ["a"])
        conn.close()

    def test_http_status_and_acknowledge(self):
        self.outage()
        self.sample(NOW, 12)
        server = ThreadingHTTPServer(("127.0.0.1",0),radar.dashboard_handler(self.path,900,"UTC"))
        worker = threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        base = "http://127.0.0.1:"+str(server.server_port)
        try:
            with urlopen(base+"/api/status") as response:
                status = json.load(response)
            self.assertEqual((status["alerts"]["pending"],status["os"]["pending"]),(1,1))
            with urlopen(base+"/api/timeline?days=1&hourly_history=1") as response:
                history = json.load(response)
            self.assertEqual(len(history["buckets"]), radar.INCIDENCE_HISTORY_DAYS*24)
            with urlopen(base+"/api/timeline?days=186") as response:
                self.assertEqual(len(json.load(response)["labels"]), 186)
            with urlopen(base+"/api/timeline?days=365") as response:
                self.assertEqual(len(json.load(response)["labels"]), 365)
            for query in ("days=90&hourly_history=1", "days=1&hourly_history=2"):
                with self.assertRaises(HTTPError) as error:
                    urlopen(base+"/api/timeline?"+query)
                self.assertEqual(error.exception.code, 400)
                error.exception.close()
            for kind in ("outage", "os"):
                with urlopen(base+"/api/events?kind="+kind) as response:
                    details = json.load(response)
                self.assertEqual(details["kind"], kind)
                self.assertEqual(details["total"], 1)
                self.assertEqual(details["items"][0]["pending"], 1)
            with urlopen(base+"/event_details.js") as response:
                self.assertIn(b"showModal", response.read())
            for asset, content_type in (("i18n.js", "text/javascript"),
                                        ("i18n-init.js", "text/javascript"),
                                        ("icons/flag-brazil.svg", "image/svg+xml"),
                                        ("icons/flag-usa.svg", "image/svg+xml")):
                with urlopen(base + "/" + asset) as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.headers.get_content_type(), content_type)
                    self.assertTrue(response.read())
            for query in ("kind=invalid", "kind=os&offset=-1", "kind=os&offset=text", "offset="+str(2**64)):
                with self.assertRaises(HTTPError) as error:
                    urlopen(base+"/api/events?"+query)
                self.assertEqual(error.exception.code, 400)
                error.exception.close()
            request = Request(base+"/api/alerts/os/acknowledge",method="POST",headers={
                "X-Requested-With":"internet-radar",
                "X-Alert-Through":str(status["os"]["pending_items"][0]["notification_id"])})
            with urlopen(request) as response: self.assertEqual(json.load(response)["acknowledged"],1)
            self.assertEqual(radar.alert_counts(self.conn)["pending"],1)
            self.assertEqual(osmon.status(self.conn,NOW)["pending"],0)
        finally:
            server.shutdown(); server.server_close(); worker.join()

    def test_http_status_keeps_counts_and_items_in_one_read_snapshot(self):
        self.outage("first")
        original = radar.alert_counts
        def insert_between_reads(conn):
            result = original(conn)
            with closing(sqlite3.connect(self.path)) as writer:
                writer.row_factory = sqlite3.Row
                radar.record_outage_alerts(writer, [{"id":"arrived-during-status", "startDate":radar.stamp(NOW)}])
            return result
        server = ThreadingHTTPServer(("127.0.0.1",0),radar.dashboard_handler(self.path,900,"UTC"))
        worker = threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        try:
            with patch.object(radar, "alert_counts", side_effect=insert_between_reads):
                with urlopen("http://127.0.0.1:"+str(server.server_port)+"/api/status") as response:
                    state = json.load(response)
            self.assertEqual(state["alerts"]["pending"], len(state["alerts"]["pending_items"]))
            self.assertEqual(state["alerts"]["pending"], 1)
            self.assertEqual(original(self.conn)["pending"], 2)
        finally:
            server.shutdown(); server.server_close(); worker.join()

    @unittest.skipUnless(sys.platform == "win32", "Windows audio ownership")
    def test_two_launch_modes_share_one_windows_audio_owner(self):
        first, second = radar.AlertSound(self.path), radar.AlertSound(self.path)
        entered, release, second_entered = threading.Event(), threading.Event(), threading.Event()
        first._run_player = Mock(side_effect=lambda audio: (entered.set(), release.wait(3)))
        second._run_player = Mock(side_effect=lambda audio: second_entered.set())
        first.start()
        try:
            self.assertTrue(entered.wait(2))
            second.start()
            self.assertFalse(second_entered.wait(.1))
            release.set()
            self.assertTrue(second_entered.wait(2))
        finally:
            release.set(); first.stop(); second.stop()


if __name__ == "__main__":
    unittest.main()
