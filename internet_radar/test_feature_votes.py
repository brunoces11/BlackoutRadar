import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import radar


class FeatureVoteTests(unittest.TestCase):
    def test_public_votes_are_unique_and_emails_are_local_admin_only(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'radar.sqlite3'
            radar.connect(path).close()
            server = ThreadingHTTPServer(('127.0.0.1', 0), radar.dashboard_handler(path, 900, 'UTC'))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f'http://127.0.0.1:{server.server_port}'
            headers = {'Origin': base, 'X-Requested-With': 'blackout-radar', 'Content-Type': 'application/json'}
            try:
                with patch.object(radar, 'config_value', return_value=None):
                    with urlopen(base + '/api/votes/macos') as response:
                        self.assertEqual(json.load(response), {'count': 0})
                    def vote(email, headers=headers):
                        request = Request(base + '/api/votes/macos', data=json.dumps({'email': email}).encode(), headers=headers)
                        with urlopen(request) as response:
                            return json.load(response)
                    self.assertEqual(vote('  USER@Example.com '), {'count': 1, 'created': True})
                    self.assertEqual(vote('user@example.com'), {'count': 1, 'created': False})
                    localhost_headers = dict(headers, Origin=f'http://localhost:{server.server_port}')
                    self.assertEqual(vote('user@example.com', localhost_headers), {'count': 1, 'created': False})
                    with patch.object(radar, 'config_value', return_value='https://radar.example.com/'):
                        with self.assertRaises(HTTPError) as error:
                            vote('user@example.com', localhost_headers)
                        self.assertEqual(error.exception.code, 403)
                        error.exception.close()
                        public_headers = dict(headers, Origin='https://radar.example.com')
                        self.assertEqual(vote('user@example.com', public_headers), {'count': 1, 'created': False})
                    for email, header, code in [('bad', headers, 400), ('a@example.com', {}, 403),
                                                ('a@example.com', dict(headers, Origin='https://untrusted.example'), 403)]:
                        with self.assertRaises(HTTPError) as error:
                            vote(email, header)
                        self.assertEqual(error.exception.code, code)
                        error.exception.close()
                    with urlopen(base + '/api/votes/macos') as response:
                        body = response.read()
                        self.assertNotIn(b'example.com', body)
                        self.assertEqual(json.loads(body), {'count': 1})
                    with urlopen(base + '/api/adm/votes') as response:
                        self.assertEqual(json.load(response)['votes'][0]['email'], 'user@example.com')
                    with self.assertRaises(HTTPError) as error:
                        urlopen(Request(base + '/api/adm/votes', headers={'Host': 'untrusted.example'}))
                    self.assertEqual(error.exception.code, 403)
                    error.exception.close()
            finally:
                server.shutdown(); server.server_close(); thread.join()


if __name__ == '__main__':
    unittest.main()
