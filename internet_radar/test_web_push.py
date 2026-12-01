import base64
from contextlib import closing
from datetime import datetime, timezone, timedelta
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import sqlite3
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import http_ece
import radar
import os_monitor
from notification_feed import notification_page
from web_push import TestRateLimitError, WebPushService, token_hash, validated_subscription


def encode(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


class WebPushTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "radar.sqlite3"
        self.conn = radar.connect(self.path)
        self.addCleanup(self.conn.close)
        self.conn.execute("UPDATE alert_state SET initialized=1")
        self.conn.commit()
        self.now = datetime(2026, 11, 30, tzinfo=timezone.utc)
        self.key = ec.generate_private_key(ec.SECP256R1())
        key_path = Path(self.temp.name) / "vapid.pem"
        key_path.write_bytes(self.key.private_bytes(serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        config = {"RADAR_WEB_PUSH_PRIVATE_KEY_FILE": str(key_path),
                  "RADAR_PUBLIC_URL": "https://radar.example"}
        self.service = WebPushService(self.path, config.get)
        self.receiver = ec.generate_private_key(ec.SECP256R1())
        self.auth = secrets.token_bytes(16)
        self.subscription = {"endpoint": "https://fcm.googleapis.com/fcm/send/test",
                             "keys": {"auth": encode(self.auth), "p256dh": encode(self.receiver.public_key().public_bytes(
                                 serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))}}
        self.token = encode(secrets.token_bytes(32))

    def outage(self, key="new"):
        return radar.record_outage_alerts(self.conn, [{"id": key, "eventType": "OUTAGE",
            "startDate": radar.stamp(self.now), "location": "Brasil"}], simulation=True)[0]

    def rows(self):
        return self.conn.execute("SELECT * FROM web_push_subscriptions ORDER BY token_hash").fetchall()

    def test_feed_reuses_real_queue_for_outage_and_os_escalation(self):
        outage = self.outage()
        ids = []
        for hour, drop in ((0, 12), (1, 19)):
            sample = {"current": .5, "baseline": .6, "drop_pct": drop, "controls": []}
            ids += os_monitor.record_sample(self.conn, "WINDOWS", self.now + timedelta(hours=hour),
                sample, {"medium_pct": 11.5, "critical_pct": 17.25}, self.now, self.now)
        self.conn.commit()
        page = notification_page(self.conn)
        self.assertTrue(page["bootstrap"])
        self.assertEqual(page["cursor"], ids[-1])
        page = notification_page(self.conn, 0, 2)
        self.assertEqual([n["notification_id"] for n in page["items"]], [outage, ids[0]])
        self.assertTrue(page["has_more"])
        self.assertEqual(page["items"][0]["title"], "TESTE — Novo outage de rede")
        self.assertIn("WINDOWS", page["items"][1]["title"])
        next_page = notification_page(self.conn, page["cursor"])
        self.assertEqual(next_page["items"][0]["level"], 2)
        self.assertFalse(next_page["has_more"])
        self.assertEqual(len(radar.pending_notifications(self.conn)), 3)

    def test_subscribing_does_not_replay_history_or_lose_undelivered_alerts(self):
        self.outage("history")
        self.service.subscribe(self.token, self.subscription)
        head = self.rows()[0]["last_id"]
        fresh = self.outage()
        self.service.subscribe(self.token, self.subscription)
        self.assertEqual(self.rows()[0]["last_id"], head)
        with patch.object(self.service, "_send", return_value=SimpleNamespace(status_code=201)) as send:
            self.service.deliver(self.rows()[0])
        self.assertEqual(send.call_args.args[1]["notification_id"], fresh)
        self.assertEqual(self.rows()[0]["last_id"], fresh)
        self.assertEqual(len(radar.pending_notifications(self.conn)), 2)

    def test_failure_is_independent_and_cursor_survives_restart(self):
        self.service.subscribe(self.token, self.subscription)
        second = encode(secrets.token_bytes(32))
        sub = {**self.subscription, "endpoint": self.subscription["endpoint"] + "2"}
        self.service.subscribe(second, sub)
        alert = self.outage()
        rows = self.rows()
        with patch.object(self.service, "_send", side_effect=OSError("private endpoint")):
            self.service.deliver(rows[0])
        with patch.object(self.service, "_send", return_value=SimpleNamespace(status_code=201)):
            self.service.deliver(rows[1])
        latest = self.rows()
        self.assertEqual(latest[0]["last_id"], 0)
        self.assertEqual(latest[0]["failures"], 1)
        self.assertGreater(latest[0]["next_attempt"], 0)
        self.assertEqual(latest[1]["last_id"], alert)
        restarted = WebPushService(self.path, lambda _: None)
        with patch.object(restarted, "_send", return_value=SimpleNamespace(status_code=201)):
            restarted.deliver(latest[0])
        self.assertEqual(self.rows()[0]["last_id"], alert)

    def test_only_expired_subscription_removed(self):
        self.service.subscribe(self.token, self.subscription)
        self.outage()
        error = OSError("do not log credentials")
        error.response = SimpleNamespace(status_code=410)
        with patch.object(self.service, "_send", side_effect=error):
            self.service.deliver(self.rows()[0])
        self.assertEqual(self.rows(), [])

    def test_endpoint_and_token_ownership(self):
        self.service.subscribe(self.token, self.subscription)
        other = encode(secrets.token_bytes(32))
        with self.assertRaises(ValueError): self.service.subscribe(other, self.subscription)
        self.service.unsubscribe(other)
        self.assertEqual(len(self.rows()), 1)
        self.service.unsubscribe(self.token)
        self.assertEqual(self.rows(), [])

    def test_endpoint_ssrf_and_invalid_keys_are_rejected(self):
        for endpoint in ("http://fcm.googleapis.com/send", "https://127.0.0.1/", "https://169.254.169.254/",
                         "https://fcm.googleapis.com.evil.test/", "https://user@fcm.googleapis.com/send",
                         "https://fcm.googleapis.com:444/send", "https://evil.test/notify.windows.com",
                         "http://jmt17.google.com/fcm/send/test", "https://jmt17.google.com.evil.test/send",
                         "https://evil.jmt17.google.com/send", "https://google.com/send",
                         "https://user@jmt17.google.com/send", "https://jmt17.google.com:444/send"):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                validated_subscription({**self.subscription, "endpoint": endpoint})
        with self.assertRaises(ValueError):
            validated_subscription({**self.subscription, "keys": {"auth": encode(b"a" * 16), "p256dh": encode(b"b" * 65)}})

    def test_thorium_subscription_preserves_exact_google_endpoint(self):
        subscription = {**self.subscription, "endpoint": "https://jmt17.google.com/fcm/send/test"}
        self.service.subscribe(self.token, subscription)
        self.assertEqual(json.loads(self.rows()[0]["subscription_json"]), subscription)

    def test_unregistered_device_is_not_reported_as_test_cooldown(self):
        with self.assertRaises(ValueError) as error:
            self.service.test(self.token)
        self.assertNotIsInstance(error.exception, TestRateLimitError)
        self.assertEqual(self.rows(), [])

    def test_test_notification_is_private_rate_limited_and_does_not_advance_real_queue(self):
        self.service.subscribe(self.token, self.subscription)
        alert = self.outage()
        self.service.test(self.token)
        with self.assertRaises(TestRateLimitError): self.service.test(self.token)
        with patch.object(self.service, "_send", return_value=SimpleNamespace(status_code=201)) as send:
            self.service.deliver(self.rows()[0])
        self.assertEqual(send.call_args.args[1]["notification_id"], "test")
        self.assertEqual(self.rows()[0]["last_id"], 0)
        self.assertEqual(self.rows()[0]["test_pending"], 0)
        self.assertEqual(notification_page(self.conn)["head"], alert)

    def test_real_webpush_encryption_and_vapid_with_no_redirects(self):
        import requests
        captured = []
        def send(_session, request, **kwargs):
            captured.append((request, kwargs))
            response = requests.Response()
            response.status_code = 201
            response._content = b""
            return response
        payload = {"notification_id": 42, "title": "Teste de criptografia"}
        for host in ("fcm.googleapis.com", "jmt17.google.com"):
            with self.subTest(host=host):
                subscription = {**self.subscription, "endpoint": f"https://{host}/fcm/send/test"}
                with patch("requests.Session.send", send):
                    response = self.service._send(subscription, payload)
                self.assertEqual(response.status_code, 201)
                request, options = captured[-1]
                self.assertEqual(request.url, subscription["endpoint"])
                self.assertFalse(options["allow_redirects"])
                self.assertEqual(request.headers["Content-Encoding"], "aes128gcm")
                authorization = request.headers["Authorization"]
                self.assertTrue(authorization.startswith("vapid "))
                claims = authorization.split("t=", 1)[1].split(".")[1]
                self.assertEqual(json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))["aud"],
                                 f"https://{host}")
                plain = http_ece.decrypt(request.body, private_key=self.receiver, auth_secret=self.auth, version="aes128gcm")
                self.assertEqual(json.loads(plain), payload)

    def test_restore_resets_cursor_without_sending_old_events(self):
        self.outage()
        self.service.subscribe(self.token, self.subscription)
        self.conn.execute("UPDATE web_push_subscriptions SET last_id=999")
        self.conn.commit()
        with patch.object(self.service, "_send") as send:
            self.service.deliver(self.rows()[0])
        send.assert_not_called()
        self.assertEqual(self.rows()[0]["last_id"], 1)

    def test_http_permissions_registration_feed_and_static_assets(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), radar.dashboard_handler(
            self.path, 900, "America/Sao_Paulo", web_push_service=self.service))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:" + str(server.server_port)
        headers = {"Content-Type": "application/json", "X-Requested-With": "blackout-radar", "Origin": base}
        data = json.dumps({"token": self.token, "subscription": self.subscription}).encode()
        with patch.object(radar, "config_value", return_value=None):
            for origin in (None, "https://evil.test"):
                bad = dict(headers)
                if origin is None: del bad["Origin"]
                else: bad["Origin"] = origin
                with self.assertRaises(HTTPError) as error: urlopen(Request(base + "/api/push/subscribe", data=data, headers=bad))
                self.assertEqual(error.exception.code, 403)
                error.exception.close()
            with urlopen(Request(base + "/api/push/subscribe", data=data, headers=headers)) as response:
                self.assertTrue(json.load(response)["subscribed"])
            localhost = dict(headers, Origin=f"http://localhost:{server.server_port}")
            with urlopen(Request(base + "/api/push/subscribe", data=data, headers=localhost)) as response:
                self.assertTrue(json.load(response)["subscribed"])
            with patch.object(radar, "config_value", return_value="https://radar.example"):
                with self.assertRaises(HTTPError) as error:
                    urlopen(Request(base + "/api/push/subscribe", data=data, headers=localhost))
                self.assertEqual(error.exception.code, 403)
                error.exception.close()
                public = dict(headers, Origin="https://radar.example")
                with urlopen(Request(base + "/api/push/subscribe", data=data, headers=public)) as response:
                    self.assertTrue(json.load(response)["subscribed"])
        for path in ("/sw.js", "/web_push.js", "/manifest.webmanifest", "/icons/radar-192.png", "/icons/radar-512.png", "/api/push/status", "/api/notifications/feed"):
            with self.subTest(path=path), urlopen(base + path) as response:
                self.assertEqual(response.status, 200)
                self.assertIn("no-store", response.headers["Cache-Control"])
        for query in ("after=-1", "after=no", "limit=0", "limit=101"):
            with self.assertRaises(HTTPError) as error: urlopen(base + "/api/notifications/feed?" + query)
            self.assertEqual(error.exception.code, 400)
            error.exception.close()

    def test_http_distinguishes_subscription_errors_from_test_cooldown(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), radar.dashboard_handler(
            self.path, 900, "America/Sao_Paulo", web_push_service=self.service))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:" + str(server.server_port)
        headers = {"Content-Type": "application/json", "X-Requested-With": "blackout-radar", "Origin": base}

        def post(action, **values):
            return urlopen(Request(base + "/api/push/" + action,
                                   data=json.dumps({"token": self.token, **values}).encode(), headers=headers))

        with patch.object(radar, "config_value", return_value=None):
            for action, values in (("subscribe", {"subscription": {**self.subscription, "endpoint": "https://evil.test/"}}),
                                   ("test", {})):
                with self.subTest(action=action), self.assertRaises(HTTPError) as error:
                    post(action, **values)
                with error.exception as response:
                    self.assertEqual(response.code, 400)
                    self.assertIn("Inscrição inválida", json.load(response)["error"])
            with post("subscribe", subscription={**self.subscription, "endpoint": "https://jmt17.google.com/fcm/send/test"}) as response:
                self.assertTrue(json.load(response)["subscribed"])
            with post("test") as response:
                self.assertTrue(json.load(response)["queued"])
            with self.assertRaises(HTTPError) as error:
                post("test")
            with error.exception as response:
                self.assertEqual(response.code, 429)
                self.assertEqual(json.load(response)["error"], "Aguarde 30 segundos entre testes neste dispositivo.")


if __name__ == "__main__":
    unittest.main()
