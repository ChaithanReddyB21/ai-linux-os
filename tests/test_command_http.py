import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from aios.service import LocalService
from aios.workbench import make_server


class CommandHTTPTest(unittest.TestCase):
    def test_scoped_commands_and_stale_skip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ui = root / "ui"
            ui.mkdir()
            service = LocalService(root / "state")
            with make_server(ui, service.project_status, command=service.command) as server:
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                conn = http.client.HTTPConnection(*server.server_address, timeout=3)

                def request(method, path, body=None, headers=None):
                    conn.request(method, path, body, headers or {})
                    result = conn.getresponse()
                    return result.status, json.loads(result.read())

                try:
                    code, status = request("GET", "/api/status")
                    self.assertEqual(code, 200)
                    self.assertNotIn("command_token", service.project_status())
                    allowed = {
                        "Origin": f"http://127.0.0.1:{server.server_port}",
                        "X-AIOS-CSRF": status["command_token"],
                        "Content-Type": "application/json",
                    }

                    def command(data, copy=None):
                        return request("POST", "/api/command", json.dumps(data),
                                       allowed if copy is None else copy)

                    task = {"command": "add-today", "title": "Check the boot log"}
                    for headers in (
                        {"Origin": "https://example.test", **{k: v for k, v in allowed.items() if k != "Origin"}},
                        {**allowed, "X-AIOS-CSRF": "incorrect"},
                        {**allowed, "Host": "bad.example.test"},
                        {k: v for k, v in allowed.items() if k != "Origin"},
                    ):
                        self.assertEqual(command(task, headers)[0], 403)
                    self.assertEqual(service.routines.today(), [])
                    self.assertEqual(command({"command": "run-shell", "script": "ignored"})[0], 400)
                    self.assertEqual(command({"command": "add-today", "title": ["invalid"]})[0], 400)
                    code, data = command(task)
                    self.assertEqual(code, 200)
                    saved = data["result"]
                    self.assertTrue(command({"command": "complete-today", "id": saved["id"]})[1]["result"]["done"])
                    code, data = command({"command": "add-routine", "title": "Morning brief",
                                          "at": "09:00", "tz": "UTC", "days": [0, 2, 4]})
                    self.assertEqual(code, 200)
                    routine = data["result"]
                    skip = {"command": "skip-routine", "id": routine["id"],
                            "expected_next_at": routine["next_at"]}
                    self.assertEqual(command(skip)[0], 200)
                    self.assertEqual(command(skip)[0], 409)
                finally:
                    conn.close()
                    server.shutdown()
                    worker.join(timeout=2)
                    self.assertFalse(worker.is_alive())
