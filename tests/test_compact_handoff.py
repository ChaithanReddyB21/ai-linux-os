"""Real, disposable compact HTTP sessions; mock only the Firefox handoff and time."""
import contextlib
import http.client
import io
import json
import queue
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from aios import workbench
from aios.service import LocalService


@contextlib.contextmanager
def compact_session(state):
    opened = queue.Queue()
    expired = threading.Event()

    def idle_clock():
        return workbench._COMPACT_IDLE_SECONDS + 1 if expired.is_set() else 0

    def handoff(url):
        opened.put(url)
        return Mock(poll=lambda: 0)

    # Shorten blocking waits but avoid relying on real elapsed time for expiry.
    handle = workbench.ThreadingHTTPServer.handle_request

    def receive(server):
        server.timeout = 0.025
        handle(server)

    finished = queue.Queue()

    def run():
        finished.put(workbench.main())

    with patch.object(sys, 'argv', ['aios', '--state-dir', str(state), '--open-command-center']), \
            patch.object(workbench, 'monotonic', idle_clock), \
            patch.object(workbench, '_open_compact_browser', side_effect=handoff) as launch, \
            patch.object(workbench.ThreadingHTTPServer, 'handle_request', receive), \
            patch.object(LocalService, 'tick') as tick, \
            contextlib.redirect_stdout(io.StringIO()) as output:
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        try:
            yield opened.get(timeout=3)
        finally:
            expired.set()
            worker.join(timeout=3)
            if worker.is_alive():
                raise AssertionError('Expired compact server remained active')
            result = finished.get_nowait()
        if result != 0 or output.getvalue():
            raise AssertionError('Compact launch failed or printed session data')
        launch.assert_called_once()
        tick.assert_not_called()


@unittest.skipUnless(sys.platform == 'linux', 'Compact launcher requires Linux')
class CompactHandoffTest(unittest.TestCase):
    def request(self, url, command=None, token=None):
        self.assertRegex(url, r'^http://127\.0\.0\.1:\d+/#compact$')
        origin = urlsplit(url)
        with contextlib.closing(http.client.HTTPConnection(origin.netloc, timeout=3)) as conn:
            if command is None:
                conn.request('GET', '/api/status')
            else:
                conn.request('POST', '/api/command', json.dumps(command), {
                    'Content-Type': 'application/json', 'X-AIOS-CSRF': token,
                    'Origin': f'http://{origin.netloc}',
                })
            response = conn.getresponse()
            self.assertEqual(response.getheader('Cache-Control'), 'no-store')
            self.assertEqual(response.getheader('Referrer-Policy'), 'no-referrer')
            self.assertIn("frame-ancestors 'none'", response.getheader('Content-Security-Policy'))
            return response.status, json.loads(response.read())

    def test_relaunch_requires_fresh_token_and_changes_only_selected_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp).resolve() / 'state'
            local = LocalService(state)
            local.routines.add_today('Review')
            row = local.routines.add_today('Review')
            with compact_session(state) as url:
                code, previous = self.request(url)
                self.assertEqual(code, 200)
                self.assertNotIn('command_token', local.project_status())
            with compact_session(state) as url:
                code, fresh = self.request(url)
                self.assertEqual(code, 200)
                self.assertTrue(previous['command_token'] != fresh['command_token'])
                submit = {'command': 'complete-today', 'id': row['id'], 'done': True}
                self.assertEqual(self.request(url, submit, previous['command_token'])[0], 403)
                self.assertEqual(local.project_status()['today'], fresh['today'])
                code, result = self.request(url, submit, fresh['command_token'])
                self.assertEqual(code, 200)
                self.assertTrue(result['ok'])
                code, status = self.request(url)
                self.assertEqual(code, 200)
                completed = [item['id'] for item in status['today'] if item['done']]
                self.assertEqual(completed, [row['id']])
                self.assertEqual(len(status['today']), 2)
                for key in ('agent', 'usage', 'routines'):
                    self.assertEqual(status[key], fresh[key])
