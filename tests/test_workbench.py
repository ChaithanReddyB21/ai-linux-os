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

    def test_shipped_command_center_uses_loopback_assets(self):
        public = Path(__file__).resolve().parents[1] / "ui"
        with make_server(public) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with self.subTest("real packaged document"):
                    conn = http.client.HTTPConnection(*server.server_address, timeout=2)
                    try:
                        conn.request("GET", "/")
                        response = conn.getresponse()
                        self.assertEqual(response.status, 200)
                        document = response.read()
                        self.assertIn(b'<h1 id="heading" tabindex="-1">Command Center</h1>', document)
                        self.assertIn(b'<a href="#command" aria-current="page">', document)
                        self.assertIn(b'<script src="./app.js" defer>', document)
                        conn.request("GET", "/app.js")
                        response = conn.getresponse()
                        self.assertEqual(response.status, 200)
                        javascript = response.read()
                        self.assertIn(b"function renderCommand()", javascript)
                        self.assertIn(b"fetch('/api/status'", javascript)
                    finally:
                        conn.close()
            finally:
                server.shutdown()
                thread.join(timeout=2)
