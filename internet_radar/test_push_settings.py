import io
import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs
from urllib.request import Request, urlopen
from unittest.mock import patch
from http.server import ThreadingHTTPServer

import radar
from push_notifications import PUSHOVER_URL, PushNotifications, PushRejected, PushSettings


class FakeResponse(io.BytesIO):
    status = 200


class PushSettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'radar.sqlite3'
        with radar.connect(self.path) as conn:
            conn.execute('UPDATE alert_state SET initialized=1')
        conn.close()
        self.config = {'RADAR_NTFY_TOPIC': 'private-test-topic',
                       'RADAR_PUSHOVER_APP_TOKEN': 'a' * 30,
                       'RADAR_PUSHOVER_USER_KEY': 'u' * 30}
        self.settings = PushSettings(self.path, self.config.get)

    def test_default_selection_persists_and_invalid_configuration_does_not_switch(self):
        self.assertEqual(self.settings.active(), 'ntfy')
        self.config['RADAR_PUSHOVER_USER_KEY'] = ''
        self.assertFalse(self.settings.status()['providers']['pushover']['configured'])
        with self.assertRaises(ValueError):
            self.settings.select('pushover')
        self.assertEqual(self.settings.active(), 'ntfy')
        self.config['RADAR_PUSHOVER_USER_KEY'] = 'u' * 30
        self.settings.select('pushover')
        self.assertEqual(PushSettings(self.path, self.config.get).active(), 'pushover')
        with self.assertRaises(ValueError):
            self.settings.select('unknown')
        self.assertEqual(self.settings.active(), 'pushover')

    def test_switch_dispatch_formats_and_uses_only_selected_provider(self):
        sender = PushNotifications(self.path, settings=self.settings)
        row = {'source': 'outage', 'is_simulation': 0, 'location': 'São Paulo'}
        with patch('push_notifications.urllib.request.urlopen', side_effect=[
                FakeResponse(), FakeResponse(b'{"status":1}'), FakeResponse(b'{"status":1}')]) as send:
            sender._send(row)
            self.assertEqual(send.call_args.args[0].full_url, 'https://ntfy.sh/private-test-topic')
            self.settings.select('pushover')
            sender._send(row)
            request = send.call_args.args[0]
            self.assertEqual(request.full_url, PUSHOVER_URL)
            self.assertEqual(request.get_method(), 'POST')
            data = parse_qs(request.data.decode())
            self.assertEqual(data['token'], ['a' * 30])
            self.assertEqual(data['user'], ['u' * 30])
            self.assertEqual(data['priority'], ['1'])
            self.assertIn('São Paulo', data['message'][0])
            self.assertEqual(self.settings.send_test(), {'provider': 'pushover', 'accepted': True})
            self.assertEqual(parse_qs(send.call_args.args[0].data.decode())['priority'], ['0'])
            self.assertEqual(send.call_count, 3)

    def test_pushover_rejects_http_and_api_failures_without_advancing_cursor(self):
        self.settings.select('pushover')
        sender = PushNotifications(self.path, settings=self.settings)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute('CREATE TABLE push_cursor (id INTEGER PRIMARY KEY, last_id INTEGER NOT NULL)')
            conn.execute('INSERT INTO push_cursor VALUES (1,0)')
        with radar.connect(self.path) as conn:
            radar.record_outage_alerts(conn, [{'id': 'one', 'startDate': radar.stamp(radar.utc_now())}])
        conn.close()
        with patch('push_notifications.urllib.request.urlopen', return_value=FakeResponse(b'{"status":0}')) as send:
            sender.start()
            try:
                for _ in range(30):
                    if send.called:
                        break
                    threading.Event().wait(.1)
                self.assertTrue(send.called)
            finally:
                sender.stop()
            self.assertEqual(send.call_count, 1)
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute('SELECT last_id FROM push_cursor').fetchone()[0], 0)
        error = HTTPError(PUSHOVER_URL, 400, 'Bad Request', {}, io.BytesIO(b'{}'))
        with patch('push_notifications.urllib.request.urlopen', side_effect=error):
            with self.assertRaises(PushRejected):
                self.settings.send_test()

    def test_admin_handler_without_network(self):
        handler_type = radar.dashboard_handler(self.path, 900, 'UTC', push_settings=self.settings)

        def execute(path, method='GET', body=b'', host='127.0.0.1:8765', authorized=True):
            handler = handler_type.__new__(handler_type)
            handler.path = path
            handler.server = type('Server', (), {'server_port': 8765})()
            handler.headers = Message()
            handler.headers['Host'] = host
            if authorized:
                handler.headers['X-Requested-With'] = 'internet-radar'
            handler.headers['Content-Type'] = 'application/json'
            handler.headers['Content-Length'] = str(len(body))
            handler.rfile, handler.wfile = io.BytesIO(body), io.BytesIO()
            handler.send_response = lambda status: setattr(handler, 'status', status)
            handler.send_header = lambda *_: None
            handler.end_headers = lambda: None
            getattr(handler, 'do_' + method)()
            return handler.status, handler.wfile.getvalue()

        url = '/api/adm/notifications'
        status, body = execute('/adm')
        self.assertEqual(status, 200)
        self.assertIn(b'Pushover', body)
        status, body = execute(url)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['provider'], 'ntfy')
        for secret in self.config.values():
            self.assertNotIn(secret.encode(), body)
        self.assertEqual(execute(url, host='untrusted.example')[0], 403)
        self.assertEqual(execute(url, 'POST', b'{"provider":"pushover"}', authorized=False)[0], 403)
        self.assertEqual(execute(url, 'POST', b'{"provider":"bad"}')[0], 400)
        self.assertEqual(execute(url, 'POST', b'{')[0], 400)
        status, body = execute(url, 'POST', b'{"provider":"pushover"}')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['provider'], 'pushover')
        with patch.object(PushSettings, 'send') as send:
            status, body = execute(url + '/test', 'POST')
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(body)['accepted'])
            self.assertEqual(send.call_args.args[0], 'pushover')

    def test_admin_routes_require_local_host_and_header_and_never_return_secrets(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), radar.dashboard_handler(self.path, 900, 'UTC', push_settings=self.settings))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f'http://127.0.0.1:{server.server_port}'
        headers = {'X-Requested-With': 'internet-radar', 'Content-Type': 'application/json'}
        try:
            with urlopen(base + '/adm') as response:
                self.assertIn(b'Pushover', response.read())
            url = base + '/api/adm/notifications'
            with urlopen(url) as response:
                body = response.read()
                self.assertEqual(json.loads(body)['provider'], 'ntfy')
                for value in self.config.values():
                    self.assertNotIn(value.encode(), body)
            for request, status in (
                (Request(url, headers={'Host': 'untrusted.example'}), 403),
                (Request(url, data=b'{"provider":"pushover"}'), 403),
                (Request(url, data=b'{"provider":"bogus"}', headers=headers), 400),
                (Request(url, data=b'{', headers=headers), 400),
            ):
                with self.assertRaises(HTTPError) as context:
                    urlopen(request)
                self.assertEqual(context.exception.code, status)
                context.exception.close()
            with urlopen(Request(url, data=b'{"provider":"pushover"}', headers=headers)) as response:
                self.assertEqual(json.load(response)['provider'], 'pushover')
            with patch.object(PushSettings, 'send') as send:
                with urlopen(Request(url + '/test', method='POST', headers=headers)) as response:
                    self.assertTrue(json.load(response)['accepted'])
                self.assertEqual(send.call_args.args[0], 'pushover')
        finally:
            server.shutdown(); server.server_close(); thread.join()


if __name__ == '__main__':
    unittest.main()
