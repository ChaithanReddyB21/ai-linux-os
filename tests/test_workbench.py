import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from aios.workbench import make_server


class WorkbenchTest(unittest.TestCase):
    def test_serves_only_assets_and_loopback_status(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            public = base / "ui"
            public.mkdir()
            (public / "index.html").write_text("<h1>Workbench</h1>")
            (base / "private.json").write_text("private")
            with make_server(public) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                conn = http.client.HTTPConnection(*server.server_address, timeout=2)
                try:
                    for path, code, headers in [
                        ("/", 200, {}),
                        ("/../private.json", 404, {}),
                        ("/api/status", 403, {"Host": "example.test"}),
                        ("/api/status", 200, {}),
                    ]:
                        conn.request("GET", path, headers=headers)
                        response = conn.getresponse()
                        payload = response.read()
                        self.assertEqual(response.status, code)
                        self.assertEqual(response.getheader("Cache-Control"), "no-store")
                    status = json.loads(payload)
                    self.assertFalse(status["agent"]["available"])
                finally:
                    conn.close()
                    server.shutdown()
                    thread.join(timeout=2)
                    self.assertFalse(thread.is_alive())
