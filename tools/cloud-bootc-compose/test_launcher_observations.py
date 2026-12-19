"""Offline /proc and Firefox-row fixture contracts; no browser or VM launched."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import unittest
from unittest.mock import patch

import launcher_observations as v


class LauncherObservations(unittest.TestCase):
    def test_builder_installed_pin_matches_both_sources(self):
        root = Path(__file__).resolve().parents[2]
        for installed, digest in v.PINS.items():
            text = (root / "os" / installed.name).read_text(encoding="utf-8-sig")
            self.assertEqual(hashlib.sha256(text.encode()).hexdigest(), digest)
        self.assertEqual(v.KDE_DISPATCH, ("/usr/bin/kstart", "--application", "ai-linux-os"))
        self.assertIn("Exec=/usr/bin/ai-linux-os --open\n", (root / "os/ai-linux-os.desktop").read_text())

    def test_typed_ai_off(self):
        status = {"usage": {"available": True, "api_enabled": False, **dict.fromkeys(v.ZERO, 0)}}
        self.assertTrue(v.api_off(status))
        for control, invalid in (("api_enabled", 0), ("api_enabled", True), ("available", 1),
                                 ("settled_calls", False), ("settled_calls", 1),
                                 ("reserved_calls", 1), ("unknown_calls", 1),
                                 ("cancelled_calls", 1), ("budget_micros", 1)):
            self.assertFalse(v.api_off({"usage": {**status["usage"], control: invalid}}))
        for k in v.ZERO:
            self.assertFalse(v.api_off({"usage": {x: val for x, val in status["usage"].items() if x != k}}))

    def test_listener_process_and_only_loopback(self):
        uid = os.geteuid()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            app = p / "pkg"
            app.mkdir()
            (p / "cwd").symlink_to(app)
            (p / "exe").symlink_to("/usr/bin/python3")
            (p / "cmdline").write_bytes(v.WORKBENCH_ARGS)
            (p / "status").write_bytes(b"Name:\tpython3\nCapEff:\t0000000000000000\n")
            (p / "stat").write_bytes(b"1 (long ) command) " + b" ".join([b"0"] * 19 + [b"400"]))
            (p / "fd").mkdir()
            (p / "fd" / "3").symlink_to("socket:[2345]")
            (p / "net").mkdir()
            loopback = "0: 0100007F:7777 00000000:0000 0A 0 0 0 0 0 2345\n"
            (p / "net/tcp6").write_text("header\n")
            (p / "net/tcp").write_text("header\n" + loopback)
            with patch.object(v, "PACKAGE", app):
                self.assertEqual(v.package_listener(p, uid, 399), (400, 0x7777))
                self.assertIsNone(v.package_listener(p, uid, 400))
                self.assertIsNone(v.package_listener(p, uid + 1, 399))
                (p / "cmdline").write_bytes(v.WORKBENCH_ARGS.replace(b"--open", b"--open-agent-desk"))
                self.assertIsNone(v.package_listener(p, uid, 399))
                (p / "cmdline").write_bytes(v.WORKBENCH_ARGS)
                for extra in ("", loopback.replace("0100007F", "00000000"),
                              loopback.replace("2345", "2346"), loopback + loopback):
                    (p / "net/tcp").write_text("header\n" + extra)
                    self.assertIsNone(v.package_listener(p, uid, 399))
                (p / "net/tcp").write_text("header\n" + loopback)
                (p / "net/tcp6").write_text("header\n" + loopback.replace("0100007F", "0" * 32))
                self.assertIsNone(v.package_listener(p, uid, 399))

    def test_fresh_firefox_visit_requires_exact_time_title_and_url(self):
        uid = os.geteuid()
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "places.sqlite"
            with closing(sqlite3.connect(db)) as con:
                con.executescript("""
                    CREATE TABLE moz_places(id INTEGER, url TEXT, title TEXT);
                    CREATE TABLE moz_historyvisits(place_id INTEGER, visit_date INTEGER);
                """)
                port = 5020
                home = f"http://127.0.0.1:{port}/"
                con.execute("INSERT INTO moz_places VALUES (1,?,?)", (home, v.TITLE))
                con.execute("INSERT INTO moz_historyvisits VALUES (1,500)")
                con.commit()
                proof = lambda port=port, start=499, end=501: v.firefox_visit(db, uid, port, start, end)
                self.assertTrue(proof())
                self.assertFalse(proof(port=5021))
                self.assertFalse(proof(start=501,end=502))
                self.assertFalse(proof(start=498,end=499))
                con.execute("UPDATE moz_places SET title='another page'")
                con.commit()
                self.assertFalse(proof())
                con.execute("UPDATE moz_places SET title=?,url=?", (v.TITLE, home + "#agent-desk"))
                con.commit()
                self.assertFalse(proof())
                con.execute("UPDATE moz_places SET url=?", (home,))
                con.commit()
                self.assertTrue(proof())
                db.with_name("places.sqlite-wal").symlink_to("/proc/self/status")
                self.assertFalse(proof())

    def test_readonly_exact_endpoints_no_secret_in_result(self):
        calls = []
        title = f"<title>{v.TITLE}</title>".encode()
        status = {"usage": {"available": True, "api_enabled": False, **dict.fromkeys(v.ZERO, 0)},
                  "command_token": "fixture-only-not-a-real-credential"}

        class Handle(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                calls.append(self.path)
                if self.path == "/":
                    body, kind = title, "text/html; charset=utf-8"
                else:
                    body, kind = json.dumps(status).encode(), "application/json"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Type", kind)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

        with HTTPServer(("127.0.0.1", 0), Handle) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.assertTrue(v.loopback_ready(server.server_port))
                self.assertEqual(calls, ["/", "/api/status"])
                status["usage"]["settled_calls"] = 1
                self.assertFalse(v.loopback_ready(server.server_port))
            finally:
                server.shutdown()
                thread.join(timeout=2)
        self.assertFalse(v.loopback_ready("1234"))


    def test_exact_workbench_serves_without_ai(self):
        root = Path(__file__).resolve().parents[2]
        with patch.object(sys, "path", [str(root), *sys.path]):
            from aios.service import LocalService
            from aios.workbench import make_server
        with tempfile.TemporaryDirectory() as t:
            state = Path(t) / "state"
            app = LocalService(state)
            with make_server(root / "ui", app.project_status, command=app.command) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    self.assertTrue(v.loopback_ready(server.server_port))
                    self.assertTrue(v.loopback_ready(server.server_port))
                finally:
                    server.shutdown()
                    thread.join(timeout=2)
            self.assertFalse((state / "usage.sqlite3").exists())
